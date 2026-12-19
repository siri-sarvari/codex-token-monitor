"""Read-only, incremental Codex rollout reader. No tools or assistant text retained."""
import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from token_accounting import add, breakdown, counter, delta, zero
from rate_limits import parse_snapshot, allowance_snapshot
from usage_metrics import metrics, combine


def now():
    return datetime.now(timezone.utc).isoformat()


def prompt_text(item):
    content = item.get('content', [])
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return '[Non-text prompt]'
    return '\n'.join(c.get('text', '') for c in content if isinstance(c, dict) and isinstance(c.get('text'), str)) or '[Non-text prompt]'


def project_totals(conversations):
    """Group the already-deduplicated conversation totals by recorded directory."""
    projects = {}
    for conversation in conversations:
        cwd = conversation.get('cwd') or ''
        key = os.path.normpath(cwd) if cwd else ''
        if key not in projects:
            projects[key] = dict(id=key, cwd=key, project=Path(key).name or key if key else 'Unknown project',
                                 conversation_count=0, turn_count=0, updated_at='', usage=zero(), analytics=metrics())
        project = projects[key]
        project['conversation_count'] += 1
        project['turn_count'] += conversation['turn_count']
        project['updated_at'] = max(project['updated_at'], conversation['updated_at'])
        project['usage'] = add(project['usage'], conversation['usage'])
        project['analytics'] = combine([project['analytics'], conversation.get('analytics', metrics(complete=False))])
    for project in projects.values():
        project['usage'] = breakdown(project['usage'])
    return sorted(projects.values(), key=lambda p: p['updated_at'], reverse=True)


class Session:
    def __init__(self, fallback):
        self.id = fallback
        self.session_id = fallback
        self.cwd = ''
        self.subagent = False
        self.started = ''
        self.updated = ''
        self.turns = {}
        self.active = None
        self.baseline = None
        self.unassigned = zero()
        self.responses = set()
        self.pending_explicit = zero()
        self.pending_explicit_turns = set()
        self.warnings = set()
        self.line_number = 0
        self.rate_limits = None
        self.compactions = set()
        self.orphan_calls = metrics()
        self.agent_name = None

    def turn(self, tid, timestamp=''):
        if tid not in self.turns:
            self.turns[tid] = dict(id=tid, timestamp=timestamp, prompts={}, usage=zero(),
                                   recorded=False, explicit=False, legacy=zero(), legacy_issues=set(), reasoning_available=False, status='incomplete', issues=set(), source=set(), root_turn_id=None, call_count=0, sampled_calls=0, call_usage=zero(), compactions=0)
        return self.turns[tid]

    def message(self, tid, item, timestamp, authoritative=False):
        t = self.turn(tid, timestamp)
        text = prompt_text(item)
        key = item.get('id') or text
        # UserMessage completion and response_item are two representations of one item.
        if key in t['prompts']:
            if authoritative:
                t['prompts'][key] = text
            return
        if text in t['prompts'].values():
            return
        t['prompts'][key] = text

    def consume(self, r):
        if not isinstance(r, dict) or not isinstance(r.get('payload'), dict):
            return
        self.line_number += 1
        p = r['payload']
        for key in ('id', 'session_id', 'cwd', 'turn_id', 'root_turn_id', 'thread_id', 'response_id', 'timestamp'):
            if p.get(key) is not None and not isinstance(p[key], str):
                self.warnings.add('Malformed records skipped; usage may be incomplete.')
                return
        kind = r.get('type'); typ = p.get('type'); stamp = r.get('timestamp', '')
        if isinstance(stamp, str):
            self.updated = max(self.updated, stamp)
        else:
            stamp = ''
        if kind == 'event_msg' and typ == 'token_count':
            limits = parse_snapshot(p.get('rate_limits'), stamp)
            if limits is not None and (self.rate_limits is None or limits['observed_timestamp'] >= self.rate_limits['observed_timestamp']):
                self.rate_limits = limits
        if kind == 'session_meta':
            new_id = p.get('id') or p.get('session_id')
            if new_id:
                self.id = new_id
            self.session_id = p.get('session_id') or self.id
            self.subagent = isinstance(p.get('source'), dict) and 'subagent' in p['source']
            source = p.get('source')
            sub = source.get('subagent') if isinstance(source, dict) else None
            self.agent_name = (sub.get('other') if isinstance(sub, dict) else None) or ('Internal agent' if self.subagent else 'Main agent')
            self.cwd = p.get('cwd') or self.cwd
            self.started = p.get('timestamp') or stamp
            return
        if kind == 'turn_context':
            self.cwd = p.get('cwd') or self.cwd
            if p.get('turn_id'):
                self.active = p['turn_id']; self.turn(self.active, stamp)
        if kind == 'event_msg' and typ in ('task_started', 'turn_started'):
            tid = p.get('turn_id') or 'legacy-' + str(self.line_number)
            if self.active and self.active != tid:
                old = self.turn(self.active)
                if old['status'] == 'incomplete':
                    old['issues'].add('No completion event before the next turn.')
            self.active = tid; self.turn(tid, stamp)['root_turn_id'] = p.get('root_turn_id')
        if kind == 'response_item' and typ == 'message' and p.get('role') == 'user':
            meta = p.get('internal_chat_message_metadata_passthrough') or {}
            if not isinstance(meta, dict):
                self.warnings.add('Malformed records skipped; usage may be incomplete.'); return
            kinds = meta.get('content_item_kinds')
            text = prompt_text(p)
            if kinds and not any(isinstance(k, str) and k.startswith('user.') for k in kinds):
                return
            if not kinds and text.lstrip().startswith(('<environment_context', '<external_codex_apps_open_page', '<instructions', '<skill', '# AGENTS.md', '<recommended_plugins')):
                return
            tid = meta.get('turn_id') or self.active
            if not tid:
                tid = 'legacy-' + str(self.line_number)
                self.active = tid
            self.message(tid, p, stamp)
        if kind == 'event_msg' and typ == 'user_message':
            tid = p.get('turn_id') or self.active
            text = p.get('message', '')
            if not tid or (self.turn(tid)['prompts'] and text not in self.turn(tid)['prompts'].values()):
                tid = 'legacy-' + str(self.line_number)
            self.active = tid
            self.message(tid, {'content': text}, stamp)
        if kind == 'event_msg' and typ == 'item_completed':
            item = p.get('item') or {}
            if item.get('type') == 'UserMessage':
                tid = p.get('turn_id') or self.active
                if tid:
                    self.message(tid, item, stamp, True)
        if kind == 'event_msg' and typ in ('task_complete', 'turn_complete', 'turn_aborted'):
            tid = p.get('turn_id') or self.active
            if tid:
                self.turn(tid, stamp)['status'] = 'interrupted' if typ == 'turn_aborted' else 'completed'
            if tid == self.active:
                self.active = None
        if kind == 'token_usage_record':
            self.explicit(p, stamp)
        if kind == 'event_msg' and typ == 'token_count':
            self.snapshot(p.get('info'), stamp)
        if kind == 'compacted':
            key = p.get('window_id') or p.get('compaction_response_id') or (stamp, r.get('ordinal'))
            if key not in self.compactions:
                self.compactions.add(key)
                tid = p.get('turn_id') or self.active
                if tid:
                    self.turn(tid, stamp)['compactions'] += 1
            # Replacement history is replayed context, not new prompts or calls.
            latest = p.get('latest_token_usage_record')
            if isinstance(latest, dict):
                self.explicit(latest, stamp)

    def explicit(self, p, stamp):
        if p.get('thread_id') and p['thread_id'] != self.id:
            self.warnings.add('Inherited usage for another conversation omitted.')
            return
        rid = p.get('response_id')
        if rid and rid in self.responses:
            return
        usage = counter(p.get('usage')); cumulative = counter(p.get('turn_token_usage'))
        if usage is None and cumulative is None:
            self.warnings.add('Invalid or missing explicit usage counters.')
            if p.get('turn_id'):
                self.turn(p['turn_id'], stamp)['issues'].add('A usage record has invalid or missing counters.')
            return
        if rid:
            self.responses.add(rid)
        if usage is not None:
            self.pending_explicit = add(self.pending_explicit, usage)
        tid = p.get('turn_id')
        self.pending_explicit_turns.add(tid)
        if rid:
            if tid:
                t = self.turn(tid, stamp)
                t['call_count'] += 1
                if usage is not None:
                    t['sampled_calls'] += 1
                    t['call_usage'] = add(t['call_usage'], usage)
            else:
                self.orphan_calls = combine([self.orphan_calls, metrics(1, int(usage is not None), usage['input_tokens'] if usage else 0, complete=False)])
        if not tid:
            # Explicit records without IDs cannot be assigned based on proximity.
            self.unassigned = add(self.unassigned, usage or cumulative)
        else:
            t = self.turn(tid, stamp)
            if not t['explicit']:
                t['usage'] = zero()
                t['source'].clear()
            t['explicit'] = True
            t['root_turn_id'] = p.get('root_turn_id') or t['root_turn_id']
            if cumulative is not None:
                if delta(cumulative, t['usage']) is not None:
                    t['usage'] = cumulative
                elif cumulative != t['usage']:
                    t['issues'].add('Turn counter decreased or conflicted; retained the earlier lower bound.')
            elif rid:
                t['usage'] = add(t['usage'], usage)
            else:
                t['issues'].add('Per-call usage without response ID cannot be deduplicated.')
                return
            t['recorded'] = True; t['source'].add('explicit turn/response records')
            if 'cached_input_tokens' not in (p.get('turn_token_usage') or p.get('usage') or {}):
                t['issues'].add('Cached-input breakdown is missing; displayed zero is a lower bound.')
            t['reasoning_available'] |= 'reasoning_output_tokens' in (p.get('usage') or p.get('turn_token_usage') or {})
        # Explicit thread counters and legacy UI counters diverge after compaction.
        # Keep their ledgers separate; never subtract across these two streams.

    def snapshot(self, info, stamp):
        if not isinstance(info, dict):
            return
        total = counter(info.get('total_token_usage'))
        if total is None:
            self.warnings.add('Missing cumulative token counters; usage cannot be reconstructed.'); return
        last = counter(info.get('last_token_usage'))
        pending = self.pending_explicit
        pending_turns = self.pending_explicit_turns
        self.pending_explicit = zero()
        self.pending_explicit_turns = set()
        if self.baseline is None:
            # A non-zero first snapshot can include inherited/forked history.
            self.baseline = total
            if last == total and self.active:
                change = total
            else:
                self.warnings.add('Inherited initial cumulative history omitted to avoid counting replayed usage.')
                if last is not None and self.active and delta(total, last) is not None:
                    t = self.turn(self.active, stamp)
                    t['legacy_issues'].add('Initial cumulative baseline missing; only the last recorded call is recoverable.')
                    change = last
                else:
                    return
        else:
            change = delta(total, self.baseline)
            self.baseline = total
            if change is None or counter(change) is None:
                self.warnings.add('Cumulative counters reset; uncertain interval omitted.')
                if self.active:
                    self.turn(self.active)['legacy_issues'].add('Counter reset; usage is a lower bound.')
                return
        if not any(change.values()):
            return
        if self.active:
            # A late snapshot can mirror an explicitly identified earlier turn.
            # Never move that known usage onto the newly active prompt.
            if pending_turns and pending_turns != {self.active}:
                remaining = delta(change, pending)
                if remaining is None:
                    self.warnings.add('Snapshot crossed explicit turn boundaries; uncertain usage omitted.')
                    return
                change = remaining
                if not any(change.values()):
                    return
            t = self.turn(self.active, stamp)
            t['legacy'] = add(t['legacy'], change)
            if not t['explicit']:
                t['usage'] = t['legacy'].copy(); t['recorded'] = True
                t['source'].add('cumulative differences')
                if 'cached_input_tokens' not in info['total_token_usage']:
                    t['legacy_issues'].add('Cached-input breakdown is missing; displayed zero is a lower bound.')
            t['reasoning_available'] |= 'reasoning_output_tokens' in info['total_token_usage']
        else:
            # A final UI snapshot can arrive after task_complete. Remove explicit
            # calls already accounted in their own turn before recording orphans.
            remaining = delta(change, pending)
            if remaining is not None:
                self.unassigned = add(self.unassigned, remaining)
                if any(remaining.values()):
                    self.warnings.add('Usage outside a known turn is unassigned.')
            elif any(change.values()):
                self.warnings.add('Unmatched snapshot outside a turn omitted to avoid double counting.')

    def turn_metrics(self, turn):
        complete = (turn['explicit'] and turn['status'] == 'completed' and not turn['issues']
                    and turn['call_count'] > 0 and turn['sampled_calls'] == turn['call_count']
                    and turn['call_usage'] == turn['usage'] and not self.warnings)
        return metrics(turn['call_count'], turn['sampled_calls'], turn['call_usage']['input_tokens'],
                       turn['compactions'], complete=complete)

    def export(self, title=None):
        prompts = []; total = self.unassigned.copy(); unattributed = self.unassigned.copy()
        for t in self.turns.values():
            total = add(total, t['usage'])
            ambiguous = len(t['prompts']) != 1
            if ambiguous:
                unattributed = add(unattributed, t['usage'])
            for text in t['prompts'].values():
                issues = sorted(t['issues'] | (t['legacy_issues'] if not t['explicit'] else set()))
                if 'Malformed records skipped; usage may be incomplete.' in self.warnings:
                    issues.append('Malformed records in this file; reported usage may be incomplete.')
                if ambiguous:
                    issues.append('Multiple prompts share this turn; usage cannot be split reliably. Turn usage is included in unassigned totals.')
                quality = 'unavailable' if ambiguous or not t['recorded'] else ('exact' if t['status'] == 'completed' and not issues else 'incomplete')
                prompts.append(dict(turn_id=t['id'], timestamp=t['timestamp'], prompt=text, preview=' '.join(text.split())[:150],
                                    status=t['status'], quality=quality, usage=breakdown(t['usage']) if t['recorded'] and not ambiguous else None,
                                    reasoning_available=t['reasoning_available'], sources=sorted(t['source']), notes=issues,
                                    analytics=None if ambiguous else self.turn_metrics(t)))
        prompts.sort(key=lambda t: t['timestamp'])
        analytics = combine([self.orphan_calls] + [self.turn_metrics(t) for t in self.turns.values()])
        analytics['compactions'] = len(self.compactions)
        agents = [dict(id=self.id, name=self.agent_name or ('Internal agent' if self.subagent else 'Main agent'),
                       usage=breakdown(total), analytics=analytics, usage_quality='unavailable' if not any(t['recorded'] for t in self.turns.values()) and not any(self.unassigned.values()) else 'incomplete' if self.warnings or any(t['status'] != 'completed' or t['issues'] or (not t['explicit'] and t['legacy_issues']) for t in self.turns.values()) else 'recorded')]
        return dict(id=self.id, session_id=self.session_id, title=title or (prompts[0]['preview'][:80] if prompts else 'Untitled conversation'),
                    project=Path(self.cwd).name if self.cwd else 'Unknown project', cwd=self.cwd, started_at=self.started,
                    updated_at=self.updated, usage=breakdown(total), unassigned_usage=breakdown(unattributed),
                    turn_count=len(prompts), prompts=prompts, warnings=sorted(self.warnings), analytics=analytics, agents=agents)


class FileCache:
    def __init__(self, path):
        self.path = path
        self.offset = 0
        self.signature = None
        self.session = Session(path.stem)
        self.malformed = 0
        self.pending = False
        self.reads = 0

    def update(self):
        stat = self.path.stat()
        sig = (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns)
        if sig == self.signature:
            return
        if self.signature and (sig[:2] != self.signature[:2] or stat.st_size < self.offset or
                               (stat.st_size == self.signature[2] and sig != self.signature)):
            self.offset = 0; self.session = Session(self.path.stem); self.malformed = 0
        with self.path.open('rb') as f:
            f.seek(self.offset)
            while True:
                line = f.readline()
                if not line:
                    self.pending = False; break
                if not line.endswith(b'\n'):
                    self.pending = True; break
                self.offset = f.tell()
                try:
                    self.session.consume(json.loads(line))
                except (ValueError, TypeError, KeyError, AttributeError):
                    self.malformed += 1
                    self.session.warnings.add('Malformed records skipped; usage may be incomplete.')
        self.signature = sig
        self.reads += 1


class Monitor:
    def __init__(self, roots=None):
        self.home = Path(os.environ.get('CODEX_HOME', Path.home() / '.codex')).expanduser()
        self.roots = [Path(p).expanduser() for p in roots] if roots else [self.home / 'sessions', self.home / 'archived_sessions']
        self.files = {}
        self.lock = threading.Lock()
        self.data = dict(conversations=[], refreshed_at=None, errors=[])
        self.index_signature = None
        self.titles = {}

    def refresh(self):
        with self.lock:
            errors = []; found = set()
            for root in self.roots:
                if not root.exists():
                    continue
                try:
                    for path in root.rglob('*.jsonl'):
                        path = path.resolve()
                        if path in found:
                            continue
                        found.add(path)
                        cached = self.files.setdefault(path, FileCache(path))
                        try:
                            cached.update()
                        except OSError as e:
                            errors.append(f'Cannot read {path.name}: {e.strerror}')
                except OSError as e:
                    errors.append(f'Cannot scan {root.name}: {e.strerror}')
            self.files = {p: c for p, c in self.files.items() if p in found}
            index = self.home / 'session_index.jsonl'
            try:
                stat = index.stat(); sig = (stat.st_size, stat.st_mtime_ns)
                if sig != self.index_signature:
                    titles = {}
                    with index.open() as f:
                        for line in f:
                            try:
                                r = json.loads(line)
                                if isinstance(r, dict) and isinstance(r.get('thread_name'), str):
                                    titles[r['id']] = r['thread_name']
                            except (ValueError, KeyError):
                                continue
                    self.titles = titles; self.index_signature = sig
            except FileNotFoundError:
                pass
            except OSError:
                errors.append('Conversation title index cannot be read.')
            # Identical archived/active copies must never count twice. Prefer the most complete copy.
            sessions = {}
            for c in self.files.values():
                s = c.session
                if s.id not in sessions or c.offset > sessions[s.id].offset:
                    sessions[s.id] = c
            convs = self.conversations(sessions)
            convs.sort(key=lambda c: c['updated_at'], reverse=True)
            totals = zero()
            for c in convs:
                totals = add(totals, c['usage'])
            projects = project_totals(convs)
            self.data = dict(analytics=combine(c['analytics'] for c in convs), conversations=convs, projects=projects, project_count=len(projects), usage=breakdown(totals), conversation_count=len(convs),
                             turn_count=sum(c['turn_count'] for c in convs), refreshed_at=now(), errors=errors,
                             directories=[str(r) for r in self.roots], file_count=len(self.files),
                             malformed_records=sum(c.malformed for c in self.files.values()),
                             pending_files=sum(c.pending for c in self.files.values()),
                             rate_limits=allowance_snapshot(c.session.rate_limits for c in self.files.values()))
            return self.data

    def conversations(self, sessions):
        exported = {sid: c.session.export(self.titles.get(sid)) for sid, c in sessions.items()}
        children = set()
        for sid, cache in sessions.items():
            child = cache.session
            if not child.subagent or child.session_id == sid or child.session_id not in sessions:
                continue
            parent_id = child.session_id
            visited = {sid}
            while sessions[parent_id].session.subagent and parent_id not in visited:
                visited.add(parent_id)
                next_id = sessions[parent_id].session.session_id
                if next_id not in sessions or next_id in visited:
                    break
                parent_id = next_id
            if parent_id in visited:
                continue
            parent = exported[parent_id]
            children.add(sid)
            parent['usage'] = breakdown(add(parent['usage'], exported[sid]['usage']))
            parent['analytics'] = combine([parent['analytics'], exported[sid]['analytics']])
            parent['agents'].extend(exported[sid]['agents'])
            parent['updated_at'] = max(parent['updated_at'], exported[sid]['updated_at'])
            unassigned = child.unassigned.copy()
            for t in child.turns.values():
                matches = [p for p in parent['prompts'] if p['turn_id'] == t['root_turn_id']]
                if len(matches) != 1:
                    unassigned = add(unassigned, t['usage'])
                    continue
                prompt = matches[0]
                prompt['analytics'] = combine([prompt.get('analytics') or metrics(complete=False), child.turn_metrics(t)])
                if not t['recorded']:
                    if t['status'] != 'completed' and prompt['quality'] == 'exact':
                        prompt['quality'] = 'incomplete'
                        prompt['notes'].append('An internal agent has no final usage record.')
                    continue
                # If a parent prompt has no own usage, agent usage is only a lower bound.
                if prompt['usage'] is None:
                    prompt['quality'] = 'incomplete'
                    prompt['notes'].append('Only linked internal-agent usage is available for this prompt.')
                prompt['usage'] = breakdown(add(prompt['usage'] or zero(), t['usage']))
                prompt['agent_usage'] = breakdown(add(prompt.get('agent_usage', zero()), t['usage']))
                prompt['sources'] = sorted(set(prompt['sources']) | {'linked internal-agent records'})
                prompt['reasoning_available'] |= t['reasoning_available']
                if t['status'] != 'completed' or t['issues'] or (not t['explicit'] and t['legacy_issues']):
                    prompt['quality'] = 'incomplete'
                    prompt['notes'].append('Linked internal-agent usage may be incomplete.')
            parent['unassigned_usage'] = breakdown(add(parent['unassigned_usage'], unassigned))
            if any(unassigned.values()):
                parent['warnings'].append('Some internal-agent usage has no unique originating prompt.')
            parent['warnings'] = sorted(set(parent['warnings']) | child.warnings)
        return [c for sid, c in exported.items() if sid not in children]

    def snapshot(self, detail=None):
        with self.lock:
            if detail is not None:
                return next((c for c in self.data['conversations'] if c['id'] == detail), None)
            return dict(self.data, conversations=[dict({k: v for k, v in c.items() if k not in ('prompts', 'agents')}, project_id=os.path.normpath(c['cwd']) if c['cwd'] else '') for c in self.data['conversations']])
