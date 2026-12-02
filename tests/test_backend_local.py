#!/usr/bin/env python3
"""Unit tests for lib/backend.py + lib/backend_local.py -- the storage
interface and its local implementation (IM-302).

Each test drives the interface against a throwaway store: a git repo for
the commit behavior, a plain directory with ISSUE_MGMT_NO_AUTOCOMMIT or a
legacy `.issues/` directory for the uncommitted paths. The operator's
store is never resolved -- every backend is built from explicit paths.

Run:
    python3 -m unittest tests.test_backend_local -v
"""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "lib"))
sys.path.insert(0, str(REPO_ROOT / "tests"))

import backend  # noqa: E402
import backend_local  # noqa: E402
import concurrency  # noqa: E402
import errors  # noqa: E402
import frontmatter  # noqa: E402
import history  # noqa: E402
import reindex_core  # noqa: E402
from fixture_identity import FIXTURE_EMAIL  # noqa: E402


def issue_text(issue_id, status="open", type_="chore", body="Body.\n"):
    return (
        "---\n"
        f"id: {issue_id}\n"
        f'title: "Issue {issue_id}"   # keep me\n'
        f"type: {type_}\n"
        f"status: {status}\n"
        "priority: medium\n"
        "created: 2026-07-01\n"
        "updated: 2026-07-01\n"
        'branch: ""\n'
        "tags: []\n"
        "---\n\n"
        f"## Summary\n\n{body}"
    )


def _git(cwd, *args):
    return subprocess.run(
        ["git", *args], cwd=str(cwd), check=True,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    ).stdout


class _EnvCase(unittest.TestCase):
    """Isolate the two environment variables the backend reads."""

    def setUp(self):
        self._saved = {
            k: os.environ.pop(k, None)
            for k in ("ISSUE_STORE_ROOT", "ISSUE_MGMT_NO_AUTOCOMMIT")
        }
        self.tmp = Path(tempfile.mkdtemp(prefix="im-backend-")).resolve()
        self.addCleanup(self._restore)

    def _restore(self):
        shutil.rmtree(self.tmp, ignore_errors=True)
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def write(self, root, rel, text):
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path


class GitStoreCase(_EnvCase):
    """A committed git store holding ZZ-001, ZZ-002 and QQ-001."""

    def setUp(self):
        super().setUp()
        self.store = self.tmp / "store"
        self.store.mkdir()
        self.write(self.store, "ZZ/ZZ-001.md", issue_text("ZZ-001"))
        self.write(self.store, "ZZ/ZZ-002.md",
                   issue_text("ZZ-002", status="done", type_="bug"))
        self.write(self.store, "QQ/QQ-001.md", issue_text("QQ-001"))
        self.write(self.store, "ZZ/notes.md", "stray\n")
        self.write(self.store, ".gitignore", ".locks/\n")
        # Seed every INDEX so a later whole-store reindex adds no file
        # outside the mutation's own commit paths.
        reindex_core.reindex_store(self.store, suppress_commit=True)
        _git(self.store, "init", "-q")
        _git(self.store, "config", "user.email", FIXTURE_EMAIL)
        _git(self.store, "config", "user.name", "Fixture")
        _git(self.store, "add", "-A")
        _git(self.store, "commit", "-q", "-m", "seed")
        self.be = backend_local.LocalBackend(self.store, self.tmp / ".issues")

    def subjects(self):
        return _git(self.store, "log", "--format=%s").splitlines()

    def dirty(self):
        return _git(self.store, "status", "--porcelain").strip()


class DiscoveryTests(GitStoreCase):
    def test_capabilities_are_all_enforced(self):
        caps = self.be.capabilities()
        self.assertEqual(set(caps), set(backend.CAPABILITIES))
        self.assertEqual(set(caps.values()), {backend.ENFORCED})

    def test_scopes_are_the_prefix_directories(self):
        self.assertEqual(self.be.scopes(), {"ZZ", "QQ"})

    def test_registered_scope_reads_the_registry(self):
        self.write(self.store, ".repos", "# comment\nproj:ZZ\nother:QQ\n")
        self.assertEqual(self.be.registered_scope("proj"), "ZZ")
        self.assertIsNone(self.be.registered_scope("unknown"))

    def test_registered_scope_without_a_registry_is_none(self):
        self.assertIsNone(self.be.registered_scope("proj"))

    def test_declared_scope_reads_the_project_prefix_file(self):
        self.assertIsNone(self.be.declared_scope())
        self.write(self.tmp, ".issues/.prefix", "ZZ\n")
        self.assertEqual(self.be.declared_scope(), "ZZ")

    def test_available_reflects_the_store_directory(self):
        self.assertTrue(self.be.available())
        gone = backend_local.LocalBackend(self.tmp / "gone", None)
        self.assertFalse(gone.available())
        self.assertFalse(gone.available(legacy_ok=True))

    def test_open_backend_honors_the_store_flag(self):
        be = backend.open_backend(self.tmp / ".issues", str(self.store))
        self.assertEqual(be.store_root, self.store)
        self.assertFalse(be.legacy)
        self.assertEqual(be.name, "local")


class ResolveAndGetTests(GitStoreCase):
    def test_resolve_canonical_id(self):
        res = self.be.resolve("ZZ-001")
        self.assertEqual((res.id, res.scope, res.normalized, res.exists),
                         ("ZZ-001", "ZZ", False, True))

    def test_resolve_normalizes_and_notes(self):
        notes = []
        res = self.be.resolve("zz-1", emit_note=lambda a, b: notes.append((a, b)))
        self.assertEqual(res.id, "ZZ-001")
        self.assertTrue(res.normalized)
        self.assertEqual(notes, [("zz-1", "ZZ-001")])

    def test_resolve_missing_issue_reports_not_existing(self):
        res = self.be.resolve("ZZ-9")
        self.assertEqual(res.id, "ZZ-009")
        self.assertFalse(res.exists)

    def test_resolve_malformed_id_raises_value_error(self):
        with self.assertRaises(ValueError):
            self.be.resolve("nope")

    def test_get_returns_the_record(self):
        rec = self.be.get("ZZ-002")
        self.assertEqual(rec.id, "ZZ-002")
        self.assertEqual(rec.field("status"), "done")
        self.assertIn("## Summary", rec.body)
        self.assertEqual(rec.locator, self.store / "ZZ" / "ZZ-002.md")
        self.assertIsNotNone(rec.version)

    def test_record_text_round_trips_the_file_bytes(self):
        rec = self.be.get("ZZ-001")
        self.assertEqual(
            rec.text(),
            (self.store / "ZZ" / "ZZ-001.md").read_text(encoding="utf-8"),
        )

    def test_get_missing_raises_not_found_naming_the_locator(self):
        with self.assertRaises(backend.NotFound) as ctx:
            self.be.get("ZZ-009")
        self.assertEqual(ctx.exception.issue_id, "ZZ-009")
        self.assertEqual(str(ctx.exception),
                         str(self.store / "ZZ" / "ZZ-009.md"))
        self.assertIsInstance(ctx.exception, FileNotFoundError)


class ListTests(GitStoreCase):
    def ids(self, **kw):
        return [r.id for r in self.be.list(**kw)]

    def test_lists_issue_files_only_in_sorted_order(self):
        self.assertEqual(self.ids(), ["QQ-001", "ZZ-001", "ZZ-002"])

    def test_scope_filter(self):
        self.assertEqual(self.ids(scopes={"ZZ"}), ["ZZ-001", "ZZ-002"])

    def test_status_filter(self):
        self.assertEqual(self.ids(statuses={"done"}), ["ZZ-002"])

    def test_type_filter(self):
        self.assertEqual(self.ids(types={"chore"}), ["QQ-001", "ZZ-001"])

    def test_unreadable_record_is_skipped_and_reported(self):
        bad = self.write(self.store, "ZZ/ZZ-003.md", "no frontmatter\n")
        seen = []
        got = [r.id for r in self.be.list(
            on_unreadable=lambda loc, exc: seen.append(loc))]
        self.assertEqual(got, ["QQ-001", "ZZ-001", "ZZ-002"])
        self.assertEqual(seen, [bad])


def set_priority(value):
    def transform(record):
        frontmatter.set_field(record.fm_lines, "priority", value)
        return record.fm_lines, record.body
    return transform


class UpdateTests(GitStoreCase):
    def test_update_writes_reindexes_and_commits_once(self):
        wrote = self.be.update("ZZ-001", set_priority("high"),
                               message="edit ZZ-001",
                               notices_to_stderr=True)
        self.assertTrue(wrote)
        self.assertEqual(self.be.get("ZZ-001").field("priority"), "high")
        self.assertEqual(self.subjects()[0], "edit ZZ-001")
        self.assertEqual(len(self.subjects()), 2)
        self.assertIn("ZZ-001", (self.store / "INDEX.md").read_text())
        self.assertEqual(self.dirty(), "")

    def test_update_preserves_untouched_frontmatter_bytes(self):
        self.be.update("ZZ-001", set_priority("high"), message="edit ZZ-001",
                       notices_to_stderr=True)
        text = (self.store / "ZZ" / "ZZ-001.md").read_text(encoding="utf-8")
        self.assertIn('title: "Issue ZZ-001"   # keep me\n', text)

    def test_transform_returning_none_writes_nothing(self):
        wrote = self.be.update("ZZ-001", lambda record: None,
                               message="edit ZZ-001")
        self.assertFalse(wrote)
        self.assertEqual(self.subjects(), ["seed"])

    def test_transform_exception_propagates_and_writes_nothing(self):
        def refuse(record):
            raise errors.StaleViewError(
                "drift", current_generation=2, caller_generation=1)
        before = (self.store / "ZZ" / "ZZ-001.md").read_bytes()
        with self.assertRaises(errors.StaleViewError):
            self.be.update("ZZ-001", refuse, message="edit ZZ-001")
        self.assertEqual((self.store / "ZZ" / "ZZ-001.md").read_bytes(), before)
        self.assertEqual(self.subjects(), ["seed"])

    def test_update_missing_issue_raises_not_found(self):
        with self.assertRaises(backend.NotFound):
            self.be.update("ZZ-009", set_priority("high"), message="x")

    def test_file_changed_under_the_transform_is_a_concurrent_edit(self):
        path = self.store / "ZZ" / "ZZ-001.md"

        def racing(record):
            path.write_text(issue_text("ZZ-001", body="hand edit\n"),
                            encoding="utf-8")
            return set_priority("high")(record)

        with self.assertRaises(errors.ConcurrentEdit):
            self.be.update("ZZ-001", racing, message="edit ZZ-001")
        self.assertIn("hand edit", path.read_text(encoding="utf-8"))

    def test_held_lock_times_out_as_concurrent_edit(self):
        lock = self.store / "ZZ" / ".locks" / "ZZ-001.lock"
        with concurrency.flock_acquire(lock, timeout=1):
            with self.assertRaises(errors.ConcurrentEdit):
                self.be.update("ZZ-001", set_priority("high"),
                               message="edit ZZ-001", lock_timeout=0.2)

    def test_reindex_false_commits_only_the_issue(self):
        # A pending INDEX change is not swept into this change's commit:
        # the index rides only with the update that regenerates it.
        self.write(self.store, "INDEX.md", "pending\n")
        self.be.update("ZZ-001", set_priority("high"), message="reap ZZ-001",
                       reindex=False)
        self.assertEqual(self.subjects()[0], "reap ZZ-001")
        files = _git(self.store, "show", "--name-only", "--format=",
                     "HEAD").split()
        self.assertEqual(files, ["ZZ/ZZ-001.md"])
        self.assertEqual(
            (self.store / "INDEX.md").read_text(encoding="utf-8"),
            "pending\n")

    def test_no_autocommit_env_writes_without_committing(self):
        os.environ["ISSUE_MGMT_NO_AUTOCOMMIT"] = "1"
        self.be.update("ZZ-001", set_priority("high"), message="edit ZZ-001",
                       notices_to_stderr=True)
        self.assertEqual(self.subjects(), ["seed"])
        self.assertEqual(self.be.get("ZZ-001").field("priority"), "high")


class CreateTests(GitStoreCase):
    def test_create_allocates_the_next_id_and_commits(self):
        seen = []
        created = self.be.create(
            "ZZ", lambda issue_id: issue_text(issue_id),
            notices_to_stderr=True, on_written=seen.append,
        )
        self.assertEqual(created.id, "ZZ-003")
        self.assertEqual(created.scope, "ZZ")
        self.assertEqual(created.locator, self.store / "ZZ" / "ZZ-003.md")
        self.assertEqual(seen, [created])
        self.assertEqual(self.be.get("ZZ-003").field("id"), "ZZ-003")
        self.assertEqual(self.subjects()[0], "create ZZ-003")
        self.assertEqual(self.dirty(), "")

    def test_create_in_a_new_scope_starts_at_one(self):
        created = self.be.create("NEW", lambda i: issue_text(i),
                                 notices_to_stderr=True)
        self.assertEqual(created.id, "NEW-001")

    def test_create_refuses_to_replace_an_existing_file(self):
        # A writer that bypassed the create lock: the file appears after
        # the id is allocated.
        def render(issue_id):
            self.write(self.store, f"ZZ/{issue_id}.md", "squatter\n")
            return issue_text(issue_id)

        with self.assertRaises(errors.ConcurrentEdit):
            self.be.create("ZZ", render, notices_to_stderr=True)
        self.assertEqual(
            (self.store / "ZZ" / "ZZ-003.md").read_text(encoding="utf-8"),
            "squatter\n")

    def test_template_prefers_the_scope_override(self):
        self.write(self.store, "ISSUE-TEMPLATE.md", "store-wide\n")
        self.assertEqual(self.be.template("ZZ"), "store-wide\n")
        self.write(self.store, "ZZ/ISSUE-TEMPLATE.md", "scoped\n")
        self.assertEqual(self.be.template("ZZ"), "scoped\n")

    def test_template_falls_back_to_the_shipped_one(self):
        self.assertIn("## Summary", self.be.template("ZZ"))


class HistoryTests(GitStoreCase):
    def test_history_log_and_at(self):
        self.be.update("ZZ-001", set_priority("high"), message="edit ZZ-001",
                       notices_to_stderr=True)
        commits = self.be.history_log("ZZ-001")
        self.assertEqual([c.subject for c in commits],
                         ["edit ZZ-001", "seed"])
        seed = self.be.history_ref(commits[-1].sha)
        self.assertIn("priority: medium", self.be.history_at("ZZ-001", seed))

    def test_history_search_and_activity(self):
        self.be.update(
            "ZZ-001",
            lambda r: (r.fm_lines, r.body + "needle-xyzzy\n"),
            message="edit ZZ-001", notices_to_stderr=True,
        )
        hits = self.be.history_search("needle-xyzzy", scopes=["ZZ"])
        self.assertEqual([c.subject for c in hits], ["edit ZZ-001"])
        acts = self.be.activity(scopes=["ZZ"])
        self.assertIn("ZZ-001", [a.issue_id for a in acts])


class LegacyTests(_EnvCase):
    def setUp(self):
        super().setUp()
        self.anchor = self.tmp / ".issues"
        self.write(self.anchor, ".prefix", "ZZ\n")
        self.write(self.anchor, "ZZ-001.md", issue_text("ZZ-001"))
        self.be = backend_local.LocalBackend(None, self.anchor)

    def test_legacy_reads(self):
        self.assertTrue(self.be.legacy)
        self.assertEqual(self.be.scopes(), {"ZZ"})
        self.assertEqual([r.id for r in self.be.list()], ["ZZ-001"])
        self.assertEqual(self.be.get("zz-1").id, "ZZ-001")

    def test_legacy_update_writes_and_reindexes_in_place(self):
        self.be.update("ZZ-001", set_priority("high"), message="edit ZZ-001",
                       notices_to_stderr=True)
        self.assertEqual(self.be.get("ZZ-001").field("priority"), "high")
        self.assertTrue((self.anchor / "INDEX.md").is_file())

    def test_legacy_create(self):
        created = self.be.create("ZZ", lambda i: issue_text(i),
                                 notices_to_stderr=True)
        self.assertEqual(created.locator, self.anchor / "ZZ-002.md")

    def test_legacy_availability_needs_the_verb_to_serve_legacy(self):
        self.assertFalse(self.be.available())
        self.assertTrue(self.be.available(legacy_ok=True))
        self.assertIsNone(self.be.registered_scope("proj"))

    def test_legacy_history_is_refused(self):
        with self.assertRaises(history.HistoryError):
            self.be.history_log("ZZ-001")


if __name__ == "__main__":
    unittest.main()
