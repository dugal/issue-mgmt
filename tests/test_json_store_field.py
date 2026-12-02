#!/usr/bin/env python3
"""No local file path in `--json` output; `store` locates the record (IM-305).

The rule, applied to every verb: no `--json` object carries a `file` key
(a local filesystem path a remote backend cannot supply), and every verb
that returns a record carries `store`. In store mode the record is
``<store>/<prefix>/<id>.md``; in legacy mode `store` is the ``.issues/``
directory and the record is ``<store>/<id>.md``. Each verb is driven
through the real CLI in both modes where it serves both, and the path
recovered from `store` + id must exist.

Every store here is a ``mktemp -d`` throwaway and ``ISSUE_STORE_ROOT`` is
removed from the child environment, so the operator's store is never the
target.

Run:
    python3 -m unittest tests.test_json_store_field -v
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
ISSUE_CLI = REPO_ROOT / "scripts" / "issue"
sys.path.insert(0, str(REPO_ROOT / "tests"))

from fixture_identity import FIXTURE_EMAIL  # noqa: E402


def _env():
    env = dict(os.environ)
    for k in ("ISSUE_STORE_ROOT", "ISSUE_MGMT_NO_AUTOCOMMIT",
              "ISSUE_MGMT_ROOT"):
        env.pop(k, None)
    return env


def _git(cwd, *args):
    subprocess.run(["git", "-C", str(cwd), *args], check=True,
                   capture_output=True)


class _Base(unittest.TestCase):
    def run_cli(self, *argv, cwd, ok=True):
        r = subprocess.run(
            [sys.executable, str(ISSUE_CLI), *argv], cwd=str(cwd),
            env=_env(), capture_output=True, text=True,
        )
        if ok:
            self.assertEqual(r.returncode, 0,
                             f"{argv}: rc={r.returncode} {r.stderr}")
        return r

    def json_of(self, *argv, cwd):
        return json.loads(self.run_cli(*argv, cwd=cwd).stdout)

    def assert_record(self, obj, issue_id, label):
        """`file` absent, `store` present, and store + id locate the file."""
        self.assertNotIn("file", obj, f"{label}: carries a local path")
        self.assertIn("store", obj, f"{label}: no store")
        self.assertTrue(self.locate(obj["store"], issue_id).is_file(),
                        f"{label}: store {obj['store']!r} does not locate "
                        f"{issue_id}")


class StoreModeTests(_Base):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="im305-store-"))
        cls.store = cls.tmp / "store"
        cls.store.mkdir()
        _git(cls.store, "init", "-q")
        _git(cls.store, "config", "user.email", FIXTURE_EMAIL)
        _git(cls.store, "config", "user.name", "fixture")
        (cls.store / ".repos").write_text("proj:ZZ\n")
        (cls.store / ".gitignore").write_text(".locks/\n")
        _git(cls.store, "add", ".repos", ".gitignore")
        _git(cls.store, "commit", "-q", "-m", "init store")
        cls.cwd = cls.tmp / "elsewhere"
        cls.cwd.mkdir()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def locate(self, store, issue_id):
        return Path(store) / issue_id.rsplit("-", 1)[0] / f"{issue_id}.md"

    def S(self, *argv):
        return self.json_of(*argv, "--store", str(self.store), cwd=self.cwd)

    def test_every_verb(self):
        c1 = self.S("create", "first probe", "feature", "high",
                    "--repo", "proj", "--json")
        self.assert_record(c1, "ZZ-001", "create")
        self.assertEqual(c1["store"], str(self.store))
        self.S("create", "second probe", "bug", "low", "--repo", "proj",
               "--json")

        self.assert_record(self.S("edit", "ZZ-001", "--set", "priority=low",
                                  "--json"), "ZZ-001", "edit")
        self.assert_record(self.S("note", "ZZ-001", "probe", "--json"),
                           "ZZ-001", "note")
        self.assert_record(self.S("dep", "add", "ZZ-002", "blocks:ZZ-001",
                                  "--json"), "ZZ-002", "dep add")
        self.assert_record(self.S("dep", "list", "ZZ-002", "--json"),
                           "ZZ-002", "dep list")
        self.assert_record(self.S("transition", "ZZ-001", "in-progress",
                                  "--json"), "ZZ-001", "transition")
        self.assert_record(self.S("transition", "ZZ-001", "--claim",
                                  "probe-actor", "--json"),
                           "ZZ-001", "transition --claim")
        self.assert_record(self.S("transition", "ZZ-001", "--release",
                                  "--json"), "ZZ-001", "transition --release")
        self.assert_record(self.S("complete", "ZZ-001", "--summary", "ok",
                                  "--json"), "ZZ-001", "complete")

        self.assert_record(self.S("show", "ZZ-001", "--json"),
                           "ZZ-001", "show")
        for row in self.S("list", "--json"):
            self.assert_record(row, row["id"], "list row")
        for row in self.S("search", "probe", "--json"):
            self.assert_record(row, row["id"], "search row")
        # ZZ-002's only blocker (ZZ-001) is done, so it is ready.
        ready = self.S("ready", "--json")["ready"]
        self.assertEqual([r["id"] for r in ready], ["ZZ-002"])
        for row in ready:
            self.assert_record(row, row["id"], "ready row")
            self.assertEqual(row["store"], str(self.store))

        index = self.S("index", "--json")
        self.assertEqual(index["store"], str(self.store))
        for g in index["groups"]:
            for row in g["issues"]:
                self.assertNotIn("file", row, "index row")

        for argv in (("history", "show", "ZZ-001", "--json"),
                     ("history", "at", "ZZ-001", "--at", "HEAD", "--json")):
            self.assert_record(self.S(*argv), "ZZ-001", " ".join(argv[:2]))
        act = self.S("history", "activity", "--since", "", "--json")
        self.assertTrue(act["issues"])
        for row in act["issues"]:
            self.assertNotIn("file", row, "activity row")
            self.assertTrue(self.locate(act["store"], row["id"]).is_file())

    def test_field_selection_no_longer_offers_file(self):
        for argv in (("show", "ZZ-001"), ("list",), ("search", "x"),
                     ("index",), ("history", "at", "ZZ-001", "--at", "HEAD"),
                     ("history", "activity")):
            r = self.run_cli(*argv, "--json", "file", "--store",
                             str(self.store), cwd=self.cwd, ok=False)
            self.assertEqual(r.returncode, 2, f"{argv}: {r.stderr}")
            self.assertIn("bad-json-field", r.stderr)

    def test_failure_payloads_name_the_store_not_a_file(self):
        r = self.run_cli("show", "ZZ-001", "ZZ-099", "--json", "--store",
                         str(self.store), cwd=self.cwd, ok=False)
        self.assertEqual(r.returncode, 1)
        failed = [o for o in json.loads(r.stdout) if "error" in o]
        self.assertEqual(len(failed), 1)
        self.assertNotIn("file", failed[0])
        self.assertEqual(failed[0]["store"], str(self.store))
        for argv in (("edit", "ZZ-099", "--set", "priority=low"),
                     ("note", "ZZ-099", "x"),
                     ("dep", "list", "ZZ-099"),
                     ("transition", "ZZ-099", "done"),
                     ("history", "show", "ZZ-099")):
            r = self.run_cli(*argv, "--json", "--store", str(self.store),
                             cwd=self.cwd, ok=False)
            self.assertNotEqual(r.returncode, 0, argv)
            payload = json.loads(r.stderr.strip().splitlines()[-1])
            self.assertNotIn("file", payload, argv)
            self.assertIn("store", payload, argv)

    def test_plain_create_reports_the_id(self):
        r = self.run_cli("create", "plain probe", "chore", "low", "--repo",
                         "proj", "--store", str(self.store), cwd=self.cwd)
        line = r.stdout.strip().splitlines()[0]
        self.assertRegex(line, r"^Created: ZZ-\d{3}$")


class SymlinkedStoreTests(_Base):
    """One store is one `store` string on every verb (IM-310).

    The store is reached through a symlink, named by a RELATIVE `--store`.
    Every verb must report ``expanduser().absolute()`` of what it was
    given -- the sentinel payload's rule: absolute, symlink NOT followed.
    Before IM-310 the history verbs reported the symlink-resolved root
    and every other verb the root exactly as typed, so the same store was
    two different strings (three, counting a relative ``--store``).
    """

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="im310-symlink-"))
        real = cls.tmp / "real-store"
        real.mkdir()
        _git(real, "init", "-q")
        _git(real, "config", "user.email", FIXTURE_EMAIL)
        _git(real, "config", "user.name", "fixture")
        (real / ".repos").write_text("proj:ZZ\n")
        (real / ".gitignore").write_text(".locks/\n")
        _git(real, "add", ".repos", ".gitignore")
        _git(real, "commit", "-q", "-m", "init store")
        (cls.tmp / "linked-store").symlink_to(real)
        cls.cwd = cls.tmp
        # A relative --store is made absolute against the child's cwd,
        # which getcwd() reports symlink-resolved (macOS /var ->
        # /private/var); the store's OWN symlink is what must survive.
        cls.expected = str(Path(os.path.realpath(cls.tmp)) / "linked-store")
        cls.resolved = str(real.resolve())

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def S(self, *argv):
        return self.json_of(*argv, "--store", "linked-store", cwd=self.cwd)

    def test_one_value_form_across_verbs(self):
        self.assertNotEqual(self.expected, self.resolved)
        seen = {}
        seen["create"] = self.S("create", "first", "feature", "high",
                                "--repo", "proj", "--json")["store"]
        self.S("create", "second", "bug", "low", "--repo", "proj", "--json")
        seen["edit"] = self.S("edit", "ZZ-001", "--set", "priority=low",
                              "--json")["store"]
        seen["note"] = self.S("note", "ZZ-001", "probe", "--json")["store"]
        seen["dep add"] = self.S("dep", "add", "ZZ-002", "blocks:ZZ-001",
                                 "--json")["store"]
        seen["dep list"] = self.S("dep", "list", "ZZ-002", "--json")["store"]
        seen["transition"] = self.S("transition", "ZZ-001", "in-progress",
                                    "--json")["store"]
        seen["complete"] = self.S("complete", "ZZ-001", "--summary", "ok",
                                  "--json")["store"]
        seen["show"] = self.S("show", "ZZ-001", "--json")["store"]
        seen["list"] = self.S("list", "--json")[0]["store"]
        seen["search"] = self.S("search", "first", "--json")[0]["store"]
        seen["ready"] = self.S("ready", "--json")["ready"][0]["store"]
        seen["index"] = self.S("index", "--json")["store"]
        seen["history show"] = self.S("history", "show", "ZZ-001",
                                      "--json")["store"]
        seen["history at"] = self.S("history", "at", "ZZ-001", "--at",
                                    "HEAD", "--json")["store"]
        seen["history search"] = self.S("history", "search", "first",
                                        "--json")["store"]
        seen["history activity"] = self.S("history", "activity", "--since",
                                          "", "--json")["store"]
        seen["admin reindex"] = self.S("admin", "reindex",
                                       "--json")["targets"][0]["store"]
        seen["admin snapshot"] = self.S("admin", "snapshot",
                                        "--json")["store"]
        wrong = {verb: v for verb, v in seen.items() if v != self.expected}
        self.assertEqual(wrong, {}, f"expected {self.expected!r} everywhere")

    def test_failure_payloads_use_the_same_form(self):
        for argv in (("show", "ZZ-099"), ("history", "show", "ZZ-099"),
                     ("note", "ZZ-099", "x")):
            r = self.run_cli(*argv, "--json", "--store", "linked-store",
                             cwd=self.cwd, ok=False)
            self.assertNotEqual(r.returncode, 0, argv)
            out = r.stdout if argv[0] == "show" else \
                r.stderr.strip().splitlines()[-1]
            payload = json.loads(out)
            if isinstance(payload, list):
                payload = payload[0]
            self.assertEqual(payload["store"], self.expected, argv)


class LegacyModeTests(_Base):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="im305-legacy-"))
        cls.proj = cls.tmp / "proj"
        (cls.proj / ".issues").mkdir(parents=True)
        (cls.proj / ".issues" / ".prefix").write_text("LG\n")
        cls.issues = (cls.proj / ".issues").resolve()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def locate(self, store, issue_id):
        return Path(store) / f"{issue_id}.md"

    def L(self, *argv):
        return self.json_of(*argv, cwd=self.proj)

    def test_every_verb(self):
        c1 = self.L("create", "legacy probe", "chore", "low", "--json")
        self.assert_record(c1, "LG-001", "create")
        self.assertEqual(c1["store"], str(self.issues))
        self.L("create", "legacy second", "bug", "low", "--json")

        self.assert_record(self.L("edit", "LG-001", "--set", "priority=high",
                                  "--json"), "LG-001", "edit")
        self.assert_record(self.L("note", "LG-001", "probe", "--json"),
                           "LG-001", "note")
        self.assert_record(self.L("dep", "add", "LG-002", "blocks:LG-001",
                                  "--json"), "LG-002", "dep add")
        self.assert_record(self.L("dep", "list", "LG-002", "--json"),
                           "LG-002", "dep list")
        self.assert_record(self.L("transition", "LG-001", "in-progress",
                                  "--json"), "LG-001", "transition")
        self.assert_record(self.L("show", "LG-001", "--json"),
                           "LG-001", "show")
        for row in self.L("list", "--json"):
            self.assert_record(row, row["id"], "list row")
        for row in self.L("search", "legacy", "--json"):
            self.assert_record(row, row["id"], "search row")


if __name__ == "__main__":
    unittest.main()
