# Usage patterns: parallel work against the issue store

> **Pattern 2 (subagents) is supported (IM-346).** Each subagent holds its
> own claim identity: the orchestrator names it with `--actor` and claims
> under it, so siblings are fenced like separate sessions, and the recorded
> claim generation resolves from every worktree. An acceptance run on
> 2026-12-07 (orchestrator plus two concurrent subagents, throwaway store)
> showed distinct actors on both claims, exit 4 on each cross-claim, and a
> guarded completion from each member's worktree.
>
> **Pattern 3 (sandboxed runs) is supported.** IM-351 and IM-358 piloted it
> in three stages: one issue end to end, then two two-member phases run
> concurrently and landed into a phase branch with no operator interaction.
> release-mgmt v2.31.0's `phase-runner` now runs a phase round; its
> conflict path (a member whose PR conflicts with an already-landed one) was
> tested live against a throwaway Gitea repo (release-mgmt RM-182).

There are three ways to put several agents on one phase at the same time
(Pattern 3 also covers a single issue run in a sandbox):

| | 1. Separate sessions | 2. One session orchestrating subagents | 3. One host session orchestrating sandboxed sessions |
|---|---|---|---|
| Who works a member | its own Claude Code session | a subagent of one orchestrating session | a docker-dev-env sandbox launched by `phase-runner` (or `dispatch-issues` for one issue) |
| Claim identity | one per session, automatic | one per subagent: the orchestrator names it (`--actor`) and claims under it | one per run, held by the host; the sandbox never touches the store |
| Lease fencing between workers | enforced (exit 4 on a held claim) | enforced (exit 4 on a held claim), one actor per subagent | by construction: the sandbox cannot reach the store |
| What a worker hands back | a merged member branch | commits in a host worktree | a Gitea PR from `agent/<branch>` into `main` or the phase branch, landed by `phase-runner land` or `land-issues` |
| Operator attention | one terminal per member | one terminal; subagent output arrives as reports | none per run: the host lands phase members itself; landing on `main` passes an optional operator gate |
| Context isolation | full: each session plans from scratch | the orchestrator sees only each subagent's summary | full: the sandbox sees only its clone and its prompt |
| Best for | multi-day members, members needing operator judgement mid-work | short, well-specified members the orchestrator can brief completely | code-only members specified well enough to run unattended, with no store access and no host-only checks during the work |
| Support status | supported (the P2 design baseline) | supported (IM-346) | supported (IM-351, IM-358, IM-357) |

All three patterns rely on the same phase planning: the phase parent states the
parallel structure, members carry `parent-child` edges to it, and
`issue ready --parent <id>` lists every member that can start now (see
`docs/plan.md` "Convention: phase planning for parallelism").

---

## What the product guarantees in all patterns

These hold for any number of concurrent writers, sessions or subagents alike,
because they are enforced per process and per issue, not per actor. In
Pattern 3 only the host orchestrator is a writer; the sandboxes are not.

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

What differs between the patterns is **claim identity**. The state-consuming
`/issue-*` skills resolve their actor as `--actor NAME`, then `ISSUE_ACTOR`,
then `claude-code-$PPID`, and keep session state per actor under the git
common dir (`.git/issue-mgmt-sessions/<actor>.json`), which every worktree of
the repo shares. Measured on 2026-12-03:

- Two Claude Code sessions have different `$PPID`s, so the default gives them
  distinct actors and distinct state files. Claims fence them.
- A subagent's Bash `$PPID` **equals its parent session's** (subagents run in
  the same `claude` process), and it shares the parent's environment. The
  default therefore collapses every subagent into the parent's actor, so a
  subagent's actor is always named explicitly with `--actor` -- the one input
  that can differ per subagent. Under distinct actors, siblings are fenced
  like separate sessions (exit 4 on a held claim).
- A claim recorded from one worktree is visible from every other worktree of
  the same repo, because the state file lives in the shared git common dir,
  not in a worktree.
- A DDE sandbox has no claim identity at all. Its container holds a fresh
  clone of the Gitea repo and nothing else writable; the store is not cloned,
  is not under the read-only `/host/projects` mount (it is a sibling of
  `projects/`), and `ISSUE_STORE_ROOT` is not passed in (docker-dev-env
  DDE-028).

---

## Store safety (all patterns)

These rules come from `docs/plan.md` "Convention: store safety" and apply to
every session and subagent. A Pattern 3 sandbox satisfies rules 1 and 2 by
construction; rule 3 applies inside it as written.

1. `ISSUE_STORE_ROOT` is inherited from the environment Claude Code was
   launched from, so every session and subagent writes to the real store. A
   probe of a **mutating** verb must pin `ISSUE_STORE_ROOT` to a `mktemp -d`
   store.
2. Lease claims are made by the owning session, never by a subagent, so a
   crashed subagent cannot leave a lease held. In Pattern 2 the owning
   session claims *for* each subagent, under that subagent's actor.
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

## Pattern 2: One session orchestrating subagents

### How it works

One orchestrating session owns the phase: it creates the branches, claims
every member, briefs one subagent per member, reviews what comes back, and
performs every lease operation and every merge. Subagents only implement:
they edit code and docs in their assigned worktree and may append notes to
their own issue. They never claim, renew, complete, cancel, block, or merge.

- **One actor per subagent.** The orchestrator names each subagent's actor,
  `claude-code-$PPID.<ID>` (its own default actor plus the member id), and
  makes the claim under it with `/issue-start <ID> --actor <actor>` from the
  member's worktree. The store shows which member is held for which worker,
  and a second claim on a held member under a different actor exits 4.
- **Generation is recorded per actor, shared across worktrees.** The claim's
  generation lands in `.git/issue-mgmt-sessions/<actor>.json` in the git
  common dir, so `/issue-complete <ID> --actor <actor>` run from the member
  worktree (or from anywhere in the repo) passes the right
  `--claim-generation`. A sibling's actor has no record of the claim, so it
  cannot borrow the guard.
- **The orchestrator renews on check.** Each time the orchestrator checks on
  a member (a report arrives, or it looks in on a long-running subagent), it
  renews that member's lease. The brief does not ask a subagent to renew.
- **Crash safety.** A subagent that dies leaves no lease of its own. The
  orchestrator still holds the claim under the subagent's actor and decides
  whether to re-brief a new subagent under the same actor or release it.

### Known gaps

- The store does not authenticate actors: `--actor` is a name, not a
  credential. The restriction that subagents never run lifecycle verbs is in
  the brief; a subagent that ignores it, or passes a sibling's actor, acts as
  an unfenced writer.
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
   b. Name its actor: ACTOR=claude-code-$PPID.<ID>.
   c. Claim it under that actor, from the member worktree:
      `/issue-start <ID> --actor <ACTOR> --branch issue-NNN-<slug> --lease-ttl 7200`.
      The skill records the claim generation for <ACTOR> where every
      worktree can read it, and records the branch. On exit 4, skip the
      member and tell me who holds it.
4. Spawn one subagent per claimed member, in a single message so they run
   concurrently, WITHOUT worktree isolation. Give each the brief below,
   filled in with its <ACTOR>.
5. Every time you check on a member -- a report arrives, or you look in on
   one still running -- renew its lease first:
   `issue transition <ID> --renew --claim-generation <N> --json`, with <N>
   read from that member's state the way /issue-complete reads it (its
   canonical session-identity snippet with ACTOR_ARG=<ACTOR>).
6. As each report arrives: review the diff in its worktree, run the member's
   acceptance criteria yourself, and present them to me. Do not trust the
   report's claims of passing tests; re-run them.
7. When I confirm a member: from its worktree, run
   `/issue-complete <ID> --actor <ACTOR> --reason "<summary>"`, then merge
   issue-NNN-<slug> into phase-<slug> with --no-ff, one member at a time.
   Regenerate docs/cli-surface.json on the phase branch if it conflicts;
   never hand-merge it.
8. If a subagent fails or stalls, tell me; either re-brief a fresh subagent
   on the same worktree under the same <ACTOR>, or release the claim with
   `issue transition <ID> --release`.
```

### Brief the orchestrator gives each subagent

```text
You are implementing <ID> ("<title>") of phase <PHASE-ID>. Your actor is
<ACTOR>; the orchestrator holds <ID>'s claim under it.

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
- append progress to your own issue: `issue note <ID> "<text>"`;
- edit your own issue's sections with `/issue-edit <ID> --actor <ACTOR> ...`,
  so the edit is guarded by your claim's generation.

You must NOT:
- run `issue start`, `issue transition`, `issue complete`, `issue cancel`,
  `issue block`, `issue unblock`, `issue dep`, or any `issue admin` verb
  against the real store, or /issue-start, /issue-complete, /issue-cancel,
  /issue-block -- the orchestrator does those under your actor;
- pass any actor other than <ACTOR>;
- touch any other member's issue or worktree;
- merge, rebase onto, or push any branch.

When done, report: what changed (files and commits), each acceptance
criterion with the exact command you ran and its result, and anything you
could not finish or that needs an operator decision.
```

---

## Pattern 3: One host session orchestrating sandboxed runs

Piloted by IM-351 and IM-358 (one issue end to end, then two two-member
phases landed into a phase branch with no operator interaction; runs of
about a minute and $0.25 each when the issue is well specified). The
tooling is release-mgmt v2.31.0+: `phase-runner` runs a phase round,
`dispatch-issues` and `land-issues` run a single issue. This section
covers only what the tools leave to the host session and the operator;
each tool's `--help` and the release-mgmt README cover the rest.

### How it works

One host session owns the work. The sandbox only implements.

- **`phase-runner dispatch <PARENT>`** claims every ready member of the
  phase, launches one sandbox run per member at once, tests each PR on the
  host, and writes a decision packet per PR (`packet-<PR>.md`) plus a
  `decisions-template.yaml`. It stops there.
- **The host decides** land, hold, or redispatch for each PR, in a
  `decisions.yaml` -- the step no tool takes.
- **`phase-runner land <PARENT> --decisions <file>`** renews the claims,
  lands each `land` entry into the phase branch one at a time (bringing a
  conflicting PR up to date with `land-issues resolve` first), completes
  each landed issue fenced by its claim generation and brief hash, keeps the
  claims of held and re-dispatched members, runs the combined test on the
  phase branch, and prints -- never runs -- the merge to `main`.
- **The run** (docker-dev-env) is a fresh container that clones
  `dougtech/issue-mgmt` from the NAS Gitea at the base branch, runs Claude
  Code on the rendered prompt, and opens a PR from `agent/<branch>`. The
  agent's report, `pr-body.md`, becomes the PR description:
  `## Verification`, `## Findings`, `## Needs a decision`.
- **The sandbox cannot reach the store**, so claims, notes, and
  completions are the host's by construction.

The repo's side of the contract is two files, both read from the host
checkout, never from a PR's branch:

- **`.dispatch.yaml`** -- the test command and its expected result
  (`make test`, `failures=0, skipped=0`), the prompt addendum's path, and
  the `regenerate` entry that lets `resolve` rebuild
  `docs/cli-surface.json` instead of hand-merging it.
- **`.dispatch/prompt-addendum.md`** -- the repo layer of the prompt. The
  rendered prompt is three labelled layers: release-mgmt's base contract,
  its workspace rules (host-only files, no store, the issue id in commit
  subjects, bash 3.2, throwaway stores), then this file. Change a rule the
  sandbox must keep here, not in this doc.

What it costs: the sandbox cannot read its own issue, append notes, use the
`/issue-*` skills, or run host-only checks (see Known gaps).

### Who lands what

The operator trusts the host session to land work, including on `main`
(decision recorded on IM-351, 2026-12-05).

| Hop | Landed by | Operator involvement |
|---|---|---|
| Phase member: `agent/issue-NNN-<slug>` -> `phase-<slug>` | the host, `phase-runner land` | none |
| Single issue: `agent/issue-NNN-<slug>` -> `main` | the host, `land-issues land --approve` | the main-landing gate |
| Phase: `phase-<slug>` -> `main` | the host: a local `git merge --no-ff`, pushed (the command `phase-runner land` prints) | the main-landing gate |

- **Two identities.** `dde-agent` authors run PRs; `dougtech` (the host)
  approves and merges. `phase-*` requires one approval, which the host's
  landing gives; `main`'s push and merge whitelists keep the bot off it
  (DDE-111).
- **The phase hop has no PR.** Everything on the phase branch already landed
  through a reviewed PR, and Gitea refuses self-approval.
- **The main-landing gate** is a `PreToolUse` hook with a switch file
  (`off` / `ask` / `deny`) on commands that land on `main` (DOUG-105). **Until
  DOUG-105 ships, the host asks the operator before landing on `main`.**

### Deciding each PR

The decision is the host's, without the operator, except where it changes
an issue's scope.

- **land** when the PR is green on the host, its diff does what the issue
  asks and nothing else, and its `## Needs a decision` is `None.` A choice
  listed there that breaks a stated rule makes the result wrong, however
  green the tests are. A packet with a non-empty `## Needs a decision` is
  marked blocking: landing it needs a `reason` that answers it. The
  `summary` is the completion summary written to the issue.
- **redispatch** when the failure was transient (budget, infrastructure),
  once.
- **hold** anything else. The claim is kept and the member goes in the
  report to the operator. The host does not change an issue's scope on its
  own.
- **Re-dispatching a held member** needs the operator's approval. The host
  folds the review finding into the issue's Summary as a constraint (see
  "Scope lives in the Summary") and runs the member again by "The
  single-issue flow" with `--base phase-<slug>` and a new `--branch`,
  landing with the generation recorded in the round's `run.json`. A
  re-dispatched member is `in-progress`, so the next `phase-runner dispatch`
  does not pick it up. Close the superseded PR with
  `land-issues close <PR> --comment "Superseded by #<new>"`.
- **Transcribe** anything worth keeping from a packet into the issue with
  `issue note`; the sandbox cannot.

### Which issues fit

An issue fits Pattern 3 only if all of these hold:

- its deliverable is code, tests, and in-repo docs (no store edits, no
  release ceremony, no `/update-*` skill);
- its **Summary and acceptance criteria in the store** are complete enough to
  work without asking anyone anything (see "Scope lives in the Summary").
  It has an `## Acceptance Criteria` section, and the Summary states the
  outcome and any rule the change must keep, not the function to edit.
  IM-356's Summary said "extend refine_usage_error", whose signature could
  not carry what was needed, and the agent took the shortcut that fit the
  brief;
- nothing in it must be verified *during* the work by a host-only check
  (bash 3.2 or BSD-tool behavior, coverage, docker-gated verification, the
  store-backed surface lint).

An issue that fails any of these goes to Pattern 1 or 2. In a phase the
patterns mix freely, because the host holds the claims either way; take the
non-fitting members before running `phase-runner dispatch`, which claims
every ready member.

### Scope lives in the Summary

The prompt is rendered from the store's Summary and Acceptance Criteria
sections only. A scope decision recorded only in `## Implementation Notes`
never reaches the sandbox. Before dispatch, fold every scope decision into
the Summary (`issue edit <ID> --section Summary --replace-file <path>`). To
extend the current text, start from `issue show <ID> --section Summary` and
delete its first line: `show` prints the `## Summary` heading, which
`--replace-file` refuses as an escaping header.

The dispatch records a hash of that brief, and landing refuses a PR whose
issue was edited since (`stale-brief`). An edit to a dispatched member's
Summary therefore means a re-dispatch, never a landing of the old PR.

**Rules the agent must keep go in the prompt, not only in the repo.** The
sandbox loads CLAUDE.md, but `docs/requirements.md` is read on demand and
`.claude/rules/surface-governance.md` loads only when a `lib/cli/` file is
opened with the Read tool. IM-356's first run broke
`surface.explicit-output-mode` with a green suite. A rule one change must
keep goes in its Summary; a rule every change must keep goes in
`.dispatch/prompt-addendum.md`. The durable fix is a test that fails on the
violation (IM-360).

### Preflight (once per session, before the first run)

`phase-runner dispatch` checks the tool versions, that Gitea has the current
phase branch, and a dry run of each member. Before it:

1. **The Gitea host resolves:** ping the `gitea.host` named in `.publish.yaml`.
   If a LAN name fails while the router still answers for it, renew the DHCP
   lease rather than flushing the DNS cache.
2. **Gitea has the base.** The run clones the Gitea repo, not the host tree:
   push `main` (and the phase branch) after any host commit, so every run
   clones the current head.
3. **A container baseline exists** for the base commit, so a failure in a
   run can be told apart from a pre-existing Linux failure:
   `mkdir -p $HOME/dde-runs/baseline-<sha>`, then
   `docker-dev run-session dougtech/issue-mgmt --session-type exec --base <base> --cmd "make test" --budget 15m --out $HOME/dde-runs/baseline-<sha>`
   (`run-session` refuses an `--out` that does not exist yet, DDE-117).
   Anything other than the `.dispatch.yaml` baseline is filed as its own
   issue before dispatching against it.

### Running a phase

1. **Branch.** Create and publish the phase branch
   (`git worktree add .worktrees/phase-<slug> -b phase-<slug>`, then
   `git -C .worktrees/phase-<slug> push origin phase-<slug>`). The
   `phase-*` rule covers it at once. Run `phase-runner` from that worktree:
   the PRs target its current branch.
2. **Dispatch:**
   `phase-runner dispatch <PARENT> --run-dir $HOME/dde-runs/<PARENT>-<n>`.
   Always pass `--run-dir`: the default is inside the checkout, and a run
   directory is never reopened, so each round takes a new `<n>`. The claims
   are held as the `.dispatch.yaml` `actor`, else `phase-runner`, under a
   lease covering the budget plus review. Exit 1 with no packets is a
   preflight or launch failure: read `preflight.json` and the
   `dispatch-<ID>.log` files.
3. **Decide.** Read each `packet-<PR>.md` and the PR's diff
   (`land-issues show <PR>`), copy `decisions-template.yaml` to
   `decisions.yaml`, and fill it per "Deciding each PR".
4. **Land:** `phase-runner land <PARENT> --decisions $HOME/dde-runs/<PARENT>-<n>/decisions.yaml`.
   Exit 0: everything marked `land` landed and the combined test passed.
   Exit 4: a member was held during landing (a conflict `resolve` could not
   settle, a stale brief, or a moved claim); the reason is printed, the claim
   is kept, and it joins the held list. Exit 3: a renewal was refused and
   nothing landed. Exit 1: a landing or the combined test failed.
5. **Host-only checks on the combined branch.** Pull the phase branch and run
   `make surface-lint` (the store-backed half no sandbox or `resolve` can
   run) and any acceptance check `make test` does not cover.
6. **CHANGELOG.** The sandbox may not edit `CHANGELOG.md`: the host writes
   one `[Unreleased]` entry per landed member on the phase branch, runs
   `validate-changelog CHANGELOG.md`, commits, and pushes.
7. **Merge to `main`.** When every member is landed or held, run the
   phase's pre-merge checks, then the merge command `phase-runner land`
   printed, through the main-landing gate. Members still held stay open with
   their claims; the operator decides whether the phase merges without them.
8. **Report** to the operator at the end, not per member: what landed, what
   was held and why, the host test results, and cost per run (each
   member's `dispatch-<ID>/batch-results.json`).

### The single-issue flow

For one issue into `main`, or a re-dispatched phase member into its phase
branch (`<base>` is `main` or `phase-<slug>`):

1. **Claim:**
   `issue transition <ID> --claim "claude-code-$PPID.<ID>" --lease-ttl 14400 --json`,
   and record `claim_generation` (`<N>`). A re-dispatched member already
   has its claim: use the generation from `run.json`.
2. **Launch** as a background command:
   `dispatch-issues run <ID> --base <base> --out $HOME/dde-runs/<ID> --execute`
   (add `--branch <new>` for a re-dispatch). Always pass `--out`: the default
   is inside the repo. It exits 1 only on a failed run, and prints the
   hand-off command with the brief hash.
3. **Review:** `land-issues review <PR>` runs the `.dispatch.yaml` test on the
   host at the PR's head. Its "branch protection: (none)" line is wrong for a
   branch covered only by the `phase-*` glob (RM-176). Read the diff and the
   PR description, then decide per "Deciding each PR".
4. **Land and complete:**
   `land-issues land <PR> --approve --method merge --issue-map <PR>=<ID>@<N> --brief-hash <ID>=<HEX> --summary "<ID>=<summary>" --strict-outcomes`,
   with the brief hash from step 2. Into `main`, this passes the
   main-landing gate. Its plan line prints `tests_passed=False` because
   `land` runs no tests here (RM-177); step 3's result stands.
5. **Check the outcome.** Exit 0: merged and completed. Exit 4
   (`stale-generation`) or 6 (`stale-brief`): nothing merged; re-claim, or
   re-dispatch on the current brief. Exit 3 or 5: merged, completion not
   done; complete by hand
   (`issue complete <ID> --claim-generation <N> --summary "<summary>"`).

### Known gaps

- **No store inside.** The sandbox cannot `issue note`; its report is the PR
  description, and the host transcribes what is worth keeping.
- **Linux, not macOS.** The container is Debian with bash 5 and GNU
  coreutils. The host test `phase-runner` and `land-issues review` run is
  the bash 3.2 / BSD check.
- **The store-backed surface lint runs only on the host** (`make
  surface-lint`, step 5 of "Running a phase"); the sandbox, `resolve`, and
  `make test` run only the hermetic half.
- **Host-only checks.** `coverage-model` is not in the image (DDE-078);
  docker-gated verification scripts SKIP. Run these on the host.
- **Concurrency limits.** Two concurrent runs fit a 2-CPU, 7.7 GiB docker
  VM. Unproven: more than two, a shared image built on a cache miss, and
  account rate limits on the shared OAuth token.

### Instructions for the top-level agent (paste into the ONE host session)

```text
Run <ID> (or every fitting member of phase <PHASE-ID>) as DDE sandboxed
runs per docs/usage-patterns.md Pattern 3. You own every claim, note,
decision, landing, and completion; the sandboxes only implement.

Do not stop to ask me for anything except: a preflight failure, a scope
question (an issue whose Summary is not enough, or re-dispatching a held
member), and landing on main (the main-landing gate -- until DOUG-105
ships, ask me directly).

1. Preflight per "Preflight". Report the baseline only if it is not the
   expected one.
2. Check fit ("Which issues fit") and that each Summary carries all scope.
   For a phase: `issue ready --parent <PHASE-ID>`; take any non-fitting
   member to Pattern 1 or 2 first; create and push phase-<slug>.
3. Single issue: "The single-issue flow". Phase: "Running a phase" --
   phase-runner dispatch, decide every PR per "Deciding each PR" without
   asking me, phase-runner land, then steps 5-8.
4. Report: what landed, what was held and why, host test results, cost per
   run, and every place this doc was wrong or missing (also recorded as
   `issue note` on the tracking issue while it happens).
```
