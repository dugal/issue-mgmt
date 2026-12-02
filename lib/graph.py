"""graph -- frontmatter-native `blocks` dependency-graph checks.

Home of the authoring-time cycle guard, relocated here from the
retired bd bridge. `blocks` is the sole ordering relation among
the four IM dependency kinds -- the only one that gates readiness and the
only kind that can form a cycle that matters -- so these checks resolve
the `blocks` graph directly from issue frontmatter, read through the
storage backend, and never touch any
external workflow engine.

`detect_blocks_cycle` refuses a `blocks` edge that would close a cycle
before the markdown write commits, keeping the markdown source of truth
self-consistent. It raises `errors.DependencyCycleError`
(precondition-failed / reason=dependency-cycle, exit 1), naming the cycle
path.
"""

import deps
from errors import DependencyCycleError


def _node(be, raw_id):
    """Canonical ``(id, blocks_targets)`` for a `blocks` target, or None.

    Targets go through the same canonicalizing resolver every verb uses
    (IM-307), so a hand-written ``IM-7`` is followed to ``IM-007``
    exactly as a CLI-authored edge would be. A target that is not an id at
    all names no issue and resolves to None. An ambiguous id (two files
    zero-padding the same number) raises ``errors.StoreIntegrityError``
    out of the walk: the guard cannot say whether a cycle exists, and the
    store never silently picks one of them.

    A missing or unparseable issue has no successors -- an unresolved
    (e.g. cross-prefix write-now/resolve-later) target cannot be part of a
    cycle we can see, so it is a leaf, not an error.
    """
    try:
        canonical = be.resolve(raw_id).id
    except ValueError:
        return None
    try:
        fm_lines = be.get(canonical).fm_lines
    except (ValueError, OSError):
        return canonical, []
    return canonical, [
        e["to"] for e in (deps.get_deps(fm_lines) or [])
        if e.get("type") == "blocks" and e.get("to")
    ]


def detect_blocks_cycle(be, issue_id, blocks_targets):
    """Raise DependencyCycleError if giving `issue_id` the blocks-successors
    `blocks_targets` would close a cycle in the store's `blocks` graph.

    The authoring-time guard: `blocks` is the sole ordering
    relation and the only kind that can form a cycle that matters, so only
    `blocks` edges are checked. Frontmatter-native -- it reads issues
    through the backend `be` and never calls any external engine, keeping the markdown source of
    truth self-consistent.

    Targeted: it walks only the `blocks` component reachable from
    `blocks_targets` (a self-edge, or a target that already reaches
    `issue_id` via `blocks`), not the whole store. Every id -- `issue_id`
    and each target met on the walk -- is compared in canonical form.
    Raises DependencyCycleError naming the cycle path
    (`issue_id -> ... -> issue_id`). Returns None when no cycle would form.
    """
    try:
        own_id = be.resolve(issue_id).id
    except ValueError:
        own_id = issue_id

    def cycle(members):
        text = " -> ".join(members)
        return DependencyCycleError(
            "dependency cycle detected: %s" % text, cycle=text
        )

    seen = set()
    stack = [(t, [own_id]) for t in reversed(list(blocks_targets))]
    while stack:
        raw, path = stack.pop()
        node = _node(be, raw)
        if node is None:
            continue
        node_id, successors = node
        if node_id == own_id:
            raise cycle(path + [own_id])
        if node_id in seen:
            continue
        seen.add(node_id)
        for nxt in reversed(successors):
            stack.append((nxt, path + [node_id]))
