"""agent-trace Markdown report: one session's summary as a .md file you can keep, diff or paste into a PR.

Stdlib only. Same numbers as the terminal summary (rollup.session_summary), laid out as Markdown tables, plus the
full span tree in a collapsed block. Prompt text appears only when the trace was built with --content.
"""
import os
import re
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # sibling imports, also under `python -I`
import rollup  # noqa: E402
import tracer  # noqa: E402

TOP = 10
COST_NOTE = "Cost is API-equivalent, priced from your own cost-state records; a subscription isn't billed extra."


def default_path(session_id):
    return os.path.join(os.path.expanduser("~"), ".claude", "agent-trace", "%s.md" % session_id[:8])


def cell(v):
    """One table cell: a single line, with characters that would break the table or turn into markup escaped."""
    s = " ".join(str(v).split())
    if not s:
        return " "
    return re.sub(r"([\\|*_`<>\[\]#~])", r"\\\1", s)


def table(head, body, right=()):
    """A Markdown table; columns whose index is in `right` are right-aligned (numbers)."""
    lines = ["| " + " | ".join(head) + " |",
             "|" + "|".join("---:" if i in right else "---" for i in range(len(head))) + "|"]
    lines += ["| " + " | ".join(cell(c) for c in row) + " |" for row in body]
    return lines


def money(v, places=2):
    return "-" if v is None else ("$%.*f" % (places, v))


def fence(text):
    """A code fence longer than any backtick run inside the text."""
    longest = max([len(m) for m in re.findall(r"`+", text)] or [0])
    return "`" * max(3, longest + 1)


def render_md(root, stats, prices, top=TOP, session_file=None, now=None):
    d = rollup.session_summary(root, stats, prices, top)
    n = tracer.fmt_n
    dur = tracer.fmt_dur
    now = now or datetime.now(timezone.utc)
    out = ["# agent-trace · session %s" % cell(tracer.session_label(root)), ""]
    out.append(cell(d["header"]))
    meta = "Session `%s`" % root.name
    if session_file:
        meta += " · log `%s`" % os.path.basename(session_file)
    meta += " · report written %s" % now.strftime("%Y-%m-%d %H:%M UTC")
    out += ["", meta]
    if d["background"]:
        out += ["", "> \\" + cell(d["background"])]  # the line starts with "+", which would start a list

    if d["turns"]:
        with_prompt = any(t["prompt"] for t in d["turns"])
        head = ["Turn", "Time", "Requests", "In", "Out", "Cost", "Error"] + (["Prompt"] if with_prompt else [])
        body = []
        for t in d["turns"]:
            row = [t["name"], dur(t["duration"]), t["requests"], n(t["tokens_in"]), n(t["tokens_out"]),
                   money(t["cost"]) if t["cost"] else "-", "✗" if t["error"] else ""]
            if with_prompt:
                row.append((" ".join((t["prompt"] or "").split()))[:120])
            body.append(row)
        out += ["", "## Slowest turns", ""] + table(head, body, right=(1, 2, 3, 4, 5))

    if d["requests"]:
        body = [["turn %d" % r["turn"], r["model"], dur(r["duration"]), n(r["tokens_in"]), n(r["tokens_out"]),
                 money(r["cost"], 3), ", ".join(r["caused_by"])] for r in d["requests"]]
        out += ["", "## Costliest requests", ""] + table(
            ["Turn", "Model", "Time", "In", "Out", "Cost", "Skill / agent"], body, right=(2, 3, 4, 5))

    if d["tools"]:
        body = [["turn %d" % t["turn"], t["name"], dur(t["duration"]),
                 ", ".join(x for x in ("waited on you" if t["waited_on_user"] else "", "✗" if t["error"] else "") if x)]
                for t in d["tools"]]
        out += ["", "## Slowest tool calls", ""] + table(["Turn", "Tool", "Time", "Note"], body, right=(2,))

    if d["errors"]:
        out += ["", "## Errors", ""] + ["- %s ×%d" % (cell(k), v) for k, v in d["errors"]]

    out += ["", "## Rollups", "", "**%s**" % cell(d["headline"])]
    for dim in ("skill", "plugin", "mcp", "agent", "model", "tool"):
        items = d["table"][dim]
        if not items:
            continue
        out += ["", "### " + rollup.TITLES[dim], ""]
        if dim == "tool":
            body = [[r["key"], r["calls"], rollup.fmt_s(r["p50_s"]), rollup.fmt_s(r["p95_s"]), r["errors"]]
                    for r in items]
            out += table(["Tool", "Calls", "p50", "p95", "Errors"], body, right=(1, 2, 3, 4))
            continue
        body = []
        for r in items:
            cost, share = rollup.fmt_cost(r)
            body.append([r["key"], r["calls"], rollup.fmt_s(r["p50_s"]), rollup.fmt_s(r["p95_s"]), n(r["tokens_in"]),
                         n(r["tokens_out"]), cost, share, r["errors"]])
        out += table(["Name", "Calls", "p50", "p95", "In", "Out", "Cost", "Share", "Errors"], body,
                     right=(1, 2, 3, 4, 5, 6, 7, 8))

    tree = tracer.render_tree(root, stats)
    f = fence(tree)
    out += ["", "## Span tree", "", "<details><summary>All %d turns as a span tree</summary>" % root.attrs["claude.turns"],
            "", f + "text", tree, f, "", "</details>", ""]
    if d["unpriced"]:
        out.append("\\* No fitted price for %s; those requests count toward tokens, not cost." % cell(", ".join(d["unpriced"])))
        out.append("")
    out += [COST_NOTE, ""]
    return "\n".join(out)


def write_md(root, stats, prices, path, session_file=None):
    path = os.path.abspath(os.path.expanduser(path))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(render_md(root, stats, prices, session_file=session_file))
    return path
