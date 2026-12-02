"""`issue admin reap` -- clear expired TTL leases across the store (manual override).

Dispatcher port of the flat `issue-reap-expired-claims` binary.
This is the manual override; `issue start` / `issue ready` fold the reap in
automatically (WP3, per the design's evidence-review amendment). The data
path (``lib/lease.py``, ``lib/concurrency.py``, ``lib/frontmatter.py``) is
untouched.

Walks every ``<PFX>/<PFX>-NNN.md`` under the store, finds issues whose
top-level ``lease_until`` is in the past (or whose ``claim:`` block has a
missing/malformed ``lease_until``), and clears the claim, preserving
``claim_generation``. Valid (unexpired) claims are never touched. The scan,
the per-issue lock + re-verify + ``reap <id>`` commit, the ``--json`` shape,
and the 0/1/2/3 exit codes are byte-identical to the flat binary. The scan
and the per-issue reap live once, in ``_reap`` (shared with the `start` /
`ready` auto-reap, IM-301); this module owns only the CLI around them.
"""

from __future__ import annotations

import argparse
import json
import sys

import backend  # noqa: E402  (lib/ is on sys.path via the entrypoint)
import errors  # noqa: E402
import lease  # noqa: E402

from . import _reap, common

VERB = "reap"
TIER = "admin"
SUMMARY = "clear expired TTL leases across the store (manual override)"
ORDER = 40

# Surface-manifest declarations (IM-245); protocol table in lib/cli/__init__.py.
SURFACE_CLASS = "mutating"
# Resolves the store through the documented precedence chain and names it
# with `--store` (IM-251 measured the absent flag as a real gap; IM-275
# added it).
SURFACE_STORE = "flag"
# IM-260 C3: every failure path carries the branchable payload (the two
# store-resolution refusals; argparse refusals via
# `common.structured_parser_errors`; the prefix scope and the locked reap
# were already structured). The per-file skip notices are warnings on a
# successful pass, not failure exits. Ratchets: may never revert.
SURFACE_STRUCTURED_ERRORS = "converted"

_DESCRIPTION = """\
Clear expired TTL leases across the issue store. Finds issues whose
top-level lease_until is in the past (or whose claim: block has a
missing/malformed lease_until) and clears the claim: object and lease_until
field; claim_generation is preserved. A reaper note is appended to
## Implementation Notes. Valid (unexpired) claims are never touched.

The reaper is a privileged caller: it does not take or check
--claim-generation. It reconciles abandoned state rather than racing for
ownership. Store mode only."""

_EPILOG = """\
Exit codes:
  0  success (whether 0 or N claims were reaped)
  1  store unreadable / not resolvable / precondition failed
  2  argument / usage error
  3  concurrent-edit (per-issue lock timeout)

Examples:
  issue admin reap
  issue admin reap --dry-run
  issue admin reap --prefix IM,LI --json
  issue admin reap --store ~/personal/issues-store --no-reindex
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
        "--dry-run",
        action="store_true",
        dest="dry_run",
        help="Print what would be reaped without writing.",
    )
    common.add_prefix_scope_flag(
        p, help="Repeatable/comma-separated. Restrict the walk to these "
                "prefix directories.",
    )
    common.add_store_flag(p)
    common.add_json_flag(p)
    common.add_lock_timeout_flag(
        p, default=backend.DEFAULT_LOCK_TIMEOUT
    )
    common.add_no_reindex_flag(p)
    common.add_version_flag(p)
    common.structured_parser_errors(p)
    p.set_defaults(_run=run)
    return p


def run(args) -> int:
    # The one documented precedence chain, now including `--store`
    # (IM-275): --store -> ISSUE_STORE_ROOT -> .backend -> sentinel. The local copies
    # this verb carried resolved the same order minus the flag.
    be = common.open_backend(args.store)
    store_root = be.store_root
    json_mode = bool(getattr(args, "json_mode", False))
    advisory, rc = common.require_capabilities(
        be, ("write.conditional", "claim.lease"), prog="issue admin reap", json_mode=json_mode)
    if rc is not None:
        return rc
    if store_root is None:
        common.emit_error(
            errors.PreconditionError(
                "store mode required -- set ISSUE_STORE_ROOT or run inside "
                "a project with a .issues/.migrated-to-store sentinel (see "
                "`issue admin migrate`)",
                reason="store-unresolvable"),
            prog="issue admin reap", json_mode=json_mode)
        return errors.EXIT_PRECONDITION
    if not be.available():
        common.emit_error(
            errors.PreconditionError(
                f"store root does not exist or is not a directory: "
                f"{store_root}",
                reason="store-unresolvable", store=be.store_label()),
            prog="issue admin reap", json_mode=json_mode)
        return errors.EXIT_PRECONDITION

    # IM-238 (an absent scope is an argument error, exit 2), IM-277 (the
    # scope case-folds, so `--prefix im` reaps the IM prefix), and IM-236
    # (the scope is a list, as it is on every other scoping verb) are all
    # one call to the shared resolver. The announcement goes to stderr so
    # --json stdout stays one clean document.
    prefixes, rc = common.resolve_prefix_scope(
        args.prefix, be, prog="issue admin reap",
        json_mode=bool(getattr(args, "json_mode", False)),
    )
    if rc is not None:
        return rc

    now = lease.now_utc()
    def _warn_unreadable(path, e):
        print(f"issue admin reap: skipping {path}: {e}", file=sys.stderr)

    candidates = _reap.scan_expired(
        be, prefixes, now, on_unreadable=_warn_unreadable
    )

    reaped = []
    if args.dry_run:
        reaped = [
            {
                "id": c["id"],
                "assignee": c["assignee"],
                "lease_until": c["lease_until"],
                "claim_generation": c["claim_generation"],
            }
            for c in candidates
        ]
    else:
        for c in candidates:
            try:
                record = _reap.reap_one(
                    be, c["id"], args.lock_timeout, now,
                )
            except errors.ContractError as e:
                print(
                    e.format_stderr("issue admin reap", json_mode=args.json_mode),
                    file=sys.stderr,
                )
                return e.exit_code
            except backend.CommitError as e:
                print(e.format_stderr("issue admin reap"), file=sys.stderr)
                return errors.EXIT_PRECONDITION
            if record is not None:
                reaped.append(record)

        # One index write per PASS, not per reclaimed issue: a reap stamps
        # `updated:`, so every reclaimed row goes stale in INDEX.md, and the
        # regenerator is whole-store (IM-271). Best-effort, and skipped
        # entirely when nothing was reaped -- a no-op pass has nothing to
        # reindex. `--dry-run` writes nothing, so it never reindexes.
        if reaped and not args.no_reindex:
            _reap.reindex_after_reap(be, to_stderr=args.json_mode)

    if args.json_mode:
        json.dump(
            {"reaped": reaped, "dry_run": args.dry_run,
             "advisory": advisory},
            sys.stdout,
            sort_keys=False,
        )
        sys.stdout.write("\n")
    else:
        verb = "Would reap" if args.dry_run else "Reaped"
        for r in reaped:
            print(
                f"{verb} {r['id']}: claim by {r['assignee']} expired "
                f"(lease_until {r['lease_until']}, generation "
                f"{r['claim_generation']} preserved)"
            )
        if not reaped:
            print("No expired claims.")
        else:
            print(f"{verb} {len(reaped)} expired claim(s).")

    return 0
