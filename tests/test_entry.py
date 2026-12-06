"""How the slash commands launch the scripts: the Python-version guard, --exit-zero, and the missing-Python help."""
import ast
import os
import re
import subprocess
import sys
import tempfile
import unittest

from helpers import HERE

PLUGIN = os.path.join(HERE, "..", "plugins", "agent-trace")
SCRIPTS = os.path.join(PLUGIN, "scripts")
ENTRY = {"trace.md": "tracer.py", "rollup.md": "rollup.py", "eval-trace.md": "evaltrace.py"}


def read(*parts):
    with open(os.path.join(*parts), encoding="utf-8") as f:
        return f.read()


class Guard(unittest.TestCase):
    def test_every_script_parses_on_old_python_3(self):
        # so an old Python reaches the version guard instead of failing on newer syntax
        for name in os.listdir(SCRIPTS):
            if name.endswith(".py"):
                ast.parse(read(SCRIPTS, name), feature_version=(3, 4))

    def test_guard_comes_before_other_imports(self):
        for script in ENTRY.values():
            body = ast.parse(read(SCRIPTS, script)).body
            self.assertIsInstance(body[0], ast.Expr)  # docstring
            self.assertEqual(ast.dump(body[1]), ast.dump(ast.parse("import sys").body[0]), script)
            self.assertIsInstance(body[2], ast.If, script)
            self.assertIn("version_info", ast.dump(body[2].test), script)


class ExitZero(unittest.TestCase):
    def run_script(self, *args):
        with tempfile.TemporaryDirectory() as root:
            p = subprocess.run([sys.executable, os.path.join(SCRIPTS, "tracer.py"), "--root", root] + list(args),
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
        return p.returncode, p.stdout + p.stderr

    def test_handled_errors_exit_zero_only_with_the_flag(self):
        code, out = self.run_script("--session", "zzz")
        self.assertEqual(code, 1)
        code, out = self.run_script("--session", "zzz", "--exit-zero")
        self.assertEqual(code, 0)
        self.assertEqual(out.count("no session log found"), 1)

    def test_bad_arguments_exit_zero_with_the_flag(self):
        code, out = self.run_script("--bogus", "--exit-zero")
        self.assertEqual(code, 0)
        self.assertIn("unrecognized arguments: --bogus", out)

    def test_flag_is_hidden_from_help(self):
        code, out = self.run_script("--help")
        self.assertEqual(code, 0)
        self.assertNotIn("--exit-zero", out)


class Commands(unittest.TestCase):
    def test_both_launchers_pass_exit_zero_and_python_help_is_there(self):
        for cmd, script in ENTRY.items():
            text = read(PLUGIN, "commands", cmd)
            line = [l for l in text.splitlines() if l.startswith("!`")][0]
            self.assertEqual(len(re.findall(r'scripts/%s" --exit-zero \$ARGUMENTS' % re.escape(script), line)), 2, cmd)
            self.assertIn("## If Python is missing", text, cmd)
            self.assertIn("Do not install anything yourself.", text, cmd)


if __name__ == "__main__":
    unittest.main()
