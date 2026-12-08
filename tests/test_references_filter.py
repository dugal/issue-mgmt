#!/usr/bin/env python3
"""IM-354: `--references [KIND:]ID[,...]` and the `issue show` Referenced by
block -- one inbound-edge matcher for every edge kind.

Driven through the real dispatcher against a throwaway store pinned by
ISSUE_STORE_ROOT.

Run:
    python3 -m unittest tests.test_references_filter -v
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "lib"))
sys.path.insert(0, str(REPO_ROOT / "tests"))

import inbound  # noqa: E402
import phaseguard  # noqa: E402
from test_issue_ready import issue_md  # noqa: E402

ISSUE_CLI = REPO_ROOT / "scripts" / "issue"


class ReferencesCase(unittest.TestCase):
    """Edges all pointing at AA-001:

        AA-002  related         (same prefix)
        BB-001  blocks          (cross-prefix), plus related -> AA-002
        BB-002  discovered-from (cross-prefix)
        AA-003  parent-child
        AA-004  related AND blocks (two kinds to one target)
        AA-005  no edges; AA-006 related -> AA-002 only
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="references-test.")
        self.tmp = Path(self._tmp.name)
        self.store = self.tmp / "store"
        self.write("AA-001")
        self.write("AA-002", deps=[("AA-001", "related")])
        self.write("BB-001", deps=[("aa-1", "blocks"), ("AA-002", "related")])
        self.write("BB-002", status="in-progress",
                   deps=[("AA-001", "discovered-from")])
        self.write("AA-003", status="done", deps=[("AA-001", "parent-child")])
        self.write("AA-004", deps=[("AA-001", "related"),
                                   ("AA-001", "blocks")])
        self.write("AA-005")
        self.write("AA-006", deps=[("AA-002", "related")])

    def tearDown(self):
        self._tmp.cleanup()

    def write(self, issue_id, **kwargs):
        pdir = self.store / issue_id.split("-")[0]
        pdir.mkdir(parents=True, exist_ok=True)
        (pdir / f"{issue_id}.md").write_text(issue_md(issue_id, **kwargs),
                                             encoding="utf-8")

    def cli(self, *argv):
        env = dict(os.environ)
        env["ISSUE_STORE_ROOT"] = str(self.store)
        return subprocess.run(
            [sys.executable, str(ISSUE_CLI)] + list(argv),
            capture_output=True, text=True, env=env, cwd=str(self.tmp),
        )

    def list_rows(self, *argv):
        r = self.cli("list", "--json", *argv)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def list_ids(self, *argv):
        return sorted(row["id"] for row in self.list_rows(*argv))


class ReferencesFilter(ReferencesCase):

    def test_bare_id_matches_all_four_kinds_cross_prefix(self):
        self.assertEqual(
            self.list_ids("--references", "AA-001"),
            ["AA-002", "AA-003", "AA-004", "BB-001", "BB-002"])

    def test_kind_restricts_each_kind(self):
        for kind, want in (
                ("related", ["AA-002", "AA-004"]),
                ("blocks", ["AA-004", "BB-001"]),
                ("discovered-from", ["BB-002"]),
                ("parent-child", ["AA-003"])):
            self.assertEqual(
                self.list_ids("--references", "%s:AA-001" % kind), want, kind)

    def test_comma_and_repeat_forms_union(self):
        comma = self.list_ids("--references", "related:AA-001,blocks:AA-002")
        repeat = self.list_ids("--references", "related:AA-001",
                               "--references", "blocks:AA-002")
        self.assertEqual(comma, repeat)
        self.assertEqual(comma, ["AA-002", "AA-004"])

    def test_json_rows_carry_matching_edges(self):
        rows = {r["id"]: r for r in self.list_rows("--references", "AA-001")}
        self.assertEqual(rows["AA-004"]["references"], [
            {"to": "AA-001", "type": "blocks"},
            {"to": "AA-001", "type": "related"}])
        only = {r["id"]: r for r in self.list_rows(
            "--references", "blocks:AA-001")}
        self.assertEqual(only["AA-004"]["references"],
                         [{"to": "AA-001", "type": "blocks"}])

    def test_references_key_present_exactly_when_flag_is(self):
        for row in self.list_rows():
            self.assertNotIn("references", row)
        for row in self.list_rows("--references", "AA-001"):
            self.assertIn("references", row)

    def test_human_rows_name_the_kinds(self):
        r = self.cli("list", "--references", "AA-001")
        self.assertEqual(r.returncode, 0, r.stderr)
        by_id = {l.split("\t")[0]: l.split("\t") for l in r.stdout.splitlines()}
        self.assertEqual(by_id["AA-004"][4], "blocks,related")
        self.assertEqual(by_id["BB-002"][4], "discovered-from")

    def test_search_and_ready_accept_the_flag(self):
        r = self.cli("search", "", "--references", "related:AA-002",
                     "--json", "id,references")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(sorted(x["id"] for x in json.loads(r.stdout)),
                         ["AA-006", "BB-001"])
        r = self.cli("ready", "--references", "AA-001", "--json")
        payload = json.loads(r.stdout)
        got = {x["id"]: x["references"] for x in payload["ready"]}
        # BB-002 is in-progress, AA-003 done, and AA-004 / BB-001 are
        # blocked by their `blocks` edge to the open AA-001.
        self.assertEqual(sorted(got), ["AA-002"])
        self.assertEqual(got["AA-002"], [{"to": "AA-001", "type": "related"}])
        text = self.cli("ready", "--references", "related:AA-001").stdout
        self.assertIn("[related]", text)

    def test_ready_without_flag_has_no_references_key(self):
        payload = json.loads(self.cli("ready", "--json").stdout)
        for row in payload["ready"]:
            self.assertNotIn("references", row)

    def test_scope_errors_exit_two_with_named_reason(self):
        for value, reason in (
                (",", "empty-references-scope"),
                ("bogus:AA-001", "unknown-references-kind"),
                ("not-an-id", "bad-references-id"),
                ("related:ZZ-999", "unknown-references-target"),
                ("AA-099", "unknown-references-target")):
            for verb in (("list",), ("search", ""), ("ready",)):
                r = self.cli(*verb, "--references", value)
                self.assertEqual(r.returncode, 2, (verb, value, r.stderr))
                self.assertIn(reason, r.stderr, (verb, value))

    def test_no_match_exits_one(self):
        r = self.cli("list", "--references", "AA-005")
        self.assertEqual((r.returncode, r.stdout), (1, ""))

    def test_no_edge_written_to_target(self):
        before = (self.store / "AA" / "AA-001.md").read_bytes()
        self.cli("list", "--references", "AA-001")
        self.cli("show", "AA-001")
        self.assertEqual((self.store / "AA" / "AA-001.md").read_bytes(),
                         before)


class ParentIsSameMatcher(ReferencesCase):

    def test_parent_equals_parent_child_references(self):
        self.assertEqual(self.list_ids("--parent", "AA-001"),
                         self.list_ids("--references", "parent-child:AA-001"))
        self.assertEqual(self.list_ids("--parent", "AA-001"), ["AA-003"])

    def test_parent_rows_keep_their_shape(self):
        for row in self.list_rows("--parent", "AA-001"):
            self.assertNotIn("references", row)

    def test_phaseguard_children_route_through_matcher(self):
        class Rec:
            def __init__(self, text, rid):
                self.id = rid
                lines = text.split("---\n")[1]
                self.fm_lines = lines.splitlines(keepends=True)

        class Be:
            def list(self, statuses=None):
                return [Rec(issue_md("AA-007", deps=[("AA-001", "parent-child")]),
                            "AA-007"),
                        Rec(issue_md("AA-008", deps=[("AA-001", "related")]),
                            "AA-008")]
        self.assertEqual(phaseguard.active_children(Be(), "AA-001"),
                         [("AA-007", "open")])


class ShowReferencedBy(ReferencesCase):

    def test_human_block_sorted_kind_then_id(self):
        out = self.cli("show", "AA-001").stdout
        self.assertIn("## Referenced by", out)
        block = out.split("## Referenced by")[1].strip().splitlines()
        self.assertEqual([l.split()[:2] for l in block], [
            ["-", "blocks"], ["-", "blocks"], ["-", "discovered-from"],
            ["-", "related"], ["-", "related"]])
        ids = [l.split()[2] for l in block]
        self.assertEqual(ids, ["AA-004", "BB-001", "BB-002", "AA-002",
                               "AA-004"])
        # parent-child is the Children block's (IM-348), not listed here.
        self.assertNotIn("AA-003", "".join(block))

    def test_block_omitted_when_empty(self):
        self.assertNotIn("Referenced by", self.cli("show", "AA-005").stdout)

    def test_json_always_carries_referenced_by(self):
        shown = json.loads(self.cli("show", "AA-005", "--json").stdout)
        self.assertEqual(shown["referenced_by"], [])
        shown = json.loads(self.cli("show", "AA-001", "--json").stdout)
        self.assertEqual(shown["referenced_by"][0], {
            "id": "AA-004", "type": "blocks", "status": "open",
            "title": "Issue AA-004"})
        self.assertEqual(len(shown["referenced_by"]), 5)

    def test_section_and_frontmatter_carry_neither(self):
        for flags in (("--section", "Summary"), ("--frontmatter",),
                      ("--no-body",)):
            r = self.cli("show", "AA-001", *flags)
            self.assertNotIn("Referenced by", r.stdout, flags)
            r = self.cli("show", "AA-001", "--json", *flags)
            self.assertNotIn("referenced_by", json.loads(r.stdout), flags)

    def test_batch_each_issue_followed_by_its_block(self):
        out = self.cli("show", "AA-002", "AA-005").stdout
        self.assertLess(out.index("=== AA-002 ==="),
                        out.index("## Referenced by"))
        self.assertLess(out.index("## Referenced by"),
                        out.index("=== AA-005 ==="))
        rows = json.loads(self.cli("show", "AA-002", "AA-005", "--json").stdout)
        self.assertEqual([len(r["referenced_by"]) for r in rows], [2, 0])

    def test_dep_list_stays_outgoing_only(self):
        r = self.cli("dep", "list", "AA-001")
        self.assertNotIn("AA-002", r.stdout)


class MatcherUnit(unittest.TestCase):

    def test_parse_operand(self):
        self.assertEqual(inbound.parse_operand("related:AA-1"),
                         ("related", "AA-1"))
        self.assertEqual(inbound.parse_operand("AA-1"), (None, "AA-1"))
        with self.assertRaises(ValueError):
            inbound.parse_operand("nope:AA-1")


if __name__ == "__main__":
    unittest.main()
