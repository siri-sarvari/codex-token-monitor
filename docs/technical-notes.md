# Codex Token Monitor

A small, private dashboard for token consumption across local Codex conversations and individual user prompts. Python 3.9+ and the standard library are sufficient; there are no third-party dependencies, API keys, external assets, or telemetry.

## Start and stop

From this project directory, create the environment once if it does not already exist:

```sh
python3 -m venv .venv
```

Start the application:

```sh
.venv/bin/python main.py
```

Open **http://localhost:8765**. Stop with **Ctrl+C** in Terminal. The server binds only to `127.0.0.1:8765` and reports a helpful error if the port is occupied. Nothing is installed globally and no service starts automatically.

## Dashboard

The overview shows input, cached input, non-cached input, output, total tokens, cache hit rate, conversations, and user prompts. Search titles and projects or sort by recent activity, title, or total consumption. Select a conversation and expand a prompt to inspect its full text, reasoning tokens, sources, and accounting status. Click #, Input, Cached, Uncached, Output, or Total in the prompt table to sort; click again to reverse. Prompt tables default to # descending: the newest prompt appears first, including prompts without usage. Missing usage stays last when sorting token columns. Sorting is remembered per conversation while the page is open, including during live updates; expanded prompts remain expanded. Dark mode follows your system preference initially and can be toggled.

The backend checks for new and modified files every three seconds. The browser also polls every three seconds; an update can take up to roughly six seconds to appear. Refresh forces a scan immediately. Unchanged files are not read again; growing files are read from the last complete JSONL line. Truncated, replaced, or same-size rewritten files are rebuilt. An unfinished trailing line waits for its newline. No database or persistent usage cache is created.

## Usage by project

Choose **Projects** beside the search field to view input, cached input, output, total tokens, conversations, and user prompts grouped by project. Search projects or sort by most recent activity, total tokens, or name. Select a project to see its conversations and scoped summary cards; **All projects** returns to the project list. Selecting a conversation still opens its individual prompts. Project totals update with the existing live polling.

A project is the normalized full working-directory path recorded for a conversation. Paths with the same folder name remain separate; conversations without a directory appear under **Unknown project**. Internal-agent usage is already included in parent conversation totals before aggregation. Each conversation is assigned to its latest recorded directory; usage is not split across directories when a conversation changes working directory. Worktrees at different paths remain separate projects.

## Calls, context, agents, and compaction

Overview, project summaries, and conversation details show recorded model calls, average input tokens per call, recorded compactions, and compactions per 100 user prompts. Prompt rows add sortable **Calls** and **Avg input / call** columns. The **Main agent and sub-agents** table above each conversation's prompts separates the main agent and linked internal-agent sessions, showing input, cached input, uncached input, cache hit rate, output, and total tokens. Those agent rows sum to the conversation total; they are not extra usage to add again.

Calls are uniquely identified `token_usage_record.response_id` values with usable call or turn counters. Repeated records, legacy UI snapshots, and compaction replay records do not add extra calls. Calls without per-response usage contribute to the recorded call count but not to the average. Legacy cumulative-only records cannot establish a reliable call count. **≥** means a lower bound; **—** means unavailable. Running/interrupted turns and missing records make counts incomplete. Averages marked **sampled** describe only the calls with usable per-response input records. Cached tokens are included in average input; this is submitted context size, not the model's maximum context capacity. Project/global averages are weighted by the number of sampled calls.

Compactions count canonical `compacted` events, deduplicated by window/compaction response identity (or record timestamp and ordinal when those IDs are absent). `response_item.compaction` and `ContextCompaction` UI items are alternate representations and are not counted again. Logs lacking canonical events may underreport compactions. Frequencies use all visible user prompts as the denominator, and include linked agents' recorded compactions. Usage and call counts shared by several user messages in one turn remain unassigned to the individual messages. Metrics update through the existing file cache and polling; no new dependencies or services are used.

## Remaining usage allowance

The Live/Updated status line also shows the last recorded remaining Codex allowance for each available usage window (for example 5-hour and weekly). It uses general `codex` rate-limit snapshots from the logs, independently of conversation token totals: remaining = 100 − used percentage, bounded to 0–100%. The newest timestamp wins across active and archived files. Model-specific limit buckets are not mixed into this display.

Hover over a percentage for its capture and reset times. Readings older than 15 minutes are labelled **stale**. After a recorded reset time passes, the display says **awaiting update** until Codex writes a newer snapshot; it never assumes the allowance refilled. Missing or invalid snapshots show **Usage limits unavailable**. The dashboard polls files, not a live account API, so its refresh time is distinct from the allowance capture time. Logs cannot identify account switches reliably; the newest recorded general allowance is used.

## Files read

- `~/.codex/sessions/**/*.jsonl`
- `~/.codex/archived_sessions/**/*.jsonl`
- `~/.codex/session_index.jsonl` for conversation titles; otherwise the first prompt provides a short title.

If `CODEX_HOME` is already set in the launch environment, it replaces `~/.codex`. The application does not change Codex configuration. Files are opened read-only. It retains user prompts and accounting metadata in memory, and ignores assistant/tool contents. Prompt contents are returned only by the selected conversation API, not the overview API. Closing the process clears its cache.

## Accounting

The parser was developed against actual local desktop rollout records, including `session_meta`, `task_started`, `turn_context`, `UserMessage` item completions, `token_usage_record`, legacy `token_count` snapshots, `task_complete`, `turn_aborted`, and `compacted` records.

- A conversation is identified by `session_meta.id`. A distinct `session_id` can link an internal agent to its parent; it is not used to collapse unrelated thread IDs blindly.
- Explicit usage records are deduplicated by response ID and use cumulative `turn_token_usage` snapshots for that turn. If those snapshots are absent, uniquely identified per-response `usage` values are summed. Multiple calls and tools remain part of the same turn.
- Older logs use differences between successive `total_token_usage` snapshots. Repeated snapshots contribute zero. Explicit records take precedence for a turn; the two representations are never summed together. Their cumulative streams are tracked separately because observed counters diverge after compaction.
- A trustworthy initial snapshot equal to `last_token_usage` establishes a fresh baseline. Inherited initial history is omitted to avoid counting replayed/forked consumption; only a recoverable last call is retained as an incomplete lower bound. Counter decreases establish a new baseline and mark affected legacy usage incomplete; the uncertain interval is omitted.
- Compaction replacement history is context replay, not fresh prompts. Its latest explicit usage record is considered once. Records explicitly attributed to another thread are omitted as inherited usage.
- Internal-agent usage is included in its parent conversation and attributed only when `session_id` and `root_turn_id` identify one parent prompt. Otherwise it remains unassigned. Missing parent logs leave the agent as a separate discovered session. Internal agent requests do not inflate the parent user-prompt count.
- Cached input is included in input, and reasoning output is included in output. **Total = input + output**, **non-cached input = input − cached**, and **cache hit rate = cached / input × 100**. Recorded `total_tokens` fields are not blindly trusted as the sum: some observed context-related snapshots use different semantics.

**Exact** means exact reported usage for a completed turn with recoverable attribution. **Incomplete** means recorded usage is a lower bound, for example a running/interrupted turn, a counter reset, or damaged records. **Unavailable** means there are no usable usage events or no safe way to split usage among prompts. The application does not estimate tokens from text.

## Limitations

Codex's private rollout schema can change. Unreported calls, voice/audio processing without usage records, deleted logs, and missing historical baselines cannot be reconstructed. Context compaction costs are counted only when present as usable usage records. A completed turn means all *recorded* usage is available; logs cannot prove that the provider reported every call.

Some turns contain multiple user messages (for example steering while processing). The logs give one shared turn counter, so each message remains visible but its individual usage is unavailable. That turn's tokens remain in conversation totals as unassigned. This is preferable to inventing a split. Replayed historical prompts are not parsed from compaction replacement text.

Conversation totals include recoverable unattributed usage and therefore may exceed the sum of visible prompt rows. They are recorded consumption, not bills, account quota percentages, or unique context length. An unreadable file or malformed record is reported in the dashboard. A growing file with earlier content also rewritten can require a restart to rebuild; the expected Codex writer appends records.

The dashboard contains private local prompt text. Anyone who can access this machine's loopback port can read it while the process runs. The server rejects foreign Host headers, serves no remote resources, and provides no log-writing endpoints.

## Tests

```sh
.venv/bin/python -m unittest discover -s tests -v
```

The tests cover arithmetic, explicit and cumulative records, multiple calls/turns/conversations, duplicated events, mixed counter streams, compaction, internal agents, malformed and partial JSONL, interrupted/missing usage, incremental scanning, and HTTP behavior. Tests use temporary synthetic logs and never write to real Codex logs.

JSON endpoints: `/api/overview`, `/api/conversations/<conversation-id>`, and `/api/refresh` (read-only rescan). No frontend build step is needed.
