![Trace Lite icon](.claude-plugin/icon.png)

# Trace Lite

See where a Claude Code session's requests, tokens, cost and tool calls went, counted from the log already on your disk.

Trace Lite reads one session's log and reports how many prompts, API requests and tool calls it had and how many failed, the tokens and API-equivalent cost per model, API and tool time, and which kinds of tools ran. It also lists which skills, plugins, MCP servers and sub-agents caused requests, and how often the session waited on you or compacted its context. It works on sessions you've already had, with nothing to set up.

## Install

```
/plugin marketplace add hvp004/agent-trace
/plugin install agent-trace-lite@agent-trace
```

## Use

```
/agent-trace-lite:trace              # the newest session in this folder (usually the one you're in)
/agent-trace-lite:trace 7d3e9a10     # any session, by id or the start of one
```

You get a short summary like this (from the project's synthetic [demo logs](../../README.md#no-logs-yet-try-the-demo)), plus up to three observations:

```
Session 7d3e9a10 · 14 prompts · 55 requests · 38 tool calls (0 failed) · 2 sub-agents
Cost   $2.74 API-equivalent · API time 6m 42s · tool time 3m 36s · session open 1h 41m
Models claude-opus-5-5: 3.4M in (3.2M cached) / 38k out · claude-haiku-5-5: 37k in (7.9k cached) / 3.1k out
Tools  shell 11 · read 7 · edit 7 · search 8 · web 0 · sub-agents 2 · MCP 2 · questions 1
Caused by  skills: pdf, dataviz · MCP servers: weather · sub-agents: web-fetch (claude-haiku-5-5) ×2
Waits  approved by hand 1 · compactions 1 · API errors 1
```

## What it reads, writes and sends

- **Instructions only.** Trace Lite contains no code. Claude uses its own Glob, Grep and Read tools.
- **Reads** one session log in `~/.claude/projects/`, counting matches rather than loading the log, plus its sub-agents' small `.meta.json` files. It never quotes your prompts or file contents.
- **Writes** nothing.
- **Sends** nothing anywhere. The counts become part of your Claude conversation, like anything else you ask Claude.

Works in Claude Code, where the session logs live.

## Want exact numbers for fewer tokens?

Trace Lite has Claude count records with Grep, which costs tokens and gives totals only. In a test on an 800-line session, one run took 26 tool calls and just under a minute; the full version answers in one step. The full version, **agent-trace**, computes everything in a local Python script (standard library only), so it costs Claude almost no tokens. It adds exact per-request latency, cost per skill, MCP server and sub-agent, an interactive waterfall page, Markdown reports, OpenTelemetry export and plugin-eval tracing:

```
/plugin marketplace add hvp004/agent-trace
/plugin install agent-trace@agent-trace
```

More: https://github.com/hvp004/agent-trace
