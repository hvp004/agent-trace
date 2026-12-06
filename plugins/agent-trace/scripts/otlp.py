"""agent-trace OpenTelemetry export: a session's span tree as OTLP/JSON (one ExportTraceServiceRequest).

Stdlib only. Writes a file; sends over the network only to an endpoint you name with --otlp-endpoint
(meant for a local collector such as Jaeger or Phoenix at http://localhost:4318).

Mapping (OpenTelemetry GenAI semantic conventions, which are still in Development status):
  session   -> root span "session"                       (INTERNAL)
  turn      -> span "turn N"                             (INTERNAL); compactions become span events on it
  request   -> span "chat {model}"                       (CLIENT)  gen_ai.operation.name=chat
  tool      -> span "execute_tool {tool}"                (INTERNAL) gen_ai.operation.name=execute_tool
  sub-agent -> span "invoke_agent {agent}"               (INTERNAL) gen_ai.operation.name=invoke_agent
Token counts follow the conventions: gen_ai.usage.input_tokens INCLUDES cache reads and writes, which are also
given as gen_ai.usage.cache_read.input_tokens / gen_ai.usage.cache_creation.input_tokens. Attributes that have
no convention are prefixed agent_trace.*.
"""
import hashlib
import json
import os
import re
import sys
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # sibling imports, also under `python -I`
import rollup  # noqa: E402
import tracer  # noqa: E402

VERSION = "0.2.0"
KIND_INTERNAL, KIND_CLIENT = 1, 3
STATUS_ERROR = 2


def trace_id(session_id):
    """Session UUIDs are already 128-bit hex; anything else is hashed. Deterministic, so re-exports dedupe."""
    h = re.sub(r"[^0-9a-f]", "", session_id.lower())
    if len(h) == 32 and h != "0" * 32:
        return h
    return hashlib.sha256(session_id.encode("utf-8")).hexdigest()[:32]


def span_id(session_id, path):
    sid = hashlib.sha256(("%s/%s" % (session_id, path)).encode("utf-8")).hexdigest()[:16]
    return sid if sid != "0" * 16 else "0" * 15 + "1"


def nanos(t):
    """datetime -> Unix nanoseconds as a string (OTLP/JSON encodes 64-bit ints as strings)."""
    if t is None:
        return "0"
    whole = int(t.timestamp())
    return str(whole * 1000000000 + t.microsecond * 1000)


def any_value(v):
    if isinstance(v, bool):
        return {"boolValue": v}
    if isinstance(v, int):
        return {"intValue": str(v)}
    if isinstance(v, float):
        return {"doubleValue": v}
    if isinstance(v, (list, tuple)):
        return {"arrayValue": {"values": [any_value(x) for x in v]}}
    return {"stringValue": str(v)}


def kv(attrs):
    return [{"key": k, "value": any_value(v)} for k, v in sorted(attrs.items()) if v is not None and v != []]


# --- attribute mapping -----------------------------------------------------------------------

def usage_attrs(a):
    uncached = a.get("gen_ai.usage.input_tokens", 0)
    read = a.get("gen_ai.usage.cache_read_input_tokens", 0)
    created = a.get("gen_ai.usage.cache_creation_input_tokens", 0)
    return {
        "gen_ai.usage.input_tokens": uncached + read + created,  # semconv: includes cached tokens
        "gen_ai.usage.output_tokens": a.get("gen_ai.usage.output_tokens", 0),
        "gen_ai.usage.cache_read.input_tokens": read,
        "gen_ai.usage.cache_creation.input_tokens": created,
        "agent_trace.usage.uncached_input_tokens": uncached,
        "agent_trace.usage.cache_creation_1h_tokens": a.get("claude.cache_creation_1h_tokens") or None,
        "agent_trace.usage.web_search_requests": a.get("claude.web_search_requests") or None,
    }


RENAME = {  # internal attribute -> exported attribute (only when present)
    "claude.thinking_ms": "agent_trace.thinking_ms",
    "claude.skill": "agent_trace.skill",
    "claude.plugin": "agent_trace.plugin",
    "claude.caused_by_mcp_server": "agent_trace.caused_by_mcp_server",
    "claude.caused_by_mcp_tool": "agent_trace.caused_by_mcp_tool",
    "claude.agent": "agent_trace.agent",
    "claude.latency_source": "agent_trace.latency_source",
    "claude.result": "agent_trace.tool.result",
    "claude.permission": "agent_trace.permission",
    "claude.waited_on_user": "agent_trace.waited_on_user",
    "claude.reported_duration_ms": "agent_trace.reported_duration_ms",
    "claude.spawn_depth": "agent_trace.spawn_depth",
    "claude.description": "agent_trace.description",
    "claude.prompt": "agent_trace.prompt",
    "claude.turn": "agent_trace.turn",
    "error.type": "error.type",
    "http.response.status_code": "http.response.status_code",
    "gen_ai.response.id": "gen_ai.response.id",
    "gen_ai.response.finish_reasons": "gen_ai.response.finish_reasons",
    "gen_ai.tool.call.id": "gen_ai.tool.call.id",
    "mcp.server": "agent_trace.mcp.server",
    "mcp.tool": "agent_trace.mcp.tool",
}


def otel_span(s, prices):
    """(name, kind, attributes) for one span."""
    a = s.attrs
    out = {dst: a[src] for src, dst in RENAME.items() if a.get(src) not in (None, "", [], False)}
    if s.kind == "request":
        model = a.get("gen_ai.request.model") or "unknown"
        out.update({"gen_ai.operation.name": "chat", "gen_ai.provider.name": "anthropic",
                    "gen_ai.request.model": model, "gen_ai.response.model": model})
        out.update(usage_attrs(a))
        cost = rollup.request_cost(a, prices)
        if cost is not None:
            out["agent_trace.cost_usd"] = round(cost, 6)
        return "chat %s" % model, KIND_CLIENT, out
    if s.kind == "tool":
        out.update({"gen_ai.operation.name": "execute_tool", "gen_ai.tool.name": s.name})
        if a.get("claude.agent_type"):
            out["agent_trace.agent_type"] = a["claude.agent_type"]
        return "execute_tool %s" % s.name, KIND_INTERNAL, out
    if s.kind == "subagent":
        out.update({"gen_ai.operation.name": "invoke_agent", "gen_ai.provider.name": "anthropic",
                    "gen_ai.agent.name": s.name, "gen_ai.request.model": a.get("gen_ai.request.model")})
        return "invoke_agent %s" % s.name, KIND_INTERNAL, out
    if s.kind == "turn":
        return ("turn %d" % a.get("claude.turn", 0)) if a.get("claude.turn") else "before first prompt", KIND_INTERNAL, out
    if s.kind == "session":
        out.update({"session.id": s.name, "agent_trace.requests": a.get("claude.requests"),
                    "agent_trace.tool_calls": a.get("claude.tool_calls"), "agent_trace.subagents": a.get("claude.subagents")})
        out.update(usage_attrs(a))
        return "session %s" % s.name[:8], KIND_INTERNAL, out
    return s.name, KIND_INTERNAL, out


def build_request(root, prices):
    """The whole session as one OTLP/JSON ExportTraceServiceRequest dict."""
    tid = trace_id(root.name)
    spans = []

    def emit(s, parent_sid, path):
        sid = span_id(root.name, path)
        name, kind, attrs = otel_span(s, prices)
        span = {"traceId": tid, "spanId": sid, "name": name, "kind": kind,
                "startTimeUnixNano": nanos(s.start), "endTimeUnixNano": nanos(s.end),
                "attributes": kv(attrs)}
        if parent_sid:
            span["parentSpanId"] = parent_sid
        if s.error:
            span["status"] = {"code": STATUS_ERROR, "message": str(s.attrs.get("error.type") or "error")}
        events = []
        for i, c in enumerate(s.children):
            if c.kind == "event":  # compactions: point-in-time, so span events rather than spans
                ev_attrs = {k.replace("claude.", "agent_trace."): v for k, v in c.attrs.items()}
                events.append({"timeUnixNano": nanos(c.start), "name": c.name, "attributes": kv(ev_attrs)})
            else:
                emit(c, sid, "%s/%d" % (path, i))
        if events:
            span["events"] = events
        spans.append(span)

    emit(root, None, "0")
    a = root.attrs
    resource = {
        "service.name": "claude-code",
        "session.id": root.name,
        "agent_trace.version": VERSION,
        "agent_trace.turns": a.get("claude.turns"),
        "agent_trace.cost_usd_logged": a.get("claude.cost_usd"),
    }
    spans.sort(key=lambda x: int(x["startTimeUnixNano"]))
    return {"resourceSpans": [{
        "resource": {"attributes": kv(resource)},
        "scopeSpans": [{"scope": {"name": "agent-trace", "version": VERSION}, "spans": spans}],
    }]}


def write_file(req, path):
    path = os.path.abspath(os.path.expanduser(path))
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(req, f, ensure_ascii=False)
    return path


def send(req, endpoint, timeout=30):
    """POST OTLP/JSON to a collector. `endpoint` is the base (http://localhost:4318) or the full /v1/traces URL."""
    url = endpoint.rstrip("/")
    if not url.endswith("/v1/traces"):
        url += "/v1/traces"
    if not re.match(r"^https?://", url):
        raise ValueError("endpoint must start with http:// or https://")
    body = json.dumps(req).encode("utf-8")
    r = urllib.request.Request(url, data=body, method="POST", headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(r, timeout=timeout) as resp:  # noqa: S310 (user-chosen collector URL)
        return resp.status, resp.read().decode("utf-8", "replace")[:500]
