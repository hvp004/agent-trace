import io
import json
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout

from helpers import ts  # noqa: F401  (helpers also puts the scripts folder on sys.path)
import evaltrace as ev


def stream_run(path, with_skill=True, subagent=False, out_tokens=40, cost=0.05):
    """A stream-json trace shaped like `claude plugin eval` writes it (out/trace.jsonl)."""
    def usage(inp, out):
        return {"input_tokens": 2, "output_tokens": out, "cache_read_input_tokens": inp, "cache_creation_input_tokens": 0}
    recs = [{"type": "system", "subtype": "init", "model": "claude-opus-5-5", "session_id": "s"}]
    t = 1.0
    if with_skill:
        recs.append({"type": "assistant", "timestamp": ts(t), "parent_tool_use_id": None, "request_id": "r1",
                     "message": {"id": "m1", "model": "claude-opus-5-5", "usage": usage(5000, 3),  # snapshot: low
                                 "content": [{"type": "tool_use", "id": "sk", "name": "Skill", "input": {"skill": "p:shout"}}]}})
        recs.append({"type": "user", "timestamp": ts(t + 0.05), "parent_tool_use_id": None, "tool_use_result": {},
                     "message": {"content": [{"type": "tool_result", "tool_use_id": "sk", "content": "ok"}]}})
        t += 0.1
    if subagent:
        recs.append({"type": "assistant", "timestamp": ts(t + 0.5), "parent_tool_use_id": None,
                     "message": {"id": "m2", "model": "claude-opus-5-5", "usage": usage(6000, 5),
                                 "content": [{"type": "tool_use", "id": "ag", "name": "Agent", "input": {"subagent_type": "web-fetch"}}]}})
        recs.append({"type": "assistant", "timestamp": ts(t + 2.0), "parent_tool_use_id": "ag",
                     "message": {"id": "m3", "model": "claude-haiku-5-5", "usage": usage(900, 50),
                                 "content": [{"type": "tool_use", "id": "wf", "name": "WebFetch", "input": {}}]}})
        recs.append({"type": "user", "timestamp": ts(t + 3.0), "parent_tool_use_id": "ag",
                     "message": {"content": [{"type": "tool_result", "tool_use_id": "wf", "is_error": True}]}})
        recs.append({"type": "user", "timestamp": ts(t + 4.0), "parent_tool_use_id": None,
                     "message": {"content": [{"type": "tool_result", "tool_use_id": "ag"}]}})
        t += 4.0
    recs.append({"type": "rate_limit_event", "uuid": "x"})
    recs.append({"type": "assistant", "timestamp": ts(t + 0.8), "parent_tool_use_id": None,
                 "message": {"id": "m9", "model": "claude-opus-5-5", "usage": usage(5100, 4), "stop_reason": None,
                             "content": [{"type": "text", "text": "HELLO!!!"}]}})
    recs.append({"type": "result", "subtype": "success", "is_error": False, "duration_ms": int((t + 0.9) * 1000),
                 "duration_api_ms": int((t + 0.7) * 1000), "num_turns": 3, "total_cost_usd": cost,
                 "modelUsage": {"claude-opus-5-5": {"inputTokens": 6, "outputTokens": out_tokens,
                                                    "cacheReadInputTokens": 10100, "cacheCreationInputTokens": 0}}})
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        for r in recs:
            f.write(json.dumps(r) + "\n")
    return path


def run(trace, score, cost, dur, turns, passed=None):
    return {"score": score, "passed": score >= 1 if passed is None else passed, "costUsd": cost,
            "durationSeconds": dur, "turns": turns, "error": None, "startedAt": ts(0), "tracePath": trace}


class EvalTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def result(self, cases):
        data = {"schemaVersion": 1, "claudeVersion": "2.1.334", "startedAt": ts(0),
                "suite": {"ablation": "with-without", "plugins": [{"name": "p", "version": "0.1.0"}]},
                "cases": cases}
        path = os.path.join(self.d, "eval.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f)
        return path, data


class RunTrace(EvalTestCase):
    def test_requests_tools_and_exact_totals(self):
        p = stream_run(os.path.join(self.d, "a", "trace.jsonl"), out_tokens=90)
        root, t = ev.build_run_trace(p, "case/with/1", ts(0))
        self.assertEqual(t["requests"], 2)
        self.assertEqual(t["tool_calls"], 1)
        self.assertEqual(t["skills"], {"p:shout": 1})
        # run totals come from the result record, not the mid-stream snapshots (3 + 4 output tokens)
        self.assertEqual(t["tokens_out"], 90)
        self.assertEqual(t["tokens_in"], 10106)
        self.assertTrue(t["tokens_exact"])
        self.assertEqual(t["duration_ms"], 2000)
        req = [s for s in root.walk() if s.kind == "request"][0]
        self.assertEqual(req.attrs["claude.latency_source"], "approx")
        self.assertAlmostEqual(req.duration, 1.0)  # from the run's start to the first response

    def test_subagent_nests_under_its_tool_via_parent_tool_use_id(self):
        p = stream_run(os.path.join(self.d, "b", "trace.jsonl"), subagent=True)
        root, t = ev.build_run_trace(p, "x", ts(0))
        agent_tool = [s for s in root.walk() if s.kind == "tool" and s.name == "Agent"][0]
        sub = agent_tool.children[0]
        self.assertEqual(sub.kind, "subagent")
        self.assertEqual(sub.name, "web-fetch")
        self.assertEqual([c.name for c in sub.children], ["claude-haiku-5-5", "WebFetch"])
        self.assertEqual(t["tool_errors"], 1)
        self.assertEqual(t["subagents"], 1)
        self.assertEqual(t["requests"], 4)


class Comparison(EvalTestCase):
    def make(self, keep_traces=True):
        def tr(name):
            return stream_run(os.path.join(self.d, name, "trace.jsonl"), with_skill=name.startswith("w"),
                              out_tokens=90 if name.startswith("w") else 12) if keep_traces else os.path.join(self.d, "gone", name)
        cases = [
            {"name": "hello", "arms": {"with": [run(tr("w1"), 1, 0.05, 2, 3), run(tr("w2"), 1, 0.06, 3, 3)],
                                       "without": [run(tr("o1"), 0, 0.04, 1, 1), run(tr("o2"), 0, 0.04, 1, 1)]}},
            {"name": "bye", "arms": {"with": [run(tr("w3"), 1, 0.05, 2, 3)], "without": [run(tr("o3"), 1, 0.05, 2, 1)]}},
        ]
        return self.result(cases)

    def test_per_case_deltas(self):
        path, data = self.make()
        cmp = ev.compare(data)
        hello = cmp["cases"][0]
        self.assertEqual(hello["arms"]["with"]["runs"], 2)
        self.assertEqual(hello["arms"]["with"]["traced"], 2)
        self.assertAlmostEqual(hello["delta"]["score"]["abs"], 1.0)
        self.assertAlmostEqual(hello["delta"]["cost"]["abs"], 0.015)
        self.assertAlmostEqual(hello["delta"]["tokens_out"]["abs"], 78)
        self.assertEqual(hello["arms"]["with"]["skills"], {"p:shout": 2})
        # duration prefers the trace's exact ms (2.0 s per run) over the eval's whole seconds (2 and 3 -> 2.5)
        self.assertAlmostEqual(hello["arms"]["with"]["duration_s"], 2.0)

    def test_overall_score_is_a_mean_not_a_sum(self):
        _, data = self.make()
        o = ev.compare(data)["overall"]
        self.assertAlmostEqual(o["score"]["abs"], 0.5)        # (1.0 + 0.0) / 2
        self.assertAlmostEqual(o["cost"]["abs"], 0.015 + 0.0)  # costs add up

    def test_without_traces_uses_eval_numbers_and_says_so(self):
        path, data = self.make(keep_traces=False)
        cmp = ev.compare(data)
        w = cmp["cases"][0]["arms"]["with"]
        self.assertEqual(w["traced"], 0)
        self.assertIsNone(w["tokens_in"])
        self.assertAlmostEqual(w["duration_s"], 2.5)
        text = ev.render(data, cmp, path)
        self.assertIn("had no trace", text)
        self.assertIn("--keep-temp", text)
        self.assertNotIn("tokens in", text)

    def test_text_output(self):
        path, data = self.make()
        text = ev.render(data, ev.compare(data), path)
        for part in ("Case hello (with 2 runs / without 2 runs)", "tokens out", "skills used (with): p:shout ×2",
                     "Overall with vs without"):
            self.assertIn(part, text)


class FindAndCli(EvalTestCase):
    def test_find_result_variants(self):
        res = os.path.join(self.d, "evals", "results")
        old = os.path.join(res, "2026-12-01T00-00-00-000Z", "aggregate-result.json")
        new = os.path.join(res, "2026-12-02T00-00-00-000Z", "aggregate-result.json")
        for p in (old, new):
            os.makedirs(os.path.dirname(p))
            with open(p, "w") as f:
                f.write('{"cases": []}')
        os.utime(old, (1, 1))
        self.assertEqual(ev.find_result(res), new)
        self.assertEqual(ev.find_result(os.path.dirname(old)), old)
        self.assertEqual(ev.find_result(old), old)
        self.assertIsNone(ev.find_result(os.path.join(self.d, "nope")))

    def test_not_an_eval_result(self):
        p = os.path.join(self.d, "x.json")
        with open(p, "w") as f:
            f.write("[]")
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(ev.main([p]), 1)

    def test_cli_json(self):
        path, _ = self.result([{"name": "c", "arms": {"with": [run(None, 1, 0.05, 2, 3)],
                                                      "without": [run(None, 0, 0.04, 1, 1)]}}])
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(ev.main([path, "--format", "json"]), 0)
        out = json.loads(buf.getvalue())
        self.assertAlmostEqual(out["comparison"]["cases"][0]["delta"]["cost"]["abs"], 0.01)
        self.assertEqual(out["removed"], [])


class Cleanup(unittest.TestCase):
    def test_only_kept_eval_folders_in_the_temp_dir_are_removed(self):
        tmp = tempfile.gettempdir()
        kept = tempfile.mkdtemp(prefix="claude-eval-", dir=tmp)
        kept_name = os.path.basename(kept)
        if not ev.KEPT_DIR_RE.match(kept_name):  # mkdtemp suffixes can include "_"; use a clean name instead
            shutil.rmtree(kept)
            kept = os.path.join(tmp, "claude-eval-agtracetest")
            os.makedirs(kept, exist_ok=True)
        other = tempfile.mkdtemp(prefix="not-eval-")
        try:
            for d in (kept, other):
                os.makedirs(os.path.join(d, "out"), exist_ok=True)
                open(os.path.join(d, "out", "trace.jsonl"), "w").close()
            data = {"cases": [{"arms": {"with": [{"tracePath": os.path.join(kept, "out", "trace.jsonl")},
                                                 {"tracePath": os.path.join(other, "out", "trace.jsonl")},
                                                 {"tracePath": None}]}}]}
            removed = ev.cleanup(data)
            self.assertEqual([os.path.normcase(p) for p in removed], [os.path.normcase(os.path.realpath(kept))])
            self.assertFalse(os.path.exists(kept))
            self.assertTrue(os.path.exists(other))  # wrong name: never touched
        finally:
            shutil.rmtree(kept, ignore_errors=True)
            shutil.rmtree(other, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
