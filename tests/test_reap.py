#!/usr/bin/env python3
"""Unit tests for the one reaper in lib/cli/_reap.py (IM-301).

Before IM-301 the unlocked scan and the locked per-issue reap were carried
twice, in `_reap.py` (the `start` / `ready` auto-reap) and in
`admin_reap.py` (the manual `issue admin reap`). One copy now serves both,
and the differences between the two paths that survive are deliberate and
live in the callers. These tests pin them:

- an unreadable issue file: the manual reaper warns on stderr (through the
  ``on_unreadable`` hook), the auto-reap skips it silently;
- a per-issue failure: the auto-reap swallows it and carries on, the manual
  reaper stops (exercised end-to-end in tests/verification/im-098-lease.sh).

The store is a plain temp directory with ISSUE_MGMT_NO_AUTOCOMMIT set, so
nothing here touches git or the operator's store.

Run:
    python3 -m unittest tests.test_reap -v
"""

import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "lib"))

import backend_local  # noqa: E402
import lease  # noqa: E402
from cli import _reap  # noqa: E402

EXPIRED = "2000-01-01T00:00:00Z"
ACTIVE = "2999-01-01T00:00:00Z"


def _issue(issue_id, lease_until=None):
    lines = [
        "---",
        f"id: {issue_id}",
        f'title: "Issue {issue_id}"',
        "type: chore",
        "status: in-progress",
        "priority: medium",
        "created: 2026-01-01",
        "updated: 2026-01-01",
    ]
    if lease_until is not None:
        lines += [
            "claim:",
            "  assignee: someone",
            "  claimed_at: 2026-01-01T00:00:00Z",
            f"lease_until: {lease_until}",
            "claim_generation: 2",
        ]
    lines += ["---", "", "## Implementation Notes", ""]
    return "\n".join(lines) + "\n"


class ReapStore(unittest.TestCase):
    def setUp(self):
        self.store = Path(tempfile.mkdtemp(prefix="im-reap-"))
        (self.store / "IM").mkdir()
        self.write("IM-001", EXPIRED)
        self.write("IM-002", ACTIVE)
        self.write("IM-003", None)
        (self.store / "IM" / "IM-004.md").write_text(
            "not frontmatter\n", encoding="utf-8")
        self.be = backend_local.LocalBackend(self.store, None)
        self._prior = os.environ.get("ISSUE_MGMT_NO_AUTOCOMMIT")
        os.environ["ISSUE_MGMT_NO_AUTOCOMMIT"] = "1"

    def tearDown(self):
        if self._prior is None:
            os.environ.pop("ISSUE_MGMT_NO_AUTOCOMMIT", None)
        else:
            os.environ["ISSUE_MGMT_NO_AUTOCOMMIT"] = self._prior
        shutil.rmtree(self.store, ignore_errors=True)

    def write(self, issue_id, lease_until):
        (self.store / "IM" / f"{issue_id}.md").write_text(
            _issue(issue_id, lease_until), encoding="utf-8")


class ScanExpiredTests(ReapStore):
    def test_returns_only_expired_claims(self):
        found = _reap.scan_expired(self.be, None, lease.now_utc())
        self.assertEqual([c["id"] for c in found], ["IM-001"])
        self.assertEqual(found[0]["claim_generation"], 2)
        self.assertEqual(found[0]["lease_until"], EXPIRED)

    def test_reports_an_unreadable_file_through_the_hook(self):
        seen = []
        _reap.scan_expired(self.be, None, lease.now_utc(),
                           on_unreadable=lambda p, e: seen.append(p.name))
        self.assertEqual(seen, ["IM-004.md"])

    def test_prefix_scope_excludes_other_dirs(self):
        (self.store / "RM").mkdir()
        (self.store / "RM" / "RM-001.md").write_text(
            _issue("RM-001", EXPIRED), encoding="utf-8")
        found = _reap.scan_expired(self.be, {"RM"}, lease.now_utc())
        self.assertEqual([c["id"] for c in found], ["RM-001"])


class AutoReapTests(ReapStore):
    def test_reaps_expired_and_skips_unreadable_silently(self):
        err = io.StringIO()
        with redirect_stderr(err):
            reaped = _reap.auto_reap(self.be)
        self.assertEqual([r["id"] for r in reaped], ["IM-001"])
        self.assertEqual(err.getvalue(), "")
        text = (self.store / "IM" / "IM-001.md").read_text(encoding="utf-8")
        fm = text.split("---\n")[1]
        self.assertNotIn("claim:", fm)
        self.assertNotIn("lease_until", fm)
        self.assertIn("claim_generation: 2", fm)
        self.assertIn("expired lease for someone reaped", text)

    def test_never_touches_an_active_lease(self):
        before = (self.store / "IM" / "IM-002.md").read_text(encoding="utf-8")
        _reap.auto_reap(self.be)
        after = (self.store / "IM" / "IM-002.md").read_text(encoding="utf-8")
        self.assertEqual(before, after)

    def test_swallows_a_per_issue_failure(self):
        self.write("IM-005", EXPIRED)
        calls = []

        def flaky(be, issue_id, timeout, now):
            calls.append(issue_id)
            if issue_id == "IM-001":
                raise RuntimeError("lock timeout")
            return {"id": issue_id}

        with mock.patch.object(_reap, "reap_one", side_effect=flaky):
            reaped = _reap.auto_reap(self.be)
        self.assertEqual(calls, ["IM-001", "IM-005"])
        self.assertEqual(reaped, [{"id": "IM-005"}])

    def test_missing_store_is_a_silent_noop(self):
        self.assertEqual(_reap.auto_reap(
            backend_local.LocalBackend(self.store / "gone", None)), [])
        self.assertEqual(_reap.auto_reap(
            backend_local.LocalBackend(None, self.store)), [])


class AdminReapWarningTests(ReapStore):
    def test_manual_reaper_warns_on_an_unreadable_file(self):
        env = dict(os.environ, ISSUE_STORE_ROOT=str(self.store))
        r = subprocess.run(
            [str(REPO_ROOT / "scripts" / "issue"), "admin", "reap",
             "--dry-run"],
            cwd=str(self.store), env=env, capture_output=True, text=True,
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("issue admin reap: skipping", r.stderr)
        self.assertIn("IM-004.md", r.stderr)
        self.assertIn("Would reap IM-001", r.stdout)


if __name__ == "__main__":
    unittest.main()
