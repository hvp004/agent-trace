---
description: Trace a Claude Code session — slowest turns, costliest requests, slowest tools, errors and per-skill rollups; or one turn as a span tree
argument-hint: "[--session ID] [--turn N] [--html [PATH]] [--md [PATH]] [--otlp [PATH]] [--otlp-endpoint URL] [--export FORMAT[=PATH]] [--list-exporters] [--content]"
allowed-tools: Bash(python3:*), Bash(python:*)
---

## Tracer output

!`python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tracer.py" --exit-zero $ARGUMENTS || python "${CLAUDE_PLUGIN_ROOT}/scripts/tracer.py" --exit-zero $ARGUMENTS`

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

If the output has export lines ("JSON Lines (", "CSV (", "DuckDB (", "Iceberg (", or a custom connector's line), repeat each one as-is so the user can find the file or table. If it has a "Skipped … export" line, show it with its install command and say the other outputs were still written; do not install anything yourself. If it has an "export failed" or "Skipped exporter" line, show it as-is.

If the output is the list of export formats (it starts with "Export formats"), show it inside one code block, unchanged, and stop.

If the output says "unknown export format", show that line and suggest `--list-exporters`.

If the output says no session log was found, say so and suggest `--session <id>`.

Do not add numbers that are not in the output, and do not quote prompt text unless the output already contains it.

## If Python is missing

agent-trace needs Python 3.8 or newer. If instead of a report the output shows `python3: command not found` and `python: command not found`, "Python was not found" (the Microsoft Store shortcut on Windows), "No developer tools were found" or `xcode-select` (macOS), or "agent-trace needs Python 3.8 or newer", then ignore the rest of these instructions and:
- Say that agent-trace needs Python 3.8 or newer and couldn't find it. Quote the line that shows it.
- Give the one install step for the user's operating system:
  - macOS: `xcode-select --install` (Apple's command line tools include Python 3), or `brew install python` with Homebrew.
  - Windows: install Python from https://www.python.org/downloads/ and tick "Add python.exe to PATH", or run `python3` once in a terminal to open its Microsoft Store page.
  - Linux: `sudo apt install python3` (Debian, Ubuntu) or `sudo dnf install python3` (Fedora).
- Say to restart Claude Code afterwards, so it sees the new Python, and then run the command again.
- Do not install anything yourself.
