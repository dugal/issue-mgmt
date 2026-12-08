#!/usr/bin/env python3
"""`issue <ID>` dispatches to `issue show <ID>` (IM-225)."""

import importlib.util
import io
import unittest
from contextlib import redirect_stderr, redirect_stdout
from importlib.machinery import SourceFileLoader
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent


def _load():
    path = REPO_ROOT / "scripts" / "issue"
    loader = SourceFileLoader("issue_dispatcher_bare", str(path))
    spec = importlib.util.spec_from_loader("issue_dispatcher_bare", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


issue_cli = _load()


class BareIdDispatch(unittest.TestCase):
    def _parsed(self, argv):
        groups = issue_cli.cli.discover()
        seen = {}
        real = issue_cli.build_parser(groups)[0]

        class P:
            def parse_args(self, a):
                seen["argv"] = list(a)
                return real.parse_args(a)

        with mock.patch.object(
            issue_cli, "build_parser", lambda g: (P(), None, None)
        ), redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            try:
                issue_cli.main(argv)
            except SystemExit:
                pass
        return seen["argv"]

    def test_bare_id_routes_to_show(self):
        self.assertEqual(self._parsed(["IM-042"]), ["show", "IM-042"])

    def test_lowercase_id_and_flags(self):
        self.assertEqual(
            self._parsed(["im-042", "--frontmatter"]),
            ["show", "im-042", "--frontmatter"],
        )

    def test_verbs_untouched(self):
        self.assertEqual(
            self._parsed(["show", "IM-042"]), ["show", "IM-042"])


if __name__ == "__main__":
    unittest.main()
