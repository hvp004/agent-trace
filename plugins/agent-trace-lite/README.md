![Trace Lite icon](.claude-plugin/icon.png)

# Trace Lite

See where a Claude Code session's requests, tokens, cost and tool calls went, counted from the log already on your disk.

Trace Lite reads one session's log and reports how many prompts, API requests and tool calls it had and how many failed, the tokens and API-equivalent cost per model, API and tool time, and which kinds of tools ran. It also lists which skills, plugins, MCP servers and sub-agents caused requests, and how often the session waited on you or compacted its context. It works on sessions you've already had, with nothing to set up.

## Examples

1. **Check the session you're in.** See what it has used so far:

   ```
   /agent-trace-lite:trace
   ```

2. **Look at an earlier session.** Pass its id, or the first few characters of it:

   ```
   /agent-trace-lite:trace 7d3e9a10
   ```

3. **Ask about the result.** After a summary, ask a follow-up in plain words:

   ```
   Which model cost the most in that session, and how much of its input was cached?
   ```

You get a short summary like this (from the project's synthetic demo logs), plus up to three observations:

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

## Limits

Claude counts the records with Grep, so a run costs tokens (26 tool calls in a test on an 800-line session) and gives totals only, not per-request timings. The source, and a script-based version with exact timings, are at https://github.com/hvp004/agent-trace
