"""The HTML rollup page: a sessions table linking to each session's waterfall, plus the rollup tables."""
import io
import json
import os
import re
import unittest
from contextlib import redirect_stderr, redirect_stdout

from helpers import Log, Sandbox
import rollup
import rollup_html


def embedded(page):
    m = re.search(r'<script id="data" type="application/json">(.*?)</script>', page, re.S)
    return json.loads(m.group(1))


def session_log(start, title=None, tool_error=False):
    log = Log()
    log.prompt(start, "go")
    if title:
        log.raw({"type": "ai-title", "aiTitle": title})
    log.request(start + 1, [start + 2], tools=[("t%d" % start, "Bash", {"command": "ls"})])
    log.result(start + 3, "t%d" % start, is_error=tool_error)
    log.request(start + 4, [start + 5])
    return log


class RollupPage(unittest.TestCase):
    def setUp(self):
        self.box = Sandbox()
        self.out = os.path.join(self.box.root, "out", "rollup.html")
        session_log(0, "Older session").write(self.box.session_path("aaaaaaaa-1111"))
        session_log(600, "Newer </script> <b>session</b>", tool_error=True).write(self.box.session_path("bbbbbbbb-2222"))
        session_log(1200).write(self.box.session_path("cccccccc-3333"))

    def tearDown(self):
        self.box.close()

    def run_rollup(self, *extra):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = rollup.main(["--root", self.box.root, "--all-projects", "--days", "0", "--html", self.out] + list(extra))
        self.assertEqual(rc, 0)
        return out.getvalue(), err.getvalue()

    def page(self):
        with open(self.out, encoding="utf-8") as f:
            return f.read()

    def test_writes_the_page_and_one_waterfall_per_session(self):
        text, _ = self.run_rollup()
        self.assertIn("HTML rollup: %s (+ 3 session waterfalls next to it)" % os.path.abspath(self.out), text)
        folder = os.path.dirname(self.out)
        for sid in ("aaaaaaaa", "bbbbbbbb", "cccccccc"):
            self.assertTrue(os.path.isfile(os.path.join(folder, sid + ".html")), sid)

    def test_sessions_newest_first_with_titles_links_and_numbers(self):
        self.run_rollup()
        d = embedded(self.page())
        self.assertEqual([s["id"][:8] for s in d["sessions"]], ["cccccccc", "bbbbbbbb", "aaaaaaaa"])
        by = {s["id"][:8]: s for s in d["sessions"]}
        self.assertEqual(by["aaaaaaaa"]["title"], "Older session")
        self.assertIsNone(by["cccccccc"]["title"])
        self.assertEqual(by["aaaaaaaa"]["page"], "aaaaaaaa.html")  # relative, so the folder can move
        self.assertEqual(by["bbbbbbbb"]["tool_errors"], 1)
        self.assertEqual((by["aaaaaaaa"]["turns"], by["aaaaaaaa"]["requests"], by["aaaaaaaa"]["tools"]), (1, 2, 1))
        self.assertEqual(by["aaaaaaaa"]["project"], "C--work-demo")
        self.assertTrue(d["all_projects"])
        self.assertEqual(d["total"]["sessions"], 3)
        self.assertEqual(d["total"]["requests"], 6)

    def test_rollup_tables_match_the_text_rollup(self):
        self.run_rollup()
        d = embedded(self.page())
        dims = [t["dim"] for t in d["tables"]]
        self.assertIn("model", dims)
        self.assertIn("tool", dims)
        bash = [r for t in d["tables"] if t["dim"] == "tool" for r in t["rows"] if r["key"] == "Bash"][0]
        self.assertEqual((bash["calls"], bash["errors"]), (3, 1))
        self.assertTrue(d["headline"].startswith("No requests were attributed to a skill"))

    def test_titles_cannot_break_out_of_the_data_block(self):
        self.run_rollup()
        page = self.page()
        self.assertEqual(page.count("</script>"), 2)  # the data block and the code, nothing from a title
        self.assertIn("Newer </script> <b>session</b>", [s["title"] for s in embedded(page)["sessions"]])
        self.assertNotIn("<b>session</b>", page.split('<script id="data"')[0])

    def test_no_waterfalls(self):
        text, _ = self.run_rollup("--no-waterfalls")
        self.assertTrue(text.rstrip().endswith("rollup.html"))
        self.assertEqual(sorted(os.listdir(os.path.dirname(self.out))), ["rollup.html"])
        self.assertTrue(all(s["page"] is None for s in embedded(self.page())["sessions"]))

    def test_json_output_stays_parseable(self):
        text, err = self.run_rollup("--format", "json")
        self.assertEqual(json.loads(text)["sessions"], 3)
        self.assertIn("HTML rollup:", err)

    def test_dark_by_default_with_a_theme_toggle(self):
        self.run_rollup()
        page = self.page()
        self.assertIn('<html lang="en" data-theme="dark">', page)
        self.assertIn('id="theme"', page)
        self.assertNotRegex(page, r'(src|href)="https?://')  # nothing loaded from the network

    def test_default_path(self):
        self.assertTrue(rollup_html.default_path().endswith(os.path.join(".claude", "agent-trace", "rollup.html")))


if __name__ == "__main__":
    unittest.main()
