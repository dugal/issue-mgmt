"""`issue capabilities` -- the backend's declared capability strengths.

The discovery read of the capability-tiered contract (IM-304; design
``docs/design/backend-routing.md`` Q1). The verb surface is one contract
served by more than one backend, and a backend declares, per named
capability, whether it enforces it, provides it best-effort (advisory),
or does not support it. This verb prints that declaration for the
backend this invocation resolves to, so a caller can branch BEFORE
composing a call rather than learn from a refusal.

Why a Tier-1 verb of its own: its subject is the backend a repo's verbs
are routed to, resolved through the same precedence as every routine
read, and it must answer on every backend -- so it is not an `admin`
verb (those administer the local store) -- and it returns rows of a
different shape from any issue read, so it is not a flag on one (a flag
that swaps a verb's whole output shape would break one-shape-per-verb).

The rows come from the one table in ``lib/backend.py`` -- the same table
the refusal path (`reason=capability-unsupported`) checks -- and are
never restated here.
"""

from __future__ import annotations

import argparse
import json
import sys

import backend  # noqa: E402  (lib/ is on sys.path via the entrypoint)
import errors  # noqa: E402
import jsonfields  # noqa: E402

from . import common

VERB = "capabilities"
TIER = "tier1"
SUMMARY = "show which capabilities this repo's backend enforces"
ORDER = 95

# Surface-manifest declarations (IM-245); protocol table in lib/cli/__init__.py.
SURFACE_CLASS = "enumeration-read"
SURFACE_STORE = "flag"
# Born converted (the ratchet in surface.structured-errors): argparse
# refusals and the field-selection refusal both carry the payload.
SURFACE_STRUCTURED_ERRORS = "converted"

PROG = "issue capabilities"

# Top-level keys of each per-capability --json object.
VALID_JSON_FIELDS = ("capability", "strength", "summary")

_DESCRIPTION = """\
List every named capability and the strength this repo's backend declares
for it. Read-only: no locks acquired, no issue read.

Strengths:
  enforced     the backend makes the guarantee hold
  advisory     the verb runs best-effort, and reports the capability in
               the `advisory` list of its --json output
  unsupported  a verb that needs it refuses: exit 1,
               reason=capability-unsupported, naming capability and backend

The local markdown store declares every capability enforced. Default
output is TSV (capability<TAB>strength<TAB>summary), in table order;
--json emits {backend, store, capabilities: [{capability, strength,
summary}]}. --json accepts an optional comma-separated field list (e.g.
--json capability,strength) that projects each object in `capabilities`
to those fields; bare --json emits the full shape and an unknown field
name is a usage error (exit 2)."""

_EPILOG = """\
Exit codes: 0 at least one row emitted (always -- the declaration is
answerable on every backend, with or without a usable store);
2 argument/usage error.

Examples:
  issue capabilities
  issue capabilities --json
  issue capabilities --json capability,strength
"""


def register(subparsers):
    p = subparsers.add_parser(
        VERB,
        help=SUMMARY,
        description=_DESCRIPTION,
        epilog=_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    common.add_json_field_flag(p)
    common.add_store_flag(p)
    common.add_version_flag(p)
    common.structured_parser_errors(p)
    p.set_defaults(_run=run)
    return p


def rows(be):
    """The declaration as per-capability objects, in table order."""
    return [
        {"capability": name, "strength": strength,
         "summary": backend.CAPABILITY_SUMMARY[name]}
        for name, strength in backend.strengths(be)
    ]


def run(args) -> int:
    json_mode = jsonfields.json_enabled(args.json_mode)
    fields = None
    if json_mode:
        try:
            fields = jsonfields.parse_fields(
                args.json_mode, VALID_JSON_FIELDS, prog=PROG
            )
        except jsonfields.FieldSelectionError as e:
            common.emit_error(
                errors.UsageError(e.message, flag="--json",
                                  reason="bad-json-field"),
                prog=PROG, json_mode=True)
            return errors.EXIT_USAGE

    be = common.open_backend(args.store)
    declared = rows(be)

    if json_mode:
        json.dump(
            {
                "backend": be.name,
                "store": be.store_label(),
                "capabilities": jsonfields.project_list(declared, fields),
            },
            sys.stdout, indent=2, sort_keys=False,
        )
        sys.stdout.write("\n")
    else:
        for row in declared:
            sys.stdout.write(
                f"{row['capability']}\t{row['strength']}\t{row['summary']}\n")
    return errors.EXIT_SUCCESS if declared else errors.EXIT_PRECONDITION
