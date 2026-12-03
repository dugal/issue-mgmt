"""phaseguard -- the two closed-phase membership guards (IM-338).

A phase parent's membership is carried by its children (each child holds a
`parent-child` edge whose target is the parent -- docs/spec.md "Parent-child
direction"), and the parent's own `blocks` edges name only the members that
gate it. Two silent failures followed from that, both seen on 2026-12-03:

1. a member could be attached to a phase that was already closed, and
2. a phase could be closed while members it does not block on were still
   open.

Both guards live here, read through the storage backend only, and raise the
existing `precondition-failed` shape (exit 1) with a branchable `reason=`:

* ``check_join`` -- adding a parent-child edge to a done/cancelled issue of
  type ``phase`` from a child that is still active is refused
  (``reason=closed-phase``). Shared by `issue dep add` and
  `issue edit --add-dep`, which both route through ``editcore``.
* ``check_close`` -- moving an issue of type ``phase`` into done or
  cancelled while it has active children is refused
  (``reason=open-children``) unless the caller passes the override. Shared
  by `issue transition`, `issue complete`, and `issue cancel`.

Store mode only, like the authoring-time cycle guard: both need to resolve
issues across prefixes.
"""

from __future__ import annotations

import deps
import errors
import frontmatter
import idresolve

PHASE_TYPE = "phase"
TERMINAL_STATES = frozenset({"done", "cancelled"})
ACTIVE_STATES = frozenset({"open", "in-progress", "blocked"})

# The override flag, named once so every refusal's recovery text and every
# verb's registration agree.
OVERRIDE_FLAG = "--allow-open-children"


def _canonical(raw_id):
    return idresolve.canonicalize_target(raw_id or "", None) or raw_id


def check_join(be, child_id, child_status, new_parent_targets):
    """Refuse joining a closed phase.

    ``new_parent_targets`` are the targets of the parent-child edges this
    mutation ADDS (an edge already present is not re-checked, so re-adding
    is still an idempotent no-op). A target that does not resolve, does
    not exist yet (write-now / resolve-later), or is not of type ``phase``
    is accepted unchanged. A child that is itself done or cancelled may
    still be attached -- recording a finished issue's historical
    membership strands nothing.

    Raises ``errors.PreconditionError`` (reason=closed-phase) naming the
    phase and its status.
    """
    if child_status in TERMINAL_STATES:
        return
    for raw in new_parent_targets:
        try:
            resolved = be.resolve(raw)
        except ValueError:
            continue
        if not resolved.exists:
            continue
        try:
            fm_lines = be.get(resolved.id).fm_lines
        except (ValueError, OSError):
            continue
        if frontmatter.get_field(fm_lines, "type") != PHASE_TYPE:
            continue
        status = frontmatter.get_field(fm_lines, "status")
        if status in TERMINAL_STATES:
            raise errors.PreconditionError(
                f"{resolved.id} is a {status} phase; an active issue cannot "
                f"join it. Reopen the phase first "
                f"(`issue transition {resolved.id} open`) or attach "
                f"{child_id} to an open phase",
                reason="closed-phase", id=child_id, phase=resolved.id,
                phase_status=status,
            )


def active_children(be, parent_id):
    """``[(id, status), ...]`` of every active issue carrying a parent-child
    edge to ``parent_id``, across every prefix, sorted by id."""
    target = _canonical(parent_id)
    out = []
    for record in be.list(statuses=ACTIVE_STATES):
        child_id = frontmatter.get_field(record.fm_lines, "id") or record.id
        if _canonical(child_id) == target:
            continue
        if target in deps.edge_targets(record.fm_lines, "parent-child"):
            out.append((child_id,
                        frontmatter.get_field(record.fm_lines, "status")))
    return sorted(out)


def check_close(be, phase_id, fm_lines, current, target_state, *,
                allow_open_children=False):
    """Refuse closing a phase that still has active children.

    No-op unless the record is of type ``phase``, ``target_state`` is
    terminal, and the transition is a real change. Returns the active
    children list (empty when the guard did not apply or found none) so a
    caller passing the override can record what it closed over.

    Raises ``errors.PreconditionError`` (reason=open-children) naming each
    active child and its status when the override is not set.
    """
    if (frontmatter.get_field(fm_lines, "type") != PHASE_TYPE
            or target_state not in TERMINAL_STATES
            or current == target_state):
        return []
    children = active_children(be, phase_id)
    if children and not allow_open_children:
        listing = ",".join(f"{cid}:{status}" for cid, status in children)
        raise errors.PreconditionError(
            f"phase {phase_id} has {len(children)} active "
            f"child(ren) ({listing}); finish, cancel, or re-parent them, "
            f"or pass {OVERRIDE_FLAG} to close it anyway",
            reason="open-children", id=phase_id, target=target_state,
            children=listing,
        )
    return children
