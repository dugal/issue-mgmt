"""depcore -- issue-dep's lock-free `list` reader.

Relocated verbatim from the flat ``scripts/issue-dep`` binary when that
binary became a v3.0.0 tombstone stub. The consolidated ``issue dep``
verb (``lib/cli/dep.py``) reuses this reader for the ``list`` subcommand and
routes add/remove through ``editcore.apply_edits`` (commit message
``dep <id>``), exactly as the flat binary did. ``list`` acquires no lock and
may return slightly stale results if a write commits during the read.
"""

from __future__ import annotations

import json
import sys

import backend  # noqa: E402  (lib/ is on sys.path via the entrypoint)
import errors  # noqa: E402
import frontmatter  # noqa: E402


def cmd_list(args):
    """Print the edges on args.issue_id as `TYPE:TARGET` lines (or JSON).

    Returns the CLI exit code. Acquires no lock.
    """
    be = backend.open_backend(None, getattr(args, "store", None))
    try:
        resolved = be.resolve(args.issue_id)
    except ValueError as e:
        # IM-260: `dep` is a converted verb, so the list subcommand's
        # failure paths carry the branchable payload too.
        err = errors.UsageError(str(e), reason="invalid-id",
                                id=str(args.issue_id))
        print(err.format_stderr("issue dep", json_mode=args.json_mode),
              file=sys.stderr)
        return 2
    issue_file = resolved.locator
    try:
        fm_lines = be.get(resolved.id).fm_lines
    except backend.NotFound:
        err = errors.NotFoundError(f"issue file not found: {issue_file}",
                                   id=str(args.issue_id),
                                   store=be.store_label())
        print(err.format_stderr("issue dep", json_mode=args.json_mode),
              file=sys.stderr)
        return 1
    except ValueError as e:
        err = errors.PreconditionError(str(e), reason="unreadable-issue",
                                       id=str(args.issue_id))
        print(err.format_stderr("issue dep", json_mode=args.json_mode),
              file=sys.stderr)
        return 1
    edges = frontmatter.parse_frontmatter_lines(fm_lines).get("depends_on")
    if not isinstance(edges, list):
        edges = []
    if args.json_mode:
        # `advisory` is the verb's unconditional key (IM-304): listing
        # edges needs no named capability, so it is always empty here.
        json.dump({"id": args.issue_id, "store": be.store_label(),
                   "advisory": [],
                   "depends_on": edges},
                  sys.stdout, indent=2, sort_keys=False)
        sys.stdout.write("\n")
    else:
        for edge in edges:
            if isinstance(edge, dict):
                print(f"{edge.get('type', '?')}:{edge.get('to', '?')}")
            else:
                print(str(edge))
    return 0
