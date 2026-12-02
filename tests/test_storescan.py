#!/usr/bin/env python3
"""Unit tests for lib/storescan.py -- the one whole-store enumerator.

IM-301 merged four hand-rolled walks into one module; IM-308 gave them
one definition of the issue set. These tests pin that definition against
ONE store laid out with every non-issue shape the old walks disagreed on.

Run:
    python3 -m unittest tests.test_storescan -v
"""

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "lib"))

import storescan  # noqa: E402


def _touch(path, text="x"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


class DecoyStore(unittest.TestCase):
    """A store holding real issues plus every non-issue shape."""

    def setUp(self):
        self.store = Path(tempfile.mkdtemp(prefix="im-storescan-"))
        for rel in [
            "IM/IM-001.md", "IM/IM-002.md", "IM/IM-0010.md", "RM/RM-001.md",
            "IM/INDEX.md",              # per-prefix index
            "IM/ISSUE-TEMPLATE.md",     # per-prefix template override
            "IM/IM-TEMPLATE.md",        # a *-TEMPLATE stem
            "IM/notes.md",              # stray markdown
            "IM/RM-009.md",             # an id filed under the wrong dir
            "lowercase/IM-050.md",      # id-named file in a non-prefix dir
            "INDEX.md",                 # root index (not in a subdir)
        ]:
            _touch(self.store / rel)

    def tearDown(self):
        shutil.rmtree(self.store, ignore_errors=True)

    def walk(self, *args, **kw):
        return [str(p.relative_to(self.store))
                for p in storescan.iter_issue_files(self.store, *args, **kw)]


class IssueSetTests(DecoyStore):
    def test_only_id_named_files_in_their_own_prefix_dir(self):
        # Sorted; no index, template, stray file, misfiled id, or
        # non-prefix directory.
        self.assertEqual(
            self.walk(),
            ["IM/IM-001.md", "IM/IM-0010.md", "IM/IM-002.md",
             "RM/RM-001.md"],
        )

    def test_prefix_scope(self):
        self.assertEqual(self.walk({"RM"}), ["RM/RM-001.md"])

    def test_dir_files_with_owner_matches_the_walk(self):
        got = [p.name for p in storescan.dir_files(self.store / "IM", "IM")]
        self.assertEqual(got, ["IM-001.md", "IM-0010.md", "IM-002.md"])

    def test_prefix_dirs(self):
        self.assertEqual(
            [d.name for d in storescan.prefix_dirs(self.store)], ["IM", "RM"])
        self.assertEqual(
            [d.name for d in storescan.prefix_dirs(self.store, {"RM"})],
            ["RM"])

    def test_is_issue_file(self):
        self.assertTrue(storescan.is_issue_file(Path("IM/IM-001.md")))
        self.assertTrue(storescan.is_issue_file(Path("IM/IM-001.md"), "IM"))
        self.assertFalse(storescan.is_issue_file(Path("IM/RM-009.md"), "IM"))
        self.assertFalse(storescan.is_issue_file(Path("IM/IM-TEMPLATE.md")))
        self.assertFalse(storescan.is_issue_file(Path("IM/INDEX.md")))
        self.assertFalse(storescan.is_issue_file(Path("IM/notes.md")))


class MissingRootTests(unittest.TestCase):
    def test_missing_store_yields_nothing(self):
        gone = Path(tempfile.gettempdir()) / "im-storescan-does-not-exist"
        self.assertEqual(list(storescan.iter_issue_files(gone)), [])

    def test_prefix_dirs_raises_on_missing_store(self):
        # Callers that must tolerate a missing store check it first (the
        # reaper wraps the scan in OSError).
        gone = Path(tempfile.gettempdir()) / "im-storescan-does-not-exist"
        with self.assertRaises(OSError):
            storescan.prefix_dirs(gone)


class LegacyModeTests(unittest.TestCase):
    def setUp(self):
        self.anchor = Path(tempfile.mkdtemp(prefix="im-storescan-legacy-"))
        for name in ["IM-001.md", "DOUG-001.md", "INDEX.md",
                     "ISSUE-TEMPLATE.md", "IM-TEMPLATE.md", "notes.md"]:
            _touch(self.anchor / name)

    def tearDown(self):
        shutil.rmtree(self.anchor, ignore_errors=True)

    def test_legacy_walk_takes_any_id_shaped_stem(self):
        got = [p.name for p in storescan.iter_issue_files(
            None, anchor=self.anchor)]
        self.assertEqual(got, ["DOUG-001.md", "IM-001.md"])

    def test_legacy_prefix_filter(self):
        got = [p.name for p in storescan.iter_issue_files(
            None, {"IM"}, anchor=self.anchor)]
        self.assertEqual(got, ["IM-001.md"])

    def test_legacy_dir_files(self):
        got = [p.name for p in storescan.dir_files(self.anchor)]
        self.assertEqual(got, ["DOUG-001.md", "IM-001.md"])

    def test_missing_anchor_yields_nothing(self):
        self.assertEqual(list(storescan.iter_issue_files(
            None, anchor=self.anchor / "nope")), [])

    def test_stem_prefix(self):
        self.assertEqual(storescan.stem_prefix("IM-001"), "IM")
        self.assertEqual(storescan.stem_prefix("IM-TEMPLATE"), "IM")
        self.assertEqual(storescan.stem_prefix("notes"), "notes")


if __name__ == "__main__":
    unittest.main()
