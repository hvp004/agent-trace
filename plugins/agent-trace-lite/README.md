# Trace Lite

See what happened in the conversation you're in: the main steps, which tools ran, what failed and what was redone.

Long sessions are hard to look back on. Trace Lite has Claude go over the current conversation and lay it out as a short trace: the steps in order, how each one ended, and about how many tool calls of each kind it took.

## Examples

1. **Partway through a long session.** See what has been done so far and what is still open:

   ```
   /agent-trace-lite:trace
   ```

2. **After something went wrong.** Run the same command, then ask about one step:

   ```
   Why did step 3 need a retry?
   ```

3. **At the end of a session.** Run it once more, then turn it into a handover note:

   ```
   Turn that into a five-line summary for a teammate, with what is still open first.
   ```

You get something like this (an invented example), plus up to three observations:

```
This conversation · 6 prompts · about 30 tool calls (3 failed)
Tools  shell 9 · read 8 · edit 7 · search 5 · questions 1
Used   skills: pdf
```

| # | Step | Mostly used | Result |
|---|---|---|---|
| 1 | Found where invoices are parsed | search, read | done |
| 2 | Fixed the date format | edit, shell | done after a retry: a test expected the old format |
| 3 | Added a summary page to the report | edit | changed by you: totals moved to the top |
| 4 | Update the docs | none yet | still open |

## What it reads, writes and sends

- **Instructions only.** Trace Lite contains no code.
- **Reads** only the conversation you run it in. It opens no files and no earlier conversations.
- **Writes** nothing.
- **Sends** nothing anywhere else. The trace is part of your Claude conversation, like anything else you ask Claude.

## Limits

- The counts are Claude's own reading of the conversation, so treat them as approximate.
- It can't show tokens, cost or timings, because Claude can't see them in the conversation.
- In a very long session, Claude may have only a summary of the early part, and the counts then cover only what came after it.

If a step is missing, name it and ask Claude to add it.

Source, issues, and a fuller version with exact tokens, cost and timings: https://github.com/hvp004/agent-trace
