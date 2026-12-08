# issue-mgmt cheat sheet

One page for humans and agents working an issue store through the `issue`
CLI. It exists to close a measured discoverability gap: a 2026-05-31 survey
found roughly 30 of 81 direct-filesystem operations (raw `grep`, `ls`,
`cat`, and `git log` over the store) doing work a single `issue` verb
already does in one call. Every row below pairs a verb with the direct-FS
anti-pattern it replaces, so the reflex "reach for grep" becomes "reach for
`issue search`".

Reach for a verb, not the filesystem:

- Do not `grep -r` the store -- use `issue search` / `issue list`.
- Do not `ls`/`cat` files in the store dir -- use `issue show` / `issue index`.
- Do not `git log` an issue file -- use `issue history show`.
- Do not hand-edit frontmatter -- use `issue edit` / `issue transition` / `issue dep`.

The surface is three tiers. Run `issue <verb> -h` for any verb's full flags,
exit codes, and `--json` shape; this sheet is a map, not a substitute for
`--help`.

```
issue <verb>            routine work (create, start, edit, search, ...)
issue history <sub>     read-only git archaeology over the store
issue admin <sub>       maintenance, scaffolding, distribution
```

Flags go AFTER the verb, not before it. `--store ROOT`, `--json`,
`--lock-timeout SECONDS` and `--no-reindex` are defined once and attached by
each verb that accepts them, so they are the verb's arguments:
`issue show IM-001 --store ROOT`, never `issue --store ROOT show IM-001`
(which exits 2, reading `ROOT` as the verb). `--version` and `--help` are the
only flags the dispatcher itself takes, and `--help` works in both positions
(`issue --help` for the tiered surface, `issue <verb> --help` for one verb).

Which verbs accept which flag is per-verb and not uniform: `--lock-timeout`
and `--no-reindex` exist only on the mutating verbs, and `--json` takes an
optional field list on the read verbs but no value on the mutating ones. Use
`issue <verb> --help` rather than assuming.

---

## Input conveniences (v3.1.0)

Two ergonomics landed alongside this sheet. Confirm the exact behavior with
`issue <verb> --help`.

- **ID and prefix canonicalization.** Any verb accepts a
  human-typed id or prefix and resolves it to the canonical on-disk form as
  a fallback after an exact match misses: the prefix is case-insensitive
  (`im` -> `IM`) and the number is integer-normalized against the real
  on-disk padding (`im-7`, `IM-07`, and `IM-007` all resolve to `IM-007`).
  This is normalization, not fuzzy matching -- only a provably unique
  mapping resolves; nothing is guessed. The canonical id flows into the
  per-issue lock, commit messages, `--json` `id` fields, audit notes, and
  `depends_on` `to:` edges. When the input actually changed it is announced
  on stderr, so `--json` stdout stays one clean document.
  ```
  issue show im-7                 # resolves to IM-007
  issue list --prefix im          # resolves to IM
  issue dep add IM-102 blocks:im-84   # writes to: IM-084
  ```

- **Multi-value filters take either form.** `--prefix`, `--status`,
  `--type`, `--parent`, and `--references` are repeatable AND comma-separated on every verb that offers
  them, and mixing the two in one invocation resolves to the union. A
  repeated occurrence accumulates; it never silently replaces the previous
  one.
  ```
  issue list --prefix IM,DOUG --status open --status blocked
  issue index --prefix IM --prefix LI
  ```

- **`--json <fields>` field selection.** The read verbs (`show`,
  `search`, `list`, `index`, `ready`, and the `history` subverbs) accept a
  gh-style comma-separated field list after `--json`: bare `--json` emits
  the full documented shape, while `--json id,title,status` projects each
  object to just those top-level keys, in the order given. An unknown field
  name is a usage error (exit 2). There is no `--jq` passthrough -- pipe to
  jq yourself when you need nested selection.
  ```
  issue list --prefix IM --json id,title,status
  issue show IM-050 IM-051 --json id,store
  ```

---

## Tier 1 -- routine verbs

Each row: what it does, the direct-FS habit it replaces, one example, and
its `/issue-*` Claude Code skill (or a note that it ships without one).

### create -- file a new issue
- Replaces: hand-writing a `PREFIX-NNN.md` file and picking the next id yourself.
- Example: `issue create "Fix embedding bug" bug high`
- Skill: `/issue-create`

### start -- claim an issue and move it to in-progress
- Replaces: editing `status:` and `branch:` frontmatter by hand; racing another session.
- Example: `issue start IM-024 --branch phase-x --claim claude-w2`
- Skill: `/issue-start` (also surfaces prior claims and runs the reaper). Its `--actor` (else `ISSUE_ACTOR`, else `claude-code-<ppid>`) names the claimant; pass the same `--actor` to `/issue-complete`, `/issue-cancel`, `/issue-block`, `/issue-edit`. Subagents share their parent's process, so each needs its own explicit actor.

### complete -- move an issue to done
- Replaces: two hand transitions; an `open` issue passes through in-progress atomically.
- Example: `issue complete IM-024 --reason "all acceptance checks passed"`
- A `phase` with active parent-child children refuses (exit 1, `reason=open-children`, children listed); `--allow-open-children` closes it anyway and records them. Same on `cancel` and `transition`.
- Skill: `/issue-complete`

### cancel -- move an issue to cancelled (never delete)
- Replaces: deleting the file -- issue files are never removed.
- Example: `issue cancel IM-024 --reason "superseded by IM-099"`
- Skill: `/issue-cancel`

### block / unblock -- record or clear a blocker
- Replaces: hand-editing status plus a free-text note; `block` requires a reason.
- Example: `issue block IM-024 --reason "waiting on RM-038"` then `issue unblock IM-024`
- Skill: `/issue-block`

### transition -- the state-machine primitive (+ lease ops)
- Replaces: any manual `status:` edit; owns the legal-transition matrix and the TTL lease.
- Example: `issue transition IM-024 blocked --reason "waiting on RM-038"`
- Lease: `issue transition IM-024 --claim claude-w2 --lease-ttl 7200`, `--renew`, `--release`
- Skill: none directly -- use the `start`/`complete`/`cancel`/`block`/`unblock` skills, which wrap it.

### edit -- change frontmatter fields or body sections
- Replaces: opening the file in an editor to tweak a field or append to a section;
  `--replace-body-file PATH` ('-' = stdin) replaces the WHOLE body atomically for
  changes the section ops cannot express (e.g. a `###` subsection edit) -- never
  hand-edit a store file.
- Example: `issue edit IM-023 --set priority=high`
- Example: `issue edit IM-023 --section "Implementation Notes" --append "2026-08-02: x"`
- Example: `issue edit IM-023 --replace-body-file /tmp/new-body.md`
- Skill: `/issue-edit`

### note -- append a dated line to a section
- Replaces: hand-appending `<date>: <text>` to `## Implementation Notes`.
- Example: `issue note IM-072 "started work on the note verb"`
- Skill: `/issue-note`

### dep -- author or read depends_on edges
- Replaces: hand-editing the `depends_on:` YAML block (and risking a cycle).
- Example: `issue dep add IM-102 parent-child:IM-101 --dep-note "spun out"`
- Direction rule: the CHILD carries a parent-child edge and its target is the
  parent (`issue dep add CHILD parent-child:PARENT`), never the reverse. A
  reversed edge drops the member out of `--parent`; `issue admin validate`
  flags any pair of issues that each name the other as parent.
- Example: `issue dep list IM-102`
- Skill: `/issue-dep`

### show -- print an issue as it is on disk
- Replaces: `cat`-ing the file, or `sed`-ing out one section.
- Example: `issue show IM-079 --section Design`
- Example: `issue show IM-050 IM-051 --json id,store`
- Skill: `/issue-show`

### search -- body + frontmatter search
- Replaces: `grep -r` over the store; supports substring and regex plus filters.
- Example: `issue search "concurrent edit" --prefix IM,DOUG --status open`
- Skill: `/issue-search`

### list -- filter-only enumeration (no text query)
- Replaces: `ls` in the store dir, then eyeballing status.
- Example: `issue list --prefix IM --status open --type bug`
- Whole-phase view: `issue list --parent IM-332` lists every child of a
  phase (or any parent) with its status -- including members the parent does
  not block. `--parent` matches any parent-child edge, cross-prefix too, and
  is spelled the same on `search` and `ready`.
- Inbound edges of any kind: `issue list --references IM-101` lists every issue
  carrying an edge to IM-101 (`blocks`, `parent-child`, `related`,
  `discovered-from`), each row naming the matching kind; `--references
  related:IM-101` restricts to one kind. `--parent` is the `parent-child:` case.
  `issue show IM-101` prints a derived "Referenced by" block of the same edges.
  `issue dep list` stays outgoing-only; nothing is written to the target.
- Skill: `/issue-list`

### index -- grouped-by-status board
- Replaces: hand-tallying open/in-progress counts from a directory listing.
- Example: `issue index --prefix IM --status open,in-progress`
- Skill: none (read-only board; use `issue list`/`issue search` skills for scripted reads).

### ready -- the ready-to-claim set
- Replaces: manually checking which open issues have all their `blocks` deps done.
- Example: `issue ready --prefix IM --actor claude-w5`
- `issue ready --parent IM-332` narrows the ready set to one phase's members;
  `--references [KIND:]ID` narrows it to issues carrying an edge to ID.
- Answers "what can I claim". For "why can I not claim X", add `--filtered all`
  (off by default, and never bounded by `--limit`).
- Skill: none directly -- `/issue-start` consumes it opportunistically.

### capabilities -- what this repo's backend enforces
- Replaces: learning from a refusal that a backend cannot do something.
- Example: `issue capabilities --json capability,strength`
- Each named capability is `enforced`, `advisory` (the verb runs best-effort
  and lists the capability under `advisory` in its `--json` output), or
  `unsupported` (the verb exits 1 with `reason=capability-unsupported`). The
  local store declares every capability enforced.
- Skill: none (read-only discovery read).

---

## Tier 2 -- history (read-only git archaeology)

All four run inside the store git repo, acquire no locks, and refuse legacy
mode with an actionable `git` fallback.

### history show -- one issue's commit log
- Replaces: `git log --follow -- <store>/PFX/ID.md`.
- Example: `issue history show IM-030`
- Skill: `/issue-history`

### history search -- pickaxe across store history
- Replaces: `git log -S "<term>"` inside the store.
- Example: `issue history search "ConcurrentEdit" --since 2.weeks.ago`
- Skill: `/issue-search-history`

### history at -- an issue as of a past ref or date
- Replaces: `git show <ref>:<store>/PFX/ID.md`.
- Example: `issue history at IM-030 --at v1.5.0`
- Skill: `/issue-show-at`

### history activity -- recent store activity grouped by issue
- Replaces: `git log --name-only` plus manual grouping.
- Example: `issue history activity --since 30.days.ago`
- Skill: `/issue-activity`

---

## Tier 3 -- admin (maintenance, scaffolding, distribution)

Utility surface. These deliberately ship without skills -- they are operator
tools, not per-issue lifecycle steps.

- `issue admin reindex` -- regenerate INDEX.md (`--all` walks every `.issues/` + the store).
- `issue admin validate FILE...` -- structural frontmatter linter (schema + id/filename/prefix).
- `issue admin snapshot` -- one-shot catchup sweep; commits pending store state, else exit 0.
- `issue admin reap` -- clear expired TTL leases (`--dry-run` to preview); never touches a valid lease.
- `issue admin init-store --store ROOT` -- scaffold or converge a store (idempotent).
- `issue admin init-project` -- register the current repo under a prefix in `<store>/.repos`.
- `issue admin migrate --project PATH` -- one-shot copy of a project's `.issues/` into the store.
- `issue admin selftest` -- end-to-end smoke against a throwaway temp store (no network, self-cleaning).
- `issue admin install-skills` -- install the shipped skills into `~/.claude/skills/` (post-brew step).

---

## Skill map

Fifteen `/issue-*` skills wrap the verbs 1:1. Restart Claude Code after
`issue admin install-skills` for them to register.

Live-state (eleven): `/issue-create`, `/issue-start`, `/issue-complete`,
`/issue-cancel`, `/issue-block` (block + unblock), `/issue-edit`,
`/issue-dep`, `/issue-note`, `/issue-search`, `/issue-list`, `/issue-show`.

Read-only history (four): `/issue-history`, `/issue-search-history`,
`/issue-show-at`, `/issue-activity`.

No skill by design: `transition` (use the workflow wrappers above), `ready`
and `index` (read-only aggregates), and every `admin` subverb.

---

## Composition recipes

Common multi-step flows, each replacing a handful of ad hoc commands.

### Find ready work, then claim it
```
issue ready --prefix IM --actor claude-w5 --json id,title
issue start IM-024 --branch issue-024-foo --claim claude-w5
```

### Complete with a closing note
```
issue note IM-024 "verified acceptance checks A-D"
issue complete IM-024 --reason "all acceptance checks passed"
```
`complete` on an `open` issue passes through in-progress in one commit, so
you can complete without a separate `start`.

### Add a dependency (blocks), safely
```
issue dep add IM-102 blocks:IM-101 --dep-note "needs the lib landed first"
issue dep list IM-102
```
A `blocks` edge that would close a cycle is refused (exit 1) before any write.
A `parent-child` edge from an active issue to a done/cancelled `phase` is refused
(exit 1, `reason=closed-phase`); reopen the phase or attach to an open one.

### Read one section instead of the whole file
```
issue show IM-079 --section "Acceptance Criteria"
```

### Triage: what is open, and what changed recently
```
issue index --prefix IM --status open,in-progress
issue history activity --since 7.days.ago
```

### Find when a token entered or left the store
```
issue history search "translate_bd_error"
```

### Block, then unblock when the dependency ships
```
issue block IM-024 --reason "waiting on RM-038"
issue unblock IM-024 --to in-progress --reason "RM-038 shipped"
```

---

Every mutating verb honors the loser-side exit-code contract on a write-time
loss: 3 concurrent-edit (retry once), 4 lost-race (pick another target),
5 stale-local-view (refresh first), 7 not-claimable (escalate).

Read verbs report emptiness through the exit code, one rule per class:

- An ENUMERATION read (`search`, `list`, `ready`, `index`, `history search`,
  `history activity`) follows the grep convention -- 0 when it emitted at
  least one row, 1 when it emitted none. Zero-row output still renders; only
  the code reports emptiness.
- A POINT read (`show`, `history show`, `history at`) exits 0 when the named
  record was found and 1 when it was not.

Two non-empty cases a caller must not read as a zero result:

- `--prefix` naming a prefix the store does not have is an ARGUMENT error
  (exit 2, `error=unknown-prefix`, naming the unknown value and the known
  set), so a typo is never indistinguishable from an empty scope. So is a
  `--prefix` that parses to nothing (`--prefix ""`, from an unset variable):
  exit 2, `reason=empty-prefix-scope`, never a silent widening to the whole
  store. `--parent` holds the same rule: a malformed id, an id the store does
  not hold, or an empty list is exit 2 (`reason=bad-parent-id` /
  `unknown-parent` / `empty-parent-scope`), never an empty child set.
  `--references` holds it too (`reason=bad-references-id` /
  `unknown-references-kind` / `unknown-references-target` /
  `empty-references-scope`).
- A store that cannot be used -- none resolved, or a resolved root that is
  absent -- is a precondition failure (exit 1) carrying
  `error=precondition-failed reason=store-unresolvable`, not an empty result.
  Branch on the stderr payload, not on the bare code.
