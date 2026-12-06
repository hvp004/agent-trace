"""The session title (your /rename title, else Claude Code's generated one) shown in brackets after the id."""
import json
import re
import unittest
from datetime import datetime, timezone

from helpers import Log, Sandbox
import md_report as md
import otlp
import tracer
import waterfall_html as wf

SID = "084b8995-2560-4784-bdac-b909065fb9c3"


def ai_title(text):
    return {"type": "ai-title", "aiTitle": text, "sessionId": SID}


def custom_title(text):
    return {"type": "custom-title", "customTitle": text, "sessionId": SID}


class TitleTestCase(unittest.TestCase):
    def setUp(self):
        self.box = Sandbox()

    def tearDown(self):
        self.box.close()

    def trace(self, *title_recs):
        log = Log()
        log.prompt(0, "go")
        for r in title_recs:
            log.raw(r)
        log.request(1, [2])
        log.write(self.box.session_path(SID))
        return tracer.build_trace(self.box.session_path(SID))


class SessionTitle(TitleTestCase):
    def test_generated_title(self):
        root, _ = self.trace(ai_title("Fix the login bug"))
        self.assertEqual(root.title, "Fix the login bug")

    def test_your_title_wins_over_the_generated_one(self):
        root, _ = self.trace(custom_title("auth work"), ai_title("Fix the login bug"))
        self.assertEqual(root.title, "auth work")

    def test_latest_of_each_kind_wins(self):
        root, _ = self.trace(ai_title("old"), ai_title("new"))
        self.assertEqual(root.title, "new")

    def test_no_title_records(self):
        root, _ = self.trace()
        self.assertIsNone(root.title)
        self.assertNotIn("title", root.to_dict())

    def test_blank_and_non_string_titles_are_ignored(self):
        root, _ = self.trace(custom_title("   "), {"type": "ai-title", "aiTitle": 5}, ai_title("Real one"))
        self.assertEqual(root.title, "Real one")

    def test_one_line_and_trimmed(self):
        root, _ = self.trace(ai_title("a\nb   c " + "x" * 200))
        self.assertTrue(root.title.startswith("a b c x"))
        self.assertEqual(len(root.title), tracer.TITLE_MAX)
        self.assertTrue(root.title.endswith("…"))


class Outputs(TitleTestCase):
    def test_terminal_header_has_the_id_then_the_title_in_brackets(self):
        root, _ = self.trace(ai_title("Fix the login bug"))
        self.assertTrue(tracer.session_header(root).startswith("Session 084b8995 (Fix the login bug) · "))

    def test_header_without_a_title_is_unchanged(self):
        root, _ = self.trace()
        self.assertTrue(tracer.session_header(root).startswith("Session 084b8995 · "))

    def test_json_output_carries_the_title(self):
        root, _ = self.trace(ai_title("Fix the login bug"))
        self.assertEqual(root.to_dict()["title"], "Fix the login bug")

    def test_html_tab_title_and_header_data(self):
        root, stats = self.trace(ai_title('<b>"x" & y</b>'))
        page = wf.render_html(wf.build_data(root, stats, {}))
        tab = re.search(r"<title>(.*?)</title>", page).group(1)
        self.assertEqual(tab, "agent-trace 084b8995 (&lt;b&gt;&quot;x&quot; &amp; y&lt;/b&gt;)")
        data = json.loads(re.search(r'<script id="data" type="application/json">(.*?)</script>', page, re.S).group(1))
        self.assertEqual(data["session"]["title"], '<b>"x" & y</b>')
        self.assertIn('id="stitle"', page)
        self.assertNotIn("<b>", page.split("<script")[0])  # never written into the markup unescaped

    def test_html_without_a_title(self):
        root, stats = self.trace()
        page = wf.render_html(wf.build_data(root, stats, {}))
        self.assertIn("<title>agent-trace 084b8995</title>", page)

    def test_markdown_heading(self):
        root, stats = self.trace(ai_title("Fix the | login bug"))
        text = md.render_md(root, stats, {}, now=datetime(2026, 12, 6, tzinfo=timezone.utc))
        first = text.splitlines()[0]
        self.assertTrue(first.startswith("# agent-trace · session 084b8995 (Fix the "))
        self.assertIn("\\|", first)

    def test_otlp_export_leaves_the_title_out(self):
        root, _ = self.trace(ai_title("Fix the login bug"))
        self.assertNotIn("Fix the login bug", json.dumps(otlp.build_request(root, {})))


if __name__ == "__main__":
    unittest.main()
