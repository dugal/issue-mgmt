"""IM-224: targeted usage errors for common wrong `issue dep` shapes."""
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ISSUE = os.path.join(ROOT, "scripts", "issue")


def run(*argv):
    env = dict(os.environ, ISSUE_STORE_ROOT=tempfile.mkdtemp())
    return subprocess.run([sys.executable, ISSUE, "dep", *argv],
                          capture_output=True, text=True, env=env)


class DepWrongShape(unittest.TestCase):
    def check(self, argv, needle):
        r = run(*argv)
        self.assertEqual(r.returncode, 2)
        self.assertIn("reason=dep-wrong-shape", r.stderr)
        self.assertIn(needle, r.stderr)

    def test_add_flag(self):
        self.check(["--add", "IM-1", "blocks:IM-2"], "issue dep add ID KIND:TARGET")

    def test_list_flag(self):
        self.check(["--list", "IM-1"], "issue dep list ID")

    def test_to_flag(self):
        self.check(["add", "IM-1", "--to", "IM-2"], "issue dep add ID KIND:TARGET")

    def test_id_before_subcommand(self):
        self.check(["IM-1", "add", "blocks:IM-2"], "issue dep add IM-1")

    def test_separate_kind_token(self):
        self.check(["add", "IM-1", "discovered-from", "IM-351"],
                   "use KIND:TARGET, e.g. `issue dep add IM-1 discovered-from:IM-351`")

    def test_separate_kind_in_process(self):
        # Output is a function of the argv given to main(), not sys.argv.
        import importlib.machinery, importlib.util, io, contextlib
        sys.path.insert(0, os.path.join(ROOT, "lib"))
        loader = importlib.machinery.SourceFileLoader("issue_disp", ISSUE)
        spec = importlib.util.spec_from_loader("issue_disp", loader)
        mod = importlib.util.module_from_spec(spec)
        loader.exec_module(mod)
        err = io.StringIO()
        old = sys.argv
        sys.argv = ["issue", "--version"]
        try:
            with contextlib.redirect_stderr(err):
                rc = mod.main(["dep", "add", "IM-1", "blocks", "IM-2"])
        finally:
            sys.argv = old
        self.assertEqual(rc, 2)
        self.assertIn("reason=dep-wrong-shape", err.getvalue())

    def test_unrelated_flag_unchanged(self):
        r = run("--bogus")
        self.assertEqual(r.returncode, 2)
        self.assertIn("reason=bad-arguments", r.stderr)


if __name__ == "__main__":
    unittest.main()
