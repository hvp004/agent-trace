"""Example custom connector: agent-trace spans into a SQLite database (standard library only).

Use it: copy this file into ~/.claude/agent-trace/exporters/ (or point $AGENT_TRACE_EXPORTERS at this
folder), then run

    /agent-trace:trace --export sqlite                 # ~/.claude/agent-trace/traces.sqlite
    /agent-trace:trace --export sqlite=/tmp/x.sqlite

A connector is a subclass of Exporter with a name, decorated with @register. export() gets a Context:
ctx.rows (one dict per span, columns in exporters.COLUMNS), ctx.root (the span tree), ctx.stats and
ctx.prices. It returns one line saying what it wrote.
"""
import os
import sqlite3

from exporters import COLUMNS, Exporter, as_text, register

SQL_TYPES = {"string": "TEXT", "int": "INTEGER", "float": "REAL", "bool": "INTEGER", "timestamp": "TEXT"}


@register
class Sqlite(Exporter):
    name = "sqlite"
    description = "SQLite database, table spans; one file collects every session (example connector)"
    shared = True
    shared_name = "traces.sqlite"

    def export(self, ctx, path):
        path = os.path.abspath(os.path.expanduser(path))
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        names = [c for c, _ in COLUMNS]
        con = sqlite3.connect(path)
        try:
            con.execute("CREATE TABLE IF NOT EXISTS spans (%s)" % ", ".join(
                '"%s" %s' % (c, SQL_TYPES[t]) for c, t in COLUMNS))
            con.execute("DELETE FROM spans WHERE session_id = ?", (ctx.session_id,))  # re-export replaces
            con.executemany("INSERT INTO spans VALUES (%s)" % ", ".join("?" * len(names)),
                            [[as_text(r[c]) if t == "timestamp" else r[c] for c, t in COLUMNS] for r in ctx.rows])
            con.commit()
        finally:
            con.close()
        return "SQLite (%d spans, table spans): %s" % (len(ctx.rows), path)
