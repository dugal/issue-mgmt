---
name: issue-dep-dev
description: Author and read an issue's depends_on dependency edges. Wraps issue.dep. Use to add or remove a blocks / parent-child / related / discovered-from edge between two issues (cross-prefix allowed), or to list an issue's edges. Prefer this over hand-editing the depends_on frontmatter block.
user-invocable: true
---

# Issue Dep

Author and read the `depends_on` dependency edges on an issue. Thin wrapper over `issue edit --add-dep / --remove-dep` for the mutating paths, plus a lock-free `list`. Dependency edges are the source-side `{to, type}` block sequence that `issue ready` consumes -- so authoring them through this verb keeps the frontmatter authoritative and consistent, instead of hand-editing (which is racey against a parallel session's catchup sweep and lands under a generic `catchup:` commit).

Wraps the CLI subcommand that will be exposed as MCP tool `issue.dep` in Phase 2.

## Invocation

```
/issue-dep-dev add    <id> KIND:TARGET [--dep-note TEXT] [--json] [--no-reindex] [--lock-timeout <seconds>]
/issue-dep-dev remove <id> [KIND:]TARGET [--kind KIND] [--json] [--no-reindex] [--lock-timeout <seconds>]
/issue-dep-dev list   <id> [--json]
```

## Parameters

- `<id>` (required) -- the issue that carries the edge, e.g. `XYZ-064`, `ABC-102`. For `parent-child` that is always the CHILD (see "Direction rule" below).
- `KIND:TARGET` (add, required) -- `KIND` is one of `blocks`, `parent-child`, `related`, `discovered-from` (the four dependency kinds). `TARGET` is a `PREFIX-NNN` issue id. Splits on the first colon only (so `parent-child:ABC-101` parses correctly). Cross-prefix targets are accepted write-now / resolve-later -- no store lookup.
- `[KIND:]TARGET` (remove, required) -- the id whose edge(s) to drop, with the kind optionally fused in exactly as on `add` (`blocks:ABC-101`). Both spellings are accepted on both ops, so the pair is written one way everywhere; a fused kind that contradicts `--kind` is a usage error (exit 2) rather than one silently winning.
- `--dep-note TEXT` (add, optional) -- a note recorded on the new edge.
- `--kind KIND` (optional) -- the dependency kind, where the operand does not fuse it. On `remove` it scopes the removal to the edge of that kind (otherwise all edges to `TARGET` are removed).
- `--json` (optional) -- emit a one-shot summary object on stdout.
- `--no-reindex` (optional, add/remove) -- skip the post-write auto-reindex.
- `--lock-timeout <seconds>` (optional, add/remove, default 5) -- per-issue advisory-lock timeout.

## Direction rule (parent-child)

The child carries a `parent-child` edge and its target is the parent: run `add <child> parent-child:<parent>` on the child, never on the parent. The field is named `depends_on`, but "the parent depends on its children" is NOT the reading -- a parent's membership grows over time, so the edge lives on the record that joins. Every reader assumes this direction: `issue list --parent <parent>` finds members by their edge to it, so a reversed edge (written on the parent) silently drops that member out of the whole-phase view. A parent that must wait for a member says so with its own `blocks` edge -- that is gating, a separate relation, not a reversed membership edge. `issue admin validate` flags any pair of issues that carry `parent-child` edges to each other (`mutual-parent-child`).

## How it works

```bash
issue dep add <id> KIND:TARGET [flags...]
issue dep remove <id> [KIND:]TARGET [--kind KIND] [flags...]
issue dep list <id> [--json]
```

`add` / `remove` delegate to `issue edit`'s per-issue lock + snapshot + atomic-write + commit path (commit message `dep <id>`) and mutate the `depends_on:` frontmatter block, not the body. Re-adding an existing `(to, type)` edge is an idempotent no-op; removing an absent edge is a no-op. Removing the last edge writes `depends_on: []` -- it never deletes the key, because an absent key reads as "unmanaged"; writing the empty list records an explicit retraction instead of leaving an ambiguous absent-key state. The `updated:` field is auto-stamped on success.

`list` reads the frontmatter without acquiring a lock and may return slightly stale results if a write commits during the read.

## Error semantics (exit codes)

- `0` -- success (including an idempotent add/remove no-op).
- `1` -- issue file not found; malformed frontmatter; a `blocks` edge that would close a cycle (`reason=dependency-cycle`); or a `parent-child` edge from an active issue to a done/cancelled issue of type `phase` (`reason=closed-phase`, with `phase=` and `phase_status=` naming it). Do not retry a `closed-phase` refusal: surface it to the user -- the recovery is to attach to an open phase, or to reopen the phase (`issue transition <phase> open`) if the user decides it should take a new member.
- `2` -- argument / usage error: missing subcommand or id, malformed `KIND:TARGET`, a `KIND` outside the four dependency kinds, or a malformed `TARGET` id.
- `3` -- `concurrent-edit`: lock timeout or hand-edit divergence at verify time. **Retry once** with fresh state (re-read the issue, re-issue the edit); on persistent failure surface the error verbatim and stop.
- `4` -- `lost-race`: a claim CAS was lost. Pick another target.
- `5` -- `stale-local-view`: refresh the local read before retrying.
- `7` -- `not-claimable`: escalate; do not loop.

(The loser-side contract; exit `3` was `17` through v2.4.1. Under `--json` the same condition is emitted as a one-line JSON object on stderr.)

## Examples

Add a cross-prefix blocks edge (the motivating XYZ-064 -> QRS-107 case):
```
/issue-dep-dev add XYZ-064 blocks:QRS-107
```

Record that ABC-102 is a member (child) of ABC-101 -- the edge goes on the child, the target is the parent (note the hyphen in the kind):
```
/issue-dep-dev add ABC-102 parent-child:ABC-101 --dep-note "member of ABC-101"
```

Remove a specific edge kind:
```
/issue-dep-dev remove XYZ-064 QRS-107 --kind blocks
```

List an issue's edges:
```
/issue-dep-dev list XYZ-064
/issue-dep-dev list XYZ-064 --json
```

## Notes

- Only the four dependency kinds are valid; a `KIND` outside them exits 2.
- `list` shows only this issue's own outgoing edges, by design; no edge is ever written to the target. For inbound edges: `issue list --references [KIND:]<id>` finds every issue carrying an edge to `<id>` (any kind, or one), `issue list --parent <id>` is the parent-child case, and `issue show <id>` prints a derived "Referenced by" block of related / blocks / discovered-from edges pointing at it.
- For frontmatter scalar fields use `/issue-edit-dev`; for body sections use `/issue-edit-dev` or `/issue-note-dev`. This skill is exclusively for `depends_on` edges.
