"""--export iceberg: an Apache Iceberg table `agent_trace.spans` in a local warehouse folder, with a SQLite
catalog next to it. Optional: needs `pip install "pyiceberg[sql-sqlite,pyarrow]"`.

The default warehouse (~/.claude/agent-trace/iceberg/) collects every exported session. Re-exporting a
session replaces its rows. Any Iceberg engine (Spark, Trino, DuckDB's iceberg extension, PyIceberg) can
read the table through the catalog at <warehouse>/catalog.db.
"""
import os

from . import COLUMNS, Exporter, register, require

HINT = 'pip install "pyiceberg[sql-sqlite,pyarrow]"'


def arrow_schema(pa):
    types = {"string": pa.string(), "int": pa.int64(), "float": pa.float64(), "bool": pa.bool_(),
             "timestamp": pa.timestamp("us", tz="UTC")}
    return pa.schema([pa.field(c, types[t], nullable=True) for c, t in COLUMNS])


@register
class Iceberg(Exporter):
    name = "iceberg"
    description = 'Apache Iceberg table agent_trace.spans with a local SQLite catalog (needs: %s)' % HINT
    shared = True
    shared_name = "iceberg"
    install = HINT
    namespace = "agent_trace"
    table = "spans"

    def export(self, ctx, path):
        pa = require("pyarrow", hint=HINT)
        require("pyiceberg", hint=HINT)
        require("sqlalchemy", library="sqlalchemy (pyiceberg's SQL catalog)", hint=HINT)
        from pyiceberg.catalog.sql import SqlCatalog
        from pyiceberg.exceptions import NamespaceAlreadyExistsError, NoSuchTableError
        from pyiceberg.expressions import EqualTo

        warehouse = os.path.abspath(os.path.expanduser(path))
        os.makedirs(warehouse, exist_ok=True)
        db = os.path.join(warehouse, "catalog.db").replace("\\", "/")
        # a plain absolute path with forward slashes: PyIceberg turns file:///C:/... into /C:/..., which
        # Windows rejects; the plain form works on Windows, macOS and Linux alike
        catalog = SqlCatalog("agent_trace", uri="sqlite:///%s" % db, warehouse=warehouse.replace("\\", "/"))
        ident = "%s.%s" % (self.namespace, self.table)
        try:
            try:
                catalog.create_namespace(self.namespace)
            except NamespaceAlreadyExistsError:
                pass
            schema = arrow_schema(pa)
            try:
                tbl = catalog.load_table(ident)
            except NoSuchTableError:
                tbl = catalog.create_table(ident, schema=schema)
            data = pa.Table.from_pylist(ctx.rows, schema=schema)
            tbl.delete(EqualTo("session_id", ctx.session_id))  # re-export replaces this session's rows
            if ctx.rows:
                tbl.append(data)
        finally:
            engine = getattr(catalog, "engine", None)
            if engine is not None:
                engine.dispose()  # release catalog.db (Windows keeps open files locked)
        return "Iceberg (%d spans, table %s, catalog %s): %s" % (len(ctx.rows), ident, db, warehouse)
