"""--export jsonl: one JSON object per span. DuckDB, pandas, Spark and jq read it directly, e.g.
duckdb -c "select kind, sum(cost_usd) from read_json_auto('x.jsonl') group by kind"."""
import json
import os

from . import COLUMN_NAMES, Exporter, register


def _cell(v):
    return v.isoformat() if hasattr(v, "isoformat") else v


@register
class JsonLines(Exporter):
    name = "jsonl"
    description = "JSON Lines, one object per span (readable by DuckDB, pandas, Spark, jq)"
    extension = ".spans.jsonl"

    def export(self, ctx, path):
        path = os.path.abspath(os.path.expanduser(path))
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            for r in ctx.rows:
                f.write(json.dumps({c: _cell(r[c]) for c in COLUMN_NAMES}, ensure_ascii=False) + "\n")
        return "JSON Lines (%d spans): %s" % (len(ctx.rows), path)

