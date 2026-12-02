# Changelog

## Unreleased

### Added
- Trace model and parser (`plugins/agent-trace/scripts/tracer.py`, standard-library Python). Rebuilds a session's span tree from `~/.claude/projects`: session › turn › request / tool / sub-agent / event.
  - Request spans run from the `api-request` record to the last streamed record of the response. They carry model, tokens (deduplicated per message), thinking time, stop reason, the skill / plugin / MCP server that caused them, and API errors.
  - Tool spans run from `tool_use` to `tool_result`. They carry MCP server and tool, errors, a "waited on you" flag for human approvals, and the duration the tool reported itself when there is one.
  - Sub-agents nest under the `Agent` / `Task` call that started them, at any depth.
  - Compaction boundaries appear as events. Unknown record types and bad lines are counted, never fatal.
- `/agent-trace:trace` command: the span tree of the newest session in the current folder, or of `--session <id>`; `--turn N` for one turn; `--format json` for the full model.
- Metadata only by default: prompt text and sub-agent descriptions only with `--content`.
- Unit tests on synthetic sessions; CI on Linux, Windows and macOS (Python 3.8–3.13).
