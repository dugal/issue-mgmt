# Usage patterns: parallel work against the issue store

> **Status: PROVISIONAL (IM-347).** The subagent pattern below is a
> workaround, not a first-class mode: subagents spawned by one session share
> that session's claim identity, so the lease surface cannot fence them from
> each other (IM-346). Until IM-346 lands, the subagent pattern keeps every
> lease operation in the orchestrating session. Revisit this doc, and drop
> this banner, when IM-346 ships.

There are two ways to put several agents on one phase at the same time:

| | Separate sessions | One session orchestrating subagents |
|---|---|---|
| Who works a member | its own Claude Code session | a subagent of one orchestrating session |
| Claim identity | one per session, automatic | one per session; the orchestrator names a distinct actor per member (workaround) |
| Lease fencing between workers | enforced (exit 4 on a held claim) | enforced only because the orchestrator holds every claim |
| Operator attention | one terminal per member | one terminal; subagent output arrives as reports |
| Context isolation | full: each session plans from scratch | the orchestrator sees only each subagent's summary |
| Best for | multi-day members, members needing operator judgement mid-work | short, well-specified members the orchestrator can brief completely |
| Support status | supported (the P2 design baseline) | provisional (see banner) |

Both patterns rely on the same phase planning: the phase parent states the
parallel structure, members carry `parent-child` edges to it, and
`issue ready --parent <id>` lists every member that can start now (see
`docs/plan.md` "Convention: phase planning for parallelism").

---

## What the product guarantees in both patterns

These hold for any number of concurrent writers, sessions or subagents alike,
because they are enforced per process and per issue, not per actor:

- **Per-issue locks.** Every mutating verb takes a per-issue lock; a write
  that loses the lock exits 3 (`concurrent-edit`) with structured stderr.
- **Serialized ID assignment.** `issue create` takes a per-prefix create
  lock, so concurrent creates never collide on an ID.
- **Loser-side exit codes 3-7.** 3 retry once, 4 pick another target,
  5 refresh, 7 escalate. Under `--json` the error is one JSON line.
- **Claims.** `issue transition <id> --claim <actor>` refuses (exit 4) when
  a *different* actor holds a valid lease. A same-actor re-claim is an
  exit-0 no-op. Terminal transitions (`done`, `cancelled`) release the claim
  in the same write.
- **Fencing.** `--claim-generation N` on `issue transition` and `issue edit`
  refuses a write when the claim has moved to a new ownership era since N was
  recorded (exit 5) or the lease expired (exit 7). Renew and terminal
  transitions check the generation, not the actor.
- **Lease TTL.** 3600s by default, `--lease-ttl` to override, no automatic
  renewal. `issue admin reap` (also run by `issue start` and `issue ready`)
  clears expired leases.

What differs between the patterns is **claim identity**. The `/issue-*` skills
default the actor to `claude-code-$PPID` and keep session state in
`<git toplevel>/.claude/issue-mgmt-sessions/$PPID.json`. Measured on
2026-12-03:

- Two Claude Code sessions have different `$PPID`s, so they get distinct
  actors and distinct state files. Claims fence them.
- A subagent's Bash `$PPID` **equals its parent session's** (subagents run in
  the same `claude` process). Every subagent therefore defaults to the parent's
  actor, and siblings cannot fence each other. A subagent started with
  worktree isolation also has a different git toplevel
  (`.claude/worktrees/agent-<id>`), so it never sees the claim generation the
  parent recorded.

---

## Store safety (both patterns)

These rules come from `docs/plan.md` "Convention: store safety" and apply to
every session and subagent:

1. `ISSUE_STORE_ROOT` is inherited from the environment Claude Code was
   launched from, so every session and subagent writes to the real store. A
   probe of a **mutating** verb must pin `ISSUE_STORE_ROOT` to a `mktemp -d`
   store.
2. Lease claims are made by the owning session, never by a subagent, so a
   crashed subagent cannot leave a lease held.
3. To check branch behavior, use `./scripts/issue` from the worktree, not the
   Homebrew `issue`.

---

## Pattern 1: Separate sessions

### How it works

The operator opens one Claude Code session per member (each in its own
terminal). Each session claims one ready member under its own automatic
identity, works it in its own worktree, and merges it back into the phase
branch. Sessions coordinate only through the store: a claim another session
already holds is refused with exit 4, and the session picks another ready
member.

### Setup (once per phase)

The first session to start creates the phase branch if it does not exist (git
refuses a second creation, so a race between sessions is harmless):

```bash
git worktree add .worktrees/phase-<slug> -b phase-<slug>
```

### Instructions for the top-level agent (paste into EACH session)

```text
Work one member of phase <PHASE-ID>, in this session only. Do not spawn
subagents for other members; other sessions are taking them.

1. Run `issue ready --parent <PHASE-ID>`. Pick a ready member nobody holds.
   If the list is empty, report that and stop.
2. If branch phase-<slug> does not exist, create it:
   `git worktree add .worktrees/phase-<slug> -b phase-<slug>`.
3. Cut the member branch from the phase branch:
   `git worktree add .worktrees/issue-NNN-<slug> -b issue-NNN-<slug> phase-<slug>`
   and do all work from that worktree.
4. Claim with /issue-start <ID> --branch issue-NNN-<slug>. On exit 4 another
   session holds it: go back to step 1 and pick a different member.
5. Work the member per CLAUDE.md (Task Completion Workflow; never check off
   without my confirmation). If the work runs past the lease (1h default),
   renew: `issue transition <ID> --renew --claim-generation <N>`.
6. When I confirm the member is done: /issue-complete <ID>, then merge
   issue-NNN-<slug> into phase-<slug> with --no-ff. If
   docs/cli-surface.json conflicts, regenerate it on the phase branch
   (`make cli-surface` after `make surface-lint`); never hand-merge it.
7. Report back, and say whether `issue ready --parent <PHASE-ID>` still shows
   unclaimed members.
```

---

## Pattern 2: One session orchestrating subagents (provisional)

### How it works

One orchestrating session owns the phase: it creates the branches, claims
every member, briefs one subagent per member, reviews what comes back, and
performs every lease operation and every merge. Subagents only implement:
they edit code and docs in their assigned worktree and may append notes to
their own issue. They never claim, renew, complete, cancel, block, or merge.

This division is what makes the pattern safe today despite IM-346:

- **Distinct actors.** The orchestrator claims each member under a distinct,
  explicit actor (`--claim claude-code-$PPID.<ID>`) instead of the shared
  default, so the store shows which member is held for which worker. A
  mistaken second claim under a different actor exits 4.
- **Generation stays with the orchestrator.** Renew and `done` are fenced by
  `--claim-generation`, and only the orchestrator has the number, so a
  subagent cannot complete or extend a member, its own or a sibling's.
- **Crash safety.** A subagent that dies leaves no lease of its own. The
  orchestrator still holds the claim and decides whether to re-brief a new
  subagent or release it.

### Known gaps until IM-346

- Nothing in the store *stops* a subagent from running a lifecycle verb; the
  restriction is in the brief. A subagent that ignores it acts as an
  unfenced writer.
- The `/issue-*` skills invoked from a subagent would pick the parent's
  default actor and a worktree-local state file; subagents must not use the
  workflow-side skills (`/issue-start`, `/issue-complete`, `/issue-cancel`,
  `/issue-block`, and the claim-guarded paths of `/issue-edit`).
- Leases do not renew themselves. The orchestrator claims with a TTL that
  covers the expected run (`--lease-ttl 14400`) or renews between subagent
  reports.
- Members that touch the same files (spec.md, skills, the cheat sheet)
  produce merge conflicts on merge-back; the orchestrator resolves them
  serially on the phase branch.

### Worktrees

The orchestrator creates each member's worktree itself, at the project's
standard location, and hands the subagent the absolute path. It does not use
the Agent tool's worktree isolation: that cuts a `worktree-agent-<id>` branch
under `.claude/worktrees/` from the current HEAD, not an `issue-NNN-<slug>`
branch from the phase branch.

### Instructions for the top-level agent (paste into the ONE session)

```text
Orchestrate phase <PHASE-ID> with one subagent per ready member. You own all
claims, renewals, completions, and merges; subagents only implement.

1. Run `issue ready --parent <PHASE-ID>` and list the ready members. Tell me
   which you plan to run in parallel and the file overlaps between them
   (from the phase parent's Summary). Wait for my go-ahead.
2. Create the phase branch if missing:
   `git worktree add .worktrees/phase-<slug> -b phase-<slug>`.
3. For each member <ID>:
   a. `git worktree add .worktrees/issue-NNN-<slug> -b issue-NNN-<slug> phase-<slug>`
   b. Claim it under a distinct actor, from the member worktree:
      `issue transition <ID> --claim "claude-code-$PPID.<ID>" --lease-ttl 14400 --json`
      and record the claim_generation from the JSON. On exit 4, skip the
      member and tell me who holds it.
   c. Record the branch: `issue edit <ID> --set branch=issue-NNN-<slug>`.
4. Spawn one subagent per claimed member, in a single message so they run
   concurrently, WITHOUT worktree isolation. Give each the brief below.
5. As each report arrives: review the diff in its worktree, run the member's
   acceptance criteria yourself, and present them to me. Do not trust the
   report's claims of passing tests; re-run them.
6. When I confirm a member: complete it with
   `issue transition <ID> done --claim-generation <N> --reason "<summary>"`,
   then merge issue-NNN-<slug> into phase-<slug> with --no-ff, one member at a
   time. Regenerate docs/cli-surface.json on the phase branch if it
   conflicts; never hand-merge it.
7. If a subagent fails or stalls, tell me; either re-brief a fresh subagent
   on the same worktree or release the claim with
   `issue transition <ID> --release`.
8. If a run will outlast the lease, renew with
   `issue transition <ID> --renew --claim-generation <N>`.
```

### Brief the orchestrator gives each subagent

```text
You are implementing <ID> ("<title>") of phase <PHASE-ID>.

Worktree: <absolute path to .worktrees/issue-NNN-slug>, branch
issue-NNN-<slug>. Run every command from that directory (cd into it in each
Bash call, or use `git -C <path>`); the shell may reset to another tree
between calls.

Read the issue: `issue show <ID>`. Its Summary and acceptance criteria are
the scope; read the project CLAUDE.md for conventions.

You may:
- edit code, tests, and docs in your worktree, and commit on your branch;
- run tests and `./scripts/issue` (the branch build) against a throwaway
  store: `export ISSUE_STORE_ROOT="$(mktemp -d)"` before any mutating probe;
- append progress to your own issue: `issue note <ID> "<text>"`.

You must NOT:
- run `issue start`, `issue transition`, `issue complete`, `issue cancel`,
  `issue block`, `issue unblock`, `issue dep`, or any `issue admin` verb
  against the real store, or the /issue-* workflow skills;
- touch any other member's issue or worktree;
- merge, rebase onto, or push any branch.

When done, report: what changed (files and commits), each acceptance
criterion with the exact command you ran and its result, and anything you
could not finish or that needs an operator decision.
```
