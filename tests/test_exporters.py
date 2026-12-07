"""Pluggable exporters: registry, flat rows, the stdlib formats, user connectors, and the optional
DuckDB / Iceberg connectors (exercised for real only when their libraries are installed)."""
import csv
import importlib.util
import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

from helpers import Log, Sandbox, ts  # noqa: F401  (helpers also puts the scripts folder on sys.path)
import exporters
import otlp
import tracer

HERE = os.path.dirname(os.path.abspath(__file__))
EXAMPLES = os.path.join(HERE, "..", "docs", "examples", "exporters")
SID = "4f1c2b3a-1111-2222-3333-444455556666"


def has(module):
    return importlib.util.find_spec(module) is not None


class Base(unittest.TestCase):
    """A session with a failing tool, a sub-agent and a compaction, plus an isolated exporters folder."""

    def setUp(self):
        self.box = Sandbox()
        self.out = tempfile.TemporaryDirectory()
        self._env = os.environ.get("AGENT_TRACE_EXPORTERS")
        self.user = os.path.join(self.out.name, "user-exporters")
        os.makedirs(self.user)
        os.environ["AGENT_TRACE_EXPORTERS"] = self.user  # never load the real ~/.claude/agent-trace/exporters
        log = Log()
        log.prompt(0, "go")
        log.request(1, [2], usage={"input_tokens": 2, "output_tokens": 217, "cache_read_input_tokens": 31776,
                                   "cache_creation_input_tokens": 14709},
                    attributionSkill="dataviz", tools=[("t1", "Bash", {}), ("a1", "Agent", {"subagent_type": "web-fetch"})])
        log.result(3, "t1", is_error=True)
        log.result(9, "a1")
        log.raw({"type": "system", "subtype": "compact_boundary", "timestamp": ts(9.5),
                 "compactMetadata": {"trigger": "auto", "preTokens": 180000}})
        log.request(10, [11])
        sub = Log()
        sub.request(3.5, [5], model="claude-haiku-5-5")
        self.box.add_subagent(SID, "x", {"agentType": "web-fetch", "toolUseId": "a1", "spawnDepth": 1,
                                         "model": "claude-haiku-5-5"}, sub)
        log.write(self.box.session_path(SID))
        self.root, self.stats = tracer.build_trace(self.box.session_path(SID))
        exporters.load(self.out.name)

    def tearDown(self):
        if self._env is None:
            os.environ.pop("AGENT_TRACE_EXPORTERS", None)
        else:
            os.environ["AGENT_TRACE_EXPORTERS"] = self._env
        exporters.REGISTRY.pop("sqlite", None)  # the example connector, when a test loaded it
        self.box.close()
        self.out.cleanup()

    def path(self, name):
        return os.path.join(self.out.name, name)

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = tracer.main(["--root", self.box.root, "--session", SID[:8]] + list(args))
        return code, out.getvalue(), err.getvalue()


class Rows(Base):
    def test_builtins_registered(self):
        self.assertTrue({"otlp", "jsonl", "csv", "duckdb", "iceberg"} <= set(exporters.REGISTRY))

    def test_one_row_per_span_with_every_column(self):
        rows = exporters.Context(self.root, self.stats, {}).rows
        self.assertEqual(len(rows), len(list(self.root.walk())))
        for r in rows:
            self.assertEqual(list(r), exporters.COLUMN_NAMES)
        kinds = [r["kind"] for r in rows]
        self.assertEqual(kinds[0], "session")
        self.assertEqual(kinds.count("event"), 1)  # the compaction

    def test_ids_match_the_otlp_export_and_parents_exist(self):
        rows = exporters.flatten(self.root, {})
        ids = {r["span_id"] for r in rows}
        req = otlp.build_request(self.root, {})
        otlp_ids = {s["spanId"] for s in req["resourceSpans"][0]["scopeSpans"][0]["spans"]}
        self.assertTrue(otlp_ids <= ids)  # every OTLP span is a row; compactions are rows here, events there
        self.assertEqual(sum(1 for r in rows if r["parent_span_id"] is None), 1)
        self.assertTrue(all(r["parent_span_id"] in ids for r in rows if r["parent_span_id"]))
        self.assertEqual({r["trace_id"] for r in rows}, {otlp.trace_id(SID)})

    def test_fields_carry_turn_errors_tokens_and_subagents(self):
        rows = exporters.flatten(self.root, {})
        bash = next(r for r in rows if r["kind"] == "tool" and r["name"] == "Bash")
        self.assertTrue(bash["error"])
        self.assertEqual(bash["turn"], 1)
        first = next(r for r in rows if r["kind"] == "request")
        self.assertEqual(first["output_tokens"], 217)
        self.assertEqual(first["cache_read_tokens"], 31776)
        self.assertEqual(first["skill"], "dataviz")
        sub = next(r for r in rows if r["kind"] == "subagent")
        self.assertEqual(sub["agent_type"], "web-fetch")

    def test_cost_uses_fitted_prices_when_given(self):
        prices = {"claude-opus-5-5": {k: 1e-6 for k, _ in __import__("rollup").PRICE_FEATURES}}
        rows = exporters.flatten(self.root, prices)
        self.assertTrue(any(r["cost_usd"] for r in rows if r["kind"] == "request"))
        self.assertTrue(all(r["cost_usd"] is None for r in rows if r["kind"] != "request"))

    def test_parse_spec_and_default_paths(self):
        self.assertEqual(exporters.parse_spec("CSV"), ("csv", None))
        self.assertEqual(exporters.parse_spec("csv=C:\\x\\y.csv"), ("csv", "C:\\x\\y.csv"))
        csv_default = exporters.REGISTRY["csv"]().default_path(SID, "/base")
        self.assertEqual(os.path.basename(csv_default), "4f1c2b3a.spans.csv")
        self.assertEqual(os.path.basename(exporters.REGISTRY["duckdb"]().default_path(SID, "/base")), "traces.duckdb")


class Cli(Base):
    def test_jsonl_and_csv_round_trip(self):
        code, text, _ = self.run_cli("--export", "jsonl=" + self.path("s.jsonl"), "--export", "csv=" + self.path("s.csv"))
        self.assertEqual(code, 0)
        n = len(list(self.root.walk()))
        self.assertIn("JSON Lines (%d spans)" % n, text)
        self.assertIn("CSV (%d spans)" % n, text)
        with open(self.path("s.jsonl"), encoding="utf-8") as f:
            objs = [json.loads(line) for line in f]
        self.assertEqual(len(objs), n)
        self.assertEqual(list(objs[0]), exporters.COLUMN_NAMES)
        self.assertTrue(objs[0]["start"].endswith("+00:00"))
        with open(self.path("s.csv"), encoding="utf-8", newline="") as f:
            table = list(csv.reader(f))
        self.assertEqual(table[0], exporters.COLUMN_NAMES)
        self.assertEqual(len(table), n + 1)

    def test_export_otlp_matches_the_otlp_flag(self):
        self.run_cli("--otlp", self.path("a.json"), "--export", "otlp=" + self.path("b.json"))
        with open(self.path("a.json"), encoding="utf-8") as a, open(self.path("b.json"), encoding="utf-8") as b:
            self.assertEqual(json.load(a), json.load(b))

    def test_unknown_format_fails_before_tracing(self):
        code, text, err = self.run_cli("--export", "parquet")
        self.assertEqual(code, 1)
        self.assertIn("unknown export format parquet", err)
        self.assertNotIn("Slowest", text)

    def test_missing_optional_library_is_reported_not_fatal(self):
        saved = {m: sys.modules.get(m) for m in ("duckdb", "pyiceberg", "pyarrow")}
        try:
            for m in saved:
                sys.modules[m] = None  # makes `import m` raise ImportError
            code, text, _ = self.run_cli("--export", "duckdb=" + self.path("t.duckdb"),
                                         "--export", "iceberg=" + self.path("wh"), "--export", "csv=" + self.path("s.csv"))
        finally:
            for m, v in saved.items():
                if v is None:
                    sys.modules.pop(m, None)
                else:
                    sys.modules[m] = v
        self.assertEqual(code, 0)
        self.assertIn("Skipped duckdb export: it needs the duckdb library (pip install duckdb)", text)
        self.assertIn("Skipped iceberg export", text)
        self.assertIn("pyiceberg[sql-sqlite,pyarrow]", text)
        self.assertIn("CSV (", text)  # the other exports still ran

    def test_list_exporters_needs_no_session(self):
        out = io.StringIO()
        with redirect_stdout(out):
            code = tracer.main(["--root", self.box.root, "--list-exporters"])
        self.assertEqual(code, 0)
        for name in ("otlp", "jsonl", "csv", "duckdb", "iceberg"):
            self.assertIn("  %s " % name, out.getvalue())


class UserConnectors(Base):
    def test_example_sqlite_connector_is_discovered_and_works(self):
        os.environ["AGENT_TRACE_EXPORTERS"] = EXAMPLES
        out = io.StringIO()
        with redirect_stdout(out):
            tracer.main(["--root", self.box.root, "--list-exporters"])
        self.assertIn("sqlite", out.getvalue())
        db = self.path("t.sqlite")
        for _ in range(2):  # re-export replaces this session's rows
            code, text, _ = self.run_cli("--export", "sqlite=" + db)
            self.assertEqual(code, 0)
        con = sqlite3.connect(db)
        try:
            n = con.execute("select count(*) from spans where session_id = ?", (SID,)).fetchone()[0]
            errors = con.execute("select count(*) from spans where error = 1").fetchone()[0]
        finally:
            con.close()
        self.assertEqual(n, len(list(self.root.walk())))
        self.assertGreaterEqual(errors, 1)

    def test_broken_connector_is_reported_and_others_still_run(self):
        with open(os.path.join(self.user, "broken.py"), "w", encoding="utf-8") as f:
            f.write("raise RuntimeError('oops')\n")
        code, text, _ = self.run_cli("--export", "csv=" + self.path("s.csv"))
        self.assertEqual(code, 0)
        self.assertIn("Skipped exporter", text)
        self.assertIn("RuntimeError: oops", text)
        self.assertIn("CSV (", text)

    def test_a_failing_export_is_reported_not_fatal(self):
        with open(os.path.join(self.user, "boom.py"), "w", encoding="utf-8") as f:
            f.write("from exporters import Exporter, register\n\n@register\nclass Boom(Exporter):\n"
                    "    name = 'boom'\n    def export(self, ctx, path):\n        raise ValueError('disk full')\n")
        try:
            code, text, _ = self.run_cli("--export", "boom=" + self.path("x"))
        finally:
            exporters.REGISTRY.pop("boom", None)
        self.assertEqual(code, 0)
        self.assertIn("boom export failed: ValueError: disk full", text)
        self.assertIn("Slowest", text)  # the summary still printed


@unittest.skipUnless(has("duckdb"), "duckdb not installed (optional connector)")
class DuckDbConnector(Base):
    def test_writes_typed_table_and_reexport_replaces(self):
        import duckdb
        db = self.path("t.duckdb")
        for _ in range(2):
            code, text, _ = self.run_cli("--export", "duckdb=" + db)
            self.assertIn("DuckDB (", text)
        con = duckdb.connect(db)
        try:
            n = con.execute("select count(*) from spans").fetchone()[0]
            types = dict(con.execute("select column_name, data_type from information_schema.columns "
                                     "where table_name = 'spans'").fetchall())
        finally:
            con.close()
        self.assertEqual(n, len(list(self.root.walk())))
        self.assertEqual(types["start"], "TIMESTAMP WITH TIME ZONE")
        self.assertEqual(types["error"], "BOOLEAN")


@unittest.skipUnless(has("pyiceberg") and has("pyarrow") and has("sqlalchemy"), "pyiceberg not installed (optional connector)")
class IcebergConnector(Base):
    def test_writes_table_and_reexport_replaces(self):
        import warnings
        from pyiceberg.catalog.sql import SqlCatalog
        wh = self.path("wh")
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            for _ in range(2):
                code, text, _ = self.run_cli("--export", "iceberg=" + wh)
                self.assertIn("Iceberg (", text)
            w = wh.replace("\\", "/")
            cat = SqlCatalog("agent_trace", uri="sqlite:///%s/catalog.db" % w, warehouse=w)
            table = cat.load_table("agent_trace.spans").scan().to_arrow()
            cat.engine.dispose()
        self.assertEqual(table.num_rows, len(list(self.root.walk())))
        self.assertEqual(table.schema.field("start").type.tz, "UTC")


if __name__ == "__main__":
    unittest.main()
