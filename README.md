# agent-trace

Local-first traces for Claude Code sessions, skills and eval runs. agent-trace rebuilds a full trace of a session from the logs already on your disk: every API request (tokens in, out and cached, latency, thinking time), every tool call (duration, errors), every sub-agent, and which skill or MCP server caused it.

> **Status: early.** Every planned piece works: session summary, span tree, rollups, HTML waterfall, OpenTelemetry export and eval-run comparison. Docs and a first release are next.

<picture>
  <source media="(prefers-color-scheme: light)" srcset="docs/images/waterfall-light.png">
  <img alt="HTML waterfall of a session: turn rows as a duration bar chart; turn 6 expanded into a request, an Agent call running a web-fetch sub-agent, and a second request, outlined as the critical path; side cards list the slowest turns and most expensive requests" src="docs/images/waterfall-dark.png">
</picture>

`/agent-trace:trace --html` writes this page: one self-contained file per session, offline, dark by default with a light toggle.

## What it shows

**Which skill eats my tokens?** `/agent-trace:rollup` (real output, trimmed):

```
Rollup · all projects · all time · 44 sessions · 3534 requests · 982.4M in / 3.9M out · $368.75 API-equivalent
+ $7.06 in background calls the log doesn't itemize (2% of logged cost; likely the permission classifier, titles and summaries). Shares below are of the itemized $368.75.
Top skill by cost: dataviz · 0.9% of cost · 6.2M in · 66k out · 40 requests

Skills
                       calls      p50      p95       in      out      cost   share  errors
  (no skill)            3398     6.2s    30.1s   965.4M     3.7M   $357.84   97.0%       2
  dataviz                 40     6.2s   1m 07s     6.2M      66k     $3.43    0.9%       0
  agent-retro:retro       21     3.8s    12.7s     1.1M      13k     $2.30    0.6%       0

MCP servers (calls = tool calls; tokens = requests after their results)
                          calls      p50      p95       in      out      cost   share  errors
  robinhood-trading         123     1.8s    11.7s    12.6M      53k     $6.50    1.8%       0

Sub-agents
                       calls      p50      p95       in      out      cost   share  errors
  web-fetch               22    17.4s    42.4s     981k      95k     $0.12    0.0%       1
```

**One session:** `/agent-trace:trace` gives the slowest turns, costliest requests, slowest tool calls, errors and the same rollups for that session:

```
Costliest requests
  turn 44 · claude-opus-5-5 · 5.0s · 543k in · 128 out · $4.124      ← a cache rewrite, not output
Slowest tool calls
  turn 7 · AskUserQuestion · 3m 41s · waited on you
```

**One turn** as a span tree: `/agent-trace:trace --turn 6`:

```
/agent-trace:trace --session 084b8995 --turn 6

Session 084b8995 · 108 turns · 567 requests · 624 tool calls (9 failed) · 6 sub-agents · 23h 46m · 273.7M in / 577k out
└ turn 6 · 31.1s · 5 requests · 4 tools · 246k in · 5.1k out
  ├ request claude-opus-5-5 · 4.6s · 105k in (105k cached) · 429 out · thinking 1.5s
  ├ tool Agent web-fetch · 17.6s
  │ └ sub-agent web-fetch (claude-haiku-5-5) · 17.4s · 3 requests · 32k in · 3.8k out
  │   ├ request claude-haiku-5-5 · 2.1s · 3.9k in (0 cached) · 410 out
  │   ├ tool WebFetch · 1.3s
  │   ...
```

## How it works

```mermaid
flowchart LR
  L["~/.claude/projects<br/>session .jsonl<br/>+ subagents/*.jsonl + .meta.json<br/>(read-only)"] --> P[parse records]
  P --> K["link<br/>api-request ↔ response<br/>tool_use ↔ tool_result<br/>Agent call ↔ sub-agent log"]
  K --> S["span tree<br/>session › turn › request / tool / sub-agent / event"]
  C["cost-state records"] --> F["fit per-model prices"]
  S --> R["rollups<br/>skill · plugin · MCP · sub-agent · model · tool"]
  F --> R
  S --> O["session summary · tree · JSON"]
  R --> O
```

### The waterfall page

- **Turn rows** form a bar chart of turn durations. **Inside a turn**, bars use that turn's own timeline, so a session with hours of idle time between prompts still shows readable bars.
- **Critical path** (outlined): walking back from a turn's end, the chain of spans that decided when it finished. Parallel calls that finished early fall off it. It continues into sub-agents.
- **Filters:** requests / tools / sub-agents / events, errors only, critical path only, skill, MCP server, and name search. **Side cards:** the selected span's details, the slowest turns, the 10 most expensive requests (click to jump).
- `#turn=N` in the URL opens that turn.
- The data is embedded in the page, which loads nothing from the network. The same privacy rules apply: prompt text only with `--content`.

### Plugin evals: what does the plugin cost?

`claude plugin eval` scores a plugin against a no-plugin baseline. agent-trace adds what that score costs: time, tokens, requests and tool calls, per case. Run the eval with `--keep-temp` so each run's trace survives:

```
claude plugin eval ./my-plugin --keep-temp --json eval.json
/agent-trace:eval-trace eval.json --cleanup
```

Real output, trimmed (a one-skill test plugin, 2 runs per arm):

```
Case shout-bye (with 2 runs / without 2 runs)
                       with      without   delta
  score                1.00         0.00   +1.00
  duration             2.4s         1.3s   +1.1s (+81%)
  cost              $0.0499      $0.0442   +$0.0057 (+13%)
  requests                2            1   +1 (+100%)
  tokens in             22k          11k   +11k (+103%)
  tokens out             90           12   +77 (+620%)
  skills used (with): evalprobe:shout ×2

Overall with vs without (mean score; time, cost and tokens summed over cases): score +1.00 · cost +$0.0125 (+14%) · time +2.3s (+107%) · tokens in +23k (+104%)
```

- Run totals (tokens, duration, API time) come from each trace's final `result` record, which is exact. Per-request detail is approximate in eval traces: they have no request-sent records, and their per-message token counts are mid-stream snapshots.
- Without `--keep-temp` the eval deletes the traces. The comparison then falls back to the eval's own numbers (score, cost, whole-second durations, turns) and says so.
- `--cleanup` deletes only the `claude-eval-*` folders in the temp directory that this result points to. The eval warns that those folders can hold files the agent wrote, so agent-trace reads only `out/trace.jsonl`.

### OpenTelemetry export (optional)

agent-trace needs nothing besides Python. If you already use an OpenTelemetry tool (Jaeger, Phoenix, Grafana Tempo, Honeycomb, …), `--otlp` writes the session as a standard **OTLP/JSON** trace file, and `--otlp-endpoint` sends it to a collector you name. The network is used only when you pass that flag.

| Span | OpenTelemetry name | Key attributes |
|---|---|---|
| session | `session <id>` | `session.id`; the trace id is the session UUID, so re-exports land on the same trace |
| turn | `turn N` | compactions become span events |
| request | `chat <model>` (CLIENT) | `gen_ai.operation.name=chat`, `gen_ai.provider.name=anthropic`, `gen_ai.request.model`, `gen_ai.usage.*`, `agent_trace.cost_usd`, `agent_trace.skill` |
| tool | `execute_tool <tool>` | `gen_ai.tool.name`, `gen_ai.tool.call.id`, error status |
| sub-agent | `invoke_agent <agent>` | `gen_ai.agent.name` |

Token counts follow the GenAI conventions: `gen_ai.usage.input_tokens` **includes** cache reads and writes, which are also given separately as `gen_ai.usage.cache_read.input_tokens` and `gen_ai.usage.cache_creation.input_tokens`. Anything without a convention is under `agent_trace.*`. The GenAI conventions are still in Development status, so names may change.

### Cost without a price table

Cost is **API-equivalent**: on a subscription plan nothing extra is billed. Prices aren't hard-coded. Claude Code writes `cost-state` records with each session's cost and per-model token counts, and agent-trace fits each model's price per token type from them by least squares. On real logs the fit is exact (zero residual), and a fit that misses any recorded cost by more than 1% is rejected. A model that never appears in a `cost-state` record has no price: its tokens still count, and the output marks its cost with `*`.

The recorded session cost is usually a little higher than the sum of the logged requests. The difference is calls the log doesn't itemize, likely the auto-mode permission classifier, titles and summaries. agent-trace shows it as a separate "background" amount instead of spreading it over skills.

| Span | From → to | Attributes |
|---|---|---|
| session | first → last record | totals, cost (from `cost-state` when logged) |
| turn | a prompt you typed → its last span (injected text isn't a turn) | — |
| request | `api-request` sent → last streamed record of the response | model, tokens (once per message), thinking time, stop reason, the skill / plugin / MCP server that caused it, API errors |
| tool | `tool_use` → `tool_result` | tool, MCP server and tool, error, "waited on you" when you approved it by hand, the tool's own reported duration |
| sub-agent | nested under the `Agent` / `Task` call that started it, at any depth | agent type, model |
| event | compaction boundary | trigger, tokens before |

Attribute names follow the OpenTelemetry GenAI conventions (`gen_ai.request.model`, `gen_ai.usage.input_tokens`, …), so a later export can be read by standard tools.

## Install

```
/plugin marketplace add hvp004/agent-trace
/plugin install agent-trace@agent-trace
```

Needs Python 3.8 or newer. Standard library only; nothing to install.

## Usage

```
/agent-trace:trace                       # summary of the newest session in this folder
/agent-trace:trace --session <id>        # any session, id prefix is fine
/agent-trace:trace --turn 6              # one turn as a span tree
/agent-trace:trace --html                # + the waterfall page, ~/.claude/agent-trace/<session>.html
/agent-trace:trace --otlp                # + an OpenTelemetry trace file, ~/.claude/agent-trace/<session>.otlp.json
/agent-trace:trace --otlp-endpoint http://localhost:4318   # + send it to a collector you run (optional)
/agent-trace:eval-trace eval.json --cleanup   # plugin eval: with vs without, per case
/agent-trace:rollup                      # this folder, last 7 days
/agent-trace:rollup --days 30 --all-projects --top 0
```

Run the scripts directly for JSON:

```
python plugins/agent-trace/scripts/tracer.py --session <id> --format json   # the full span tree
python plugins/agent-trace/scripts/rollup.py --days 30 --format json        # rollups + fitted prices
```

## Privacy

- **Metadata only by default:** names, timings, token counts, errors. Prompt text and sub-agent descriptions only with `--content`.
- Reads only `~/.claude/projects`, never writes to it. No network access.

## Development

```
python -m unittest discover -s tests -v
```

## License

MIT
