"""`issue dep` -- author and read an issue's `depends_on` edges.

Dispatcher port of the flat ``issue-dep`` binary. Port, not
rewrite (design section 6): add/remove delegate to the shared
``editcore.apply_edits`` dep-edge engine (commit message ``dep <id>``,
authoring-time blocks-cycle guard, authoritative-reduced-list retract,
cross-prefix write-now/resolve-later); ``list`` is ``depcore``'s
lock-free reader reused verbatim. Only the argument surface and the reindex
call site (subprocess -> in-process ``reindex.reindex_after_mutation``) move.
Exit codes (0/1/2 + 3-7 loser-side contract) and the ``--json`` shape are
byte-identical to the flat binary.
"""

from __future__ import annotations

import argparse
import json
import sys

import depcore  # noqa: E402  -- issue-dep's lock-free list reader
import deps  # noqa: E402
import backend  # noqa: E402  (lib/ is on sys.path via the entrypoint)
import editcore as _EI  # noqa: E402  -- the relocated edit-issue data path
import errors  # noqa: E402

from . import common

# The one place this verb names itself; every diagnostic formats through
# it, so the surface manifest sees one name per verb and
# `surface.self-naming` is checkable (IM-239).
PROG = "issue dep"

VERB = "dep"
TIER = "tier1"
SUMMARY = "add, remove, or list an issue's depends_on edges"
ORDER = 45

# Surface-manifest declarations (IM-245); protocol table in lib/cli/__init__.py.
SURFACE_CLASS = "mutating"
SURFACE_STORE = "flag"
# IM-260 C2: converted -- every non-loser-side failure path exits through
# the branchable payload (the loser-side 3-7 contract was already
# structured). Ratchets: may never revert to `unconverted`.
SURFACE_STRUCTURED_ERRORS = "converted"
# IM-245: this verb declares no SURFACE_SYNONYMS because it registers no
# synonym spellings. `--type` and `--note` were its dependency-kind and
# dependency-note spellings through v3.4.x; IM-270 retired both, and each
# now exits 2 as an unknown argument.

_DESCRIPTION = """\
Author and read `depends_on` dependency edges.

  issue dep add    ID KIND:TARGET [--dep-note TEXT]
  issue dep remove ID KIND:TARGET | TARGET [--kind KIND]
  issue dep list   ID [--json]

KIND is one of blocks, parent-child, related, discovered-from. TARGET is a
PREFIX-NNN id (cross-prefix accepted, write-now/resolve-later). A
`blocks:TARGET` add that would close a cycle is refused (exit 1) before any
write. ID is always the issue that carries the edge. Direction rule for
parent-child: the CHILD carries the edge and TARGET is the parent (`add
CHILD parent-child:PARENT`), never the reverse; `issue admin validate`
flags any pair of issues that each name the other as parent. Removal reads the kind either way -- fused into the operand or from
--kind -- and refuses the two spellings disagreeing (exit 2). Removing the
last edge writes `depends_on: []` (never deletes the key). `list` acquires
no lock."""

_EPILOG = """\
Examples:
  issue dep add ABC-123 blocks:XYZ-9
  issue dep add ABC-124 parent-child:ABC-100 --dep-note "member of ABC-100"
  issue dep remove ABC-123 blocks:XYZ-9
  issue dep remove ABC-123 XYZ-9 --kind blocks
  issue dep list ABC-123 --json
"""
_EPILOG += common.CAPABILITY_EPILOG


def register(subparsers):
    p = subparsers.add_parser(
        VERB,
        help=SUMMARY,
        description=_DESCRIPTION,
        epilog=_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("command", nargs="?", metavar="COMMAND",
                   help="add | remove | list")
    p.add_argument("issue_id", nargs="?", metavar="ID")
    p.add_argument("operand", nargs="?", metavar="OPERAND",
                   help="KIND:TARGET (add) or [KIND:]TARGET (remove).")
    # IM-241: the dependency kind and the dependency note are one concept
    # each, spelled the same way on `dep` and on `edit` -- `--kind` and
    # `--dep-note`. This verb spelled them `--type` / `--note` through
    # v3.4.x, which collided with `--type` = issue type (search/list/create)
    # and `--note` = closing note (transition/complete); IM-270 retired both
    # spellings, so the collisions are gone.
    p.add_argument("--dep-note", default=None, dest="note", metavar="TEXT",
                   help="Note recorded on the new edge.")
    p.add_argument("--kind", default=None, dest="dep_type", metavar="KIND",
                   help="Dependency kind, where the operand does not "
                        "fuse it. On remove, restricts the removal to "
                        "edges of this kind.")
    common.add_json_flag(p)
    p.add_argument("--no-reindex", action="store_true")
    common.add_lock_timeout_flag(p, default=backend.DEFAULT_LOCK_TIMEOUT)
    common.add_store_flag(p)
    common.add_version_flag(p)
    common.structured_parser_errors(p, refine=refine_usage_error)
    p.set_defaults(_run=run)
    return p


_SUBCOMMANDS = ("add", "remove", "list")
_FORM = ("issue dep add ID KIND:TARGET | issue dep remove ID KIND:TARGET | "
         "issue dep list ID")
# Flag spellings agents guess for the subcommand / target (design
# docs/design/flag-vocabulary-review.md R2).
_GUESSED_FLAGS = {"--add": "add", "--remove": "remove", "--rm": "remove",
                  "--list": "list", "--to": None, "--target": None}


_VALUE_FLAGS = ("--dep-note", "--kind", "--store", "--lock-timeout")


def _separate_kind(message, argv):
    """`dep add|remove ID KIND TARGET`: KIND given as its own token."""
    if not argv or argv[0] != "dep":
        return None
    pos, skip = [], False
    for tok in argv[1:]:
        if skip:
            skip = False
        elif tok in _VALUE_FLAGS:
            skip = True
        elif not tok.startswith("-"):
            pos.append(tok)
    if (len(pos) >= 4 and pos[0] in ("add", "remove")
            and pos[2] in deps.IM_DEP_KINDS and pos[3] in message):
        return errors.UsageError(
            f"dependency kind and target are one operand: use KIND:TARGET, "
            f"e.g. `issue dep {pos[0]} {pos[1]} {pos[2]}:{pos[3]}` "
            f"(forms: {_FORM})",
            reason="dep-wrong-shape", flag=pos[2])
    return None


def refine_usage_error(message, argv=None):
    """Return a targeted UsageError for a guessed-flag argparse refusal.

    The dispatcher hands every argparse refusal of this verb here (see
    `common.structured_parser_errors`); None means "not a known wrong shape".
    """
    found = _separate_kind(message, argv)
    if found:
        return found
    for tok in message.replace(":", " ").split():
        if tok in _GUESSED_FLAGS:
            sub = _GUESSED_FLAGS[tok]
            ex = ("issue dep list ID" if sub == "list" else
                  f"issue dep {sub or 'add'} ID KIND:TARGET")
            return errors.UsageError(
                f"`{tok}` is not a flag of `issue dep`: the subcommand "
                f"and edge are positional, e.g. `{ex}` (forms: {_FORM})",
                reason="dep-wrong-shape", flag=tok)
    return None


def _store_commit_error(e):
    """Wrap the backend's CommitError into the branchable payload (IM-260).

    The store commit error predates the ContractError hierarchy;
    the verbs own the conversion. The message keeps the `store commit
    failed:` lead so existing greps match inside `detail=`.
    """
    detail = e.git_error or e.message
    recovery = (
        "file is on disk; fix and rerun any mutation to recover"
        if e.write_attempted else
        "no changes were written; fix the store and retry"
    )
    return errors.PreconditionError(
        f"store commit failed: {detail}",
        reason="store-commit-failed", recovery=recovery,
    )


def _do_edit(args, dep_actions) -> int:
    def _note(before, after):
        print(f"{PROG}: resolved {before} -> {after}", file=sys.stderr)

    be = common.open_backend(args.store)
    needs = {"write.conditional"}
    needs.update(backend.dep_capability(a[2]) for a in dep_actions if a[2])
    advisory, rc = common.require_capabilities(
        be, needs, prog=PROG, json_mode=args.json_mode)
    if rc is not None:
        return rc
    try:
        resolved = be.resolve(args.issue_id, emit_note=_note)
    except ValueError as e:
        common.emit_error(
            errors.UsageError(str(e), reason="invalid-id",
                              id=str(args.issue_id)),
            prog=PROG, json_mode=args.json_mode)
        return 2
    except errors.StoreIntegrityError as e:
        common.emit_error(e, prog=PROG, json_mode=args.json_mode)
        return e.exit_code
    issue_file = resolved.locator
    canonical_id = resolved.id

    if not resolved.exists:
        common.emit_error(
            errors.NotFoundError(f"issue file not found: {issue_file}",
                                 id=canonical_id, store=be.store_label()),
            prog=PROG, json_mode=args.json_mode)
        return 1

    try:
        summary = _EI.apply_edits(
            be,
            canonical_id,
            [],
            [],
            args.lock_timeout,
            message=f"dep {canonical_id}",
            reindex=not args.no_reindex,
            notices_to_stderr=args.json_mode,
            dep_actions=dep_actions,
        )
    except backend.CommitError as e:
        common.emit_error(_store_commit_error(e), prog=PROG,
                          json_mode=args.json_mode)
        return errors.EXIT_PRECONDITION
    except errors.ContractError as e:
        common.emit_error(e, prog=PROG, json_mode=args.json_mode)
        return e.exit_code
    except FileNotFoundError as e:
        common.emit_error(
            errors.NotFoundError(
                f"file disappeared between resolve and read: {e}",
                id=canonical_id),
            prog=PROG, json_mode=args.json_mode)
        return 1
    except ValueError as e:
        msg = str(e)
        if "not found" in msg:
            err = errors.NotFoundError(msg, id=canonical_id)
        else:
            err = errors.PreconditionError(msg, reason="edit-failed",
                                           id=canonical_id)
        common.emit_error(err, prog=PROG, json_mode=args.json_mode)
        return 1

    if args.json_mode:
        json.dump(
            {"id": canonical_id, "store": be.store_label(),
             "advisory": advisory, "changes": summary},
            sys.stdout, indent=2, sort_keys=False,
        )
        sys.stdout.write("\n")

    return 0


def _cmd_add(args) -> int:
    if not args.operand:
        common.emit_error(
            errors.UsageError("missing KIND:TARGET (use -h)",
                              reason="missing-operand"),
            prog="issue dep add", json_mode=args.json_mode)
        return 2
    try:
        target, kind = deps.split_operand(args.operand, args.dep_type,
                                          fused_required=True)
    except ValueError as e:
        common.emit_error(
            errors.UsageError(str(e), reason="bad-operand"),
            prog="issue dep add", json_mode=args.json_mode)
        return 2
    return _do_edit(args, [("add-dep", target, kind, args.note)])


def _cmd_remove(args) -> int:
    if not args.operand:
        common.emit_error(
            errors.UsageError("missing [KIND:]TARGET (use -h)",
                              reason="missing-operand"),
            prog="issue dep remove", json_mode=args.json_mode)
        return 2
    # IM-243: both spellings of the (kind, target) pair are accepted here --
    # the fused `KIND:TARGET` that `add` takes, and the split
    # `TARGET --kind KIND` this subcommand took alone through v3.4.x.
    try:
        target, kind = deps.split_operand(args.operand, args.dep_type)
    except ValueError as e:
        common.emit_error(
            errors.UsageError(str(e), reason="bad-operand"),
            prog="issue dep remove", json_mode=args.json_mode)
        return 2
    return _do_edit(args, [("remove-dep", target, kind)])


def run(args) -> int:
    if not args.command:
        common.emit_error(
            errors.UsageError("missing subcommand (add|remove|list); use -h",
                              reason="missing-subcommand"),
            prog=PROG, json_mode=args.json_mode)
        return 2
    if (args.command not in _SUBCOMMANDS and args.issue_id in _SUBCOMMANDS):
        sub = args.issue_id
        rest = " KIND:TARGET" if sub != "list" else ""
        common.emit_error(
            errors.UsageError(
                f"subcommand must come before the ID: use "
                f"`issue dep {sub} {args.command}{rest}`, not "
                f"`issue dep {args.command} {sub}`",
                reason="dep-wrong-shape", subcommand=sub),
            prog=PROG, json_mode=args.json_mode)
        return 2
    if args.command not in _SUBCOMMANDS:
        common.emit_error(
            errors.UsageError(
                f"unknown subcommand {args.command!r} "
                "(expected add, remove, or list)",
                reason="unknown-subcommand", subcommand=args.command),
            prog=PROG, json_mode=args.json_mode)
        return 2
    if not args.issue_id:
        common.emit_error(
            errors.UsageError("missing issue ID (use -h)",
                              reason="missing-id"),
            prog=PROG, json_mode=args.json_mode)
        return 2

    if args.command == "add":
        return _cmd_add(args)
    if args.command == "remove":
        return _cmd_remove(args)
    # list -- reuse the relocated lock-free reader verbatim.
    return depcore.cmd_list(args)
