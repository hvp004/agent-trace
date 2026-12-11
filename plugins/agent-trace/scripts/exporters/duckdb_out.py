"""--export duckdb: a `spans` table in a DuckDB database file. Optional: needs `pip install duckdb`.

The default database (~/.claude/agent-trace/traces.duckdb) collects every exported session, so one SQL
query can compare sessions. Re-exporting a session replaces its rows, so the table never double-counts.
"""
import os

from . import COLUMNS, Exporter, register, require

SQL_TYPES = {"string": "VARCHAR", "int": "BIGINT", "float": "DOUBLE", "bool": "BOOLEAN", "timestamp": "TIMESTAMPTZ"}


def _quote(name):
    return '"%s"' % name


@register
class DuckDb(Exporter):
    name = "duckdb"
    description = "DuckDB database, table `spans`; one file collects every session (needs: pip install duckdb)"
    shared = True
    shared_name = "traces.duckdb"
    install = "pip install duckdb"
    table = "spans"

    def export(self, ctx, path):
        duckdb = require("duckdb", hint=self.install)
        path = os.path.abspath(os.path.expanduser(path))
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        cols = ", ".join("%s %s" % (_quote(c), SQL_TYPES[t]) for c, t in COLUMNS)
        names = [c for c, _ in COLUMNS]
        con = duckdb.connect(path)
        try:
            con.execute("CREATE TABLE IF NOT EXISTS %s (%s)" % (self.table, cols))
            con.execute("DELETE FROM %s WHERE session_id = ?" % self.table, [ctx.session_id])
            if ctx.rows:
                con.executemany("INSERT INTO %s (%s) VALUES (%s)" % (
                    self.table, ", ".join(_quote(c) for c in names), ", ".join("?" * len(names))),
                    [[r[c] for c in names] for r in ctx.rows])
            total = con.execute("SELECT count(DISTINCT session_id) FROM %s" % self.table).fetchone()[0]
        finally:
            con.close()
        return "DuckDB (%d spans, table %s, %d session(s) in the file): %s" % (len(ctx.rows), self.table, total, path)
