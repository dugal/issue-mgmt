---
name: issue-list-dev
description: List issues filtered by prefix/status/type without a body query. Wraps issue.list. Use for "what's open in a given prefix?" or "show all blocked issues across the store". Read-only; no locks acquired.
user-invocable: true
---

# Issue List

List issues across the store filtered by frontmatter scope (no body query). Wraps `issue search` with an empty query.

Read-only: no locks acquired; safe to run alongside in-flight writes.

Wraps the CLI subcommand that will be exposed as MCP tool `issue.list` in Phase 2.

## Invocation

```
/issue-list-dev [--prefix PFX[,PFX...]] [--status S[,S...]] [--type T[,T...]] [--parent ID[,ID...]] [--references [KIND:]ID[,...]] [--json]
```

## Parameters

- `--prefix PFX[,PFX...]` (optional) -- comma-separated prefix scope (e.g. `ABC`, `ABC,XYZ`). Omit for the whole store.
- `--status S[,S...]` (optional) -- one or more of `open`, `in-progress`, `blocked`, `done`, `cancelled`.
- `--type T[,T...]` (optional) -- one or more of `bug`, `feature`, `chore`, `spike`, `decision`, `phase`.
- `--parent ID[,ID...]` (optional) -- only issues carrying a parent-child edge to one of these issues (cross-prefix; a multi-parent issue matches each parent). The whole-phase view: `--parent <phase id>` lists every member, including ones the parent does not block. An id the store does not hold is exit 2 (`reason=unknown-parent`), not an empty result.
- `--references [KIND:]ID[,...]` (optional) -- only issues carrying an edge to one of these issues; a bare `ID` matches any of the four kinds, `KIND:ID` only that kind (`blocks`, `parent-child`, `related`, `discovered-from`). Cross-prefix. Each row names the matching kind(s) (a fifth TSV column; a `references` list of `{to, type}` under `--json`). Empty list, malformed id, unknown kind, or an id the store does not hold is exit 2 (`reason=empty-references-scope` / `bad-references-id` / `unknown-references-kind` / `unknown-references-target`).
- `--json` (optional) -- emit structured per-issue records.

If no filters are supplied, every issue in scope is listed.

## How it works

```bash
issue search "" [filter flags...]
```

The empty positional query triggers frontmatter-only matching (the underlying matcher short-circuits the body scan when no body filter is active). Default output is TSV: `<id>\t<status>\t<priority>\t<title>` in scan order.

## Error semantics (exit codes)

- `0` -- at least one issue matches.
- `1` -- zero matches.
- `2` -- argument/usage error.

This skill is read-only; exit code 3 (`concurrent-edit`) is not produced.

## Examples

```
/issue-list-dev --prefix ABC --status open
/issue-list-dev --status in-progress
/issue-list-dev --prefix ABC,XYZ --status open,blocked
/issue-list-dev --type bug --json
/issue-list-dev --parent ABC-012
```

## Notes

- This skill is a convenience wrapper over `/issue-search-dev`. Prefer this one when there is no body query to express -- it makes intent ("list, no search") explicit.
- For "show me one specific issue", use `/issue-show-dev <id>` instead of a single-issue search.
