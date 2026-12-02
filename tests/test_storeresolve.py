#!/usr/bin/env python3
"""Unit tests for lib/storeresolve.py (IM-280).

storeresolve is the one store-root resolution chain: the 5-step precedence
(--store -> ISSUE_STORE_ROOT -> .backend descriptor -> sentinel -> None,
the descriptor leg added by IM-303) that common.py, create.py,
ready.py, and editcore.py all delegate to, plus the shared config-file
reader the three deviating admin verbs (init-project, migrate, snapshot)
consume.

Run:
    python3 -m unittest tests.test_storeresolve -v
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "lib"))

import errors  # noqa: E402
import storeresolve  # noqa: E402


class ResolveStoreRootTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.anchor = self.tmp / ".issues"
        self.anchor.mkdir()
        self._saved_env = os.environ.get("ISSUE_STORE_ROOT")
        os.environ.pop("ISSUE_STORE_ROOT", None)

    def tearDown(self):
        if self._saved_env is None:
            os.environ.pop("ISSUE_STORE_ROOT", None)
        else:
            os.environ["ISSUE_STORE_ROOT"] = self._saved_env
        self._tmp.cleanup()

    def test_cli_store_wins_over_env_and_sentinel(self):
        os.environ["ISSUE_STORE_ROOT"] = "/env/store"
        (self.anchor / ".migrated-to-store").write_text("/sentinel/store\n")
        self.assertEqual(
            storeresolve.resolve_store_root(self.anchor, "/flag/store"),
            Path("/flag/store"),
        )

    def test_env_wins_over_sentinel(self):
        os.environ["ISSUE_STORE_ROOT"] = "/env/store"
        (self.anchor / ".migrated-to-store").write_text("/sentinel/store\n")
        self.assertEqual(
            storeresolve.resolve_store_root(self.anchor, None),
            Path("/env/store"),
        )

    def test_sentinel_payload_is_trimmed(self):
        (self.anchor / ".migrated-to-store").write_text(
            "  /sentinel/store  \n"
        )
        self.assertEqual(
            storeresolve.resolve_store_root(self.anchor, None),
            Path("/sentinel/store"),
        )

    def test_none_when_nothing_resolves(self):
        self.assertIsNone(storeresolve.resolve_store_root(self.anchor, None))

    def test_each_leg_expands_tilde(self):
        self.assertEqual(
            storeresolve.resolve_store_root(self.anchor, "~/flag-store"),
            Path.home() / "flag-store",
        )
        os.environ["ISSUE_STORE_ROOT"] = "~/env-store"
        self.assertEqual(
            storeresolve.resolve_store_root(self.anchor, None),
            Path.home() / "env-store",
        )
        os.environ.pop("ISSUE_STORE_ROOT", None)
        (self.anchor / ".migrated-to-store").write_text("~/sentinel-store\n")
        self.assertEqual(
            storeresolve.resolve_store_root(self.anchor, None),
            Path.home() / "sentinel-store",
        )


class CorruptSentinelTests(unittest.TestCase):
    """A present-but-empty sentinel is corrupt routing state (IM-294).

    ``Path('')`` is ``Path('.')``, so silently accepting an empty payload
    rerouted the store root to the current directory; the chain now fails
    loud naming the sentinel path.
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.anchor = self.tmp / ".issues"
        self.anchor.mkdir()
        self.sentinel = self.anchor / ".migrated-to-store"
        self._saved_env = os.environ.get("ISSUE_STORE_ROOT")
        os.environ.pop("ISSUE_STORE_ROOT", None)

    def tearDown(self):
        if self._saved_env is None:
            os.environ.pop("ISSUE_STORE_ROOT", None)
        else:
            os.environ["ISSUE_STORE_ROOT"] = self._saved_env
        self._tmp.cleanup()

    def test_empty_sentinel_raises_corrupt_sentinel(self):
        self.sentinel.write_text("")
        with self.assertRaises(errors.PreconditionError) as ctx:
            storeresolve.resolve_store_root(self.anchor, None)
        err = ctx.exception
        self.assertEqual(err.fields.get("reason"), "corrupt-sentinel")
        self.assertEqual(err.fields.get("sentinel"), str(self.sentinel))
        self.assertEqual(err.exit_code, 1)

    def test_whitespace_only_sentinel_raises_corrupt_sentinel(self):
        self.sentinel.write_text("  \n\t\n")
        with self.assertRaises(errors.PreconditionError) as ctx:
            storeresolve.resolve_store_root(self.anchor, None)
        self.assertEqual(
            ctx.exception.fields.get("reason"), "corrupt-sentinel"
        )

    def test_flag_leg_short_circuits_a_corrupt_sentinel(self):
        self.sentinel.write_text("")
        self.assertEqual(
            storeresolve.resolve_store_root(self.anchor, "/flag/store"),
            Path("/flag/store"),
        )

    def test_env_leg_short_circuits_a_corrupt_sentinel(self):
        self.sentinel.write_text("")
        os.environ["ISSUE_STORE_ROOT"] = "/env/store"
        self.assertEqual(
            storeresolve.resolve_store_root(self.anchor, None),
            Path("/env/store"),
        )

    def test_read_sentinel_payload_returns_trimmed_payload(self):
        self.sentinel.write_text("  /sentinel/store  \n")
        self.assertEqual(
            storeresolve.read_sentinel_payload(self.sentinel),
            "/sentinel/store",
        )


class BackendDescriptorTests(unittest.TestCase):
    """The per-repo ``.issues/.backend`` descriptor leg (IM-303).

    One line, ``<backend>:<locator>``. It sits between the env leg and the
    sentinel; only ``fs:`` resolves in this release; empty or malformed is
    corrupt routing state; any other scheme is ``unknown-backend``.
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.anchor = self.tmp / ".issues"
        self.anchor.mkdir()
        self.descriptor = self.anchor / ".backend"
        self.sentinel = self.anchor / ".migrated-to-store"
        self._saved_env = os.environ.get("ISSUE_STORE_ROOT")
        os.environ.pop("ISSUE_STORE_ROOT", None)

    def tearDown(self):
        if self._saved_env is None:
            os.environ.pop("ISSUE_STORE_ROOT", None)
        else:
            os.environ["ISSUE_STORE_ROOT"] = self._saved_env
        self._tmp.cleanup()

    def resolve(self, cli_store=None):
        return storeresolve.resolve_store_root(self.anchor, cli_store)

    def assert_refused(self, reason, **fields):
        with self.assertRaises(errors.PreconditionError) as ctx:
            self.resolve()
        err = ctx.exception
        self.assertEqual(err.exit_code, errors.EXIT_PRECONDITION)
        self.assertEqual(err.fields.get("reason"), reason)
        self.assertEqual(err.fields.get("descriptor"), str(self.descriptor))
        for k, v in fields.items():
            self.assertEqual(err.fields.get(k), v)
        return err

    # --- resolution ---------------------------------------------------

    def test_fs_descriptor_resolves(self):
        self.descriptor.write_text("fs:/desc/store\n")
        self.assertEqual(self.resolve(), Path("/desc/store"))

    def test_fs_descriptor_is_trimmed_and_tolerates_blank_lines(self):
        self.descriptor.write_text("\n  fs: /desc/store  \n\n")
        self.assertEqual(self.resolve(), Path("/desc/store"))

    def test_fs_locator_keeps_later_colons(self):
        self.descriptor.write_text("fs:/a:b/store\n")
        self.assertEqual(self.resolve(), Path("/a:b/store"))

    def test_fs_locator_expands_tilde(self):
        self.descriptor.write_text("fs:~/desc-store\n")
        self.assertEqual(self.resolve(), Path.home() / "desc-store")

    def test_descriptor_outranks_sentinel(self):
        self.descriptor.write_text("fs:/desc/store\n")
        self.sentinel.write_text("/sentinel/store\n")
        self.assertEqual(self.resolve(), Path("/desc/store"))

    def test_descriptor_present_means_sentinel_is_not_read(self):
        # An empty sentinel beside a good descriptor is never reached.
        self.descriptor.write_text("fs:/desc/store\n")
        self.sentinel.write_text("")
        self.assertEqual(self.resolve(), Path("/desc/store"))

    def test_env_outranks_descriptor(self):
        self.descriptor.write_text("fs:/desc/store\n")
        os.environ["ISSUE_STORE_ROOT"] = "/env/store"
        self.assertEqual(self.resolve(), Path("/env/store"))

    def test_flag_outranks_descriptor(self):
        self.descriptor.write_text("fs:/desc/store\n")
        os.environ["ISSUE_STORE_ROOT"] = "/env/store"
        self.assertEqual(self.resolve("/flag/store"), Path("/flag/store"))

    def test_env_and_flag_short_circuit_a_corrupt_descriptor(self):
        self.descriptor.write_text("")
        self.assertEqual(self.resolve("/flag/store"), Path("/flag/store"))
        self.descriptor.write_text("github:owner/repo\n")
        os.environ["ISSUE_STORE_ROOT"] = "/env/store"
        self.assertEqual(self.resolve(), Path("/env/store"))

    def test_sentinel_only_project_is_unchanged(self):
        self.sentinel.write_text("/sentinel/store\n")
        self.assertEqual(self.resolve(), Path("/sentinel/store"))
        self.assertEqual(storeresolve.project_store_root(self.anchor),
                         Path("/sentinel/store"))

    def test_neither_file_is_legacy(self):
        self.assertIsNone(self.resolve())
        self.assertFalse(storeresolve.has_project_routing(self.anchor))

    def test_has_project_routing_sees_either_file(self):
        self.descriptor.write_text("fs:/x\n")
        self.assertTrue(storeresolve.has_project_routing(self.anchor))
        self.descriptor.unlink()
        self.sentinel.write_text("/x\n")
        self.assertTrue(storeresolve.has_project_routing(self.anchor))

    # --- corrupt descriptor -------------------------------------------

    def test_empty_descriptor_refused(self):
        self.descriptor.write_text("")
        self.assert_refused("corrupt-backend-descriptor")

    def test_whitespace_only_descriptor_refused(self):
        self.descriptor.write_text("  \n\t\n")
        self.assert_refused("corrupt-backend-descriptor")

    def test_empty_descriptor_does_not_fall_through_to_sentinel(self):
        self.descriptor.write_text("")
        self.sentinel.write_text("/sentinel/store\n")
        self.assert_refused("corrupt-backend-descriptor")

    def test_malformed_descriptors_refused(self):
        for text in ("/just/a/path\n",          # no scheme
                     "fs:\n",                   # no locator
                     "fs:   \n",                # blank locator
                     ":/x\n",                   # empty scheme
                     "FS:/x\n",                 # not lowercase
                     "f s:/x\n",                # not a name
                     "fs:/a\nfs:/b\n"):        # two lines
            with self.subTest(text=text):
                self.descriptor.write_text(text)
                err = self.assert_refused("corrupt-backend-descriptor")
                self.assertIn(".backend", err.message)

    # --- unknown backend ----------------------------------------------

    def test_unknown_scheme_refused_naming_the_backend(self):
        self.descriptor.write_text("github:owner/repo\n")
        err = self.assert_refused("unknown-backend", backend="github",
                                  known="fs")
        self.assertIn("github", err.message)

    def test_unknown_scheme_does_not_fall_through_to_sentinel(self):
        self.descriptor.write_text("jira:PROJ\n")
        self.sentinel.write_text("/sentinel/store\n")
        self.assert_refused("unknown-backend", backend="jira")

    def test_unknown_backend_payload_is_branchable(self):
        self.descriptor.write_text("linear:team\n")
        with self.assertRaises(errors.PreconditionError) as ctx:
            self.resolve()
        err = ctx.exception
        line = err.format_stderr("issue show")
        self.assertIn("error=precondition-failed", line)
        self.assertIn("reason=unknown-backend", line)
        self.assertIn("backend=linear", line)
        import json
        obj = json.loads(err.format_stderr("issue show", json_mode=True))
        self.assertEqual(obj["exit"], 1)
        self.assertEqual(obj["reason"], "unknown-backend")
        self.assertEqual(obj["backend"], "linear")
        self.assertEqual(obj["descriptor"], str(self.descriptor))

    def test_read_backend_descriptor_returns_scheme_and_locator(self):
        self.descriptor.write_text("github: owner/repo \n")
        self.assertEqual(
            storeresolve.read_backend_descriptor(self.descriptor),
            ("github", "owner/repo"),
        )


class FindProjectAnchorTests(unittest.TestCase):
    """The one anchor finder (IM-301), pinned against the three copies it
    replaced (cli/common.py, editcore.py, cli/create.py)."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        # resolve(): on macOS the temp dir sits behind the /var symlink.
        self.tmp = Path(self._tmp.name).resolve()
        self._cwd = os.getcwd()
        self._saved = os.environ.pop("ISSUE_MGMT_ROOT", None)

    def tearDown(self):
        os.chdir(self._cwd)
        if self._saved is not None:
            os.environ["ISSUE_MGMT_ROOT"] = self._saved
        self._tmp.cleanup()

    def test_nearest_issues_dir_wins_walking_up(self):
        (self.tmp / "outer" / ".issues").mkdir(parents=True)
        (self.tmp / "outer" / "proj" / ".issues").mkdir(parents=True)
        deep = self.tmp / "outer" / "proj" / "src" / "deep"
        deep.mkdir(parents=True)
        os.chdir(deep)
        self.assertEqual(storeresolve.find_project_anchor(),
                         self.tmp / "outer" / "proj" / ".issues")

    def test_walk_beats_issue_mgmt_root(self):
        (self.tmp / "proj" / ".issues").mkdir(parents=True)
        os.chdir(self.tmp / "proj")
        os.environ["ISSUE_MGMT_ROOT"] = str(self.tmp / "elsewhere")
        self.assertEqual(storeresolve.find_project_anchor(),
                         self.tmp / "proj" / ".issues")

    def test_issue_mgmt_root_returned_even_when_absent(self):
        bare = self.tmp / "bare"
        bare.mkdir()
        os.chdir(bare)
        os.environ["ISSUE_MGMT_ROOT"] = str(self.tmp / "ws")
        self.assertEqual(storeresolve.find_project_anchor(),
                         self.tmp / "ws" / ".issues")

    def test_final_fallback_is_cwd_issues_even_when_absent(self):
        bare = self.tmp / "bare"
        bare.mkdir()
        os.chdir(bare)
        anchor = storeresolve.find_project_anchor()
        self.assertEqual(anchor, bare / ".issues")
        self.assertFalse(anchor.exists())

    def test_symlinked_cwd_yields_the_physical_path(self):
        # The create.py copy did not resolve() the cwd; the shared finder
        # does. os.getcwd() is already physical, so both give this path.
        real = self.tmp / "real"
        (real / ".issues").mkdir(parents=True)
        link = self.tmp / "link"
        link.symlink_to(real)
        os.chdir(link)
        self.assertEqual(storeresolve.find_project_anchor(),
                         real / ".issues")


class ReadConfigStoreRootTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.config = Path(self._tmp.name) / "config"
        self._patch = mock.patch.object(
            storeresolve, "CONFIG_PATH", self.config
        )
        self._patch.start()

    def tearDown(self):
        self._patch.stop()
        self._tmp.cleanup()

    def test_absent_file_returns_none(self):
        self.assertIsNone(storeresolve.read_config_store_root())

    def test_store_root_key_is_read(self):
        self.config.write_text("store_root = /cfg/store\n")
        self.assertEqual(
            storeresolve.read_config_store_root(), "/cfg/store"
        )

    def test_comments_blanks_and_other_keys_are_skipped(self):
        self.config.write_text(
            "# a comment\n\nother = x\nstore_root = /cfg/store\n"
        )
        self.assertEqual(
            storeresolve.read_config_store_root(), "/cfg/store"
        )

    def test_empty_value_returns_none(self):
        self.config.write_text("store_root =\n")
        self.assertIsNone(storeresolve.read_config_store_root())

    def test_unreadable_file_returns_none(self):
        self.config.write_text("store_root = /cfg/store\n")
        with mock.patch.object(
            Path, "read_text", side_effect=OSError("denied")
        ):
            self.assertIsNone(storeresolve.read_config_store_root())


if __name__ == "__main__":
    unittest.main()
