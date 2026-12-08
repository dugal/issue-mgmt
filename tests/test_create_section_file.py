#!/usr/bin/env python3
"""IM-316: `issue create --set-section-file NAME=PATH` seeds a section body
from a file or stdin, and `issue edit --add-section NAME --body-file PATH`
adds one the same way.

Driven through the real dispatcher in a subprocess against a throwaway
store; ISSUE_STORE_ROOT is dropped from the child environment and every
store is passed with --store, so the operator's store is never the target.

Run:
    python3 -m unittest tests.test_create_section_file -v
"""

import json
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

from fixture_identity import FIXTURE_EMAIL  # noqa: E402

import frontmatter  # noqa: E402

ISSUE = REPO_ROOT / "scripts" / "issue"

# Multi-line, quote- and apostrophe-bearing, with a list and a fenced
# heading -- the shell-hostile shape agents actually write.
HOSTILE = (
    "It's the agent's \"best\" guess -- don't trust it.\n"
    "\n"
    "- a 'single' and a `tick`\n"
    "- $HOME and \\backslash\n"
    "\n"
    "```markdown\n"
    "## fenced, so content\n"
    "```\n"
)


def _git(cwd, *args):
    subprocess.run(["git", "-C", str(cwd), *args], check=True,
                   capture_output=True)


class _StoreCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="im316-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.store = self.tmp / "store"
        self.store.mkdir()
        _git(self.store, "init", "-q")
        _git(self.store, "config", "user.email", FIXTURE_EMAIL)
        _git(self.store, "config", "user.name", "fixture")
        (self.store / ".repos").write_text("proj:ZZ\n")
        (self.store / ".gitignore").write_text(".locks/\n")
        _git(self.store, "add", ".repos", ".gitignore")
        _git(self.store, "commit", "-q", "-m", "init store")
        self.cwd = self.tmp / "elsewhere"
        self.cwd.mkdir()
        self.env = dict(os.environ)
        for k in ("ISSUE_STORE_ROOT", "ISSUE_MGMT_NO_AUTOCOMMIT",
                  "ISSUE_MGMT_ROOT"):
            self.env.pop(k, None)
        self.env["HOME"] = str(self.tmp)

    def cli(self, *argv, stdin=b""):
        return subprocess.run(
            [sys.executable, str(ISSUE), *argv, "--store", str(self.store)],
            cwd=str(self.cwd), env=self.env, input=stdin,
            capture_output=True)

    def create(self, *argv, stdin=b""):
        return self.cli("create", "probe", "feature", "low", "--repo", "proj",
                        *argv, stdin=stdin)

    def body(self, issue_id="ZZ-001"):
        text = (self.store / "ZZ" / f"{issue_id}.md").read_text(
            encoding="utf-8")
        return text.split("---", 2)[2]

    def section(self, name, issue_id="ZZ-001"):
        """The section's body lines (heading excluded), as one string."""
        body = self.body(issue_id)
        _heading, start, end = frontmatter.find_section(body, name)
        return "".join(body.splitlines(keepends=True)[start:end])

    def write(self, name, text):
        p = self.tmp / name
        p.write_bytes(text.encode("utf-8"))
        return str(p)

    def head(self):
        return subprocess.run(
            ["git", "-C", str(self.store), "rev-parse", "HEAD"],
            check=True, capture_output=True, text=True).stdout.strip()


class CreateSetSectionFileTests(_StoreCase):

    def test_path_form_seeds_section_byte_exactly(self):
        path = self.write("summary.md", HOSTILE)
        r = self.create("--set-section-file", f"Summary={path}")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.section("Summary"),
                         self._inline_reference(HOSTILE))

    def _inline_reference(self, text):
        """The section an inline --set-section of TEXT renders to."""
        r = self.cli("create", "ref", "feature", "low", "--repo", "proj",
                     "--set-section", f"Summary={text}")
        self.assertEqual(r.returncode, 0, r.stderr)
        ids = sorted(p.stem for p in (self.store / "ZZ").glob("ZZ-*.md"))
        return self.section("Summary", ids[-1])

    def test_path_form_content_survives_intact(self):
        path = self.write("summary.md", HOSTILE)
        r = self.create("--set-section-file", f"Summary={path}")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(HOSTILE.rstrip("\n"), self.section("Summary"))

    def test_stdin_form_seeds_section(self):
        r = self.create("--set-section-file", "Summary=-",
                        stdin=HOSTILE.encode("utf-8"))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(HOSTILE.rstrip("\n"), self.section("Summary"))

    def test_template_sections_are_kept(self):
        path = self.write("design.md", "A design.\n")
        r = self.create("--set-section-file", f"Design={path}")
        self.assertEqual(r.returncode, 0, r.stderr)
        names = frontmatter.list_section_names(self.body())
        self.assertIn("Implementation Notes", names)
        self.assertEqual(names[-1], "Design")

    def test_seeds_interleave_in_argv_order(self):
        a = self.write("a.md", "from file A\n")
        r = self.create("--set-section", "Zeta=inline Z",
                        "--set-section-file", f"Alpha={a}",
                        "--set-section", "Mid=inline M", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        names = frontmatter.list_section_names(self.body())
        self.assertEqual(names[-3:], ["Zeta", "Alpha", "Mid"])
        self.assertEqual(json.loads(r.stdout)["sections_applied"],
                         ["Zeta", "Alpha", "Mid"])

    def test_stdin_named_twice_is_refused_before_any_write(self):
        before = self.head()
        r = self.create("--set-section-file", "Summary=-",
                        "--set-section-file", "Design=-", "--json",
                        stdin=b"x\n")
        self.assertEqual(r.returncode, 2)
        self.assertIn(b"stdin already consumed", r.stderr)
        self.assertEqual(self.head(), before)

    def test_exclusive_with_from_file(self):
        path = self.write("s.md", "x\n")
        r = self.create("--set-section-file", f"Summary={path}",
                        "--from-file", path, "--json")
        self.assertEqual(r.returncode, 2)
        payload = json.loads(r.stderr.decode().strip().splitlines()[-1])
        self.assertEqual(payload["reason"], "conflicting-flags")
        self.assertIn("--set-section-file", payload["flags"])

    def test_inline_exclusion_message_unchanged(self):
        path = self.write("s.md", "x\n")
        r = self.create("--set-section", "Summary=x", "--from-file", path)
        self.assertEqual(r.returncode, 2)
        self.assertIn(b"--set-section and --from-file are mutually exclusive",
                      r.stderr)

    def test_missing_equals_is_a_usage_error(self):
        r = self.create("--set-section-file", "Summary")
        self.assertEqual(r.returncode, 2)
        self.assertIn(b"NAME=PATH", r.stderr)

    def test_unreadable_path_exits_1(self):
        r = self.create("--set-section-file", "Summary=/no/such/file",
                        "--json")
        self.assertEqual(r.returncode, 1)
        payload = json.loads(r.stderr.decode().strip().splitlines()[-1])
        self.assertEqual(payload["reason"], "unreadable-file")

    def test_escaping_header_in_file_is_refused(self):
        path = self.write("bad.md", "intro\n## Escaped\n")
        r = self.create("--set-section-file", f"Summary={path}", "--json")
        self.assertEqual(r.returncode, 2)
        payload = json.loads(r.stderr.decode().strip().splitlines()[-1])
        self.assertEqual(payload["reason"], "escaping-header")
        self.assertFalse((self.store / "ZZ").exists())
        # IM-344: create's own sibling remedy first, then the demote remedy.
        text = r.stderr.decode()
        self.assertIn("--set-section-file NAME=PATH", text)
        self.assertIn("--set-section NAME=TEXT", text)
        self.assertLess(text.index("--set-section-file NAME=PATH"),
                        text.index("demote"))

    def test_help_states_from_file_replaces_whole_body(self):
        r = subprocess.run([sys.executable, str(ISSUE), "create", "--help"],
                           env=self.env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0)
        self.assertIn("--set-section-file NAME=PATH", r.stdout)
        self.assertIn("WHOLE issue body", r.stdout)
        self.assertIn("no template section", r.stdout)


class EditAddSectionBodyFileTests(_StoreCase):

    def setUp(self):
        super().setUp()
        r = self.create()
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_edit_escaping_header_names_edit_remedy(self):
        # IM-344: edit spells the sibling remedy with its own flags.
        r = self.cli("edit", "ZZ-001", "--section", "Summary",
                     "--append", "x\n## Approach\n", "--json")
        self.assertEqual(r.returncode, 2)
        text = r.stderr.decode()
        self.assertIn("escaping-header", text)
        self.assertIn("--add-section NAME --body-file PATH", text)
        self.assertLess(text.index("--add-section NAME"),
                        text.index("demote"))
        self.assertNotIn("--set-section-file", text)

    def test_path_form_adds_section_with_content(self):
        path = self.write("d.md", HOSTILE)
        r = self.cli("edit", "ZZ-001", "--add-section", "Design",
                     "--body-file", path)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(HOSTILE.rstrip("\n"), self.section("Design"))

    def test_stdin_form_matches_inline_body(self):
        r = self.cli("edit", "ZZ-001", "--add-section", "FromStdin",
                     "--body-file", "-", stdin=HOSTILE.encode("utf-8"))
        self.assertEqual(r.returncode, 0, r.stderr)
        r = self.cli("edit", "ZZ-001", "--add-section", "Inline",
                     "--body", HOSTILE)
        self.assertEqual(r.returncode, 0, r.stderr)
        # The trailing blank separator differs only by position (one
        # section is last); the content is byte-identical.
        self.assertEqual(self.section("FromStdin").rstrip("\n"),
                         self.section("Inline").rstrip("\n"))

    def test_body_and_body_file_together_exit_2(self):
        path = self.write("d.md", "x\n")
        r = self.cli("edit", "ZZ-001", "--add-section", "Design",
                     "--body", "x", "--body-file", path)
        self.assertEqual(r.returncode, 2)
        self.assertIn(b"already has --body", r.stderr)

    def test_stdin_shared_with_replace_file_exits_2(self):
        r = self.cli("edit", "ZZ-001", "--section", "Summary",
                     "--replace-file", "-", "--add-section", "Design",
                     "--body-file", "-", stdin=b"x\n")
        self.assertEqual(r.returncode, 2)
        self.assertIn(b"stdin already consumed", r.stderr)


if __name__ == "__main__":
    unittest.main()
