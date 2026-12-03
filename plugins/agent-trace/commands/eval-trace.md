---
description: Compare a `claude plugin eval` run with and without the plugin, per case — score, time, tokens, cost, tool calls
argument-hint: "[eval.json | results folder] [--cleanup]"
allowed-tools: Bash(python3:*), Bash(python:*)
---

## Eval comparison

!`python3 "${CLAUDE_PLUGIN_ROOT}/scripts/evaltrace.py" $ARGUMENTS || python "${CLAUDE_PLUGIN_ROOT}/scripts/evaltrace.py" $ARGUMENTS`

## Your task

The text above is agent-trace's comparison of a `claude plugin eval` run: for each case, the plugin arm ("with") against the no-plugin baseline ("without"). Do not run it again, and do not run an eval yourself.

- Start with the first line (plugin, cases, Claude Code version) unchanged.
- Show every case table inside one code block, unchanged, followed by the "Overall" line.
- Add at most three one-line observations using only numbers in the output. Good ones: a score gain and what it cost in time and tokens, a case where the plugin didn't help, a skill that fired in some runs but not others, tool errors that appear only with the plugin.
- If the output says runs had no trace, repeat that note and suggest re-running the eval as: `claude plugin eval <plugin> --keep-temp --json eval.json`, then `/agent-trace:eval-trace eval.json --cleanup`.
- If it says "Removed N kept temp folders", repeat that line.
- If no eval result was found, say so and give the same two commands.

Do not add numbers that are not in the output.
