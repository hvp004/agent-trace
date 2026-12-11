---
description: See what happened in this conversation - the main steps, which tools ran, what failed and what was redone
disable-model-invocation: true
---

Trace the conversation you are in now: what was done, in what order, with which tools, and where it went wrong.

Use only what is already in this conversation. Don't call any tool, don't open, search or change any file, and don't look for other conversations.

## 1. Go through the conversation

Start at the beginning and note:

- **Steps:** the main pieces of work, in order. A step is one goal, such as "fixed the login test", not one tool call.
- **Tool calls by kind:** shell, read, edit or write, search, web, connectors (MCP tools), questions to the user, and tasks handed to a helper.
- **Failures:** tool calls that came back with an error, and whether the problem was solved afterwards.
- **Redone work:** something tried more than once, undone, or changed after the user corrected it.
- **Skills and connectors** that were used, by name.

Count only tool calls you can see in this conversation, and leave out this command itself. If the start of the conversation is only available to you as a summary, say that the counts cover only the part after it.

Never guess tokens, cost or time: you can't see them. If the user asks for them, say so.

## 2. Report

Keep it short, in this shape, leaving out lines and kinds that are zero:

```
This conversation · about <n> prompts · about <n> tool calls (<n> failed)
Tools  shell <n> · read <n> · edit <n> · search <n> · web <n> · connectors <n> · questions <n> · helper tasks <n>
Used   skills: <names> · connectors: <names>
```

Write "about" before a number unless it is small enough that you counted it exactly.

Then a table of at most eight steps, in order:

| # | Step | Mostly used | Result |
|---|---|---|---|

Result is one of: done, done after a retry, failed, changed by you, still open. Add a few words only if they explain a failure or a redo. Merge small steps so the table stays short. Don't quote the user's messages or file contents.

Below it, add at most three one-line observations about where effort went, using only what is above. For example: most failed calls came from one step; one step was redone twice; a question could have been asked earlier.

If the conversation holds nothing but this command, say there is nothing to trace yet and stop.
