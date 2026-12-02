"""`issue admin init-project` -- register a project into the issue store.

Registers the current git repository into the issue store's project
registry (``<store>/.repos``) under a short uppercase prefix, lazy-seeds
the store template, and writes the project's ``.prefix`` +
``.migrated-to-store`` routing primitives. The arg surface is a normal
argparse subparser since IM-272 (the hand-written ``__doc__`` help and
the ``SURFACE_PARSER`` declaration are retired).
"""

import argparse
import errno
import fcntl
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import errors  # noqa: E402
import migrate as migrate_lib  # noqa: E402
import repo as repo_lib  # noqa: E402
import storeresolve  # noqa: E402

from . import common

PREFIX_RE = re.compile(r"^[A-Z][A-Z0-9]{1,7}$")
RESERVED_PREFIXES = {"ISSUE"}

CONCURRENT_EDIT_EXIT = errors.EXIT_CONCURRENT_EDIT
LOCK_TIMEOUT_SECONDS = 5.0
LOCK_POLL_INTERVAL = 0.05

CONFIG_PATH = storeresolve.CONFIG_PATH


PROG = "issue admin init-project"

_DESCRIPTION = """\
Register a project into the issue store registry.

Registers the current git repository into the issue store's project
registry (`<store>/.repos`) under a short uppercase prefix. After
registration, `issue create` and `issue admin reindex` in store mode resolve
the project's prefix via the registry rather than walking up to a
project-local `.issues/.prefix` file."""

_EPILOG = """\
Store-root resolution order:
  1. --store ROOT
  2. ISSUE_STORE_ROOT environment variable
  3. <anchor>/.issues/.backend descriptor (one line, `fs:<path>`)
  4. <anchor>/.issues/.migrated-to-store sentinel (contents = store root)
  5. Config file ~/.config/issue-mgmt/config, key `store_root`
  6. Interactive prompt (unless --non-interactive). Answer is persisted
     to the config file.

Repo identity:
  Default: basename of the main checkout (the directory containing the
  shared .git), resolved via `git rev-parse --git-common-dir` so
  registration from a linked worktree records the main checkout's name
  rather than the worktree directory.
  Override: --repo NAME.

Prefix derivation when --prefix is not given:
  1. Read <anchor>/.issues/.prefix if present.
  2. Interactive prompt, unless --non-interactive.
  Prefix must match ^[A-Z][A-Z0-9]{1,7}$ and may not be "ISSUE".

Template seeding:
  If `<store>/ISSUE-TEMPLATE.md` is missing, it is copied byte-identically
  from the Homebrew generic (`<brew-prefix>/share/issue-mgmt/ISSUE-TEMPLATE.md`,
  or the dev fallback) before the registry is touched. A one-line notice
  is printed on stderr; subsequent calls are silent.

Sentinel writing:
  After registration, writes `<anchor>/.issues/.migrated-to-store`
  containing the symlink-preserved store root so the new-project
  scaffolding recipe is a single command. Idempotent against a matching
  sentinel; refuses to overwrite a divergent one. Uses the symlink-preserving
  rule (`expanduser().absolute()`, NOT `.resolve()`).

JSON mode (--json): exactly one object on stdout, shape

  {
    "repo": NAME,                  # registry key (the main checkout's basename)
    "prefix": PREFIX,
    "store": PATH,
    "registry": PATH,              # <store>/.repos
    "already_registered": BOOL,    # true on the idempotent re-run path
    "template_seeded": BOOL,       # <store>/ISSUE-TEMPLATE.md was lazy-seeded
    "prefix_file": PATH,           # <anchor>/.issues/.prefix
    "prefix_file_written": BOOL,
    "sentinel": PATH,              # <anchor>/.issues/.migrated-to-store
    "sentinel_written": BOOL
  }

Every key is present on both the first registration and the idempotent
re-run, so output shape is a function of argv alone. The `*_written`
booleans are false when the routing primitive already carried the
expected content. Notices (template-seed, saved store_root) stay on
stderr.

Exit codes:
  0  success (including idempotent "already registered" re-run)
  1  configuration / validation error (see stderr message)
  2  argument/usage error
  3  lock acquisition timeout (`concurrent-edit`; was 17 through v2.4.1)

Examples:
  ISSUE_STORE_ROOT=/path/to/store issue admin init-project --prefix IM
  issue admin init-project --repo my-project --prefix MP --non-interactive
  issue admin init-project --prefix MP --non-interactive --json"""


def die(msg, *, reason, **fields):
    """Raise the branchable refusal; ``run`` renders it (IM-260 C3)."""
    raise errors.PreconditionError(msg, reason=reason, **fields)


def die_store(store_root, detail):
    """Refuse an unusable store through the shared branchable contract.

    IM-252: this verb used to reach `shutil.copyfile` with an unchecked
    store root and exit through a FileNotFoundError traceback, where a
    caller expects a payload it can branch on. Same `reason=` the read
    verbs emit (IM-253), so one rule covers the whole surface.
    """
    raise errors.PreconditionError(detail, reason="store-unresolvable",
                                   store=storeresolve.store_display(store_root))


def read_config_store_root():
    """Shared config reader (``storeresolve``, IM-280); None when absent."""
    return storeresolve.read_config_store_root()


def write_config_store_root(value):
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    existing = []
    found = False
    if CONFIG_PATH.is_file():
        for line in CONFIG_PATH.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if stripped.startswith("store_root") and "=" in stripped:
                existing.append(f"store_root = {value}")
                found = True
            else:
                existing.append(line)
    if not found:
        existing.append(f"store_root = {value}")
    CONFIG_PATH.write_text("\n".join(existing) + "\n", encoding="utf-8")


def git_toplevel():
    try:
        r = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            check=True, capture_output=True, text=True,
        )
    except FileNotFoundError:
        die("git is not installed or not on PATH",
            reason="missing-dependency", dependency="git")
    except subprocess.CalledProcessError:
        die(
            "not inside a git repository. issue-mgmt keys the project "
            "registry on git identity, so a project must be a git repo -- "
            "run 'git init' first (or cd into an existing repository), then "
            "re-run this command.",
            reason="not-a-git-repo",
        )
    return r.stdout.strip()


def resolve_anchor(toplevel):
    """Locate the project's `.issues/` directory. Walks up from cwd to
    toplevel; if none found, returns toplevel (will create on write)."""
    cur = Path.cwd().resolve()
    top = Path(toplevel).resolve()
    while True:
        if (cur / ".issues").is_dir():
            return cur
        if cur == top:
            return top
        if cur.parent == cur:
            return top
        cur = cur.parent


def resolve_store_root(cli_store, anchor, non_interactive):
    """Documented deviation from the shared 5-step chain (IM-280, IM-303).

    This verb runs BEFORE the sentinel exists (the sentinel is its output),
    so after the shared legs it falls through to the per-machine config file
    and, interactively, to a prompt. No Tier-1 verb carries these legs.
    """
    if cli_store:
        return cli_store
    env = os.environ.get("ISSUE_STORE_ROOT")
    if env:
        return env
    if storeresolve.has_project_routing(anchor / ".issues"):
        # The project's own routing -- the .backend descriptor, else the
        # sentinel (IM-303, the shared project_store_root). Corrupt
        # routing state (an empty sentinel, IM-294; an empty or malformed
        # descriptor; an unknown backend) fails loud rather than being
        # skipped toward the config leg: it is not an unconfigured
        # project. Passing --store (or the env var) short-circuits above,
        # and the write path below repairs an empty sentinel.
        return storeresolve.project_store_root(anchor / ".issues")
    cfg = read_config_store_root()
    if cfg:
        return cfg
    if non_interactive:
        die_store(None,
                  "no issue store configured (pass --store ROOT, set "
                  "ISSUE_STORE_ROOT, or set store_root in "
                  f"{CONFIG_PATH})")
    sys.stderr.write(
        "No issue store configured. Enter the path to use as the store root.\n"
        "Store root: "
    )
    sys.stderr.flush()
    # IM-252: EOF or an empty line used to fall through to a synthesized
    # `$HOME/issues-store`, which was then PERSISTED to the config file --
    # a built-in default path, which substrate.store-root-resolution says
    # is never shipped, reached by exactly the `</dev/null` EOF that
    # surface.non-interactive forbids blocking or guessing on. A piped
    # answer is still a real answer, so only the empty read refuses.
    answer = sys.stdin.readline().strip()
    if not answer:
        die_store(None,
                  "no issue store configured (no store root given; pass "
                  "--store ROOT or set ISSUE_STORE_ROOT)")
    write_config_store_root(answer)
    print(f"Saved store_root = {answer} to {CONFIG_PATH}", file=sys.stderr)
    return answer


def validate_prefix(value):
    if not PREFIX_RE.match(value):
        die(f"invalid prefix {value!r}: must match {PREFIX_RE.pattern}",
            reason="invalid-prefix", prefix=value)
    if value in RESERVED_PREFIXES:
        die(f"prefix {value!r} is reserved",
            reason="invalid-prefix", prefix=value)


def derive_prefix(cli_prefix, anchor, non_interactive):
    local_prefix_file = anchor / ".issues" / ".prefix"
    local_prefix = None
    if local_prefix_file.is_file():
        local_prefix = local_prefix_file.read_text(encoding="utf-8").strip() or None

    if cli_prefix and local_prefix and cli_prefix != local_prefix:
        die(
            f"--prefix {cli_prefix!r} disagrees with "
            f"{local_prefix_file} (contains {local_prefix!r})",
            reason="prefix-mismatch",
        )

    chosen = cli_prefix or local_prefix
    if not chosen:
        if non_interactive:
            die("no prefix derivable; pass --prefix or run interactively",
                reason="missing-prefix")
        while True:
            sys.stderr.write(
                "Enter the issue prefix for this project "
                "(uppercase, 2-8 chars, e.g. IM): "
            )
            sys.stderr.flush()
            raw = sys.stdin.readline()
            if raw == "":
                # EOF: an exhausted stream can never answer, and before
                # IM-279 this loop spun on it forever (`continue` on the
                # empty read, which at EOF is empty every time). Distinct
                # from a piped blank line ("\n"), which re-prompts -- a
                # piped answer is still a real answer (Tests 16/18 pin
                # that capability). Same refusal shape as IM-248 and the
                # IM-252 fix one prompt over in resolve_store_root: fail
                # naming the flag that supplies the value, never block.
                err = errors.UsageError(
                    "stdin is exhausted, so the interactive prompt for "
                    "the issue prefix cannot be answered -- pass "
                    "--prefix PREFIX instead",
                    reason="non-interactive-stdin",
                )
                print(err.format_stderr(PROG), file=sys.stderr)
                sys.exit(errors.EXIT_USAGE)
            answer = raw.strip()
            if not answer:
                continue
            if not PREFIX_RE.match(answer) or answer in RESERVED_PREFIXES:
                print(
                    f"  invalid; must match {PREFIX_RE.pattern} "
                    f"and not be in {sorted(RESERVED_PREFIXES)}",
                    file=sys.stderr,
                )
                continue
            chosen = answer
            break

    validate_prefix(chosen)
    return chosen


def parse_registry(path):
    """Return list of (basename, prefix) tuples preserving order, plus
    a set of seen comment/blank line indices for round-tripping."""
    entries = []
    if not path.is_file():
        return entries
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if ":" not in line:
            die(f"malformed registry line in {path}: {raw!r}",
                reason="corrupt-registry", registry=str(path))
        name, _, prefix = line.partition(":")
        entries.append((name.strip(), prefix.strip()))
    return entries


def write_registry_atomic(path, entries):
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = "".join(f"{n}:{p}\n" for n, p in sorted(entries))
    tmp = path.parent / f".{path.name}.tmp.{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(payload)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


# TODO: replace with shared lock helper
class RegistryLock:
    def __init__(self, store_root):
        self.lock_dir = Path(store_root) / ".locks"
        self.lock_path = self.lock_dir / ".repos.lock"
        self.fh = None

    def __enter__(self):
        self.lock_dir.mkdir(parents=True, exist_ok=True)
        self.fh = open(self.lock_path, "a+")
        deadline = time.monotonic() + LOCK_TIMEOUT_SECONDS
        while True:
            try:
                fcntl.flock(self.fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                self.fh.seek(0)
                self.fh.truncate()
                self.fh.write(str(os.getpid()))
                self.fh.flush()
                return self
            except OSError as e:
                if e.errno not in (errno.EWOULDBLOCK, errno.EAGAIN):
                    raise
                if time.monotonic() >= deadline:
                    holder = ""
                    try:
                        self.fh.seek(0)
                        holder = self.fh.read().strip()
                    except OSError:
                        pass
                    self.fh.close()
                    self.fh = None
                    msg = "registry lock timeout"
                    if holder:
                        msg += f" (held by pid {holder})"
                    raise errors.ConcurrentEdit(
                        msg, resource=str(self.lock_path),
                        contender_pid=holder or None)
                time.sleep(LOCK_POLL_INTERVAL)

    def __exit__(self, exc_type, exc, tb):
        if self.fh is not None:
            try:
                fcntl.flock(self.fh.fileno(), fcntl.LOCK_UN)
            finally:
                self.fh.close()
                self.fh = None


def resolve_issue_template():
    """Resolve the canonical Homebrew/dev ISSUE-TEMPLATE.md path or None."""
    prefix = Path(os.path.realpath(sys.argv[0])).parent.parent
    candidates = [
        prefix / "share" / "issue-mgmt" / "ISSUE-TEMPLATE.md",
        prefix / "ISSUE-TEMPLATE.md",
    ]
    for c in candidates:
        if c.is_file():
            return c
    return None


def ensure_store_template(store_root):
    """Lazy-seed `<store>/ISSUE-TEMPLATE.md` from the Homebrew generic when
    absent. Prints a one-line notice on seed; silent when already present.
    No-op when no source template can be located (no shipped install).

    Returns True when this call seeded the template (reported as
    ``template_seeded`` under --json), False otherwise."""
    dest = Path(store_root) / "ISSUE-TEMPLATE.md"
    if dest.exists():
        return False
    src = resolve_issue_template()
    if src is None:
        return False
    shutil.copyfile(src, dest)
    print(
        f"seeded {dest} from {src}",
        file=sys.stderr,
    )
    return True


def ensure_local_prefix_file(anchor, prefix):
    issues_dir = anchor / ".issues"
    issues_dir.mkdir(parents=True, exist_ok=True)
    prefix_file = issues_dir / ".prefix"
    if prefix_file.is_file():
        existing = prefix_file.read_text(encoding="utf-8").strip()
        if existing == prefix:
            return prefix_file, False
        die(
            f"{prefix_file} contains {existing!r}; registry would write "
            f"{prefix!r} -- refusing to overwrite",
            reason="refusing-overwrite", file=str(prefix_file),
        )
    prefix_file.write_text(prefix + "\n", encoding="utf-8")
    return prefix_file, True


def ensure_local_sentinel_file(anchor, store_root):
    """Write `<anchor>/.issues/.migrated-to-store` so the scaffolding recipe
    is one command. Idempotent against a matching sentinel; refuses
    to overwrite a divergent one. Payload uses the symlink-preserving
    rule via `migrate.compute_sentinel_store_path`."""
    issues_dir = anchor / ".issues"
    issues_dir.mkdir(parents=True, exist_ok=True)
    sentinel = issues_dir / ".migrated-to-store"
    expected = str(migrate_lib.compute_sentinel_store_path(store_root))
    if sentinel.is_file():
        existing = sentinel.read_text(encoding="utf-8").strip()
        if existing == expected:
            return sentinel, False
        if not existing:
            # A present-but-empty sentinel routes nowhere, so rewriting it
            # is repair of corrupt state, not overwrite of a divergent
            # route (IM-294) -- and this verb is the recovery the
            # corrupt-sentinel diagnostic names.
            sentinel.write_text(expected + "\n", encoding="utf-8")
            return sentinel, True
        die(
            f"{sentinel} contains {existing!r}; would write {expected!r} "
            f"-- refusing to overwrite a divergent sentinel",
            reason="refusing-overwrite", file=str(sentinel),
        )
    sentinel.write_text(expected + "\n", encoding="utf-8")
    return sentinel, True


def _autocommit_registration(store_root, repo_name, prefix, already):
    """Commit any store changes from this registration.

    `commit_after_write`'s diff-cached check is the no-op gate -- if
    ensure_store_template did not seed and the registry was already
    up-to-date (already-registered path), nothing is staged and no
    commit is made. Catchup-sweep still runs, so unrelated dirty state
    in the store is reconciled before the registration commit lands.
    """
    if os.environ.get("ISSUE_MGMT_NO_AUTOCOMMIT"):
        return
    import concurrency  # noqa: E402
    paths = ["ISSUE-TEMPLATE.md", ".repos"]
    verb = "re-register" if already else "register"
    message = f"{verb} {repo_name}:{prefix}"
    try:
        with concurrency.store_commit_lock(store_root):
            concurrency.catchup_sweep(store_root, exclude=paths)
            concurrency.commit_after_write(store_root, paths, message)
    except concurrency.StoreCommitError as e:
        print(e.format_stderr(PROG), file=sys.stderr)
        sys.exit(errors.EXIT_PRECONDITION)


def _register_project(args):
    toplevel = git_toplevel()
    if args.repo:
        repo_name = args.repo
    else:
        # Resolve via --git-common-dir so registration from a linked
        # worktree records the main checkout's basename, not the
        # worktree directory's name.
        repo_name = repo_lib.resolve_main_basename()
    if not repo_name:
        die("could not derive repo basename", reason="unresolvable-repo")

    anchor = resolve_anchor(toplevel)
    store_root = resolve_store_root(args.store, anchor, args.non_interactive)
    prefix = derive_prefix(args.prefix, anchor, args.non_interactive)

    store_path = Path(store_root)
    if not store_path.is_dir():
        die_store(str(store_path),
                  "issue store root does not exist or is not a directory "
                  "(create it with `issue admin init-store`)")
    registry_path = store_path / ".repos"

    template_seeded = ensure_store_template(store_root)

    already_registered = False
    prefix_file_written = False
    with RegistryLock(store_root):
        entries = parse_registry(registry_path)
        by_name = {n: p for n, p in entries}
        by_prefix = {p: n for n, p in entries}

        if repo_name in by_name and by_name[repo_name] == prefix:
            _, prefix_file_written = ensure_local_prefix_file(anchor, prefix)
            already_registered = True
        elif repo_name in by_name:
            die(
                f"repo {repo_name!r} is already registered with prefix "
                f"{by_name[repo_name]!r}; refusing to re-register as "
                f"{prefix!r}",
                reason="registry-conflict", repo=repo_name,
            )
        elif prefix in by_prefix:
            die(
                f"prefix {prefix!r} is already used by repo "
                f"{by_prefix[prefix]!r}; choose a different prefix",
                reason="registry-conflict", prefix=prefix,
            )
        else:
            entries.append((repo_name, prefix))
            write_registry_atomic(registry_path, entries)

    prefix_file, written_now = ensure_local_prefix_file(anchor, prefix)
    prefix_file_written = prefix_file_written or written_now
    sentinel_path, sentinel_written = ensure_local_sentinel_file(
        anchor, store_root
    )

    _autocommit_registration(store_root, repo_name, prefix, already_registered)

    if getattr(args, "json_mode", False):
        # One JSON document on stdout; the human block is replaced, never
        # duplicated, and the seed/config notices stay on stderr (IM-144).
        json.dump(
            {
                "repo": repo_name,
                "prefix": prefix,
                "store": storeresolve.store_display(store_path),
                "registry": str(registry_path),
                "already_registered": already_registered,
                "template_seeded": template_seeded,
                "prefix_file": str(prefix_file),
                "prefix_file_written": prefix_file_written,
                "sentinel": str(sentinel_path),
                "sentinel_written": sentinel_written,
            },
            sys.stdout,
            indent=2,
            sort_keys=False,
        )
        sys.stdout.write("\n")
        return

    if already_registered:
        print(
            f"already registered: {repo_name}:{prefix}\n"
            f"registry: {registry_path}\n"
            f"local prefix: {prefix_file}\n"
            f"sentinel: {sentinel_path}"
        )
    else:
        print(
            f"registered {repo_name}:{prefix}\n"
            f"registry: {registry_path}\n"
            f"local prefix: {prefix_file}\n"
            f"sentinel: {sentinel_path}"
        )



# --- consolidated `issue admin init-project` dispatcher glue ------
#
# The registration body above is the v3.0.0 dispatcher port of the flat
# binary, unchanged; IM-272 moved the arg surface onto a normal argparse
# subparser (the passthrough catch-all and the __doc__ help it preserved
# are retired, so --help is generated from the registrations).

VERB = "init-project"
TIER = "admin"
SUMMARY = "register a project into the issue store registry"
ORDER = 20

# Surface-manifest declarations (IM-245); protocol table in lib/cli/__init__.py.
SURFACE_CLASS = "scaffolding"
SURFACE_STORE = "flag"
# IM-260 C3: every failure path carries the branchable payload (the
# `die` refusals and the registry-lock timeout raise typed errors and
# `run` renders them; the two prompts already refuse exhausted stdin
# with payloads; argparse refusals ride
# `common.structured_parser_errors`). Ratchets: may never revert.
SURFACE_STRUCTURED_ERRORS = "converted"


def register(subparsers):
    p = subparsers.add_parser(
        VERB,
        help=SUMMARY,
        description=_DESCRIPTION,
        epilog=_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--repo", metavar="NAME",
                   help="Override the cwd-derived repo basename.")
    p.add_argument("--prefix", metavar="PREFIX",
                   help="Issue ID prefix (uppercase, 2-8 chars).")
    common.add_store_flag(p)
    p.add_argument("--non-interactive", action="store_true",
                   help="Fail rather than prompt.")
    common.add_json_flag(p)
    common.add_version_flag(p)
    common.structured_parser_errors(p)
    p.set_defaults(_run=run)
    return p


def run(args):
    try:
        _register_project(args)
    except errors.ContractError as e:
        common.emit_error(e, prog=PROG,
                          json_mode=bool(getattr(args, "json_mode", False)))
        return e.exit_code
    except SystemExit as e:  # legacy in-place exits
        rc = e.code
        if rc is None:
            return 0
        return rc if isinstance(rc, int) else 1
    return 0
