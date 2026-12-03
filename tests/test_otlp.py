"""OTLP/JSON export: checked against the encoding rules of the OTLP spec, with no collector or library needed."""
import io
import json
import os
import re
import threading
import unittest
from contextlib import redirect_stdout
from http.server import BaseHTTPRequestHandler, HTTPServer

from helpers import Log, Sandbox, ts  # noqa: F401  (helpers also puts the scripts folder on sys.path)
import otlp
import rollup
import tracer

HEX32 = re.compile(r"^[0-9a-f]{32}$")
HEX16 = re.compile(r"^[0-9a-f]{16}$")
VALUE_KEYS = {"stringValue", "boolValue", "intValue", "doubleValue", "arrayValue", "kvlistValue", "bytesValue"}


def check_value(tc, v):
    tc.assertEqual(len(v), 1, v)
    (k, x), = v.items()
    tc.assertIn(k, VALUE_KEYS)
    if k == "intValue":
        tc.assertIsInstance(x, str)  # 64-bit ints are strings in OTLP/JSON
        int(x)
    if k == "arrayValue":
        for y in x["values"]:
            check_value(tc, y)


def check_otlp(tc, req):
    """Assert `req` is a well-formed OTLP/JSON ExportTraceServiceRequest; return its spans."""
    tc.assertEqual(list(req), ["resourceSpans"])
    rs = req["resourceSpans"]
    tc.assertEqual(len(rs), 1)
    for a in rs[0]["resource"]["attributes"]:
        check_value(tc, a["value"])
    spans = [s for ss in rs[0]["scopeSpans"] for s in ss["spans"]]
    ids = {s["spanId"] for s in spans}
    tc.assertEqual(len(ids), len(spans), "span ids must be unique")
    for s in spans:
        tc.assertRegex(s["traceId"], HEX32)
        tc.assertRegex(s["spanId"], HEX16)
        if "parentSpanId" in s:
            tc.assertIn(s["parentSpanId"], ids)
        tc.assertIn(s["kind"], (1, 2, 3, 4, 5))
        start, end = int(s["startTimeUnixNano"]), int(s["endTimeUnixNano"])
        tc.assertIsInstance(s["startTimeUnixNano"], str)
        tc.assertGreater(start, 10 ** 18)  # nanoseconds since 1970, not seconds or ms
        tc.assertLessEqual(start, end)
        for a in s["attributes"]:
            tc.assertIsInstance(a["key"], str)
            check_value(tc, a["value"])
        if "status" in s:
            tc.assertEqual(s["status"]["code"], 2)
        for ev in s.get("events", []):
            int(ev["timeUnixNano"])
    tc.assertEqual(len({s["traceId"] for s in spans}), 1)
    tc.assertEqual(sum(1 for s in spans if "parentSpanId" not in s), 1, "exactly one root span")
    return spans


def attrs(span):
    return {a["key"]: next(iter(a["value"].values())) for a in span["attributes"]}


class Export(unittest.TestCase):
    def setUp(self):
        self.box = Sandbox()
        log = Log()
        log.prompt(0, "go")
        log.request(1, [2], usage={"input_tokens": 2, "output_tokens": 217, "cache_read_input_tokens": 31776,
                                   "cache_creation_input_tokens": 14709,
                                   "cache_creation": {"ephemeral_1h_input_tokens": 14709}},
                    attributionSkill="dataviz", tools=[("t1", "Bash", {}), ("a1", "Agent", {"subagent_type": "web-fetch"})])
        log.result(3, "t1", is_error=True)
        log.result(9, "a1")
        log.raw({"type": "system", "subtype": "compact_boundary", "timestamp": ts(9.5),
                 "compactMetadata": {"trigger": "auto", "preTokens": 180000}})
        log.request(10, [11])
        sub = Log()
        sub.request(3.5, [5], model="claude-haiku-5-5")
        self.box.add_subagent("4f1c2b3a-1111-2222-3333-444455556666", "x",
                              {"agentType": "web-fetch", "toolUseId": "a1", "spawnDepth": 1,
                               "model": "claude-haiku-5-5"}, sub)
        self.sid = "4f1c2b3a-1111-2222-3333-444455556666"
        log.write(self.box.session_path(self.sid))
        self.root, _ = tracer.build_trace(self.box.session_path(self.sid))
        self.req = otlp.build_request(self.root, {})

    def tearDown(self):
        self.box.close()

    def test_well_formed_otlp_json(self):
        spans = check_otlp(self, self.req)
        self.assertEqual(len(spans), 1 + 1 + 3 + 2 + 1)  # session, turn, 3 requests, 2 tools, 1 sub-agent
        json.dumps(self.req)  # serializable as-is

    def test_trace_id_is_the_session_uuid_and_ids_are_stable(self):
        spans = check_otlp(self, self.req)
        self.assertEqual(spans[0]["traceId"], "4f1c2b3a111122223333444455556666")
        again = otlp.build_request(self.root, {})
        self.assertEqual([s["spanId"] for s in check_otlp(self, again)], [s["spanId"] for s in spans])
        self.assertRegex(otlp.trace_id("not-a-uuid"), HEX32)

    def test_genai_names_and_token_semantics(self):
        listed = check_otlp(self, self.req)  # sorted by start time
        spans = {s["name"]: s for s in listed}
        self.assertIn("session 4f1c2b3a", spans)
        chat = [s for s in listed if s["name"] == "chat claude-opus-5-5"][0]  # the first of two opus requests
        a = attrs(chat)
        self.assertEqual(chat["kind"], 3)  # CLIENT
        self.assertEqual(a["gen_ai.operation.name"], "chat")
        self.assertEqual(a["gen_ai.provider.name"], "anthropic")
        # semconv input_tokens includes cache reads and writes
        self.assertEqual(a["gen_ai.usage.input_tokens"], str(2 + 31776 + 14709))
        self.assertEqual(a["gen_ai.usage.cache_read.input_tokens"], "31776")
        self.assertEqual(a["gen_ai.usage.cache_creation.input_tokens"], "14709")
        self.assertEqual(a["agent_trace.usage.uncached_input_tokens"], "2")
        self.assertEqual(a["agent_trace.skill"], "dataviz")
        tool = spans["execute_tool Bash"]
        self.assertEqual(attrs(tool)["gen_ai.tool.name"], "Bash")
        self.assertEqual(tool["status"]["code"], 2)
        agent = spans["invoke_agent web-fetch"]
        self.assertEqual(attrs(agent)["gen_ai.agent.name"], "web-fetch")
        self.assertEqual(agent["parentSpanId"], spans["execute_tool Agent"]["spanId"])
        self.assertIn("chat claude-haiku-5-5", spans)

    def test_compaction_is_a_span_event_on_the_turn(self):
        spans = {s["name"]: s for s in check_otlp(self, self.req)}
        ev = spans["turn 1"]["events"]
        self.assertEqual(ev[0]["name"], "compaction")
        self.assertNotIn("compaction", spans)

    def test_cost_attribute_when_priced(self):
        prices = {"claude-opus-5-5": {k: 1e-6 for k, _ in rollup.PRICE_FEATURES}}
        spans = check_otlp(self, otlp.build_request(self.root, prices))
        chat = [s for s in spans if s["name"] == "chat claude-opus-5-5"][0]
        self.assertGreater(float(attrs(chat)["agent_trace.cost_usd"]), 0)

    def test_no_prompt_text_unless_content(self):
        self.assertNotIn('"go"', json.dumps(self.req))
        root, _ = tracer.build_trace(self.box.session_path(self.sid), content=True)
        turn = [s for s in check_otlp(self, otlp.build_request(root, {})) if s["name"] == "turn 1"][0]
        self.assertEqual(attrs(turn)["agent_trace.prompt"], "go")

    def test_nanos(self):
        from datetime import datetime, timezone
        t = datetime(2026, 12, 1, 7, 0, 0, 123000, tzinfo=timezone.utc)
        self.assertEqual(otlp.nanos(t), str(int(datetime(2026, 12, 1, 7, tzinfo=timezone.utc).timestamp()) * 10 ** 9 + 123000000))


class Collector(BaseHTTPRequestHandler):
    received = []

    def do_POST(self):  # noqa: N802
        body = self.rfile.read(int(self.headers["Content-Length"]))
        Collector.received.append((self.path, self.headers["Content-Type"], json.loads(body)))
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b"{}")

    def log_message(self, *a):
        pass


class Cli(unittest.TestCase):
    def setUp(self):
        self.box = Sandbox()
        log = Log()
        log.prompt(0, "go")
        log.request(1, [2])
        log.write(self.box.session_path("abc"))

    def tearDown(self):
        self.box.close()

    def run_cli(self, *args):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = tracer.main(["--root", self.box.root, "--session", "abc"] + list(args))
        return code, buf.getvalue()

    def test_otlp_file(self):
        out = os.path.join(self.box.root, "x", "t.json")
        code, text = self.run_cli("--otlp", out)
        self.assertEqual(code, 0)
        self.assertIn("OTLP trace (3 spans", text)
        with open(out, encoding="utf-8") as f:
            check_otlp(self, json.load(f))

    def test_send_to_local_collector(self):
        server = HTTPServer(("127.0.0.1", 0), Collector)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            Collector.received = []
            url = "http://127.0.0.1:%d" % server.server_port
            code, text = self.run_cli("--otlp-endpoint", url)
            self.assertEqual(code, 0)
            self.assertIn("Sent 3 spans", text)
            path, ctype, body = Collector.received[0]
            self.assertEqual(path, "/v1/traces")
            self.assertEqual(ctype, "application/json")
            check_otlp(self, body)
        finally:
            server.shutdown()
            server.server_close()

    def test_unreachable_collector_is_reported_not_fatal(self):
        code, text = self.run_cli("--otlp-endpoint", "http://127.0.0.1:9")
        self.assertEqual(code, 0)
        self.assertIn("Could not send", text)


if __name__ == "__main__":
    unittest.main()
