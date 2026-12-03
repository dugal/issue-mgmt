#!/usr/bin/env python3
"""IM-338: the two closed-phase membership guards.

1. A parent-child edge whose target is a done/cancelled issue of type
   `phase` is refused on `issue dep add` and `issue edit --add-dep`
   (exit 1, reason=closed-phase) unless the child is itself closed.
2. Closing (done or cancelled) an issue of type `phase` that has active
   parent-child children is refused on `issue transition`, `issue complete`,
   and `issue cancel` (exit 1, reason=open-children) unless
   `--allow-open-children` is passed.

Driven through the real dispatcher against a throwaway git store pinned by
ISSUE_STORE_ROOT, so the operator's store is never the target.

Run:
    python3 -m unittest tests.test_phase_guards -v
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
ISSUE_CLI = REPO_ROOT / "scripts" / "issue"


def issue_md(issue_id, itype, status, parents=()):
    lines = [
        "---",
        f"id: {issue_id}",
        f'title: "Issue {issue_id}"',
        f"type: {itype}",
        f"status: {status}",
        "priority: medium",
        "created: 2026-12-01",
        "updated: 2026-12-01",
    ]
    if parents:
        lines.append("depends_on:")
        for to in parents:
            lines += [f"  - to: {to}", "    type: parent-child"]
    lines += ["---", "", "## Summary", "", f"Body of {issue_id}."]
    return "\n".join(lines) + "\n"


class PhaseGuardCase(unittest.TestCase):
    """Fixture:

        AA-001  phase, done            (closed phase)
        AA-002  phase, cancelled       (closed phase)
        AA-003  phase, in-progress     children: AA-004 (open), BB-001
                                       (blocked, cross-prefix), AA-005 (done)
        AA-006  phase, in-progress     children: AA-005 (done) only
        AA-007  chore, done            (a closed non-phase parent)
        AA-008  chore, open            (a would-be member)
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="phase-guard-test.")
        self.tmp = Path(self._tmp.name)
        self.store = self.tmp / "store"
        self.write("AA-001", "phase", "done")
        self.write("AA-002", "phase", "cancelled")
        self.write("AA-003", "phase", "in-progress")
        self.write("AA-004", "chore", "open", ["AA-003"])
        self.write("BB-001", "bug", "blocked", ["aa-3"])
        self.write("AA-005", "chore", "done", ["AA-003", "AA-006"])
        self.write("AA-006", "phase", "in-progress")
        self.write("AA-007", "chore", "done")
        self.write("AA-008", "chore", "open")
        for argv in (["init", "-q"], ["add", "-A"],
                     ["-c", "user.name=t", "-c", "user.email=t@t",
                      "commit", "-qm", "init"]):
            subprocess.run(["git", *argv], cwd=self.store, check=True)

    def tearDown(self):
        self._tmp.cleanup()

    def write(self, issue_id, itype, status, parents=()):
        pdir = self.store / issue_id.split("-")[0]
        pdir.mkdir(parents=True, exist_ok=True)
        (pdir / f"{issue_id}.md").write_text(
            issue_md(issue_id, itype, status, parents), encoding="utf-8")

    def read(self, issue_id):
        return (self.store / issue_id.split("-")[0] /
                f"{issue_id}.md").read_text(encoding="utf-8")

    def cli(self, *argv):
        env = dict(os.environ)
        env["ISSUE_STORE_ROOT"] = str(self.store)
        env.setdefault("GIT_AUTHOR_NAME", "t")
        env.setdefault("GIT_AUTHOR_EMAIL", "t@t")
        env.setdefault("GIT_COMMITTER_NAME", "t")
        env.setdefault("GIT_COMMITTER_EMAIL", "t@t")
        return subprocess.run(
            [sys.executable, str(ISSUE_CLI)] + list(argv),
            capture_output=True, text=True, env=env, cwd=str(self.tmp),
        )

    def error_json(self, result):
        line = [ln for ln in result.stderr.splitlines()
                if ln.startswith("{")][-1]
        return json.loads(line)


class JoinClosedPhaseTests(PhaseGuardCase):

    def test_dep_add_to_done_phase_refused(self):
        before = self.read("AA-008")
        r = self.cli("dep", "add", "AA-008", "parent-child:AA-001", "--json")
        self.assertEqual(r.returncode, 1, r.stderr)
        err = self.error_json(r)
        self.assertEqual(err["reason"], "closed-phase")
        self.assertEqual(err["phase"], "AA-001")
        self.assertEqual(err["phase_status"], "done")
        self.assertEqual(self.read("AA-008"), before)

    def test_edit_add_dep_to_cancelled_phase_refused(self):
        r = self.cli("edit", "AA-008", "--add-dep", "parent-child:AA-002",
                     "--json")
        self.assertEqual(r.returncode, 1, r.stderr)
        err = self.error_json(r)
        self.assertEqual(err["reason"], "closed-phase")
        self.assertEqual(err["phase_status"], "cancelled")
        self.assertNotIn("AA-002", self.read("AA-008"))

    def test_cross_prefix_child_join_refused(self):
        r = self.cli("dep", "add", "BB-001", "parent-child:AA-001")
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("reason=closed-phase", r.stderr)
        self.assertIn("phase=AA-001", r.stderr)

    def test_join_open_phase_allowed(self):
        r = self.cli("dep", "add", "AA-008", "parent-child:AA-003")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_closed_child_may_join_closed_phase(self):
        r = self.cli("dep", "add", "AA-005", "parent-child:AA-001")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_closed_non_phase_parent_not_guarded(self):
        r = self.cli("dep", "add", "AA-008", "parent-child:AA-007")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_other_kinds_to_closed_phase_not_guarded(self):
        r = self.cli("dep", "add", "AA-008", "related:AA-001")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_readd_of_existing_edge_is_noop_not_refusal(self):
        # An edge carried from before the phase closed is not re-checked.
        self.write("AA-009", "chore", "open", ["AA-001"])
        r = self.cli("dep", "add", "AA-009", "parent-child:AA-001")
        self.assertEqual(r.returncode, 0, r.stderr)


class ClosePhaseWithOpenChildrenTests(PhaseGuardCase):

    def test_complete_refused_listing_children_across_prefixes(self):
        before = self.read("AA-003")
        r = self.cli("complete", "AA-003", "--json")
        self.assertEqual(r.returncode, 1, r.stderr)
        err = self.error_json(r)
        self.assertEqual(err["reason"], "open-children")
        self.assertEqual(err["id"], "AA-003")
        self.assertEqual(err["children"], "AA-004:open,BB-001:blocked")
        self.assertEqual(self.read("AA-003"), before)

    def test_cancel_refused(self):
        r = self.cli("cancel", "AA-003")
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("reason=open-children", r.stderr)
        self.assertIn("target=cancelled", r.stderr)

    def test_transition_done_refused(self):
        r = self.cli("transition", "AA-003", "done")
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("reason=open-children", r.stderr)

    def test_complete_with_override_closes_and_records_children(self):
        r = self.cli("complete", "AA-003", "--allow-open-children")
        self.assertEqual(r.returncode, 0, r.stderr)
        text = self.read("AA-003")
        self.assertIn("status: done", text)
        self.assertIn("with active children (--allow-open-children): "
                      "AA-004 (open), BB-001 (blocked)", text)

    def test_cancel_with_override_succeeds(self):
        r = self.cli("cancel", "AA-003", "--allow-open-children")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("status: cancelled", self.read("AA-003"))

    def test_phase_with_only_closed_children_completes(self):
        r = self.cli("complete", "AA-006")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("active children", self.read("AA-006"))

    def test_non_phase_with_children_not_guarded(self):
        self.write("AA-010", "feature", "in-progress")
        self.write("AA-011", "chore", "open", ["AA-010"])
        r = self.cli("complete", "AA-010")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_override_with_non_terminal_state_is_usage_error(self):
        r = self.cli("transition", "AA-003", "open", "--allow-open-children")
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("reason=conflicting-flags", r.stderr)

    def test_override_with_lease_op_is_usage_error(self):
        r = self.cli("transition", "AA-003", "--release",
                     "--allow-open-children")
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("reason=conflicting-flags", r.stderr)


if __name__ == "__main__":
    unittest.main()
