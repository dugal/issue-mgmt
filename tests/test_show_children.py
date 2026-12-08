#!/usr/bin/env python3
"""IM-348: `issue show` prints a derived Children block."""

import json
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "tests"))

from test_parent_filter import ParentFilterCase  # noqa: E402


class ShowChildren(ParentFilterCase):

    def setUp(self):
        super().setUp()
        # nested parent: AA-002 is a child of AA-001 and a parent of CC-001
        self.write("CC-001", deps=[("AA-002", "parent-child")])

    def ids(self, rows):
        return [r["id"] for r in rows]

    def test_cross_prefix_children_json(self):
        r = self.cli("show", "AA-001", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        rows = json.loads(r.stdout)["children"]
        self.assertEqual(self.ids(rows),
                         ["AA-002", "AA-003", "AA-004", "BB-001"])
        self.assertEqual(rows[1]["status"], "done")
        self.assertIn("title", rows[0])

    def test_same_set_as_parent_filter(self):
        r = self.cli("show", "AA-001", "--json")
        self.assertEqual(self.ids(json.loads(r.stdout)["children"]),
                         self.list_ids("--parent", "AA-001"))

    def test_no_children_key_present_empty(self):
        r = self.cli("show", "AA-005", "--json")
        self.assertEqual(json.loads(r.stdout)["children"], [])
        r = self.cli("show", "AA-005")
        self.assertNotIn("Children", r.stdout)

    def test_nested_parent(self):
        r = self.cli("show", "AA-002", "--json")
        self.assertEqual(self.ids(json.loads(r.stdout)["children"]),
                         ["CC-001"])
        r = self.cli("show", "AA-001", "--json")
        self.assertNotIn("CC-001", self.ids(json.loads(r.stdout)["children"]))

    def test_human_block(self):
        r = self.cli("show", "AA-001")
        self.assertIn("## Children (derived)", r.stdout)
        self.assertIn("- BB-001 [open]", r.stdout)

    def test_section_and_frontmatter_modes_carry_none(self):
        for argv in (["--section", "Summary"], ["--frontmatter"],
                     ["--no-body"]):
            r = self.cli("show", "AA-001", *argv)
            self.assertNotIn("Children", r.stdout)
            r = self.cli("show", "AA-001", "--json", *argv)
            self.assertNotIn("children", json.loads(r.stdout))

    def test_children_block_precedes_referenced_by(self):
        # IM-348 + IM-354 reconciled: one scan, Children first, same row shape.
        self.write("DD-001", deps=[("AA-002", "related")])
        out = self.cli("show", "AA-002").stdout
        self.assertLess(out.index("## Children (derived)"),
                        out.index("## Referenced by"))
        self.assertIn("- CC-001 [open]", out)
        self.assertRegex(out, r"- related\s+DD-001 \[open\] ")

    def test_batch(self):
        r = self.cli("show", "AA-002", "AA-005", "--json")
        data = json.loads(r.stdout)
        self.assertEqual(self.ids(data[0]["children"]), ["CC-001"])
        self.assertEqual(data[1]["children"], [])


if __name__ == "__main__":
    unittest.main()
