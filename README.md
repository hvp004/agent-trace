# agent-trace

**Traces for every Claude Code session, skill and plugin eval, built from the logs already on your disk.**

agent-trace rebuilds what happened in a session, request by request. It shows each API call with its latency, tokens, cache use and thinking time, each tool call with its duration and errors, and each sub-agent nested where it ran. It also tells you which skill, plugin or MCP server caused each request. It works on sessions you've already had, with no setup, no account and nothing to install besides Python.

<picture>
  <source media="(prefers-color-scheme: light)" srcset="docs/images/waterfall-light.png">
  <img alt="HTML waterfall of a session: turn rows as a duration bar chart; turn 6 expanded into a request, an Agent call running a web-fetch sub-agent, and a second request, outlined as the critical path; side cards list the slowest turns and most expensive requests" src="docs/images/waterfall-dark.png">
</picture>

## What you can ask it

**Which skill (or MCP server, or sub-agent) eats my tokens?** `/agent-trace:rollup`

```
Rollup · all projects · all time · 44 sessions · 3534 requests · 982.4M in / 3.9M out · $368.75 API-equivalent
Top skill by cost: dataviz · 0.9% of cost · 6.2M in · 66k out · 40 requests

Skills
                       calls      p50      p95       in      out      cost   share  errors
  (no skill)            3398     6.2s    30.1s   965.4M     3.7M   $357.84   97.0%       2
  dataviz                 40     6.2s   1m 07s     6.2M      66k     $3.43    0.9%       0
  agent-retro:retro       21     3.8s    12.7s     1.1M      13k     $2.30    0.6%       0
```

**Where did this session's time and money go?** `/agent-trace:trace` lists the slowest turns, the costliest requests, the slowest tool calls and the errors. `--turn N` shows one turn as a tree, and `--html` writes the waterfall page above.

```
Costliest requests
  turn 44 · claude-opus-5-5 · 5.0s · 543k in · 128 out · $4.124      ← a cache rewrite, not output
Slowest tool calls
  turn 7 · AskUserQuestion · 3m 41s · waited on you
```

**What does my plugin's eval score cost?** `/agent-trace:eval-trace` compares each case with and without the plugin:

```
Case shout-bye (with 2 runs / without 2 runs)
                       with      without   delta
  score                1.00         0.00   +1.00
  duration             2.4s         1.3s   +1.1s (+81%)
  cost              $0.0499      $0.0442   +$0.0057 (+13%)
  tokens in             22k          11k   +11k (+103%)
```

**Can I see it in my own tracing tool?** `--otlp` writes a standard OpenTelemetry trace (GenAI conventions) for Jaeger, Phoenix, Grafana Tempo or Honeycomb. This is optional; agent-trace doesn't need any of them.

## Install

```
/plugin marketplace add hvp004/agent-trace
/plugin install agent-trace@agent-trace
```

Needs Python 3.8 or newer, standard library only. Works on macOS, Linux and Windows.

## Commands

```
/agent-trace:trace                        # summary of the newest session in this folder
/agent-trace:trace --session <id>         # any session; an id prefix is fine
/agent-trace:trace --turn 6               # one turn as a span tree
/agent-trace:trace --html                 # + the waterfall page  (~/.claude/agent-trace/<session>.html)
/agent-trace:trace --otlp                 # + an OpenTelemetry file (~/.claude/agent-trace/<session>.otlp.json)
/agent-trace:trace --otlp-endpoint http://localhost:4318   # + send it to a collector you run
/agent-trace:rollup                       # this folder, last 7 days
/agent-trace:rollup --days 30 --all-projects --top 0
/agent-trace:eval-trace eval.json --cleanup                # after: claude plugin eval <plugin> --keep-temp --json eval.json
```

The scripts also run on their own and print JSON with `--format json`: `plugins/agent-trace/scripts/tracer.py`, `rollup.py` and `evaltrace.py`.

## How it works

```mermaid
flowchart LR
  L["~/.claude/projects<br/>session logs + sub-agent logs<br/>(read-only)"] --> K["link records<br/>request ↔ response<br/>tool call ↔ result<br/>Agent call ↔ sub-agent"]
  K --> T["span tree<br/>session › turn › request · tool · sub-agent"]
  T --> O["summary · tree · rollups<br/>waterfall · OpenTelemetry"]
  E["plugin eval traces"] --> T
```

- **Costs come from your own logs.** Claude Code records each session's cost and token counts per model. agent-trace fits each model's price per token type from those records, and the fit is exact on real logs, so there's no price table to keep up to date. Costs are API-equivalent; a subscription isn't billed extra.
- **Background cost.** Calls the log doesn't itemize, such as the permission classifier, show up as a separate amount.
- **Honest latency.** Time spent waiting for your approval isn't counted as tool latency.

The details are in [docs/HOW-IT-WORKS.md](docs/HOW-IT-WORKS.md): data sources, linking, the cost fit, the critical path, eval traces, the OpenTelemetry mapping and known limits.

## Privacy

- **Metadata only by default:** names, timings, token counts, errors. Prompt text and sub-agent descriptions appear only with `--content`.
- Reads `~/.claude/projects` and never writes to it. Output files go to `~/.claude/agent-trace/` or to a path you give.
- No network use, except `--otlp-endpoint`, which sends to the URL you name.

## Development

```
python -m unittest discover -s tests -v
```

CI runs the tests on Linux, Windows and macOS with Python 3.8–3.13. See [CHANGELOG.md](CHANGELOG.md).

Sibling project: [agent-retro](https://github.com/hvp004/agent-retro) scores sessions for friction and suggests CLAUDE.md fixes.

## License

MIT
