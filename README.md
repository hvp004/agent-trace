# agent-trace

**Traces for every Claude Code session, skill and plugin eval, built from the logs already on your disk.**

agent-trace rebuilds what happened in a session, request by request. It shows each API call with its latency, tokens, cache use and thinking time, each tool call with its duration and errors, and each sub-agent nested where it ran. It also tells you which skill, plugin or MCP server caused each request. It works on sessions you've already had, with no setup, no account and nothing to install besides Python.

<picture>
  <source media="(prefers-color-scheme: light)" srcset="docs/images/waterfall-light.png">
  <img alt="HTML waterfall of a session: turn rows as a duration bar chart; turn 6 expanded into a request, an Agent call running a web-fetch sub-agent, and a second request, outlined as the critical path; side cards list the slowest turns and most expensive requests" src="docs/images/waterfall-dark.png">
</picture>

## What you can ask it

The examples on this page come from the [demo logs](#try-it-without-your-own-logs) (synthetic sessions), not from anyone's real usage.

**Which skill (or MCP server, or sub-agent) eats my tokens?** `/agent-trace:rollup`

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

**Where did this session's time and money go?** `/agent-trace:trace` lists the slowest turns, the costliest requests, the slowest tool calls and the errors. `--turn N` shows one turn as a tree, and `--html` writes the waterfall page above.

```
Costliest requests
  turn 8 · claude-opus-5-5 · 4.4s · 94k in · 130 out · $0.752      ← a cache rewrite after compaction, not output
Slowest tool calls
  turn 2 · AskUserQuestion · 1m 33s · waited on you
  turn 7 · Bash · 26.7s · waited on you                           ← you approved it by hand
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

## Try it without your own logs

`docs/demo/make_demo_logs.py` writes three synthetic sessions with every feature in them: skills, an MCP server, a sub-agent, approval waits, a compaction, API and tool errors, and cost records. Every example on this page was made from them.

```
git clone https://github.com/hvp004/agent-trace && cd agent-trace
python docs/demo/make_demo_logs.py demo-logs
python plugins/agent-trace/scripts/rollup.py --root demo-logs --all-projects
python plugins/agent-trace/scripts/tracer.py --root demo-logs --session 7d3e --html demo.html
```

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
