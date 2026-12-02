#!/usr/bin/env python3
"""IM-299: `issue create` allocates its id and writes its file under one
lock, and the write is exclusive-create.

Two kinds of test:

  * the primitives (`concurrency.atomic_create`, `concurrency.create_lock`)
    in-process;
  * the verb, driven in a subprocess with a hook that FORCES the
    interleaving rather than hoping the scheduler produces it:
      - a widened allocation window (sleep after the backend's `_next_id` picks an id)
        with two creators racing through it -- on the pre-IM-299 code both
        pick IM-001 and one file is lost;
      - a foreign writer that lands a file at the allocated id between
        allocation and write -- on the pre-IM-299 code `write_text`
        silently overwrote it.

Every store is a throwaway temp dir; ISSUE_STORE_ROOT is dropped from the
child environment so the operator's store can never be the target.

Run:
    python3 -m unittest tests.test_create_id_race -v
"""

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "lib"))
sys.path.insert(0, str(REPO_ROOT / "tests"))

from fixture_identity import FIXTURE_EMAIL  # noqa: E402

import concurrency  # noqa: E402
import errors  # noqa: E402

ISSUE = REPO_ROOT / "scripts" / "issue"


class TempDirTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="im299-test-"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


class TestAtomicCreate(TempDirTest):
    def test_creates_file_with_content(self):
        p = self.tmp / "IM-001.md"
        concurrency.atomic_create(p, "hello\n")
        self.assertEqual(p.read_text(encoding="utf-8"), "hello\n")

    def test_refuses_existing_file_and_leaves_it_untouched(self):
        p = self.tmp / "IM-001.md"
        p.write_text("original\n", encoding="utf-8")
        with self.assertRaises(FileExistsError):
            concurrency.atomic_create(p, "intruder\n")
        self.assertEqual(p.read_text(encoding="utf-8"), "original\n")

    def test_no_temp_files_left_on_success_or_refusal(self):
        p = self.tmp / "IM-001.md"
        concurrency.atomic_create(p, "a")
        with self.assertRaises(FileExistsError):
            concurrency.atomic_create(p, "b")
        self.assertEqual(sorted(x.name for x in self.tmp.iterdir()),
                         ["IM-001.md"])

    def test_mode_follows_umask_not_mkstemp(self):
        p = self.tmp / "IM-001.md"
        old = os.umask(0o022)
        try:
            concurrency.atomic_create(p, "a")
        finally:
            os.umask(old)
        self.assertEqual(stat.S_IMODE(p.stat().st_mode), 0o644)

    def test_no_hardlink_fallback_is_still_exclusive(self):
        import errno as _errno
        p = self.tmp / "IM-001.md"
        with mock.patch.object(concurrency.os, "link",
                               side_effect=OSError(_errno.EPERM, "no links")):
            concurrency.atomic_create(p, "first\n")
            self.assertEqual(p.read_text(encoding="utf-8"), "first\n")
            with self.assertRaises(FileExistsError):
                concurrency.atomic_create(p, "second\n")
        self.assertEqual(p.read_text(encoding="utf-8"), "first\n")
        self.assertEqual(sorted(x.name for x in self.tmp.iterdir()),
                         ["IM-001.md"])


class TestCreateLock(TempDirTest):
    def test_lock_path_is_under_prefix_locks_dir(self):
        self.assertEqual(concurrency.create_lock_path(self.tmp / "IM"),
                         self.tmp / "IM" / ".locks" / "create.lock")

    def test_contention_raises_concurrent_edit(self):
        issues_dir = self.tmp / "IM"
        with concurrency.create_lock(issues_dir, timeout=1.0):
            with self.assertRaises(errors.ConcurrentEdit) as cm:
                with concurrency.create_lock(issues_dir, timeout=0.2,
                                             poll=0.05):
                    pass
        self.assertEqual(cm.exception.exit_code, errors.EXIT_CONCURRENT_EDIT)
        self.assertIn("create", cm.exception.resource)


# Driver run in a child interpreter: patch one create.py seam, then run the
# real dispatcher. HOOK selects the forced interleaving.
_DRIVER = textwrap.dedent("""
    import os, runpy, sys, time
    from pathlib import Path
    sys.path.insert(0, os.environ["IM299_LIB"])
    import cli.create as c
    hook = os.environ.get("IM299_HOOK", "")
    if hook == "slow-alloc":
        import backend_local
        orig_next = backend_local.LocalBackend._next_id
        def slow_next(self, issues_dir, prefix):
            got = orig_next(self, issues_dir, prefix)
            time.sleep(float(os.environ["IM299_SLEEP"]))
            return got
        backend_local.LocalBackend._next_id = slow_next
    elif hook == "foreign-writer":
        orig_build = c._build_issue_text
        def build_then_intrude(template, id_, *a, **k):
            out = orig_build(template, id_, *a, **k)
            store = Path(os.environ["IM299_STORE"])
            (store / "IM" / (id_ + ".md")).write_text("FOREIGN\\n")
            return out
        c._build_issue_text = build_then_intrude
    sys.argv = [os.environ["IM299_ISSUE"]] + sys.argv[1:]
    runpy.run_path(os.environ["IM299_ISSUE"], run_name="__main__")
""")


class TestCreateForcedInterleaving(TempDirTest):
    def setUp(self):
        super().setUp()
        self.store = self.tmp / "store"
        self.store.mkdir()
        self._git("init", "-q")
        self._git("config", "user.email", FIXTURE_EMAIL)
        self._git("config", "user.name", "test")
        (self.store / ".repos").write_text("proj:IM\n", encoding="utf-8")
        self._git("add", ".repos")
        self._git("commit", "-q", "-m", "init store")
        self.driver = self.tmp / "driver.py"
        self.driver.write_text(_DRIVER, encoding="utf-8")

    def _git(self, *args):
        subprocess.run(["git", "-C", str(self.store), *args], check=True)

    def _env(self, **extra):
        env = {k: v for k, v in os.environ.items()
               if k not in ("ISSUE_STORE_ROOT", "ISSUE_MGMT_NO_AUTOCOMMIT")}
        env.update(IM299_LIB=str(REPO_ROOT / "lib"),
                   IM299_ISSUE=str(ISSUE), IM299_STORE=str(self.store))
        env.update(extra)
        return env

    def _spawn(self, title, **env):
        return subprocess.Popen(
            [sys.executable, str(self.driver), "create",
             "--store", str(self.store), "--repo", "proj",
             "--lock-timeout", "30", "--json", title, "chore", "low"],
            cwd=str(self.tmp), env=self._env(**env),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def test_two_creators_through_a_widened_window_get_distinct_ids(self):
        procs = [self._spawn(f"Racer {i}", IM299_HOOK="slow-alloc",
                             IM299_SLEEP="1.0") for i in (1, 2)]
        results = [p.communicate(timeout=120) for p in procs]
        for p, (_, err) in zip(procs, results):
            self.assertEqual(p.returncode, 0, err)
        ids = sorted(json.loads(out)["id"] for out, _ in results)
        self.assertEqual(ids, ["IM-001", "IM-002"])
        titles = sorted(
            line for f in (self.store / "IM").glob("IM-*.md")
            for line in f.read_text(encoding="utf-8").splitlines()
            if line.startswith("title:"))
        self.assertEqual(len(titles), 2, titles)
        self.assertTrue(any("Racer 1" in t for t in titles), titles)
        self.assertTrue(any("Racer 2" in t for t in titles), titles)

    def test_foreign_file_at_allocated_id_is_never_overwritten(self):
        p = self._spawn("Mine", IM299_HOOK="foreign-writer")
        out, err = p.communicate(timeout=60)
        self.assertEqual(p.returncode, errors.EXIT_CONCURRENT_EDIT,
                         f"stdout={out!r} stderr={err!r}")
        self.assertIn("concurrent-edit", err)
        self.assertNotIn("Traceback", err)
        self.assertEqual(
            (self.store / "IM" / "IM-001.md").read_text(encoding="utf-8"),
            "FOREIGN\n")
        log = subprocess.run(
            ["git", "-C", str(self.store), "log", "--format=%s"],
            capture_output=True, text=True, check=True).stdout
        self.assertNotIn("create IM-001", log)


if __name__ == "__main__":
    unittest.main()
