---
description: Compare a `claude plugin eval` run with and without the plugin, per case — score, time, tokens, cost, tool calls
argument-hint: "[eval.json | results folder] [--cleanup]"
allowed-tools: Bash(python3:*), Bash(python:*)
---

## Eval comparison

!`python3 "${CLAUDE_PLUGIN_ROOT}/scripts/evaltrace.py" --exit-zero $ARGUMENTS || python "${CLAUDE_PLUGIN_ROOT}/scripts/evaltrace.py" --exit-zero $ARGUMENTS`

## Your task

The text above is agent-trace's comparison of a `claude plugin eval` run: for each case, the plugin arm ("with") against the no-plugin baseline ("without"). Do not run it again, and do not run an eval yourself.

- Start with the first line (plugin, cases, Claude Code version) unchanged.
- Show every case table inside one code block, unchanged, followed by the "Overall" line.
- Add at most three one-line observations using only numbers in the output. Good ones: a score gain and what it cost in time and tokens, a case where the plugin didn't help, a skill that fired in some runs but not others, tool errors that appear only with the plugin.
- If the output says runs had no trace, repeat that note and suggest re-running the eval as: `claude plugin eval <plugin> --keep-temp --json eval.json`, then `/agent-trace:eval-trace eval.json --cleanup`.
- If it says "Removed N kept temp folders", repeat that line.
- If no eval result was found, say so and give the same two commands.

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
