# agent-trace

Local-first traces for Claude Code sessions, skills and eval runs. agent-trace rebuilds a full trace of a session from the logs already on your disk: every API request (tokens in, out and cached, latency, thinking time), every tool call (duration, errors), every sub-agent, and which skill or MCP server caused it.

> **Status: early.** The trace model and the `/agent-trace:trace` tree view work. Rollups, the HTML waterfall, OpenTelemetry export and eval-run tracing are next.

## What it shows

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
  S --> O["tree view<br/>or JSON"]
```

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
/agent-trace:trace                       # newest session in this folder
/agent-trace:trace --session <id>        # any session, id prefix is fine
/agent-trace:trace --turn 6              # one turn in full
```

Run the script directly for the full model as JSON:

```
python plugins/agent-trace/scripts/tracer.py --session <id> --format json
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
