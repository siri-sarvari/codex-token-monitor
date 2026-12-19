import json
import tempfile
import unittest
from pathlib import Path
from codex_parser import FileCache, Monitor, Session


def u(n=100, cached=40, output=10, reasoning=2):
    return dict(input_tokens=n, cached_input_tokens=cached, output_tokens=output, reasoning_output_tokens=reasoning, total_tokens=n+output)


def record(kind, payload):
    return dict(timestamp='2026-10-21T10:00:00Z', type=kind, payload=payload)


def event(typ, **kw):
    return record('event_msg', dict(type=typ, **kw))


def message(text='Hello', tid='a', id='m1'):
    return record('response_item', dict(type='message', role='user', id=id, content=[dict(type='input_text', text=text)], internal_chat_message_metadata_passthrough=dict(turn_id=tid, content_item_kinds=['user.text'])))


def explicit(tid='a', rid='r1', usage=None, cumulative=None):
    return record('token_usage_record', dict(turn_id=tid, response_id=rid, usage=usage or u(), turn_token_usage=cumulative or usage or u(), thread_token_usage=cumulative or usage or u()))


def snapshot(total=None, last=None):
    return event('token_count', info=dict(total_token_usage=total or u(), last_token_usage=last or total or u()))


class ParsingTests(unittest.TestCase):
    def session(self, *records):
        s = Session('fallback')
        for r in records:
            s.consume(r)
        return s.export()

    def start(self):
        return [record('session_meta', dict(id='conversation', session_id='parent', cwd='/projects/test', timestamp='2026-10-21T09:00:00Z')), event('task_started', turn_id='a'), message()]

    def test_explicit_and_mirror_no_double_count(self):
        d = self.session(*self.start(), explicit(), snapshot(), snapshot(), event('task_complete', turn_id='a'))
        self.assertEqual(d['usage']['total_tokens'], 110)
        self.assertEqual(d['prompts'][0]['quality'], 'exact')
        self.assertEqual(d['id'], 'conversation')
        self.assertEqual(d['session_id'], 'parent')

    def test_multiple_calls_duplicate_responses_and_turn_totals(self):
        d = self.session(*self.start(), explicit(), explicit(), snapshot(), explicit(rid='r2', cumulative=u(200,80,20,4)), snapshot(u(200,80,20,4)), event('task_complete', turn_id='a'))
        self.assertEqual(d['usage']['total_tokens'], 220)
        self.assertEqual(d['prompts'][0]['usage']['reasoning_output_tokens'], 4)

    def test_legacy_differences_and_turn_boundaries(self):
        d = self.session(*self.start(), snapshot(), snapshot(), snapshot(u(200,80,20,4)), event('task_complete', turn_id='a'), event('task_started', turn_id='b'), message('Next','b','m2'), snapshot(u(300,120,30,6)), event('task_complete', turn_id='b'))
        self.assertEqual([p['usage']['total_tokens'] for p in d['prompts']], [220,110])
        self.assertEqual(d['usage']['total_tokens'], 330)

    def test_explicit_and_legacy_diverge_after_compaction(self):
        d = self.session(*self.start(), explicit(), snapshot(), record('compacted', {'latest_token_usage_record':explicit(rid='r2', cumulative=u(200,80,20,4))['payload'], 'replacement_history':[message('replayed')['payload']]}), explicit(rid='r3', cumulative=u(300,120,30,6)), snapshot(u(200,80,20,4)), event('task_complete', turn_id='a'))
        self.assertEqual(d['usage']['total_tokens'], 330)
        self.assertEqual(d['turn_count'], 1)
        self.assertEqual(d['prompts'][0]['quality'], 'exact')

    def test_switch_from_legacy_to_explicit_same_turn(self):
        d = self.session(*self.start(), snapshot(), explicit(rid='r2', cumulative=u(200,80,20,4)), snapshot(u(200,80,20,4)))
        self.assertEqual(d['usage']['total_tokens'], 220)

    def test_explicit_turn_id_overrides_active(self):
        d = self.session(*self.start(), event('task_started',turn_id='b'), message('next','b','m2'), explicit(tid='a'))
        self.assertEqual(d['prompts'][0]['usage']['total_tokens'],110)
        self.assertIsNone(d['prompts'][1]['usage'])

    def test_late_snapshot_does_not_move_explicit_usage_to_next_prompt(self):
        d=self.session(*self.start(),event('task_started',turn_id='b'),message('next','b','m2'),explicit(tid='a'),snapshot())
        self.assertEqual(d['usage']['total_tokens'],110)
        self.assertIsNone(d['prompts'][1]['usage'])

    def test_interruption_and_missing(self):
        d = self.session(*self.start(), explicit(), event('turn_aborted',turn_id='a'), event('task_started',turn_id='b'), message('next','b','m2'),event('task_complete',turn_id='b'))
        self.assertEqual(d['prompts'][0]['status'],'interrupted')
        self.assertEqual(d['prompts'][0]['quality'],'incomplete')
        self.assertEqual(d['prompts'][1]['quality'],'unavailable')

    def test_ambiguous_steering_prompts_unassigned(self):
        d = self.session(*self.start(), message('Steering','a','m2'), explicit(), event('task_complete',turn_id='a'))
        self.assertEqual(d['turn_count'],2)
        self.assertTrue(all(p['usage'] is None for p in d['prompts']))
        self.assertEqual(d['unassigned_usage']['total_tokens'],110)

    def test_user_item_dedup_and_environment_filter(self):
        d = self.session(*self.start(), event('item_completed',turn_id='a',item=dict(type='UserMessage',id='m1',content=[dict(text='Hello')])), record('response_item',dict(type='message',role='user',content=[dict(text='<environment_context>hidden</environment_context>')])), explicit())
        self.assertEqual(d['turn_count'],1)

    def test_unattributed_initial_history(self):
        d = self.session(*self.start(), snapshot(u(500,200,50,10),u()), event('task_complete',turn_id='a'))
        self.assertEqual(d['prompts'][0]['usage']['total_tokens'],110)
        self.assertEqual(d['prompts'][0]['quality'],'incomplete')
        self.assertEqual(d['usage']['total_tokens'],110)

    def test_orphan_usage(self):
        d = self.session(explicit(), snapshot())
        self.assertEqual(d['turn_count'],0)
        self.assertEqual(d['unassigned_usage']['total_tokens'],110)

    def test_reset_lower_bound(self):
        d = self.session(*self.start(), snapshot(), snapshot(u(10,4,1,0)), snapshot(u(110,44,11,2)),event('task_complete',turn_id='a'))
        self.assertEqual(d['usage']['total_tokens'],220)
        self.assertEqual(d['prompts'][0]['quality'],'incomplete')

    def test_snapshot_after_completion_is_not_counted_twice(self):
        d = self.session(*self.start(),explicit(),event('task_complete',turn_id='a'),snapshot())
        self.assertEqual(d['usage']['total_tokens'],110)
        self.assertEqual(d['unassigned_usage']['total_tokens'],0)

    def test_per_call_without_turn_snapshot(self):
        call=explicit();call['payload'].pop('turn_token_usage')
        call2=explicit(rid='r2');call2['payload'].pop('turn_token_usage')
        d=self.session(*self.start(),call,call,call2,event('task_complete',turn_id='a'))
        self.assertEqual(d['usage']['total_tokens'],220)

    def test_compaction_latest_record_is_deduplicated(self):
        call=explicit()
        d=self.session(*self.start(),call,record('compacted',{'latest_token_usage_record':call['payload']}))
        self.assertEqual(d['usage']['total_tokens'],110)

    def test_without_reasoning(self):
        usage = dict(input_tokens=100,output_tokens=10,cached_input_tokens=0)
        d = self.session(*self.start(),explicit(usage=usage))
        self.assertFalse(d['prompts'][0]['reasoning_available'])

    def test_legacy_user_message_double_representation(self):
        d = self.session(message(tid=None),event('user_message',message='Hello'),snapshot(),event('task_complete'))
        self.assertEqual(d['turn_count'],1)


class FileTests(unittest.TestCase):
    def test_malformed_partial_append_and_no_historical_reread(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)/'session.jsonl'
            prefix = json.dumps(event('task_started', turn_id='a'))+'\n'+json.dumps(message())+'\n'
            p.write_text(prefix+'garbage\n'+json.dumps(explicit())[:20])
            cache = FileCache(p); cache.update()
            self.assertEqual(cache.malformed,1)
            self.assertTrue(cache.pending)
            self.assertEqual(cache.session.export()['turn_count'],1)
            cache.update(); self.assertEqual(cache.reads,1)
            with p.open('a') as f:
                f.write(json.dumps(explicit())[20:]+'\n')
            cache.update()
            self.assertEqual(cache.session.export()['usage']['total_tokens'],110)
            self.assertFalse(cache.pending)
            p.write_text(json.dumps(record('session_meta',dict(id='new')))+'\n')
            cache.update(); self.assertEqual(cache.session.id,'new')

    def test_multiple_conversations_and_duplicate_archives(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            for name, ident in [('one','a'),('two','b'),('duplicate','a')]:
                records = [record('session_meta',dict(id=ident)),event('task_started',turn_id='a'),message(),explicit()]
                (root/(name+'.jsonl')).write_text(''.join(json.dumps(r)+'\n' for r in records))
            m = Monitor([root]); data=m.refresh()
            self.assertEqual(data['conversation_count'],2)
            self.assertEqual(data['usage']['total_tokens'],220)
            before = [f.reads for f in m.files.values()];m.refresh()
            self.assertEqual(before,[f.reads for f in m.files.values()])
            (root/'two.jsonl').unlink();m.refresh()
            self.assertEqual(m.snapshot()['conversation_count'],1)

    def test_agent_usage_is_attributed_to_originating_prompt(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            parent=[record('session_meta',dict(id='parent')),event('task_started',turn_id='a'),message(),explicit(),event('task_complete',turn_id='a')]
            childcall=explicit(tid='child');childcall['payload']['root_turn_id']='a'
            child=[record('session_meta',dict(id='agent',session_id='parent',source={'subagent':{'other':'guardian'}})),event('task_started',turn_id='child'),message('Agent task','child'),childcall,event('task_complete',turn_id='child')]
            for name,rs in [('parent',parent),('agent',child)]:
                (root/(name+'.jsonl')).write_text(''.join(json.dumps(r)+'\n' for r in rs))
            m=Monitor([root]);d=m.refresh()
            self.assertEqual(d['conversation_count'],1)
            self.assertEqual(d['turn_count'],1)
            prompt=d['conversations'][0]['prompts'][0]
            self.assertEqual(prompt['usage']['total_tokens'],220)
            self.assertEqual(prompt['agent_usage']['total_tokens'],110)
            self.assertEqual(prompt['quality'],'exact')
            self.assertEqual(m.refresh()['usage']['total_tokens'],220)

    def test_valid_json_wrong_shape_is_skipped(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)/'x.jsonl';p.write_text('null\n[]\n'+json.dumps(message())+'\n')
            c=FileCache(p);c.update()
            self.assertEqual(c.session.export()['turn_count'],1)
