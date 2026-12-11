# Connectors: export traces to any format

`/agent-trace:trace --export FORMAT[=PATH]` writes the session's spans through a **connector**. A few ship with agent-trace, and you can add your own as a single Python file.

## Built-in connectors

| Format | What it writes | Default location | Needs |
|---|---|---|---|
| `otlp` | OpenTelemetry OTLP/JSON trace (same as `--otlp`) | `~/.claude/agent-trace/<session>.otlp.json` | nothing |
| `jsonl` | JSON Lines, one object per span | `~/.claude/agent-trace/<session>.spans.jsonl` | nothing |
| `csv` | CSV with a header, one row per span | `~/.claude/agent-trace/<session>.spans.csv` | nothing |
| `duckdb` | table `spans` in a DuckDB database | `~/.claude/agent-trace/traces.duckdb` (every session) | `pip install duckdb` |
| `iceberg` | Apache Iceberg table `agent_trace.spans`, SQLite catalog | `~/.claude/agent-trace/iceberg/` (every session) | `pip install "pyiceberg[sql-sqlite,pyarrow]"` |

```
/agent-trace:trace --export csv                          # default path
/agent-trace:trace --export duckdb --export jsonl=x.jsonl # several at once, any paths
/agent-trace:trace --list-exporters                       # what's available, including your own
```

agent-trace itself still needs nothing but Python. `duckdb` and `iceberg` import their library only when you use them. If it isn't installed, that export is skipped with the install command, and everything else is still written.

The two database connectors **collect every session** in one place, so one query can compare sessions. Re-exporting a session replaces its rows, so nothing is counted twice:

```sql
-- duckdb ~/.claude/agent-trace/traces.duckdb
select left(session_id, 8) as session, round(sum(cost_usd), 2) as cost, count(*) filter (where error) as errors
from spans group by 1 order by cost desc;
```

DuckDB also reads the JSON Lines and CSV files directly: `select kind, sum(cost_usd) from read_json_auto('x.spans.jsonl') group by kind`. Any Iceberg engine (Spark, Trino, DuckDB's `iceberg` extension, PyIceberg) can read the Iceberg table through the catalog at `<warehouse>/catalog.db`.

## The columns

Every tabular connector gets the same rows, one per span, parents before children. Span ids are the ones the OpenTelemetry export uses, so outputs join on `span_id`.

| Column | Type | Meaning |
|---|---|---|
| `session_id`, `trace_id` | string | the session UUID; the OTLP trace id |
| `span_id`, `parent_span_id` | string | stable ids (same as OTLP); the root has no parent |
| `depth`, `kind`, `name` | int, string | tree depth; `session`, `turn`, `request`, `tool`, `subagent` or `event` (a compaction) |
| `start`, `end`, `duration_s` | timestamp (UTC), float | when, and how long |
| `error`, `error_type` | bool, string | failed tool call or API error |
| `turn` | int | which of your prompts the span belongs to |
| `model` | string | requests and sub-agents |
| `input_tokens`, `output_tokens`, `cache_read_tokens`, `cache_creation_tokens` | int | Anthropic-style counts; `input_tokens` is the uncached part |
| `cost_usd` | float | API-equivalent cost of a request, from prices fitted to your own logs |
| `thinking_ms` | int | extended-thinking time |
| `skill`, `plugin`, `mcp_server`, `mcp_tool`, `agent_type` | string | what caused or ran the span |
| `waited_on_user` | bool | the tool call waited for your approval |

## Write your own

A connector is a subclass of `Exporter` with a `name`, decorated with `@register`. Put the file in `~/.claude/agent-trace/exporters/`, or in any folder named by `$AGENT_TRACE_EXPORTERS`. It's loaded the next time `--export` or `--list-exporters` runs. [`docs/examples/exporters/sqlite_exporter.py`](examples/exporters/sqlite_exporter.py) is a complete one in about 30 lines. The tests use it, so it stays working.

```python
import json, os
from exporters import COLUMN_NAMES, Exporter, as_text, register


@register
class Ndjson(Exporter):
    name = "ndjson"                          # --export ndjson
    description = "one span per line"        # shown by --list-exporters
    extension = ".ndjson"                    # default: ~/.claude/agent-trace/<session>.ndjson
    # shared = True; shared_name = "x.db"    # for a store that collects every session

    def export(self, ctx, path):
        # ctx.rows: one dict per span (keys = COLUMN_NAMES); ctx.root: the span tree;
        # ctx.stats, ctx.prices; ctx.session_id
        with open(os.path.expanduser(path), "w", encoding="utf-8") as f:
            for r in ctx.rows:
                f.write(json.dumps({c: as_text(r[c]) for c in COLUMN_NAMES}) + "\n")
        return "NDJSON (%d spans): %s" % (len(ctx.rows), path)   # printed under the report
```

Rules your connector can rely on:
- **Optional libraries:** call `require("module", hint="pip install …")` inside `export()`. If the module is missing, the user sees "Skipped … export: it needs …" with your hint, and nothing else breaks.
- **Errors are contained:** an exception in `export()` is reported as one line, and a file that fails to import is reported as "Skipped exporter …". Neither stops the trace or the other exports.
- **It runs your code:** files in the exporters folder are ordinary Python and run with your permissions. Only put code there that you wrote or trust.
