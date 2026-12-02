import io
import json
import os
import unittest
from contextlib import redirect_stdout

from helpers import Log, Sandbox, ts  # noqa: F401  (helpers also puts the scripts folder on sys.path)
import tracer as tr  # plugins/agent-trace/scripts/tracer.py


def spans(root, kind):
    return [s for s in root.walk() if s.kind == kind]


class TraceTestCase(unittest.TestCase):
    def setUp(self):
        self.box = Sandbox()

    def tearDown(self):
        self.box.close()

    def build(self, log, sid="s1", content=False, bad_line=False):
        path = self.box.session_path(sid)
        log.write(path, bad_line=bad_line)
        return tr.build_trace(path, content=content)


class RequestSpans(TraceTestCase):
    def test_latency_from_api_request_and_streamed_records_are_one_span(self):
        log = Log()
        log.prompt(0, "do it")
        log.request(sent=1.0, records=[2.5, 4.25], thinkingDurationMs=800)
        root, stats = self.build(log)
        reqs = spans(root, "request")
        self.assertEqual(len(reqs), 1)
        self.assertAlmostEqual(reqs[0].duration, 3.25)
        self.assertEqual(reqs[0].attrs["claude.latency_source"], "api-request")
        self.assertEqual(reqs[0].attrs["claude.thinking_ms"], 1600)  # summed over the streamed records
        # tokens counted once per message, not once per record
        self.assertEqual(root.attrs["gen_ai.usage.output_tokens"], 100)
        self.assertEqual(root.attrs["gen_ai.usage.cache_read_input_tokens"], 1000)
        self.assertEqual(stats["requests_without_api_request"], 0)

    def test_missing_request_ref_falls_back_to_first_record(self):
        log = Log()
        log.prompt(0, "go")
        log.request(sent=1.0, records=[2.0, 3.0], with_ref=False)
        root, stats = self.build(log)
        req = spans(root, "request")[0]
        self.assertEqual(req.attrs["claude.latency_source"], "approx")
        self.assertAlmostEqual(req.duration, 1.0)
        self.assertEqual(stats["requests_without_api_request"], 1)

    def test_attribution_fields(self):
        log = Log()
        log.prompt(0, "chart")
        log.request(1, [2], attributionSkill="dataviz", attributionPlugin="viz",
                    attributionMcpServer="robinhood-trading", attributionMcpTool="get_quotes")
        root, _ = self.build(log)
        a = spans(root, "request")[0].attrs
        self.assertEqual(a["claude.skill"], "dataviz")
        self.assertEqual(a["claude.plugin"], "viz")
        self.assertEqual(a["claude.caused_by_mcp_server"], "robinhood-trading")
        self.assertEqual(a["claude.caused_by_mcp_tool"], "get_quotes")

    def test_api_error_message_is_an_error_span(self):
        log = Log()
        log.prompt(0, "go")
        log.raw({"type": "assistant", "timestamp": ts(1), "isApiErrorMessage": True, "apiErrorStatus": 429,
                 "apiErrorType": "rate_limit_error", "message": {"id": "err1", "model": "<synthetic>",
                                                                 "content": [{"type": "text", "text": "x"}]}})
        root, _ = self.build(log)
        req = spans(root, "request")[0]
        self.assertTrue(req.error)
        self.assertEqual(req.attrs["error.type"], "rate_limit_error")
        self.assertEqual(req.attrs["http.response.status_code"], 429)
        self.assertTrue(root.error)


class ToolSpans(TraceTestCase):
    def test_tool_linking_errors_and_mcp_names(self):
        log = Log()
        log.prompt(0, "go")
        log.request(1, [2], tools=[("t1", "Bash", {"command": "ls"}),
                                   ("t2", "mcp__robinhood-trading__get_quotes", {})])
        log.result(4, "t1", is_error=True)
        log.result(2.5, "t2")
        root, _ = self.build(log)
        tools = {s.attrs["gen_ai.tool.call.id"]: s for s in spans(root, "tool")}
        self.assertTrue(tools["t1"].error)
        self.assertAlmostEqual(tools["t1"].duration, 2.0)
        self.assertEqual(tools["t2"].attrs["mcp.server"], "robinhood-trading")
        self.assertEqual(tools["t2"].attrs["mcp.tool"], "get_quotes")
        self.assertEqual(root.attrs["claude.tool_errors"], 1)

    def test_tool_without_result_and_unmatched_result(self):
        log = Log()
        log.prompt(0, "go")
        log.request(1, [2], tools=[("t1", "Read", {})])
        log.result(3, "nope")
        root, stats = self.build(log)
        self.assertEqual(spans(root, "tool")[0].attrs["claude.result"], "missing")
        self.assertEqual(stats["tools_without_result"], 1)
        self.assertEqual(stats["unmatched_tool_results"], 1)

    def test_permission_wait_and_reported_duration(self):
        log = Log()
        log.prompt(0, "go")
        log.request(1, [2], tools=[("t1", "Bash", {}), ("t2", "WebSearch", {})])
        log.result(30, "t1", permissionDecision={"decision": "accept", "source": "user_temporary"})
        log.result(5, "t2", permissionDecision={"decision": "accept", "source": "config"},
                   toolUseResult={"durationSeconds": 2.5})
        root, _ = self.build(log)
        tools = {s.attrs["gen_ai.tool.call.id"]: s for s in spans(root, "tool")}
        self.assertTrue(tools["t1"].attrs["claude.waited_on_user"])
        self.assertNotIn("claude.waited_on_user", tools["t2"].attrs)
        self.assertEqual(tools["t2"].attrs["claude.reported_duration_ms"], 2500)

    def test_skill_tool_records_skill_name(self):
        log = Log()
        log.prompt(0, "go")
        log.request(1, [2], tools=[("t1", "Skill", {"skill": "pdf"})])
        log.result(2.1, "t1")
        root, _ = self.build(log)
        self.assertEqual(spans(root, "tool")[0].attrs["claude.skill"], "pdf")


class Turns(TraceTestCase):
    def test_only_typed_prompts_open_turns(self):
        log = Log()
        log.request(0.5, [0.8])  # before any prompt
        log.prompt(1, "first")
        log.request(2, [3])
        log.prompt(4, "<system-reminder>injected</system-reminder>")
        log.prompt(5, "skill body", isMeta=True)
        log.prompt(6, "done in background", turnOrigin="task_notification")
        log.prompt(7, "summary", isCompactSummary=True)
        log.request(8, [9])
        log.prompt(10, "<command-name>/agent-trace:trace</command-name>")
        log.request(11, [12])
        root, _ = self.build(log)
        self.assertEqual(root.attrs["claude.turns"], 2)
        names = [t.name for t in root.children]
        self.assertEqual(names, ["before first prompt", "turn 1", "turn 2"])
        self.assertEqual(len(spans(root.children[1], "request")), 2)  # requests at 2 s and 8 s
        self.assertEqual(len(spans(root.children[2], "request")), 1)

    def test_prompt_text_only_with_content(self):
        log = Log()
        log.prompt(0, "secret plan")
        log.request(1, [2])
        root, _ = self.build(log)
        self.assertNotIn("secret plan", json.dumps(root.to_dict()))
        root, _ = self.build(log, sid="s2", content=True)
        self.assertEqual(root.children[0].attrs["claude.prompt"], "secret plan")

    def test_compaction_event(self):
        log = Log()
        log.prompt(0, "go")
        log.raw({"type": "system", "subtype": "compact_boundary", "timestamp": ts(5),
                 "compactMetadata": {"trigger": "auto", "preTokens": 180000}})
        root, _ = self.build(log)
        ev = spans(root, "event")
        self.assertEqual(len(ev), 1)
        self.assertEqual(ev[0].attrs["claude.compaction.trigger"], "auto")


class SubAgents(TraceTestCase):
    def test_nested_subagents_any_depth_and_task_name(self):
        log = Log()
        log.prompt(0, "research")
        log.request(1, [2], tools=[("call-a", "Agent", {"subagent_type": "general-purpose"})])
        log.result(20, "call-a", toolUseResult={"totalDurationMs": 17500})

        a = Log()
        a.raw({"type": "user", "timestamp": ts(2.1), "isSidechain": True,
               "message": {"role": "user", "content": "find things"}})
        a.request(2.2, [4], model="claude-sonnet-5-5", tools=[("call-b", "Task", {"subagent_type": "web-fetch"})],
                  attributionAgent="general-purpose")
        a.result(15, "call-b")
        a.request(15.1, [19], model="claude-sonnet-5-5")

        b = Log()
        b.request(4.2, [6], model="claude-haiku-5-5", tools=[("call-c", "WebFetch", {})])
        b.result(7, "call-c")

        self.box.add_subagent("s1", "a1", {"agentType": "general-purpose", "model": "claude-sonnet-5-5",
                                           "toolUseId": "call-a", "spawnDepth": 1, "description": "dig"}, a)
        self.box.add_subagent("s1", "b1", {"agentType": "web-fetch", "model": "claude-haiku-5-5",
                                           "toolUseId": "call-b", "spawnDepth": 2, "description": "fetch"}, b)
        root, stats = self.build(log)
        subs = spans(root, "subagent")
        self.assertEqual([s.name for s in subs], ["general-purpose", "web-fetch"])
        outer, inner = subs
        # the inner sub-agent sits under the outer one's Task call
        task = [s for s in outer.children if s.kind == "tool"][0]
        self.assertEqual(task.name, "Task")
        self.assertIs(task.children[0], inner)
        self.assertEqual(stats["max_spawn_depth"], 2)
        self.assertEqual(root.attrs["claude.requests"], 4)  # 1 main + 2 outer + 1 inner
        self.assertNotIn("dig", json.dumps(root.to_dict()))  # descriptions are content
        self.assertEqual(spans(root, "tool")[0].attrs["claude.reported_duration_ms"], 17500)


class Robustness(TraceTestCase):
    def test_bad_lines_and_unknown_types_are_counted(self):
        log = Log()
        log.raw({"type": "data-flow-records", "x": 1})
        log.raw({"type": "brand-new-type"})
        log.prompt(0, "go")
        log.request(1, [2])
        log.raw({"type": "cost-state", "totalCostUSD": 0.4315836})
        root, stats = self.build(log, bad_line=True)
        self.assertEqual(stats["bad_lines"], 1)
        self.assertEqual(stats["record_types"]["other"], 2)
        self.assertEqual(root.attrs["claude.cost_usd"], 0.431584)

    def test_empty_log(self):
        root, stats = self.build(Log())
        self.assertEqual(root.attrs["claude.requests"], 0)
        self.assertIn("Session", tr.render_tree(root, stats))


class Cli(TraceTestCase):
    def run_cli(self, *args):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = tr.main(["--root", self.box.root] + list(args))
        return code, buf.getvalue()

    def test_session_prefix_and_formats(self):
        log = Log()
        log.prompt(0, "go")
        log.request(1, [2], tools=[("t1", "Bash", {})])
        log.result(3, "t1")
        log.write(self.box.session_path("abc123"))
        code, out = self.run_cli("--session", "abc", "--format", "tree")
        self.assertEqual(code, 0)
        self.assertIn("Session abc123", out)
        self.assertIn("tool Bash", out)
        code, out = self.run_cli("--session", "abc", "--format", "json")
        data = json.loads(out)
        self.assertEqual(data["trace"]["kind"], "session")
        self.assertEqual(data["trace"]["attrs"]["claude.tool_calls"], 1)

    def test_newest_session_for_cwd(self):
        old, new = Log(), Log()
        old.prompt(0, "old")
        new.prompt(0, "new")
        old.write(self.box.session_path("old"))
        new.write(self.box.session_path("new"))
        os.utime(self.box.session_path("old"), (1, 1))
        self.assertEqual(tr.project_dir_name("C:/work/demo"), "C--work-demo")
        path = tr.find_session(self.box.root, cwd="C:/work/demo")
        self.assertTrue(path.endswith("new.jsonl"))

    def test_missing_session(self):
        code, _ = self.run_cli("--session", "zzz")
        self.assertEqual(code, 1)

    def test_turn_filter(self):
        log = Log()
        log.prompt(0, "a")
        log.request(1, [2])
        log.prompt(3, "b")
        log.request(4, [5], model="claude-haiku-5-5")
        log.write(self.box.session_path("t"))
        _, out = self.run_cli("--session", "t", "--turn", "2")
        self.assertIn("turn 2", out)
        self.assertNotIn("turn 1", out)
        self.assertIn("claude-haiku-5-5", out)


if __name__ == "__main__":
    unittest.main()
