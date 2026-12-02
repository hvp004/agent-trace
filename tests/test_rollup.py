import io
import json
import unittest
from contextlib import redirect_stdout

from helpers import Log, Sandbox, ts  # noqa: F401  (helpers also puts the scripts folder on sys.path)
import rollup
import tracer

# Prices used to generate synthetic cost-state records ($ per million)
OPUS = {"inputTokens": 4, "outputTokens": 20, "cacheReadInputTokens": 0.2,
        "cacheCreationEphemeral5mInputTokens": 5, "cacheCreationEphemeral1hInputTokens": 8}


def usage_snapshot(i, prices=OPUS):
    u = {"inputTokens": 100 * i + 7, "outputTokens": 900 * i + 13 * i * i, "cacheReadInputTokens": 50000 * i + 3,
         "cacheCreationEphemeral5mInputTokens": 1000 * (i % 3), "cacheCreationEphemeral1hInputTokens": 7000 * i + 11 * i * i * i}
    u["costUSD"] = sum(prices[k] * u[k] for k in prices) / 1e6
    return u


def cost_state(i, model="claude-opus-5-5"):
    u = usage_snapshot(i)
    return {"type": "cost-state", "totalCostUSD": u["costUSD"], "modelUsage": {model: u}}


def opus_usage(inp=10, out=100, read=1000, w1h=50):
    return {"input_tokens": inp, "output_tokens": out, "cache_read_input_tokens": read,
            "cache_creation_input_tokens": w1h, "cache_creation": {"ephemeral_1h_input_tokens": w1h,
                                                                   "ephemeral_5m_input_tokens": 0}}


class Prices(unittest.TestCase):
    def test_fit_recovers_prices_exactly(self):
        p = rollup.fit_prices([usage_snapshot(i) for i in range(1, 9)])
        self.assertIsNotNone(p)
        for k, v in OPUS.items():
            self.assertAlmostEqual(p[k] * 1e6, v, places=4)
        self.assertEqual(p["webSearchRequests"], 0.0)

    def test_fit_with_web_searches_mixed_scale(self):
        prices = dict(OPUS, webSearchRequests=10000)
        snaps = []
        for i in range(1, 10):
            u = usage_snapshot(i)
            u["webSearchRequests"] = i % 4
            u["costUSD"] = sum(prices[k] * u[k] for k in prices) / 1e6
            snaps.append(u)
        p = rollup.fit_prices(snaps)
        self.assertAlmostEqual(p["webSearchRequests"], 0.01, places=6)

    def test_inconsistent_or_too_little_data_is_refused(self):
        self.assertIsNone(rollup.fit_prices([usage_snapshot(1)]))
        snaps = [usage_snapshot(i) for i in range(1, 9)]
        snaps[3]["costUSD"] *= 1.5
        self.assertIsNone(rollup.fit_prices(snaps))

    def test_request_cost(self):
        prices = {"m": rollup.fit_prices([usage_snapshot(i) for i in range(1, 9)])}
        attrs = {"gen_ai.request.model": "m", "gen_ai.usage.input_tokens": 1000000,
                 "gen_ai.usage.output_tokens": 1000000, "claude.cache_creation_1h_tokens": 1000000}
        self.assertAlmostEqual(rollup.request_cost(attrs, prices), 4 + 20 + 8, places=4)
        self.assertIsNone(rollup.request_cost({"gen_ai.request.model": "other"}, prices))

    def test_percentile_nearest_rank(self):
        self.assertEqual(rollup.pct([5, 1, 3, 2, 4], 50), 3)
        self.assertEqual(rollup.pct(list(range(1, 101)), 95), 95)
        self.assertIsNone(rollup.pct([], 50))


class Rollups(unittest.TestCase):
    def setUp(self):
        self.box = Sandbox()
        log = Log()
        for i in range(1, 9):
            log.raw(cost_state(i))  # gives the sandbox fitted Opus prices
        log.prompt(0, "chart it")
        log.request(1, [3], usage=opus_usage(out=1000), attributionSkill="dataviz",
                    tools=[("m1", "mcp__claude_ai_Gmail__search", {}), ("t1", "Bash", {}), ("t2", "Bash", {})])
        log.result(4, "m1")
        log.result(5, "t1", is_error=True)
        log.result(60, "t2", permissionDecision={"decision": "accept", "source": "user_temporary"})
        log.request(61, [62], usage=opus_usage(out=10), attributionMcpServer="claude.ai Gmail")
        log.request(63, [64], usage=opus_usage(out=10), tools=[("a1", "Agent", {"subagent_type": "web-fetch"})])
        log.result(80, "a1")
        sub = Log()
        sub.request(64.5, [70], model="claude-haiku-5-5", usage=opus_usage(out=500))
        self.box.add_subagent("s1", "x", {"agentType": "web-fetch", "model": "claude-haiku-5-5",
                                          "toolUseId": "a1", "spawnDepth": 1}, sub)
        log.write(self.box.session_path("s1"))
        self.prices = rollup.load_prices(self.box.root)
        self.root, self.stats = tracer.build_trace(self.box.session_path("s1"))

    def tearDown(self):
        self.box.close()

    def table(self):
        groups, total = rollup.rollup([self.root], self.prices)
        return rollup.rows(groups, total), total

    def test_prices_loaded_from_cost_state(self):
        self.assertIn("claude-opus-5-5", self.prices)
        self.assertNotIn("claude-haiku-5-5", self.prices)

    def test_skill_rollup_and_headline(self):
        t, total = self.table()
        skills = {r["key"]: r for r in t["skill"]}
        self.assertEqual(skills["dataviz"]["calls"], 1)
        self.assertEqual(skills["dataviz"]["tokens_out"], 1000)
        self.assertEqual(skills[rollup.NO_SKILL]["requests"], 3)  # 2 main + 1 sub-agent
        share = skills["dataviz"]["cost_share"] + skills[rollup.NO_SKILL]["cost_share"]
        self.assertAlmostEqual(share, 1.0, places=3)
        self.assertTrue(rollup.headline(t).startswith("Top skill by cost: dataviz"))

    def test_mcp_names_from_both_sources_merge(self):
        t, _ = self.table()
        mcp = {r["key"]: r for r in t["mcp"]}
        self.assertEqual(list(mcp), ["claude_ai_Gmail"])
        self.assertEqual(mcp["claude_ai_Gmail"]["calls"], 1)        # tool calls
        self.assertEqual(mcp["claude_ai_Gmail"]["requests"], 1)     # requests after its results

    def test_tool_latency_skips_human_waits(self):
        t, _ = self.table()
        bash = {r["key"]: r for r in t["tool"]}["Bash"]
        self.assertEqual(bash["calls"], 2)
        self.assertEqual(bash["errors"], 1)
        self.assertAlmostEqual(bash["p95_s"], 2.0)  # the 57 s approval wait is not latency

    def test_subagent_tokens_and_unpriced_model(self):
        t, _ = self.table()
        agent = {r["key"]: r for r in t["agent"]}["web-fetch"]
        self.assertEqual(agent["tokens_out"], 500)
        self.assertFalse(agent["cost_complete"])
        self.assertEqual(rollup.unpriced_models([self.root], self.prices), {"claude-haiku-5-5"})

    def test_background_cost(self):
        itemized = rollup.itemized_cost(self.root, self.prices)
        self.root.attrs["claude.cost_usd"] = itemized + 1.5
        self.assertAlmostEqual(rollup.background_cost([self.root], self.prices), 1.5)
        self.root.attrs["claude.cost_usd"] = itemized - 1  # never negative
        self.assertEqual(rollup.background_cost([self.root], self.prices), 0.0)

    def test_session_summary(self):
        text = rollup.render_session_summary(self.root, self.stats, self.prices)
        for part in ("Slowest turns", "Costliest requests", "Slowest tool calls", "Errors: Bash ×1",
                     "Top skill by cost: dataviz", "waited on you"):
            self.assertIn(part, text)

    def run_cli(self, mod, *args):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = mod.main(["--root", self.box.root] + list(args))
        return code, buf.getvalue()

    def test_rollup_cli_text_and_json(self):
        code, out = self.run_cli(rollup, "--all-projects", "--days", "0")
        self.assertEqual(code, 0)
        self.assertIn("Top skill by cost: dataviz", out)
        self.assertIn("no fitted price for claude-haiku-5-5", out)
        code, out = self.run_cli(rollup, "--all-projects", "--days", "0", "--format", "json")
        data = json.loads(out)
        self.assertEqual(data["sessions"], 1)
        self.assertAlmostEqual(data["prices_per_million"]["claude-opus-5-5"]["outputTokens"], 20)

    def test_cutoff_excludes_older_spans(self):
        from datetime import datetime, timezone
        _, total = rollup.rollup([self.root], self.prices, cutoff=datetime(2030, 1, 1, tzinfo=timezone.utc))
        self.assertEqual(total.requests, 0)
        cutoff = datetime(2026, 12, 1, 7, 1, 0, tzinfo=timezone.utc)  # 60 s after the session starts
        _, total = rollup.rollup([self.root], self.prices, cutoff=cutoff)
        self.assertEqual(total.requests, 3)  # the requests at 61 s, 63 s and the sub-agent's at 64.5 s

    def test_tracer_defaults_to_summary_and_tree_for_a_turn(self):
        _, out = self.run_cli(tracer, "--session", "s1")
        self.assertIn("Slowest turns", out)
        _, out = self.run_cli(tracer, "--session", "s1", "--turn", "1")
        self.assertIn("└ turn 1", out)
        self.assertNotIn("Slowest turns", out)


class AskUser(unittest.TestCase):
    def test_ask_user_question_is_a_wait(self):
        box = Sandbox()
        try:
            log = Log()
            log.prompt(0, "go")
            log.request(1, [2], tools=[("q1", "AskUserQuestion", {})])
            log.result(90, "q1")
            log.write(box.session_path("s"))
            root, _ = tracer.build_trace(box.session_path("s"))
            tool = [s for s in root.walk() if s.kind == "tool"][0]
            self.assertTrue(tool.attrs["claude.waited_on_user"])
        finally:
            box.close()


if __name__ == "__main__":
    unittest.main()
