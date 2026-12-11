<div align="center">

# agent-trace

**Traces for every Claude Code session, skill and plugin eval, built from the logs already on your disk**<br>
per-request spans · token and latency waterfall · skill / MCP / sub-agent rollups · OpenTelemetry export · plugin-eval tracing

[![tests](https://github.com/hvp004/agent-trace/actions/workflows/tests.yml/badge.svg)](https://github.com/hvp004/agent-trace/actions/workflows/tests.yml)
[![Release](https://img.shields.io/badge/release-v0.2.0-3fb950?logo=github&logoColor=white)](https://github.com/hvp004/agent-trace/releases/tag/agent-trace--v0.2.0)

![Claude Code](https://img.shields.io/badge/Claude_Code-plugin-D97757?logo=claude&logoColor=white)
![OpenTelemetry](https://img.shields.io/badge/OpenTelemetry-GenAI_semconv-425CC7?logo=opentelemetry&logoColor=white)
![claude plugin eval](https://img.shields.io/badge/claude_plugin_eval-with_vs_without-8A2BE2)
![Local-first](https://img.shields.io/badge/local--first-no_backend-1B3139)
![Privacy](https://img.shields.io/badge/privacy-metadata_only-3fb950)
<br>
![Python](https://img.shields.io/badge/Python-3.8%2B-3776AB?logo=python&logoColor=white)
![Dependencies](https://img.shields.io/badge/dependencies-stdlib_only-3fb950)
![Tests](https://img.shields.io/badge/tested_with-unittest-0A9EDC)
![CI](https://img.shields.io/badge/CI-Linux_%C2%B7_macOS_%C2%B7_Windows-2088FF?logo=githubactions&logoColor=white)
![License](https://img.shields.io/badge/license-MIT-D4AF37)

</div>

agent-trace rebuilds what happened in a session, request by request. It shows each API call with its latency, tokens, cache use and thinking time, each tool call with its duration and errors, and each sub-agent nested where it ran. It also tells you which skill, plugin or MCP server caused each request. It works on sessions you've already had, with no setup, no account and nothing to install besides Python.

**Works with OpenTelemetry.** `--otlp` exports any session as a standard OpenTelemetry trace, so you can open it in a tracing tool you already use. See [Works with](#works-with).

<picture>
  <source media="(prefers-color-scheme: light)" srcset="docs/images/waterfall-light.png">
  <img alt="HTML waterfall of a session: turn rows as a duration bar chart; turn 7 expanded into requests, an Agent call running a web-fetch sub-agent, Grep and Bash calls (one hatched as waited on you), outlined as the critical path; side cards list the selected span and the slowest turns" src="docs/images/waterfall-dark.png">
</picture>

## Index
1. [Quick start](#quick-start)
2. [What you can ask it](#what-you-can-ask-it)
3. [Commands](#commands)
4. [Works with](#works-with)
5. [Privacy](#privacy)
6. [How it works](#how-it-works)
   - [Data sources](#data-sources)
   - [Linking records into spans](#linking-records-into-spans)
   - [The span model](#the-span-model)
   - [Cost without a price table](#cost-without-a-price-table)
   - [Rollups](#rollups)
   - [The waterfall page](#the-waterfall-page)
   - [The Markdown report](#the-markdown-report)
   - [Plugin evals](#plugin-evals)
   - [OpenTelemetry export](#opentelemetry-export)
   - [Connectors: CSV, JSON Lines, DuckDB, Iceberg, your own](#connectors-csv-json-lines-duckdb-iceberg-your-own)
   - [Limits](#limits)
7. [Development](#development)
8. [License](#license)

## Quick start

1. **Install** it from inside Claude Code:

   ```
   /plugin marketplace add hvp004/agent-trace
   /plugin install agent-trace@agent-trace
   ```

2. **Ask about the session you're in.** Type this like a prompt:

   ```
   /agent-trace:trace
   ```

3. **Open the timeline** with `/agent-trace:trace --html`. It writes a page to `~/.claude/agent-trace/` and prints the path.

Needs Python 3.8 or newer, standard library only. Works on macOS, Linux and Windows. Nothing runs in the background, and agent-trace reads only the logs Claude Code already keeps.

**Don't have Python?** Claude Code doesn't need it, so you might not. Without it, the commands tell you so and show the install step for your system:

| System | Install |
|---|---|
| macOS | `xcode-select --install` (Apple's command line tools include Python 3), or `brew install python` |
| Windows | the installer from [python.org](https://www.python.org/downloads/), with "Add python.exe to PATH" ticked |
| Debian, Ubuntu | `sudo apt install python3` |
| Fedora | `sudo dnf install python3` |

Restart Claude Code afterwards so it finds the new Python.

**Or use Trace Lite, which needs no Python.** [Trace Lite](plugins/agent-trace-lite#readme) (`/plugin install agent-trace-lite@agent-trace`) is an instructions-only version: Claude counts the log's records with its own Grep tool and reports requests, tool calls and errors, tokens and cost per model, and which skills, plugins, MCP servers and sub-agents ran. It gives totals only, and the counting costs tokens; this full version computes everything locally and adds latency, per-skill cost, the waterfall, reports, OpenTelemetry export and eval tracing.

### No logs yet? Try the demo

`docs/demo/make_demo_logs.py` writes three synthetic sessions with every feature in them: skills, an MCP server, a sub-agent, approval waits, a compaction, API and tool errors, and cost records. Every example on this page was made from them, and the scripts run on them directly, outside Claude Code:

```
git clone https://github.com/hvp004/agent-trace && cd agent-trace
python docs/demo/make_demo_logs.py demo-logs
python plugins/agent-trace/scripts/rollup.py --root demo-logs --all-projects
python plugins/agent-trace/scripts/tracer.py --root demo-logs --session 7d3e --html demo.html
```

## What you can ask it

agent-trace adds three slash commands to Claude Code. After you [install](#quick-start) it, type one in a Claude Code session, the same way you'd type a prompt. It reads the logs for the folder you're working in, and Claude shows the result with a few notes.

| Your question | Type this in Claude Code |
|---|---|
| Which skill, MCP server or sub-agent eats my tokens? | `/agent-trace:rollup` |
| Where did this session's time and money go? | `/agent-trace:trace` |
| What happened in one turn, step by step? | `/agent-trace:trace --turn 8` |
| Can I see the session as a timeline? | `/agent-trace:trace --html` |
| Can I keep a report, or paste it into a PR? | `/agent-trace:trace --md` |
| What does my plugin's eval score cost? | `/agent-trace:eval-trace eval.json` |
| Can I see it in my own tracing tool? | `/agent-trace:trace --otlp` |

Every flag is listed under [Commands](#commands). The examples below come from the [demo logs](#no-logs-yet-try-the-demo) (synthetic sessions), not from anyone's real usage.

**Which skill (or MCP server, or sub-agent) eats my tokens?** Type:

```
/agent-trace:rollup --all-projects
```

It looks back 7 days (`--days 30` for more). Without `--all-projects` it covers only the folder you're working in.

```
Rollup · all projects · last 7 days · 3 sessions · 135 requests · 6.6M in / 94k out · $5.45 API-equivalent
+ $0.09 in background calls the log doesn't itemize (2% of logged cost; likely the permission classifier, titles and summaries).
Top skill by cost: dataviz · 11.3% of cost · 855k in · 15k out · 17 requests

Skills
                       calls      p50      p95       in      out      cost   share  errors
  (no skill)             103     5.8s    19.9s     4.9M      69k     $4.37   80.1%       3
  dataviz                 17     6.5s    18.2s     855k      15k     $0.62   11.3%       0
  pdf                     15     5.9s    24.8s     859k      10k     $0.47    8.6%       0

MCP servers (calls = tool calls; tokens = requests after their results)
                       calls      p50      p95       in      out      cost   share  errors
  weather                  4     0.8s     1.8s     250k     2.1k     $0.13    2.4%       0
```

**Where did this session's time and money go?** Type:

```
/agent-trace:trace
```

It summarizes the newest session in this folder (usually the one you're in; pick another with `--session <id>`). It lists the slowest turns, the costliest requests, the slowest tool calls and the errors. `--turn N` shows one turn as a tree (turn N starts with your Nth prompt; the summary labels everything with its turn number), `--html` writes the waterfall page above, and `--md` saves the summary as a Markdown report.

```
Costliest requests
  turn 8 · claude-opus-5-5 · 4.4s · 94k in · 130 out · $0.752      ← a cache rewrite after compaction, not output
Slowest tool calls
  turn 2 · AskUserQuestion · 1m 33s · waited on you
  turn 7 · Bash · 26.7s · waited on you                           ← you approved it by hand
```

**What does my plugin's eval score cost?** First run the eval in a terminal and keep its traces, then type the command in Claude Code:

```
claude plugin eval <your-plugin> --keep-temp --json eval.json   # in a terminal
/agent-trace:eval-trace eval.json                               # in Claude Code
```

It compares each case with and without the plugin:

```
Case shout-bye (with 2 runs / without 2 runs)
                       with      without   delta
  score                1.00         0.00   +1.00
  duration             2.4s         1.3s   +1.1s (+81%)
  cost              $0.0499      $0.0442   +$0.0057 (+13%)
  tokens in             22k          11k   +11k (+103%)
```

**Can I see it in my own tracing tool?** `/agent-trace:trace --otlp` writes a standard OpenTelemetry trace, and `--otlp-endpoint http://localhost:4318` sends it to a collector. [Works with](#works-with) lists where it can go. This is optional; agent-trace doesn't need any of them.

## Commands

```
/agent-trace:trace                        # summary of the newest session in this folder
/agent-trace:trace --session <id>         # any session; an id prefix is fine
/agent-trace:trace --turn 6               # turn 6 (your 6th prompt and all it caused) as a span tree
/agent-trace:trace --html                 # + the waterfall page  (~/.claude/agent-trace/<session>.html)
/agent-trace:trace --md                   # + a Markdown report   (~/.claude/agent-trace/<session>.md)
/agent-trace:trace --otlp                 # + an OpenTelemetry file (~/.claude/agent-trace/<session>.otlp.json)
/agent-trace:trace --otlp-endpoint http://localhost:4318   # + send it to a collector you run
/agent-trace:trace --export csv           # + the spans through a connector: csv, jsonl, duckdb, iceberg, otlp or your own
/agent-trace:trace --list-exporters       # every connector, with its default location
/agent-trace:rollup                       # this folder, last 7 days
/agent-trace:rollup --days 30 --all-projects --top 0
/agent-trace:rollup --html                # + the rollup page (~/.claude/agent-trace/rollup.html) and every session's waterfall
/agent-trace:eval-trace eval.json --cleanup                # after: claude plugin eval <plugin> --keep-temp --json eval.json
```

The scripts also run on their own and print JSON with `--format json`: `plugins/agent-trace/scripts/tracer.py`, `rollup.py` and `evaltrace.py`.

## Works with

Every output is a plain file or plain text, so it goes where you already work:

| Where | How |
|---|---|
| An OpenTelemetry Collector, Jaeger, Grafana Tempo, or anything else that accepts OTLP/JSON over HTTP | `/agent-trace:trace --otlp-endpoint http://localhost:4318` sends the session as one trace |
| Hosted services that need an API key, such as Honeycomb, Grafana Cloud or Arize Phoenix | Send to a local [OpenTelemetry Collector](https://opentelemetry.io/docs/collector/), which adds the key and forwards the trace. agent-trace sends no keys. |
| Any OpenTelemetry tool, later | `--otlp` writes the trace to a file (`~/.claude/agent-trace/<session>.otlp.json`) |
| GitHub PRs and issues, wikis, notes | `--md` writes a Markdown report that renders there |
| Any browser, offline | `--html` writes one self-contained page |
| Scripts and notebooks | `--format json` on `tracer.py`, `rollup.py` and `evaltrace.py` |
| Spreadsheets, pandas, DuckDB, Spark | `--export csv` or `--export jsonl`: one row per span |
| SQL across all your sessions | `--export duckdb` (needs `pip install duckdb`) collects every session in one `spans` table |
| A lakehouse: Spark, Trino, Snowflake and other Iceberg engines | `--export iceberg` (needs `pip install "pyiceberg[sql-sqlite,pyarrow]"`) writes an Apache Iceberg table |
| Anything else | a connector you write: one Python file, see [docs/CONNECTORS.md](docs/CONNECTORS.md) |

The OpenTelemetry output follows the GenAI semantic conventions and is checked against the OTLP/JSON encoding rules in the tests, not against each tool. Span names and attributes are listed under [OpenTelemetry export](#opentelemetry-export).

## Privacy

- **Metadata only by default:** names, timings, token counts, errors. Prompt text and sub-agent descriptions appear only with `--content`, in every output.
- **Session names:** the summary, the waterfall and the Markdown report show the session's name in brackets after its id, as Claude Code's session list shows it (your `/rename` title, else the one Claude Code generated). It's a short summary of what you were doing, so check it before sharing a page. The OpenTelemetry export leaves it out.
- Reads `~/.claude/projects` and never writes to it. Output files go to `~/.claude/agent-trace/` or to a path you give.
- No network use, except `--otlp-endpoint`, which sends to the URL you name.

## How it works

agent-trace reads the logs Claude Code already writes, links their records into spans, and builds every output from that one span tree. This section covers each step, the choices behind it and the limits.

```mermaid
flowchart LR
  subgraph disk["On your disk (read-only)"]
    L["~/.claude/projects/&lt;project&gt;/&lt;session&gt;.jsonl"]
    SA["&lt;session&gt;/subagents/agent-*.jsonl + .meta.json"]
    CS["cost-state records"]
    EV["claude plugin eval --keep-temp<br/>eval.json + out/trace.jsonl"]
  end
  L --> P[parse]
  SA --> P
  P --> K["link<br/>api-request ↔ response<br/>tool_use ↔ tool_result<br/>Agent call ↔ sub-agent log"]
  K --> T["span tree<br/>session › turn › request · tool · sub-agent · event"]
  CS --> F["fit per-model prices"]
  EV --> E["stream-json parser"] --> T
  T --> S["summary · tree"]
  T --> R["rollups"]
  F --> R
  T --> H["HTML waterfall"]
  T --> M["Markdown report"]
  T --> O["OTLP/JSON"]
  T --> C["eval comparison"]
```

### Data sources

Claude Code writes one JSON-lines log per session under `~/.claude/projects/<project folder>/`. The project folder is the working directory with every non-alphanumeric character replaced by `-`. Sub-agents get their own logs in `<session>/subagents/`, with a `.meta.json` next to each.

| Record | Fields used | Gives |
|---|---|---|
| `api-request` | `id`, `timestamp` | when a request was sent |
| `assistant` | `requestRef` (→ `api-request.id`), `timestamp`, `message.id`, `message.usage`, `model`, `stop_reason`, `thinkingDurationMs`, `apiError*` | response time, tokens, thinking time, API errors |
| `assistant` | `attributionSkill`, `attributionPlugin`, `attributionMcpServer` / `Tool`, `attributionAgent` | which skill, plugin, MCP server or sub-agent caused the request |
| `assistant` content `tool_use` | `id`, `name` (`mcp__server__tool` for MCP) | tool spans |
| `user` content `tool_result` | `tool_use_id`, `is_error`, `timestamp`; `permissionDecision`; `toolUseResult` durations | tool end, outcome, approval waits, self-reported durations |
| `user` (typed prompts) | `turnOrigin`, `isMeta`, `isCompactSummary` | which prompts are real turns |
| `system` `compact_boundary` | `compactMetadata` | compaction events |
| `cost-state` | `totalCostUSD`, per-model `modelUsage` | session cost; input to the price fit |
| `subagents/*.meta.json` | `toolUseId`, `agentType`, `model`, `spawnDepth` | which tool call started a sub-agent |

Timestamps are UTC with millisecond precision. Records of any other type are counted as "other" and never cause a failure. The log format isn't a public API and can change between Claude Code versions, so the parser reads defensively.

### Linking records into spans

```mermaid
sequenceDiagram
  participant U as user record
  participant Q as api-request
  participant A as assistant records
  participant T as tool_result
  U->>Q: typed prompt opens turn N
  Q->>A: requestRef = api-request.id (request span: sent → last record)
  A->>T: tool_use.id = tool_result.tool_use_id (tool span)
  Note over A,T: Agent / Task call: .meta.json toolUseId → sub-agent log, nested under the tool span
```

- **Requests.** A response streams in as several `assistant` records that share a `message.id`. agent-trace groups them, so tokens are counted once per message. The request span runs from its `api-request` record to the last streamed record. On real logs, 100% of assistant records link to an `api-request`. When one doesn't, the span starts at the first record and is marked approximate.
- **Tools.** A tool span runs from the record holding the `tool_use` block to the `tool_result` with the same id. If you approved the call by hand (`permissionDecision.source = user_temporary`), or it was `AskUserQuestion`, the span is marked *waited on you*. That time is yours, not the tool's, so rollups leave it out of latency.
- **Sub-agents.** Each `.meta.json` names the `toolUseId` of the `Agent` / `Task` call that started it. The sub-agent's own log becomes a sub-tree under that tool span, with its own requests, tools and nested sub-agents at any depth.
- **Turns.** A turn starts at a prompt you typed and holds every span until the next one. Text that Claude Code injects as a user message (skill bodies, compaction summaries, task notifications, system reminders) is not a turn.

### The span model

| Span | From → to | Attributes |
|---|---|---|
| session | first → last record | totals; cost from `cost-state` when logged |
| turn | a prompt you typed → its last span | (prompt text only with `--content`) |
| request | `api-request` sent → last streamed record | model, tokens (uncached, cache read, cache write 5 m / 1 h), thinking time, stop reason, skill / plugin / MCP server that caused it, API errors |
| tool | `tool_use` → `tool_result` | tool, MCP server and tool, error, waited on you, the tool's own reported duration |
| sub-agent | under the call that started it | agent type, model |
| event | compaction boundary | trigger, tokens before |

### Cost without a price table

Cost is **API-equivalent**: what the same tokens would cost on the API. On a subscription plan nothing extra is billed.

Prices aren't hard-coded. Claude Code writes `cost-state` records that hold a session's cost and its token counts per model and token type. agent-trace collects those records across all sessions and solves for each model's price per token type by least squares: uncached input, output, cache read, 5-minute and 1-hour cache writes, web searches. On real logs the fit is exact, with zero residual. A fit that misses any recorded cost by more than 1% is rejected. A model that never appears in a `cost-state` record has no price: its tokens still count, and its cost is marked `*`.

**Background cost.** A session's recorded cost is usually higher than the sum of its logged requests: by 6% on a typical session and up to 32% on one. The difference is calls the log doesn't record as requests, most likely the auto-mode permission classifier, titles and summaries. agent-trace reports it as a separate "background" amount instead of spreading it over skills, and shows cost shares as shares of the itemized cost.

### Rollups

`/agent-trace:rollup` groups every span in range by skill, plugin, MCP server, sub-agent, model and tool. Each row shows calls, p50 / p95 latency, tokens in and out, cost, cost share and errors. The headline line names the costliest skill.

With `--html` it also writes a rollup page: every session in range, newest first, with its id and name, start time, duration, turns, requests, tool calls and failures, sub-agents, tokens and cost. Click a column to sort or type to filter. Each session id links to that session's waterfall, written next to the page (`--no-waterfalls` skips them). Below the sessions come the same tables as the text rollup, each with a cost-share bar. A session row covers the whole session, while the totals and tables count only activity inside the range.

- **Skills** come from `attributionSkill`, not from `Skill` tool calls. Slash-command plugin skills never appear as tool calls, but they do set the attribution. Requests with no skill active roll up as `(no skill)`.
- **MCP servers** combine two sources. Calls, latency and errors come from `mcp__server__tool` tool spans. Tokens and cost come from requests that ran *after* that server's results (`attributionMcpServer`). The two spellings of a server name (`claude.ai Gmail` and `claude_ai_Gmail`) map to one row.
- **Sub-agents:** calls and durations of sub-agent spans, plus the tokens of every request inside them.

### The waterfall page

`/agent-trace:trace --html` writes one self-contained page per session to `~/.claude/agent-trace/<session>.html`.

- **Two time scales.** Turn rows form a bar chart of turn durations. Inside an opened turn, bars use that turn's own timeline. A single session-wide axis would squash every bar to a sliver whenever there are hours of idle time between prompts.
- **Critical path.** Walking back from the end of a turn, it repeatedly takes the span that ended last before the current point. The result is the chain of spans that decided when the turn finished. Parallel calls that finished early drop off it, and it continues into sub-agents. Claude Code turns are mostly sequential, so most spans are on the path.
- **Controls:** expand / collapse all; toggles for requests, tools, sub-agents and events; errors only; critical path only; skill and MCP-server filters; name search; a details panel; slowest turns and the 10 costliest requests (click to jump). `#turn=N` opens a turn directly.
- The data is embedded as JSON and escaped so it can't break out of its script tag. The page loads nothing from the network. Dark by default with a light toggle; readable at phone width.

### The Markdown report

`/agent-trace:trace --md` writes the session summary to `~/.claude/agent-trace/<session>.md`, or to a path you give, so you can keep it, diff it or paste it into a PR or issue. The terminal summary still prints.

- **Same numbers as the summary**, laid out as tables: slowest turns, costliest requests, slowest tool calls, errors, then rollups per skill, plugin, MCP server, sub-agent, model and tool (top 10 each).
- **The full span tree** sits at the end in a collapsed `<details>` block, so the report stays short when rendered.
- Names and text in table cells are escaped, so a `|` or `*` in a tool name or prompt can't break a table. Prompts show up only with `--content`.

### Plugin evals

`claude plugin eval` runs each case with the plugin and against a no-plugin baseline, then reports scores. `/agent-trace:eval-trace` adds what the score costs.

```mermaid
flowchart LR
  A["claude plugin eval ./plugin<br/>--keep-temp --json eval.json"] --> B["eval.json<br/>score · cost · tracePath per run"]
  B --> C["each run's out/trace.jsonl<br/>(SDK stream-json)"]
  C --> D["same span tree"]
  B --> E["per case: with vs without + deltas"]
  D --> E
  E --> F["--cleanup: delete the kept<br/>claude-eval-* folders"]
```

- Eval runs don't write session logs. Each run writes `out/trace.jsonl` in a temporary `claude-eval-*` folder that the eval deletes when the run ends, unless you pass `--keep-temp`. Its path is recorded as `tracePath` in the result.
- The trace uses the SDK stream-json format. Sub-agent messages carry `parent_tool_use_id`, which nests them under their tool call. There are no `api-request` records, so a request's start is the previous event's time (approximate).
- In stream-json, a message's `usage` is a snapshot taken mid-stream, and output counts come out low. Run totals (tokens, duration, API time) therefore come from the trace's final `result` record, which matches Claude Code's own totals exactly.
- Without traces, the comparison falls back to the eval's own numbers (score, cost, whole-second durations, turns) and says which numbers are missing.
- `--cleanup` deletes only folders named `claude-eval-<id>`, directly inside the temp directory, that this result points to. The eval warns that those folders can hold files the agent wrote, so agent-trace reads only `out/trace.jsonl`.

### OpenTelemetry export

agent-trace needs nothing besides Python. For people who already use an OpenTelemetry tool (Jaeger, Phoenix, Grafana Tempo, Honeycomb, …), `--otlp` writes the session as one OTLP/JSON `ExportTraceServiceRequest`. `--otlp-endpoint URL` POSTs it to `<URL>/v1/traces`.

| Span | OpenTelemetry name | Key attributes |
|---|---|---|
| session | `session <id>` | `session.id`; the trace id is the session UUID, so re-exports land on the same trace |
| turn | `turn N` | compactions become span events |
| request | `chat <model>` (CLIENT) | `gen_ai.operation.name=chat`, `gen_ai.provider.name=anthropic`, `gen_ai.request.model`, `gen_ai.usage.*`, `agent_trace.cost_usd`, `agent_trace.skill` |
| tool | `execute_tool <tool>` | `gen_ai.tool.name`, `gen_ai.tool.call.id`, error status |
| sub-agent | `invoke_agent <agent>` | `gen_ai.agent.name` |

Token counts follow the GenAI conventions, where `gen_ai.usage.input_tokens` **includes** cache reads and writes. The cache counts are also given as `gen_ai.usage.cache_read.input_tokens` and `gen_ai.usage.cache_creation.input_tokens`. Anthropic's `input_tokens` is the uncached part only, so a direct copy would undercount cached requests by about 99%. That uncached count is kept as `agent_trace.usage.uncached_input_tokens`. Anything without a convention is under `agent_trace.*`. The GenAI conventions are still in Development status, so names may change.

`--otlp-endpoint` sends plain OTLP/HTTP JSON with no auth headers. For a backend that needs an API key, or that accepts only protobuf, point it at a local [OpenTelemetry Collector](https://opentelemetry.io/docs/collector/) and let the Collector add the key and forward the trace.

Span ids are deterministic. The output is checked against the OTLP/JSON encoding rules in the tests (hex ids, nanosecond strings, value types, parent links, a single root), and the send against a stand-in local collector, with no extra dependencies.

### Connectors: CSV, JSON Lines, DuckDB, Iceberg, your own

`--export FORMAT[=PATH]` runs a connector. Every tabular connector writes the same flat table, one row per span, with timing, tokens, cost, errors, turn, model and what caused the span. Span ids match the OpenTelemetry export, so outputs join.

| Connector | Writes | Needs |
|---|---|---|
| `csv`, `jsonl` | one file per session | nothing |
| `otlp` | the OTLP/JSON file, same as `--otlp` | nothing |
| `duckdb` | table `spans` in `~/.claude/agent-trace/traces.duckdb`, every session | `pip install duckdb` |
| `iceberg` | Iceberg table `agent_trace.spans` in `~/.claude/agent-trace/iceberg/` with a SQLite catalog | `pip install "pyiceberg[sql-sqlite,pyarrow]"` |

The core stays standard-library only. DuckDB and Iceberg load their library only when asked; without it, that export is skipped with the install command. Database connectors replace a session's rows on re-export, so nothing is counted twice.

A connector is one Python file in `~/.claude/agent-trace/exporters/`, about 20 lines with a working example included. [docs/CONNECTORS.md](docs/CONNECTORS.md) has the column list, SQL examples and how to write one.

### Limits

- The log format is internal to Claude Code and can change. Unknown record types are counted, not fatal. Tests use synthetic logs, plus checks against real ones.
- Time spent inside a tool is known only from its call and result timestamps (plus a self-reported duration for a few tools).
- Background calls (the permission classifier, titles, summaries) appear only as a cost total, because the log doesn't itemize them.
- Eval traces have no request-sent records, so per-request latency in evals is approximate. Run totals are exact.
- Rollups read every session in range on each run. That takes seconds for months of logs, and there's no cache yet.

## Development

```
python -m unittest discover -s tests -v
```

CI runs the tests on Linux, Windows and macOS with Python 3.8–3.13. See [CHANGELOG.md](CHANGELOG.md).

Sibling project: [agent-retro](https://github.com/hvp004/agent-retro) scores sessions for friction and suggests CLAUDE.md fixes.

## License

MIT
