"""storeresolve -- the one store-root resolution chain (IM-280).

Every verb resolves the store root through the single 5-step chain here:

    --store flag -> ISSUE_STORE_ROOT -> <anchor>/.backend descriptor
    -> <anchor>/.migrated-to-store sentinel -> None (legacy .issues/ mode)

The two project-local legs are read by ``project_store_root`` (IM-303,
design ``docs/design/backend-routing.md`` Q3). ``.backend`` is the per-repo
backend descriptor: one line, ``<backend>:<locator>`` -- ``fs:<path>`` for
the local markdown store. The sentinel is read as ``fs:<payload>``, so a
project carrying only the sentinel resolves exactly as it did before the
descriptor existed. Only the ``fs`` backend resolves in this release; any
other scheme is refused with ``reason=unknown-backend`` naming it, and an
empty or malformed descriptor is refused as corrupt routing state
(``reason=corrupt-backend-descriptor``), exactly like the empty sentinel.
The descriptor is a locator, never a credential: credentials for a remote
backend come from the environment or ``~/.config/issue-mgmt/``, never from
a file in the repo.

``anchor`` is the project's ``.issues`` directory, found by
``find_project_anchor`` below -- the one anchor finder every verb uses
(IM-301). There is deliberately no config-file leg
and no prompt in this chain: an ambient per-machine config redirecting every
verb's writes is the failure class the store-safety convention guards against.

Exactly three admin verbs deviate, each because it cannot rely on this chain
and each documenting the reason at its own resolver:

- ``admin init-project`` and ``admin migrate`` run BEFORE the sentinel exists
  (the sentinel is their output), so they fall through to the per-machine
  config file ``~/.config/issue-mgmt/config`` (key ``store_root``) --
  ``init-project`` additionally to an interactive prompt.
- ``admin snapshot`` is designed to run from cron, where no env var is set and
  no sentinel walk-up from ``$HOME`` succeeds, so it too falls through to the
  config file.

Those verbs share ``read_config_store_root`` below rather than carrying their
own copies of the reader.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

import errors

CONFIG_PATH = Path.home() / ".config" / "issue-mgmt" / "config"

DESCRIPTOR_NAME = ".backend"
SENTINEL_NAME = ".migrated-to-store"

# The backend schemes this release can resolve. Every other well-formed
# scheme is a backend this build does not have (``reason=unknown-backend``).
FS_SCHEME = "fs"
KNOWN_SCHEMES = (FS_SCHEME,)

# A scheme is a lowercase name: a letter, then letters, digits, or ``-``.
_SCHEME_RE = re.compile(r"^[a-z][a-z0-9-]*$")


def store_display(store_root):
    """The one value form for a store root a verb REPORTS (IM-310).

    ``expanduser().absolute()`` -- absolute, ``~`` expanded, symlinks NOT
    followed: the same rule the ``.migrated-to-store`` sentinel payload
    uses (``migrate.compute_sentinel_store_path``). Every ``store`` field in
    ``--json`` output, every ``store=`` in a branchable error payload, and
    every store named in human text goes through here, so one store is one
    string on every verb. A verb that needs the symlink-resolved path to
    operate on (the history verbs run git there) resolves it privately and
    never reports it. None passes through.
    """
    if store_root is None:
        return None
    return str(Path(store_root).expanduser().absolute())


def read_sentinel_payload(sentinel: Path) -> str:
    """Return the trimmed payload of a ``.migrated-to-store`` sentinel.

    A present-but-empty (or whitespace-only) sentinel is corrupt routing
    state, never a store root: ``Path('')`` is ``Path('.')``, so silently
    accepting it would reroute the verb to whatever directory it runs from
    -- which exists, passes the store-unresolvable guard, and misreports
    every downstream failure (IM-294). One rule for every sentinel reader:
    fail loud naming the sentinel path, so the caller fixes the file
    instead of chasing a phantom store.
    """
    payload = sentinel.read_text(encoding="utf-8").strip()
    if not payload:
        raise errors.PreconditionError(
            "corrupt .migrated-to-store sentinel: file exists but carries "
            "no store path (re-run `issue admin init-project`, or remove "
            "the sentinel to restore legacy .issues/ mode)",
            reason="corrupt-sentinel",
            sentinel=str(sentinel),
        )
    return payload


def _corrupt_descriptor(descriptor: Path, why: str):
    return errors.PreconditionError(
        f"corrupt .backend descriptor: {why} (expected one line "
        "`<backend>:<locator>`, e.g. `fs:/path/to/store`; fix the file, or "
        "remove it to fall back to the .migrated-to-store sentinel)",
        reason="corrupt-backend-descriptor",
        descriptor=str(descriptor),
    )


def read_backend_descriptor(descriptor: Path):
    """Parse a ``.backend`` descriptor into ``(scheme, locator)``.

    The file holds exactly one non-blank line, ``<backend>:<locator>``,
    split on the first colon; surrounding whitespace is trimmed. Anything
    else is corrupt routing state and fails loud naming the file
    (``reason=corrupt-backend-descriptor``, exit 1) -- the same rule as
    the empty sentinel (IM-294), for the same reason: a descriptor that
    routes nowhere must never be mistaken for one that routes somewhere.
    Malformed means: empty or whitespace-only; more than one non-blank
    line; no colon; a scheme that is not a lowercase name; or an empty
    locator. The scheme is NOT checked against the known backends here --
    that is ``descriptor_store_root``'s job, so the refusal can tell
    "unreadable" apart from "a backend this build does not have".
    """
    lines = [ln.strip() for ln in
             descriptor.read_text(encoding="utf-8").splitlines()
             if ln.strip()]
    if not lines:
        raise _corrupt_descriptor(descriptor, "file is empty")
    if len(lines) > 1:
        raise _corrupt_descriptor(
            descriptor, f"{len(lines)} non-blank lines, expected one")
    line = lines[0]
    if ":" not in line:
        raise _corrupt_descriptor(descriptor, "no `<backend>:` scheme")
    scheme, _, locator = line.partition(":")
    scheme, locator = scheme.strip(), locator.strip()
    if not _SCHEME_RE.match(scheme):
        raise _corrupt_descriptor(
            descriptor, f"scheme {scheme!r} is not a lowercase backend name")
    if not locator:
        raise _corrupt_descriptor(
            descriptor, f"backend {scheme!r} names no locator")
    return scheme, locator


def descriptor_store_root(descriptor: Path) -> Path:
    """The store root a ``.backend`` descriptor routes to.

    ``fs:<path>`` resolves to ``<path>`` (``expanduser``'d, like every
    other leg). Any other well-formed scheme is a backend this build does
    not provide: refused with ``reason=unknown-backend``, the scheme in
    ``backend=`` and the file in ``descriptor=``, exit 1 -- a branchable
    precondition, never a fall-through to the sentinel, since silently
    serving the local store for a repo that declared a remote one would
    split its issues across two systems.
    """
    scheme, locator = read_backend_descriptor(descriptor)
    if scheme != FS_SCHEME:
        raise errors.PreconditionError(
            f"unknown backend {scheme!r} in .backend descriptor (this "
            f"build resolves only: {', '.join(KNOWN_SCHEMES)})",
            reason="unknown-backend",
            backend=scheme,
            descriptor=str(descriptor),
            known=",".join(KNOWN_SCHEMES),
        )
    return Path(locator).expanduser()


def has_project_routing(anchor: Path) -> bool:
    """True when ``anchor`` carries either project-local routing file."""
    return ((anchor / DESCRIPTOR_NAME).is_file()
            or (anchor / SENTINEL_NAME).is_file())


def project_store_root(anchor: Path):
    """The store root the project's own routing files name, or None.

    The two project-local legs of the chain, in order: the ``.backend``
    descriptor, then the ``.migrated-to-store`` sentinel read as
    ``fs:<payload>``. None when the anchor carries neither (legacy mode).
    The descriptor outranks the sentinel, and when it is present the
    sentinel is not read at all -- so a project that adds a descriptor
    beside an older sentinel is governed by the descriptor alone. Every
    reader of project-local routing goes through here: the shared chain,
    ``admin snapshot``'s walk-up, and ``admin init-project``'s local read.
    """
    descriptor = anchor / DESCRIPTOR_NAME
    if descriptor.is_file():
        return descriptor_store_root(descriptor)
    sentinel = anchor / SENTINEL_NAME
    if sentinel.is_file():
        return Path(read_sentinel_payload(sentinel)).expanduser()
    return None


def find_project_anchor() -> Path:
    """The project's ``.issues/`` directory: nearest walking up from cwd.

    The one anchor finder (IM-301). Before IM-301 three copies existed
    (``cli/common.py``, ``editcore.py``, ``cli/create.py``); they returned
    the same directory in every reachable case:

    1. the nearest ``<dir>/.issues`` directory walking up from the
       (symlink-resolved) cwd;
    2. else ``$ISSUE_MGMT_ROOT/.issues`` when that variable is set --
       returned whether or not it exists;
    3. else ``<cwd>/.issues`` -- also returned whether or not it exists
       (``common.require_store`` is what refuses a nonexistent one).

    The ``editcore`` and ``create`` copies carried one more leg between 2
    and 3, ``<cwd parent>/.issues`` when it is a directory. It was
    unreachable -- the walk in step 1 already visits the parent -- and is
    not carried here. The ``create`` copy did not ``resolve()`` the cwd;
    ``os.getcwd()`` already returns the physical path, so the result is
    the same.

    Deliberately NOT this function: ``admin init-project``'s
    ``resolve_anchor`` (bounded by the git toplevel, returns the project
    directory rather than ``.issues``) and ``admin snapshot``'s sentinel
    walk-up (part of its documented config-file deviation).
    """
    cwd = Path.cwd().resolve()
    for d in [cwd, *cwd.parents]:
        if (d / ".issues").is_dir():
            return d / ".issues"
    workspace = os.environ.get("ISSUE_MGMT_ROOT")
    if workspace:
        return Path(workspace) / ".issues"
    return cwd / ".issues"


def resolve_store_root(anchor: Path, cli_store=None):
    """Resolve the store root, or None for legacy ``.issues/`` mode.

    Precedence: ``--store`` -> ``ISSUE_STORE_ROOT`` ->
    ``<anchor>/.backend`` descriptor -> ``<anchor>/.migrated-to-store``
    sentinel (read as ``fs:<payload>``) -> None. The two project-local
    legs are ``project_store_root``. Each leg is ``expanduser``'d so a
    literal ``~/...`` in a flag, env var, descriptor locator, or sentinel
    payload resolves the same way everywhere. Routing state that cannot be
    used raises ``PreconditionError`` (exit 1) rather than resolving: an
    empty or malformed descriptor (``reason=corrupt-backend-descriptor``),
    a descriptor naming a backend other than ``fs``
    (``reason=unknown-backend``), or a present-but-empty sentinel
    (``reason=corrupt-sentinel``). An earlier leg still short-circuits:
    corrupt routing state is only reached, and only reported, when the
    chain actually falls through to it.
    """
    if cli_store:
        return Path(cli_store).expanduser()
    env = os.environ.get("ISSUE_STORE_ROOT")
    if env:
        return Path(env).expanduser()
    return project_store_root(anchor)


def read_config_store_root():
    """Return ``store_root`` from ``~/.config/issue-mgmt/config``, or None.

    Consumed ONLY by the three admin verbs whose documented deviation adds a
    config-file leg (see module docstring); no Tier-1 verb reads this file.
    """
    if not CONFIG_PATH.is_file():
        return None
    try:
        for raw in CONFIG_PATH.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            if key.strip() == "store_root":
                return value.strip() or None
    except OSError:
        return None
    return None
