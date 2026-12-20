'use strict';
const $ = id => document.getElementById(id);
const fmt = n => new Intl.NumberFormat().format(n);
const esc = text => String(text ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const date = s => s ? new Date(s).toLocaleString() : 'Unknown';
let overview, selected = null, busy = false, lastDetail = '', currentDetail = null;
let overviewView = 'conversations', projectFilter = null;
const promptSorts = new Map();
const defaultPromptSort = {column: 'number', direction: 'desc'};
try { document.body.className = localStorage.getItem('theme') || ''; } catch (_) {}
$('theme').onclick = () => {const dark = document.body.classList.contains('dark') || (!document.body.classList.contains('light') && matchMedia('(prefers-color-scheme:dark)').matches); document.body.className = dark ? 'light' : 'dark'; try {localStorage.setItem('theme', document.body.className);} catch (_) {}};
function cards(usage, extra = []) {
  const metrics = [['Total tokens', fmt(usage.total_tokens)], ['Input tokens', fmt(usage.input_tokens)], ['Cached input', fmt(usage.cached_input_tokens)], ['Non-cached input', fmt(usage.non_cached_input_tokens)], ['Output tokens', fmt(usage.output_tokens)], ['Cache hit rate', usage.cache_hit_percentage.toFixed(1) + '%'], ...extra];
  return metrics.map(([label, value]) => `<div class="card"><div class="label">${label}</div><div class="value">${value}</div></div>`).join('');
}
function callCount(analytics) {
  if (!analytics || (!analytics.model_calls && !analytics.calls_complete)) return '—';
  return `${analytics.calls_complete ? '' : '≥'}${fmt(analytics.model_calls)}`;
}
function averageInput(analytics) {
  if (analytics?.average_input_tokens == null) return '—';
  return fmt(Math.round(analytics.average_input_tokens));
}
function usageMetrics(analytics, prompts) {
  if (!analytics) return '';
  const frequency = prompts ? fmt(Math.round(analytics.compactions / prompts * 1000) / 10) : '—';
  return `<div><span class="label">Recorded model calls</span><strong>${callCount(analytics)}</strong></div><div title="Average input tokens across ${fmt(analytics.sampled_calls)} uniquely identified calls with usage records; includes cached input. This is not context-window capacity."><span class="label">Avg input / call${analytics.calls_complete ? '' : ' (sampled)'}</span><strong>${averageInput(analytics)}</strong></div><div><span class="label">Recorded compactions</span><strong>${fmt(analytics.compactions)}</strong></div><div><span class="label">Compactions / 100 prompts</span><strong>${frequency}</strong></div>`;
}
function agentTable(agents) {
  return `<h2>Main agent and sub-agents</h2><p class="footnote">Each row shows only that agent's own consumption. Conversation totals above include the main agent and all linked sub-agents. Uncached = input − cached.</p>${(agents || []).length === 1 ? '<p class="small">No linked sub-agent sessions were found in the available logs.</p>' : ''}<div class="table-wrap"><table class="agent-table"><thead><tr><th>Agent</th><th>Calls</th><th>Input</th><th>Cached</th><th>Uncached</th><th>Cache hit</th><th>Output</th><th>Total</th></tr></thead><tbody>${(agents || []).map(agent => `<tr><td>${esc(agent.name)}<div class="small">${esc(agent.id)}</div><span class="badge">${esc(agent.usage_quality)}</span></td><td>${callCount(agent.analytics)}</td><td>${fmt(agent.usage.input_tokens)}</td><td>${fmt(agent.usage.cached_input_tokens)}</td><td>${fmt(agent.usage.non_cached_input_tokens)}</td><td>${agent.usage.cache_hit_percentage.toFixed(1)}%</td><td>${fmt(agent.usage.output_tokens)}</td><td>${fmt(agent.usage.total_tokens)}</td></tr>`).join('')}</tbody></table></div>`;
}
function renderOverview() {
  const data = overview;
  const projects = data.projects || [];
  const scope = projectFilter === null ? null : projects.find(p => p.id === projectFilter);
  const projectView = overviewView === 'projects';
  $('stats').innerHTML = cards(scope?.usage || data.usage, [['Conversations',fmt(scope?.conversation_count ?? data.conversation_count)],['User prompts',fmt(scope?.turn_count ?? data.turn_count)]]);
  $('usage-metrics').innerHTML = usageMetrics(scope?.analytics || data.analytics, scope?.turn_count ?? data.turn_count);
  $('overview-title').textContent = projectView ? 'Projects' : scope ? `${scope.project} conversations` : 'Conversations';
  $('counts').textContent = projectView ? `${projects.length} projects · grouped by recorded working directory` : scope ? `${scope.cwd || 'No project directory recorded'} · ${scope.conversation_count} conversations` : `${data.file_count} local session files · active and archived`;
  $('view-conversations').setAttribute('aria-pressed', String(!projectView));
  $('view-projects').setAttribute('aria-pressed', String(projectView));
  $('clear-project').hidden = projectFilter === null;
  $('search').placeholder = projectView ? 'Search projects…' : 'Search title or project…';
  $('search').setAttribute('aria-label', projectView ? 'Search projects' : 'Search conversations');
  $('sort').setAttribute('aria-label', projectView ? 'Sort projects' : 'Sort conversations');
  const q = $('search').value.toLowerCase();
  const rows = (projectView ? projects : data.conversations)
    .filter(c => projectView || projectFilter === null || c.project_id === projectFilter)
    .filter(c => `${c.title || ''} ${c.project} ${c.cwd}`.toLowerCase().includes(q));
  const sort = $('sort').value;
  rows.sort((a,b) => sort === 'total' ? b.usage.total_tokens-a.usage.total_tokens : sort === 'title' ? (a.title || a.project).localeCompare(b.title || b.project) : b.updated_at.localeCompare(a.updated_at));
  $('overview-columns').innerHTML = `<tr><th>${projectView ? 'Project' : 'Conversation'}</th><th>${projectView ? 'Conversations' : 'Project'}</th><th>Turns</th><th>Compactions</th><th>Input</th><th>Cached</th><th>Output</th><th><button id="sort-total">Total ↕</button></th></tr>`;
  $('sort-total').onclick = () => {$('sort').value = 'total'; renderOverview();};
  $('conversations').innerHTML = rows.map(c => `<tr><td><button class="link" ${projectView ? 'data-project' : 'data-id'}="${esc(c.id)}">${esc(projectView ? c.project : c.title)}</button><div class="small">${esc(projectView ? c.cwd || 'No directory recorded' : date(c.updated_at))}</div></td><td${projectView ? '' : ` title="${esc(c.cwd)}"`}>${projectView ? fmt(c.conversation_count) : esc(c.project)}</td><td>${fmt(c.turn_count)}</td><td>${fmt(c.analytics?.compactions ?? 0)}</td><td>${fmt(c.usage.input_tokens)}</td><td>${fmt(c.usage.cached_input_tokens)}</td><td>${fmt(c.usage.output_tokens)}</td><td><strong>${fmt(c.usage.total_tokens)}</strong></td></tr>`).join('');
  $('empty').hidden = !!rows.length;
  $('empty').textContent = data.conversations.length ? (projectView ? 'No projects match this search.' : 'No conversations match this search or project.') : `No session logs found. Reading: ${data.directories.join(', ')}. New sessions will appear automatically.`;
}
function renderDetail(c) {
  const saved = [...$('detail').querySelectorAll('details[open]')].map(el => el.dataset.key);
  const sort = promptSorts.get(c.id) || defaultPromptSort;
  const html = JSON.stringify({conversation: c, sort});
  if (html === lastDetail) return;
  lastDetail = html;
  currentDetail = c;
  const focusedColumn = document.activeElement?.dataset.promptSort;
  const occurrences = new Map();
  const rows = c.prompts.map((prompt, index) => {
    const occurrence = occurrences.get(prompt.turn_id) || 0;
    occurrences.set(prompt.turn_id, occurrence + 1);
    return {prompt, number: index + 1, key: JSON.stringify([c.id, prompt.turn_id, prompt.timestamp, occurrence])};
  });
  rows.sort((a, b) => {
    if (sort.column === 'number') return (a.number - b.number) * (sort.direction === 'asc' ? 1 : -1);
    const sortValue = prompt => sort.column === 'model_calls' ? (prompt.analytics && (prompt.analytics.model_calls || prompt.analytics.calls_complete) ? prompt.analytics.model_calls : null) : sort.column === 'average_input_tokens' ? prompt.analytics?.average_input_tokens : prompt.usage?.[sort.column];
    const av = sortValue(a.prompt), bv = sortValue(b.prompt);
    if (av == null || bv == null) return av == null && bv == null ? a.number - b.number : av == null ? 1 : -1;
    return (av - bv) * (sort.direction === 'asc' ? 1 : -1) || a.number - b.number;
  });
  const header = (column, label) => {
    const active = sort.column === column;
    const direction = active ? (sort.direction === 'asc' ? 'ascending' : 'descending') : 'none';
    const arrow = active ? (sort.direction === 'asc' ? '↑' : '↓') : '↕';
    return `<th scope="col" aria-sort="${direction}"><button type="button" data-prompt-sort="${column}" aria-label="Sort by ${label}">${label} <span aria-hidden="true">${arrow}</span></button></th>`;
  };
  const orderLabel = sort.column === 'number' ? (sort.direction === 'asc' ? 'Oldest first' : 'Newest first') : 'Sorted by token usage';
  $('detail').innerHTML = `<button class="back" id="back">← All conversations</button><h2>${esc(c.title)}</h2><div class="meta">${esc(c.project)} · ${esc(c.cwd)}<br>Conversation: ${esc(c.id)}<br>Session: ${esc(c.session_id)}<br>Started ${esc(date(c.started_at))} · Last activity ${esc(date(c.updated_at))}</div><div class="stats">${cards(c.usage, [['User prompts', fmt(c.turn_count)],['Unassigned tokens',fmt(c.unassigned_usage.total_tokens)]])}</div><div class="usage-metrics">${usageMetrics(c.analytics, c.turn_count)}</div>${c.warnings.map(w => `<p class="notes">${esc(w)}</p>`).join('')}${c.unassigned_usage.total_tokens ? '<p class="notes">Some recorded usage cannot be assigned to an individual prompt. It is included in conversation totals.</p>' : ''}${agentTable(c.agents)}<div class="section-head prompt-heading"><h2>User prompts</h2><span class="small">${orderLabel} · expand a prompt for its breakdown</span></div><div class="table-wrap"><table class="prompt-table"><thead><tr>${header('number', '#')}<th scope="col">User prompt</th>${header('model_calls', 'Calls')}${header('average_input_tokens', 'Avg input / call')}${header('input_tokens', 'Input')}${header('cached_input_tokens', 'Cached')}${header('non_cached_input_tokens', 'Uncached')}${header('output_tokens', 'Output')}${header('total_tokens', 'Total')}</tr></thead><tbody>${rows.map(({prompt: p, number, key}) => `<tr><td>${number}</td><td><details data-key="${esc(key)}"><summary>${esc(p.preview)}<br><span class="badge ${esc(p.quality)}">${esc(p.quality)}</span><span class="badge ${esc(p.status)}">${esc(p.status)}</span></summary><pre>${esc(p.prompt)}</pre><div class="small">${esc(date(p.timestamp))} · Turn ${esc(p.turn_id)}</div>${p.usage ? `<div class="breakdown metrics"><span>Non-cached: ${fmt(p.usage.non_cached_input_tokens)}</span><span>Cache hit: ${p.usage.cache_hit_percentage.toFixed(1)}%</span>${p.agent_usage ? `<span>Includes internal agents: ${fmt(p.agent_usage.total_tokens)} tokens</span>` : ''}<span>Reasoning output: ${p.reasoning_available ? fmt(p.usage.reasoning_output_tokens) : 'not recorded'}</span></div><div class="small">Source: ${esc(p.sources.join(', '))}</div>` : '<p class="notes">Usage unavailable: no safely attributable token records.</p>'}${p.quality === 'incomplete' ? '<p class="notes">Recorded tokens so far; unreported or interrupted calls may be missing.</p>' : ''}${p.analytics ? `<div class="breakdown">${fmt(p.analytics.sampled_calls)} calls with input samples · ${fmt(p.analytics.compactions)} recorded compactions. ${p.analytics.calls_complete ? '' : 'Call counts may be incomplete; averages use the recorded call samples only.'}</div>` : '<p class="notes">Call metrics cannot be assigned uniquely to this prompt.</p>'}${p.notes.map(n => `<p class="notes">${esc(n)}</p>`).join('')}</details></td><td title="Uniquely identified recorded responses; ≥ marks an incomplete count.">${callCount(p.analytics)}</td><td title="Average input tokens over calls with usable per-response usage.">${averageInput(p.analytics)}${p.analytics?.sampled_calls && !p.analytics.calls_complete ? '<div class="small">sampled</div>' : ''}</td>${['input_tokens','cached_input_tokens','non_cached_input_tokens','output_tokens','total_tokens'].map(k => `<td>${p.usage ? fmt(p.usage[k]) : '—'}</td>`).join('')}</tr>`).join('')}</tbody></table>${!c.prompts.length ? '<p class="empty">No user prompts recorded in this session.</p>' : ''}</div><p class="footnote">Exact means exact recorded usage for a completed turn. Incomplete values are lower bounds. When several prompts share a turn, their usage remains unassigned. Calls count uniquely identified responses with usable usage; ≥ indicates a lower bound. Average input includes cached tokens.</p>`;
  for (const el of $('detail').querySelectorAll('details')) el.open = saved.includes(el.dataset.key);
  if (focusedColumn) $('detail').querySelector(`[data-prompt-sort="${focusedColumn}"]`)?.focus({preventScroll: true});
  $('back').onclick = () => {selected = null; location.hash = ''; $('detail').hidden = true; $('overview').hidden = false;};
}
$('detail').onclick = event => {
  const button = event.target.closest('[data-prompt-sort]');
  if (!button || !currentDetail || currentDetail.id !== selected) return;
  const previous = promptSorts.get(currentDetail.id) || defaultPromptSort;
  const column = button.dataset.promptSort;
  const direction = previous.column === column ? (previous.direction === 'asc' ? 'desc' : 'asc') : 'asc';
  promptSorts.set(currentDetail.id, {column, direction});
  renderDetail(currentDetail);
};
async function get(path) { const response = await fetch(path, {cache:'no-store'}); if (!response.ok) throw new Error(`Local server returned ${response.status}.`); return response.json(); }
function renderAllowance(limits) {
  const element = $('allowance');
  if (!limits?.windows?.length) {
    element.textContent = '· Usage limits unavailable';
    element.title = 'No usable general Codex usage-limit snapshot in the local session logs.';
    return;
  }
  element.removeAttribute('title');
  element.innerHTML = limits.windows.map(window => {
    const expired = window.status === 'expired';
    const stale = window.status !== 'fresh';
    const value = expired ? 'awaiting update' : `${Number(window.remaining_percent.toFixed(1))}%${stale ? ' (stale)' : ''}`;
    const reset = window.resets_at ? date(new Date(window.resets_at * 1000).toISOString()) : 'not recorded';
    const hint = `Last recorded ${date(limits.observed_at)}. Reset: ${reset}. ${expired ? 'The recorded reset time has passed; waiting for a new log snapshot.' : 'Last-known account allowance; not calculated from conversation token totals.'}`;
    return `<span class="allowance-item${stale ? ' allowance-stale' : ''}" title="${esc(hint)}">· ${esc(window.label)} remaining: ${esc(value)}</span>`;
  }).join('');
}
async function refresh(force = false) {
  if (busy) return;
  busy = true;
  try {
    overview = await get(force === true ? '/api/refresh' : '/api/overview'); renderOverview();
    if (selected) renderDetail(await get('/api/conversations/' + encodeURIComponent(selected)));
    $('updated').textContent = `Live · Updated ${date(overview.refreshed_at)}`;
    renderAllowance(overview.rate_limits);
    const problems = [...overview.errors];
    if (overview.malformed_records) problems.push(`${overview.malformed_records} malformed records skipped; totals may be incomplete.`);
    if (overview.pending_files) problems.push(`${overview.pending_files} file(s) have an unfinished line; waiting for the writer.`);
    $('error').textContent = problems.join('\n'); $('error').hidden = !problems.length;
  } catch (e) { $('error').hidden = false; $('error').textContent = `${e.message} Check that the Python server is running. Retrying automatically.`; }
  finally { busy = false; }
}
$('conversations').onclick = event => {
  const project = event.target.closest('[data-project]');
  if (project) {projectFilter = project.dataset.project; overviewView = 'conversations'; $('search').value = ''; renderOverview(); return;}
  const button = event.target.closest('[data-id]'); if (button) {selected = button.dataset.id; lastDetail = ''; location.hash = encodeURIComponent(selected); $('overview').hidden = true; $('detail').hidden = false; refresh();}};
$('search').oninput = renderOverview; $('sort').onchange = renderOverview;
$('view-conversations').onclick = () => {overviewView = 'conversations'; projectFilter = null; renderOverview();};
$('view-projects').onclick = () => {overviewView = 'projects'; projectFilter = null; renderOverview();};
$('clear-project').onclick = () => {overviewView = 'projects'; projectFilter = null; $('search').value = ''; renderOverview();};
$('refresh').onclick = () => refresh(true);
window.addEventListener('hashchange', () => {selected = decodeURIComponent(location.hash.slice(1)) || null; $('overview').hidden = !!selected; $('detail').hidden = !selected; lastDetail = ''; refresh();});
selected = decodeURIComponent(location.hash.slice(1)) || null; $('overview').hidden = !!selected; $('detail').hidden = !selected;
refresh(); setInterval(refresh, 3000);
