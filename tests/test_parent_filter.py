#!/usr/bin/env python3
"""IM-329: `--parent ID[,ID...]` -- the whole-phase view.

One filter, spelled identically on `issue ready`, `issue list`, and
`issue search` (the latter two through the shared engine), restricting the
result to issues carrying a parent-child edge to a named issue. Driven
through the real dispatcher against a throwaway store pinned by
ISSUE_STORE_ROOT, so the operator's store is never the target.

Run:
    python3 -m unittest tests.test_parent_filter -v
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

import deps  # noqa: E402
from test_issue_ready import issue_md  # noqa: E402

ISSUE_CLI = REPO_ROOT / "scripts" / "issue"


class ParentFilterCase(unittest.TestCase):
    """A small phase graph:

        AA-001  parent; blocks AA-002 and AA-003
        AA-002  child, open, ready
        AA-003  child, done
        AA-004  child, open, blocked by AA-002 -- a member AA-001 does not block
        BB-001  cross-prefix child of AA-001 AND child of BB-009 (multi-parent),
                its AA-001 edge spelled non-canonically (`aa-1`)
        BB-009  second parent
        AA-005  unrelated open issue
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="parent-filter-test.")
        self.tmp = Path(self._tmp.name)
        self.store = self.tmp / "store"
        self.write("AA-001", deps=[("AA-002", "blocks"), ("AA-003", "blocks")])
        self.write("AA-002", deps=[("AA-001", "parent-child")])
        self.write("AA-003", status="done", deps=[("AA-001", "parent-child")])
        self.write("AA-004", deps=[("AA-002", "blocks"),
                                   ("AA-001", "parent-child")])
        self.write("BB-001", deps=[("aa-1", "parent-child"),
                                   ("BB-009", "parent-child")])
        self.write("BB-009")
        self.write("AA-005")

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

    def list_ids(self, *argv):
        r = self.cli("list", "--json", "id", *argv)
        self.assertEqual(r.returncode, 0, r.stderr)
        return sorted(row["id"] for row in json.loads(r.stdout))

    def ready_payload(self, *argv):
        r = self.cli("ready", "--json", "--filtered", "all", *argv)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)


class ListParent(ParentFilterCase):

    def test_list_parent_returns_every_child_any_status(self):
        self.assertEqual(self.list_ids("--parent", "AA-001"),
                         ["AA-002", "AA-003", "AA-004", "BB-001"])

    def test_list_parent_includes_member_the_parent_does_not_block(self):
        self.assertIn("AA-004", self.list_ids("--parent", "AA-001"))

    def test_list_parent_excludes_the_parent_itself(self):
        self.assertNotIn("AA-001", self.list_ids("--parent", "AA-001"))

    def test_list_parent_multi_parent_child_matches_second_parent(self):
        self.assertEqual(self.list_ids("--parent", "BB-009"), ["BB-001"])

    def test_list_parent_comma_and_repeat_forms_union(self):
        comma = self.list_ids("--parent", "AA-001,BB-009")
        repeat = self.list_ids("--parent", "AA-001", "--parent", "BB-009")
        self.assertEqual(comma, repeat)

    def test_list_parent_composes_with_status(self):
        self.assertEqual(
            self.list_ids("--parent", "AA-001", "--status", "done"),
            ["AA-003"])

    def test_list_parent_lowercase_unpadded_id_resolves(self):
        self.assertEqual(self.list_ids("--parent", "aa-1"),
                         self.list_ids("--parent", "AA-001"))

    def test_list_parent_with_no_children_exits_one(self):
        r = self.cli("list", "--parent", "AA-005")
        self.assertEqual((r.returncode, r.stdout), (1, ""))


class SearchParent(ParentFilterCase):

    def test_search_parent_filters_through_shared_engine(self):
        r = self.cli("search", "", "--parent", "BB-009", "--json", "id")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([row["id"] for row in json.loads(r.stdout)],
                         ["BB-001"])


class ReadyParent(ParentFilterCase):

    def test_ready_parent_restricts_ready_set_to_children(self):
        ids = [e["id"] for e in self.ready_payload("--parent", "AA-001")["ready"]]
        self.assertEqual(sorted(ids), ["AA-002", "BB-001"])

    def test_ready_parent_blocked_child_lands_in_filtered_out(self):
        payload = self.ready_payload("--parent", "AA-001")
        self.assertEqual([f["id"] for f in payload["filtered_out"]],
                         ["AA-004"])

    def test_ready_parent_composes_with_prefix(self):
        ids = [e["id"] for e in
               self.ready_payload("--parent", "AA-001", "--prefix", "BB")["ready"]]
        self.assertEqual(ids, ["BB-001"])

    def test_ready_parent_composes_with_limit(self):
        r = self.cli("ready", "--json", "id", "--parent", "AA-001",
                     "--limit", "1")
        self.assertEqual(len(json.loads(r.stdout)["ready"]), 1)

    def test_ready_parent_composes_with_actor(self):
        claim = ("claim:\n  assignee: alice\n"
                 "  claimed_at: 2026-07-08T00:00:00Z\n"
                 "lease_until: 2099-01-01T00:00:00Z\nclaim_generation: 1")
        self.write("AA-002", deps=[("AA-001", "parent-child")], claim=claim)
        ids = [e["id"] for e in
               self.ready_payload("--parent", "AA-001", "--actor", "bob")["ready"]]
        self.assertEqual(ids, ["BB-001"])

    def test_ready_parent_multi_parent_child_matches_each_parent(self):
        ids = [e["id"] for e in self.ready_payload("--parent", "BB-009")["ready"]]
        self.assertEqual(ids, ["BB-001"])


class ParentScopeRefusals(ParentFilterCase):

    def assert_refused(self, verb_argv, reason):
        r = self.cli(*verb_argv)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("flag=--parent", r.stderr)
        self.assertIn(f"reason={reason}", r.stderr)

    def test_malformed_parent_id_exits_two_on_every_verb(self):
        for argv in (("list",), ("search", ""), ("ready",)):
            with self.subTest(verb=argv[0]):
                self.assert_refused(argv + ("--parent", "nope"),
                                    "bad-parent-id")

    def test_absent_parent_id_exits_two_on_every_verb(self):
        for argv in (("list",), ("search", ""), ("ready",)):
            with self.subTest(verb=argv[0]):
                self.assert_refused(argv + ("--parent", "AA-999"),
                                    "unknown-parent")

    def test_empty_parent_scope_exits_two(self):
        self.assert_refused(("list", "--parent", ","), "empty-parent-scope")


class ReversedParentEdges(unittest.TestCase):
    """IM-337: a family recorded with the parent carrying the edges.

        RR-001  reversed parent: carries parent-child to RR-002, RR-003
        RR-002  open, carries nothing -- a reversed-only child
        RR-003  open, carries nothing -- a reversed-only child
        MM-001  mixed parent: carries parent-child to MM-003 and MM-004
        MM-002  open, carries parent-child to MM-001 (contract direction)
        MM-003  open, carries nothing (reversed-only)
        MM-004  open, carries parent-child to MM-001 too (mutual: matched)
        NN-001  normal parent, carries no parent-child edge
        NN-002  open, carries parent-child to NN-001
        NN-003  nested: child of NN-001 AND carries its own child NN-004
        NN-004  open, carries parent-child to NN-003

    The --parent result stays the contract's answer; the reversed edges
    are named on stderr, identically on list / search / ready, with --json
    stdout unchanged in shape.
    """

    VERBS = (("list", "--json", "id"),
             ("search", "", "--json", "id"),
             ("ready", "--json", "id"))

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="parent-reversed-test.")
        self.tmp = Path(self._tmp.name)
        self.store = self.tmp / "store"
        self.write("RR-001", deps=[("RR-002", "parent-child"),
                                   ("RR-003", "parent-child")])
        self.write("RR-002")
        self.write("RR-003")
        self.write("MM-001", deps=[("MM-003", "parent-child"),
                                   ("MM-004", "parent-child")])
        self.write("MM-002", deps=[("MM-001", "parent-child")])
        self.write("MM-003")
        self.write("MM-004", deps=[("MM-001", "parent-child")])
        self.write("NN-001")
        self.write("NN-002", deps=[("NN-001", "parent-child")])
        self.write("NN-003", deps=[("NN-001", "parent-child")])
        self.write("NN-004", deps=[("NN-003", "parent-child")])

    def tearDown(self):
        self._tmp.cleanup()

    write = ParentFilterCase.write
    cli = ParentFilterCase.cli

    def ids(self, verb_argv, r):
        payload = json.loads(r.stdout)
        rows = payload["ready"] if verb_argv[0] == "ready" else payload
        return sorted(row["id"] for row in rows)

    def notes(self, stderr):
        return [ln for ln in stderr.splitlines() if ": note: --parent " in ln]

    def test_reversed_family_names_edges_and_fix_on_every_verb(self):
        for argv in self.VERBS:
            with self.subTest(verb=argv[0]):
                r = self.cli(*argv, "--parent", "RR-001")
                # Result is the contract's answer: nobody carries an edge
                # to RR-001, so the set is empty -- but not silently.
                self.assertEqual(r.returncode, 1, r.stderr)
                notes = self.notes(r.stderr)
                self.assertEqual(len(notes), 1, r.stderr)
                self.assertTrue(notes[0].startswith(
                    "issue %s: note: --parent RR-001:" % argv[0]), notes[0])
                self.assertIn("RR-002, RR-003", notes[0])
                self.assertIn("issue dep remove RR-001 parent-child:RR-002",
                              notes[0])
                self.assertIn("issue dep add RR-002 parent-child:RR-001",
                              notes[0])

    def test_reversed_family_json_stdout_shape_unchanged(self):
        r = self.cli("list", "--json", "id", "--parent", "RR-001")
        self.assertEqual(json.loads(r.stdout), [])
        noted = json.loads(
            self.cli("ready", "--json", "id", "--parent", "RR-001").stdout)
        silent = json.loads(
            self.cli("ready", "--json", "id", "--parent", "NN-001").stdout)
        self.assertEqual(sorted(noted), sorted(silent))
        self.assertEqual(noted["ready"], [])

    def test_mixed_family_lists_contract_children_and_notes_reversed_only(self):
        for argv in self.VERBS:
            with self.subTest(verb=argv[0]):
                r = self.cli(*argv, "--parent", "MM-001")
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(self.ids(argv, r), ["MM-002", "MM-004"])
                notes = self.notes(r.stderr)
                self.assertEqual(len(notes), 1, r.stderr)
                self.assertIn("edge(s) to MM-003;", notes[0])
                # MM-004 carries the edge back, so it is matched: not named.
                self.assertNotIn("MM-004", notes[0])

    def test_normal_family_is_silent(self):
        for argv in self.VERBS:
            with self.subTest(verb=argv[0]):
                r = self.cli(*argv, "--parent", "NN-001")
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(self.ids(argv, r), ["NN-002", "NN-003"])
                self.assertEqual(self.notes(r.stderr), [])

    def test_nested_parent_names_its_own_parent_without_changing_result(self):
        # NN-003's edge to NN-001 is legitimate nesting; the tool cannot
        # tell it from a reversed child, so it is named, and the result is
        # still exactly NN-003's contract children.
        r = self.cli("list", "--json", "id", "--parent", "NN-003")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.ids(("list",), r), ["NN-004"])
        notes = self.notes(r.stderr)
        self.assertEqual(len(notes), 1, r.stderr)
        self.assertIn("edge(s) to NN-001;", notes[0])

    def test_one_note_per_named_parent(self):
        r = self.cli("list", "--json", "id", "--parent", "RR-001,MM-001,NN-001")
        self.assertEqual(r.returncode, 0, r.stderr)
        notes = self.notes(r.stderr)
        self.assertEqual(len(notes), 2, r.stderr)
        self.assertIn("--parent MM-001:", notes[0])
        self.assertIn("--parent RR-001:", notes[1])


class EdgeTargets(unittest.TestCase):

    def test_edge_targets_canonicalizes_and_filters_by_kind(self):
        fm = ["id: X-001", "depends_on:",
              "  - to: aa-1", "    type: parent-child",
              "  - to: BB-002", "    type: blocks",
              "  - to: CC-003", "    type: parent-child"]
        self.assertEqual(deps.edge_targets(fm, "parent-child"),
                         {"AA-001", "CC-003"})

    def test_edge_targets_without_depends_on_is_empty(self):
        self.assertEqual(deps.edge_targets(["id: X-001"], "parent-child"),
                         set())


if __name__ == "__main__":
    unittest.main()
