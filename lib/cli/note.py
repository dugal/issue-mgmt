"""`issue note` -- append a date-stamped line to Implementation Notes.

Dispatcher port of the flat ``issue-note`` binary. Port, not
rewrite (design section 6): it reuses the ``notecore`` helpers
(``resolve_date``, ``read_text``) and delegates the mutation to the shared
``editcore.apply_edits`` lock+snapshot+atomic-write+commit path (commit
message ``note <id>``), exactly as the flat binary does. Only the argument
surface and the reindex call site (subprocess -> in-process
``reindex.reindex_after_mutation``) move. Exit codes and the ``--json`` shape
are byte-identical: 0 ok; 1 not-found / section-not-found; 2 usage / bad
--date / escaping-header; 3 concurrent-edit.
"""

from __future__ import annotations

import json
import sys

import backend  # noqa: E402  (lib/ is on sys.path via the entrypoint)
import editcore as _EI  # noqa: E402  -- the relocated edit-issue data path
import errors  # noqa: E402
import notecore as _note  # noqa: E402  -- issue-note's date/text helpers

from . import common

# The one place this verb names itself; every diagnostic formats through
# it, so the surface manifest sees one name per verb and
# `surface.self-naming` is checkable (IM-239).
PROG = "issue note"

VERB = "note"
TIER = "tier1"
SUMMARY = "append a date-stamped line to an issue's Implementation Notes"
ORDER = 50

# Surface-manifest declarations (IM-245); protocol table in lib/cli/__init__.py.
SURFACE_CLASS = "mutating"
SURFACE_STORE = "flag"
# IM-260 C2: converted -- every non-loser-side failure path exits through
# the branchable payload (the loser-side 3-7 contract was already
# structured). Ratchets: may never revert to `unconverted`.
SURFACE_STRUCTURED_ERRORS = "converted"
# IM-250 / IM-262: both clock-derived and both persisted into the issue --
# `date` is the note's date and `note` is the `<date>: <text>` line appended
# to the body, so the date rides inside it too.
SURFACE_RECORD_FIELDS = ("date", "note")

_DESCRIPTION = """\
Append `<date>: <text>` to a level-2 section (default ## Implementation
Notes). ## Implementation Notes is created at the end of the body when
absent, as every transition does; any other --section must already exist
(the error names the `issue edit --add-section` recovery). --section is
repeatable: the same line is appended to each named
section as one atomic edit. A single positional `-` reads the note text from
stdin. Convenience wrapper over `issue edit --section NAME --append`;
inherits its per-issue lock, atomic write, and commit."""

_EPILOG = """\
Examples:
  issue note IM-072 "started work on the note verb"
  echo "drafted SKILL.md" | issue note IM-072 -
  issue note IM-072 "back-dated" --date 2026-05-29
  issue note IM-079 "design decision recorded" --section Design
  issue note IM-079 "lands in both" --section Design --section Summary
"""
_EPILOG += common.CAPABILITY_EPILOG


def register(subparsers):
    p = subparsers.add_parser(
        VERB,
        help=SUMMARY,
        description=_DESCRIPTION,
        epilog=_EPILOG,
        formatter_class=__import__("argparse").RawDescriptionHelpFormatter,
    )
    p.add_argument("issue_id", nargs="?", metavar="ID")
    p.add_argument("text", nargs="?", metavar="TEXT",
                   help="Note text, or '-' to read from stdin.")
    p.add_argument("--date", default=None, metavar="YYYY-MM-DD",
                   help="Override the date prefix (default: today).")
    # IM-257: repeatable, as on `edit` and `show`. Registered as a plain
    # store through v3.4.x, so a second --section silently won and the first
    # was never written -- the shape IM-269 fixed for --status. Default is
    # resolved in run(), not here: an argparse `append` default is mutated in
    # place by the first occurrence.
    p.add_argument("--section", action="append", default=None, metavar="NAME",
                   dest="sections",
                   help="Repeatable. Target level-2 section(s) "
                        "(default: Implementation Notes).")
    common.add_json_flag(p)
    p.add_argument("--no-reindex", action="store_true")
    common.add_lock_timeout_flag(p, default=backend.DEFAULT_LOCK_TIMEOUT)
    common.add_store_flag(p)
    common.add_version_flag(p)
    common.structured_parser_errors(p)
    p.set_defaults(_run=run)
    return p




def _shell_quote(text):
    """Quote a section name for the copy-pasteable recovery command."""
    import shlex
    return shlex.quote(text)


def _store_commit_error(e):
    """Wrap the backend's CommitError into the branchable payload (IM-260).

    The store commit error predates the ContractError hierarchy;
    the verbs own the conversion. The message keeps the `store commit
    failed:` lead so existing greps match inside `detail=`.
    """
    import errors as _errors
    detail = e.git_error or e.message
    recovery = (
        "file is on disk; fix and rerun any mutation to recover"
        if e.write_attempted else
        "no changes were written; fix the store and retry"
    )
    return _errors.PreconditionError(
        f"store commit failed: {detail}",
        reason="store-commit-failed", recovery=recovery,
    )


def run(args) -> int:
    if not args.issue_id:
        common.emit_error(
            errors.UsageError("missing issue ID (use -h)",
                              reason="missing-id"),
            prog=PROG, json_mode=args.json_mode)
        return 2
    if args.text is None:
        common.emit_error(
            errors.UsageError(
                "missing note text (positional arg, or '-' for stdin)",
                reason="missing-text"),
            prog=PROG, json_mode=args.json_mode)
        return 2

    try:
        date = _note.resolve_date(args.date)
    except ValueError as e:
        common.emit_error(
            errors.UsageError(str(e), reason="invalid-value", flag="--date"),
            prog=PROG, json_mode=args.json_mode)
        return 2

    text = _note.read_text(args.text)
    if not text.strip():
        common.emit_error(
            errors.UsageError("note text is empty", reason="missing-text"),
            prog=PROG, json_mode=args.json_mode)
        return 2

    payload = f"{date}: {text}"

    sections = args.sections or [_note.DEFAULT_SECTION]
    seen = set()
    for name in sections:
        if name in seen:
            # Appending one dated line to one section twice is never the
            # intent, and apply_edits would do it silently.
            common.emit_error(
                errors.UsageError(
                    f"--section {name!r} named more than once",
                    reason="bad-operand", flag="--section"),
                prog=PROG, json_mode=args.json_mode)
            return 2
        seen.add(name)

    label = ("section " + ", ".join(repr(n) for n in sections))
    try:
        _EI._check_body_nests(payload, "note", label)
    except ValueError as e:
        common.emit_error(
            errors.UsageError(str(e), reason="escaping-header"),
            prog=PROG, json_mode=args.json_mode)
        return 2

    def _resolved_note(before, after):
        print(f"{PROG}: resolved {before} -> {after}", file=sys.stderr)

    be = common.open_backend(args.store)
    advisory, rc = common.require_capabilities(
        be, ("write.conditional", "body.sections"), prog=PROG, json_mode=args.json_mode)
    if rc is not None:
        return rc
    try:
        resolved = be.resolve(args.issue_id, emit_note=_resolved_note)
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

    # IM-278: `## Implementation Notes` is the audit section every
    # transition creates when absent (frontmatter.append_or_create_section),
    # so note self-heals it too and the two write paths agree. Any other
    # named section must already exist: creating it silently would turn a
    # typo into a new section, so that miss fails naming the recovery.
    section_actions = [
        ("ensure-append", name, payload) if name == _note.DEFAULT_SECTION
        else ("edit", name, "append", payload)
        for name in sections
    ]

    try:
        summary = _EI.apply_edits(
            be,
            canonical_id,
            [],
            section_actions,
            args.lock_timeout,
            message=f"note {canonical_id}",
            reindex=not args.no_reindex,
            notices_to_stderr=args.json_mode,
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
            missing = next((n for n in sections
                            if repr(n) in msg), None)
            fields = {"id": canonical_id}
            if missing is not None:
                fields["section"] = missing
                fields["recovery"] = (
                    f"issue edit {canonical_id} --add-section "
                    f"{_shell_quote(missing)} --at-end"
                )
            err = errors.NotFoundError(msg, **fields)
        else:
            err = errors.PreconditionError(msg, reason="edit-failed",
                                           id=canonical_id)
        common.emit_error(err, prog=PROG, json_mode=args.json_mode)
        return 1

    if args.json_mode:
        json.dump(
            {
                "id": canonical_id,
                "store": be.store_label(),
                "advisory": advisory,
                "date": date,
                "sections": list(sections),
                "note": payload,
                "changes": summary,
            },
            sys.stdout, indent=2, sort_keys=False,
        )
        sys.stdout.write("\n")

    return 0
