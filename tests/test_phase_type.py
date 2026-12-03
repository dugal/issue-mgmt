#!/usr/bin/env python3
"""IM-331: `phase` is an accepted issue type on create, edit, and validate,
and the allowed-types list lives in one place.

Driven through the real dispatcher in a subprocess against a throwaway
store (the IM-316 harness: ISSUE_STORE_ROOT dropped, --store passed), so
the operator's store is never the target.

Run:
    python3 -m unittest tests.test_phase_type -v
"""

import json
import re
import subprocess
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "lib"))
sys.path.insert(0, str(REPO_ROOT / "tests"))

import validate  # noqa: E402
from cli import create  # noqa: E402
from test_create_section_file import ISSUE, _StoreCase  # noqa: E402


class TypeListHasOneHome(unittest.TestCase):

    def test_phase_is_an_allowed_type(self):
        self.assertIn("phase", validate.ALLOWED_TYPES)

    def test_create_uses_the_validate_list(self):
        self.assertIs(create.VALID_TYPES, validate.ALLOWED_TYPES)

    def test_no_handler_spells_its_own_type_tuple(self):
        # A literal tuple naming the types anywhere under lib/ other than
        # validate.py is a second copy that can drift.
        pat = re.compile(r'\(\s*"bug",\s*"feature",\s*"chore"')
        hits = [str(p.relative_to(REPO_ROOT))
                for p in (REPO_ROOT / "lib").rglob("*.py")
                if p.name != "validate.py" and pat.search(p.read_text())]
        self.assertEqual(hits, [])


class PhaseTypeEndToEnd(_StoreCase):

    def fm(self, issue_id="ZZ-001"):
        return self.store.joinpath("ZZ", f"{issue_id}.md").read_text()

    def test_create_accepts_phase(self):
        r = self.cli("create", "Phase: probe", "phase", "medium",
                     "--repo", "proj")
        self.assertEqual(r.returncode, 0, r.stderr.decode())
        self.assertIn("\ntype: phase\n", self.fm())

    def test_create_still_refuses_unknown_type(self):
        r = self.cli("create", "probe", "epic", "medium", "--repo", "proj")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("phase", r.stderr.decode(),
                      "the refusal should list the allowed types")

    def test_edit_retypes_to_phase(self):
        r = self.create()
        self.assertEqual(r.returncode, 0, r.stderr.decode())
        r = self.cli("edit", "ZZ-001", "--set", "type=phase")
        self.assertEqual(r.returncode, 0, r.stderr.decode())
        self.assertIn("\ntype: phase\n", self.fm())

    def test_validate_accepts_phase_issue(self):
        self.cli("create", "Phase: probe", "phase", "medium",
                 "--repo", "proj")
        # admin validate lints named files and takes no --store.
        r = subprocess.run(
            [sys.executable, str(ISSUE), "admin", "validate",
             str(self.store / "ZZ" / "ZZ-001.md")],
            cwd=str(self.cwd), env=self.env, capture_output=True)
        self.assertEqual(r.returncode, 0,
                         r.stdout.decode() + r.stderr.decode())

    def test_list_filters_on_phase(self):
        self.cli("create", "Phase: probe", "phase", "medium",
                 "--repo", "proj")
        self.create()
        r = self.cli("list", "--prefix", "ZZ", "--type", "phase", "--json")
        self.assertEqual(r.returncode, 0, r.stderr.decode())
        ids = [row["id"] for row in _rows(r.stdout)]
        self.assertEqual(ids, ["ZZ-001"])

    def test_ready_json_carries_phase_type(self):
        self.cli("create", "Phase: probe", "phase", "medium",
                 "--repo", "proj")
        r = self.cli("ready", "--prefix", "ZZ", "--json")
        self.assertEqual(r.returncode, 0, r.stderr.decode())
        rows = _rows(r.stdout)
        self.assertEqual([row.get("type") for row in rows], ["phase"])


def _rows(stdout):
    data = json.loads(stdout)
    if isinstance(data, dict):
        for key in ("issues", "results", "ready", "items"):
            if key in data:
                return data[key]
    return data


if __name__ == "__main__":
    unittest.main()
