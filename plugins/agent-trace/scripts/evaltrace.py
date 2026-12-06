#!/usr/bin/env python3
"""agent-trace eval tracing: compare `claude plugin eval` runs with and without the plugin, per case.

Stdlib only. Reads the eval's result JSON and, when they were kept, each run's trace.

  claude plugin eval <plugin> --keep-temp --json eval.json     # keep each run's trace.jsonl
  evaltrace.py eval.json                                        # or a results folder / aggregate-result.json
  evaltrace.py eval.json --cleanup                              # also delete the kept temp folders it read

Without --keep-temp the eval deletes each run's trace when the run ends. The comparison then uses only what the
eval itself records (score, cost, duration, turns), and says so.

Run traces are the SDK stream-json format, not session logs: there are no api-request records, so a request's
start is the previous event's time (approximate), and each message's usage is a mid-stream snapshot (output
counts come out low). Run totals therefore come from the final `result` record, which is exact.
"""
import sys
if sys.version_info < (3, 8):  # checked before anything else, so an old Python gets this line, not a traceback
    sys.exit("agent-trace needs Python 3.8 or newer; this is Python %d.%d." % tuple(sys.version_info[:2]))
import argparse
import glob
import json
import os
import re
import shutil
import tempfile
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # sibling imports, also under `python -I`
import tracer  # noqa: E402
from tracer import Span, parse_ts  # noqa: E402

ARMS = ("with", "without")


# --- locating and loading results ------------------------------------------------------------

def find_result(path=None):
    """A results file from a path: a JSON file, a results/<timestamp> folder, or a folder holding results."""
    path = path or os.path.join(os.getcwd(), "evals", "results")
    if os.path.isfile(path):
        return path
    direct = os.path.join(path, "aggregate-result.json")
    if os.path.isfile(direct):
        return direct
    hits = glob.glob(os.path.join(path, "**", "aggregate-result.json"), recursive=True)
    return max(hits, key=os.path.getmtime) if hits else None


def load_result(path):
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict) or "cases" not in data:
        raise ValueError("%s is not a `claude plugin eval` result (no `cases`)" % path)
    return data


# --- one run's stream-json trace -> span tree ------------------------------------------------

def read_stream(path):
    recs = []
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(r, dict):
                recs.append(r)
    return recs


def _content(rec):
    c = (rec.get("message") or {}).get("content")
    return c if isinstance(c, list) else []


def _flat(recs, scope, start_hint, children_of):
    """Requests and tools for records whose parent_tool_use_id == scope; sub-agents nest under their tool."""
    spans, tools, msgs, order = [], {}, {}, []
    last_t = start_hint
    for r in recs:
        if r.get("parent_tool_use_id") != scope:
            continue
        t = parse_ts(r.get("timestamp"))
        if r.get("type") == "assistant":
            m = r.get("message") or {}
            key = m.get("id") or r.get("uuid") or str(len(order))
            if key not in msgs:
                msgs[key] = {"start": last_t or t, "end": t, "recs": []}
                order.append(key)
            g = msgs[key]
            g["end"] = t or g["end"]
            g["recs"].append(r)
            for c in _content(r):
                if isinstance(c, dict) and c.get("type") == "tool_use":
                    name = c.get("name") or "tool"
                    attrs = {"gen_ai.tool.name": name, "gen_ai.tool.call.id": c.get("id"), "claude.result": "missing"}
                    mm = tracer.MCP_RE.match(name)
                    if mm:
                        attrs["mcp.server"], attrs["mcp.tool"] = mm.group(1), mm.group(2)
                    inp = c.get("input") or {}
                    if name == "Skill" and inp.get("skill"):
                        attrs["claude.skill"] = inp["skill"]
                    if name in tracer.AGENT_TOOLS and inp.get("subagent_type"):
                        attrs["claude.agent_type"] = inp["subagent_type"]
                    tools[c.get("id")] = Span("tool", name, t, None, attrs)
        elif r.get("type") == "user":
            for c in _content(r):
                if isinstance(c, dict) and c.get("type") == "tool_result" and c.get("tool_use_id") in tools:
                    s = tools[c["tool_use_id"]]
                    s.end = t or s.start
                    s.error = bool(c.get("is_error"))
                    s.attrs["claude.result"] = "error" if s.error else "ok"
        if t:
            last_t = t
    for key in order:
        g = msgs[key]
        first = g["recs"][0]
        m = first.get("message") or {}
        usage = next(((x.get("message") or {}).get("usage") for x in reversed(g["recs"])
                      if (x.get("message") or {}).get("usage")), None)
        attrs = {"gen_ai.request.model": m.get("model"), "gen_ai.response.id": m.get("id"),
                 "claude.latency_source": "approx"}
        attrs.update(tracer._usage_attrs(usage))
        stop = ((g["recs"][-1].get("message") or {}).get("stop_reason"))
        attrs["gen_ai.response.finish_reasons"] = [stop] if stop else []
        err = m.get("model") == "<synthetic>" or any(x.get("error") for x in g["recs"])
        spans.append(Span("request", m.get("model") or "request", g["start"], g["end"], attrs, error=err))
    for tid, s in tools.items():
        if tid in children_of:  # a sub-agent ran inside this tool call
            sub_children = _flat(recs, tid, s.start, children_of)
            sub = Span("subagent", s.attrs.get("claude.agent_type") or "subagent", s.start, s.end,
                       {"claude.agent_type": s.attrs.get("claude.agent_type")})
            sub.children = sub_children
            s.children.append(sub)
        spans.append(s)
    spans.sort(key=lambda x: x.start or tracer.MIN_TS)
    return spans


def build_run_trace(path, label, started_at=None):
    """(root span, run totals) for one run's trace.jsonl."""
    recs = read_stream(path)
    start = parse_ts(started_at)
    children_of = {r.get("parent_tool_use_id") for r in recs if r.get("parent_tool_use_id")}
    flat = _flat(recs, None, start, children_of)
    times = [s.start for s in flat if s.start] + [s.end for s in flat if s.end] + ([start] if start else [])
    turn = Span("turn", "turn 1", min(times) if times else None, max(times) if times else None, {"claude.turn": 1})
    turn.children = flat
    turn.error = any(s.error for s in flat)
    root = Span("session", label, turn.start, turn.end, {"session.id": label})
    root.children = [turn]
    reqs = [s for s in root.walk() if s.kind == "request"]
    tools = [s for s in root.walk() if s.kind == "tool"]
    for k in ("gen_ai.usage.input_tokens", "gen_ai.usage.output_tokens",
              "gen_ai.usage.cache_read_input_tokens", "gen_ai.usage.cache_creation_input_tokens"):
        root.attrs[k] = sum(s.attrs.get(k, 0) for s in reqs)
    result = next((r for r in reversed(recs) if r.get("type") == "result"), {})
    root.attrs.update({
        "claude.turns": 1, "claude.requests": len(reqs), "claude.tool_calls": len(tools),
        "claude.tool_errors": sum(1 for s in tools if s.error),
        "claude.subagents": sum(1 for s in root.walk() if s.kind == "subagent"),
    })
    if isinstance(result.get("total_cost_usd"), (int, float)):
        root.attrs["claude.cost_usd"] = round(result["total_cost_usd"], 6)
    # Per-message usage in stream-json is a snapshot taken mid-stream (output counts come out low); the final
    # result record's per-model usage is exact, so run totals use it when present.
    usage = [u for u in (result.get("modelUsage") or {}).values() if isinstance(u, dict)]
    exact = bool(usage)
    if exact:
        tokens_in = sum(int(u.get("inputTokens") or 0) + int(u.get("cacheReadInputTokens") or 0)
                        + int(u.get("cacheCreationInputTokens") or 0) for u in usage)
        tokens_out = sum(int(u.get("outputTokens") or 0) for u in usage)
    else:
        tokens_in, tokens_out = tracer.tokens_in(root.attrs), root.attrs["gen_ai.usage.output_tokens"]
    totals = {
        "requests": len(reqs),
        "tokens_in": tokens_in,
        "tokens_out": tokens_out,
        "tokens_exact": exact,
        "tool_calls": len(tools),
        "tool_errors": root.attrs["claude.tool_errors"],
        "tools": dict(Counter(s.name for s in tools)),
        "skills": dict(Counter(s.attrs["claude.skill"] for s in tools if s.attrs.get("claude.skill"))),
        "subagents": root.attrs["claude.subagents"],
        "duration_ms": result.get("duration_ms"),
        "api_ms": result.get("duration_api_ms"),
        "first_token_ms": result.get("first_content_frame_ms"),
        "result_error": bool(result.get("is_error")),
    }
    return root, totals


# --- comparison ------------------------------------------------------------------------------

def run_metrics(run, case_name, arm, idx):
    """Metrics for one run: the eval's own numbers, plus trace numbers when the trace still exists."""
    m = {"score": run.get("score"), "passed": run.get("passed"), "cost": run.get("costUsd"),
         "duration_s": run.get("durationSeconds"), "turns": run.get("turns"), "error": run.get("error"),
         "trace": None}
    tp = run.get("tracePath")
    if tp and os.path.isfile(tp):
        _, totals = build_run_trace(tp, "%s/%s/%d" % (case_name, arm, idx + 1), run.get("startedAt"))
        m["trace"] = totals
        if totals.get("duration_ms"):
            m["duration_s"] = totals["duration_ms"] / 1000.0  # more precise than the eval's whole seconds
    return m


def mean(vals):
    vals = [v for v in vals if isinstance(v, (int, float)) and not isinstance(v, bool)]
    return sum(vals) / len(vals) if vals else None


def arm_summary(runs):
    traced = [r["trace"] for r in runs if r["trace"]]
    skills = Counter()
    for t in traced:
        skills.update(t["skills"])
    return {
        "runs": len(runs),
        "traced": len(traced),
        "score": mean([r["score"] for r in runs]),
        "pass_rate": mean([1.0 if r["passed"] else 0.0 for r in runs if r["passed"] is not None]),
        "duration_s": mean([r["duration_s"] for r in runs]),
        "cost": mean([r["cost"] for r in runs]),
        "turns": mean([r["turns"] for r in runs]),
        "errors": sum(1 for r in runs if r["error"]),
        "api_s": mean([t["api_ms"] / 1000.0 for t in traced if t.get("api_ms") is not None]),
        "requests": mean([t["requests"] for t in traced]),
        "tokens_in": mean([t["tokens_in"] for t in traced]),
        "tokens_out": mean([t["tokens_out"] for t in traced]),
        "tool_calls": mean([t["tool_calls"] for t in traced]),
        "tool_errors": mean([t["tool_errors"] for t in traced]),
        "skills": dict(skills),
    }


def compare(data):
    cases = []
    for case in data.get("cases") or []:
        name = case.get("name") or case.get("dir") or "case"
        arms = case.get("arms") or {}
        per_arm = {}
        for arm in ARMS:
            runs = [run_metrics(r, name, arm, i) for i, r in enumerate(arms.get(arm) or [])]
            if runs:
                per_arm[arm] = arm_summary(runs)
        delta = {}
        if "with" in per_arm and "without" in per_arm:
            for k in ("score", "pass_rate", "duration_s", "api_s", "cost", "turns", "requests", "tokens_in",
                      "tokens_out", "tool_calls", "tool_errors"):
                a, b = per_arm["with"].get(k), per_arm["without"].get(k)
                if a is not None and b is not None:
                    delta[k] = {"abs": a - b, "pct": ((a - b) / b) if b else None}
        cases.append({"name": name, "arms": per_arm, "delta": delta})
    overall = {}
    for k in ("score", "duration_s", "cost", "tokens_in", "tokens_out"):
        w = [c["arms"]["with"][k] for c in cases if "with" in c["arms"] and c["arms"]["with"].get(k) is not None]
        o = [c["arms"]["without"][k] for c in cases if "without" in c["arms"] and c["arms"]["without"].get(k) is not None]
        if w and o and len(w) == len(o):
            agg = (lambda v: sum(v) / len(v)) if k == "score" else sum  # scores average; time, cost, tokens add up
            a, b = agg(w), agg(o)
            overall[k] = {"with": a, "without": b, "abs": a - b, "pct": (a - b) / b if b else None}
    return {"cases": cases, "overall": overall}


# --- cleanup ---------------------------------------------------------------------------------

KEPT_DIR_RE = re.compile(r"^claude-eval-[A-Za-z0-9]+$")


def kept_dirs(data):
    """The `claude-eval-*` temp folders that hold this result's traces (only those, only under the temp dir)."""
    tmp = os.path.normcase(os.path.realpath(tempfile.gettempdir()))
    out = []
    for case in data.get("cases") or []:
        for runs in (case.get("arms") or {}).values():
            for run in runs or []:
                tp = run.get("tracePath")
                if not tp:
                    continue
                d = os.path.dirname(os.path.dirname(tp))  # .../claude-eval-XXXX/out/trace.jsonl
                real = os.path.realpath(d)
                if (KEPT_DIR_RE.match(os.path.basename(real)) and os.path.isdir(real)
                        and os.path.normcase(os.path.dirname(real)) == tmp and real not in out):
                    out.append(real)
    return out


def cleanup(data):
    removed = []
    for d in kept_dirs(data):
        shutil.rmtree(d, ignore_errors=True)
        if not os.path.exists(d):
            removed.append(d)
    return removed


# --- text output -----------------------------------------------------------------------------

def _num(v, kind):
    if v is None:
        return "–"
    if kind == "score":
        return "%.2f" % v
    if kind == "pct":
        return "%.0f%%" % (100 * v)
    if kind == "s":
        return tracer.fmt_dur(v)
    if kind == "usd":
        return "$%.4f" % v if abs(v) < 0.1 else "$%.2f" % v
    if kind == "tok":
        return tracer.fmt_n(v)
    return ("%.1f" % v).rstrip("0").rstrip(".")


def _delta(d, kind):
    if not d:
        return ""
    a = d["abs"]
    if kind == "pct":
        s = "%+.0f pts" % (100 * a)
    elif kind == "score":
        s = "%+.2f" % a
    elif kind == "s":
        s = ("+" if a >= 0 else "−") + tracer.fmt_dur(abs(a))
    elif kind == "usd":
        s = ("+" if a >= 0 else "−") + _num(abs(a), "usd")
    elif kind == "tok":
        s = ("+" if a >= 0 else "−") + tracer.fmt_n(abs(a))
    else:
        s = ("%+.1f" % a).rstrip("0").rstrip(".")
    if d.get("pct") is not None and kind not in ("pct", "score"):
        s += " (%+.0f%%)" % (100 * d["pct"])
    return s


ROWS = (("score", "score", "score"), ("pass rate", "pass_rate", "pct"), ("duration", "duration_s", "s"),
        ("API time", "api_s", "s"), ("cost", "cost", "usd"), ("turns", "turns", "n"), ("requests", "requests", "n"),
        ("tokens in", "tokens_in", "tok"), ("tokens out", "tokens_out", "tok"), ("tool calls", "tool_calls", "n"),
        ("tool errors", "tool_errors", "n"))


def render(data, cmp, result_path):
    suite = data.get("suite") or {}
    plugins = ", ".join("%s %s" % (p.get("name"), p.get("version") or "") for p in suite.get("plugins") or []) or "no plugin"
    lines = ["Eval · %s · %d cases · ablation %s · Claude Code %s · %s" % (
        plugins.strip(), len(cmp["cases"]), suite.get("ablation") or "?", data.get("claudeVersion") or "?",
        (data.get("startedAt") or "")[:16].replace("T", " "))]
    missing = 0
    for c in cmp["cases"]:
        arms = c["arms"]
        runs = " / ".join("%s %d run%s" % (a, arms[a]["runs"], "" if arms[a]["runs"] == 1 else "s") for a in ARMS if a in arms)
        lines += ["", "Case %s (%s)" % (c["name"], runs)]
        lines.append("  %-12s %12s %12s   %s" % ("", "with", "without", "delta"))
        for label, key, kind in ROWS:
            w = arms.get("with", {}).get(key)
            o = arms.get("without", {}).get(key)
            if w is None and o is None:
                continue
            lines.append("  %-12s %12s %12s   %s" % (label, _num(w, kind), _num(o, kind), _delta(c["delta"].get(key), kind)))
        for a in ARMS:
            if a in arms and arms[a]["skills"]:
                lines.append("  skills used (%s): %s" % (a, ", ".join("%s ×%d" % kv for kv in sorted(arms[a]["skills"].items()))))
            if a in arms:
                missing += arms[a]["runs"] - arms[a]["traced"]
    o = cmp["overall"]
    if o:
        bits = []
        for key, label, kind in (("score", "score", "score"), ("cost", "cost", "usd"), ("duration_s", "time", "s"),
                                 ("tokens_in", "tokens in", "tok")):
            if key in o:
                bits.append("%s %s" % (label, _delta(o[key], kind)))
        lines += ["", "Overall with vs without (mean score; time, cost and tokens summed over cases): " + " · ".join(bits)]
    if missing:
        lines.append("%d run%s had no trace (deleted after the run): requests, tokens and tool numbers come only from "
                     "traced runs, and their durations are the eval's whole seconds. Re-run the eval with --keep-temp "
                     "to trace every run." % (missing, "" if missing == 1 else "s"))
    lines.append("Cost is API-equivalent, as the eval reports it; judge (grader) cost is not included.")
    lines.append("Result: %s" % result_path)
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Compare `claude plugin eval` runs with and without the plugin.")
    ap.add_argument("result", nargs="?", help="--json output, aggregate-result.json, or a results folder "
                                             "(default ./evals/results, newest)")
    ap.add_argument("--format", choices=("text", "json"), default="text")
    ap.add_argument("--cleanup", action="store_true",
                    help="delete the kept claude-eval-* temp folders this result points to, after reading them")
    ap.add_argument("--exit-zero", action="store_true", help=argparse.SUPPRESS)  # used by the slash commands
    args = ap.parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
    path = find_result(args.result)
    if not path:
        print("agent-trace: no eval result found at %s. Run `claude plugin eval <plugin> --keep-temp --json eval.json` "
              "and pass eval.json." % (args.result or "./evals/results"), file=sys.stderr)
        return 1
    try:
        data = load_result(path)
    except (OSError, ValueError) as e:
        print("agent-trace: %s" % e, file=sys.stderr)
        return 1
    cmp = compare(data)
    removed = cleanup(data) if args.cleanup else []
    if args.format == "json":
        json.dump({"result": path, "comparison": cmp, "removed": removed}, sys.stdout, ensure_ascii=False)
        sys.stdout.write("\n")
    else:
        text = render(data, cmp, path)
        if args.cleanup:
            text += "\nRemoved %d kept temp folder%s." % (len(removed), "" if len(removed) == 1 else "s")
        sys.stdout.write(text + "\n")
    return 0


if __name__ == "__main__":
    try:
        rc = main()
    except SystemExit as e:  # argparse errors
        rc = e.code
    # The slash commands run `python3 … || python …`; exiting 0 for handled errors keeps that fallback
    # for "no python3" only, so an ordinary error isn't printed twice.
    sys.exit(0 if "--exit-zero" in sys.argv[1:] else rc)
