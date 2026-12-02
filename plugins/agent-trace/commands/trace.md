---
description: Show the span tree of a Claude Code session — every API request, tool call and sub-agent with latency and tokens
argument-hint: "[--session ID] [--turn N] [--content]"
allowed-tools: Bash(python3:*), Bash(python:*)
---

## Tracer output

!`python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tracer.py" $ARGUMENTS || python "${CLAUDE_PLUGIN_ROOT}/scripts/tracer.py" $ARGUMENTS`

## Your task

The text above is agent-trace's span tree for one of the user's local Claude Code sessions. Do not run it again.

- Start with the first line (the session summary) as-is.
- If the tree has more than 40 lines and no `--turn` was given, show only the 3 slowest turns (by the duration after the turn number), each with its children, inside one code block, and say how many turns were left out. Suggest `/agent-trace:trace --turn N` to see any one turn in full.
- Otherwise show the whole tree inside one code block, unchanged.
- End with one line naming the slowest request and the slowest tool call you saw, with their durations.
- If the output says no session log was found, say so and suggest `--session <id>`.

Do not add numbers that are not in the output, and do not quote prompt text unless the output already contains it.
