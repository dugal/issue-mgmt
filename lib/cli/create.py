"""`issue create` -- create a new issue file in the resolved store/dir.

Port of the flat bash ``new-issue.sh`` onto the consolidated dispatcher.
The data path is unchanged: same store/legacy resolution,
same ``<store>/.repos`` registry lookup + ``.prefix`` cross-validation, same
template-resolution order, same ID assignment, same
store-mutation commit (``create <id>``), and the same fused
``NAME=TEXT`` / ``--from-file`` body seeding and ``--json`` shape.
The seeding flag is spelled ``--set-section`` since IM-257; it was
``--section`` through v3.4.x, which collided with the section SELECTOR
that spelling carries on ``edit`` / ``note`` / ``show``.
Only two things move: bash -> Python, and the post-write reindex switches
from subprocessing the sibling ``reindex-issues`` to the in-process seam
(``reindex.reindex_after_mutation`` -> ``reindex_core``), killing the
sibling-subprocess failure class on this surface.

Exit codes match the flat binary: 0 success; 1 precondition (unregistered
repo, prefix mismatch, non-git store mode without ``--repo``, unreadable
``--from-file``, missing template, invalid type/priority, wrong positional
count, unreadable ``--set-section-file``); 2 argument/usage
(``--set-section[-file]``/``--from-file`` mutual exclusion, malformed
seed operand, stdin named by more than one ``--set-section-file``,
and -- since IM-248 -- the
zero-positional form
with a non-TTY stdin, which used to exit 1 through an unhandled
``EOFError`` traceback out of the prompt). The store-commit-lock path
surfaces the 3-7 loser-side contract unchanged.

Id allocation (IM-299): the next id is picked and the file written under
one per-prefix create lock inside ``backend.create`` (taken outside the
store commit lock), and the file is published with an exclusive create,
so concurrent creates in one prefix never
share an id or overwrite each other. A create-lock timeout, or a file that
a lock-bypassing writer landed at the allocated id, is ``concurrent-edit``
(exit 3): retry once.
"""

from __future__ import annotations

import argparse
import json as _json
import os
import sys

import backend  # noqa: E402  (lib/ is on sys.path via the entrypoint)
import editcore as _ei  # noqa: E402  -- shared ordered-flag action + reader
import frontmatter as _fm  # noqa: E402
import repo as _repo  # noqa: E402
import validate as _validate_mod  # noqa: E402  -- owns the type list

from . import common

# The one place this verb names itself; the hand-written usage line
# below formats through it (IM-239).
PROG = "issue create"

VERB = "create"
TIER = "tier1"
SUMMARY = "create a new issue in the resolved store (or legacy .issues/)"
ORDER = 10

# Surface-manifest declarations (IM-245); protocol table in lib/cli/__init__.py.
SURFACE_CLASS = "mutating"
SURFACE_STORE = "flag"
# IM-260 C2: converted -- every non-loser-side failure path exits through
# the branchable payload (the loser-side 3-7 contract was already
# structured). Ratchets: may never revert to `unconverted`.
SURFACE_STRUCTURED_ERRORS = "converted"
# IM-250 / IM-262: `created` is the new issue's own creation date, read from
# the clock and written into the record -- record content, not a stamp
# describing this render. Declared so an ambient value cannot reach `--json`
# undeclared; `tests/test_surface_ambient_fields.py` measures it.
SURFACE_RECORD_FIELDS = ("created",)

VALID_TYPES = _validate_mod.ALLOWED_TYPES
VALID_PRIORITIES = ("high", "medium", "low")

_DESCRIPTION = """\
Create a new PREFIX-NNN issue file. Non-interactive with three positionals
(title type priority); with none, prompts interactively -- which needs a TTY
on stdin, and is otherwise refused with an argument error rather than a
prompt nobody can answer.

Store mode is selected (highest precedence) by --store ROOT, the
ISSUE_STORE_ROOT environment variable, or a nearest
.issues/.migrated-to-store sentinel; the repo identity is the main
checkout's basename (override with --repo NAME) and its prefix is looked up
in <store>/.repos (run `issue admin init-project` to register). A local
.issues/.prefix, when present, is cross-validated against the registry.
Legacy mode (none of the above) writes to the nearest .issues/ walking up
from cwd."""

_EPILOG = """\
Body seeding:
  --set-section NAME=TEXT
                        (repeatable) set ## NAME's body to TEXT, or append a
                        new ## NAME section if absent. Same fused-pair shape
                        as `issue edit --set FIELD=VALUE`, one plane over.
  --set-section-file NAME=PATH
                        (repeatable) the same, reading the body from PATH
                        ('-' = stdin, at most once) -- the file sibling of
                        --set-section, as --replace-file is of --replace on
                        `issue edit`. Seeds apply in argv order across both
                        flags; template sections not named keep their place.
  --from-file PATH      use PATH verbatim as the WHOLE issue body ('-' =
                        stdin). It replaces the template body entirely, so
                        no template section (e.g. ## Implementation Notes)
                        is present unless PATH contains it. Mutually
                        exclusive with --set-section / --set-section-file.

Examples:
  issue create "Fix embedding bug" bug high
  issue create --repo issue-mgmt "Add CLI" feature medium
  issue create "Spike: design X" spike medium --set-section "Summary=Pitch."
  issue create "Bug: X" bug high --set-section-file Summary=summary.md \\
      --set-section-file "Acceptance Criteria=-" < criteria.md
  cat draft.md | issue create "Decision: ADR-001" decision low --from-file -
  issue create "Json out" feature low --json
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
    p.add_argument(
        "words",
        nargs="*",
        metavar="TITLE TYPE PRIORITY",
        help="Provide all three for non-interactive create, or none to prompt.",
    )
    p.add_argument(
        "--repo",
        default="",
        metavar="NAME",
        help="Override the repo identity used for the registry lookup.",
    )
    # IM-257: the fused NAME=TEXT operand is spelled `--set-section`, not
    # `--section`. `--section` names an EXISTING section on `edit` / `note` /
    # `show`; carrying that spelling here made one flag mean two things, which
    # `surface.one-meaning-per-flag` forbids. The grammar is unchanged -- a
    # repeatable fused pair, the shape `issue edit --set FIELD=VALUE` already
    # carries on the frontmatter plane.
    #
    # IM-316: `--set-section-file NAME=PATH` is its file sibling, spelled by
    # the rule `edit` already carries (`--replace` / `--replace-file`): the
    # `-file` suffix means "the same operation, operand read from PATH
    # ('-' = stdin)". Both record into one argv-ordered list (the shared
    # `_OrderedFlagAction`) so seeds interleave in the order given.
    p.add_argument(
        "--set-section",
        action=_ei._OrderedFlagAction,
        default=[],
        metavar="NAME=TEXT",
        dest="set_sections",
        help="Repeatable. Set a body section's content at creation time.",
    )
    p.add_argument(
        "--set-section-file",
        action=_ei._OrderedFlagAction,
        default=[],
        metavar="NAME=PATH",
        dest="set_section_files",
        help="Repeatable. Set a body section's content at creation time "
             "from PATH ('-' = stdin).",
    )
    p.add_argument(
        "--from-file",
        default="",
        metavar="PATH",
        dest="from_file",
        help="Use PATH ('-' = stdin) verbatim as the WHOLE body; template "
             "sections are not added (excludes --set-section[-file]).",
    )
    common.add_json_flag(p)
    common.add_store_flag(p)
    common.add_lock_timeout_flag(p)
    common.add_no_reindex_flag(p)
    common.add_version_flag(p)
    common.structured_parser_errors(p)
    p.set_defaults(_run=run)
    return p


def _build_issue_text(template, id_, title, type_, priority, today,
                      sections, from_file_path) -> str:
    """Build the new issue's text from the template text (the port of
    new-issue.sh's PYEOF body builder, byte-for-byte)."""
    content = template

    parts = content.split("---", 2)
    fm_raw = parts[1].strip() if len(parts) >= 3 else ""
    body_raw = parts[2] if len(parts) >= 3 else ""

    fm_subs = {
        "id": id_,
        "title": f'"{title}"',
        "type": type_,
        "status": "open",
        "priority": priority,
        "created": today,
        "updated": today,
        "branch": '""',
        "tags": "[]",
    }

    fm_lines = []
    for line in fm_raw.split("\n"):
        if ":" in line:
            key = line.split(":", 1)[0].strip()
            if key in fm_subs:
                fm_lines.append(f"{key}: {fm_subs[key]}")
                continue
        fm_lines.append(line)

    if from_file_path:
        with open(from_file_path, encoding="utf-8") as f:
            body_text = f.read()
        if not body_text.endswith("\n"):
            body_text += "\n"
    else:
        # Fence-aware (IM-139): a fenced `## ` line in the template is
        # content, not a section header to scaffold.
        section_names = _fm.list_section_names(body_raw)
        body_chunks = [f"\n## {n}\n" for n in section_names] + ["\n"]
        body_text = "".join(body_chunks)

    for name, text in sections:
        try:
            body_text = _fm.edit_section(body_text, name, "replace", text)
        except ValueError:
            trimmed = body_text.rstrip("\n")
            text_norm = text.rstrip("\n")
            body_text = trimmed + "\n\n## " + name + "\n\n" + text_norm + "\n"

    return "---\n" + "\n".join(fm_lines) + "\n" + "---\n" + body_text


def _validate(value, options, label, json_mode=False):
    if value not in options:
        import errors as _errors
        common.emit_error(
            _errors.PreconditionError(
                f"invalid {label} '{value}'. Must be one of: "
                f"{' '.join(options)}",
                reason=f"invalid-{label}", value=value,
                valid=",".join(options)),
            prog=PROG, json_mode=json_mode)
        return False
    return True


def _stdin_is_tty() -> bool:
    """Whether the zero-positional prompt has anyone to ask.

    Defensive about the probe itself: a detached or already-closed stdin can
    raise rather than answer, and a traceback out of the no-traceback guard
    would be the funniest possible bug. An unanswerable probe reads as "not
    a TTY", which is the refusing branch.
    """
    try:
        return bool(sys.stdin is not None and sys.stdin.isatty())
    except (OSError, ValueError):
        return False


def run(args) -> int:
    # --- argument shape / body-input validation (new-issue.sh order) ---
    import errors as _errors
    # IM-316: both seed flags record into one argv-ordered list; each entry
    # is (flag, NAME, operand). Pure argv checks here -- no I/O until the
    # non-TTY refusal below has run.
    seeds = []
    stdin_seed_by = None
    for flag, spec in getattr(args, "ordered_section_flags", None) or []:
        operand = "TEXT" if flag == "--set-section" else "PATH"
        if "=" not in spec:
            common.emit_error(
                _errors.UsageError(
                    f"{flag} requires NAME={operand} format (got '{spec}')",
                    reason="bad-operand", flag=flag),
                prog=PROG, json_mode=args.json_mode)
            return 2
        name, _, value = spec.partition("=")
        if not name:
            common.emit_error(
                _errors.UsageError(
                    f"{flag} NAME must be non-empty",
                    reason="bad-operand", flag=flag),
                prog=PROG, json_mode=args.json_mode)
            return 2
        if flag == "--set-section-file" and value == "-":
            # The edit-side rule (cli.edit-error-contracts): stdin can be
            # read once, so PATH=='-' may appear at most once.
            if stdin_seed_by is not None:
                common.emit_error(
                    _errors.UsageError(
                        f"{flag} {name}=-: stdin already consumed by "
                        f"{stdin_seed_by} (PATH=='-' may appear in at most "
                        "one --set-section-file per invocation)",
                        reason="bad-operand", flag=flag),
                    prog=PROG, json_mode=args.json_mode)
                return 2
            stdin_seed_by = f"{flag} {name}=-"
        seeds.append((flag, name, value))

    if seeds and args.from_file:
        flags = sorted({f for f, _, _ in seeds})
        common.emit_error(
            _errors.UsageError(
                f"{' / '.join(flags)} and --from-file are mutually exclusive",
                reason="conflicting-flags",
                flags=",".join(flags + ["--from-file"])),
            prog=PROG, json_mode=args.json_mode)
        return 2

    # IM-248: the zero-positional form prompts, and an unanswerable prompt is
    # an argv-shape problem -- knowable here, before any store is resolved or
    # any directory created. `surface.non-interactive` requires the refusal to
    # name what supplies the value instead; `surface.no-traceback` requires it
    # to be a diagnostic rather than the EOFError `input()` raises on a closed
    # stdin (and rather than the indefinite block a live pipe produced).
    # Checked ahead of the stdin staging below so `--from-file -` cannot
    # consume a stream the verb is about to refuse.
    if not args.words and not _stdin_is_tty():
        common.emit_error(
            _errors.UsageError(
                "stdin is not a TTY, so the interactive prompt for title, "
                "type and priority cannot be answered -- pass them "
                f"positionally instead ({PROG} TITLE TYPE PRIORITY), "
                "seeding the body with --set-section NAME=TEXT, "
                "--set-section-file NAME=PATH, or --from-file PATH if "
                "wanted",
                reason="non-interactive-stdin",
            ),
            prog=PROG,
            json_mode=args.json_mode,
        )
        return _errors.EXIT_USAGE

    # IM-316: read file-sourced seeds (stdin included) now, then hold every
    # seed to the IM-291 escaping-header guard -- before any store is
    # resolved or any directory created. --from-file stays verbatim and
    # unguarded: that flag's promise is that the caller owns the structure,
    # exactly as `edit --replace-body-file` does.
    section_pairs = []
    for flag, name, value in seeds:
        if flag == "--set-section-file":
            try:
                text = _ei._read_op_file(value)
            except _ei.OperandInputError as e:
                common.emit_error(
                    _errors.PreconditionError(
                        f"{flag} {name}: {e}", reason="unreadable-file",
                        flag=flag, file=value),
                    prog=PROG, json_mode=args.json_mode)
                return 1
        else:
            text = value
        try:
            _fm.check_body_nests(
                text, "", f"{flag} {name!r}",
                "give it its own section with --set-section-file "
                "NAME=PATH (or --set-section NAME=TEXT)")
        except ValueError as e:
            common.emit_error(
                _errors.UsageError(str(e), reason="escaping-header",
                                   flag=flag),
                prog=PROG, json_mode=args.json_mode)
            return 2
        section_pairs.append((name, text))

    # Stage stdin / from-file content up front so I/O errors fail fast.
    from_file_staged = ""
    if args.from_file == "-":
        import tempfile
        fd, from_file_staged = tempfile.mkstemp(prefix="issue-create-stdin.")
        with os.fdopen(fd, "wb") as f:
            f.write(sys.stdin.buffer.read())
    elif args.from_file:
        if not os.access(args.from_file, os.R_OK):
            common.emit_error(
                _errors.PreconditionError(
                    f"--from-file path not readable: {args.from_file}",
                    reason="unreadable-file", flag="--from-file",
                    file=args.from_file),
                prog=PROG, json_mode=args.json_mode)
            return 1
        from_file_staged = args.from_file

    try:
        return _run_inner(args, section_pairs, from_file_staged)
    finally:
        if args.from_file == "-" and from_file_staged:
            try:
                os.unlink(from_file_staged)
            except OSError:
                pass


def _run_inner(args, section_pairs, from_file_staged) -> int:
    import errors as _errors
    be = common.open_backend(args.store)
    # IM-317: --set-section (and, IM-316, --set-section-file) addresses
    # level-2 sections in the rendered body, the same section addressing
    # `edit` section ops, `note`, and `show --section` need. Plain create
    # and --from-file (verbatim body) are required core.
    advisory, rc = common.require_capabilities(
        be, ("body.sections",) if section_pairs else (),
        prog=PROG, json_mode=args.json_mode)
    if rc is not None:
        return rc
    store_root = be.store_root

    if not be.legacy:
        # --- Store mode ---
        if args.repo:
            repo_name = args.repo
        else:
            repo_name = _repo.resolve_main_basename()
            if not repo_name:
                common.emit_error(
                    _errors.PreconditionError(
                        "store mode requires --repo NAME or a git "
                        f"repository (cwd: {os.getcwd()})",
                        reason="no-repo-identity"),
                    prog=PROG, json_mode=args.json_mode)
                return 1

        registry_prefix = be.registered_scope(repo_name)
        if not registry_prefix:
            common.emit_error(
                _errors.PreconditionError(
                    f"repo '{repo_name}' is not registered in "
                    f"{store_root}/.repos; run 'issue admin init-project' "
                    "to register this project",
                    reason="unregistered-repo", repo=repo_name),
                prog=PROG, json_mode=args.json_mode)
            return 1

        local_prefix = be.declared_scope()
        if local_prefix and local_prefix != registry_prefix:
            common.emit_error(
                _errors.PreconditionError(
                    f"prefix mismatch for repo '{repo_name}': "
                    f"registry ({store_root}/.repos) says "
                    f"{registry_prefix}, local ({be.anchor / '.prefix'}) "
                    f"says {local_prefix}",
                    reason="prefix-mismatch", repo=repo_name,
                    registry=registry_prefix, local=local_prefix),
                prog=PROG, json_mode=args.json_mode)
            return 1

        prefix = registry_prefix
    else:
        # --- Legacy mode ---
        if not be.available(legacy_ok=True):
            common.emit_error(
                _errors.PreconditionError(
                    f"issues directory not found at {be.anchor}",
                    reason="store-unresolvable"),
                prog=PROG, json_mode=args.json_mode)
            return 1
        # An empty .prefix is used as written, as it always was.
        declared = be.declared_scope()
        prefix = declared if declared is not None else "ISSUE"

    template = be.template(prefix)
    if not template:
        common.emit_error(
            _errors.PreconditionError(
                "ISSUE-TEMPLATE.md not found. Install issue-mgmt via "
                "Homebrew or place a template under <store>/ or "
                f"<store>/{prefix}/.",
                reason="missing-template"),
            prog=PROG, json_mode=args.json_mode)
        return 1

    # --- Collect title/type/priority ---
    words = args.words
    if len(words) >= 3:
        title, type_, priority = words[0], words[1], words[2]
        if not _validate(type_, VALID_TYPES, "type", args.json_mode):
            return 1
        if not _validate(priority, VALID_PRIORITIES, "priority",
                         args.json_mode):
            return 1
    elif len(words) == 0:
        title = input("Title: ")
        type_ = input(f"Type [{'/'.join(VALID_TYPES)}]: ")
        if not _validate(type_, VALID_TYPES, "type", args.json_mode):
            return 1
        priority = input("Priority [high/medium/low]: ")
        if not _validate(priority, VALID_PRIORITIES, "priority",
                         args.json_mode):
            return 1
    else:
        common.emit_error(
            _errors.PreconditionError(
                "provide 0 or 3 positional arguments (title type priority); "
                f'usage: {PROG} [--repo NAME] ["title" type priority]',
                reason="bad-positional-count"),
            prog=PROG, json_mode=args.json_mode)
        return 1

    today = __import__("datetime").date.today().isoformat()
    if (not be.legacy and args.json_mode
            and not os.environ.get("ISSUE_MGMT_NO_AUTOCOMMIT")):
        os.environ["ISSUE_MGMT_STDERR_JSON"] = "1"

    def _render(issue_id):
        return _build_issue_text(
            template, issue_id, title, type_, priority, today,
            section_pairs, from_file_staged,
        )

    def _announce(created):
        if not args.json_mode:
            print(f"Created: {created.id}")

    # IM-299: id allocation and the write are ONE atomic backend step, so
    # two concurrent creates can neither pick the same id nor overwrite
    # each other.
    try:
        created = be.create(
            prefix, _render,
            reindex=not args.no_reindex,
            lock_timeout=args.lock_timeout,
            notices_to_stderr=args.json_mode,
            on_written=_announce,
        )
    except backend.CommitError as e:
        detail = e.git_error or e.message
        recovery = (
            "file is on disk; fix and rerun any mutation to recover"
            if e.write_attempted else
            "no changes were written; fix the store and retry"
        )
        common.emit_error(
            _errors.PreconditionError(
                f"store commit failed: {detail}",
                reason="store-commit-failed", recovery=recovery),
            prog=PROG, json_mode=args.json_mode)
        return _errors.EXIT_PRECONDITION
    except _errors.ContractError as e:
        # create-lock or store-commit-lock timeout, or an exclusive-create
        # collision -> ConcurrentEdit (exit 3), etc.
        common.emit_error(e, prog=PROG, json_mode=args.json_mode)
        return e.exit_code

    issue_id = created.id
    if args.json_mode:
        obj = {
            "id": issue_id,
            "store": be.store_label(),
            "advisory": advisory,
            "prefix": prefix,
            "title": title,
            "type": type_,
            "priority": priority,
            "created": today,
            "sections_applied": [name for name, _ in section_pairs],
            "from_file": (
                None
                if (not args.from_file or args.from_file == "-")
                else os.path.abspath(args.from_file)
            ),
        }
        _json.dump(obj, sys.stdout)
        sys.stdout.write("\n")

    return 0
