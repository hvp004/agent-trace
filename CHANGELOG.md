# Changelog

## Unreleased

### Added
- **Connectors** (`scripts/exporters/`): `/agent-trace:trace --export FORMAT[=PATH]` writes the session's spans in any format, and `--list-exporters` lists them.
  - Built in: `otlp` (same as `--otlp`), `jsonl` and `csv` (standard library), plus `duckdb` (a `spans` table that collects every session) and `iceberg` (an Apache Iceberg table with a local SQLite catalog).
  - DuckDB and Iceberg are optional. They import their library only when used; if it's missing, the export is skipped with the install command, and the rest still runs. The core still needs nothing but Python.
  - Every tabular connector gets the same flat rows, one per span, with ids matching the OTLP export. Re-exporting a session replaces its rows.
  - Your own connector is one Python file in `~/.claude/agent-trace/exporters/` (or `$AGENT_TRACE_EXPORTERS`). A broken or failing connector is reported, never fatal. Guide: `docs/CONNECTORS.md`; example: `docs/examples/exporters/sqlite_exporter.py`.
  - `tests/test_exporters.py`: the stdlib formats, user connectors and failure handling run everywhere; the DuckDB and Iceberg round trips run when those libraries are installed.
- **Trace Lite 0.1.0** (`plugins/agent-trace-lite`, `/agent-trace-lite:trace`): an instructions-only plugin in the same marketplace, for the Claude directory. Claude counts one session's log records with its own Grep, Glob and Read tools. It reports prompts, requests, tool calls and failures, tokens and cost per model, API and tool time, tool calls by kind, and which skills, plugins, MCP servers and sub-agents ran. It contains no code and no shell.
- `tests/test_lite.py` checks that Trace Lite stays instructions-only, uses only the current conversation, and leaves out text the Claude directory refuses.

- **Session names.** The terminal summary, the waterfall page (header and browser tab), the Markdown report and `--format json` show the session's name in brackets after its id, e.g. `Session 084b8995 (Fix the login bug)`: your `/rename` title, else the one Claude Code generated. The OpenTelemetry export leaves it out.

- **Rollup page.** `/agent-trace:rollup --html` writes `~/.claude/agent-trace/rollup.html`: a sortable, filterable table of every session in range (id and name, start, duration, turns, requests, tool calls and failures, sub-agents, tokens, cost), each linking to its waterfall page written next to it, then the skill, plugin, MCP server, sub-agent, model and tool tables with cost-share bars. Dark by default with a light toggle, offline, one file plus the waterfalls. `--no-waterfalls` writes only the rollup page.

### Changed
- The demo logs are written the way Claude Code writes its own: same field order, compact JSON, LF line endings. Their cost records also carry API, tool and session time. Every number from the full tracer is unchanged.
- **Trace Lite 0.2.0**: describes only the conversation you're in: the main steps, roughly which tools ran, what failed and what was redone. It no longer reads session logs, so it has no tokens, cost, timings or earlier sessions. The Claude directory refused the versions that read logs, and its policy doesn't allow plugins to read chat history. For exact numbers, use the full agent-trace.

### Fixed
- **Trace Lite 0.1.1**: picks the newest session. It assumed Glob lists the newest file first, but Glob can list the oldest first, so the default report could be about the wrong session. It now compares the times of the logs' last records.
- Trace Lite 0.1.1 also drops text the Claude directory's automatic check refused in 0.1.0: install commands, the argument variable and a link to another README. Its counts are unchanged.
- **Trace Lite 0.1.2**: the search for the newest session, added in 0.1.1, could pull prompt text into the conversation from log records that keep text after their time. It now matches only records without any.
- Trace Lite 0.1.2 no longer ends its answers with a note about the full plugin, and its README has three worked examples.

## 0.2.0 — 2026-12-05

Markdown reports, a README built around what to type, and clear help when Python is missing.

### Added
- `/agent-trace:trace --md [PATH]` (`scripts/md_report.py`): the session summary as a Markdown report, written to `~/.claude/agent-trace/<session>.md` by default. It has tables for slowest turns, costliest requests, slowest tool calls, errors and every rollup, plus the full span tree in a collapsed block. Cell text is escaped; prompts appear only with `--content`.
- `rollup.session_summary()`: the summary's numbers as data, shared by the terminal and Markdown output. The terminal summary is unchanged.
- Missing Python: when neither `python3` nor `python` runs (including the Windows Store shortcut and the macOS command-line-tools stub), the slash commands say agent-trace needs Python 3.8+ and give the install step for your system. The README's Quick start has the same table.
- The command scripts check the Python version first, so Python older than 3.8 gets a one-line message instead of a traceback.

### Changed
- README reorganized: Quick start first, then What you can ask it (a question → command table, with the exact command above each example), Commands, a new Works with table (OpenTelemetry destinations, direct or through a Collector), Privacy, and How it works as reference at the end. `--turn N` is explained.

### Fixed
- An ordinary error (such as "no session log found") printed twice from a slash command, because the `python3 … || python …` fallback re-ran the script. The commands now pass a hidden `--exit-zero` flag, so the fallback runs only when `python3` itself can't.

## 0.1.0 — 2026-12-05

First release. Traces for Claude Code sessions and plugin evals, rebuilt from local logs. Python standard library only.

- `/agent-trace:trace`: a session summary, `--turn N` span trees, `--html` waterfall pages and `--otlp` OpenTelemetry export.
- `/agent-trace:rollup`: per skill, plugin, MCP server, sub-agent, model and tool, with prices fitted from your own logs.
- `/agent-trace:eval-trace`: `claude plugin eval` with vs without the plugin, per case.
- Docs: [How it works](README.md#how-it-works) in the README. Plugin icon. The plugin and marketplace manifests pass `claude plugin validate`.
- Demo logs (`docs/demo/make_demo_logs.py`): synthetic sessions to try agent-trace without logs of your own. The README examples and screenshots come from them.

The build steps that made up this release follow.

### Added (step 5: eval-run tracing)
- `/agent-trace:eval-trace [eval.json | results folder] [--cleanup]` (`scripts/evaltrace.py`): compares a `claude plugin eval` run's plugin arm with its no-plugin baseline, per case. It covers score, pass rate, duration, API time, cost, turns, requests, tokens in/out, tool calls, tool errors and skills used, with absolute and % deltas, plus an overall line (mean score; time, cost and tokens summed).
- Parses each run's kept `trace.jsonl` (SDK stream-json) into the same span tree as session logs, with sub-agents nested via `parent_tool_use_id`. Run token totals come from the trace's `result` record, because per-message usage in stream-json is a mid-stream snapshot and undercounts output.
- Falls back to the eval's own numbers when traces were deleted, and says so.
- `--cleanup` removes only the `claude-eval-*` folders in the temp directory that the result points to.

### Added (step 4: OpenTelemetry export)
- `/agent-trace:trace --otlp [PATH]` (`scripts/otlp.py`): the session as one OTLP/JSON `ExportTraceServiceRequest`, written to `~/.claude/agent-trace/<session>.otlp.json` by default.
  - Span names and attributes follow the GenAI semantic conventions: `chat`, `execute_tool`, `invoke_agent`, `gen_ai.*`, with `input_tokens` including cached tokens. Everything else is under `agent_trace.*`.
  - Deterministic ids: the trace id is the session UUID, and span ids are stable across re-exports.
  - Compactions become span events.
- `--otlp-endpoint URL`: send the trace to an OTLP/HTTP collector (opt-in; the only network use). Failures are reported, not fatal.
- No dependencies. Tests check the output against the OTLP/JSON encoding rules (ids, nanosecond strings, value types, parent links, one root) and against a stand-in local collector.

### Added (step 3: HTML waterfall)
- `/agent-trace:trace --html [PATH]` (`scripts/waterfall_html.py`): one self-contained, offline page per session, written to `~/.claude/agent-trace/<session>.html` by default.
  - Turn rows form a duration bar chart; inside a turn, bars use that turn's own timeline.
  - Critical path, computed per turn and continuing into sub-agents.
  - Filters: kind, errors only, critical path only, skill, MCP server, name search. Expand / collapse all.
  - A detail panel, the slowest turns, and the 10 most expensive requests (click to jump). `#turn=N` deep links.
  - Dark by default with a light toggle, readable at phone width.
- README screenshots (`docs/images/waterfall-dark.png`, `-light.png`).

### Added (step 2: rollups)
- `/agent-trace:rollup` (`scripts/rollup.py`): rollups per skill, plugin, MCP server, sub-agent, model and tool over the last N days (this folder or `--all-projects`). Each row has calls, p50/p95 latency, tokens in/out, API-equivalent cost, cost share and errors. A headline line answers "which skill eats my tokens".
- Prices are fitted per model and token type from the user's own `cost-state` records, with no hard-coded price table. Fits that miss a recorded cost by more than 1% are rejected; unpriced models are marked `*`.
- "Background" cost: the recorded session cost minus the itemized requests, i.e. calls the log doesn't record as requests.
- MCP rollups merge tool calls (`mcp__server__tool`) with the tokens of requests caused by that server's results. Both name spellings map to one key.
- Tool latency percentiles leave out human approval waits. `AskUserQuestion` always counts as "waited on you".
- `/agent-trace:trace` now shows a session summary by default (slowest turns, costliest requests, slowest tool calls, errors, rollups); `--turn N` still gives the tree.
- Request spans also carry the 5-minute / 1-hour cache-write split and web-search counts, which pricing needs.

### Added (step 1)
- Trace model and parser (`plugins/agent-trace/scripts/tracer.py`, standard-library Python). Rebuilds a session's span tree from `~/.claude/projects`: session › turn › request / tool / sub-agent / event.
  - Request spans run from the `api-request` record to the last streamed record of the response. They carry model, tokens (deduplicated per message), thinking time, stop reason, the skill / plugin / MCP server that caused them, and API errors.
  - Tool spans run from `tool_use` to `tool_result`. They carry MCP server and tool, errors, a "waited on you" flag for human approvals, and the duration the tool reported itself when there is one.
  - Sub-agents nest under the `Agent` / `Task` call that started them, at any depth.
  - Compaction boundaries appear as events. Unknown record types and bad lines are counted, never fatal.
- `/agent-trace:trace` command: the span tree of the newest session in the current folder, or of `--session <id>`; `--turn N` for one turn; `--format json` for the full model.
- Metadata only by default: prompt text and sub-agent descriptions only with `--content`.
- Unit tests on synthetic sessions; CI on Linux, Windows and macOS (Python 3.8–3.13).
