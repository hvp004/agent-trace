"""Pluggable exporters ("connectors"): write one session's spans in any format.

Built in:
  otlp     OpenTelemetry OTLP/JSON file                         standard library
  jsonl    one JSON object per span                             standard library
  csv      one row per span                                     standard library
  duckdb   a `spans` table in a DuckDB database file            optional: pip install duckdb
  iceberg  an Apache Iceberg table (local SQLite catalog)       optional: pip install "pyiceberg[sql-sqlite,pyarrow]"

Your own: put a .py file that subclasses Exporter and decorates it with @register in
~/.claude/agent-trace/exporters/ (or the folder named by $AGENT_TRACE_EXPORTERS). It is loaded the
next time --export or --list-exporters runs. See docs/CONNECTORS.md.

Every tabular exporter gets the same flat rows from `Context.rows`, one per span, with the columns in
COLUMNS. Span ids are the ones the OTLP export uses, so rows from different formats join.
"""
import glob
import importlib
import importlib.util
import os

REGISTRY = {}  # name -> Exporter subclass

BUILTIN_MODULES = ("otlp_json", "jsonl", "csv_out", "duckdb_out", "iceberg_out")

# (column, type). Types: string, int, float, bool, timestamp (timezone-aware UTC).
COLUMNS = [
    ("session_id", "string"), ("trace_id", "string"), ("span_id", "string"), ("parent_span_id", "string"),
    ("depth", "int"), ("kind", "string"), ("name", "string"),
    ("start", "timestamp"), ("end", "timestamp"), ("duration_s", "float"),
    ("error", "bool"), ("error_type", "string"), ("turn", "int"),
    ("model", "string"), ("input_tokens", "int"), ("output_tokens", "int"),
    ("cache_read_tokens", "int"), ("cache_creation_tokens", "int"), ("cost_usd", "float"),
    ("thinking_ms", "int"), ("skill", "string"), ("plugin", "string"),
    ("mcp_server", "string"), ("mcp_tool", "string"), ("agent_type", "string"), ("waited_on_user", "bool"),
]
COLUMN_NAMES = [c for c, _ in COLUMNS]


class MissingLibrary(Exception):
    """An optional exporter's library isn't installed. `hint` is the install command."""

    def __init__(self, library, hint):
        Exception.__init__(self, "needs the %s library (%s)" % (library, hint))
        self.library = library
        self.hint = hint


class Exporter(object):
    """Base class for an exporter. Subclass it, set the class attributes, implement export()."""

    name = None          # what users type after --export
    description = ""     # one line for --list-exporters
    extension = None     # default file extension (".csv"); None for a folder
    shared = False       # True: the default path collects every session (a database), not one file each
    shared_name = None   # file or folder name of the shared default, e.g. "traces.duckdb"
    install = None       # install command shown when an optional library is missing

    def default_path(self, session_id, base_dir):
        if self.shared:
            return os.path.join(base_dir, self.shared_name or self.name)
        return os.path.join(base_dir, "%s%s" % (session_id[:8], self.extension or ""))

    def export(self, ctx, path):
        """Write ctx's session to `path`; return a one-line description of what was written."""
        raise NotImplementedError


def register(cls):
    """Class decorator: make an Exporter subclass available to --export."""
    if not cls.name:
        raise ValueError("an exporter needs a name")
    REGISTRY[cls.name] = cls
    return cls


def require(module, library=None, hint=None):
    """Import an optional library, or raise MissingLibrary with an install hint."""
    try:
        return importlib.import_module(module)
    except ImportError:
        lib = library or module.split(".")[0]
        raise MissingLibrary(lib, hint or "pip install %s" % lib)


def user_dir(base_dir):
    return os.environ.get("AGENT_TRACE_EXPORTERS") or os.path.join(base_dir, "exporters")


def load(base_dir):
    """Import the built-in exporters and any in the user's exporters folder. Returns a list of warnings
    (a user exporter that fails to import is reported, never fatal)."""
    warnings = []
    for m in BUILTIN_MODULES:
        importlib.import_module("%s.%s" % (__name__, m))
    folder = user_dir(base_dir)
    for path in sorted(glob.glob(os.path.join(folder, "*.py"))):
        mod_name = "agent_trace_user_exporter_%s" % os.path.splitext(os.path.basename(path))[0]
        try:
            spec = importlib.util.spec_from_file_location(mod_name, path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
        except Exception as e:  # a broken connector must not break tracing
            warnings.append("Skipped exporter %s: %s: %s" % (path, type(e).__name__, e))
    return warnings


def parse_spec(spec):
    """'csv' -> ('csv', None); 'csv=out/x.csv' -> ('csv', 'out/x.csv')."""
    name, sep, path = spec.partition("=")
    return name.strip().lower(), (path.strip() or None) if sep else None


class Context(object):
    """What an exporter gets: the span tree, parse stats, fitted prices, and flat rows on demand."""

    def __init__(self, root, stats, prices):
        self.root = root
        self.stats = stats
        self.prices = prices
        self._rows = None

    @property
    def session_id(self):
        return self.root.name

    @property
    def rows(self):
        if self._rows is None:
            self._rows = flatten(self.root, self.prices)
        return self._rows


def _int(v):
    try:
        return int(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


def flatten(root, prices):
    """One dict per span (keys = COLUMN_NAMES), parents before children, ids matching the OTLP export."""
    import otlp
    import rollup
    tid = otlp.trace_id(root.name)
    rows = []

    def emit(s, parent_sid, path, depth, turn):
        a = s.attrs
        sid = otlp.span_id(root.name, path)
        if s.kind == "turn":
            turn = _int(a.get("claude.turn"))
        cost = rollup.request_cost(a, prices) if s.kind == "request" else None
        rows.append({
            "session_id": root.name, "trace_id": tid, "span_id": sid, "parent_span_id": parent_sid,
            "depth": depth, "kind": s.kind, "name": s.name,
            "start": s.start, "end": s.end, "duration_s": round(s.duration, 3),
            "error": bool(s.error), "error_type": a.get("error.type"), "turn": turn,
            "model": a.get("gen_ai.request.model"),
            "input_tokens": _int(a.get("gen_ai.usage.input_tokens")),
            "output_tokens": _int(a.get("gen_ai.usage.output_tokens")),
            "cache_read_tokens": _int(a.get("gen_ai.usage.cache_read_input_tokens")),
            "cache_creation_tokens": _int(a.get("gen_ai.usage.cache_creation_input_tokens")),
            "cost_usd": round(cost, 6) if cost is not None else None,
            "thinking_ms": _int(a.get("claude.thinking_ms")),
            "skill": a.get("claude.skill"), "plugin": a.get("claude.plugin"),
            "mcp_server": a.get("mcp.server") or a.get("claude.caused_by_mcp_server"),
            "mcp_tool": a.get("mcp.tool") or a.get("claude.caused_by_mcp_tool"),
            "agent_type": a.get("claude.agent_type") or (s.name if s.kind == "subagent" else None),
            "waited_on_user": bool(a.get("claude.waited_on_user")),
        })
        for i, c in enumerate(s.children):
            emit(c, sid, "%s/%d" % (path, i), depth + 1, turn)

    emit(root, None, "0", 0, None)
    return rows


def as_text(v):
    """A cell as plain text for text formats: timestamps in ISO 8601, None as empty."""
    if v is None:
        return ""
    if hasattr(v, "isoformat"):
        return v.isoformat()
    return v
