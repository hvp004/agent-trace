import io
import os
import re
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone

from helpers import Log, Sandbox  # noqa: F401  (helpers also puts the scripts folder on sys.path)
import md_report as md
import rollup
import tracer

NOW = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)


class MdTestCase(unittest.TestCase):
    def setUp(self):
        self.box = Sandbox()

    def tearDown(self):
        self.box.close()

    def trace(self, log, sid="s1", content=False):
        log.write(self.box.session_path(sid))
        return tracer.build_trace(self.box.session_path(sid), content=content)

    def make(self, content=False, prices=None):
        log = Log()
        log.prompt(0, "secret | *prompt* <b>")
        log.request(1, [2], attributionSkill="dataviz",
                    tools=[("m", "mcp__claude_ai_Gmail__search", {}), ("t", "Bash", {})])
        log.result(3, "m")
        log.result(4, "t", is_error=True)
        log.request(5, [7])
        log.prompt(8, "second")
        log.request(9, [10])
        root, stats = self.trace(log, content=content)
        return md.render_md(root, stats, prices or {}, now=NOW)


def table_rows(text, heading):
    """The data rows of the first table after `heading`, split into cells (escaped pipes kept together)."""
    part = text.split(heading, 1)[1].split("\n\n", 2)[1]
    rows = [r for r in part.splitlines() if r.startswith("|")][2:]
    return [[c.strip() for c in re.split(r"(?<!\\)\|", r)[1:-1]] for r in rows]


class Report(MdTestCase):
    def test_sections_and_tables(self):
        text = self.make()
        self.assertTrue(text.startswith("# agent-trace · session s1"))
        for heading in ("## Slowest turns", "## Costliest requests", "## Slowest tool calls", "## Errors",
                        "## Rollups", "### Skills", "### Tools", "## Span tree"):
            self.assertIn("\n" + heading + "\n", text)
        self.assertIn("- Bash ×1", text)
        self.assertIn("report written 2026-12-05 12:00 UTC", text)
        tools = table_rows(text, "## Slowest tool calls")
        self.assertEqual([r[1] for r in tools], ["Bash", "mcp\\_\\_claude\\_ai\\_Gmail\\_\\_search"])
        self.assertEqual(tools[0][3], "✗")
        # every row of a table has as many cells as its header
        for block in re.findall(r"((?:^\|.*\n)+)", text, re.M):
            widths = {len(re.split(r"(?<!\\)\|", r)) for r in block.splitlines()}
            self.assertEqual(len(widths), 1, block)

    def test_same_numbers_as_the_terminal_summary(self):
        log = Log()
        log.prompt(0, "go")
        log.request(1, [2], attributionSkill="dataviz")
        root, stats = self.trace(log)
        prices = {"claude-opus-5-5": {k: 1e-6 for k, _ in rollup.PRICE_FEATURES}}
        text = md.render_md(root, stats, prices, now=NOW)
        summary = rollup.render_session_summary(root, stats, prices)
        self.assertIn(tracer.session_header(root), summary)
        self.assertIn(md.cell(tracer.session_header(root)), text)
        self.assertIn(rollup.headline(rollup.session_summary(root, stats, prices)["table"]), summary)
        self.assertIn("**Top skill by cost: dataviz", text)

    def test_tree_is_fenced_and_collapsed(self):
        text = self.make()
        self.assertIn("<details><summary>All 2 turns as a span tree</summary>", text)
        self.assertIn("```text\nSession s1", text)
        self.assertIn("├ turn 1", text)

    def test_no_prompt_text_without_content_and_escaped_with_it(self):
        self.assertNotIn("secret", self.make())
        text = self.make(content=True)
        self.assertIn("| Prompt |", text)
        row = table_rows(text, "## Slowest turns")
        self.assertIn("secret \\| \\*prompt\\* \\<b\\>", [r[-1] for r in row])
        self.assertNotIn("<b>", text.split("## Span tree")[0])  # raw HTML only inside the code block

    def test_fence_outgrows_backticks_in_the_text(self):
        self.assertEqual(md.fence("plain"), "```")
        self.assertEqual(md.fence("a ```` b"), "`````")

    def test_cell_is_one_line(self):
        self.assertEqual(md.cell("a\nb  c"), "a b c")
        self.assertEqual(md.cell(""), " ")


class Cli(MdTestCase):
    def test_md_flag_writes_file_and_prints_path(self):
        log = Log()
        log.prompt(0, "go")
        log.request(1, [2])
        log.write(self.box.session_path("abc"))
        out_path = os.path.join(self.box.root, "out", "report.md")
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = tracer.main(["--root", self.box.root, "--session", "abc", "--md", out_path])
        self.assertEqual(code, 0)
        self.assertIn("Slowest turns", buf.getvalue())  # the usual summary still prints
        self.assertIn("Markdown report: " + out_path, buf.getvalue())
        with open(out_path, encoding="utf-8") as f:
            self.assertIn("## Span tree", f.read())

    def test_default_path(self):
        p = md.default_path("4f1c2b3a-1111-2222")
        self.assertTrue(p.endswith(os.path.join(".claude", "agent-trace", "4f1c2b3a.md")))


if __name__ == "__main__":
    unittest.main()
