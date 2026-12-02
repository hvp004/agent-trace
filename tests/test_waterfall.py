import io
import json
import os
import re
import unittest
from contextlib import redirect_stdout

from helpers import Log, Sandbox  # noqa: F401  (helpers also puts the scripts folder on sys.path)
import rollup
import tracer
import waterfall_html as wf


def embedded(html):
    m = re.search(r'<script id="data" type="application/json">(.*?)</script>', html, re.S)
    return json.loads(m.group(1))


class WaterfallTestCase(unittest.TestCase):
    def setUp(self):
        self.box = Sandbox()

    def tearDown(self):
        self.box.close()

    def trace(self, log, sid="s1", content=False):
        log.write(self.box.session_path(sid))
        return tracer.build_trace(self.box.session_path(sid), content=content)


class CriticalPath(WaterfallTestCase):
    def test_sequential_spans_are_all_critical_parallel_short_one_is_not(self):
        log = Log()
        log.prompt(0, "go")
        log.request(1, [2], tools=[("a", "WebSearch", {}), ("b", "WebSearch", {})])
        log.result(3, "a")    # short parallel call: not on the path
        log.result(9, "b")    # the long one decides when the next request can start
        log.request(9.5, [12])
        root, _ = self.trace(log)
        turn = root.children[0]
        wf.mark_critical(turn.children, turn.end)
        crit = {(s.kind, s.attrs.get("gen_ai.tool.call.id")): bool(s.attrs.get("claude.critical")) for s in turn.children}
        self.assertTrue(crit[("tool", "b")])
        self.assertFalse(crit[("tool", "a")])
        self.assertTrue(all(v for (k, _), v in crit.items() if k == "request"))

    def test_critical_path_continues_into_subagent(self):
        log = Log()
        log.prompt(0, "go")
        log.request(1, [2], tools=[("call", "Agent", {"subagent_type": "web-fetch"})])
        log.result(10, "call")
        sub = Log()
        sub.request(2.1, [4], model="claude-haiku-5-5", tools=[("f", "WebFetch", {})])
        sub.result(6, "f")
        sub.request(6.1, [9.5], model="claude-haiku-5-5")
        self.box.add_subagent("s1", "x", {"agentType": "web-fetch", "toolUseId": "call", "spawnDepth": 1}, sub)
        root, _ = self.trace(log)
        turn = root.children[0]
        wf.mark_critical(turn.children, turn.end)
        agent = [s for s in root.walk() if s.kind == "subagent"][0]
        self.assertTrue(agent.attrs.get("claude.critical"))
        self.assertTrue(all(c.attrs.get("claude.critical") for c in agent.children))


class Page(WaterfallTestCase):
    def make(self, content=False):
        log = Log()
        log.prompt(0, "secret </script><b>prompt</b>")
        log.request(1, [2], attributionSkill="dataviz",
                    tools=[("m", "mcp__claude_ai_Gmail__search", {}), ("t", "Bash", {})])
        log.result(3, "m")
        log.result(4, "t", is_error=True)
        log.request(5, [7], usage={"input_tokens": 5, "output_tokens": 10, "cache_read_input_tokens": 0,
                                   "cache_creation_input_tokens": 900000})
        log.prompt(8, "second")
        log.request(9, [10])
        root, stats = self.trace(log, content=content)
        return wf.render_html(wf.build_data(root, stats, {}))

    def test_self_contained_and_offline(self):
        html = self.make()
        self.assertTrue(html.startswith("<!doctype html>"))
        self.assertNotRegex(html, r'<(script|link)[^>]+(src|href)="https?:')
        self.assertIn('data-theme="dark"', html)  # dark by default, with a toggle
        self.assertIn('id="theme"', html)

    def test_data_shape(self):
        data = embedded(self.make())
        kinds = [s["k"] for s in data["spans"]]
        self.assertEqual(kinds.count("turn"), 2)
        self.assertEqual(kinds.count("request"), 3)
        self.assertEqual(data["facets"]["skill"], ["dataviz"])
        self.assertEqual(data["facets"]["mcp"], ["claude_ai_Gmail"])
        self.assertEqual(data["session"]["tool_errors"], 1)
        # parents always come before their children (the page relies on it)
        for s in data["spans"]:
            self.assertLess(s["p"], s["i"])
        bash = [s for s in data["spans"] if s["n"] == "Bash"][0]
        self.assertEqual(bash["e"], 1)
        self.assertEqual(bash["d"], 2000)

    def test_top_list_orders_by_cost_then_tokens(self):
        data = embedded(self.make())
        first = data["spans"][data["top"][0]]
        self.assertEqual(first["a"]["in"], 900005)  # unpriced here, so the biggest input comes first

    def test_no_prompt_text_without_content_and_escaped_with_it(self):
        html = self.make()
        self.assertNotIn("secret", html)
        html = self.make(content=True)
        self.assertNotIn("</script><b>", html)  # cannot break out of the data block
        self.assertEqual(embedded(html)["spans"][0]["a"]["prompt"], "secret </script><b>prompt</b>")

    def test_costs_when_priced(self):
        log = Log()
        log.prompt(0, "go")
        log.request(1, [2])
        root, stats = self.trace(log)
        prices = {"claude-opus-5-5": {k: 1e-6 for k, _ in rollup.PRICE_FEATURES}}
        data = wf.build_data(root, stats, prices)
        req = [s for s in data["spans"] if s["k"] == "request"][0]
        self.assertAlmostEqual(req["a"]["cost"], (10 + 100 + 1000 + 50) * 1e-6, places=6)


class Cli(WaterfallTestCase):
    def test_html_flag_writes_file_and_prints_path(self):
        log = Log()
        log.prompt(0, "go")
        log.request(1, [2])
        log.write(self.box.session_path("abc"))
        out_path = os.path.join(self.box.root, "out", "page.html")
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = tracer.main(["--root", self.box.root, "--session", "abc", "--html", out_path])
        self.assertEqual(code, 0)
        self.assertTrue(os.path.isfile(out_path))
        self.assertIn("HTML waterfall: " + out_path, buf.getvalue())

    def test_default_path(self):
        p = wf.default_path("084b8995-2560-4784")
        self.assertTrue(p.endswith(os.path.join(".claude", "agent-trace", "084b8995.html")))


if __name__ == "__main__":
    unittest.main()
