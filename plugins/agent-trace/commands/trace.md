---
description: Trace a Claude Code session — slowest turns, costliest requests, slowest tools, errors and per-skill rollups; or one turn as a span tree
argument-hint: "[--session ID] [--turn N] [--html [PATH]] [--md [PATH]] [--otlp [PATH]] [--otlp-endpoint URL] [--content]"
allowed-tools: Bash(python3:*), Bash(python:*)
---

## Tracer output

!`python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tracer.py" $ARGUMENTS || python "${CLAUDE_PLUGIN_ROOT}/scripts/tracer.py" $ARGUMENTS`

## Your task

The text above is agent-trace's view of one of the user's local Claude Code sessions. Do not run it again.

If it is a **session summary** (it has "Slowest turns"):
- Show the whole output inside one code block, unchanged, except the last line.
- Below it, add at most three one-line observations using only numbers in the output. For example: a request that cost a lot for few output tokens (a cache rewrite), a turn that dominates the time, a slow tool that was really "waited on you", repeated errors from one tool.
- End by suggesting `/agent-trace:trace --turn N` for the most interesting turn.

If it is a **tree** (it has "└ turn"):
- If it has more than 60 lines, show the first 60 inside a code block and say how many lines were left out. Otherwise show the whole tree inside one code block, unchanged.
- End with one line naming the slowest request and the slowest tool call, with their durations.

If the output ends with an "HTML waterfall:" line, end your reply with that path so the user can open the page. Do not open it yourself. If it doesn't, mention once that `--html` writes an interactive waterfall page.

If the output has a "Markdown report:" line, end your reply with that path too. Do not open or print the file.

If the output has an "OTLP trace" line or a "Sent … spans" line, repeat it as-is (path or endpoint, span count, trace id) so the user can find the trace in their OpenTelemetry tool. If it has a "Could not send" line, show it and suggest checking that the collector is running.

If the output says no session log was found, say so and suggest `--session <id>`.

Do not add numbers that are not in the output, and do not quote prompt text unless the output already contains it.
