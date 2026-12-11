"""Trace Lite (plugins/agent-trace-lite) is instructions only, and its Grep patterns give the full tracer's numbers.

The patterns are read from the command file itself, so editing a pattern there is what gets tested. They're applied
per line, the way Grep's count mode counts, to the demo logs (written in Claude Code's own field order).
"""
import io
import json
import os
import re
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

from helpers import HERE
import tracer

sys.path.insert(0, os.path.join(HERE, "..", "docs", "demo"))
import make_demo_logs  # noqa: E402

LITE = os.path.join(HERE, "..", "plugins", "agent-trace-lite")
COMMAND = os.path.join(LITE, "commands", "trace.md")


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def patterns():
    """{row label: regex} from the command's Markdown tables ("| label | `pattern` |", with \\| for |)."""
    out = {}
    for line in read(COMMAND).splitlines():
        m = re.match(r"^\| ([^|`]+?) \| `(.+)` \|$", line)
        if m:
            out[m.group(1)] = m.group(2).replace("\\|", "|")
    return out


def count(path, pattern):
    rx = re.compile(pattern)
    with open(path, encoding="utf-8") as f:
        return sum(1 for line in f if rx.search(line))


class InstructionsOnly(unittest.TestCase):
    def test_no_code_no_shell_only_read_grep_glob(self):
        files = [os.path.relpath(os.path.join(d, f), LITE) for d, _, fs in os.walk(LITE) for f in fs]
        self.assertEqual(sorted(files), sorted([os.path.join(".claude-plugin", "plugin.json"),
                                                os.path.join(".claude-plugin", "icon.png"),
                                                os.path.join("commands", "trace.md"), "README.md"]))
        text = read(COMMAND)
        self.assertIn("\nallowed-tools: Read, Grep, Glob\n", text)
        self.assertNotIn("!`", text)  # no inline shell

    def test_manifest_and_marketplace_agree(self):
        manifest = json.loads(read(os.path.join(LITE, ".claude-plugin", "plugin.json")))
        market = json.loads(read(os.path.join(HERE, "..", ".claude-plugin", "marketplace.json")))
        entry = [p for p in market["plugins"] if p["name"] == "agent-trace-lite"][0]
        self.assertEqual(entry["version"], manifest["version"])
        self.assertEqual(entry["source"], "./plugins/agent-trace-lite")

    def test_answers_carry_no_promotion(self):
        self.assertNotIn("full **agent-trace**", read(COMMAND))
        self.assertIn("https://github.com/hvp004/agent-trace", read(os.path.join(LITE, "README.md")))

    def test_no_text_the_directory_refuses(self):
        # the Claude directory's text check refused 0.1.0 for install commands and an argument variable
        for path in (COMMAND, os.path.join(LITE, "README.md")):
            for text in ("/plugin ", "$ARGUMENTS", "README.md"):
                self.assertNotIn(text, read(path), path)
        self.assertNotIn("http", read(COMMAND))


class PatternsMatchTheTracer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        with redirect_stdout(io.StringIO()):
            make_demo_logs.main([cls.tmp.name])
        cls.paths = tracer.session_files(cls.tmp.name)
        cls.p = patterns()

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_all_rows_parse(self):
        for label in ("Your prompts (turns)", "API requests", "Tool calls", "Tool calls that failed",
                      "Tool calls you approved by hand", "Context compactions", "API errors", "Shell", "MCP tools",
                      "Questions to you"):
            self.assertIn(label, self.p)
            re.compile(self.p[label])

    def test_counts_equal_the_full_tracer(self):
        for path in self.paths:
            root, _ = tracer.build_trace(path)
            main = []  # spans in the main log, not inside sub-agents

            def rec(s):
                main.append(s)
                if s.kind != "subagent":
                    for c in s.children:
                        rec(c)
            rec(root)
            tools = [s for s in main if s.kind == "tool"]
            reqs = [s for s in main if s.kind == "request"]
            lite = lambda label: count(path, self.p[label])  # noqa: E731
            name = os.path.basename(path)[:8]
            self.assertEqual(lite("Your prompts (turns)"), root.attrs["claude.turns"], name)
            self.assertEqual(lite("Tool calls"), len(tools), name)
            self.assertEqual(lite("Tool calls that failed"), sum(s.error for s in tools), name)
            self.assertEqual(lite("Context compactions"), sum(s.kind == "event" for s in main), name)
            self.assertEqual(lite("API errors"), sum(s.error for s in reqs), name)
            # the tracer also counts an API error as a request; the log has no api-request record for it
            self.assertEqual(lite("API requests"), len(reqs) - sum(s.error for s in reqs), name)
            # the tracer's "waited on you" also covers AskUserQuestion, which Lite lists as "Questions to you"
            waited = sum(bool(s.attrs.get("claude.waited_on_user")) for s in tools)
            self.assertEqual(lite("Tool calls you approved by hand") + lite("Questions to you"), waited, name)
            self.assertEqual(lite("MCP tools"), sum(1 for s in tools if s.name.startswith("mcp__")), name)

    def test_last_record_time_pattern(self):
        """The pattern that finds the newest log matches at most once per line, and ends on the log's last time."""
        rx = re.compile(re.search(r"with the pattern `(\"timestamp.+?\$)`", read(COMMAND)).group(1))
        for path in self.paths:
            with open(path, encoding="utf-8") as f:
                found = [rx.findall(line.rstrip("\n")) for line in f]
            self.assertTrue(all(len(m) <= 1 for m in found))
            times = [re.match(r'"timestamp":"([^"]+)', m[0]).group(1) for m in found if m]
            self.assertTrue(times)
            self.assertEqual(times[-1], max(times))
        # some records keep text after the time; matching them would pull prompt text into the conversation
        self.assertIsNone(rx.search('{"type":"queue-operation","timestamp":"2026-12-01T00:00:00Z","sessionId":"a","content":"secret"}'))

    def test_cost_record_is_found_and_parses(self):
        for path in self.paths:
            with open(path, encoding="utf-8") as f:
                last = [line for line in f if re.search(r"^\{\"type\":\"cost-state\"", line)][-1]
            rec = json.loads(last)
            root, _ = tracer.build_trace(path)
            self.assertAlmostEqual(rec["totalCostUSD"], root.attrs["claude.cost_usd"], places=6)
            for usage in rec["modelUsage"].values():
                for k in ("inputTokens", "cacheReadInputTokens", "cacheCreationInputTokens", "outputTokens"):
                    self.assertIn(k, usage)


if __name__ == "__main__":
    unittest.main()
