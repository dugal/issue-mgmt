"""Shared helpers for `issue` verb modules.

Every verb module under ``lib/cli/`` imports from here for the standard
global flags, the version string, and store-root resolution so the flag
names and resolution precedence stay identical across the whole
consolidated surface. Keeping them in one module is what lets the global
contract in ``docs/design/cli-consolidation.md`` section 4.Q4 be honored
without a fan-out WP re-deriving it.

The heavy data-path modules (``lib/frontmatter.py``, ``lib/concurrency.py``,
...) are untouched; this module carries only argument-surface glue.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import idresolve  # noqa: E402  (lib/ is on sys.path via the entrypoint)
import storeresolve  # noqa: E402

# Single source of the consolidated CLI version. `stamp-version` rewrites
# this line at release time (directory-wide scan; see docs/releases.md).
VERSION = "v3.12.0"

# <PREFIX>-NNN, prefix ^[A-Z][A-Z0-9]{1,7}$. Aliased to the single shared
# grammar in lib/idresolve.py -- do not re-derive it here.
ID_RE = idresolve.ID_RE


# --- Global flags (design 4.Q4) --------------------------------------------
#
# Defined once here and attached by each verb's register() so a verb owns
# exactly the globals that apply to it: read-only verbs take --store/--json;
# mutating verbs additionally take --lock-timeout/--no-reindex. A verb may
# still override a global default locally.


def add_store_flag(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "--store",
        default=None,
        metavar="ROOT",
        help="Store root override (precedence: --store -> ISSUE_STORE_ROOT "
        "-> .issues/.backend descriptor -> .migrated-to-store sentinel "
        "-> legacy .issues/).",
    )


def add_version_flag(p: argparse.ArgumentParser) -> None:
    # Every verb accepts --version so a per-verb invocation
    # (`issue show --version`) prints the version and exits 0, matching the
    # flat binaries the consolidated surface replaces. Top-level
    # `issue --version` is handled by the entrypoint.
    p.add_argument("--version", action="version", version=VERSION)


def add_json_flag(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "--json",
        action="store_true",
        dest="json_mode",
        help="Emit a machine-readable JSON document on stdout "
        "(informational notices go to stderr; do not merge the streams).",
    )


def add_json_field_flag(p: argparse.ArgumentParser) -> None:
    # Read-verb variant of --json with gh-style field selection.
    # nargs="?"/const=True makes bare `--json` behave exactly as before
    # (json_mode=True -> full documented shape), while `--json id,title`
    # captures the comma list for lib/jsonfields to project. Absent -> None.
    p.add_argument(
        "--json",
        nargs="?",
        const=True,
        default=None,
        dest="json_mode",
        metavar="FIELDS",
        help="Emit a machine-readable JSON document on stdout (informational "
        "notices go to stderr; do not merge the streams). Optionally "
        "pass a comma-separated field list (e.g. --json id,title,status) to "
        "project each object to those top-level fields; bare --json emits the "
        "full documented shape. Unknown field name -> exit 2.",
    )


# Timeout vocabulary (IM-242): the flag name follows the lock it bounds, so
# a verb taking both locks carries both flags and an agent never has to ask
# which lock one budget covers. `--lock-timeout` bounds the per-record
# advisory lock (P2's per-issue write lock); `--commit-timeout` bounds the
# store-wide commit lock (the catchup-sweep serialization).


# Prefix scoping (IM-237): `--prefix` is the CLI's sole spelling for "scope
# this to prefix(es)". `--repo` is the sole spelling for the repo basename
# that keys `<store>/.repos` (create / admin init-project / admin migrate) --
# a disjoint value space, so the two names may not be traded. Read verbs
# spelled prefix scoping `--repo` through v3.4.x; IM-270 retired that
# spelling, so `--prefix` is the only one this helper registers.
#
# IM-236 converged the value space: every scoping verb takes
# `PFX[,PFX...]`, repeatable, through this one helper. `index` / `ready` /
# `admin reap` took a single `PFX` through v3.4.x while `list` / `search` /
# the history verbs took a list, so one flag name carried two value spaces
# across seven verbs -- the surface.one-meaning-per-flag violation IM-246
# measured and waived. The two scaffolding verbs that spell `--prefix` as a
# write operand (`admin init-project` / `admin migrate`) register it
# locally and stay single-valued: a project is registered under exactly one
# prefix (registry.basename-prefix-unique), which is the documented
# capability licensing that deviation in docs/cli-vocabulary.json.


def add_prefix_scope_flag(p: argparse.ArgumentParser, *, help=None) -> None:
    add_value_set_flag(
        p, "--prefix", dest="prefix", metavar="PFX[,PFX...]",
        help=help or "Repeatable/comma-separated. Limit to these prefixes "
                     "(OR within the flag).",
    )


def add_allow_open_children_flag(p: argparse.ArgumentParser) -> None:
    """`--allow-open-children`: close a phase over active children (IM-338).

    One spelling on every verb that can close an issue (`transition`,
    `complete`, `cancel`), registered here so it cannot diverge. Without
    it, closing an issue of type `phase` that still has open, in-progress,
    or blocked parent-child children refuses (exit 1,
    reason=open-children).
    """
    p.add_argument(
        "--allow-open-children", action="store_true",
        dest="allow_open_children",
        help="Close an issue of type phase even though it still has open, "
             "in-progress, or blocked parent-child children; the closure "
             "is recorded in Implementation Notes with the children named.",
    )


def add_parent_filter_flag(p: argparse.ArgumentParser) -> None:
    """`--parent ID[,ID...]`: restrict to children of these issues (IM-329).

    One spelling on every verb that filters an issue set (`ready`, `list`,
    and `search` through the shared engine), registered here so the value
    space cannot diverge between them -- the same repeatable/comma list as
    every other filter.
    """
    add_value_set_flag(
        p, "--parent", dest="parent", metavar="ID[,ID...]",
        help="Repeatable/comma-separated. Restrict to issues carrying a "
             "parent-child edge to one of these issues (OR within the "
             "flag; an issue with several parents matches each).",
    )


def resolve_parent_scope(raw, be, *, prog, json_mode=False):
    """Parse and canonicalize a `--parent` scope. Mirrors the prefix scope.

    Returns ``(parents, rc)``: the set of canonical parent ids, or None when
    the flag was absent; ``rc`` is an exit code when the scope is unusable.
    A scope naming nothing, a malformed id, and an id the store does not
    hold are each exit 2 (IM-238's rule, as for `--prefix`): a typo'd parent
    would otherwise be indistinguishable from a parent with no children.
    """
    import errors as _errors  # noqa: E402
    import search as _search  # noqa: E402

    if raw is None:
        return None, None
    ids = _search.parse_csv_set(raw)

    def _refuse(message, reason, **fields):
        emit_error(_errors.UsageError(message, flag="--parent",
                                      reason=reason, **fields),
                   prog=prog, json_mode=json_mode)
        return None, _errors.EXIT_USAGE

    if not ids:
        shown = raw if isinstance(raw, str) else ",".join(raw)
        return _refuse("--parent was given but names no issue after "
                       f"parsing {shown!r}; drop the flag to read every "
                       "issue", "empty-parent-scope")
    out = set()
    for raw_id in sorted(ids):
        try:
            res = be.resolve(raw_id)
        except ValueError:
            return _refuse(f"--parent {raw_id!r} is not an issue id "
                           "(expected PREFIX-NNN)", "bad-parent-id",
                           value=raw_id)
        if not res.exists:
            return _refuse(f"--parent {raw_id!r}: no such issue in this "
                           "store", "unknown-parent", value=res.id)
        out.add(idresolve.canonicalize_target(res.id, None) or res.id)
    for parent in sorted(out):
        note_reversed_parent_edges(be, parent, prog=prog)
    return out, None


def add_references_filter_flag(p: argparse.ArgumentParser) -> None:
    """`--references [KIND:]ID[,[KIND:]ID...]`: inbound-edge filter (IM-354).

    One spelling on every verb that filters an issue set (`ready`, `list`,
    `search`). The operand reuses `issue dep`'s `KIND:TARGET` edge spelling.
    """
    add_value_set_flag(
        p, "--references", dest="references", metavar="[KIND:]ID[,...]",
        help="Repeatable/comma-separated. Restrict to issues carrying an "
             "edge to one of these issues; a bare ID matches any kind, "
             "KIND:ID only that kind (blocks, parent-child, related, "
             "discovered-from). Rows name the matching kind(s).",
    )


def resolve_references_scope(raw, be, *, prog, json_mode=False):
    """Parse a `--references` scope into ``(specs, rc)``.

    ``specs`` is a set of ``(kind_or_None, canonical id)``, or None when the
    flag was absent. Empty list, malformed id, unknown kind, and an id the
    store does not hold are each exit 2 (the `--parent` rule, IM-238).
    """
    import deps as _deps  # noqa: E402
    import errors as _errors  # noqa: E402
    import inbound as _inbound  # noqa: E402
    import search as _search  # noqa: E402

    if raw is None:
        return None, None
    items = _search.parse_csv_set(raw)

    def _refuse(message, reason, **fields):
        emit_error(_errors.UsageError(message, flag="--references",
                                      reason=reason, **fields),
                   prog=prog, json_mode=json_mode)
        return None, _errors.EXIT_USAGE

    if not items:
        shown = raw if isinstance(raw, str) else ",".join(raw)
        return _refuse("--references was given but names no issue after "
                       f"parsing {shown!r}; drop the flag to read every "
                       "issue", "empty-references-scope")
    out = set()
    for item in sorted(items):
        try:
            kind, raw_id = _inbound.parse_operand(item)
        except ValueError as e:
            bad = str(e).partition(":")[2]
            return _refuse(f"--references {item!r}: unknown edge kind "
                           f"{bad!r} (expected one of "
                           f"{', '.join(_deps.IM_DEP_KINDS)})",
                           "unknown-references-kind", value=item)
        try:
            res = be.resolve(raw_id)
        except ValueError:
            return _refuse(f"--references {item!r} is not an issue id "
                           "(expected [KIND:]PREFIX-NNN)",
                           "bad-references-id", value=item)
        if not res.exists:
            return _refuse(f"--references {item!r}: no such issue in this "
                           "store", "unknown-references-target",
                           value=res.id)
        out.add((kind, idresolve.canonicalize_target(res.id, None) or res.id))
    return out, None


def references_capabilities(specs):
    """Backend capabilities a `--references` scope needs: one per kind it
    names; a bare id (any kind) needs all four."""
    import deps as _deps  # noqa: E402

    kinds = set()
    for kind, _target in specs or ():
        kinds.update(_deps.IM_DEP_KINDS if kind is None else (kind,))
    return tuple("deps." + k for k in _deps.IM_DEP_KINDS if k in kinds)


def reversed_parent_edge_targets(be, parent):
    """Targets of `parent`'s OWN parent-child edges that `--parent` will
    not list (IM-337).

    Under the direction contract (spec.md "Parent-child direction") the
    child carries the edge, so an edge written on the named parent reads
    as that parent's own parent -- or as a child recorded in reverse by
    pre-contract data. The tool cannot tell the two apart, so it reports
    the edge rather than reinterpreting it. A target that also carries a
    parent-child edge back to `parent` is already matched (the mutual
    form IM-335's validation flags), and a target the store does not hold
    has nothing to list; neither is an under-report, so both are dropped.
    """
    import backend as _backend  # noqa: E402
    import deps as _deps  # noqa: E402

    try:
        rec = be.get(parent)
    except (_backend.NotFound, ValueError, OSError):
        return []
    out = []
    for target in sorted(_deps.edge_targets(rec.fm_lines, "parent-child")):
        if target == parent:
            continue
        try:
            trec = be.get(target)
        except (_backend.NotFound, ValueError, OSError):
            continue
        if parent in _deps.edge_targets(trec.fm_lines, "parent-child"):
            continue
        out.append(target)
    return out


def note_reversed_parent_edges(be, parent, *, prog):
    """One stderr line when `parent` itself carries parent-child edges.

    The `--parent` result stays the contract's answer (issues carrying an
    edge TO `parent`); this notice is what keeps it from silently
    under-reporting a family recorded the other way round. stderr only, so
    `--json` stdout keeps its shape and the exit code is unchanged.
    """
    targets = reversed_parent_edge_targets(be, parent)
    if not targets:
        return
    shown = ", ".join(targets)
    example = targets[0]
    print(f"{prog}: note: --parent {parent}: {parent} itself carries "
          f"parent-child edge(s) to {shown}; the child carries the edge, "
          f"so these read as {parent}'s own parent(s) and are not listed. "
          "If any is a child recorded in reverse, move the edge onto the "
          f"child: issue dep remove {parent} parent-child:{example} && "
          f"issue dep add {example} parent-child:{parent}",
          file=sys.stderr)


def add_value_set_flag(p: argparse.ArgumentParser, flag: str, *,
                       metavar: str, help: str, dest=None) -> None:
    """Register a filter flag that accepts repeated AND comma-separated values.

    One spelling of the multi-value axis, so the same query shape works on
    every verb carrying the flag. `action="append"` makes the repeated form
    accumulate instead of last-wins; the comma form is flattened downstream
    by `search.parse_csv_set`, which takes either shape.

    Added for IM-269, where `--status` accumulated on `issue index` but was
    last-wins on `issue list` / `issue search` -- so the same two-status
    query silently returned one status on two of the three verbs, with
    exit 0. Registering through one helper is what keeps a fourth verb from
    reintroducing the divergence. IM-236 then brought `--prefix` (via
    `add_prefix_scope_flag`) and `--type` onto it, so every multi-value
    filter on the surface accepts both forms and none of them silently
    drops a repeated occurrence.
    """
    p.add_argument(
        flag, action="append", default=None,
        metavar=metavar, help=help,
        **({"dest": dest} if dest else {}),
    )


def add_lock_timeout_flag(p: argparse.ArgumentParser, *, default=None) -> None:
    # Mutating verbs only. Kept here so every mutating verb spells the flag
    # identically; the value is consumed by the shared concurrency path.
    p.add_argument(
        "--lock-timeout",
        type=float,
        default=default,
        metavar="SECONDS",
        help="Acquisition timeout in seconds for the per-record advisory "
        "lock (the per-issue write lock).",
    )


def add_commit_timeout_flag(p: argparse.ArgumentParser, *, default=None) -> None:
    # Verbs that take the store-wide commit lock directly. Kept here so every
    # such verb spells the flag identically. `admin snapshot` spelled it
    # `--timeout` through v3.4.x; IM-270 retired that spelling.
    p.add_argument(
        "--commit-timeout",
        type=float,
        default=default,
        dest="commit_timeout",
        metavar="SECONDS",
        help="Acquisition timeout in seconds for the store-wide commit lock.",
    )


def add_no_reindex_flag(p: argparse.ArgumentParser) -> None:
    # Mutating verbs only. Suppresses the post-mutation INDEX regeneration.
    p.add_argument(
        "--no-reindex",
        action="store_true",
        help="Skip the automatic INDEX.md regeneration after the mutation.",
    )


# --- Store-root resolution (parity with the flat binaries) -----------------


def resolve_store_root(anchor: Path, cli_store):
    """Resolve the store root, or None for legacy mode.

    Precedence: --store -> ISSUE_STORE_ROOT -> .backend descriptor ->
    .migrated-to-store sentinel -> None (legacy .issues/ mode). Thin alias over the one shared chain in
    ``storeresolve`` (IM-280).
    """
    return storeresolve.resolve_store_root(anchor, cli_store)


def open_backend(cli_store=None):
    """The storage backend for this invocation (``lib/backend.py``).

    Every verb outside the local-only admin set reaches issues through
    the object this returns, never through a store path of its own.
    """
    import backend  # noqa: E402  (lazy: keeps common.py import-cheap)

    return backend.open_backend(None, cli_store)


# Appended to the epilog of every verb that can need a named capability,
# so the refusal and the `advisory` key read the same on each of them.
CAPABILITY_EPILOG = """
Backend capabilities (see `issue capabilities`): when this repo's backend
declares a capability this invocation needs as unsupported, the verb
refuses before any read or write -- exit 1,
error=precondition-failed reason=capability-unsupported, naming
capability= and backend=. Under --json the document carries `advisory`:
the needed capabilities the backend provides only best-effort ([] on the
local store, which enforces every capability).
"""


def require_capabilities(be, needs, *, prog, json_mode=False):
    """Hold the backend to the capabilities this invocation needs.

    Returns ``(advisory, rc)``. ``rc`` is an exit code when the backend
    declares a needed capability unsupported -- the branchable
    `reason=capability-unsupported` payload has been emitted and the
    caller returns ``rc`` unchanged, before any read or write. Otherwise
    ``rc`` is None and ``advisory`` is the list of needed capabilities
    the backend provides only best-effort, which the caller reports as
    the ``advisory`` key of its ``--json`` document (IM-304). The table
    and the rule both live in ``lib/backend.py``.
    """
    import backend  # noqa: E402  (lazy: keeps common.py import-cheap)
    import errors  # noqa: E402

    try:
        return backend.check_capabilities(be, needs), None
    except errors.CapabilityUnsupportedError as e:
        emit_error(e, prog=prog, json_mode=json_mode)
        return None, e.exit_code


def emit_error(err, *, prog, json_mode=False):
    """Render a ContractError to stderr in the shared branchable shape.

    One emitter so every verb's failure payload -- the `key=value` line by
    default, the one-line JSON object under `--json` -- is produced by the
    same code rather than re-derived per verb.
    """
    print(err.format_stderr(prog, json_mode=json_mode), file=sys.stderr)


def structured_parser_errors(parser, refine=None, argv=None):
    """Make a subparser's own argument errors exit through the payload.

    IM-260: a converted verb carries the branchable payload on EVERY
    failure path, and argparse's own refusals (`unrecognized arguments`,
    a bad `type=` value, a missing required operand) are failure paths --
    the IM-254 measurement counted `ready --limit notanumber` among them.
    argparse funnels every such refusal through ``parser.error(message)``,
    so overriding it on the verb's subparser converts them all at once:
    the usage line still prints for humans, then a ``UsageError`` carrying
    the argparse message rides up to the dispatcher backstop, which
    renders the `key=value` line (or the one-line JSON object when argv
    carries `--json`) and exits 2. `refine(message, argv)` receives the
    argv the dispatcher was given (never `sys.argv`; output is a function
    of the argv passed to `main()` alone). Call it from a converted verb's
    ``register()``; unconverted verbs keep argparse's prose exit.
    """
    import errors  # noqa: E402  (lazy: keeps common.py import-cheap)

    def _error(message):
        parser.print_usage(sys.stderr)
        # `refine` lets a verb swap argparse's bare message for a targeted
        # one when it recognises a common wrong shape (IM-224).
        raise (refine(message, argv) if refine else None) or errors.UsageError(
            message, reason="bad-arguments")

    parser.error = _error


def store_precondition_error(store_root):
    """The shared PreconditionError for a store that cannot be used.

    One `reason=store-unresolvable` covers both shapes, because the
    caller's branch is the same either way -- the store is unusable and no
    read ran. The recovery differs, so it is named in `detail`, and the
    resolved-but-absent case additionally carries `store=` so a caller can
    report the path it was pointed at.
    """
    import errors  # noqa: E402  (lazy: keeps common.py import-cheap)

    if store_root is None:
        return errors.PreconditionError(
            "issue store not resolvable (use --store, set "
            "ISSUE_STORE_ROOT, or run inside a migrated project)",
            reason="store-unresolvable",
        )
    return errors.PreconditionError(
        "issue store root does not exist or is not a directory "
        "(create it with `issue admin init-store`)",
        reason="store-unresolvable",
        store=storeresolve.store_display(store_root),
    )


def require_store(be, *, prog, json_mode=False, legacy_ok=False):
    """Refuse an unusable store; return an exit code, or None when OK.

    IM-253: an enumeration read exits 1 both for "matched nothing" (the
    grep convention `output.exit-codes` fixes) and for a precondition
    failure, so a store that never resolved MUST say so -- otherwise an
    unconfigured store is indistinguishable from an empty one, the exact
    confusion IM-238 ruled out one level up for an absent `--prefix`.
    Silence on both streams is the degenerate case of the non-branchable
    error `surface.structured-errors` forbids.

    `be` is the invocation's backend. `legacy_ok` is passed by the verbs
    that genuinely support legacy `.issues/` mode (`list`, `search`): an
    existing anchor directory is a usable corpus, so having no store is
    not a failure there. Verbs that are store-mode only leave it False. A
    nonexistent anchor is not a
    corpus -- `storeresolve.find_project_anchor` falls back to `cwd/.issues` whether or
    not it exists, which is what made the failure silent.
    """
    import errors  # noqa: E402  (lazy: keeps common.py import-cheap)

    if be.available(legacy_ok=legacy_ok):
        return None
    emit_error(store_precondition_error(be.store_root),
               prog=prog, json_mode=json_mode)
    return errors.EXIT_PRECONDITION


def unknown_prefixes(prefixes, be):
    """Prefixes among `prefixes` that the store does not have.

    IM-238: scoping to a prefix that names nothing in the store is an
    argument error (exit 2), not a zero-result -- otherwise a typo is
    indistinguishable from a genuinely empty scope. Returns the sorted
    list of absent prefixes (empty when all resolve), plus the sorted
    known set for the diagnostic. Store mode only: in legacy mode there
    is no registry to validate against, so the caller skips the check.
    """
    known = be.scopes()
    absent = sorted(
        p for p in (prefixes or ())
        if idresolve.resolve_prefix(p, known) is None
    )
    return absent, sorted(known)


def prefix_scope_error(absent, known, *, prog):
    """The shared UnknownPrefixError for an absent `--prefix` scope."""
    import errors  # noqa: E402  (lazy: keeps common.py import-cheap)

    return errors.UnknownPrefixError(
        "no such prefix in this store",
        flag="--prefix",
        unknown=",".join(absent),
        known=",".join(known) or "(none)",
    )


def enforce_prefix_scope(prefixes, be, *, prog, json_mode=False):
    """Refuse an absent `--prefix` scope; return exit 2, or None when OK.

    IM-238: one rule across every verb that takes `--prefix`. Legacy mode
    is skipped -- there is no prefix registry to validate a scope against.
    """
    import errors  # noqa: E402  (lazy: keeps common.py import-cheap)

    if be.legacy or not prefixes:
        return None
    absent, known = unknown_prefixes(prefixes, be)
    if not absent:
        return None
    err = prefix_scope_error(absent, known, prog=prog)
    print(err.format_stderr(prog, json_mode=json_mode), file=sys.stderr)
    return errors.EXIT_USAGE


def resolve_prefix_scope(raw, be, *, prog, json_mode=False):
    """Parse, validate, and canonicalize a `--prefix` scope. One rule.

    Returns `(prefixes, rc)`: `prefixes` is the canonicalized set, or None
    when the flag was absent (accept-all); `rc` is an exit code when the
    scope is unusable and None otherwise. Callers return `rc` unchanged.

    IM-236: every scoping verb goes through here. `index`, `ready`, and the
    two history verbs each carried their own copy of this sequence, and the
    copies diverged in two ways an agent could see -- a shape gate rejecting
    an ill-formed prefix with prose text on some verbs and nothing on
    others, and an unresolvable prefix falling back to `value.upper()`
    rather than passing through. The fallback was already unreachable in
    store mode (an unresolvable prefix exits 2 at `enforce_prefix_scope`
    first), and the shape gate is redundant with it: a token that cannot be
    a prefix is not a prefix this store has, so it surfaces through the one
    structured `unknown-prefix` payload that names the known set, rather
    than through a per-verb sentence.

    Order matters and is the `list` / `search` order: refuse an absent
    scope BEFORE canonicalizing, so the diagnostic names what the caller
    typed rather than a case-folded guess at it.
    """
    import errors as _errors  # noqa: E402  (lazy: keeps import cheap)
    import search as _search  # noqa: E402

    if raw is None:
        return None, None
    prefixes = _search.parse_csv_set(raw)
    if not prefixes:
        # Present but empty after parsing (`--prefix ""`, `--prefix ,`).
        # A usage error on every scoping verb, not accept-all. IM-238's rule
        # is that a scope naming nothing is a bad argument rather than a
        # zero-result, because a typo is otherwise indistinguishable from an
        # unscoped read -- and an unset variable expanding to "" is exactly
        # that typo. The two history verbs already refused it; `list` and
        # `search` widened to the whole store, which on `admin reap` would
        # have meant reaping every prefix instead of the one asked for.
        shown = raw if isinstance(raw, str) else ",".join(raw)
        emit_error(
            _errors.UsageError(
                "--prefix was given but names no prefix after parsing "
                f"{shown!r}; drop the flag to scope to the whole store",
                flag="--prefix",
                reason="empty-prefix-scope",
            ),
            prog=prog,
            json_mode=json_mode,
        )
        return None, _errors.EXIT_USAGE
    rc = enforce_prefix_scope(prefixes, be, prog=prog, json_mode=json_mode)
    if rc is not None:
        return None, rc

    def _note(before, after):
        print(f"{prog}: resolved {before} -> {after}", file=sys.stderr)

    return canonicalize_prefix_set(prefixes, be, emit_note=_note), None


def canonicalize_prefix_set(prefixes, be, *, emit_note=None):
    """Case-fold each scoping prefix to its known canonical form.

    ``--prefix`` on the read verbs scopes by prefix directory;
    previously ``--prefix im`` scoped to a non-existent ``im`` dir and
    returned nothing. This maps each raw prefix through
    ``idresolve.resolve_prefix`` against the store's real prefixes. An
    unknown or ambiguous prefix passes through unchanged (so scoping to a
    genuinely absent prefix keeps its existing empty-result behavior).
    ``prefixes`` is the parsed set (or None); returns the mapped set.
    """
    if not prefixes:
        return prefixes
    known = be.scopes()
    out = set()
    for p in prefixes:
        resolved = idresolve.resolve_prefix(p, known)
        if resolved is not None and resolved != p:
            if emit_note is not None:
                emit_note(p, resolved)
            out.add(resolved)
        else:
            out.add(p)
    return out
