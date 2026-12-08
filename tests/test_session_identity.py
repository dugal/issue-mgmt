"""The state-consuming skills share one session-identity snippet (IM-346).

`/issue-start` records a claim's generation in a session-state file and
`/issue-complete`, `/issue-cancel`, `/issue-block`, and `/issue-edit`'s
guarded paths read it back. Both halves must compute the same actor and
the same path, so they carry one snippet verbatim; these tests pin the
copies together and run the snippet to check what it resolves.
"""

import os
import re
import shutil
import subprocess
import tempfile
import unittest

from fixture_identity import FIXTURE_EMAIL

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKILLS_DIR = os.path.join(REPO_ROOT, "share", "issue-mgmt", "skills")
CANONICAL = "issue-start"
CONSUMERS = ("issue-complete", "issue-cancel", "issue-block", "issue-edit")
FIRST_LINE = "# Session identity -- one snippet, shared by every state-consuming skill."
ACTOR_ARG_LINE = 'ACTOR_ARG=""    # set to the --actor value when one was given'


def read_skill(name):
    with open(os.path.join(SKILLS_DIR, "%s.md" % name)) as f:
        return f.read()


def extract_snippet(text):
    """The snippet: from its marker comment to the SESSION_STATE line."""
    match = re.search(
        r"^%s\n.*?^SESSION_STATE=[^\n]*\n" % re.escape(FIRST_LINE),
        text,
        re.MULTILINE | re.DOTALL,
    )
    return match.group(0) if match else None


def run_snippet(snippet, cwd, actor_arg="", env_actor=None):
    """Evaluate the snippet in bash and print ACTOR and SESSION_STATE."""
    script = snippet.replace(
        ACTOR_ARG_LINE, 'ACTOR_ARG="%s"' % actor_arg
    ) + 'printf "%s\\n%s\\n" "$ACTOR" "$SESSION_STATE"\n'
    env = dict(os.environ)
    env.pop("ISSUE_ACTOR", None)
    if env_actor is not None:
        env["ISSUE_ACTOR"] = env_actor
    out = subprocess.run(
        ["bash", "-c", script], cwd=cwd, env=env,
        capture_output=True, text=True, check=True,
    ).stdout
    actor, state = out.splitlines()
    return actor, state


class TestSnippetIsShared(unittest.TestCase):

    def setUp(self):
        self.snippet = extract_snippet(read_skill(CANONICAL))

    def test_canonical_skill_carries_snippet(self):
        self.assertIsNotNone(self.snippet, "no snippet in %s.md" % CANONICAL)

    def test_consumers_carry_snippet_verbatim(self):
        for name in CONSUMERS:
            with self.subTest(skill=name):
                self.assertEqual(self.snippet, extract_snippet(read_skill(name)))

    def test_no_skill_keys_state_on_worktree_toplevel(self):
        for name in (CANONICAL,) + CONSUMERS:
            with self.subTest(skill=name):
                self.assertNotIn("--show-toplevel", read_skill(name))


class TestSnippetResolution(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.snippet = extract_snippet(read_skill(CANONICAL))
        cls.tmp = tempfile.mkdtemp(prefix="im346-")
        cls.primary = os.path.join(cls.tmp, "repo")
        cls.linked = os.path.join(cls.tmp, "linked")
        git = ["git", "-c", "user.name=t", "-c", "user.email=%s" % FIXTURE_EMAIL]
        subprocess.run(["git", "init", "-q", cls.primary], check=True)
        subprocess.run(git + ["-C", cls.primary, "commit", "-q",
                              "--allow-empty", "-m", "init"], check=True)
        subprocess.run(["git", "-C", cls.primary, "worktree", "add", "-q",
                        cls.linked, "-b", "side"], check=True)
        os.makedirs(os.path.join(cls.primary, "sub"))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_actor_flag_wins_over_env(self):
        actor, _ = run_snippet(self.snippet, self.primary,
                               actor_arg="flag-actor", env_actor="env-actor")
        self.assertEqual("flag-actor", actor)

    def test_env_actor_used_without_flag(self):
        actor, _ = run_snippet(self.snippet, self.primary, env_actor="env-actor")
        self.assertEqual("env-actor", actor)

    def test_ppid_default_without_flag_or_env(self):
        actor, _ = run_snippet(self.snippet, self.primary)
        self.assertRegex(actor, r"^claude-code-\d+$")

    def test_state_file_named_by_actor(self):
        _, state = run_snippet(self.snippet, self.primary, actor_arg="a.IM-1")
        self.assertEqual("a.IM-1.json", os.path.basename(state))

    def test_linked_worktree_resolves_primary_state_file(self):
        _, from_primary = run_snippet(self.snippet, self.primary, actor_arg="a")
        _, from_linked = run_snippet(self.snippet, self.linked, actor_arg="a")
        self.assertEqual(os.path.realpath(from_primary),
                         os.path.realpath(from_linked))

    def test_subdirectory_resolves_absolute_state_path(self):
        _, from_root = run_snippet(self.snippet, self.primary, actor_arg="a")
        _, from_sub = run_snippet(self.snippet,
                                  os.path.join(self.primary, "sub"),
                                  actor_arg="a")
        self.assertTrue(os.path.isabs(from_sub))
        self.assertEqual(from_root, from_sub)

    def test_state_lives_in_git_common_dir(self):
        _, state = run_snippet(self.snippet, self.linked, actor_arg="a")
        self.assertEqual(
            os.path.realpath(os.path.join(self.primary, ".git",
                                          "issue-mgmt-sessions")),
            os.path.realpath(os.path.dirname(state)),
        )


if __name__ == "__main__":
    unittest.main()
