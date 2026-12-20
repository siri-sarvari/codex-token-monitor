# Codex Token Monitor

A lightweight local dashboard for token usage across your Codex conversations, projects, and individual prompts. Built with Python's standard library and vanilla HTML/CSS/JavaScript. No dependencies or API key required.

## Get started

Requires Python 3.9 or newer. From the project directory:

```sh
python3 -m venv .venv
.venv/bin/python main.py
```

Open [http://localhost:8765](http://localhost:8765). Stop the application with **Ctrl+C** in Terminal. For subsequent runs, just use `.venv/bin/python main.py`.

## What you can see

- Input, cached and uncached input, output, reasoning, and total tokens.
- Usage grouped by conversation or project, with searchable tables.
- Individual prompts, newest first, with sortable usage columns (including uncached input) and expandable details. When sorting usage columns, missing values stay last in either direction.
- Recorded model calls, average input per call, and compaction frequency.
- A main-agent/sub-agent consumption breakdown above each conversation's prompts; agent rows show separate consumption already included in conversation totals.
- Last recorded remaining Codex allowance, when available in the logs.
- Automatic updates, manual refresh, and dark mode.

## Where the data comes from

The app reads existing Codex JSONL files on your machine:

- `~/.codex/sessions/`
- `~/.codex/archived_sessions/`
- `~/.codex/session_index.jsonl` for conversation titles.

If `CODEX_HOME` is set, that directory replaces `~/.codex`. Session files are opened read-only; the app never changes Codex's logs or configuration. New and modified files are checked every three seconds.

## Privacy

**Everything runs locally. The app does not upload or share your conversations or usage data.** There is no telemetry, analytics, remote API, or external frontend resource. The dashboard server listens only on `127.0.0.1:8765`; it is not exposed to your network. The footer's GitHub link is an ordinary link you may choose to open.

Prompts and usage are kept in memory until the process exits. No database or persistent usage cache is created. The dashboard contains private prompt text, so anyone able to access your machine's loopback server can view it while it is running. This repository contains application code and synthetic test records, not your Codex sessions.

## Accounting and limitations

Total tokens = input + output. Cached input is already part of input; reasoning is already part of output. Neither is added twice. The parser deduplicates recorded calls and uses cumulative-counter differences for older logs. Linked internal-agent usage is included in parent totals.

Values are marked **exact**, **incomplete**, or **unavailable** according to the records and attribution available. Missing usage is never guessed from prompt text. Multiple prompts sharing one turn may have usage that cannot be split. Call counts and compactions can be underreported in older logs; average input uses available call samples and is not the model's context capacity. Remaining allowance is a potentially stale log snapshot, not a live account API.

Codex's log format can change. Deleted logs and unreported calls cannot be recovered. Project grouping uses recorded working-directory paths. See [technical notes](docs/technical-notes.md) for parsing details and other limitations.

## Run tests

```sh
.venv/bin/python -m unittest discover -s tests -v
```

Tests use temporary synthetic logs and do not write to real Codex logs.

## License

[0BSD](LICENSE): free to use, copy, modify, and redistribute for any purpose, including commercially, without an attribution requirement. Provided without warranty.

Developed by [siri-sarvari](https://github.com/siri-sarvari) using Codex. An independent project, not affiliated with OpenAI.
