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
> One path has not run yet: a member whose PR conflicts with an
> already-landed member. Its test is release-mgmt RM-182, a fixture with
> scripted conflicting members (see "Extending to a phase").

There are three ways to put several agents on one phase at the same time
(Pattern 3 also covers a single issue run in a sandbox):

| | 1. Separate sessions | 2. One session orchestrating subagents | 3. One host session orchestrating sandboxed sessions |
|---|---|---|---|
| Who works a member | its own Claude Code session | a subagent of one orchestrating session | a docker-dev-env sandbox launched by `dispatch-issues` |
| Claim identity | one per session, automatic | one per subagent: the orchestrator names it (`--actor`) and claims under it | one per run, held by the host; the sandbox never touches the store |
| Lease fencing between workers | enforced (exit 4 on a held claim) | enforced (exit 4 on a held claim), one actor per subagent | by construction: the sandbox cannot reach the store |
| What a worker hands back | a merged member branch | commits in a host worktree | a Gitea PR from `agent/<branch>` into `main` or the phase branch, landed with `land-issues` |
| Operator attention | one terminal per member | one terminal; subagent output arrives as reports | none per run: the host lands phase members itself; landing on `main` passes an optional operator gate |
| Context isolation | full: each session plans from scratch | the orchestrator sees only each subagent's summary | full: the sandbox sees only its clone and its prompt |
| Best for | multi-day members, members needing operator judgement mid-work | short, well-specified members the orchestrator can brief completely | code-only members specified well enough to run unattended, with no store access and no host-only checks during the work |
| Support status | supported (the P2 design baseline) | supported (IM-346) | supported (IM-351, IM-358); the conflict path is untested (RM-182) |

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

Piloted by IM-351. Stage 1 ran one issue (IM-352) twice -- once by hand with
raw `docker-dev run-session` and a seeded base branch, once with
release-mgmt's `dispatch-issues` -- and landed one result; the single-issue
flow below is what it proved. Stage 2 (phase IM-355) ran two members
(IM-224, IM-344) concurrently against a phase branch: each run took about a
minute and $0.25, both PRs landed and completed without the operator, and
the phase reached `main` through the main-landing gate. Stage 3 (IM-358,
phase IM-359) ran IM-225 and IM-356, chosen to overlap. Both landed, at the
same cost, but review held IM-356's first PR: it read `sys.argv` to pick
an error, breaking a design rule the suite does not check, and passed every
test. The operator approved a Summary fold and a re-dispatch, and the
second PR was right. The two members edited the same function six lines
apart and merged cleanly, so the conflict path still did not fire.

### How it works

One host session owns the work: it claims the issue, launches the sandboxed
run, reviews the PR, lands it, and completes the issue. The sandbox only
implements. The pieces:

- **`dispatch-issues`** (release-mgmt) turns an issue id into a docker-dev
  manifest plus a prompt rendered from the issue's **Summary** and
  **Acceptance Criteria** in the store, prechecks it, and with `--execute`
  launches one `docker-dev` run. One invocation is one run, one branch,
  one PR.
- **The run** (docker-dev-env) is a fresh container that clones
  `dougtech/issue-mgmt` from the NAS Gitea at `--base`, runs Claude Code
  non-interactively on the prompt, commits to `agent/<branch>`, pushes, and
  opens a PR into `--base`. The agent cannot write the PR description; it
  writes `/workspace/out/pr-body.md` (`## Verification` and `## Findings`),
  which the harness posts as the PR description. Artifacts (transcript,
  provenance, patch, cost, `pr-body.md`, `batch-results.json`) land in the
  host `--out` directory.
- **`land-issues`** (release-mgmt) reviews the PR (diff, branch protection,
  tests on the host) and, with `--approve`, approves and merges it on the
  Gitea server. Given the host's claim generation (`--issue-map PR=ID@N`)
  and a summary, it also completes the issue as a fenced write on the
  host's behalf, never claiming it itself.
- **The host session** owns every claim: it claims before dispatch, and the
  completion `land-issues` writes is fenced by that claim's generation.
  `dispatch-issues` never claims and the sandbox cannot reach the store.

What this buys over Pattern 2:

- **Fenced by construction.** The sandbox cannot run a lifecycle verb,
  because it cannot reach the store. Pattern 2's restriction lives in the
  brief; here it lives in the container.
- **Full context isolation and no shared working tree.** Each run has its own
  clone in its own container; nothing on the host is writable from inside.
- **Unattended.** Runs are bounded by `--budget` and need no terminal.
  Stage 1's runs took about 7 minutes and $2 each; stage 2's well-specified
  members took about a minute and $0.25 each.

What it costs: the sandbox cannot read its own issue, append notes, use the
`/issue-*` skills, or run the checks only the host can run (see Known gaps).
The host supplies the first and does the rest.

### Who lands what

The operator trusts the host session to land work, including on `main`
(decision recorded on IM-351, 2026-12-05). The rules:

| Hop | PR opened by | Landed by | Operator involvement |
|---|---|---|---|
| Phase member: `agent/issue-NNN-<slug>` -> `phase-<slug>` | `dde-agent` (the run) | the host session, `land-issues land --approve` | none |
| Single issue: `agent/issue-NNN-<slug>` -> `main` | `dde-agent` (the run) | the host session, `land-issues land --approve` | the main-landing gate, if switched on |
| Phase: `phase-<slug>` -> `main` | none: a local `--no-ff` merge | the host session, pushing `main` | the main-landing gate, if switched on |

- **Two identities, no more.** `dde-agent` authors run PRs; `dougtech` (the
  account the host session acts as) approves and merges. `main` requires no
  approval; its push and merge whitelists (`dougtech` only) keep the bot
  off it. `phase-*` requires one approval, where agent code enters, and the
  host's `land-issues --approve` gives it; even the owner cannot force-merge
  a `phase-*` PR past that. This Gitea configuration is applied to
  `dougtech/issue-mgmt` (DDE-111, 2026-12-05).
- **The phase hop has no PR.** Everything on the phase branch already landed
  through a reviewed PR, so the phase reaches `main` the way every phase
  here does: a local `git merge --no-ff`, pushed. A host-authored PR would
  add nothing to review, and `land-issues land --approve` cannot merge one
  (Gitea refuses self-approval).
- **The main-landing gate** is a Claude Code `PreToolUse` hook with a switch
  file (`off` / `ask` / `deny`), firing on commands that land on `main`
  (DOUG-105). It stops only the host session's tool calls; it is a trust-model
  convenience, not a security boundary. **Until DOUG-105 ships, the host asks
  the operator before landing on `main`** -- the gate in its `ask` position.
- **A member that is red or wrong does not land.** The host does not change
  an issue's scope on its own: a transient failure (budget, infrastructure)
  is re-dispatched once on a new `--branch`; anything else is held, its claim
  kept, and reported in the phase report for the operator.
- **A held member can be sent back.** When the operator approves, the host
  folds the review finding into the issue's Summary as a constraint
  ("Scope lives in the Summary"), renders the prompt again, and dispatches
  on a new `--branch` (the old branch already has an open PR). Close the
  superseded PR by hand in the Gitea UI with a pointer to the new one;
  `land-issues` cannot close a PR yet (RM-181). The claim carries over, so
  the landing uses the same generation.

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
patterns mix freely, because the host holds the claims either way.

### Scope lives in the Summary

`dispatch-issues` renders the prompt from the store's Summary and
Acceptance Criteria sections only. A scope decision recorded only in
`## Implementation Notes` never reaches the sandbox. Stage 1 hit this: a
narrowing of IM-352 recorded as a note would have given the two runs
different acceptance criteria. Before dispatch, fold every scope decision
into the Summary (`issue edit <ID> --section Summary --replace-file <path>`). Anything
else that briefs the run -- a prompt addendum, a seed -- copies that text,
never paraphrases it. To extend the current text, start from
`issue show <ID> --section Summary` and delete its first line: `show`
prints the `## Summary` heading, which `--replace-file` refuses as an
escaping header.

**Rules the agent must keep go in the brief, not only in the repo.** The
sandbox loads CLAUDE.md automatically, but a rule stated elsewhere may never
reach it. `docs/requirements.md` is read on demand, and
`.claude/rules/surface-governance.md` loads only when a `lib/cli/` file is
opened with the Read tool; agents often read with `sed` instead. IM-356's
first run broke `surface.explicit-output-mode` with a green suite. A rule
the change must keep goes in the Summary, and the general ones are in the
addendum. The durable fix is a test that fails on the violation (IM-360).

### Preflight (once per session, before the first run)

1. **The Gitea host resolves:** ping the `gitea.host` named in `.publish.yaml`.
   If a LAN name fails while the router still answers for it, renew the DHCP
   lease rather than flushing the DNS cache. **The tools are
   current:** `brew list --versions docker-dev-env release-mgmt` shows at
   least docker-dev-env 0.20.0 and release-mgmt 2.30.0; this section assumes
   their behavior.
2. **Gitea has the base.** The run clones the Gitea repo, not the host tree.
   `git fetch origin` and confirm `origin/main` equals local `main` (and, for
   a phase, `origin/phase-<slug>` equals the phase branch). Stage 1 found
   Gitea 41 commits behind before the first push; a run then works on stale
   code. Push first.
3. **A container baseline exists** for the base commit, so a failure in the
   run can be told apart from a pre-existing Linux failure:
   `mkdir -p $HOME/dde-runs/<ID>/baseline`, then
   `docker-dev run-session dougtech/issue-mgmt --session-type exec --base <base> --cmd "make test" --budget 15m --out $HOME/dde-runs/<ID>/baseline`
   (`run-session` refuses an `--out` that does not exist yet, DDE-117).
   The expected result
   on a healthy main is all tests OK with **exactly one skip**
   (`test_store_backed_issue_checks_pass`; see Known gaps). Anything else is
   filed as its own issue before dispatching against it.

### The single-issue flow

Branches: the run's `--base` is `main`, its branch is
`agent/issue-NNN-<slug>`, its PR targets `main`. No host worktree is needed
for the run itself.

1. **Claim** on the host:
   `issue transition <ID> --claim "claude-code-$PPID.<ID>" --lease-ttl 14400 --json`,
   and record `claim_generation`. The TTL covers the budget plus review.
2. **Render and read the prompt:**
   `dispatch-issues expand <ID> --base <base> --out $HOME/dde-runs/<ID>`.
   The repo comes from this tree's `origin`, the PR title defaults to
   `<ID>: <title>`, and the branch is derived from the title (capped at 50
   characters). The test command and its expected result come from the
   `dispatch:` block in `.publish.yaml`. Always pass `--out`: the default is
   inside the repo. Read `PROMPT.md`.
3. **Append the project addendum** (below) to `$HOME/dde-runs/<ID>/PROMPT.md`.
   The rendered prompt already covers Session Start framing, the test step,
   the report, and the harness boundary; the addendum adds what is specific
   to issue-mgmt.
4. **Precheck:** `dispatch-issues precheck --manifest $HOME/dde-runs/<ID>/manifest.yaml`.
5. **Launch** as a background command:
   `dispatch-issues run <ID> --base <base> --prompt $HOME/dde-runs/<ID>/PROMPT.md --out $HOME/dde-runs/<ID> --execute`.
   It exits 1 only on a failed run.
6. **Review:**
   `land-issues review <PR> --test-cmd "make test"`.
   It runs the tests on the host, which is the macOS re-run the Linux
   container cannot give, at the PR's head -- not merged onto members that
   landed after its base was cut (see "Extending to a phase"). Its
   "branch protection: (none)" line is wrong for a branch covered only by
   the `phase-*` glob rule (RM-176); the rule still applies. Read the diff and the PR description (the agent's
   `pr-body.md`). Re-run any acceptance check
   `make test` does not cover. Transcribe anything worth keeping into the
   issue with `issue note`. Cost and turns are in the out dir's
   `metadata-runtime.yaml` and `batch-results.json`.
7. **Decide.** Red or wrong: do not land (see "Who lands what"). Read the
   PR description's "Needs a decision" line as part of the decision: a
   choice listed there that breaks a stated rule makes the result wrong,
   however green the tests are. Green: go
   on. For a phase member this needs no operator; for a PR into `main` the
   main-landing gate applies.
8. **Land and complete through the PR:**
   `land-issues land <PR> --approve --method merge --issue-map <PR>=<ID>@<N> --summary "<ID>=<summary>" --strict-outcomes`,
   where `<N>` is the generation from step 1 and the summary is the host's
   one line from its review. Gitea's `merge` method gives the same history
   as a local `--no-ff` merge; the completion is fenced by `<N>`. `land`
   runs no tests of its own here, and its plan line prints
   `tests_passed=False` for that reason (RM-177); step 6's result stands.
9. **Check the outcome.** Exit 0: merged and completed. Exit 4
   (`stale-generation`): merged, but the claim moved or lapsed, so nothing
   was written to the issue; re-claim and complete with the command
   `land-issues` printed. Exit 3 or 5: merged, completion not done; read the
   report and complete by hand
   (`issue transition <ID> done --claim-generation <N> --reason "<summary>"`).

Why land through the PR rather than with a local `git merge`: the PR then
closes as merged with its merge commit recorded, the host's approval of the
agent's work is recorded on it, and review, tests, and the decision sit in
one place. A local merge pushed to `main` succeeds anyway (`dougtech` is
push-whitelisted), but Gitea does not detect it (`autodetect_manual_merge`
is off), so the PR stays open and has to be closed by hand with a comment.
Stage 1 landed by hand for visibility; that was a pilot choice, not the
pattern.

Why complete through `land-issues` with `@N`: the merge and the completion
happen in one step, and the completion is still fenced by the host's claim,
so a claim lost mid-review cannot be completed over. Without `@N`,
`land-issues` sees the host's live claim and writes nothing; without
`--summary`, the summary is the generic `<PR title> (PR #N, merged <sha>)`.

### Prompt addendum (append to the rendered PROMPT.md)

```text
## Project notes for this run (issue-mgmt)

Do not act on docs/plan.md's Priority Queue or ask for confirmations
CLAUDE.md describes: the host session reviews your PR. The issue store is
unreachable from here by design.

You must NOT:
- edit CHANGELOG.md, docs/releases.md, docs/plan.md, or VERSION strings, or
  run any `make` release, `stamp`, or `dist` target;
- push to, rebase, or merge any branch;
- regenerate docs/cli-surface.json unless the issue changes the CLI
  surface, and then only after `make surface-lint` passes.

For any probe of a mutating `issue` verb, use `./scripts/issue` against a
throwaway store: `export ISSUE_STORE_ROOT="$(mktemp -d)"` first. This
container has no global git identity; any test or step that commits in a
repo other than your clone must pin one.

The one expected skip is test_store_backed_issue_checks_pass, which needs
the issue store.

End every commit subject with the issue id in parentheses, as this repo's
convention requires: `fix: short description (<ID>)`.

In `## Verification`, also give each acceptance criterion, the exact
command you ran for it, and its result. In `## Findings`, after any
deliverable the issue asks for, add two lines:
- Not run here: anything needing bash 3.2 / BSD tools, coverage, or docker.
- Needs a decision: anything you could not finish or had to guess.

If the simplest fix would break a stated rule, do not commit it: describe
both options under Needs a decision and stop. Rules that apply to every
change here: output is a function of the argv given to `main()` alone --
never read `sys.argv`, the environment, or the terminal to decide it
(`surface.explicit-output-mode`); stdlib only; bash 3.2 compatible.
```

### Extending to a phase

The same flow, per member, landed into the phase branch with no operator
interaction (see "Who lands what"). IM-351 stage 2 ran it with two
file-disjoint members; the overlap-resolution step below has not run yet.

- **Branch layout.** Create and publish the phase branch
  (`git worktree add .worktrees/phase-<slug> -b phase-<slug>`, then
  `git -C .worktrees/phase-<slug> push origin phase-<slug>`). Each member
  dispatches with `--base phase-<slug>`, so its PR targets the phase branch.
  The `phase-*` rule covers the new branch at once: no direct pushes except
  `dougtech`'s, and PRs need an approval. Push the phase branch before the
  first dispatch, and after any host commit on it, so every run clones the
  current head.
- **Concurrency is one run per member.** One `dispatch-issues run` per
  member, each a separate background command with its own `--out`.
  docker-dev gives every run a unique id, container, and volume, and its
  reaper never touches a live run. Two concurrent runs fit a 2-CPU, 7.7 GiB
  docker VM without trouble (stage 2). Unproven: more than two, a shared
  image built on a cache miss, and account rate limits on the shared OAuth
  token. A multi-id `dispatch-issues run` is one run and one PR, not a
  way to run members in parallel.
- **Members land one at a time, as they finish.** Review, land, complete;
  then the next. Overlapping files (spec.md, skills, the cheat sheet,
  `docs/cli-surface.json`) conflict on later members: merge the phase branch
  into the agent branch on the host, regenerate `docs/cli-surface.json`
  there (never hand-merge it), re-run `make test`, push the agent branch,
  and land the PR. (Untested. Stage 2's members did not overlap. Stage 3's
  edited the same function a few lines apart, and git merged them cleanly,
  so working on the same code does not predict a conflict. The path's test
  is release-mgmt RM-182, a fixture repo with scripted members certain to
  conflict, which also defines a repo-declared regenerate step for files
  like `docs/cli-surface.json`.)
- **Test the combined branch.** Each review tests its PR alone, so two
  members that pass separately can still break together. After the last
  member lands, pull the phase branch and run `make test`,
  `make surface-check`, and `make invocation-lint` on it.
- **Add the CHANGELOG entries on the phase branch.** The sandbox may not
  edit `CHANGELOG.md`, so the host writes one `[Unreleased]` entry per
  landed member, runs `validate-changelog CHANGELOG.md`, commits, and pushes.
- **The phase reaches `main` by a local merge.** When every member is landed
  or held, the host runs the phase's pre-merge checks on the phase branch
  and, through the main-landing gate, merges it into `main`
  with `git merge --no-ff` and pushes (see "Who lands what"). Members still
  held stay open with their claims; the operator decides whether the phase
  merges without them.
- **The phase report** goes to the operator at the end, not per member:
  what landed, what was held and why, the host test results, and the
  audit notes.

### Known gaps

- **No store inside.** The prompt carries the issue text; the sandbox cannot
  `issue note`. Its report arrives in the PR description (its `pr-body.md`),
  and the host transcribes what is worth keeping.
- **Linux, not macOS.** The container is Debian with bash 5 and GNU
  coreutils. A green `make test` inside does not prove bash 3.2 or BSD-tool
  compatibility; `land-issues review --test-cmd "make test"` on the host is
  the check that does. No Linux-vs-macOS failure has surfaced yet.
- **The store-backed surface lint never runs in a sandbox.**
  `test_store_backed_issue_checks_pass` skips there (no store resolves), so
  waiver owners and exemption decisions are checked only by the host run.
- **No global git identity in the container.** Tests that commit in a
  temporary repo must pin one (IM-352 fixed the instance stage 0 found).
- **Host-only checks.** `coverage-model` is not in the image (DDE-078);
  docker-gated verification scripts SKIP. Run these on the host.
- **Leases.** `--budget` bounds the run, not the review. Claim with a TTL
  covering both, or renew between results.
- **Host-only steps are fenced by the prompt, not by plan.md.** The
  rendered prompt's Session Start section tells the agent to read CLAUDE.md
  and that its lifecycle, plan, worktree, merge, and release steps are the
  host's; the addendum adds the issue-mgmt specifics. A guard inside
  plan.md (tried in stage 1, keyed on `DDE_SESSION_TYPE`) was never read
  and is not relied on.

### Raw `docker-dev run-session` (fallback)

Stage 1's run A skipped `dispatch-issues`: it pushed a seeded base branch
(`main` plus a commit putting the issue text into docs/plan.md's Active
block), ran `docker-dev run-session --session-type dev --base <seeded> --branch issue-NNN-<slug> --issue <ID> --prompt <file> --out <dir>`,
and the seed commit had to be reverted before landing. Its result matched
run B's -- same approach, same files, cosmetic differences -- at more turns
spent orienting. One run each cannot separate the briefing method from
run-to-run variance, but nothing argues for the extra steps. Use it only
when `dispatch-issues` is unavailable; then the addendum plus the Summary
and acceptance criteria, pasted verbatim, are the prompt.

### Instructions for the top-level agent (paste into the ONE host session)

```text
Run <ID> (or every fitting member of phase <PHASE-ID>) as DDE sandboxed
runs per docs/usage-patterns.md Pattern 3. You own every claim, note,
review, landing, and completion; the sandboxes only implement.

Do not stop to ask me for anything except: a preflight failure, a scope
question (an issue whose Summary is not enough), and landing on main
(the main-landing gate -- until DOUG-105 ships, ask me directly).

1. Preflight per "Preflight". Report the baseline result only if it is not
   the expected one.
2. Check fit ("Which issues fit") and that each Summary carries all scope.
   For a phase: `issue ready --parent <PHASE-ID>`, choose the members that
   fit, note the file overlaps from the phase parent's Summary, and create
   and push phase-<slug>.
3. For each issue: steps 1-5 of "The single-issue flow" (base main, or
   phase-<slug> for a phase). Launch phase members concurrently. On a claim
   exit 4, skip it and note who holds it.
4. As each run finishes: steps 6-9 (review, decide, land, complete). For a
   phase member, land into phase-<slug> without asking me, one at a time,
   resolving overlaps per "Extending to a phase". A red or wrong result is
   re-dispatched once if the failure was transient, otherwise held with its
   claim kept and reported to me; with my approval, fold the finding into
   the Summary and re-dispatch on a new --branch. A "Needs a decision" item
   that breaks a stated rule counts as wrong.
5. Single issue: its PR into main lands through the main-landing gate.
   Phase: when every member is landed or held, test the combined phase
   branch, add the CHANGELOG entries there, run the phase's pre-merge
   checks, then merge phase-<slug> into main locally with --no-ff and push,
   through the gate.
6. Report: what landed, what was held and why, host test results, cost per
   run, and every place this doc was wrong or missing (also recorded as
   `issue note` on the tracking issue while it happens).
```
