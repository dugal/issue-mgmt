#!/usr/bin/env python3
"""Capability tiers: the table, the refusal, the advisory report, the read
(IM-304).

A backend declares a strength per named capability. This drives the real
dispatcher against a TEST backend that declares gaps -- the local backend
with its declaration overridden -- and checks the three promises:

* a verb needing an ``unsupported`` capability exits 1 with the branchable
  ``reason=capability-unsupported`` payload naming capability and backend,
  in both stderr shapes, and writes nothing;
* a verb running on an ``advisory`` capability succeeds and lists it under
  ``advisory`` in its ``--json`` document;
* ``issue capabilities`` prints the declaration, from the same table.

The dispatcher runs in-process so the backend can be substituted without
a test-only selection hook in production code. Every store is a
``mktemp -d`` throwaway and ``ISSUE_STORE_ROOT`` is pinned to it, so the
operator's store is never the target.

Run:
    python3 -m unittest tests.test_capabilities -v
"""

from __future__ import annotations

import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
ISSUE_CLI = REPO_ROOT / "scripts" / "issue"
sys.path.insert(0, str(REPO_ROOT / "lib"))
sys.path.insert(0, str(REPO_ROOT / "tests"))

import backend  # noqa: E402
import backend_local  # noqa: E402
import errors  # noqa: E402
from fixture_identity import FIXTURE_EMAIL  # noqa: E402


def _load_dispatcher():
    loader = importlib.machinery.SourceFileLoader(
        "issue_dispatcher_im304", str(ISSUE_CLI))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


DISPATCHER = _load_dispatcher()


class GapBackend(backend_local.LocalBackend):
    """The local backend, declaring whatever strengths a test sets."""

    name = "gap"
    declared = {}

    def capabilities(self):
        out = {n: backend.ENFORCED for n in backend.CAPABILITIES}
        out.update(self.declared)
        return out


def _git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], check=True,
                          capture_output=True, text=True).stdout


def _clean_env():
    env = dict(os.environ)
    for k in ("ISSUE_STORE_ROOT", "ISSUE_MGMT_NO_AUTOCOMMIT",
              "ISSUE_MGMT_ROOT"):
        env.pop(k, None)
    return env


# Every capability, and argv that needs it. Each row is refused when the
# capability is unsupported and reports it when advisory. The union of
# the rows is checked against the table, so a capability with no
# exercised verb fails the suite.
NEEDS = (
    ("write.conditional", ["edit", "ZZ-001", "--set", "priority=low"]),
    ("write.conditional", ["note", "ZZ-001", "a note"]),
    ("write.conditional", ["dep", "add", "ZZ-002", "related:ZZ-001"]),
    ("write.conditional", ["transition", "ZZ-001", "in-progress"]),
    ("write.conditional", ["complete", "ZZ-001"]),
    ("write.conditional", ["cancel", "ZZ-001"]),
    ("write.conditional", ["start", "ZZ-001", "--claim", "actor-a"]),
    ("write.conditional", ["admin", "reap"]),
    ("claim.lease", ["start", "ZZ-001", "--claim", "actor-a"]),
    ("claim.lease", ["transition", "ZZ-001", "--claim", "actor-a"]),
    ("claim.lease", ["transition", "ZZ-003", "--renew"]),
    ("claim.lease", ["transition", "ZZ-003", "--release"]),
    ("claim.lease", ["transition", "ZZ-003", "done",
                     "--claim-generation", "1"]),
    ("claim.lease", ["edit", "ZZ-003", "--set", "priority=low",
                     "--claim-generation", "1"]),
    ("claim.lease", ["ready", "--actor", "actor-a"]),
    ("claim.lease", ["admin", "reap"]),
    ("deps.blocks", ["dep", "add", "ZZ-002", "blocks:ZZ-001"]),
    ("deps.blocks", ["edit", "ZZ-002", "--add-dep", "blocks:ZZ-001"]),
    ("deps.blocks", ["ready"]),
    ("deps.parent-child", ["dep", "add", "ZZ-002", "parent-child:ZZ-001"]),
    ("deps.related", ["dep", "add", "ZZ-002", "related:ZZ-001"]),
    ("deps.related", ["dep", "remove", "ZZ-002", "related:ZZ-001"]),
    ("deps.discovered-from",
     ["edit", "ZZ-002", "--add-dep", "discovered-from:ZZ-001"]),
    ("state.blocked", ["block", "ZZ-001", "--reason", "waiting"]),
    ("state.blocked", ["transition", "ZZ-001", "blocked", "--reason", "w"]),
    ("history.log", ["history", "show", "ZZ-001"]),
    ("history.log", ["history", "activity", "--since", ""]),
    ("history.at", ["history", "at", "ZZ-001", "--at", "HEAD"]),
    ("history.at", ["edit", "ZZ-001", "--section", "Summary", "--replace",
                    "new text", "--if-unchanged-since", "HEAD"]),
    ("history.search", ["history", "search", "probe"]),
    ("body.sections", ["show", "ZZ-001", "--section", "Summary"]),
    ("body.sections", ["edit", "ZZ-001", "--section", "Summary",
                       "--append", "more"]),
    ("body.sections", ["note", "ZZ-001", "a note"]),
    ("body.sections", ["create", "sectioned probe", "bug", "low",
                       "--repo", "proj", "--set-section", "Summary=Pitch."]),
    # IM-316: the file-sourced seed addresses sections the same way.
    ("body.sections", ["create", "file-seeded probe", "bug", "low",
                       "--repo", "proj", "--set-section-file",
                       "Summary=@SEED@"]),
)

# Verbs on the required core: they need no named capability, so they run
# on a backend that supports none of them.
CORE = (
    ["create", "third probe", "bug", "low", "--repo", "proj"],
    ["create", "verbatim probe", "bug", "low", "--repo", "proj",
     "--from-file", "@BODY@"],
    ["list"],
    ["search", "probe"],
    ["index"],
    ["show", "ZZ-001"],
    ["dep", "list", "ZZ-001"],
    ["capabilities"],
)


class _GapCase(unittest.TestCase):
    """A fresh copy of one template store per test, served by GapBackend."""

    @classmethod
    def setUpClass(cls):
        cls.root = Path(tempfile.mkdtemp(prefix="im304-caps-"))
        cls.template = cls.root / "template"
        cls.template.mkdir()
        _git(cls.template, "init", "-q")
        _git(cls.template, "config", "user.email", FIXTURE_EMAIL)
        _git(cls.template, "config", "user.name", "fixture")
        (cls.template / ".repos").write_text("proj:ZZ\n")
        (cls.template / ".gitignore").write_text(".locks/\n")
        _git(cls.template, "add", ".repos", ".gitignore")
        _git(cls.template, "commit", "-q", "-m", "init store")
        cwd = cls.root / "elsewhere"
        cwd.mkdir()
        cls.cwd = cwd
        cls.seed = cls.root / "seed-body.md"
        cls.seed.write_text("Seeded from a file.\n")

        def cli(*argv):
            subprocess.run(
                [sys.executable, str(ISSUE_CLI), *argv, "--store",
                 str(cls.template)],
                cwd=str(cwd), env=_clean_env(), check=True,
                capture_output=True)

        cli("create", "first probe", "feature", "high", "--repo", "proj")
        cli("create", "second probe", "bug", "low", "--repo", "proj")
        cli("create", "claimed probe", "bug", "low", "--repo", "proj")
        cli("dep", "add", "ZZ-002", "related:ZZ-001")
        # ZZ-003 holds a live lease at generation 1.
        cli("start", "ZZ-003", "--claim", "actor-a")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.root, ignore_errors=True)

    def setUp(self):
        self.store = Path(tempfile.mkdtemp(prefix="store-", dir=self.root))
        shutil.rmtree(self.store)
        shutil.copytree(self.template, self.store)
        self.addCleanup(shutil.rmtree, self.store, True)

    def head(self):
        return (_git(self.store, "rev-parse", "HEAD").strip(),
                _git(self.store, "status", "--porcelain"))

    def run_cli(self, argv, declared):
        """Run the dispatcher in-process against a GapBackend.

        Returns ``(exit_code, stdout, stderr)``.
        """
        store = self.store
        argv = [a.replace("@SEED@", str(self.seed)) for a in argv]

        class _Backend(GapBackend):
            pass

        _Backend.declared = dict(declared)

        def _open(anchor=None, cli_store=None):
            return _Backend(store, None)

        out, err = io.StringIO(), io.StringIO()
        prev = os.getcwd()
        os.chdir(str(self.cwd))
        try:
            with mock.patch.object(backend, "open_backend", _open), \
                    mock.patch.dict(os.environ,
                                    {"ISSUE_STORE_ROOT": str(store)}), \
                    contextlib.redirect_stdout(out), \
                    contextlib.redirect_stderr(err):
                try:
                    rc = DISPATCHER.main(list(argv))
                except SystemExit as e:
                    rc = e.code
        finally:
            os.chdir(prev)
        return rc, out.getvalue(), err.getvalue()


class TableTests(unittest.TestCase):
    """The one table, and the two functions that read it."""

    def test_local_backend_declares_every_capability_enforced(self):
        be = backend_local.LocalBackend(None, None)
        self.assertEqual(
            backend.strengths(be),
            [(name, backend.ENFORCED) for name in backend.CAPABILITIES])

    def test_one_capability_per_dependency_kind(self):
        import deps
        self.assertEqual(
            [n for n in backend.CAPABILITIES if n.startswith("deps.")],
            [backend.dep_capability(k) for k in deps.IM_DEP_KINDS])

    def test_every_capability_has_a_summary(self):
        for name in backend.CAPABILITIES:
            self.assertTrue(backend.CAPABILITY_SUMMARY[name].strip(), name)

    def test_every_capability_is_exercised_by_a_verb(self):
        self.assertEqual({cap for cap, _ in NEEDS},
                         set(backend.CAPABILITIES))

    def _be(self, declared):
        be = GapBackend(None, None)
        be.capabilities = lambda: declared
        return be

    def test_a_declaration_missing_a_capability_is_refused(self):
        declared = {n: backend.ENFORCED for n in backend.CAPABILITIES[1:]}
        with self.assertRaises(ValueError):
            backend.strengths(self._be(declared))

    def test_a_declaration_naming_an_unknown_capability_is_refused(self):
        declared = {n: backend.ENFORCED for n in backend.CAPABILITIES}
        declared["made.up"] = backend.ENFORCED
        with self.assertRaises(ValueError):
            backend.strengths(self._be(declared))

    def test_a_declaration_with_an_illegal_strength_is_refused(self):
        declared = {n: backend.ENFORCED for n in backend.CAPABILITIES}
        declared["history.at"] = "mostly"
        with self.assertRaises(ValueError):
            backend.strengths(self._be(declared))

    def test_check_reports_advisory_in_table_order(self):
        be = GapBackend(None, None)
        be.declared = {"history.at": backend.ADVISORY,
                       "write.conditional": backend.ADVISORY,
                       "claim.lease": backend.ADVISORY}
        self.assertEqual(
            backend.check_capabilities(
                be, ["history.at", "write.conditional", "body.sections"]),
            ["write.conditional", "history.at"])

    def test_check_refuses_the_first_unsupported_in_table_order(self):
        be = GapBackend(None, None)
        be.declared = {"history.at": backend.UNSUPPORTED,
                       "claim.lease": backend.UNSUPPORTED}
        with self.assertRaises(errors.CapabilityUnsupportedError) as ctx:
            backend.check_capabilities(be, ["history.at", "claim.lease"])
        self.assertEqual(ctx.exception.capability, "claim.lease")
        self.assertEqual(ctx.exception.backend, "gap")
        self.assertEqual(ctx.exception.exit_code, errors.EXIT_PRECONDITION)

    def test_check_rejects_an_unknown_need(self):
        with self.assertRaises(KeyError):
            backend.check_capabilities(GapBackend(None, None), ["made.up"])

    def test_no_needs_never_refuses(self):
        be = GapBackend(None, None)
        be.declared = {n: backend.UNSUPPORTED for n in backend.CAPABILITIES}
        self.assertEqual(backend.check_capabilities(be, ()), [])


class RefusalTests(_GapCase):
    """An unsupported capability is a loud, branchable refusal."""

    def test_every_affected_verb_refuses_in_both_stderr_shapes(self):
        for capability, argv in NEEDS:
            declared = {capability: backend.UNSUPPORTED}
            for json_mode in (False, True):
                full = argv + (["--json"] if json_mode else [])
                with self.subTest(capability=capability, argv=" ".join(full)):
                    before = self.head()
                    rc, out, err = self.run_cli(full, declared)
                    self.assertEqual(rc, errors.EXIT_PRECONDITION, err)
                    self.assertEqual(out, "", "a refusal emits no result")
                    line = err.strip().splitlines()[-1]
                    if json_mode:
                        payload = json.loads(line)
                        self.assertEqual(payload["exit"], 1)
                        self.assertEqual(payload["error"],
                                         "precondition-failed")
                        self.assertEqual(payload["reason"],
                                         "capability-unsupported")
                        self.assertEqual(payload["capability"], capability)
                        self.assertEqual(payload["backend"], "gap")
                    else:
                        self.assertIn("error=precondition-failed", line)
                        self.assertIn("reason=capability-unsupported", line)
                        self.assertIn(f"capability={capability}", line)
                        self.assertIn("backend=gap", line)
                    self.assertEqual(self.head(), before,
                                     "a refused verb wrote to the store")

    def test_core_verbs_run_with_every_capability_unsupported(self):
        declared = {n: backend.UNSUPPORTED for n in backend.CAPABILITIES}
        body = self.root / "verbatim-body.md"
        body.write_text("## Summary\n\nVerbatim body.\n")
        for argv in CORE:
            argv = [str(body) if a == "@BODY@" else a for a in argv]
            with self.subTest(argv=" ".join(argv)):
                rc, _out, err = self.run_cli(argv + ["--json"], declared)
                self.assertEqual(rc, 0, err)
                self.assertNotIn("capability-unsupported", err)

    def test_auto_reap_is_skipped_not_refused_without_leases(self):
        """`ready` without --actor does not need the lease; its
        opportunistic reap must not write on a backend that has none."""
        _git(self.store, "config", "user.email", FIXTURE_EMAIL)
        _git(self.store, "config", "user.name", "fixture")
        path = self.store / "ZZ" / "ZZ-003.md"
        text = path.read_text()
        import re
        text = re.sub(r"lease_until: \S+", "lease_until: 2001-01-01T00:00:00Z",
                      text)
        path.write_text(text)
        _git(self.store, "commit", "-q", "-am", "expire the lease")
        before = self.head()
        rc, out, err = self.run_cli(
            ["ready", "--json"], {"claim.lease": backend.UNSUPPORTED})
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.head(), before)
        self.assertIn("claim:", path.read_text())


class AdvisoryTests(_GapCase):
    """An advisory capability runs, and the result says so."""

    def _document(self, out):
        doc = json.loads(out)
        return doc[0] if isinstance(doc, list) else doc

    def test_every_affected_verb_succeeds_and_reports_it(self):
        for capability, argv in NEEDS:
            with self.subTest(capability=capability, argv=" ".join(argv)):
                self.setUp()
                rc, out, err = self.run_cli(
                    argv + ["--json"], {capability: backend.ADVISORY})
                self.assertEqual(rc, 0, err)
                self.assertIn(capability, self._document(out)["advisory"])

    def test_advisory_lists_only_what_the_invocation_needed(self):
        declared = {n: backend.ADVISORY for n in backend.CAPABILITIES}
        rc, out, err = self.run_cli(
            ["dep", "add", "ZZ-002", "blocks:ZZ-001", "--json"], declared)
        self.assertEqual(rc, 0, err)
        self.assertEqual(self._document(out)["advisory"],
                         ["write.conditional", "deps.blocks"])

    def test_full_strength_backend_reports_an_empty_list(self):
        """The key is unconditional: shape is a function of argv."""
        for _capability, argv in NEEDS:
            with self.subTest(argv=" ".join(argv)):
                self.setUp()
                rc, out, err = self.run_cli(argv + ["--json"], {})
                self.assertEqual(rc, 0, err)
                self.assertEqual(self._document(out)["advisory"], [])

    def test_whole_file_show_and_dep_list_carry_the_key(self):
        declared = {n: backend.ADVISORY for n in backend.CAPABILITIES}
        for argv in (["show", "ZZ-001"], ["dep", "list", "ZZ-002"]):
            with self.subTest(argv=" ".join(argv)):
                rc, out, err = self.run_cli(argv + ["--json"], declared)
                self.assertEqual(rc, 0, err)
                self.assertEqual(self._document(out)["advisory"], [])

    def test_advisory_sits_beside_store(self):
        for _capability, argv in NEEDS:
            with self.subTest(argv=" ".join(argv)):
                self.setUp()
                _rc, out, _err = self.run_cli(argv + ["--json"], {})
                keys = list(self._document(out))
                if "store" in keys:
                    self.assertEqual(keys[keys.index("store") + 1],
                                     "advisory")


class DiscoveryReadTests(_GapCase):
    """`issue capabilities` prints the declaration from the same table."""

    DECLARED = {"write.conditional": backend.ADVISORY,
                "history.search": backend.UNSUPPORTED}

    def expected(self):
        out = {n: backend.ENFORCED for n in backend.CAPABILITIES}
        out.update(self.DECLARED)
        return out

    def test_json_names_the_backend_and_every_capability_in_order(self):
        rc, out, err = self.run_cli(["capabilities", "--json"], self.DECLARED)
        self.assertEqual(rc, 0, err)
        doc = json.loads(out)
        self.assertEqual(list(doc), ["backend", "store", "capabilities"])
        self.assertEqual(doc["backend"], "gap")
        self.assertEqual(doc["store"], str(self.store))
        self.assertEqual([r["capability"] for r in doc["capabilities"]],
                         list(backend.CAPABILITIES))
        self.assertEqual({r["capability"]: r["strength"]
                          for r in doc["capabilities"]}, self.expected())
        for row in doc["capabilities"]:
            self.assertEqual(row["summary"],
                             backend.CAPABILITY_SUMMARY[row["capability"]])

    def test_text_is_tsv_in_table_order(self):
        rc, out, err = self.run_cli(["capabilities"], self.DECLARED)
        self.assertEqual(rc, 0, err)
        rows = [line.split("\t") for line in out.splitlines()]
        self.assertEqual([r[0] for r in rows], list(backend.CAPABILITIES))
        self.assertEqual({r[0]: r[1] for r in rows}, self.expected())

    def test_field_selection_projects_each_row(self):
        rc, out, err = self.run_cli(
            ["capabilities", "--json", "strength,capability"], self.DECLARED)
        self.assertEqual(rc, 0, err)
        doc = json.loads(out)
        self.assertEqual(doc["backend"], "gap")
        for row in doc["capabilities"]:
            self.assertEqual(list(row), ["strength", "capability"])

    def test_unknown_field_is_a_branchable_usage_error(self):
        rc, out, err = self.run_cli(
            ["capabilities", "--json", "nope"], self.DECLARED)
        self.assertEqual(rc, errors.EXIT_USAGE)
        self.assertEqual(out, "")
        self.assertEqual(json.loads(err.strip().splitlines()[-1])["reason"],
                         "bad-json-field")

    def test_the_read_and_the_refusal_agree(self):
        """What the read calls unsupported is exactly what refuses."""
        rc, out, _err = self.run_cli(["capabilities", "--json"], self.DECLARED)
        unsupported = [r["capability"] for r in json.loads(out)["capabilities"]
                       if r["strength"] == backend.UNSUPPORTED]
        self.assertEqual(unsupported, ["history.search"])
        rc, _out, err = self.run_cli(
            ["history", "search", "probe", "--json"], self.DECLARED)
        self.assertEqual(rc, 1)
        self.assertEqual(
            json.loads(err.strip().splitlines()[-1])["capability"],
            "history.search")

    def test_answerable_with_no_usable_store(self):
        """The real CLI, no store anywhere: the read still answers."""
        empty = Path(tempfile.mkdtemp(prefix="nostore-", dir=self.root))
        r = subprocess.run(
            [sys.executable, str(ISSUE_CLI), "capabilities", "--json"],
            cwd=str(empty), env=_clean_env(), capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        doc = json.loads(r.stdout)
        self.assertEqual(doc["backend"], "local")
        self.assertEqual({row["strength"] for row in doc["capabilities"]},
                         {backend.ENFORCED})


if __name__ == "__main__":
    unittest.main()
