"""The demo-log generator (docs/demo/make_demo_logs.py) keeps producing logs agent-trace reads fully."""
import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

from helpers import HERE  # noqa: F401  (helpers also puts the scripts folder on sys.path)
import rollup
import tracer

sys.path.insert(0, os.path.join(HERE, "..", "docs", "demo"))
import make_demo_logs  # noqa: E402


class Demo(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        with redirect_stdout(io.StringIO()):
            make_demo_logs.main([cls.tmp.name])
        cls.root = cls.tmp.name
        cls.paths = tracer.session_files(cls.root)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_every_session_parses_cleanly(self):
        self.assertEqual(len(self.paths), len(make_demo_logs.SESSIONS))
        for p in self.paths:
            root, stats = tracer.build_trace(p)
            self.assertEqual(stats["bad_lines"], 0)
            self.assertEqual(stats["record_types"].get("other", 0), 0)
            self.assertEqual(stats["tools_without_result"], 0)
            self.assertGreater(root.attrs["claude.turns"], 5)

    def test_prices_fit_back_exactly(self):
        prices = rollup.load_prices(self.root)
        # only token types the demo produces can be fitted: Opus writes 1-hour cache, Haiku 5-minute cache
        used = {make_demo_logs.OPUS: ("inputTokens", "outputTokens", "cacheReadInputTokens",
                                      "cacheCreationEphemeral1hInputTokens"),
                make_demo_logs.HAIKU: ("inputTokens", "outputTokens", "cacheReadInputTokens",
                                       "cacheCreationEphemeral5mInputTokens")}
        for model, keys in used.items():
            self.assertIn(model, prices)
            for k in keys:
                self.assertAlmostEqual(prices[model][k] * 1e6, make_demo_logs.PRICES[model][k] * 1e6, places=4)

    def test_shows_every_feature(self):
        roots = [tracer.build_trace(p)[0] for p in self.paths]
        prices = rollup.load_prices(self.root)
        groups, total = rollup.rollup(roots, prices)
        self.assertEqual(set(groups["skill"]) - {rollup.NO_SKILL}, {"dataviz", "pdf"})
        self.assertIn("weather", groups["mcp"])
        self.assertIn("web-fetch", groups["agent"])
        self.assertGreater(rollup.background_cost(roots, prices), 0)
        spans = [s for r in roots for s in r.walk()]
        self.assertTrue(any(s.attrs.get("claude.waited_on_user") for s in spans))
        self.assertTrue(any(s.kind == "event" for s in spans))           # a compaction
        self.assertTrue(any(s.kind == "request" and s.error for s in spans))  # an API error
        self.assertTrue(any(s.kind == "tool" and s.error for s in spans))


if __name__ == "__main__":
    unittest.main()
