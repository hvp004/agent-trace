"""--export csv: one row per span, with a header. Opens in Excel or Sheets; DuckDB reads it with read_csv_auto."""
import csv
import os

from . import COLUMN_NAMES, Exporter, as_text, register


@register
class Csv(Exporter):
    name = "csv"
    description = "CSV, one row per span (Excel, Sheets, DuckDB read_csv_auto)"
    extension = ".spans.csv"

    def export(self, ctx, path):
        path = os.path.abspath(os.path.expanduser(path))
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow(COLUMN_NAMES)
            for r in ctx.rows:
                w.writerow([as_text(r[c]) for c in COLUMN_NAMES])
        return "CSV (%d spans): %s" % (len(ctx.rows), path)
