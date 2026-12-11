#!/usr/bin/env python3
"""agent-trace rollups: which skill, plugin, MCP server, sub-agent, model and tool cost the most time and tokens.

Stdlib only. Reads logs, never writes to them, never sends anything over the network.

Usage:
  rollup.py [--cwd PATH | --all-projects] [--days N] [--root DIR] [--format text|json] [--top N]
            [--html [PATH]] [--no-waterfalls]

Cost is API-equivalent: on a subscription plan nothing extra is billed. Prices are not hard-coded. They are
fitted per model from the `cost-state` records Claude Code writes (session cost and per-model token counts),
which determine each model's price per token type exactly. A model that never appears in a cost-state record
has no price; its requests count toward tokens but not cost, and the output says so.
"""
import sys
if sys.version_info < (3, 8):  # checked before anything else, so an old Python gets this line, not a traceback
    sys.exit("agent-trace needs Python 3.8 or newer; this is Python %d.%d." % tuple(sys.version_info[:2]))
import argparse
import json
import os
import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # sibling import, also under `python -I`
import tracer  # noqa: E402

# cost-state modelUsage key -> request span attribute (per token)
PRICE_FEATURES = (
    ("inputTokens", "gen_ai.usage.input_tokens"),
    ("outputTokens", "gen_ai.usage.output_tokens"),
    ("cacheReadInputTokens", "gen_ai.usage.cache_read_input_tokens"),
    ("cacheCreationEphemeral5mInputTokens", "claude.cache_creation_5m_tokens"),
    ("cacheCreationEphemeral1hInputTokens", "claude.cache_creation_1h_tokens"),
    ("webSearchRequests", "claude.web_search_requests"),
)
MAX_FIT_ERROR = 0.01  # a fit that misses any observed session cost by more than 1% is not trusted


# --- prices ----------------------------------------------------------------------------------

def _solve(a, b):
    """Gaussian elimination with partial pivoting; None if singular."""
    n = len(a)
    m = [row[:] + [b[i]] for i, row in enumerate(a)]
    for c in range(n):
        piv = max(range(c, n), key=lambda r: abs(m[r][c]))
        if abs(m[piv][c]) < 1e-12:
            return None
        m[c], m[piv] = m[piv], m[c]
        for r in range(n):
            if r != c and m[r][c]:
                f = m[r][c] / m[c][c]
                m[r] = [x - f * y for x, y in zip(m[r], m[c])]
    return [m[i][n] / m[i][i] for i in range(n)]


def fit_prices(usages):
    """Per-token prices for one model from cost-state modelUsage dicts, or None if they don't pin them down."""
    feats = [k for k, _ in PRICE_FEATURES if any(u.get(k) for u in usages)]
    rows = [u for u in usages if isinstance(u.get("costUSD"), (int, float))]
    if not feats or len(rows) < len(feats):
        return None
    raw = [[float(u.get(f) or 0) for f in feats] for u in rows]
    # scale each column to [0, 1] so token counts (millions) and web searches (a few) solve together
    scale = [max(abs(r[j]) for r in raw) or 1.0 for j in range(len(feats))]
    x = [[v / s for v, s in zip(r, scale)] for r in raw]
    y = [float(u["costUSD"]) for u in rows]
    k = len(feats)
    a = [[sum(r[i] * r[j] for r in x) for j in range(k)] for i in range(k)]
    b = [sum(r[i] * yy for r, yy in zip(x, y)) for i in range(k)]
    w = _solve(a, b)
    if w is None:
        return None
    per_unit = [c / s for c, s in zip(w, scale)]
    for r, yy in zip(raw, y):
        got = sum(c * v for c, v in zip(per_unit, r))
        if abs(got - yy) > MAX_FIT_ERROR * max(yy, 0.01):
            return None
    # $ per token, rounded at the per-million level to drop float noise
    prices = {f: max(0.0, round(c * 1e6, 6)) / 1e6 for f, c in zip(feats, per_unit)}
    return {k: prices.get(k, 0.0) for k, _ in PRICE_FEATURES}


def load_prices(root):
    """{model: {modelUsage key: $ per token}} fitted from every cost-state record under `root`."""
    by_model = defaultdict(dict)  # model -> {usage snapshot json: usage}, deduplicated
    for path in tracer.session_files(root):
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                for line in f:
                    if '"cost-state"' not in line:  # cheap pre-filter: most lines are never parsed
                        continue
                    try:
                        rec = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if rec.get("type") != "cost-state":
                        continue
                    for model, u in (rec.get("modelUsage") or {}).items():
                        if isinstance(u, dict):
                            by_model[model][json.dumps(u, sort_keys=True)] = u
        except OSError:
            continue
    out = {}
    for model, snaps in by_model.items():
        p = fit_prices(list(snaps.values()))
        if p:
            out[model] = p
    return out


def request_cost(attrs, prices):
    """API-equivalent $ for one request span, or None if its model has no fitted price."""
    p = prices.get(attrs.get("gen_ai.request.model"))
    if p is None:
        return None
    return sum(p[k] * float(attrs.get(a) or 0) for k, a in PRICE_FEATURES)


# --- helpers ---------------------------------------------------------------------------------

def pct(values, q):
    """Nearest-rank percentile."""
    if not values:
        return None
    v = sorted(values)
    idx = max(0, min(len(v) - 1, int(-(-q * len(v) // 100)) - 1))
    return v[idx]


def tokens_in(a):
    return tracer.tokens_in(a)


def with_turns(root):
    """Yield (turn number, span) for every span below the turns, sub-agents included."""
    for turn in root.children:
        n = turn.attrs.get("claude.turn", 0)
        for c in turn.children:
            for s in c.walk():
                yield n, s


class Group(object):
    __slots__ = ("calls", "durations", "tin", "tout", "cost", "priced", "requests", "errors")

    def __init__(self):
        self.calls = 0
        self.durations = []
        self.tin = self.tout = 0
        self.cost = 0.0
        self.priced = True
        self.requests = 0
        self.errors = 0

    def add_tokens(self, req, prices):
        a = req.attrs
        self.requests += 1
        self.tin += tokens_in(a)
        self.tout += a.get("gen_ai.usage.output_tokens", 0)
        c = request_cost(a, prices)
        if c is not None:
            self.cost += c
        elif tokens_in(a) or a.get("gen_ai.usage.output_tokens"):  # a zero-token API error costs nothing
            self.priced = False


# --- rollups ---------------------------------------------------------------------------------

DIMENSIONS = ("skill", "plugin", "mcp", "agent", "model", "tool")
NO_SKILL = "(no skill)"


def mcp_key(server):
    """Attribution says "claude.ai Gmail"; tool names say mcp__claude_ai_Gmail__…: use the tool-name form."""
    return re.sub(r"[^A-Za-z0-9_-]", "_", server)


def itemized_cost(root, prices):
    return sum(request_cost(s.attrs, prices) or 0 for s in root.walk() if s.kind == "request")


def background_cost(roots, prices, cutoff=None):
    """Logged session cost (cost-state) minus the cost of the requests the log itemizes.

    Claude Code also makes calls the log doesn't record as requests (likely the auto-mode permission classifier,
    titles, web-fetch summaries). cost-state is per whole session, so only sessions that started inside the
    range count.
    """
    total = 0.0
    for r in roots:
        logged = r.attrs.get("claude.cost_usd")
        if logged is None or (cutoff is not None and (r.start is None or r.start < cutoff)):
            continue
        total += max(0.0, logged - itemized_cost(r, prices))
    return total


def rollup(roots, prices, cutoff=None):
    """Aggregate spans from session roots into {dimension: {key: Group}} plus totals."""
    groups = {d: defaultdict(Group) for d in DIMENSIONS}
    total = Group()

    def keep(s):
        return cutoff is None or (s.start is not None and s.start >= cutoff)

    for root in roots:
        for _, s in with_turns(root):
            if not keep(s):
                continue
            a = s.attrs
            if s.kind == "request":
                total.add_tokens(s, prices)
                total.calls += 1
                total.errors += int(s.error)
                keys = [("skill", a.get("claude.skill") or NO_SKILL), ("model", s.name)]
                if a.get("claude.plugin"):
                    keys.append(("plugin", a["claude.plugin"]))
                if a.get("claude.caused_by_mcp_server"):
                    keys.append(("mcp", mcp_key(a["claude.caused_by_mcp_server"])))
                for dim, key in keys:
                    g = groups[dim][key]
                    g.add_tokens(s, prices)
                    if dim in ("skill", "model", "plugin"):  # a request is a "call" for these
                        g.calls += 1
                        g.durations.append(s.duration)
                        g.errors += int(s.error)
            elif s.kind == "tool":
                waited = a.get("claude.waited_on_user")
                g = groups["tool"][s.name if not a.get("mcp.server") else "mcp:" + a["mcp.server"]]
                g.calls += 1
                g.errors += int(s.error)
                if not waited:  # a human approval isn't tool latency
                    g.durations.append(s.duration)
                if a.get("mcp.server"):
                    m = groups["mcp"][a["mcp.server"]]
                    m.calls += 1
                    m.errors += int(s.error)
                    if not waited:
                        m.durations.append(s.duration)
            elif s.kind == "subagent":
                g = groups["agent"][s.name]
                g.calls += 1
                g.durations.append(s.duration)
                for x in s.walk():
                    if x.kind == "request":
                        g.add_tokens(x, prices)
                    if x is not s and x.error:
                        g.errors += 1
    return groups, total


def rows(groups, total, top=None):
    out = {}
    for dim in DIMENSIONS:
        items = []
        for key, g in groups[dim].items():
            items.append({
                "key": key,
                "calls": g.calls,
                "p50_s": round(pct(g.durations, 50), 3) if g.durations else None,
                "p95_s": round(pct(g.durations, 95), 3) if g.durations else None,
                "requests": g.requests,
                "tokens_in": g.tin,
                "tokens_out": g.tout,
                "cost_usd": round(g.cost, 4) if (g.requests and (g.cost or g.priced)) else None,
                "cost_share": round(g.cost / total.cost, 4) if (g.requests and total.cost) else None,
                "cost_complete": g.priced,
                "errors": g.errors,
            })
        if dim == "tool":
            items.sort(key=lambda r: (-(r["calls"]), r["key"]))
        else:
            items.sort(key=lambda r: (-(r["cost_usd"] or 0), -r["tokens_in"], r["key"]))
        out[dim] = items[:top] if top else items
    return out


def headline(table):
    """The direct answer to "which skill eats my tokens": the costliest named skill."""
    named = [r for r in table["skill"] if r["key"] != NO_SKILL]
    if not named:
        return "No requests were attributed to a skill in this range."
    r = named[0]
    share = " · %.1f%% of cost" % (100 * r["cost_share"]) if r["cost_share"] is not None else ""
    return "Top skill by cost: %s%s · %s in · %s out · %d requests" % (
        r["key"], share, tracer.fmt_n(r["tokens_in"]), tracer.fmt_n(r["tokens_out"]), r["requests"])


# --- text output -----------------------------------------------------------------------------

TITLES = {"skill": "Skills", "plugin": "Plugins", "mcp": "MCP servers (calls = tool calls; tokens = requests after their results)",
          "agent": "Sub-agents", "model": "Models", "tool": "Tools"}


def fmt_s(v):
    return "-" if v is None else tracer.fmt_dur(v)


def fmt_cost(r):
    if r["cost_usd"] is None:
        return "-", "-"
    star = "" if r["cost_complete"] else "*"
    share = "-" if r["cost_share"] is None else "%.1f%%" % (100 * r["cost_share"])
    return "$%.2f%s" % (r["cost_usd"], star), share


def render_table(dim, items):
    if not items:
        return []
    lines = ["", TITLES[dim]]
    w = max(18, min(34, max(len(r["key"]) for r in items)))
    if dim == "tool":
        lines.append("  %-*s %7s %8s %8s %7s" % (w, "", "calls", "p50", "p95", "errors"))
        for r in items:
            lines.append("  %-*s %7d %8s %8s %7d" % (w, r["key"][:w], r["calls"], fmt_s(r["p50_s"]),
                                                     fmt_s(r["p95_s"]), r["errors"]))
        return lines
    lines.append("  %-*s %7s %8s %8s %8s %8s %9s %7s %7s" % (w, "", "calls", "p50", "p95", "in", "out", "cost",
                                                           "share", "errors"))
    for r in items:
        cost, share = fmt_cost(r)
        lines.append("  %-*s %7d %8s %8s %8s %8s %9s %7s %7d" % (
            w, r["key"][:w], r["calls"], fmt_s(r["p50_s"]), fmt_s(r["p95_s"]), tracer.fmt_n(r["tokens_in"]),
            tracer.fmt_n(r["tokens_out"]), cost, share, r["errors"]))
    return lines


def background_line(itemized, background):
    if background < 0.005:
        return None
    return ("+ $%.2f in background calls the log doesn't itemize (%.0f%% of logged cost; likely the permission "
            "classifier, titles and summaries). Shares below are of the itemized $%.2f."
            % (background, 100 * background / (itemized + background), itemized))


def render_rollup(table, total, title, unpriced, background=0.0):
    head = "%s · %d requests · %s in / %s out" % (title, total.requests, tracer.fmt_n(total.tin),
                                                 tracer.fmt_n(total.tout))
    if total.cost:
        head += " · $%.2f API-equivalent" % total.cost
    lines = [head]
    bg = background_line(total.cost, background)
    if bg:
        lines.append(bg)
    lines.append(headline(table))
    for dim in DIMENSIONS:
        lines += render_table(dim, table[dim])
    lines.append("")
    if unpriced:
        lines.append("* no fitted price for %s; those requests count toward tokens, not cost." % ", ".join(sorted(unpriced)))
    lines.append("Cost is API-equivalent, priced from your own cost-state records; a subscription isn't billed extra.")
    return "\n".join(lines)


def unpriced_models(roots, prices):
    return {s.name for r in roots for s in r.walk() if s.kind == "request" and request_cost(s.attrs, prices) is None
            and (tokens_in(s.attrs) or s.attrs.get("gen_ai.usage.output_tokens"))}


def session_summary(root, stats, prices, top=5):
    """The numbers behind a session summary, shared by the text and Markdown reports."""
    cost = itemized_cost(root, prices)
    out = {"header": tracer.session_header(root), "background": background_line(cost, background_cost([root], prices))}
    if cost and "claude.cost_usd" not in root.attrs:
        out["header"] += " · ~$%.2f" % cost

    out["turns"] = []
    turns = [t for t in root.children if t.attrs.get("claude.turn")]
    for t in sorted(turns, key=lambda t: -t.duration)[:top]:
        reqs = [x for x in t.walk() if x.kind == "request"]
        out["turns"].append({
            "name": t.name, "turn": t.attrs["claude.turn"], "duration": t.duration, "requests": len(reqs),
            "tokens_in": sum(tokens_in(x.attrs) for x in reqs),
            "tokens_out": sum(x.attrs.get("gen_ai.usage.output_tokens", 0) for x in reqs),
            "cost": sum(request_cost(x.attrs, prices) or 0 for x in reqs), "error": t.error,
            "prompt": t.attrs.get("claude.prompt")})

    spans = list(with_turns(root))
    reqs = [(n, s) for n, s in spans if s.kind == "request"]
    ranked = sorted(reqs, key=lambda p: -(request_cost(p[1].attrs, prices) or 0) - tokens_in(p[1].attrs) * 1e-12)
    out["requests"] = [{
        "turn": n, "model": s.name, "duration": s.duration, "tokens_in": tokens_in(s.attrs),
        "tokens_out": s.attrs.get("gen_ai.usage.output_tokens", 0), "cost": request_cost(s.attrs, prices),
        "caused_by": [s.attrs[k] for k in ("claude.skill", "claude.agent") if s.attrs.get(k)]} for n, s in ranked[:top]]
    tools = sorted([(n, s) for n, s in spans if s.kind == "tool"], key=lambda p: -p[1].duration)
    out["tools"] = [{"turn": n, "name": s.name, "duration": s.duration,
                     "waited_on_user": bool(s.attrs.get("claude.waited_on_user")), "error": s.error}
                    for n, s in tools[:top]]
    errs = defaultdict(int)
    for _, s in spans:
        if s.error and s.kind == "tool":
            errs[s.name] += 1
        elif s.error and s.kind == "request":
            errs["API " + str(s.attrs.get("error.type"))] += 1
    out["errors"] = sorted(errs.items(), key=lambda p: -p[1])

    groups, total = rollup([root], prices)
    out["table"] = rows(groups, total, top=top)
    out["headline"] = headline(out["table"])
    out["unpriced"] = sorted(unpriced_models([root], prices))
    return out


def render_session_summary(root, stats, prices, top=5):
    """Terminal summary of one session: slowest turns, costliest requests, slowest tools, errors, rollups."""
    d = session_summary(root, stats, prices, top)
    lines = [d["header"]]
    if d["background"]:
        lines.append(d["background"])
    if d["turns"]:
        lines += ["", "Slowest turns"]
        for t in d["turns"]:
            lines.append("  %s · %s · %d requests · %s in · %s out%s%s" % (
                t["name"], tracer.fmt_dur(t["duration"]), t["requests"], tracer.fmt_n(t["tokens_in"]),
                tracer.fmt_n(t["tokens_out"]), " · $%.2f" % t["cost"] if t["cost"] else "", " · ✗" if t["error"] else ""))
    if d["requests"]:
        lines += ["", "Costliest requests"]
        for r in d["requests"]:
            lines.append("  turn %d · %s · %s · %s in · %s out%s%s" % (
                r["turn"], r["model"], tracer.fmt_dur(r["duration"]), tracer.fmt_n(r["tokens_in"]),
                tracer.fmt_n(r["tokens_out"]), " · $%.3f" % r["cost"] if r["cost"] is not None else "",
                "".join(" · " + e for e in r["caused_by"])))
    if d["tools"]:
        lines += ["", "Slowest tool calls"]
        for t in d["tools"]:
            flags = (" · waited on you" if t["waited_on_user"] else "") + (" · ✗" if t["error"] else "")
            lines.append("  turn %d · %s · %s%s" % (t["turn"], t["name"], tracer.fmt_dur(t["duration"]), flags))
    if d["errors"]:
        lines += ["", "Errors: " + " · ".join("%s ×%d" % (k, v) for k, v in d["errors"])]
    lines += ["", d["headline"]]
    for dim in ("skill", "mcp", "agent", "model"):
        lines += render_table(dim, d["table"][dim])
    if d["unpriced"]:
        lines += ["", "* no fitted price for %s." % ", ".join(d["unpriced"])]
    return "\n".join(lines)


# --- CLI -------------------------------------------------------------------------------------

def write_rollup_page(args, paths, traces, prices, table, total, title, background, unpriced):
    """Write the rollup page and, unless --no-waterfalls, each session's waterfall in the same folder."""
    import rollup_html  # sibling modules, imported only when a page is asked for
    import waterfall_html
    out = os.path.abspath(os.path.expanduser(args.html or rollup_html.default_path()))
    folder = os.path.dirname(out)
    sessions = []
    for path, (root, stats) in zip(paths, traces):
        page = None
        if not args.no_waterfalls:
            name = "%s.html" % root.name[:8]
            waterfall_html.write_html(root, stats, prices, os.path.join(folder, name))
            page = name
        sessions.append(rollup_html.session_row(root, path, prices, page))
    sessions.sort(key=lambda s: s["start"] or "", reverse=True)
    data = rollup_html.build_data(sessions, table, total, title, background, unpriced, args.all_projects)
    out = rollup_html.write_html(data, out)
    extra = "" if args.no_waterfalls else " (+ %d session waterfalls next to it)" % len(sessions)
    return "HTML rollup: %s%s" % (out, extra)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Roll up Claude Code sessions per skill, plugin, MCP server, sub-agent, model and tool.")
    ap.add_argument("--root", default=tracer.default_root(), help="logs folder (default ~/.claude/projects)")
    ap.add_argument("--cwd", help="project folder (default: current folder)")
    ap.add_argument("--all-projects", action="store_true", help="every project, not just this folder")
    ap.add_argument("--days", type=float, default=7, help="only spans from the last N days (default 7; 0 = all)")
    ap.add_argument("--top", type=int, default=10, help="rows per table (default 10; 0 = all)")
    ap.add_argument("--format", choices=("text", "json"), default="text")
    ap.add_argument("--html", nargs="?", const="", metavar="PATH",
                    help="also write the HTML rollup page (default ~/.claude/agent-trace/rollup.html), "
                         "plus each session's waterfall next to it, linked from the sessions table")
    ap.add_argument("--no-waterfalls", action="store_true",
                    help="with --html: don't write the per-session waterfall pages")
    ap.add_argument("--exit-zero", action="store_true", help=argparse.SUPPRESS)  # used by the slash commands
    args = ap.parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

    cutoff = datetime.now(timezone.utc) - timedelta(days=args.days) if args.days else None
    project = None if args.all_projects else tracer.project_dir_name(args.cwd or os.getcwd())
    paths = tracer.session_files(args.root, project)
    if cutoff:
        paths = [p for p in paths if datetime.fromtimestamp(os.path.getmtime(p), timezone.utc) >= cutoff]
    if not paths:
        print("agent-trace: no sessions found for %s in the last %s days under %s" % (
            "all projects" if args.all_projects else "folder %s" % (args.cwd or os.getcwd()),
            args.days or "all", args.root), file=sys.stderr)
        return 1
    prices = load_prices(args.root)
    traces = [tracer.build_trace(p) for p in paths]
    roots = [t[0] for t in traces]
    groups, total = rollup(roots, prices, cutoff)
    background = background_cost(roots, prices, cutoff)
    table = rows(groups, total, top=args.top or None)
    unpriced = unpriced_models(roots, prices)
    scope = "all projects" if args.all_projects else (args.cwd or os.getcwd())
    title = "Rollup · %s · %s · %d sessions" % (scope, "last %g days" % args.days if args.days else "all time",
                                               len(roots))
    note = None
    if args.html is not None:
        note = write_rollup_page(args, paths, traces, prices, table, total, title, background, unpriced)
    if args.format == "json":
        json.dump({"scope": scope, "days": args.days, "sessions": len(roots), "requests": total.requests,
                   "tokens_in": total.tin, "tokens_out": total.tout, "cost_usd": round(total.cost, 4),
                   "background_cost_usd": round(background, 4),
                   "headline": headline(table), "unpriced_models": sorted(unpriced),
                   "prices_per_million": {m: {k: round(v * 1e6, 4) for k, v in p.items()} for m, p in prices.items()},
                   "rollups": table}, sys.stdout, ensure_ascii=False)
        sys.stdout.write("\n")
    else:
        sys.stdout.write(render_rollup(table, total, title, unpriced, background) + "\n")
    if note:  # keep JSON on stdout parseable
        (sys.stderr if args.format == "json" else sys.stdout).write(note + "\n")
    return 0


if __name__ == "__main__":
    try:
        rc = main()
    except SystemExit as e:  # argparse errors
        rc = e.code
    # The slash commands run `python3 … || python …`; exiting 0 for handled errors keeps that fallback
    # for "no python3" only, so an ordinary error isn't printed twice.
    sys.exit(0 if "--exit-zero" in sys.argv[1:] else rc)
