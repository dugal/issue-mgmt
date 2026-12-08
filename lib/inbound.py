"""inbound -- the one inbound-edge matcher (IM-354, IM-348).

Every dependency edge is stored only on the issue that carries it. This
module answers the reverse question -- "which issues carry an edge TO this
one?" -- and is the single implementation behind `--parent`, `--references`,
the `issue show` Referenced by / Children blocks, and the closed-phase
guard's child discovery (docs/spec.md "Inbound edges").

A *spec* is a ``(kind, target)`` pair: ``kind`` one of ``deps.IM_DEP_KINDS``
or None for "any kind"; ``target`` a canonical issue id. Read-only; no I/O
beyond what the caller hands in.
"""

from __future__ import annotations

import deps
import frontmatter
import idresolve

PARENT_KIND = "parent-child"
# The kinds `issue show`'s Referenced by block lists; parent-child is the
# Children block's (IM-348).
REFERENCE_KINDS = tuple(k for k in deps.IM_DEP_KINDS if k != PARENT_KIND)


def parse_operand(item):
    """Split one ``[KIND:]ID`` operand into ``(kind_or_None, raw_id)``.

    Raises ValueError("unknown-kind:<k>") for a kind outside the four.
    """
    kind = None
    raw = item.strip()
    if ":" in raw:
        kind, _, raw = raw.partition(":")
        kind = kind.strip().lower()
        raw = raw.strip()
        if kind not in deps.IM_DEP_KINDS:
            raise ValueError("unknown-kind:" + kind)
    return kind, raw


def matching_edges(fm_lines, specs):
    """The edges of this record that satisfy any spec, as
    ``[{"to": ID, "type": KIND}, ...]`` sorted by (type, to), de-duplicated.
    """
    out = set()
    for edge in deps.get_deps(fm_lines) or []:
        if not isinstance(edge, dict):
            continue
        kind = edge.get("type")
        target = idresolve.canonicalize_target(edge.get("to") or "", None)
        if target is None or kind not in deps.IM_DEP_KINDS:
            continue
        for want_kind, want_target in specs:
            if want_target == target and want_kind in (None, kind):
                out.add((kind, target))
                break
    return [{"to": t, "type": k} for k, t in sorted(out)]


def matches(fm_lines, specs):
    return bool(matching_edges(fm_lines, specs))


def parent_specs(parents):
    return {(PARENT_KIND, p) for p in parents}


def inbound(records, target, kinds=None):
    """``[(id, kind, status, title), ...]`` for every record carrying an edge
    to ``target`` of one of ``kinds`` (None = all), self excluded, sorted by
    (kind, canonical id). ``records`` is an iterable of backend records.
    """
    specs = {(k, target) for k in (kinds or (None,))}
    out = []
    for rec in records:
        rid = frontmatter.get_field(rec.fm_lines, "id") or rec.id
        if idresolve.canonicalize_target(rid, None) == target:
            continue
        for edge in matching_edges(rec.fm_lines, specs):
            out.append((rid, edge["type"],
                        frontmatter.get_field(rec.fm_lines, "status") or "",
                        frontmatter.get_field(rec.fm_lines, "title") or ""))
    return sorted(out, key=lambda r: (r[1], idresolve.canonicalize_target(r[0], None) or r[0]))
