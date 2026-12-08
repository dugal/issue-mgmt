"""`issue list` -- filter-only enumeration of issues (no text query).

New Tier-1 verb (design 5.2). `list` and `search` are two
verbs over one engine (`lib/search.py`): `issue search` takes a body text
query plus filters; `issue list` takes only the frontmatter filters
(--prefix/--status/--type) and never a text query. The split reflects
observed usage -- real `search-issues` calls almost always carry a query,
while filter-only demand routed through a hallucinated `issue-list`
(design section 10.1).

The engine, filters, output shapes (TSV + --json), and grep exit
convention (0 = at least one, 1 = zero) are identical to `issue search` run
with an empty query, so the two verbs stay byte-compatible with one code
path. `--prefix` is the sole scoping spelling (IM-237); `--repo` scoping
survives one release as a hidden synonym. (Design 2a named the filter
`--repo`; 5.2 says list takes "the same filters" as search, which
spells it `--prefix`) -- both map to the same prefix scoping.
"""

from __future__ import annotations

import argparse
import json
import sys

import errors  # noqa: E402  (lib/ is on sys.path via the entrypoint)
import jsonfields  # noqa: E402
import search  # noqa: E402

from . import common

VERB = "list"
TIER = "tier1"
SUMMARY = "list issues by prefix/status/type/parent (filters only, no text query)"
ORDER = 40

# Surface-manifest declarations (IM-245); protocol table in lib/cli/__init__.py.
SURFACE_CLASS = "enumeration-read"
SURFACE_STORE = "flag"
# IM-260 C1: every failure path carries the branchable payload (argparse
# refusals via `common.structured_parser_errors`, the store gate, the
# prefix scope, the field selection). A zero-result exit 1 is a RESULT
# under the grep convention, not a failure. Ratchets: may never revert.
SURFACE_STRUCTURED_ERRORS = "converted"

# Top-level keys of each per-issue --json object, derived from the row
# builder itself (search.IssueMatch.to_dict) rather than restated, so a
# field added there is selectable here by construction (IM-263).
VALID_JSON_FIELDS = search.IssueMatch.json_fields()

_DESCRIPTION = """\
Enumerate issues by frontmatter filters -- no body text query. Read-only:
no locks acquired. This is `issue search` with the text query fixed empty;
use `issue search QUERY` when you have body text to match.

Filters (--prefix, --status, --type, --parent) accept comma-separated lists
(OR within a flag, AND across flags). With no filters, every issue is
listed. Default output is TSV (id<TAB>status<TAB>priority<TAB>title) in scan
order; --json emits a top-level array of per-issue objects (body_matches is
always an empty list here). --json accepts an optional comma-separated field
list (e.g. --json id,title,status) that projects each object to those
top-level fields, in the order given; bare --json emits the full shape and
an unknown field name is a usage error (exit 2)."""

_EPILOG = """\
Exit codes: 0 at least one row emitted; 1 zero rows (grep convention,
uniform across every enumeration read); 2 argument/usage error, including
a --prefix the store does not have (error=unknown-prefix).

Examples:
  issue list
  issue list --status open,blocked
  issue list --prefix ABC --type bug
  issue list --prefix ABC,XYZ --status open --json
  issue list --prefix ABC --json id,title,status
  issue list --parent ABC-012               # every child of a phase/epic
"""


def register(subparsers):
    p = subparsers.add_parser(
        VERB,
        help=SUMMARY,
        description=_DESCRIPTION,
        epilog=_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    common.add_prefix_scope_flag(
        p, help="Limit to these prefixes (OR within the flag).",
    )
    common.add_value_set_flag(
        p, "--status", metavar="STATUS[,STATUS...]",
        help="Repeatable/comma-separated. Match only these frontmatter "
             "status values.",
    )
    common.add_value_set_flag(
        p, "--type", metavar="TYPE[,TYPE...]",
        help="Repeatable/comma-separated. Match only these frontmatter "
             "type values.",
    )
    common.add_parent_filter_flag(p)
    common.add_references_filter_flag(p)
    common.add_json_field_flag(p)
    common.add_store_flag(p)
    common.add_version_flag(p)
    common.structured_parser_errors(p)
    p.set_defaults(_run=run)
    return p


def emit_tsv(matches, out):
    for m in matches:
        row = f"{m.id}\t{m.status}\t{m.priority}\t{m.title}"
        if m.references is not None:
            # --references: a fifth column names the matching edge kind(s).
            kinds = sorted({e["type"] for e in m.references})
            row += "\t" + ",".join(kinds)
        out.write(row + "\n")


def emit_json(matches, out, fields):
    objs = jsonfields.project_list((m.to_dict() for m in matches), fields)
    json.dump(objs, out, indent=2, sort_keys=False)
    out.write("\n")


def run(args) -> int:
    # Filter-only: the matcher is always the empty-query NoBodyFilter, so a
    # positional query is never accepted (argparse has none registered).
    matcher = search.build_matcher("substring", "")

    be = common.open_backend(args.store)

    rc = common.require_store(
        be, prog="issue list",
        json_mode=jsonfields.json_enabled(args.json_mode),
        legacy_ok=True,
    )
    if rc is not None:
        return rc

    prefixes, rc = common.resolve_prefix_scope(
        args.prefix, be, prog="issue list",
        json_mode=jsonfields.json_enabled(args.json_mode),
    )
    if rc is not None:
        return rc

    parents, rc = common.resolve_parent_scope(
        args.parent, be, prog="issue list",
        json_mode=jsonfields.json_enabled(args.json_mode),
    )
    if rc is not None:
        return rc
    if parents is not None:
        # The filter reads parent-child edges (IM-329); a backend that
        # cannot hold them cannot answer. The top-level --json array has
        # no `advisory` key to carry a best-effort strength in.
        _advisory, rc = common.require_capabilities(
            be, ("deps.parent-child",), prog="issue list",
            json_mode=jsonfields.json_enabled(args.json_mode))
        if rc is not None:
            return rc

    references, rc = common.resolve_references_scope(
        args.references, be, prog="issue list",
        json_mode=jsonfields.json_enabled(args.json_mode),
    )
    if rc is not None:
        return rc
    if references is not None:
        _advisory, rc = common.require_capabilities(
            be, common.references_capabilities(references), prog="issue list",
            json_mode=jsonfields.json_enabled(args.json_mode))
        if rc is not None:
            return rc

    ff = search.FrontmatterFilter(
        prefixes=prefixes,
        statuses=search.parse_csv_set(args.status),
        types=search.parse_csv_set(args.type),
        parents=parents,
        references=references,
    )

    matches = search.search(be, matcher, ff)

    if jsonfields.json_enabled(args.json_mode):
        try:
            fields = jsonfields.parse_fields(
                args.json_mode, VALID_JSON_FIELDS, prog="issue list"
            )
        except jsonfields.FieldSelectionError as e:
            common.emit_error(
                errors.UsageError(e.message, flag="--json",
                                  reason="bad-json-field"),
                prog="issue list", json_mode=True)
            return errors.EXIT_USAGE
        emit_json(matches, sys.stdout, fields)
    else:
        emit_tsv(matches, sys.stdout)

    return 0 if matches else 1
