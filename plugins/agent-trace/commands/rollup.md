---
description: Which skill, plugin, MCP server, sub-agent, model and tool eat the most time and tokens in recent Claude Code sessions
argument-hint: "[--days N] [--all-projects] [--top N] [--html]"
allowed-tools: Bash(python3:*), Bash(python:*)
---

## Rollup output

!`python3 "${CLAUDE_PLUGIN_ROOT}/scripts/rollup.py" --exit-zero $ARGUMENTS || python "${CLAUDE_PLUGIN_ROOT}/scripts/rollup.py" --exit-zero $ARGUMENTS`

## Your task

The text above is agent-trace's rollup of the user's local Claude Code sessions. Do not run it again.

- Start with the first line (scope, sessions, requests, tokens, cost) and, if present, the "+ $… in background calls" line, unchanged.
- Then the "Top skill by cost" line: it answers "which skill eats my tokens".
- Show the Skills, MCP servers, Sub-agents and Models tables inside one code block, unchanged. Leave out Plugins and Tools unless they have rows the others don't explain. Mention that `--top 0` shows every row.
- Add at most three one-line observations, using only numbers in the output. Good ones: a skill or MCP server with an outsized cost share, a slow p95, a tool with many errors, a model with no fitted price (the `*` note).
- Say once that cost is API-equivalent, and that a subscription plan isn't billed extra.
- If the output ends with an "HTML rollup:" line, give that path as the last line, so the user can open the page.
- If the output says no sessions were found, say so and suggest `--days 30` or `--all-projects`.

Do not add numbers that are not in the output.

## If Python is missing

agent-trace needs Python 3.8 or newer. If instead of a report the output shows `python3: command not found` and `python: command not found`, "Python was not found" (the Microsoft Store shortcut on Windows), "No developer tools were found" or `xcode-select` (macOS), or "agent-trace needs Python 3.8 or newer", then ignore the rest of these instructions and:
- Say that agent-trace needs Python 3.8 or newer and couldn't find it. Quote the line that shows it.
- Give the one install step for the user's operating system:
  - macOS: `xcode-select --install` (Apple's command line tools include Python 3), or `brew install python` with Homebrew.
  - Windows: install Python from https://www.python.org/downloads/ and tick "Add python.exe to PATH", or run `python3` once in a terminal to open its Microsoft Store page.
  - Linux: `sudo apt install python3` (Debian, Ubuntu) or `sudo dnf install python3` (Fedora).
- Say to restart Claude Code afterwards, so it sees the new Python, and then run the command again.
- Do not install anything yourself.
