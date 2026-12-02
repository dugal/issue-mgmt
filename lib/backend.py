"""backend -- the one interface every verb reaches issue storage through.

Design: ``docs/design/backend-routing.md``. The interface sits under the
engines (state machine, lease, dependency graph, section editing) and
above storage. A verb handler in ``lib/cli/`` never opens an issue file,
takes a lock, or runs git itself; it asks a backend. The local markdown
store (``backend_local.LocalBackend``) is the reference backend and, in
this release, the only one.

The operations, and the capability each one needs:

====================  ==================================================
operation             capability
====================  ==================================================
``resolve``           core
``scopes``            core
``registered_scope``  core
``declared_scope``    core
``has_scope``         core
``available``         core
``reindex``           core
``get``               core
``list``              core
``create``            core
``template``          core
``update``            ``write.conditional``
``history_log``       ``history.log``
``history_at``        ``history.at``
``read_at``           ``history.at``
``history_search``    ``history.search``
``activity``          ``history.log``
``capabilities``      none (always answerable)
====================  ==================================================

The capability names, the three strengths, and the two functions that
read a backend's declaration (``strengths``, ``check_capabilities``) are
under "capabilities" below; ``docs/spec.md`` "Capability tiers" lists
what each verb needs.

An issue crosses the interface as a :class:`Record`: its canonical id,
its frontmatter as the byte-preserving line list ``lib/frontmatter.py``
works on, its body text, an opaque version token, and a locator. The
line list -- not a parsed mapping -- is the neutral form because every
pure engine module already transforms it and because rewriting only the
lines an edit touches is what keeps untouched frontmatter byte-identical.
A backend with no markdown file behind it synthesizes the lines.

``update`` is the only way to change an issue. The caller passes a pure
transform; the backend reads the current record, calls the transform,
and writes the result only if the record did not change underneath it.
There is no caller-supplied version precondition: each backend owns its
own read-then-write guard (locally a per-issue lock plus a snapshot
check), and caller-level guards -- the claim generation, the
unchanged-since check, the cycle guard -- run inside the transform, where
they see the record the write will replace. Claim, renew, release, and
reap are therefore ordinary ``update`` calls.

Stdlib only; imports nothing from ``lib/cli/``.
"""

from __future__ import annotations

import concurrency
import frontmatter

# A change was written but could not be recorded in the audit log (or the
# log could not be prepared before the write). Backend-neutral name for
# what the local backend raises from its store commit.
CommitError = concurrency.StoreCommitError

# The default wait for a contended record before a write gives up.
DEFAULT_LOCK_TIMEOUT = concurrency.DEFAULT_LOCK_TIMEOUT

# --- capabilities -----------------------------------------------------------
#
# THE capability table (IM-304). Everything that speaks about a
# capability reads it from here: each backend's declaration is validated
# against it (``strengths``), the refusal path checks a verb's needs
# against it (``check_capabilities``), and the discovery read
# (`issue capabilities`) renders it. Nothing else restates the names or
# the strengths.

ENFORCED = "enforced"
ADVISORY = "advisory"
UNSUPPORTED = "unsupported"

# The three strengths a backend may declare, strongest first.
#   enforced    -- the backend makes the guarantee hold.
#   advisory    -- the verb runs, best-effort; the result says so.
#   unsupported -- the verb refuses (``capability-unsupported``); the
#                  capability is never silently emulated.
STRENGTHS = (ENFORCED, ADVISORY, UNSUPPORTED)

# The named capabilities beyond the required core (design: "Capability
# table"), in display order, each with the one-line meaning the discovery
# read prints. Every backend reports a strength for each. The four
# ``deps.<kind>`` rows are one per dependency kind in ``deps.IM_DEP_KINDS``
# so a verb authoring an edge of kind K needs exactly ``deps.K``.
CAPABILITY_TABLE = (
    ("write.conditional",
     "a write lands only if the record did not change underneath it "
     "(concurrent-edit, exit 3, on drift)"),
    ("claim.lease",
     "atomic claim with a TTL lease, a fencing counter, and a reaper"),
    ("deps.blocks", "blocks dependency edges (the ordering relation)"),
    ("deps.parent-child", "parent-child dependency edges"),
    ("deps.related", "related dependency edges"),
    ("deps.discovered-from", "discovered-from dependency edges"),
    ("state.blocked", "the blocked state, with its recorded reason"),
    ("history.log", "the change log of one issue, and recent activity"),
    ("history.at", "an issue's content at a past revision"),
    ("history.search", "search for when a term was added or removed"),
    ("body.sections", "addressable level-2 sections in the issue body"),
)

CAPABILITIES = tuple(name for name, _ in CAPABILITY_TABLE)
CAPABILITY_SUMMARY = dict(CAPABILITY_TABLE)


def dep_capability(kind):
    """The capability an edge of dependency kind ``kind`` needs."""
    return "deps." + kind


def strengths(be):
    """``be``'s declared strengths as ``[(capability, strength), ...]`` in
    table order, validated against the table.

    A backend that omits a capability, names one the table does not
    have, or declares a strength outside STRENGTHS is a broken backend,
    not a weaker one: this raises ``ValueError`` rather than guess, so a
    declaration can never be half-read.
    """
    declared = be.capabilities()
    missing = [n for n in CAPABILITIES if n not in declared]
    unknown = sorted(n for n in declared if n not in CAPABILITY_SUMMARY)
    if missing or unknown:
        raise ValueError(
            f"backend {be.name!r} capability declaration does not match "
            f"the table: missing {missing}, unknown {unknown}")
    out = []
    for name in CAPABILITIES:
        strength = declared[name]
        if strength not in STRENGTHS:
            raise ValueError(
                f"backend {be.name!r} declares {name} as {strength!r}; "
                f"legal strengths: {', '.join(STRENGTHS)}")
        out.append((name, strength))
    return out


def strength(be, capability):
    """``be``'s declared strength for one capability."""
    if capability not in CAPABILITY_SUMMARY:
        raise KeyError(f"unknown capability {capability!r}")
    return dict(strengths(be))[capability]


def check_capabilities(be, needs):
    """Hold ``be`` to the capabilities one invocation needs.

    ``needs`` is an iterable of capability names. Raises
    ``errors.CapabilityUnsupportedError`` naming the first (in table
    order) that ``be`` declares unsupported; otherwise returns the needed
    capabilities ``be`` declares advisory, in table order -- the list a
    verb reports as ``advisory`` in its ``--json`` output. An unknown
    name is a programming error (``KeyError``).
    """
    import errors

    needed = set(needs)
    for name in needed:
        if name not in CAPABILITY_SUMMARY:
            raise KeyError(f"unknown capability {name!r}")
    advisory = []
    for name, declared in strengths(be):
        if name not in needed:
            continue
        if declared == UNSUPPORTED:
            raise errors.CapabilityUnsupportedError(
                capability=name, backend=be.name)
        if declared == ADVISORY:
            advisory.append(name)
    return advisory


# --- values that cross the interface ---------------------------------------


class Record:
    """One issue as a backend hands it over.

    ``id`` is the canonical id. ``fm_lines`` and ``body`` are the
    frontmatter line list and body text. ``version`` is an opaque token
    identifying this revision of the record. ``locator`` says where the
    record lives, for display only -- a file path on the local backend.
    """

    __slots__ = ("id", "fm_lines", "body", "version", "locator")

    def __init__(self, id, fm_lines, body, version=None, locator=None):
        self.id = id
        self.fm_lines = fm_lines
        self.body = body
        self.version = version
        self.locator = locator

    def field(self, name):
        """A scalar frontmatter field, or None when absent."""
        return frontmatter.get_field(self.fm_lines, name)

    def text(self):
        """The whole issue as markdown text."""
        return frontmatter.serialize_issue(self.fm_lines, self.body)


class Resolved:
    """The outcome of :meth:`Backend.resolve`.

    ``id`` is the canonical id every later call and every piece of
    output must use. ``scope`` is its prefix. ``normalized`` is True when
    ``id`` differs from what the caller typed. ``exists`` says whether a
    record with that id is present. ``locator`` is as on :class:`Record`.
    """

    __slots__ = ("id", "scope", "normalized", "exists", "locator")

    def __init__(self, id, scope, normalized, exists, locator=None):
        self.id = id
        self.scope = scope
        self.normalized = normalized
        self.exists = exists
        self.locator = locator


class Created:
    """The outcome of :meth:`Backend.create`: the new id and its locator."""

    __slots__ = ("id", "scope", "locator")

    def __init__(self, id, scope, locator=None):
        self.id = id
        self.scope = scope
        self.locator = locator


class NotFound(FileNotFoundError):
    """No record with this id. ``str()`` is the locator, so callers that
    reported the missing file path keep reporting it."""

    def __init__(self, issue_id, locator=None):
        super().__init__(str(locator) if locator is not None else issue_id)
        self.issue_id = issue_id
        self.locator = locator


# --- the interface ----------------------------------------------------------


class Backend:
    """The operations a backend provides. Subclasses implement all of them.

    ``name`` identifies the backend in refusals and in the capability
    read.
    """

    name = "abstract"

    # -- discovery --

    def capabilities(self):
        """``{capability: strength}`` for every name in CAPABILITIES, each
        strength one of STRENGTHS. Read it through ``strengths()``, which
        validates the declaration against the table."""
        raise NotImplementedError

    def scopes(self):
        """The set of prefixes this backend holds."""
        raise NotImplementedError

    def has_scope(self, scope):
        """True when the backend holds a container for ``scope`` (it may
        hold no issues yet)."""
        raise NotImplementedError

    def registered_scope(self, repo_name):
        """The prefix the backend has on record for the project named
        ``repo_name``, or None when it has none."""
        raise NotImplementedError

    def declared_scope(self):
        """The prefix this project declares for itself locally, or None
        when it declares none."""
        raise NotImplementedError

    def store_label(self):
        """Where this backend's issues live, as a display string: the
        ``store`` value every verb that returns a record carries in its
        ``--json`` output. The record's own location is never reported;
        a caller recovers it from this plus the id (IM-305)."""
        raise NotImplementedError

    # -- reads --

    def resolve(self, raw_id, *, emit_note=None):
        """Canonicalize a typed id. Returns :class:`Resolved`.

        ``emit_note(raw, canonical)`` is called when the id was
        normalized. Raises ``ValueError`` on a malformed id and
        ``errors.StoreIntegrityError`` when the id is ambiguous.
        """
        raise NotImplementedError

    def get(self, issue_id):
        """The :class:`Record` for a canonical id.

        Raises :class:`NotFound` when absent and ``ValueError`` when the
        record cannot be parsed.
        """
        raise NotImplementedError

    def list(self, scopes=None, statuses=None, types=None, *,
             on_unreadable=None):
        """Yield every :class:`Record` in scope, in a stable order.

        ``scopes`` / ``statuses`` / ``types`` are sets (None accepts all);
        a backend applies them as early as it can. A record that cannot
        be read is skipped after ``on_unreadable(locator, exc)`` is
        called, when given.
        """
        raise NotImplementedError

    # -- writes --

    def template(self, scope):
        """The issue template text for ``scope``, or None when there is
        none."""
        raise NotImplementedError

    def create(self, scope, render, *, message=None, reindex=True,
               lock_timeout=None, notices_to_stderr=False, on_written=None):
        """Allocate the next id in ``scope`` and store a new issue.

        ``render(issue_id)`` returns the issue text for the allocated id.
        Allocation and the write are one atomic step, so concurrent
        creates never share an id. ``message(issue_id)`` names the change
        in the audit log. ``on_written(created)`` runs after the record
        is stored and before any index notice is printed. Returns
        :class:`Created`.
        """
        raise NotImplementedError

    def update(self, issue_id, transform, *, message, reindex=True,
               lock_timeout=None, notices_to_stderr=False):
        """Change one issue through a pure transform.

        ``transform(record)`` returns ``(fm_lines, body)`` to write, or
        None to leave the record untouched. It may raise to refuse; the
        exception propagates and nothing is written. The backend
        guarantees the transform saw the record the write replaces.
        ``message`` names the change in the audit log. ``reindex`` says
        whether the backend's derived index is regenerated as part of
        this change. Returns True when a write happened. Raises
        :class:`NotFound` when the id is absent.
        """
        raise NotImplementedError

    # -- history --

    def reindex(self, *, notices_to_stderr=False):
        """Regenerate the derived index outside any single change (after
        a batch of ``update(..., reindex=False)`` calls). Best-effort; a
        backend with no derived index does nothing."""
        raise NotImplementedError

    def available(self, *, legacy_ok=False):
        """True when the backend has a corpus to read."""
        raise NotImplementedError

    def history_log(self, issue_id, limit=None):
        """The commits that touched one issue, newest first."""
        raise NotImplementedError

    def history_ref(self, at):
        """Resolve a ref or date to a revision id."""
        raise NotImplementedError

    def history_at(self, issue_id, revision):
        """The issue's text at ``revision``."""
        raise NotImplementedError

    def read_at(self, issue_id, ref):
        """The issue's raw bytes at a caller-named ref, for a transform's
        unchanged-since check. Raises ``ValueError`` when ``ref`` does
        not resolve and ``FileNotFoundError`` when the issue did not
        exist there."""
        raise NotImplementedError

    def history_search(self, term, scopes=None, since=None):
        """The commits whose diff adds or removes ``term``."""
        raise NotImplementedError

    def activity(self, since=None, scopes=None, limit=None):
        """Recent commits grouped by the issue each touched."""
        raise NotImplementedError


def open_backend(anchor=None, cli_store=None):
    """The backend for this invocation.

    ``anchor`` is the project's ``.issues/`` directory (found from the
    working directory when None); ``cli_store`` is the ``--store`` value.
    Selection follows the store-resolution precedence; the local store is
    the only backend there is to select.
    """
    import backend_local

    return backend_local.LocalBackend.open(anchor, cli_store)
