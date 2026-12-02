---
description: Which skill, plugin, MCP server, sub-agent, model and tool eat the most time and tokens in recent Claude Code sessions
argument-hint: "[--days N] [--all-projects] [--top N]"
allowed-tools: Bash(python3:*), Bash(python:*)
---

## Rollup output

!`python3 "${CLAUDE_PLUGIN_ROOT}/scripts/rollup.py" $ARGUMENTS || python "${CLAUDE_PLUGIN_ROOT}/scripts/rollup.py" $ARGUMENTS`

## Your task

The text above is agent-trace's rollup of the user's local Claude Code sessions. Do not run it again.

- Start with the first line (scope, sessions, requests, tokens, cost) and, if present, the "+ $… in background calls" line, unchanged.
- Then the "Top skill by cost" line: it answers "which skill eats my tokens".
- Show the Skills, MCP servers, Sub-agents and Models tables inside one code block, unchanged. Leave out Plugins and Tools unless they have rows the others don't explain. Mention that `--top 0` shows every row.
- Add at most three one-line observations, using only numbers in the output. Good ones: a skill or MCP server with an outsized cost share, a slow p95, a tool with many errors, a model with no fitted price (the `*` note).
- Say once that cost is API-equivalent, and that a subscription plan isn't billed extra.
- If the output says no sessions were found, say so and suggest `--days 30` or `--all-projects`.

Do not add numbers that are not in the output.
