# How agent-trace works

agent-trace reads the logs Claude Code already writes, links their records into spans, and builds every output from that one span tree. This page covers each step, the choices behind it and the limits.

- [Data sources](#data-sources)
- [Linking records into spans](#linking-records-into-spans)
- [The span model](#the-span-model)
- [Cost without a price table](#cost-without-a-price-table)
- [Rollups](#rollups)
- [The waterfall page](#the-waterfall-page)
- [Plugin evals](#plugin-evals)
- [OpenTelemetry export](#opentelemetry-export)
- [Privacy](#privacy)
- [Limits](#limits)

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
  T --> O["OTLP/JSON"]
  T --> C["eval comparison"]
```

## Data sources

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

## Linking records into spans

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

## The span model

| Span | From → to | Attributes |
|---|---|---|
| session | first → last record | totals; cost from `cost-state` when logged |
| turn | a prompt you typed → its last span | (prompt text only with `--content`) |
| request | `api-request` sent → last streamed record | model, tokens (uncached, cache read, cache write 5 m / 1 h), thinking time, stop reason, skill / plugin / MCP server that caused it, API errors |
| tool | `tool_use` → `tool_result` | tool, MCP server and tool, error, waited on you, the tool's own reported duration |
| sub-agent | under the call that started it | agent type, model |
| event | compaction boundary | trigger, tokens before |

## Cost without a price table

Cost is **API-equivalent**: what the same tokens would cost on the API. On a subscription plan nothing extra is billed.

Prices aren't hard-coded. Claude Code writes `cost-state` records that hold a session's cost and its token counts per model and token type. agent-trace collects those records across all sessions and solves for each model's price per token type by least squares: uncached input, output, cache read, 5-minute and 1-hour cache writes, web searches. On real logs the fit is exact, with zero residual. A fit that misses any recorded cost by more than 1% is rejected. A model that never appears in a `cost-state` record has no price: its tokens still count, and its cost is marked `*`.

**Background cost.** A session's recorded cost is usually higher than the sum of its logged requests: by 6% on a typical session and up to 32% on one. The difference is calls the log doesn't record as requests, most likely the auto-mode permission classifier, titles and summaries. agent-trace reports it as a separate "background" amount instead of spreading it over skills, and shows cost shares as shares of the itemized cost.

## Rollups

`/agent-trace:rollup` groups every span in range by skill, plugin, MCP server, sub-agent, model and tool. Each row shows calls, p50 / p95 latency, tokens in and out, cost, cost share and errors. The headline line names the costliest skill.

- **Skills** come from `attributionSkill`, not from `Skill` tool calls. Slash-command plugin skills never appear as tool calls, but they do set the attribution. Requests with no skill active roll up as `(no skill)`.
- **MCP servers** combine two sources. Calls, latency and errors come from `mcp__server__tool` tool spans. Tokens and cost come from requests that ran *after* that server's results (`attributionMcpServer`). The two spellings of a server name (`claude.ai Gmail` and `claude_ai_Gmail`) map to one row.
- **Sub-agents:** calls and durations of sub-agent spans, plus the tokens of every request inside them.

## The waterfall page

`/agent-trace:trace --html` writes one self-contained page per session to `~/.claude/agent-trace/<session>.html`.

- **Two time scales.** Turn rows form a bar chart of turn durations. Inside an opened turn, bars use that turn's own timeline. A single session-wide axis would squash every bar to a sliver whenever there are hours of idle time between prompts.
- **Critical path.** Walking back from the end of a turn, it repeatedly takes the span that ended last before the current point. The result is the chain of spans that decided when the turn finished. Parallel calls that finished early drop off it, and it continues into sub-agents. Claude Code turns are mostly sequential, so most spans are on the path.
- **Controls:** expand / collapse all; toggles for requests, tools, sub-agents and events; errors only; critical path only; skill and MCP-server filters; name search; a details panel; slowest turns and the 10 costliest requests (click to jump). `#turn=N` opens a turn directly.
- The data is embedded as JSON and escaped so it can't break out of its script tag. The page loads nothing from the network. Dark by default with a light toggle; readable at phone width.

## Plugin evals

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

## OpenTelemetry export

agent-trace needs nothing besides Python. For people who already use an OpenTelemetry tool (Jaeger, Phoenix, Grafana Tempo, Honeycomb, …), `--otlp` writes the session as one OTLP/JSON `ExportTraceServiceRequest`. `--otlp-endpoint URL` POSTs it to `<URL>/v1/traces`.

| Span | OpenTelemetry name | Key attributes |
|---|---|---|
| session | `session <id>` | `session.id`; the trace id is the session UUID, so re-exports land on the same trace |
| turn | `turn N` | compactions become span events |
| request | `chat <model>` (CLIENT) | `gen_ai.operation.name=chat`, `gen_ai.provider.name=anthropic`, `gen_ai.request.model`, `gen_ai.usage.*`, `agent_trace.cost_usd`, `agent_trace.skill` |
| tool | `execute_tool <tool>` | `gen_ai.tool.name`, `gen_ai.tool.call.id`, error status |
| sub-agent | `invoke_agent <agent>` | `gen_ai.agent.name` |

Token counts follow the GenAI conventions, where `gen_ai.usage.input_tokens` **includes** cache reads and writes. The cache counts are also given as `gen_ai.usage.cache_read.input_tokens` and `gen_ai.usage.cache_creation.input_tokens`. Anthropic's `input_tokens` is the uncached part only, so a direct copy would undercount cached requests by about 99%. That uncached count is kept as `agent_trace.usage.uncached_input_tokens`. Anything without a convention is under `agent_trace.*`. The GenAI conventions are still in Development status, so names may change.

Span ids are deterministic. The output is checked against the OTLP/JSON encoding rules in the tests (hex ids, nanosecond strings, value types, parent links, a single root), and the send against a stand-in local collector, with no extra dependencies.

## Privacy

- **Metadata only by default:** names, timings, token counts, errors. Prompt text and sub-agent descriptions appear only with `--content`, in every output.
- Reads `~/.claude/projects` and never writes to it. Output files go to `~/.claude/agent-trace/` or to a path you give.
- The network is used only when you pass `--otlp-endpoint`, and only to the URL you give. The HTML page loads nothing from the network.

## Limits

- The log format is internal to Claude Code and can change. Unknown record types are counted, not fatal. Tests use synthetic logs, plus checks against real ones.
- Time spent inside a tool is known only from its call and result timestamps (plus a self-reported duration for a few tools).
- Background calls (the permission classifier, titles, summaries) appear only as a cost total, because the log doesn't itemize them.
- Eval traces have no request-sent records, so per-request latency in evals is approximate. Run totals are exact.
- Rollups read every session in range on each run. That takes seconds for months of logs, and there's no cache yet.
