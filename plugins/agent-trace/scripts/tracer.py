#!/usr/bin/env python3
"""agent-trace: rebuild a trace (span tree) of a Claude Code session from the local logs in ~/.claude/projects.

Stdlib only. Reads logs, never writes to them, never sends anything over the network.
Metadata only by default: prompt text and sub-agent descriptions appear only with --content.

Usage:
  tracer.py [--cwd PATH | --session ID] [--root DIR] [--format tree|json] [--turn N] [--content]

Span tree:
  session
  └ turn            one typed prompt until the next (injected text is not a turn)
    ├ request       API request sent -> last streamed record of the response
    ├ tool          tool_use -> tool_result
    │ └ subagent    for Agent/Task calls: the sub-agent's own turn-less trace (requests, tools, sub-agents)
    └ event         compaction boundaries, API errors without a request
"""
import sys
if sys.version_info < (3, 8):  # checked before anything else, so an old Python gets this line, not a traceback
    sys.exit("agent-trace needs Python 3.8 or newer; this is Python %d.%d." % tuple(sys.version_info[:2]))
import argparse
import bisect
import json
import os
import re
from collections import Counter
from datetime import datetime, timezone

MIN_TS = datetime.min.replace(tzinfo=timezone.utc)
# Record types the trace uses. Everything else is counted under "other", never an error.
USED_TYPES = {"api-request", "assistant", "user", "system", "cost-state"}
AGENT_TOOLS = ("Agent", "Task")
USER_WAIT_TOOLS = ("AskUserQuestion",)
SYSTEMISH_RE = re.compile(r"^\s*<(system-reminder|command-|local-command|task-notification)", re.I)
MCP_RE = re.compile(r"^mcp__(.+?)__(.+)$")


# --- paths and session discovery ------------------------------------------------------------

def default_root():
    return os.path.join(os.path.expanduser("~"), ".claude", "projects")


def native_path(p):
    """Turn a Git Bash / MSYS / Cygwin path (/c/Users/x, /cygdrive/c/Users/x) into C:\\Users\\x on Windows."""
    if os.name == "nt":
        m = re.match(r"^/(?:cygdrive/|mnt/)?([A-Za-z])(/.*)?$", p or "")
        if m:
            return m.group(1).upper() + ":" + (m.group(2) or "/").replace("/", "\\")
    return p


def project_dir_name(cwd):
    """Claude Code names a project's log folder after its path with every non-alphanumeric char -> '-'."""
    return re.sub(r"[^A-Za-z0-9]", "-", native_path(cwd))


def session_files(root, project=None):
    """Main session logs (not sub-agent logs), optionally only one project folder."""
    out = []
    if not os.path.isdir(root):
        return out
    projects = [project] if project else sorted(os.listdir(root))
    for proj in projects:
        d = os.path.join(root, proj)
        if not os.path.isdir(d):
            continue
        for name in os.listdir(d):
            if name.endswith(".jsonl"):
                out.append(os.path.join(d, name))
    return out


def find_session(root, session=None, cwd=None):
    """Pick a session log: by id (prefix ok) across all projects, else the newest one for `cwd`."""
    if session:
        hits = [p for p in session_files(root) if os.path.basename(p).startswith(session)]
        if len(hits) > 1:
            raise SystemExit("session id %r is ambiguous: %d matches" % (session, len(hits)))
        return hits[0] if hits else None
    files = session_files(root, project_dir_name(cwd or os.getcwd()))
    return max(files, key=os.path.getmtime) if files else None


# --- reading ---------------------------------------------------------------------------------

def parse_ts(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None


def read_jsonl(path, stats):
    recs = []
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                stats["bad_lines"] += 1
                continue
            if isinstance(r, dict):
                recs.append(r)
                t = r.get("type")
                stats["types"][t if t in USED_TYPES else "other"] += 1
    return recs


def load_subagent_metas(session_path):
    """toolUseId -> (meta dict, sub-agent log path) for every sub-agent of a session, at any depth."""
    d = os.path.join(os.path.splitext(session_path)[0], "subagents")
    out = {}
    if not os.path.isdir(d):
        return out
    for name in os.listdir(d):
        if not name.endswith(".meta.json"):
            continue
        try:
            with open(os.path.join(d, name), encoding="utf-8") as f:
                meta = json.load(f)
        except (OSError, json.JSONDecodeError):
            continue
        log = os.path.join(d, name[: -len(".meta.json")] + ".jsonl")
        if meta.get("toolUseId") and os.path.isfile(log):
            out[meta["toolUseId"]] = (meta, log)
    return out


# --- prompts ---------------------------------------------------------------------------------

def prompt_text(rec):
    content = (rec.get("message") or {}).get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text")
    return ""


def has_tool_result(rec):
    content = (rec.get("message") or {}).get("content")
    return isinstance(content, list) and any(isinstance(c, dict) and c.get("type") == "tool_result" for c in content)


def is_human_prompt(rec):
    """True for a prompt the user typed, not text Claude Code injected into the user role."""
    if rec.get("type") != "user" or rec.get("isSidechain") or has_tool_result(rec):
        return False
    if rec.get("isMeta") or rec.get("isCompactSummary") or rec.get("isVisibleInTranscriptOnly"):
        return False
    origin = rec.get("turnOrigin")
    if origin is not None and origin not in ("human", "sdk"):
        return False
    txt = prompt_text(rec)
    if not txt.strip():
        return False
    if txt.lstrip().startswith("<command-"):
        return True  # a slash command the user typed
    return not SYSTEMISH_RE.match(txt)


# --- spans -----------------------------------------------------------------------------------

class Span(object):
    __slots__ = ("kind", "name", "start", "end", "attrs", "children", "error", "title")

    def __init__(self, kind, name, start, end=None, attrs=None, error=False):
        self.kind = kind
        self.name = name
        self.start = start
        self.end = end if end is not None else start
        self.attrs = attrs or {}
        self.children = []
        self.error = error
        self.title = None  # session spans only: the name the session list shows

    @property
    def duration(self):
        if self.start is None or self.end is None:
            return 0.0
        return max(0.0, (self.end - self.start).total_seconds())

    def walk(self):
        yield self
        for c in self.children:
            for s in c.walk():
                yield s

    def to_dict(self):
        d = {
            "kind": self.kind,
            "name": self.name,
            "start": self.start.isoformat() if self.start else None,
            "end": self.end.isoformat() if self.end else None,
            "duration_s": round(self.duration, 3),
            "error": self.error,
            "attrs": self.attrs,
            "children": [c.to_dict() for c in self.children],
        }
        if self.title:
            d["title"] = self.title
        return d


def _usage_attrs(usage):
    usage = usage or {}
    created = int(usage.get("cache_creation_input_tokens") or 0)
    split = usage.get("cache_creation") if isinstance(usage.get("cache_creation"), dict) else {}
    one_hour = int(split.get("ephemeral_1h_input_tokens") or 0)
    server = usage.get("server_tool_use") if isinstance(usage.get("server_tool_use"), dict) else {}
    return {
        "gen_ai.usage.input_tokens": int(usage.get("input_tokens") or 0),
        "gen_ai.usage.output_tokens": int(usage.get("output_tokens") or 0),
        "gen_ai.usage.cache_read_input_tokens": int(usage.get("cache_read_input_tokens") or 0),
        "gen_ai.usage.cache_creation_input_tokens": created,
        # cache writes are priced by lifetime; without the split, count them all as 5-minute writes
        "claude.cache_creation_1h_tokens": one_hour,
        "claude.cache_creation_5m_tokens": max(0, created - one_hour),
        "claude.web_search_requests": int(server.get("web_search_requests") or 0),
    }


def build_requests(recs):
    """One request span per assistant message id (a message is streamed as several records)."""
    sent = {r.get("id"): parse_ts(r.get("timestamp")) for r in recs if r.get("type") == "api-request"}
    groups = {}
    order = []
    for i, r in enumerate(recs):
        if r.get("type") != "assistant":
            continue
        msg = r.get("message") or {}
        key = msg.get("id") or r.get("uuid") or "rec-%d" % i
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(r)
    spans = []
    for key in order:
        g = groups[key]
        first, last = g[0], g[-1]
        msg_last = last.get("message") or {}
        ref = next((r.get("requestRef") for r in g if r.get("requestRef")), None)
        t_first, t_last = parse_ts(first.get("timestamp")), parse_ts(last.get("timestamp"))
        start = sent.get(ref) if ref else None
        attrs = {
            "gen_ai.request.model": (first.get("message") or {}).get("model") or first.get("requestedModel"),
            "gen_ai.response.id": (first.get("message") or {}).get("id"),
            "gen_ai.response.finish_reasons": [msg_last.get("stop_reason")] if msg_last.get("stop_reason") else [],
            "claude.latency_source": "api-request" if start else "approx",
        }
        usage = next((((r.get("message") or {}).get("usage")) for r in reversed(g)
                      if (r.get("message") or {}).get("usage")), None)
        attrs.update(_usage_attrs(usage))
        thinking = [r.get("thinkingDurationMs") for r in g if isinstance(r.get("thinkingDurationMs"), (int, float))]
        if thinking:
            attrs["claude.thinking_ms"] = int(sum(thinking))
        for src, dst in (("attributionSkill", "claude.skill"), ("attributionPlugin", "claude.plugin"),
                         ("attributionMcpServer", "claude.caused_by_mcp_server"),
                         ("attributionMcpTool", "claude.caused_by_mcp_tool"),
                         ("attributionAgent", "claude.agent")):
            val = next((r.get(src) for r in g if r.get(src)), None)
            if val:
                attrs[dst] = val
        err = next((r for r in g if r.get("isApiErrorMessage") or r.get("apiError")), None)
        if err is not None:
            attrs["error.type"] = err.get("apiErrorType") or err.get("error") or "api_error"
            if err.get("apiErrorStatus"):
                attrs["http.response.status_code"] = err.get("apiErrorStatus")
        name = attrs["gen_ai.request.model"] or "request"
        spans.append((Span("request", name, start or t_first, t_last, attrs, error=err is not None), g))
    return spans


def build_tools(recs, request_records, metas, stats, depth, content):
    """Tool spans from tool_use blocks, closed by their tool_result; Agent/Task calls get the sub-agent nested."""
    tools = {}
    order = []
    for span, g in request_records:
        for r in g:
            for c in (r.get("message") or {}).get("content") or []:
                if not (isinstance(c, dict) and c.get("type") == "tool_use"):
                    continue
                name = c.get("name") or "tool"
                attrs = {"gen_ai.tool.name": name, "gen_ai.tool.call.id": c.get("id")}
                m = MCP_RE.match(name)
                if m:
                    attrs["mcp.server"], attrs["mcp.tool"] = m.group(1), m.group(2)
                inp = c.get("input") or {}
                if name == "Skill" and inp.get("skill"):
                    attrs["claude.skill"] = inp["skill"]
                if name in AGENT_TOOLS and inp.get("subagent_type"):
                    attrs["claude.agent_type"] = inp["subagent_type"]
                if name in USER_WAIT_TOOLS:
                    attrs["claude.waited_on_user"] = True  # its whole duration is you answering
                t = Span("tool", name, parse_ts(r.get("timestamp")), None, attrs)
                t.attrs["claude.result"] = "missing"
                tools[c.get("id")] = t
                order.append(t)
    for r in recs:
        if r.get("type") != "user":
            continue
        content_list = (r.get("message") or {}).get("content")
        if not isinstance(content_list, list):
            continue
        for c in content_list:
            if not (isinstance(c, dict) and c.get("type") == "tool_result"):
                continue
            t = tools.get(c.get("tool_use_id"))
            if t is None:
                stats["unmatched_tool_results"] += 1
                continue
            t.end = parse_ts(r.get("timestamp")) or t.start
            t.error = bool(c.get("is_error"))
            t.attrs["claude.result"] = "error" if t.error else "ok"
            pd = r.get("permissionDecision")
            if isinstance(pd, dict):
                t.attrs["claude.permission"] = pd.get("decision")
                if pd.get("source") == "user_temporary":
                    t.attrs["claude.waited_on_user"] = True  # duration includes a human approval
            tur = r.get("toolUseResult")
            if isinstance(tur, dict):
                for k, scale in (("durationMs", 1.0), ("totalDurationMs", 1.0), ("durationSeconds", 1000.0)):
                    if isinstance(tur.get(k), (int, float)):
                        t.attrs["claude.reported_duration_ms"] = int(tur[k] * scale)
                        break
    for t in order:
        if t.attrs["claude.result"] == "missing":
            stats["tools_without_result"] += 1
        call_id = t.attrs.get("gen_ai.tool.call.id")
        if t.name in AGENT_TOOLS and call_id in metas:
            meta, log = metas[call_id]
            t.children.append(build_subagent(meta, log, metas, stats, depth + 1, content))
    return order


def build_flat(recs, metas, stats, depth, content):
    """Requests, tools and events of one log, in time order, without turn grouping."""
    reqs = build_requests(recs)
    tools = build_tools(recs, reqs, metas, stats, depth, content)
    events = []
    for r in recs:
        if r.get("type") == "system" and r.get("subtype") == "compact_boundary":
            meta = r.get("compactMetadata") or {}
            attrs = {"claude.event": "compaction"}
            for k in ("trigger", "preTokens"):
                if k in meta:
                    attrs["claude.compaction." + k] = meta[k]
            events.append(Span("event", "compaction", parse_ts(r.get("timestamp")), None, attrs))
    spans = [s for s, _ in reqs] + tools + events
    spans.sort(key=lambda s: s.start or MIN_TS)
    return spans


def build_subagent(meta, log, metas, stats, depth, content):
    recs = read_jsonl(log, stats)
    children = build_flat(recs, metas, stats, depth, content)
    attrs = {
        "claude.agent_type": meta.get("agentType"),
        "gen_ai.request.model": meta.get("model"),
        "claude.spawn_depth": meta.get("spawnDepth", depth),
    }
    if content and meta.get("description"):
        attrs["claude.description"] = meta["description"]
    starts = [s.start for s in children if s.start] + [parse_ts(r.get("timestamp")) for r in recs[:1]]
    ends = [s.end for s in children if s.end]
    starts = [s for s in starts if s]
    sub = Span("subagent", meta.get("agentType") or "subagent", min(starts) if starts else None,
               max(ends) if ends else None, attrs)
    sub.children = children
    stats["subagents"] += 1
    stats["max_spawn_depth"] = max(stats["max_spawn_depth"], depth)
    return sub


TITLE_MAX = 80


def session_title(recs):
    """The name Claude Code's session list shows: the latest title you set (/rename), else the latest one it
    generated. None when the log has neither. Trimmed to one line of TITLE_MAX characters."""
    found = {}
    for r in recs:
        for kind, key in (("custom-title", "customTitle"), ("ai-title", "aiTitle")):
            v = r.get(key) if r.get("type") == kind else None
            if isinstance(v, str) and v.strip():
                found[kind] = v
    t = found.get("custom-title") or found.get("ai-title")
    if not t:
        return None
    t = " ".join(t.split())
    return t if len(t) <= TITLE_MAX else t[:TITLE_MAX - 1].rstrip() + "…"


def build_trace(path, content=False):
    """Parse one session log into a session span with turn children. Returns (root span, stats dict)."""
    stats = Counter()
    stats["types"] = Counter()
    stats["max_spawn_depth"] = 0
    recs = read_jsonl(path, stats)
    metas = load_subagent_metas(path)
    flat = build_flat(recs, metas, stats, 0, content)

    # turns: a typed prompt opens a turn; spans go to the latest turn that started at or before them
    turns = []
    for r in recs:
        if is_human_prompt(r):
            n = len(turns) + 1
            attrs = {"claude.turn": n}
            if content:
                attrs["claude.prompt"] = prompt_text(r)[:500]
            turns.append(Span("turn", "turn %d" % n, parse_ts(r.get("timestamp")), None, attrs))
    pre = None
    turn_starts = [t.start or MIN_TS for t in turns]
    for s in flat:
        i = bisect.bisect_right(turn_starts, s.start) - 1 if s.start else -1
        target = turns[i] if i >= 0 else None
        if target is None:
            if pre is None:
                pre = Span("turn", "before first prompt", s.start, None, {"claude.turn": 0})
            target = pre
        target.children.append(s)
    if pre is not None:
        turns.insert(0, pre)
    for t in turns:
        ends = [x.end for x in t.children if x.end] + [t.start]
        ends = [e for e in ends if e]
        t.end = max(ends) if ends else t.start
        t.error = any(x.error for x in t.children)

    session_id = os.path.splitext(os.path.basename(path))[0]
    times = [s.start for s in flat if s.start] + [s.end for s in flat if s.end] + [t.start for t in turns if t.start]
    root = Span("session", session_id, min(times) if times else None, max(times) if times else None,
                {"session.id": session_id})
    root.children = turns
    root.title = session_title(recs)

    # totals over every request in the tree (sub-agents included); message ids are already unique per log
    reqs = [s for s in root.walk() if s.kind == "request"]
    tools = [s for s in root.walk() if s.kind == "tool"]
    for k in ("gen_ai.usage.input_tokens", "gen_ai.usage.output_tokens",
              "gen_ai.usage.cache_read_input_tokens", "gen_ai.usage.cache_creation_input_tokens"):
        root.attrs[k] = sum(s.attrs.get(k, 0) for s in reqs)
    root.attrs["claude.turns"] = sum(1 for t in turns if t.attrs.get("claude.turn"))
    root.attrs["claude.requests"] = len(reqs)
    root.attrs["claude.tool_calls"] = len(tools)
    root.attrs["claude.tool_errors"] = sum(1 for s in tools if s.error)
    root.attrs["claude.subagents"] = stats["subagents"]
    cost = [r for r in recs if r.get("type") == "cost-state" and isinstance(r.get("totalCostUSD"), (int, float))]
    if cost:
        root.attrs["claude.cost_usd"] = round(cost[-1]["totalCostUSD"], 6)
    root.error = any(t.error for t in turns)

    out_stats = {
        "bad_lines": stats["bad_lines"],
        "record_types": dict(stats["types"]),
        "unmatched_tool_results": stats["unmatched_tool_results"],
        "tools_without_result": stats["tools_without_result"],
        "subagents": stats["subagents"],
        "max_spawn_depth": stats["max_spawn_depth"],
        "requests_without_api_request": sum(1 for s in reqs if s.attrs.get("claude.latency_source") != "api-request"),
    }
    return root, out_stats


# --- output ----------------------------------------------------------------------------------

def fmt_dur(s):
    if s < 60:
        return "%.1fs" % s
    m, sec = divmod(int(round(s)), 60)
    if m < 60:
        return "%dm %02ds" % (m, sec)
    h, m = divmod(m, 60)
    return "%dh %02dm" % (h, m)


def fmt_n(n):
    n = int(n or 0)
    if n >= 1000000:
        return "%.1fM" % (n / 1e6)
    if n >= 1000:
        return "%.1fk" % (n / 1e3) if n < 10000 else "%dk" % round(n / 1e3)
    return str(n)


def tokens_in(a):
    return (a.get("gen_ai.usage.input_tokens", 0) + a.get("gen_ai.usage.cache_read_input_tokens", 0)
            + a.get("gen_ai.usage.cache_creation_input_tokens", 0))


def describe(s):
    a = s.attrs
    bits = [fmt_dur(s.duration)]
    if s.kind == "request":
        line = "request %s" % s.name
        bits.append("%s in (%s cached) · %s out" % (fmt_n(tokens_in(a)), fmt_n(a.get("gen_ai.usage.cache_read_input_tokens")),
                                                  fmt_n(a.get("gen_ai.usage.output_tokens"))))
        if a.get("claude.thinking_ms"):
            bits.append("thinking %s" % fmt_dur(a["claude.thinking_ms"] / 1000.0))
        for k, label in (("claude.skill", "skill"), ("claude.plugin", "plugin"),
                         ("claude.caused_by_mcp_server", "after mcp")):
            if a.get(k):
                bits.append("%s %s" % (label, a[k]))
        if a.get("claude.latency_source") == "approx":
            bits.append("~start")
        if s.error:
            bits.append("✗ %s" % a.get("error.type"))
    elif s.kind == "tool":
        line = "tool %s" % s.name
        if a.get("claude.skill"):
            line += " %s" % a["claude.skill"]
        if a.get("claude.agent_type"):
            line += " %s" % a["claude.agent_type"]
        if s.error:
            bits.append("✗")
        if a.get("claude.result") == "missing":
            bits.append("no result")
        if a.get("claude.waited_on_user"):
            bits.append("waited on you")
    elif s.kind == "subagent":
        line = "sub-agent %s (%s)" % (s.name, a.get("gen_ai.request.model") or "?")
        reqs = [x for x in s.walk() if x.kind == "request"]
        bits.append("%d requests · %s in · %s out" % (len(reqs), fmt_n(sum(tokens_in(x.attrs) for x in reqs)),
                                                     fmt_n(sum(x.attrs.get("gen_ai.usage.output_tokens", 0) for x in reqs))))
        if a.get("claude.description"):
            bits.append(a["claude.description"][:60])
    elif s.kind == "turn":
        line = s.name
        reqs = [x for x in s.walk() if x.kind == "request"]
        tools = [x for x in s.walk() if x.kind == "tool"]
        bits.append("%d requests · %d tools · %s in · %s out" % (
            len(reqs), len(tools), fmt_n(sum(tokens_in(x.attrs) for x in reqs)),
            fmt_n(sum(x.attrs.get("gen_ai.usage.output_tokens", 0) for x in reqs))))
        if a.get("claude.prompt"):
            bits.append('"%s"' % " ".join(a["claude.prompt"].split())[:60])
    else:
        line = s.name
    return "%s · %s" % (line, " · ".join(bits))


def session_label(root):
    """The session id prefix, with its title in brackets when the log has one: 084b8995 (Fix the login bug)."""
    return "%s (%s)" % (root.name[:8], root.title) if getattr(root, "title", None) else root.name[:8]


def session_header(root):
    a = root.attrs
    head = "Session %s · %d turns · %d requests · %d tool calls (%d failed) · %d sub-agents · %s · %s in / %s out" % (
        session_label(root), a["claude.turns"], a["claude.requests"], a["claude.tool_calls"], a["claude.tool_errors"],
        a["claude.subagents"], fmt_dur(root.duration), fmt_n(tokens_in(a)), fmt_n(a["gen_ai.usage.output_tokens"]))
    if "claude.cost_usd" in a:
        head += " · $%.2f" % a["claude.cost_usd"]
    return head


def render_tree(root, stats, turn=None):
    a = root.attrs
    lines = [session_header(root)]
    turns = root.children
    if turn is not None:
        turns = [t for t in turns if t.attrs.get("claude.turn") == turn]
        if not turns:
            lines.append("(no turn %d; this session has %d)" % (turn, a["claude.turns"]))

    def rec(s, prefix, last):
        lines.append(prefix + ("└ " if last else "├ ") + describe(s))
        kids = s.children
        for i, c in enumerate(kids):
            rec(c, prefix + ("  " if last else "│ "), i == len(kids) - 1)

    for i, t in enumerate(turns):
        rec(t, "", i == len(turns) - 1)
    other = stats["record_types"].get("other", 0)
    lines.append("records: %s · other types %d · bad lines %d · requests with approximate start %d · tools without result %d"
                 % (sum(stats["record_types"].values()), other, stats["bad_lines"],
                    stats["requests_without_api_request"], stats["tools_without_result"]))
    return "\n".join(lines)


def export_dir():
    """Where exports go by default: ~/.claude/agent-trace (next to the logs folder)."""
    return os.path.join(os.path.dirname(default_root()), "agent-trace")


def list_exporters(exporters, warnings):
    lines = ["Export formats (use --export FORMAT or --export FORMAT=PATH):", ""]
    for name in sorted(exporters.REGISTRY):
        e = exporters.REGISTRY[name]()
        default = e.default_path("SESSIONX", export_dir()).replace("SESSIONX", "<session>")
        lines.append("  %-8s %s" % (name, e.description))
        lines.append("  %-8s default: %s" % ("", default))
    lines += ["", "Add your own: drop a .py file into %s (see docs/CONNECTORS.md)." % exporters.user_dir(export_dir())]
    lines += warnings
    return "\n".join(lines) + "\n"


def run_exports(exporters, specs, root, stats, prices):
    """Run each --export; a missing optional library or a failing connector is reported, never fatal."""
    ctx = exporters.Context(root, stats, prices)
    notes = []
    for spec in specs:
        name, path = exporters.parse_spec(spec)
        e = exporters.REGISTRY[name]()
        try:
            notes.append(e.export(ctx, path or e.default_path(root.name, export_dir())))
        except exporters.MissingLibrary as m:
            notes.append("Skipped %s export: it %s." % (name, m))
        except Exception as x:  # a connector bug must not hide the trace itself
            notes.append("%s export failed: %s: %s" % (name, type(x).__name__, x))
    return notes


def main(argv=None):
    ap = argparse.ArgumentParser(description="Rebuild a span tree of a Claude Code session from local logs.")
    ap.add_argument("--root", default=default_root(), help="logs folder (default ~/.claude/projects)")
    ap.add_argument("--cwd", help="project folder whose newest session to trace (default: current folder)")
    ap.add_argument("--session", help="session id or id prefix, any project")
    ap.add_argument("--format", choices=("auto", "summary", "tree", "json"), default="auto",
                    help="auto (default): summary for a whole session, tree when --turn is given")
    ap.add_argument("--turn", type=int, help="show only this turn as a tree")
    ap.add_argument("--content", action="store_true", help="include prompt text and sub-agent descriptions")
    ap.add_argument("--html", nargs="?", const="", metavar="PATH",
                    help="also write the HTML waterfall (default ~/.claude/agent-trace/<session>.html)")
    ap.add_argument("--md", nargs="?", const="", metavar="PATH",
                    help="also write a Markdown report (default ~/.claude/agent-trace/<session>.md)")
    ap.add_argument("--otlp", nargs="?", const="", metavar="PATH",
                    help="also write an OpenTelemetry OTLP/JSON trace file (default ~/.claude/agent-trace/<session>.otlp.json)")
    ap.add_argument("--otlp-endpoint", metavar="URL",
                    help="also send the trace to this OTLP/HTTP collector, e.g. http://localhost:4318 (opt-in network use)")
    ap.add_argument("--export", action="append", default=[], metavar="FORMAT[=PATH]",
                    help="also export the spans with a connector: otlp, jsonl, csv, duckdb, iceberg or your own "
                         "(repeatable; see --list-exporters)")
    ap.add_argument("--list-exporters", action="store_true", help="list the available export formats and exit")
    ap.add_argument("--exit-zero", action="store_true", help=argparse.SUPPRESS)  # used by the slash commands
    args = ap.parse_args(argv)

    try:  # piped output on Windows defaults to the ANSI code page, which has no box-drawing characters
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # sibling modules, also under `python -I`
    exporter_warnings = []
    if args.list_exporters or args.export:
        import exporters
        exporter_warnings = exporters.load(export_dir())
        if args.list_exporters:
            sys.stdout.write(list_exporters(exporters, exporter_warnings))
            return 0
        unknown = [n for n, _ in map(exporters.parse_spec, args.export) if n not in exporters.REGISTRY]
        if unknown:
            print("agent-trace: unknown export format %s; available: %s (see --list-exporters)" % (
                ", ".join(unknown), ", ".join(sorted(exporters.REGISTRY))), file=sys.stderr)
            return 1
    path = find_session(args.root, args.session, args.cwd)
    if not path:
        where = "id %s" % args.session if args.session else "folder %s" % (args.cwd or os.getcwd())
        print("agent-trace: no session log found for %s under %s" % (where, args.root), file=sys.stderr)
        return 1
    root, stats = build_trace(path, content=args.content)
    notes = list(exporter_warnings)
    if args.html is not None or args.md is not None or args.otlp is not None or args.otlp_endpoint or args.export:
        import rollup
        prices = rollup.load_prices(args.root)
        if args.html is not None:
            import waterfall_html
            out = args.html or waterfall_html.default_path(root.name)
            notes.append("HTML waterfall: %s" % waterfall_html.write_html(root, stats, prices, out))
        if args.md is not None:
            import md_report
            out = args.md or md_report.default_path(root.name)
            notes.append("Markdown report: %s" % md_report.write_md(root, stats, prices, out, session_file=path))
        if args.otlp is not None or args.otlp_endpoint:
            import otlp
            req = otlp.build_request(root, prices)
            n = len(req["resourceSpans"][0]["scopeSpans"][0]["spans"])
            if args.otlp is not None:
                out = args.otlp or os.path.join(os.path.dirname(default_root()), "agent-trace",
                                                "%s.otlp.json" % root.name[:8])
                notes.append("OTLP trace (%d spans, trace id %s): %s" % (
                    n, otlp.trace_id(root.name), otlp.write_file(req, out)))
            if args.otlp_endpoint:
                try:
                    status, _ = otlp.send(req, args.otlp_endpoint)
                    notes.append("Sent %d spans to %s (HTTP %d), trace id %s" % (
                        n, args.otlp_endpoint, status, otlp.trace_id(root.name)))
                except Exception as e:  # report, don't crash the rest of the output
                    notes.append("Could not send to %s: %s" % (args.otlp_endpoint, e))
        if args.export:
            import exporters
            notes.extend(run_exports(exporters, args.export, root, stats, prices))
    fmt = args.format
    if fmt == "auto":
        fmt = "tree" if args.turn is not None else "summary"
    if fmt == "json":
        json.dump({"session_file": path, "stats": stats, "trace": root.to_dict()}, sys.stdout, ensure_ascii=False)
        sys.stdout.write("\n")
    elif fmt == "summary":
        import rollup  # sibling module; imported here to keep tracer usable on its own
        prices = rollup.load_prices(args.root)
        text = rollup.render_session_summary(root, stats, prices)
        sys.stdout.write(text + "\n\nSee one turn in full with --turn N.\n")
    else:
        sys.stdout.write(render_tree(root, stats, args.turn) + "\n")
    for note in notes:  # keep JSON on stdout parseable
        (sys.stderr if fmt == "json" else sys.stdout).write(note + "\n")
    return 0


if __name__ == "__main__":
    try:
        rc = main()
    except SystemExit as e:  # argparse errors
        rc = e.code
    # The slash commands run `python3 … || python …`; exiting 0 for handled errors keeps that fallback
    # for "no python3" only, so an ordinary error isn't printed twice.
    sys.exit(0 if "--exit-zero" in sys.argv[1:] else rc)
