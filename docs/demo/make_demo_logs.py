#!/usr/bin/env python3
"""Write synthetic Claude Code session logs to try agent-trace without logs of your own.

Stdlib only. The logs have the same record shapes agent-trace reads from ~/.claude/projects: api-request /
assistant / user records, tool calls and results, skill and MCP attribution, a sub-agent with its own log,
approval waits, a compaction, API errors and cost-state records. Everything is made up (fixed seed); the
sessions end about an hour before you run this, so the default --days 7 includes them.

  python docs/demo/make_demo_logs.py demo-logs
  python plugins/agent-trace/scripts/rollup.py --root demo-logs --all-projects
  python plugins/agent-trace/scripts/tracer.py --root demo-logs --session 7d3e --html demo.html
"""
import json
import os
import random
import sys
from datetime import datetime, timedelta, timezone

OPUS, HAIKU = "claude-opus-5-5", "claude-haiku-5-5"
# $ per token, per model and token type (cost-state is written from these, so agent-trace can fit them back)
PRICES = {
    OPUS: {"inputTokens": 4e-6, "outputTokens": 20e-6, "cacheReadInputTokens": 0.2e-6,
           "cacheCreationEphemeral5mInputTokens": 5e-6, "cacheCreationEphemeral1hInputTokens": 8e-6},
    HAIKU: {"inputTokens": 0.1e-6, "outputTokens": 0.5e-6, "cacheReadInputTokens": 0.01e-6,
            "cacheCreationEphemeral5mInputTokens": 0.125e-6, "cacheCreationEphemeral1hInputTokens": 0.2e-6},
}
SESSIONS = [  # (session id, project folder name, cwd, turns, start offset in hours before the end)
    ("7d3e9a10-5b2c-4e61-9f0a-1c2d3e4f5a6b", "C--demo-shop-api", "C:\\demo\\shop-api", 14, 30.0),
    ("a41f6c22-8d9e-4b73-a1b2-c3d4e5f60718", "C--demo-shop-api", "C:\\demo\\shop-api", 9, 20.0),
    ("c0b5e7f3-2a4d-4c86-b9e1-0f1e2d3c4b5a", "C--demo-docs-site", "C:\\demo\\docs-site", 11, 8.0),
]
PROMPTS = ["add input validation to the orders endpoint", "why is the cart test failing?", "write a changelog entry",
           "make a chart of weekly signups", "turn the release notes into a pdf", "check tomorrow's weather for the demo",
           "refactor the payment client", "fix the flaky retry test", "summarize the open TODOs", "rename the config keys"]


ATTRIBUTION = ("attributionSkill", "attributionPlugin", "attributionMcpServer", "attributionMcpTool", "attributionAgent")
TAIL = ("cwd", "sessionId", "version")


def line(r):
    """One log line, laid out like Claude Code's own: same field order, compact JSON, UTF-8.
    The full tracer parses JSON and doesn't care; Trace Lite matches raw text, so the layout matters to it."""
    kind = r.get("type")
    if kind in ("user", "system") or (kind == "assistant" and "isApiErrorMessage" in r):
        lead = ["parentUuid", "isSidechain", "type", "subtype", "message"]
    elif kind == "assistant":
        lead = ["parentUuid", "isSidechain", "message", "thinkingDurationMs", "requestRef"] + list(ATTRIBUTION) + ["type"]
    elif kind == "api-request":
        lead = ["type", "sessionId", "id", "timestamp", "version"]
    else:
        lead = ["type", "sessionId"]
    full = dict(r)
    if kind in ("user", "assistant", "system"):
        full.setdefault("parentUuid", None)
        full.setdefault("isSidechain", False)
    keys = [k for k in lead if k in full]
    keys += [k for k in full if k not in keys and k not in TAIL] + [k for k in TAIL if k in full and k not in keys]
    return json.dumps({k: full[k] for k in keys}, separators=(",", ":"), ensure_ascii=False) + "\n"


def iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%S.") + "%03dZ" % (t.microsecond // 1000)


class Writer(object):
    def __init__(self, rnd, sid, cwd, t0):
        self.rnd, self.sid, self.cwd, self.t = rnd, sid, cwd, t0
        self.recs = []
        self.n = 0
        self.usage = {OPUS: {}, HAIKU: {}}  # cumulative, for cost-state
        self.t0 = t0
        self.totals = {"api_ms": 0.0, "tool_ms": 0.0}  # cumulative, for cost-state

    def uid(self, prefix):
        self.n += 1
        return "%s%s%05d" % (prefix, self.sid[:6], self.n)

    def tick(self, lo, hi):
        self.t += timedelta(seconds=self.rnd.uniform(lo, hi))
        return self.t

    def base(self, kind):
        return {"type": kind, "timestamp": iso(self.t), "sessionId": self.sid, "cwd": self.cwd, "version": "2.1.330"}

    def add_usage(self, model, u):
        acc = self.usage[model]
        for src, dst in (("input_tokens", "inputTokens"), ("output_tokens", "outputTokens"),
                         ("cache_read_input_tokens", "cacheReadInputTokens")):
            acc[dst] = acc.get(dst, 0) + u[src]
        split = u.get("cache_creation") or {}
        acc["cacheCreationEphemeral1hInputTokens"] = acc.get("cacheCreationEphemeral1hInputTokens", 0) + split.get("ephemeral_1h_input_tokens", 0)
        acc["cacheCreationEphemeral5mInputTokens"] = acc.get("cacheCreationEphemeral5mInputTokens", 0) + split.get("ephemeral_5m_input_tokens", 0)
        acc["cacheCreationInputTokens"] = acc.get("cacheCreationInputTokens", 0) + u["cache_creation_input_tokens"]

    def prompt(self, text):
        r = self.base("user")
        r.update({"turnOrigin": "human", "message": {"role": "user", "content": [{"type": "text", "text": text}]}})
        self.recs.append(r)

    def request(self, model, context, out, tools=(), latency=(2, 9), thinking=None, write_1h=0, write_5m=0, **attrs):
        rid, mid = self.uid("req-"), self.uid("msg_")
        self.tick(0.05, 0.4)
        self.recs.append(dict(self.base("api-request"), id=rid))
        u = {"input_tokens": self.rnd.randint(2, 12), "output_tokens": out, "cache_read_input_tokens": context,
             "cache_creation_input_tokens": write_1h + write_5m,
             "cache_creation": {"ephemeral_1h_input_tokens": write_1h, "ephemeral_5m_input_tokens": write_5m},
             "server_tool_use": {"web_search_requests": 0, "web_fetch_requests": 0}}
        self.add_usage(model, u)
        total = self.rnd.uniform(*latency)
        self.totals["api_ms"] += total * 1000
        parts = 2 if tools else 1
        for i in range(parts):
            self.t += timedelta(seconds=total / parts)
            content = [{"type": "text", "text": "..."}]
            if i == parts - 1:
                content += [{"type": "tool_use", "id": tid, "name": name, "input": inp} for tid, name, inp in tools]
            r = self.base("assistant")
            r.update({"requestRef": rid, "message": {"id": mid, "model": model, "role": "assistant", "content": content,
                                                      "usage": u, "stop_reason": "tool_use" if tools else "end_turn"}})
            if thinking and i == 0:
                r["thinkingDurationMs"] = thinking
            r.update(attrs)
            self.recs.append(r)

    def api_error(self):
        self.tick(1, 3)
        r = self.base("assistant")
        r.update({"isApiErrorMessage": True, "apiErrorStatus": 529, "apiErrorType": "overloaded_error",
                  "message": {"id": self.uid("err_"), "model": "<synthetic>", "role": "assistant",
                              "content": [{"type": "text", "text": "API Error: overloaded"}]}})
        self.recs.append(r)

    def result(self, tid, secs, error=False, approved_by_hand=False, extra=None):
        before = self.t
        self.tick(secs * 0.9, secs * 1.1)
        self.totals["tool_ms"] += (self.t - before).total_seconds() * 1000
        r = self.base("user")
        r.update({"message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": tid, "is_error": error,
                                                           "content": "Exit code 1" if error else "ok"}]},
                  "permissionDecision": {"decision": "accept", "source": "user_temporary" if approved_by_hand else "config"}})
        if extra:
            r["toolUseResult"] = extra
        self.recs.append(r)

    def cost_state(self):
        model_usage = {}
        total = 0.0
        for model, acc in self.usage.items():
            if not acc:
                continue
            cost = sum(PRICES[model][k] * acc.get(k, 0) for k in PRICES[model])
            model_usage[model] = dict(acc, costUSD=round(cost, 10))
            total += cost
        self.recs.append({"type": "cost-state", "sessionId": self.sid, "totalCostUSD": round(total, 10),
                          "totalAPIDuration": int(round(self.totals["api_ms"])),
                          "totalToolDuration": int(round(self.totals["tool_ms"])),
                          "totalDuration": int(round((self.t - self.t0).total_seconds() * 1000)),
                          "modelUsage": model_usage})


def write_subagent(folder, sid, tool_id, start, rnd, w):
    """A web-fetch sub-agent on Haiku with its own log; returns its end time."""
    sub = Writer(rnd, sid, w.cwd, start)
    sub.usage, sub.totals = w.usage, w.totals  # the session's cost-state counts sub-agent tokens and time too
    sub.request(HAIKU, 0, 380, tools=[("wf-" + tool_id, "WebFetch", {"url": "https://example.com/docs"})],
                latency=(1.5, 3), write_5m=rnd.randint(3500, 4500), attributionAgent="web-fetch")
    sub.result("wf-" + tool_id, rnd.uniform(0.8, 2.0))
    sub.request(HAIKU, rnd.randint(3500, 4500), rnd.randint(900, 2100), latency=(4, 9),
                write_5m=rnd.randint(8000, 11000), attributionAgent="web-fetch")
    for r in sub.recs:
        r["isSidechain"] = True
        r["agentId"] = tool_id
    d = os.path.join(folder, sid, "subagents")
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "agent-%s.jsonl" % tool_id), "w", encoding="utf-8", newline="\n") as f:
        for r in sub.recs:
            f.write(line(r))
    with open(os.path.join(d, "agent-%s.meta.json" % tool_id), "w", encoding="utf-8") as f:
        json.dump({"agentType": "web-fetch", "isBuiltIn": True, "description": "Read the vendor docs",
                   "toolUseId": tool_id, "spawnDepth": 1, "model": HAIKU}, f)
    return sub.t


def write_session(root, sid, project, cwd, turns, t0, rnd):
    folder = os.path.join(root, project)
    os.makedirs(folder, exist_ok=True)
    w = Writer(rnd, sid, cwd, t0)
    context = 18000
    for n in range(turns):
        w.tick(60, 900)
        w.prompt(rnd.choice(PROMPTS))
        kind = n % 7
        skill = {3: "dataviz", 4: "pdf"}.get(kind)
        attrs = {"attributionSkill": skill} if skill else {}
        if n == 0:
            w.request(OPUS, 0, 420, write_1h=context, tools=[], thinking=900)
            continue
        for step in range(rnd.randint(1, 4)):
            context += rnd.randint(1500, 6000)
            tid = w.uid("toolu_")
            if kind == 5 and step == 0:  # an MCP call, then a request caused by its result
                w.request(OPUS, context, rnd.randint(150, 400), tools=[(tid, "mcp__weather__get_forecast", {"city": "Lisbon"})])
                w.result(tid, rnd.uniform(0.6, 2.5))
                w.request(OPUS, context, rnd.randint(200, 700), write_1h=rnd.randint(500, 2000),
                          attributionMcpServer="weather", attributionMcpTool="get_forecast")
                continue
            if kind == 6 and step == 0:  # a sub-agent
                w.request(OPUS, context, rnd.randint(200, 500), tools=[(tid, "Agent", {"subagent_type": "web-fetch"})])
                end = write_subagent(folder, sid, tid, w.t, rnd, w)
                w.t = end
                w.result(tid, 0.2, extra={"totalDurationMs": 0})
                continue
            tool = rnd.choice(["Bash", "Bash", "Read", "Edit", "Grep"])
            w.request(OPUS, context, rnd.randint(120, 900), tools=[(tid, tool, {})], write_1h=rnd.randint(300, 3000),
                      thinking=rnd.choice([None, rnd.randint(300, 4000)]), **attrs)
            w.result(tid, {"Bash": rnd.uniform(1, 25), "Read": 0.1, "Edit": 1.5, "Grep": 0.3}[tool],
                     error=(tool == "Bash" and rnd.random() < 0.2), approved_by_hand=(tool == "Bash" and rnd.random() < 0.15))
        if n == turns // 2 and turns > 10:  # a long session: the cache expired, so one request rewrites it
            w.request(OPUS, 0, 130, write_1h=context, latency=(4, 7), **attrs)
            w.tick(1, 2)
            r = w.base("system")
            r.update({"subtype": "compact_boundary", "compactMetadata": {"trigger": "auto", "preTokens": context}})
            w.recs.append(r)
            context = 22000
        if n == 2:
            w.api_error()
        tid = w.uid("toolu_")
        if n == 1:  # a question to the user
            w.request(OPUS, context, 260, tools=[(tid, "AskUserQuestion", {})])
            w.result(tid, 95)
        w.request(OPUS, context, rnd.randint(300, 2500), latency=(4, 25), thinking=rnd.randint(500, 6000), **attrs)
        # background calls (like a permission classifier) count in cost-state but never appear as requests
        w.add_usage(OPUS, {"input_tokens": 3, "output_tokens": rnd.randint(10, 40), "cache_read_input_tokens": rnd.randint(9000, 16000),
                           "cache_creation_input_tokens": 0, "cache_creation": {}})
        w.cost_state()  # Claude Code updates the session's cost record as it goes
    with open(os.path.join(folder, sid + ".jsonl"), "w", encoding="utf-8", newline="\n") as f:
        for r in w.recs:
            f.write(line(r))
    return w.t


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        print(__doc__)
        return 2
    root = argv[0]
    rnd = random.Random(7)
    end = datetime.now(timezone.utc) - timedelta(hours=1)
    for sid, project, cwd, turns, hours_before in SESSIONS:
        write_session(root, sid, project, cwd, turns, end - timedelta(hours=hours_before), rnd)
    print("Wrote %d demo sessions to %s" % (len(SESSIONS), os.path.abspath(root)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
