# Changelog

## [Unreleased]

## [v3.12.1] - 2026-12-31

### Changed
- `docs/usage-patterns.md` Pattern 3 runs a phase with release-mgmt's
  `phase-runner` (v2.31.0+): `phase-runner dispatch` claims, runs, and tests
  every ready member, the host decides each PR, and `phase-runner land`
  lands the approved ones into the phase branch. The doc now covers only the
  decisions and checks the tools leave to the host and operator. Dispatch
  settings move from `.publish.yaml` to a new `.dispatch.yaml`, which also
  declares how a conflicting `docs/cli-surface.json` is regenerated, and
  the sandbox prompt addendum moves to `.dispatch/prompt-addendum.md`
  (IM-357)

### Fixed
- `make test` passes in release-mgmt's reduced host-test environment
  (`land-issues`, which points `ISSUE_STORE_ROOT` at an empty directory):
  the one test that read the live issue store is gone, so the suite no
  longer depends on what any store holds. Its checks (waiver owners still
  open, exemption decisions present) run in `make surface-lint`, which the
  release ceremony now runs on every release rather than only when the CLI
  surface changed. The sandbox test baseline is now no skips (IM-363)
- The `--help` examples of `issue admin reindex`, `reap`, `migrate`, and
  `snapshot` use neutral placeholders (`/path/to/store`, `/path/to/repo`,
  `path/to/.issues/`) instead of one workspace's directory layout, which had
  already gone stale once. The live-corpus check in
  `tests/verification/validate-issue.sh` defaults to `~/projects` and
  follows it when it is a symlink, so it validates the corpus again instead
  of finding no files (IM-367)

## [v3.12.0] - 2026-12-08

### Added
- `docs/usage-patterns.md` Pattern 3 (provisional): one host session
  orchestrating docker-dev-env sandboxed sessions, one container per member.
  The host keeps every claim, review, merge, and completion; each sandbox
  implements one member from an inlined prompt and delivers a Gitea PR into
  the phase branch. Covers which members fit, the branch layout, the known
  gaps (no store inside, Linux not macOS, host-only checks), a paste-ready
  orchestrator block, and the per-run prompt template. `docs/plan.md`
  Session Start gains the "start next in sandboxes" phrasing (IM-350)
- Pattern 3 is now supported, revised from a two-stage pilot. The host
  briefs each run with release-mgmt's `dispatch-issues` (its test command
  declared in `.publish.yaml`'s `dispatch:` block) and lands each PR with
  `land-issues`, which also completes the issue as a write fenced by the
  host's claim. Phase members land without the operator; anything reaching
  `main` passes the operator's main-landing gate. The doc adds a preflight
  with a container baseline, a "who lands what" table, a prompt addendum,
  the combined-branch test, and the known gaps (IM-351). A third stage
  added the steps for sending a held member back, a fit check requiring
  acceptance criteria and an outcome-stated Summary, and an addendum line
  stating the project's design rules with an instruction to stop at a rule
  conflict (IM-358)
- `issue <ID>` (a bare issue id as the first word) runs `issue show <ID>`.
  Any flags after the id pass through to `show`, and the id is matched
  case-insensitively; no verb name has the shape of an id, so every verb
  behaves as before (IM-225)
- `issue show` prints a derived Children block after the issue body: every
  issue carrying a `parent-child` edge to the shown issue (id, status,
  title), across every prefix, omitted when empty. Whole-issue `--json`
  always carries a `children` list; `--section`, `--frontmatter`, and
  `--no-body` carry neither block nor key (IM-348)
- `--references [KIND:]ID[,...]` on `issue list`, `issue search`, and
  `issue ready` finds issues carrying an edge to the named issues, for any
  edge kind or one named kind, so a `related`, `blocks`, or
  `discovered-from` edge is now visible from its target. Rows name the
  matching kind, and `--json` rows carry a `references` list when the flag
  is given. `issue show` gains a matching Referenced by block and a
  `referenced_by` JSON key. `--parent` output is unchanged and runs through
  the same matcher as the new views (IM-354)
- The surface lint checks what each flag does, not only what it is
  called. Every concept in `docs/cli-vocabulary.json` (schema 2) declares
  an operation, target, source, and grammar, drawn from closed vocabularies,
  plus its nearest existing concept and why it differs. Three new checks
  enforce the new `surface.semantic-uniformity` clause:
  `semantic-declarations` (a missing declaration fails and cannot be
  waived), `semantic-uniformity` (one operation registered under two
  grammars or two spellings fails unless a requirement licenses the
  split), and `verb-parity` (an operation `issue edit` offers that
  `issue create` lacks fails unless an exemption records why; the two
  verbs are declared siblings). The backfill's 17 findings are waived to
  IM-342 and IM-362, and `make surface-check` is green (IM-341)
- `/issue-complete`, `/issue-cancel`, `/issue-block`, and `/issue-edit`
  take `--actor`, as `/issue-start` already did. All five skills resolve the
  actor the same way: `--actor`, then `ISSUE_ACTOR`, then
  `claude-code-<ppid>`. Subagents of one Claude Code session share its
  process, so the orchestrator can now give each subagent its own claim
  identity, and siblings are fenced from each other (exit 4 on a held
  claim) like separate sessions (IM-346)

### Changed
- `issue dep` explains its grammar when given a common wrong shape. A
  guessed flag (`--add`, `--remove`, `--rm`, `--list`, `--to`, `--target`)
  or the issue ID placed before the subcommand now exits 2 with
  `reason=dep-wrong-shape` and names the positional form
  (`issue dep add ID KIND:TARGET`); any other bad argument still reports
  `reason=bad-arguments` (IM-224)
- `issue dep add ID KIND TARGET`, with a space where the colon belongs,
  now exits 2 with `reason=dep-wrong-shape` and shows the corrected
  `KIND:TARGET` form instead of `unrecognized arguments` (IM-356)
- The escaping-header refusal on `issue create` and `issue edit` names the
  sibling-section remedy first, in each verb's own flags (`--set-section-file
  NAME=PATH` on create, `--add-section NAME --body-file PATH` on edit), then
  the demote-to-`###` remedy. The reason, exit code, and `--json` shape are
  unchanged (IM-344)
- The skills' session state moved from
  `<worktree>/.claude/issue-mgmt-sessions/<ppid>.json` to
  `.git/issue-mgmt-sessions/<actor>.json` in the git common dir. A claim
  recorded from one worktree now supplies `--claim-generation` to a
  completion run from any other worktree of the same repo (IM-346)
- `docs/usage-patterns.md` Pattern 2 (one session orchestrating subagents)
  is supported, no longer provisional. The orchestrator names a
  per-subagent actor in each brief, claims and completes under it with
  `/issue-start --actor` and `/issue-complete --actor`, and renews a
  member's lease each time it checks on that member (IM-346)
- `docs/requirements.md` is pruned to a per-capability intent doc: each
  requirement is a short present-tense promise with no flag spellings,
  module names, or rationale. Every requirement key is kept. The detail
  the bullets used to carry moves to a new `docs/spec.md` section,
  "Requirement detail and rationale" (IM-336)

### Fixed
- `tests/test_surface_ambient_fields.py` no longer depends on the host's
  Homebrew. Its `admin install-skills` recipe failed on a machine without
  `brew` (first seen in a docker-dev-env container), and on a machine with
  issue-mgmt installed it measured the installed release's skills instead
  of the branch's. The fixture now puts a stub `brew` first on `PATH` whose
  prefix serves the tree's own `share/issue-mgmt/`, and a new test pins that
  the recipe succeeds against exactly those skills (IM-353)
- `tests/test_json_field_parity.py` passes on a machine with no global git
  identity (first seen in a docker-dev-env container). Its fixture set an
  identity only on the project repo, so the store's own commits behind
  `issue create` failed silently and three tests saw no rows. The fixture
  now pins `GIT_AUTHOR_*` / `GIT_COMMITTER_*` for every subprocess, which
  covers the store too, and its setup commands fail loudly instead of
  surfacing as a confusing downstream assertion (IM-352)

### Upgrade notes
- Run `issue admin install-skills` after upgrading. State files written by
  the earlier skills are not migrated. A claim made before the upgrade
  completes without the `--claim-generation` guard, with the skills' usual
  one-line note (IM-346)

## [v3.11.0] - 2026-12-03

### Added
- `docs/usage-patterns.md` (provisional): the two ways to run a phase's
  members in parallel -- one Claude Code session per member, or one session
  orchestrating subagents -- with when to use each, what the store guarantees,
  the known gaps, and a paste-ready instruction block for the top-level agent
  in each pattern. The subagent pattern keeps every claim, renewal, and
  completion in the orchestrating session until subagents get their own claim
  identity (IM-346) (IM-347)
- Added a guard against joining a closed phase. `issue dep add` and
  `issue edit --add-dep` now refuse a `parent-child` edge whose target is a
  done or cancelled issue of type `phase`. They exit 1 with
  `reason=closed-phase` and name the phase and its status. A child that is
  itself closed is still allowed, and so is an edge that already exists
  (IM-338)
- Added a guard against closing a phase with active members.
  `issue complete`, `issue cancel` and `issue transition <id> done|cancelled`
  on an issue of type `phase` now refuse while any issue, in any prefix,
  still carries an open, in-progress or blocked `parent-child` edge to it.
  They exit 1 with `reason=open-children` and list those members as
  `children=ID:status,...`. The new `--allow-open-children` flag closes the
  phase anyway and records the members it left open in Implementation Notes
  (IM-338)
- `issue admin validate` now flags any pair of issues that carry
  `parent-child` edges to each other (`mutual-parent-child`), and an issue that names
  itself as its own parent (IM-335)

### Changed
- The direction of a `parent-child` edge is now a stated rule in
  `issue dep --help`, `issue edit --help`, the `/issue-dep` skill and the
  cheat sheet. The child carries the edge and its target is the parent
  (`issue dep add CHILD parent-child:PARENT`), never the reverse (IM-335)

### Fixed
- `--parent` on `issue list`, `issue search` and `issue ready` no longer
  silently under-reports when a named parent itself carries `parent-child`
  edges, the reversed form. It still lists only the issues carrying an edge
  to the parent. It now also prints a stderr notice naming the reversed
  targets, with the `issue dep remove ... && issue dep add ...` command that
  fixes each one. The `--json` output and exit codes are unchanged (IM-337)

## [v3.10.0] - 2026-12-03

### Added
- New issue type `phase`, for the parent record of a phase planned in the
  issue graph (a delivery container: members gated by `blocks` edges, one
  branch, merged and released as a unit). Accepted by `issue create`,
  `issue edit --set type=`, and `issue admin validate`; filterable with
  `--type phase` on `issue list` / `issue search`, and reported as
  `"type": "phase"` in `issue ready --json`. The allowed-types list now
  lives in one place, so create and validate can no longer disagree
  (IM-331)
- `--parent ID[,ID...]` on `issue list`, `issue search`, and `issue ready`:
  restrict the result to issues carrying a parent-child edge to one of the
  named issues -- the whole-phase view. `issue list --parent <phase>` shows
  every member with its status, including members the parent does not
  block; `issue ready --parent <phase>` is the claimable work in one phase.
  Cross-prefix children and multi-parent issues are matched. A malformed id,
  an id the store does not hold, or an empty list is exit 2
  (`reason=bad-parent-id` / `unknown-parent` / `empty-parent-scope`)
  (IM-329)

### Fixed
- `issue complete`, `issue cancel`, and `issue transition <id> done|cancelled`
  now release any claim in the same commit as the status change: `claim:` and
  `lease_until` are cleared, `claim_generation` is preserved, and
  `claim: released on <state>` is recorded in Implementation Notes. A closed
  issue no longer shows a holder, and an `issue transition --release` is no
  longer needed after closing it. `--json` reports the release under
  `changes.claim_released` (`null` when there was no claim) (IM-312)

## [v3.9.0] - 2026-12-03

### Added
- `issue ready --json` rows now carry `priority`, `type`, and `created` --
  the keys the documented ready order ranks by -- so an agent can choose
  among ready work in one call. `priority` and `type` use the same names
  and values as the `issue list` row; a field absent from the issue's
  frontmatter renders as `""`. `--json` field selection accepts all three
  (e.g. `issue ready --json id,title,priority,type`, which previously
  exited 2 `bad-json-field`). Additive: existing keys and their order are
  unchanged (IM-319)
- `issue create --set-section-file NAME=PATH` (repeatable; `-` = stdin, at
  most once per call) seeds a section's body from a file, the file sibling
  of `--set-section NAME=TEXT` -- so multi-line, quote- and
  apostrophe-bearing prose can be filed in one `issue create` call without
  shell quoting and without dropping the template's sections. Seeds from
  both flags apply in argv order, share the escaping-header guard, and
  need the `body.sections` capability; `--set-section-file` is mutually
  exclusive with `--from-file`. `issue edit --add-section NAME
  --body-file PATH` does the same for a section added after creation.
  `issue create --help` and the `/issue-create` skill now state that
  `--from-file` replaces the whole body, so no template section is present
  unless the file carries it (IM-316)

### Fixed
- `issue note` no longer fails with `section not found` on an issue whose
  body lacks `## Implementation Notes` (e.g. one created with
  `issue create --from-file`): it creates the section at the end of the
  body and appends the note, the same way every transition writes its
  audit line. A note aimed at any other missing `--section` still exits 1,
  and the error now carries
  `recovery="issue edit <id> --add-section <NAME> --at-end"`. Under
  `--json`, the notes-section entry in `changes.section_actions` gains
  `created: true|false` (IM-278)
- `issue create --set-section` now declares the `body.sections` capability
  it relies on: on a backend that declares `body.sections` unsupported it
  refuses before any write (exit 1, `reason=capability-unsupported
  capability=body.sections`) instead of running Markdown section logic
  against a body format it does not understand. Plain create and
  `--from-file` still need no named capability. `issue create --json` now
  carries the `advisory` key beside `store`, like every other verb able to
  need a named capability (`[]` on the local store). No change on the local
  store, which enforces every capability (IM-317)

## [v3.8.0] - 2026-12-02

### Added
- Capability tiers: every backend declares a strength (`enforced`,
  `advisory`, `unsupported`) for each named capability (`write.conditional`,
  `claim.lease`, `deps.blocks`, `deps.parent-child`, `deps.related`,
  `deps.discovered-from`, `state.blocked`, `history.log`, `history.at`,
  `history.search`, `body.sections`), from one table in `lib/backend.py`.
  A verb needing an unsupported capability exits 1 with
  `reason=capability-unsupported` naming capability and backend; a verb
  running on an advisory one succeeds and lists it in a new, always-present
  `advisory` `--json` field (`[]` on the local store). New read verb
  `issue capabilities` lists the strengths this repo's backend declares.
  The local store declares every capability enforced, so local behavior
  is unchanged. P2 is reworded to the amended DOUG-035 text in the store
  templates. Re-run `issue admin install-skills` after upgrading (the
  cheat sheet changed) (IM-304)
- Per-repo backend descriptor `.issues/.backend`: one line,
  `<backend>:<locator>`, where `fs:<path>` names the local store. Store
  resolution is now `--store` -> `ISSUE_STORE_ROOT` -> `.backend` ->
  `.migrated-to-store` (read as `fs:<payload>`) -> legacy. An empty or
  malformed descriptor is refused as `reason=corrupt-backend-descriptor`,
  and any scheme other than `fs` as `reason=unknown-backend` naming it
  (exit 1, branchable payload); neither falls through to the sentinel.
  Projects carrying only the sentinel resolve exactly as before.
  `admin snapshot` and `admin init-project` read the descriptor too
  (IM-303)

### Changed
- **Declared removal (`surface.stability`):** `--json` output no longer
  carries a `file` field on any verb (`create`, `edit`, `note`, `dep`,
  `transition` and its convenience verbs, `show`, `list`, `search`,
  `index`, `history show`, `history at`, `history activity`), and `file`
  is no longer a `--json <fields>` choice (asking for it is exit 2). A
  local file path is something a remote backend cannot supply. Every
  verb that returns a record now carries `store` instead -- added on
  `edit`, `note`, `dep`, `transition` (state and lease ops), `list`,
  `search`, and `ready` rows -- and in legacy mode `store` is the
  `.issues/` directory rather than null. The issue is
  `<store>/<PREFIX>/<id>.md` in store mode and `<store>/<id>.md` in
  legacy mode. Not-found error payloads name `store` instead of `file`.
  Plain `issue create` output is now `Created: <id>`. Ships as MINOR
  under the no-external-consumers override; re-run
  `issue admin install-skills` after upgrading, since the `issue-show`,
  `issue-history`, `issue-show-at` and `issue-create` skills changed
  (IM-305)
- Internal: every verb outside the local-only admin set now reaches
  issue storage through one backend interface (`lib/backend.py`), with
  the local store (`lib/backend_local.py`) as its only implementation.
  The lock, snapshot, verify, atomic write, reindex, and commit sequence
  each mutating verb carried by hand lives once in the local backend's
  `update` and `create`; the state machine, lease, edit, and reap logic
  are pure transforms handed to it. No surface change. Four behaviors
  differ, each only off the normal path: under
  `ISSUE_MGMT_NO_AUTOCOMMIT`, `edit` / `note` / `dep` no longer let
  their reindex open a commit of its own and `dep` keeps its cycle
  guard; `--no-reindex` commits the issue file alone instead of also
  naming the INDEX files; a refused `create` no longer leaves an empty
  prefix directory; and a zero-padding collision reported by
  `history show` / `history at` names the store path as given rather
  than with symlinks resolved. `tests/test_backend_seam.py` fails the suite
  if a handler reaches around the interface (IM-302)
- Internal: store access consolidated ahead of the backend interface --
  one project-anchor finder (`storeresolve.find_project_anchor`), one
  whole-store enumerator (`lib/storescan.py`), and one reaper shared by
  `issue admin reap` and the `start` / `ready` auto-reap; the cycle guard
  builds paths through `idresolve`. No surface or behavior change (IM-301).

### Fixed
- `issue admin migrate` treats a project routed by `.issues/.backend`
  as already migrated: nothing is copied, no store commit is made, and no
  sentinel is written. An empty, malformed, or unknown-backend descriptor
  is refused with the same branchable payload store resolution emits,
  never read as unmigrated. The already-migrated `--json` payload adds
  `routed_by`, `routing_path`, and `routing_content` (IM-309)
- The `blocks` cycle guard now canonicalizes the ids it walks. A
  hand-edited non-canonical target (`IM-7` for `IM-007.md`) was treated
  as an unresolved node, so a cycle through it was not refused. A target
  that is not an id is still skipped; two files zero-padding the same
  number on the walk now fail with the store-integrity error (IM-307)
- Every whole-store read now agrees on which files are issues:
  `<PREFIX>/<PREFIX>-<digits>.md` in a store, any id-named file in a
  legacy `.issues/` directory. `search` / `list` / `index` and the INDEX
  regenerator no longer pick up stray markdown or an id filed under
  another prefix's directory, and `ready` no longer reads id-named files
  in non-prefix directories (IM-308)
- `issue dep list --store ROOT` now reads ROOT. It ignored the flag and
  resolved the store from `ISSUE_STORE_ROOT` and the sentinel only, so it
  could list another store's edges for the same id; `--store` now
  outranks `ISSUE_STORE_ROOT`, as it already did on `dep add` and
  `dep remove` (IM-300)
- `issue create` no longer loses issues under concurrency. It picked the
  next id before taking any lock and wrote the file with a plain
  overwrite, so concurrent creates in one prefix could share an id and
  the later write silently replaced the earlier file (16 concurrent
  creates against one prefix left 2 files on disk). Id allocation, the
  write, the reindex, and the `create <id>` commit now run under one
  per-prefix create lock, and the file is written with an atomic
  exclusive-create that refuses to replace an existing file. Contention
  past `--lock-timeout` surfaces the existing `concurrent-edit` contract
  (exit 3, retry once). Proven by
  `tests/verification/im-299-create-id-race.sh`. (IM-299)
- The `--json` `store` field now has one form on every verb: the store
  root as given, with `~` expanded and made absolute but symlinks not
  followed -- the same rule the `.migrated-to-store` sentinel uses.
  Behind a symlinked store root the four `history` verbs reported the
  symlink-resolved path while the rest reported the path as typed, so a
  relative `--store` came back verbatim from some verbs and absolute from
  others. `admin reindex`, `admin snapshot`, `admin init-store`,
  `admin init-project`, `admin reap`, the `store=` field of error
  payloads, and the `issue index` board header follow the same rule
  (IM-310)

## [v3.7.0] - 2026-11-22

### Added
- `--dry-run` on the three multi-file admin verbs that lacked it --
  `admin reindex` (including `--all`), `admin snapshot`, and
  `admin install-skills`. Each preview emits the shape the real run
  would emit and writes nothing: no file write, no commit, no index
  regeneration, and no lock (a preview contends with nobody). The
  snapshot preview names exactly the pending paths the real run would
  commit; the install-skills preview distinguishes new installs from
  overwrites. Under `--json` every run of the three verbs now carries an
  unconditional `dry_run` boolean (matching `admin init-store` /
  `admin reap`), and install-skills entries carry a per-entry `existed`
  boolean on real runs too -- backward-compatible additions to the
  documented shapes. Byte-identity proven per verb by
  `tests/verification/im-259-admin-dry-run.sh`. (IM-259)
- New failure-matrix no-traceback gate
  (`tests/verification/im-282-no-traceback.sh`): every verb on the
  surface -- the list derived from `docs/cli-surface.json`, never a hand
  list -- is driven through generic failure inductions (unknown flag,
  exhausted stdin, unresolvable id, unresolvable store) plus targeted
  malformed-operand inductions, asserting no Python traceback reaches
  stderr. First full run: 125/125 clean, so `surface.no-traceback` now
  has a measured clean baseline and the gate is named as its
  `enforced_by` authority. Dev-tree only; nothing ships in the tarball.
  (IM-282)
- `surface-lint --check-issues` resolves `unenforced`-table owners
  against the store the same way it resolves waiver owners: an entry
  whose only ownership is `issues` fails per named issue that is done,
  cancelled, or missing (`unowned-unenforced` finding, unwaivable);
  an entry naming an `enforced_by` authority needs no open issue.
  Closes the asymmetry that let two stale entries survive the v3.4.1
  release (the IM-275 / IM-261 declaration-drift class). (IM-282)

### Changed
- Every verb on the surface -- all 28 -- now carries the branchable
  structured-errors payload on every failure path: a stable `key=value`
  stderr line naming the condition (`error=`, `reason=`, and the
  recovery fields), and the same condition as a one-line JSON object on
  stderr under `--json`, extending the loser-side `concurrency.exit-17`
  design to argument and precondition failures surface-wide. No exit
  code moved and the old prose rides in `detail=`, so existing greps and
  the documented exit-2 diagnostic substrings keep matching; `--json`
  stdout stays one clean document. argparse's own refusals
  (`unrecognized arguments`, bad flag values, missing operands) are in
  scope: a converted verb's parser exits through the payload too, via a
  per-verb override plus a dispatcher-level hook for the top-level
  parser that keys on the verb's own conversion declaration. New
  `errors.NotFoundError` (exit 1, `error=not-found`) is the shared
  point-read and per-record miss condition, distinct from the exit-7
  claim-path class. Zero-result exits on the enumeration reads are
  results, not failures, and deliberately carry no payload. The
  manifest's `structured_errors` unconverted set is EMPTY, the ratchet
  (manifest-to-clause equality, derived from the requirement sentence)
  is green, and `surface.structured-errors` flips to `[implemented]`.
  Payload shapes asserted per verb by `# COVERS:
  surface.structured-errors` checks across the verification suite.
  (IM-260)
- The five passthrough admin verbs (`admin init-store`, `init-project`,
  `migrate`, `selftest`, `install-skills`) are argparse-native: the
  hand-walked argv loops, `prefix_chars="\x00"` passthrough subparsers,
  and `SURFACE_PARSER` / `SURFACE_MANUAL_FLAGS` declarations are
  retired, and the extractor's special-case paths are deleted -- a
  passthrough subparser or a resurrected declaration now fails the
  manifest build. Flag sets, `--json` shapes, and exit codes are
  preserved; three text normalizations ship with the port (recorded on
  the issue): `--version` on `selftest` / `install-skills` prints the
  bare version like every other verb, unknown arguments refuse via
  argparse's `unrecognized arguments` wording, and a missing `--store` /
  `--project` reports through argparse's required-argument message --
  all at the same exit codes. (IM-272)
- `surface.stability`'s declaration half is enforced by the reviewed-diff
  discipline by owner decision: human review of each manifest diff IS
  the measurement (the IM-284 single-consumer ground), so no removal
  ledger is built and the `unenforced` entry names the manifest diff
  test plus the plan.md surface-governance convention as its authority.
  (IM-285)
- The surface section of `docs/requirements.md` carries no issue IDs or
  reword history: the decision narratives moved to `docs/spec.md` under
  "Surface-clause decision history", reached by `[-> IM-NNN]` backrefs,
  with every requirement key and `[implemented]`/`[planned]` marker
  unchanged. (IM-274)

## [v3.6.2] - 2026-11-22

### Added
- New operational-doc invocation lint (`scripts/invocation-lint`,
  `make invocation-lint`, riding `make test` via
  `tests/test_invocation_lint.py`): every prescribed `issue <verb> --flag`
  and `make <target>` invocation in `docs/plan.md` and `CLAUDE.md` must
  resolve against `docs/cli-surface.json` and the Makefile's target list,
  so a retired flag or target cannot survive in the docs a session acts
  on (the class behind the retired `--force` instruction and the v3.5.0
  ungated publish). Only inline code spans and fenced code-block lines
  are candidates; a line carrying a historical qualifier (`was`,
  `retired`, `removed`, ...) passes as narration; `docs/releases.md` and
  `CHANGELOG.md` are out of scope as history by construction. The
  sequence-level half of the class (a correct command in the wrong
  ceremony step) is recorded as not mechanically checkable from docs and
  tracked tool-side as RM-158. Dev-tree only; nothing ships in the
  tarball. (IM-283)

### Fixed
- `docs/plan.md`'s Task Completion Workflow step 3 prescribed
  `make publish` and `make distribute` -- targets retired many Makefile
  schemas ago -- and described a merge-publish-distribute ceremony that
  contradicted the authoritative CLAUDE.md release ceremony. Found by the
  new lint's adoption sweep; the step now points at the CLAUDE.md Release
  ceremony ending at `make release`. (IM-283)

## [v3.6.1] - 2026-11-19

### Fixed
- An empty (or whitespace-only) `.issues/.migrated-to-store` sentinel no
  longer silently resolves the store root to the current directory
  (`Path('')` is `Path('.')`, which exists, so the store-unresolvable
  guard passed and downstream failures -- unregistered repo, missing
  issue file -- misreported the condition). One rule now covers every
  sentinel reader -- the shared 4-step chain, `admin snapshot`'s walk-up,
  and `admin init-project`'s local read, the latter two of which used to
  SKIP the empty payload toward the config leg: a present-but-empty
  sentinel is corrupt routing state and fails loud with the branchable
  `error=precondition-failed reason=corrupt-sentinel` payload naming the
  sentinel path (exit 1, one-line JSON under `--json`). An earlier leg
  still short-circuits, which is what makes the recovery work:
  `issue admin init-project --store ROOT` resolves via the flag and
  REPAIRS the empty sentinel (an empty payload routes nowhere, so
  rewriting it is repair, not overwrite of a divergent route). The error
  is raised inside the shared resolver, below per-verb handling, and
  surfaces through a new dispatcher-level `ContractError` backstop in
  `scripts/issue` -- the structural guarantee that an uncaught contract
  error exits through a diagnostic rather than a traceback. New
  `tests/verification/im-294-empty-sentinel.sh` covers all five paths;
  unit coverage in `tests/test_storeresolve.py`. (IM-294,
  discovered-from IM-280)
- `tests/verification/im-164-fresh-install.sh` no longer leaves a `dev-*`
  VERSION stamp in the source tree: its `make dist` chains `stamp`, which
  off-tag rewrites the `VERSION` constant in six `lib/cli/*.py` files, so
  every full verification sweep on a machine with docker left six tracked
  files dirty and failed the `--version` assertions of the five scripts
  that run after it in one pass (`init-issue-project`, `issue-snapshot`,
  `migrate-to-store`, `new-issue-store-mode`, `validate-issue`). This was
  the stray dev stamp docs/plan.md carried as "origin never identified"
  since 2026-11-07, intermittent because the script SKIPs without the
  docker image. The script now snapshots the stamped files before `make
  dist` and restores the exact pre-run bytes from its EXIT trap (success,
  failure, or interrupt), via a new `snapshot_version_stamps` /
  `restore_version_stamps` pair in `tests/verification/lib.sh`, and
  `project-meta.sh` gains check 6: every executed stamp-chaining `make`
  invocation (`dist`, `stamp`, `all`, `release*`, `publish*`, or a bare
  `make`) in the suite must be snapshot/restore bracketed -- the same
  project-level invariant shape as IM-255's operator-store check, one
  axis over (source tree instead of store). The restore returns the tree
  to whatever state it was in, so real uncommitted work in `lib/` is
  preserved rather than checked out away. (IM-286; IM-290 cancelled into
  it as a duplicate)
- Store-root resolution is one shared chain. The 4-step precedence
  (`--store` -> `ISSUE_STORE_ROOT` -> sentinel -> legacy) is implemented
  once in the new `lib/storeresolve.py` and every verb resolves through
  it, collapsing the four surviving local copies (`create`, `ready`,
  `editcore`, plus `edit`/`note`/`dep`'s inline `--store` handling); the
  three config-file readers in `admin init-project` / `admin migrate` /
  `admin snapshot` collapse onto one shared reader, and each of those
  verbs documents at its resolver why it deviates (the first two run
  before the sentinel exists; `snapshot` is designed for cron). Every leg
  now applies `~` expansion uniformly (previously only `ready` and
  `migrate` did). The docs promised a 5-step chain (config file + prompt
  on every verb) that only those three admin verbs ever implemented;
  `requirements.md`, `spec.md`, and CLAUDE.md now state the 4-step chain
  with the three documented deviations, decided over adding a config leg
  everywhere because an ambient per-machine file redirecting every verb's
  writes is the failure class the store-safety convention guards against.
  The 2026-11-07 live-store corruption was re-investigated under the same
  issue: the recorded config-file fall-through mechanism cannot occur
  (`transition` never reads the config file); the real mechanism -- an
  inherited `ISSUE_STORE_ROOT` outranking a scratch-directory legacy
  fixture -- was reproduced in a controlled throwaway-store experiment
  and the plan.md convention narrative corrected. (IM-280)
- `issue admin init-project` no longer hangs forever on an exhausted stdin
  when `--prefix` is omitted: `derive_prefix`'s prompt loop spun on the
  empty read EOF returns every time, so a non-interactive caller blocked
  indefinitely with no diagnostic. Now exit 2 with the same branchable
  `error=usage-error reason=non-interactive-stdin` payload `issue create`
  emits, naming `--prefix` as the flag that supplies the value. The fix
  distinguishes an exhausted stream from a piped one -- a piped answer is
  still a real answer, so the piped store-root and prefix prompts keep
  working, and piped blank lines re-prompt until the pipe exhausts. Closes
  the third known `surface.non-interactive` violation (after the `create`
  traceback and the store-root EOF loop). (IM-279)
- The section-boundary parser is fence-aware: a `## ` line inside a fenced
  code block (``` or ~~~, length >= 3, up to 3 spaces of indentation, per
  CommonMark) is content, not a section boundary. Previously any `## ` line
  ended the section, so an `issue edit --append`, an `issue note`, or the
  automated status-transition audit line landed INSIDE a fenced markdown
  example mid-section instead of at the true section end (observed on
  MAD-129, 2026-07-08). The fix lives in the shared `find_section` /
  `list_section_names` scan, so every consumer -- `edit`'s section ops,
  `note`, `show --section`, `transition`'s note writer, the reaper's, and
  structural section ops -- is corrected at once. Consequently the IM-174
  escaping-header guard now PASSES a `#`/`## ` line inside a closed fence
  (it no longer fragments anything) and gains the counterpart refusal: a
  body that opens a code fence it never closes exits 2 naming the opener,
  since an unclosed fence would run to end of file and swallow every
  following section heading. (IM-139)
- `issue create --set-section NAME=TEXT` runs the IM-174 escaping-header
  guard (fence-aware, as above) on each seeded TEXT at parse time, before
  any store is resolved or any file created: an unfenced `#`/`## ` line or
  an unclosed fence exits 2 with the same diagnostic the `edit`-side body
  ops emit, instead of silently fragmenting the new issue. One shared guard
  (`frontmatter.check_body_nests`) now backs both verbs. `--from-file`
  stays verbatim and unguarded by design -- the caller owns the structure,
  exactly as `edit --replace-body-file` does. (IM-291)

## [v3.6.0] - 2026-11-14

### Added
- The surface lint reads positionals. The vocabulary registry gains a
  `positionals` table declaring every positional on the manifest -- either
  as a registered concept the verb names positionally or as a verb-local
  operand -- and a new `positional-vocabulary` check enforces completeness
  in both directions plus the one-shape-per-concept rule: a concept carried
  as a flag on one verb and a positional on another is a finding unless the
  row carries a `licensed_by` requirement key. The mapping is explicit by
  measurement: a dest-keyed check finds zero of the three live instances
  (`store-root` declares dest `store` against `admin init-store`'s
  positional `path`). Adopting the check moved the waiver baseline 0 -> 3,
  all owned by the issue owning the converge-or-license decision, and that
  decision (below) returned it to 0 in the same release; the `unenforced`
  entry recording the blind spot is removed.

### Changed
- `surface.verb-class-contract` licenses declared inapplicability for the
  per-class flag obligations, in the same form it already licensed the
  store column: a verb to which an obliged flag's concept does not apply
  (a `--no-reindex` on the index regenerator, a `--lock-timeout` on a verb
  that acquires no per-issue lock) satisfies the contract through a
  registry exemption stating why. Reworded on IM-292 rather than waived,
  per the IM-250 / IM-251 / IM-254 / IM-284 precedent -- the lint's green
  verdict had rested on five exemptions the clause's text did not license.
  The exemption channel also gains its discipline: an exemption is a
  permanent licensed declaration, distinct from a waiver's tracked gap,
  and each must name the decision issue that vetted it (`decided_by`,
  refused by the registry validator when absent). `--check-issues` now
  verifies that issue exists in the store -- any status, because the field
  is provenance rather than ownership -- so a future real gap can no
  longer be absorbed as a sixth exemption behind a plausible free-text
  sentence alone (how IM-271's defect hid). No CLI surface change; the
  manifest is byte-identical.

- `issue admin init-store` names its destination `--store ROOT`, the
  spelling every other verb uses for a store root; the bare positional
  form exits 2 as an unrecognized argument. DECLARED REMOVAL, shipping as
  a MINOR with an explicit recorded override on IM-287 (no external
  consumers, the v2.5.0 / v2.11.0 / v3.5.0 reasoning). The other two
  measured positional instances are licensed rather than converged, each
  recorded in the vocabulary registry with the requirement key that
  documents the form: `issue create "title" type priority` is the
  documented non-interactive creation form, and
  `issue transition <id> <state>` is the transition primitive's documented
  grammar. The shipped CHEATSHEET.md changed, so run
  `issue admin install-skills` after upgrading.

## [v3.5.0] - 2026-11-14

### Changed
- The six transitional flag spellings Leg 2 superseded are retired. Each
  exits 2 as an unknown argument on every verb that used to accept it -- a
  retired spelling never warns and never resolves:

  | Concept | Retired | Canonical | Verbs |
  |---|---|---|---|
  | prefix scoping | `--repo` | `--prefix` | `list`, `search`, `index`, `ready`, `history search`, `history activity`, `admin reap` |
  | dependency kind | `--type` | `--kind` | `dep` |
  | dependency kind | `--dep-type` | `--kind` | `edit` |
  | dependency note | `--note` | `--dep-note` | `dep` |
  | readiness text output | `--text` | (the default) | `ready` |
  | store-commit lock bound | `--timeout` | `--commit-timeout` | `admin snapshot` |

  DECLARED REMOVAL, shipping as a MINOR with an explicit recorded override
  on IM-270, per the declaration half of `surface.stability` -- the same
  single-consumer reasoning v2.5.0 used for its exit-code renumber and
  v2.11.0 for deleting the whole bd CLI surface. The window half of that
  clause came out in IM-284, which is why the retirement needs no second
  version; it was always legal under single-consumer reasoning.
  `--repo` survives with its one remaining meaning, the repo basename that
  keys `<store>/.repos` on `create` / `admin init-project` /
  `admin migrate`; `--text` named the default rather than a capability, so
  its removal takes no behavior with it.

  Two live `surface.one-meaning-per-flag` collisions go with the spellings:
  `--note` meant the closing note on `complete` / `transition` AND the
  dependency note on `dep`, and `--type` the issue type on `list` /
  `search` AND the dependency kind on `dep`. Each spelling now carries one
  meaning everywhere it appears. The surface also carries no hidden synonym
  action at all any more -- that registration pattern existed only to serve
  a deprecation window -- so `ready`'s `--json` / `--text` mutually
  exclusive group, the last one on the surface, is gone; a permanent second
  spelling is an argparse alias on one action instead (the closing-note
  flag).

  The waiver baseline shrinks from 22 findings to 15. Three were IM-270's
  own; the other four belonged to IM-236 and went obsolete here, because a
  waiver matching no finding is itself a finding and must leave in the same
  change as the fix. Measured rather than predicted: the fourth
  (`meaning-collision:--repo:repo-identity`) was expected to survive for
  IM-236 to close, but retiring the prefix-scoping spelling leaves `--repo`
  one meaning and dissolves the collision outright, so IM-236 now carries
  four waivers rather than five. `docs/cli-vocabulary.json` carries no
  `transitional` records, and `surface_lint.transitional_spellings` --
  which reported them as retirable under a rule that no longer exists -- is
  removed with them. (IM-270)
- `surface.stability` no longer requires a rename to ship as a registered
  synonym for at least one release before the superseded spelling may be
  retired. A synonym window exists to protect callers written against an
  earlier release; `issue-mgmt` has exactly one consumer, who is also the
  author of every change, so the window protected nobody while it
  demonstrably cost a release cycle -- it forced the v3.4.0 -> v3.5.0
  two-step and was the sole reason v3.5.0 existed as a version at all. A
  rename and the retirement of its superseded spelling may now land in one
  version. The declaration half of the clause is untouched and is the half
  that has actually caught things: a removal or re-meaning is never
  UNDECLARED, and still ships with an explicit recorded override on its
  owning issue rather than being inferred from the diff. Waiving the
  sentence was rejected on the same ground as the three Leg 3 rewords
  (IM-250, IM-251, IM-254) -- a waiver for intended behavior never shrinks,
  while the baseline is shrink-only -- so the sentence comes out instead.
  Consequences carried by the rest of the release: the six `transitional`
  records in `docs/cli-vocabulary.json` existed to prove a window had been
  served and are retired with the spellings they describe (IM-270), IM-236
  closes whole rather than splitting a third time, and IM-257's `--section`
  convergence lands without a synonym cycle. The clause stays `[planned]`:
  what survives is a human discipline that the manifest diff test cannot
  measure, since an undeclared removal turns it red exactly as a declared
  one does, and that gap is now owned (IM-285). No CLI behavior changes and
  `docs/cli-surface.json` is byte-identical. (IM-284)

- `--prefix` carries one value space on every verb that scopes by it:
  repeatable AND comma-separated, through one shared registration. `index`,
  `ready`, and `admin reap` took a single `PFX` while `list`, `search`,
  `history search`, and `history activity` took `PFX[,PFX...]`, so the same
  scoping expression worked on four verbs and silently did something else
  on three. `--type` on `list` / `search` joins the same axis: it was the
  last multi-value filter still last-wins, so `issue list --type bug --type
  chore` returned only chores with exit 0. A repeated occurrence now
  accumulates everywhere, and mixing the repeated and comma forms in one
  invocation resolves to the union. Unwaived ride-along: IM-269 converged
  `--status` for exactly this failure and called `--type` a one-line
  adoption of the same helper, and nothing owned it once IM-270 retired the
  `--type`-on-`dep` collision. (IM-236)
- The `--prefix` meaning collision is resolved by deciding the two uses are
  ONE concept rather than by renaming the write operand. `--prefix` means
  the project prefix to operate on -- the scope a read verb filters by, and
  the prefix `admin init-project` / `admin migrate` register a project
  under -- and whether a verb reads or writes follows from the verb.
  Admissibility is not meaning: a read verb refuses a prefix the store does
  not have while `admin init-project` exists to create one, exactly as an
  issue id must exist for `show` and must not for `create`. The registry had
  declared a write-operand override since IM-254 and the lint derives
  nothing there (both uses bind one argparse dest, which the dest proxy
  cannot see), so clearing it is a correction of the declaration -- the same
  shape IM-270 found for `--repo`. `prefix-operand` is merged into
  `prefix-scope`, with the two scaffolding verbs declared as a value-space
  deviation licensed by `registry.basename-prefix-unique`: a project is
  registered under exactly one prefix. No CLI spelling changes on that
  half. The rule it rests on was written into
  `surface.one-meaning-per-flag` rather than left on the issue -- one
  concept keeps one spelling across every verb that carries it, whether the
  verb reads the value or writes it, and the obligation binds positionals
  as well as flags. **The waiver baseline shrinks from 15 findings to
  11.** (IM-236)
- One prefix-scope resolver, so the four ways the five inline copies
  diverged are gone (`common.resolve_prefix_scope`). Two are caller-visible.
  A `--prefix` value that cannot be a prefix now reports through the one
  structured `unknown-prefix` payload naming the unknown value and the known
  set, rather than through a per-verb sentence -- four verbs carried a prose
  shape gate, two carried none, and `admin reap` matched the raw argument
  against a prefix-DIRECTORY regex. And the refusal of an absent scope now
  runs BEFORE case-folding on every verb, so the diagnostic names what the
  caller typed; the two history verbs folded first and reported an
  unresolvable value in a casing nobody wrote. The unresolvable-input
  fallback converges on pass-through (the inline copies used
  `value.upper()`), which in store mode was already unreachable. (IM-236)
- A `--prefix` given but empty after parsing is a usage error on every
  scoping verb -- exit 2, `error=usage-error reason=empty-prefix-scope` --
  rather than a silent widening to the whole store. `list` and `search`
  accepted `--prefix ""` as accept-all; the two history verbs refused it,
  and the stricter behavior is the one that generalizes, because IM-238
  already settled that a scope naming nothing is a bad argument (an unset
  variable expanding to `""` is indistinguishable from an unscoped read).
  On `admin reap` the old widening would have reaped every prefix in the
  store instead of the one asked for. DECLARED re-meaning on `list` /
  `search`, shipping as a MINOR with the override recorded on IM-236, per
  the declaration half of `surface.stability`. (IM-236)
- The closing note is accepted under all three of its spellings on all five
  transition verbs: `--summary`, `--note`, and `--reason` on `transition`,
  `complete`, `cancel`, `block`, and `unblock`. `cancel` / `block` /
  `unblock` took `--reason` only, so `issue cancel IM-1 --summary "..."`
  exited 2 for a spelling that worked one verb over -- six rejected
  spellings for a concept the registry already carries as ONE synonym set,
  against `surface.vocabulary-registry`: a spelling accepted for a concept
  on any verb is accepted for that concept on every verb where the concept
  appears, so an agent need not re-learn the token per verb. Purely
  additive -- nothing is removed and nothing is re-meant, and the three
  spellings share one argparse dest exactly as they already did on
  `complete` and `transition`.

  The per-verb CANONICAL spelling is deliberately unchanged, which the
  clause explicitly permits ("help text may present one canonical spelling
  per verb"): `--summary` on `complete`, where the note IS a completion
  summary, and `--reason` on the other four, where it is a reason. Checked
  rather than assumed, per the issue's own open question: there is no
  semantic reason a `cancel` or `block` note should be narrower than a
  `complete` summary -- all five append one free-text clause to the same
  `## Implementation Notes` audit line through one dest -- so the split is
  presentation and not meaning. `block`'s mandatory reason is therefore a
  requirement on the VALUE, never on the token the caller reached for, and
  any of the three spellings satisfies it. The usage block is where that
  presentation is readable (argparse prints only the first option string
  there), which is what the new assertions key on.

  **The waiver baseline shrinks from 11 findings to 5.** (IM-258)
- Filed from the decision, both out of IM-236's scope so the phase's
  zero-waiver exit gate stays its own: `admin init-store` spells the store
  root as the positional `path` while 25 verbs spell the same registry
  concept `--store` (IM-287), and the lint never checks positionals against
  the vocabulary registry at all -- `flag_uses` reads `verb["flags"]` only
  -- which is why that instance went unreported since adoption (IM-288).
  The second is recorded in the registry's `unenforced` table, so the gap
  between what the clause now says and what is mechanically checked stays
  visible.

- The claimant is accepted under both its spellings everywhere the concept
  appears: `issue transition` now takes `--actor` beside `--claim`, and
  `issue ready` takes `--claim` beside `--actor`. `start` already accepted
  both; the write primitive took `--claim` alone and the read filter
  `--actor` alone, so the spelling an agent meets most in read flows exited
  2 exactly where the lease surface gets manual -- the renew and release
  flows that skip the `start` wrapper. Purely additive, two option strings
  on one argparse dest each. The canonical presentation per verb is
  unchanged and is what `--help` shows: `--claim` on the write side,
  `--actor` on the read filter.
- The (kind, target) pair of a dependency edge has one spelling on both
  ops and on both verbs. `dep add ID KIND:TARGET` fused the pair while
  `dep remove ID TARGET --kind KIND` split it, so an agent that learned the
  add form and tried `dep remove ID blocks:XYZ-9` got a failed lookup for a
  target literally named `blocks:XYZ-9` -- two encodings of one concept
  inside one verb. Removal now accepts the fused operand and `add` accepts
  the split one, on `dep` and on `edit --add-dep` / `--remove-dep` alike.
  Fixing only the reported direction was rejected: it would leave the
  mirror-image failure standing for an agent that learned removal's split
  form and reached for it on `add`, which is the same trap one op over.

  One grammar in one place (`deps.split_operand`), so neither surface can
  drift from the other: a colon-free operand is the target, a colon-headed
  operand whose head is one of the four dependency kinds is the fused form,
  and a colon-headed operand whose head is NOT a kind is refused naming the
  four kinds rather than being read as a target that happens to contain a
  colon. A fused kind contradicting `--kind` is an argument error (exit 2,
  no write) instead of one of the two silently winning; a fused kind
  agreeing with `--kind` is accepted, the caller having said one thing
  twice. `--kind` consequently qualifies either dep op on `edit`, where it
  was accepted only after `--remove-dep`, and the diagnostic for a
  misqualified `--kind` names both anchors it can follow.

  **The waiver baseline shrinks from 5 findings to 3.** (IM-243)
- `issue admin reap` now regenerates `INDEX.md`, and registers the
  `--no-reindex` that suppresses it. A reap writes issue files and stamps
  `updated:`, which `INDEX.md` renders, so every reclaimed row's Updated
  cell went stale until some later mutation or catchup sweep happened to
  rewrite it -- while `cli.auto-reindex` is unconditional for a mutating
  verb, and the reaper neither reindexed nor offered the flag that would
  suppress a reindex it did not do. ONE index write per pass rather than
  one per reclaimed issue: the regenerator is whole-store, so N reclaims
  would be N redundant writes under the index lock. A pass that reaps
  nothing writes nothing, and `--dry-run` still writes nothing at all.

  The same obligation now applies wherever a reap happens.
  `issue ready`'s opportunistic reap (`workflow.auto-reap`) reindexes when
  it actually reclaimed something, best-effort and with the notice on
  stderr, since a read verb's stdout is its result. `issue start` is
  deliberately exempt: its own claim reindexes the whole store immediately
  afterwards, so a second write there would be redundant. The regeneration
  is one shared helper (`_reap.reindex_after_reap`) so the manual and
  opportunistic paths cannot drift. (IM-271)
- `issue transition --renew` and `--release` reindex too. Measured while
  fixing the reaper, and the same defect: both stamp `updated:`, but their
  reindex was suppressed on the reasoning that they "never change status,
  so INDEX cannot go stale" -- true of the Status grouping and false of the
  row, because the Updated cell is rendered. A renew on a later day than
  the last regeneration left the row showing the old date. The index write
  rides inside the existing `renew <id>` / `release <id>` commit, so this
  adds an index write without adding a commit, and the regenerated
  `INDEX.md` is committed with the mutation rather than left dirty for a
  later catchup sweep (`concurrency.auto-commit-per-mutation`). (IM-271)
- `--store ROOT` is accepted by `issue admin reap` and
  `issue admin reindex`, the last two verbs that declared `store=flag` in
  the surface manifest -- which MEANS the verb resolves a store through the
  documented precedence chain -- while offering no flag to name one. Both
  honor the same precedence as the other 24 (`--store` ->
  `ISSUE_STORE_ROOT` -> sentinel), and `admin reindex`'s positional keeps
  naming a legacy `.issues/` directory: the two select different modes, so
  an invocation passing both is an argument error (exit 2) rather than one
  silently winning. `admin reindex --all` honors `--store` for the store
  half of its sweep.

  The `--store` obligation under `surface.verb-class-contract` is now
  checked UNCONDITIONALLY: `tests/test_cli_surface.py`'s `STORE_FLAG_WAIVER`
  dict is deleted rather than emptied, because the two verbs in it were its
  only entries and a waiver mechanism with nothing to carry is one more
  declaration to go stale. It was also the one waiver list the registry's
  unowned-waiver check could not see, which is how it came to name a closed
  decision issue as its owner. Moving it into `docs/cli-vocabulary.json`
  was rejected: the linter matches every registry waiver against a finding
  from its own six checks, and it deliberately does not check this column
  (one authority per rule), so such a waiver would fail as obsolete. A
  future gap here is a bug to fix, or evidence the verb's `store`
  declaration is wrong -- `positional`, `pinned`, and `none` are the
  legitimate ways out, each checkable. (IM-275)

- `issue create` spells its body-seeding operand `--set-section NAME=TEXT`.
  The grammar is unchanged -- still a repeatable fused pair, still
  replace-or-append against the template -- only the spelling moves, and
  `--section` is now the section SELECTOR and nothing else, on `edit` /
  `note` / `show` alike. One flag meant two things before: an operand
  carrying a name AND its body here, a selector naming an existing section
  there, so an agent transferring it between verbs failed in one direction
  with an error that taught it nothing about the other.

  DECLARED REMOVAL, shipping as a MINOR with the override recorded on
  IM-257, same basis as IM-270 above. `issue create --section` is exit 2,
  unrecognized argument -- deliberately loud, because the one thing worse
  than refusing it is accepting it: `--section "Summary=x"` under a
  selector reading would have seeded a section named `Summary=x`.

  The new spelling is not a new pattern. The surface had exactly two fused
  repeatable pairs, `edit --set FIELD=VALUE` and this one, and the first is
  named the way every comparable tool names it (`docker --env KEY=VAL`,
  `kubectl --from-literal=KEY=VAL`, `git -c key=value`, `make VAR=value`):
  the flag states the operation, the value carries the pair. None of them
  spells that operand the way a selector is spelled elsewhere. So this is
  `--set` one plane over -- frontmatter there, body here -- and the
  alternatives considered (an anchor plus a content qualifier on `create`,
  which would have pulled `edit`'s op vocabulary onto a verb with no prior
  content to operate on, and renaming `edit --body`) were rejected for
  adding words and ways to say one thing rather than removing them.
  (IM-257)

- `issue note --section` is repeatable, as it already was on `edit` and
  `show`. The same dated line is appended to every named section in ONE
  atomic edit -- one lock, one write, one `note <id>` commit -- and naming
  the same section twice is exit 2 rather than a line appended twice.
  Registered as a plain store through v3.4.x, so a second `--section`
  silently won and the first was never written: the shape IM-269 fixed for
  `--status` on `list` / `search`. `--json` reports `sections` (a list)
  where it reported `section` (a string); the old field had no real
  coverage, because the assertion standing in for it also matched the
  `section` key inside each `changes.section_actions` record and so passed
  against whatever the top-level field happened to be. (IM-257)

### Fixed

- The two surface-lint gates no longer assert that the waiver baseline is
  NON-EMPTY. Test-side only; no user-facing behavior changes. Six
  assertions across `tests/verification/surface-vocabulary.sh` and
  `tests/test_surface_lint.py` read the baseline as proof the registry
  described something real -- `totals.waived > 0`, `assertGreater(len(
  waivers), 0)`, and four fixtures taking their owner id from
  `registry["waivers"][0]` -- so they failed, two of them by raising, at
  the exact moment the `surface-convergence` exit gate succeeds. Measured
  at a zero baseline before the fix: 5 PASS / 2 FAIL for the script, and 2
  failures plus 3 errors for the module.

  Each fixture now supplies BOTH halves it needs -- a real finding (an
  unregistered flag name injected into a manifest copy) and the waiver
  covering it, owned by a synthetic id -- so the owner-side checks run
  against a waiver that was demonstrably doing work rather than against
  whichever live waiver happened to be first, and a new guard asserts that
  the fixture waiver is not itself obsolete. The `waived > 0` assertion
  becomes a statement of internal consistency instead: every waived row
  names an owner and a waiver the registry declares, which holds at any
  baseline size. Both gates gained a zero-baseline case that retires each
  waived finding's flag from the surface AND the declarations describing
  it, standing in for whatever fix the owning issue lands without
  predicting it. The script's shape assertions moved into one file so that
  case runs the same code the live payload is checked with.

  Two findings worth recording. The claim that both section [3] bite tests
  read `waivers[0]` was wrong by one: the obsolete-waiver test was already
  baseline-independent, and only the closed-owner test raised. And the
  `unenforced`-table partition test was checked for the same assumption and
  did NOT have it -- `surface.one-meaning-per-flag` and
  `surface.verb-class-contract` are both already listed there, so the
  partition still accounts for every clause once their findings are gone.
  (IM-289)

## [v3.4.1] - 2026-11-12

### Fixed
- `issue admin reap --prefix im` refused a resolvable lowercase prefix with
  `invalid prefix 'im'` and exit 2, while all six other prefix-scoping
  surfaces (`search`, `list`, `index`, `ready`, `history search`,
  `history activity`) resolved it, announced `resolved im -> IM` on stderr,
  and exited 0. The reaper was the last surface still matching the raw
  argument against `PREFIX_DIR_RE` -- a pattern describing an on-disk prefix
  DIRECTORY, which is always upper-case -- so the one case the gate rejected
  was the case the store could resolve. It is the surviving instance of the
  case-folding half of IM-236; v3.4.0 converged the other six onto the shared
  resolver in `lib/idresolve.py` and did not reach this one, leaving the verb
  out of compliance with `cli.id-canonicalization`, a requirement already
  marked `[implemented]`. The value now goes through
  `idresolve.resolve_prefix` against the store's real prefixes, with the same
  announcement wording and stream as `index` and `ready`, so `--json` stdout
  stays a single clean document; the shape gate survives case-insensitively,
  so a prefix invalid even upper-cased still exits 2, and a well-shaped but
  absent prefix still exits 2 with the structured `error=unknown-prefix`
  payload naming the known set. No argparse registration moved, so
  `docs/cli-surface.json` is unchanged. The exit code on this path moves
  2 -> 0 for a resolvable lowercase prefix: that is the defect being removed,
  not a contract being re-meant -- the six sibling surfaces define what the
  promise is. Pinned by new assertions in
  `tests/verification/im-098-lease.sh`, proven to fail against the pre-fix
  module. (IM-277)
- `issue create` with no positional arguments now fails as an argument error
  when stdin is not a TTY, instead of dying in an unhandled `EOFError`
  traceback. The zero-positional form prompts for title, type and priority, and
  the prompt was unconditional: `issue create </dev/null` reached
  `input("Title: ")`, raised, and exited 1 with a Python stack trace and no
  payload -- while under a live pipe rather than a closed stdin it blocked
  indefinitely instead. Either way an agent that reached for the documented
  interactive form, which is the shape a model tries before reading `--help`,
  got a crash or a hang rather than the line telling it the non-interactive
  form exists. Now refused with exit 2 and a branchable
  `error=usage-error reason=non-interactive-stdin` line naming
  `issue create TITLE TYPE PRIORITY` and the `--section` / `--from-file` body
  seeding flags (one JSON object on stderr under `--json`). The check runs with
  the other argv-shape checks, before any store is resolved, any directory is
  created, or `--from-file -` consumes a stream the verb is about to refuse; a
  real TTY still prompts exactly as before. Closes the last known violation of
  `surface.no-traceback` -- the one clause of the twelve enforced surface-wide
  and immediately -- and of `surface.non-interactive`. **The exit code on this
  path moves 1 -> 2**, which the bump rules list as a MAJOR marker; it ships as
  a PATCH on the judgement recorded on the issue, that the current behavior IS
  the defect rather than a contract -- an unhandled traceback was never
  promised. Same reasoning v3.4.0 used for IM-252's traceback fix. New
  `errors.UsageError`, the exit-2 counterpart to `PreconditionError`, so a new
  exit-2 path is born carrying the branchable payload even while `create`'s
  older argv checks stay declared `unconverted`; no argparse registration
  moves, so `docs/cli-surface.json` is unchanged. Covered by a
  `# COVERS: surface.non-interactive` / `surface.no-traceback` block in
  `tests/verification/new-issue-store-mode.sh` (closed stdin, live pipe, and
  `--json`, each proven to fail with the guard disabled) plus unit tests in
  `tests/test_errors.py`. (IM-248)
- `tests/verification/v2-release-smoke.sh` no longer mutates the operator's real
  issue store. It resolved `${ISSUE_STORE_ROOT:-$HOME/issues-store}` and sits in
  `tests/verification/` with the executable bit set, so every
  `for f in tests/verification/*.sh` sweep wrote fixture issues into the
  production store -- and because every mutation commits itself
  (`concurrency.auto-commit-per-mutation`), the script's cleanup trap could not
  undo them: 447 commits touching `SMOKE/` had accumulated by 2026-11-12, the
  newest from the v3.4.0 release ceremony's own sweep. One of them
  (`53745780`) shows the sharper risk realized -- a SMOKE mutation racing a live
  session absorbed that session's real content edit under the generic
  `catchup: reconcile pending store changes` message, so the content survived
  but its attribution did not. The script now has two modes: the DEFAULT builds
  a throwaway store under `mktemp -d` with `HOME` redirected into the same temp
  tree, so no step of the store-resolution precedence can reach the operator's
  store, and a caller-supplied `ISSUE_STORE_ROOT` is deliberately ignored;
  the real-store mode is opt-in and takes two deliberate acts
  (`ISSUE_MGMT_SMOKE_REAL_STORE=1` *and* an explicit `ISSUE_STORE_ROOT`, since
  that mode has no default store). The executable bit is kept, because the
  default mode is now safe to sweep. Also fixes the secondary defect that made
  the move possible: the script passed 17/17 only against the operator store and
  failed 6 checks against any scratch one, because the fixture store was never a
  git repo with an identity, so each uncontested write failed its own commit and
  exited 1 -- the gap IM-086/IM-087 closed for the other store-mode fixtures.
  The throwaway store is scaffolded with `issue admin init-store` rather than a
  hand-rolled `git init`, which also supplies the seeded `.gitignore` the
  store-wide commit lock's `.locks/` needs, so both modes exercise the same real
  layout by construction. (IM-255)
- `tests/verification/project-meta.sh` gained the project-level invariant that
  earned the gate: nothing under `tests/verification/` may target the resolved
  operator store by default. Four mechanical shapes fail the check -- an
  `${ISSUE_STORE_ROOT:-...}` default (inherit-with-fallback), a `$HOME`- or
  `~`-rooted store path reached before the script redirects `HOME` into a temp
  tree, the literal operator-store path (derived from this checkout's
  `.issues/.migrated-to-store` sentinel plus `~/.config/issue-mgmt/config`
  `store_root`, so the check never restates a path), and any script setting an
  `ISSUE_MGMT_*REAL_STORE`-shaped opt-in from inside the suite. Same defect class
  as the 2026-11-07 incident where store resolution fell through to the config
  file and flipped a done issue back to open. (IM-255)
- Every `INDEX.md` row for an issue carrying dependency edges reported the
  dependency kind as the issue's type, and the templated `changelog:` guard
  comment rendered as a table cell. `reindex_core.parse_frontmatter` built its
  field dict with a line-by-line `line.split(":", 1)` scan and `.strip()` on
  the key, which discards the indentation that distinguishes a nested mapping
  key from a top-level one -- so a `depends_on` entry's `type: related` (which
  `issue dep add` writes) clobbered the issue's own `type: feature`, and the
  last edge's kind won. Observed across four MAD rows on 2026-07-18 and five
  LI rows later; `LI-005` showed `blocks` for a `chore`. The same scan kept a
  comment as a value, so `changelog:    # set by /update-changelog only -- do
  not edit manually` became the Changelog cell's content in the six-column
  Done table. The renderer now reads frontmatter through the block-aware
  `frontmatter.parse_frontmatter_lines` -- the parser the query, dependency,
  and validation surfaces already use, which is why `issue list --type
  feature` was right while the rendered INDEX disagreed with the files it
  indexes -- so column-0 keys win and inline comments are split outside
  quotes. Both index renderers (store per-prefix plus root aggregate, and the
  legacy single-dir path) are fixed by the one change, and the fix is generic:
  any future nested key sharing a top-level name is handled, not just `type`,
  which was merely the only collision a `depends_on` entry produces today.
  Structured values (`depends_on`, `claim`, `tags`) are dropped rather than
  handed to a table cell, so every rendered field is a cell-safe string.
  This changes generated-output content, which the bump rules list as a MAJOR
  marker, but it ships as a PATCH on the judgement recorded on the issue: the
  current rows ARE the defect, and the fix restores the documented table shape
  rather than altering it -- the same reasoning v3.4.0 used for IM-252. No
  argparse registration moved, so `docs/cli-surface.json` is unchanged.
  (IM-166; IM-256 was cancelled into it as a duplicate after its root-cause
  analysis was transplanted)
- The `issue-complete` and `issue-cancel` skills told the agent the `branch:`
  field survives a terminal transition and to run a second command to clear
  it. IM-226 made `done` and `cancelled` clear `branch:` in v3.1.0 (
  `state.terminal-clears-branch`), so both notes had been factually wrong for
  three minor versions, and the `/issue-edit <id> --set branch=""` follow-up
  they prescribed was work the transition already did. Re-measured in an
  isolated temp store before rewording: `start --branch probe-branch` then
  `cancel` with no `--branch` yields `branch: ""`. Both notes now state what
  the CLI does. The disagreement between the skill recipe and the lifecycle
  convention is what IM-127 was filed on; its other three criteria were
  already met. (IM-127)
- Shipped skills named commands that do not exist. All 15 installed
  `SKILL.md` files carried the project-local `-dev` alias in their BODIES --
  129 occurrences in v3.4.0, including every frontmatter `name:`, so
  `~/.claude/skills/issue-activity/SKILL.md` declared
  `name: issue-activity-dev` and `issue-complete` told the agent to run
  `/issue-edit-dev`. Staging renamed the FILE and never rewrote the content,
  so the alias flowed source -> tarball -> pkgshare -> installed skill
  unchanged; on any machine without this project checked out, those
  invocations do not resolve. A skill is the program the model runs, so this
  is a behavior bug, not a stale comment (the IM-228 / IM-265 class;
  `surface.self-naming` names shipped skills explicitly). The fix inverts the
  authoring direction: the skills are now authored canonically at
  `share/issue-mgmt/skills/<name>.md` -- the shipped layout, staged verbatim,
  so the bytes that install are the bytes an author edits -- and
  `scripts/gen-dev-skills` (`make dev-skills`) generates the
  `.claude/skills/<name>-dev/SKILL.md` copies from them, rewriting the
  frontmatter `name:` and the `/issue-*` skill references only (an
  `issue <verb>` CLI invocation is the same command in both worlds and is
  never touched). Also removes a dangling `/issue-validate-dev` reference in
  the search skill, which named a skill this project has never shipped.
  Two new guards, plus the reason the four existing ones missed it -- each
  derived both sides of its comparison from `.claude/skills/*-dev`, so the
  alias cancelled out: `scripts/check-shipped-skills`
  (`make shipped-skills-check`) reads the STAGED bytes, built by the same
  `scripts/stage-skills` the tarball recipe runs, and requires every body to
  declare its own installed name and to name only installed skills and real
  `issue` verbs -- deriving the installed-command set from the staged tree's
  own basenames and the verb set from the `VERB`/`TIER` constants in
  `lib/cli/*.py`, never from the dev tree; and `make dev-skills-check` makes
  the committed dev copies their own detector, so a hand edit to a generated
  file fails `make test` instead of being silently discarded on the next
  regeneration. `make skills-check` is the one-command verdict. The four
  pre-existing skill guards (`check-skill-contract`, `skill-exit-codes.sh`,
  `project-meta.sh` check 3, `im-029-homebrew.sh` via `lib.sh`
  `shipped_skill_names`) now all read the shipped sources, which retires
  `check-skill-contract`'s alias-stripping. (IM-276)

## [v3.4.0] - 2026-11-10

### Added
- Dev-tree CLI vocabulary registry and surface linter. `docs/cli-vocabulary.json`
  declares what the surface is allowed to MEAN -- all 64 flag names mapped onto
  60 concepts, each with a meaning, a canonical spelling, a default value space,
  the destinations it binds, and the deviations a documented capability licenses
  -- and `scripts/surface-lint` checks the IM-245 manifest against it. Six
  checks, each keyed to the `surface.*` clause it enforces: every flag name
  registered (both directions, so a registry entry for a spelling the CLI lacks
  fails too), one concept per spelling, value space uniform unless licensed,
  synonym sets uniform wherever a concept appears, each verb class's obligatory
  flags, and `-h` as the sole short flag. A licensed deviation must cite a
  `[REQ:]` key that exists in `docs/requirements.md`, so a licence terminates in
  the requirements document rather than in the registry's own prose. The lint is
  green on today's tree only via a waiver baseline owned entirely by open
  issues -- read the live count and owner set from `make surface-lint`, never
  from prose, because a transcribed count goes stale the next time an owner
  lands and nothing derives it (this sentence was itself an instance: it shipped
  claiming 24 entries across seven issues, the pre-IM-269 state, while IM-269
  shrank it to 22 later in this same release). The baseline is shrink-only by
  construction: a waiver matching no
  finding fails as obsolete, a waiver whose issue is done or cancelled fails as
  unowned (`--check-issues`), and a waiver cannot suppress either of those.
  `tests/test_surface_lint.py` (46 tests) rides `make test` and proves per entry
  that removing it turns the lint red, plus one injected violation per check;
  `tests/verification/surface-vocabulary.sh` carries the black-box half. One
  authority per rule, so this linter does not re-implement `surface.self-naming`
  (IM-239's `SelfNamingTests`) or the `--store` column (IM-245); the clauses no
  manifest can answer are listed in the registry's `unenforced` table with the
  authority or owning issue for each, and a test asserts every `surface.*`
  clause is either enforced by an observed check or listed there. No shipped
  behavior change: the linter is excluded from the release tarball, as the
  extractor and `scripts/gen-formula` already are. (IM-246)
- `--json` on the six admin verbs that shipped without it -- `issue admin
  snapshot`, `init-project`, `init-store`, `install-skills`, `reindex`, and
  `selftest`. `docs/requirements.md` `output.json-stable` promises a stable
  `--json` shape on every subcommand, so an agent scripting these verbs
  reasonably reached for one and got an exit-2 usage error instead; the six are
  exactly the scaffolding and maintenance verbs a setup-automation agent drives
  non-interactively, where structured output matters most. Each has one
  documented shape whose key set is present on every outcome, so a caller
  branches on a field rather than on key presence, and under `--json` stdout
  carries exactly one JSON document with every progress line and notice on
  stderr. The shapes:
  `snapshot` -> `{store, committed, commit, paths}`;
  `init-project` -> `{repo, prefix, store, registry, already_registered,
  template_seeded, prefix_file, prefix_file_written, sentinel,
  sentinel_written}`;
  `init-store` -> `{store, dry_run, store_created, git_initialized, seeded,
  present, committed}`;
  `install-skills` -> `{source, dest, installed, count, cheatsheet}`;
  `reindex` -> `{mode, targets, indexes_written, issues}`;
  `selftest` -> `{result, checks, ok, skipped, failed}`.
  Human output, exit codes, and every other flag are unchanged. `snapshot
  --json` additionally reports WHICH paths the catchup sweep swept, which the
  prose line never did, and `selftest --json` emits its document on failure too,
  naming the failed check in `failed`. Only `--json` was added -- `--store` and
  `--dry-run` gaps on these verbs are tracked separately. (IM-240)
- Dev-tree CLI surface-change detector: `docs/cli-surface.json` is a committed,
  deterministic record of every `issue` verb's flags, positionals, `prog`
  strings, mutually exclusive groups, declared verb class, store kind, declared
  generation-metadata fields, and structured-errors conversion state. A unit
  test (`tests/test_cli_surface.py`) regenerates it in-process and
  byte-compares, so any surface change turns `make test` red until the manifest
  is regenerated with `make cli-surface` -- which is to be run only together
  with a lint pass, never to silence the test. `make cli-surface-check` is the
  non-mutating verdict. No shipped behavior change: the extractor
  (`scripts/cli_surface.py`, `scripts/cli-surface`) is excluded from the release
  tarball, as `scripts/gen-formula` already is. (IM-245)
- Every `lib/cli/` verb module now declares `SURFACE_CLASS`, `SURFACE_STORE`,
  and `SURFACE_STRUCTURED_ERRORS` (plus `SURFACE_GENERATION_FIELDS`,
  `SURFACE_SYNONYMS`, `SURFACE_PARSER`, or `SURFACE_MANUAL_FLAGS` where they
  apply); the extractor fails loud on a module missing one rather than emitting
  a partial manifest. The five admin verbs whose dispatcher subparser is a
  `prefix_chars="\x00"` passthrough are represented truthfully instead of as
  flagless -- three expose their internal parser through a new `build_parser()`
  seam, two declare their hand-walked flags literally. (IM-245)
- The two hand-walked-argv admin verbs are guarded against declaration
  drift: a test probes the real CLI with every flag name on the surface that
  the verb does not declare and requires each to be rejected, so a flag added
  to the argv loop without a matching `SURFACE_MANUAL_FLAGS` entry fails
  `make test` instead of silently reading as absent. Caught on the
  IM-245/IM-240 integration merge, where IM-240 taught both verbs `--json`
  and the declaration still reported only `--help`/`--version` -- the
  false-CLEAN failure the extractor exists to prevent, arriving through its
  own escape hatch. (IM-245, IM-240)
- Four `make` targets now give the CLI surface a human-invokable verdict, and
  the release ceremony names one of them. `make cli-surface` regenerates
  `docs/cli-surface.json`, `make cli-surface-check` reports whether the
  committed manifest is current, the new `make surface-lint` reports whether
  the surface that manifest records is ALLOWED (running `scripts/surface-lint
  --check-issues`, so a waiver whose owning issue has closed fails too), and
  the new `make surface-check` composes the last two into the single verdict a
  pre-commit hook, a CI step, or a release prep can run. The manifest answers
  what the surface is; the lint answers whether it is allowed to be that --
  detect, then validate. Both gates already rode `make test` through module
  discovery before this change, so what is new is the invokable verdict plus
  the discipline, not the enforcement: a release whose diff touches the
  surface now requires a green `make surface-check` and the regenerated
  manifest in the same prep commit (`surface.stability`). Regeneration cannot
  be used to escape the chain -- after regenerating an unregistered flag into
  the manifest, `make test` stays red through the lint's own test, so the flag
  has to be registered deliberately. Note that `--check-issues` fails soft
  when no store resolves, so in a fresh clone or a container that one arm
  no-ops and only the finding checks run. (IM-247)

### Changed
- `issue ready` now prints human-readable text by default; pass `--json` for the
  machine-readable shape. `--text` is still accepted for one release but hidden
  from `--help`, since it now names the default rather than an opt-out. (IM-241)
- Read verbs report emptiness through the exit code, one rule per class.
  Enumeration reads (`search`, `list`, `ready`, `index`, `history search`,
  `history activity`) exit 1 when they emit no rows -- `index`, `history search`,
  and `history activity` previously exited 0. Point reads (`show`,
  `history show`, `history at`) exit 0 when the record was found, 1 when it was
  not. Zero-row output still renders; only the exit code changed. (IM-238)
- Scoping a verb to a `--prefix` the store does not have is now an argument error
  (exit 2, `error=unknown-prefix`, naming the unknown value and the known set)
  rather than an empty result, so a typo stays distinguishable from a genuinely
  empty scope. Store mode only. (IM-238)
- `issue ready` no longer prints the `filtered_out` section by default; pass
  `--filtered all` to include it. The `--json` key remains present with an
  unchanged type, and an empty ready set points at the flag on stderr. (IM-249)
- `--prefix` is the spelling for prefix scoping on every verb that scopes by
  prefix (`search`, `list`, `index`, `ready`, `admin reap`, `history search`,
  `history activity`). `--repo` still works there for one release but is hidden
  from `--help`, and keeps its distinct meaning -- the registry repo basename --
  on `create`, `admin init-project`, and `admin migrate`. (IM-237)
- `--kind` and `--dep-note` are the dependency-edge spellings on both `issue dep`
  and `issue edit`. `dep`'s `--type` / `--note` and `edit`'s `--dep-type` are
  accepted for one release and hidden. `--type` now means issue type only and
  `--note` a closing note only. (IM-241)
- `--limit 0` means unlimited on every capped verb; `history show` and
  `history activity` previously rejected 0. Negative values remain exit 2, with
  the message naming the accepted range. (IM-241)
- `issue admin snapshot` spells its store-commit-lock budget `--commit-timeout`;
  `--timeout` is accepted for one release and hidden. `--lock-timeout` uniformly
  means the per-record advisory lock, and each flag's `--help` names the lock it
  bounds. (IM-242)
- `issue index --json` gained a `prefix` key; the existing `repo` key is retained,
  duplicating it. (IM-237)
- The `issue index` board labels its scope `(prefix IM)` rather than `(repo IM)`,
  whichever flag the caller used. (IM-237)

### Fixed
- `issue list` and `issue search` dropped all but the last value of a repeated
  `--status`, while `issue index` accumulated it. The same two-status query
  therefore returned one status on two of the three verbs, with exit 0 and no
  warning -- measured on a real store at 73 open + 184 done via `--status
  open,done` versus 184 done alone via `--status open --status done`. A wrong
  answer that looks like a right one, which is worse than an error, and exactly
  the `surface.one-meaning-per-flag` failure mode: an agent that learns the
  repeated form on `index` carries it to `list` and is quietly misled.
  All three verbs now accept both spellings, and mixing them in one invocation
  resolves to the union (`--status open --status done,cancelled` returns all
  three). The change is additive -- `action="append"` plus the comma split the
  `STATUS[,STATUS...]` metavar already advertised -- so every query that worked
  before returns the same rows. Registration moved to one
  `common.add_value_set_flag` helper rather than three inline copies, so a
  fourth verb cannot reintroduce the split; `--type` and `--prefix` carry the
  same axis and adopt it when their own issues land. Found by the IM-246
  surface linter's value-space check, which treats accumulation as part of a
  flag's value space precisely because the difference is agent-visible, and
  fixing it shrank that linter's waiver baseline from 24 to 22. (IM-269)
- Five shipped diagnostics named commands that no longer exist. `issue admin
  migrate --dry-run` printed `registry: ABSENT (run init-issue-project after
  migration)` -- a retired binary offered as the command to run next, which is
  the case `surface.self-naming` names explicitly -- and `issue admin reap`
  (store unresolvable), `issue admin install-skills` (brew absent), `issue
  admin snapshot --help` and `issue admin init-store --help` each named
  `migrate-to-store`, `issue-mgmt-install-skills`, or `new-issue`. `issue edit
  --help` also pointed at an "edit-issue reference", a document that does not
  exist under that or any name. All six now name the current verb;
  `install-skills`, which names itself, interpolates its own `PROG` and so
  cannot drift again.
  These survived IM-239's self-naming check because that check reads three
  AST-harvested manifest fields -- `PROG` assignments, `<name>: ` message
  heads, and lines under a usage heading -- and none of the six sits in any of
  those shapes. Reverting each fix in turn leaves that half reporting clean on
  all six, so the gap was structural rather than an oversight. The check now
  also drives `--help` for every verb in the manifest (a new verb is covered
  without being listed) plus three probes for output no `--help` reaches, with
  each probe asserting a sentinel of its own output first so a probe whose
  condition stops firing fails instead of silently scanning nothing. The
  retired-name set is derived from the one place the project enumerates all 21
  pre-v3.0.0 flat names and is checked in both directions; the historical
  qualifier that licenses a mention ("Ported from the flat `X` binary") is
  matched per line rather than per page, so one qualified sentence cannot
  excuse an unqualified instruction further down the same page. (IM-247)
- The test suite now uses ONE throwaway git identity instead of nine. Every
  verification script and python test that commits needed a git identity, the
  address is never asserted on, and each one invented its own named after
  whichever issue needed it -- so `.publish.yaml` `leaks.allow` had to
  enumerate all nine by full address. The publish detector suppresses an email
  finding only on a full-span match, so a domain-level token suppresses
  nothing and only the complete address works; that made each new fixture a
  separate hand-written allowlist entry, and three of four authors forgot.
  Twice inside this phase, and both times the first report came from the
  publish gate, where it blocks a release: the gate was red on the integration
  branch for a day with nothing failing locally.
  The fix removes the need rather than making the list easier to extend. The
  address is defined once in `tests/fixture_identity.py`; python tests import
  it and `tests/verification/lib.sh` parses that same assignment into
  `FIXTURE_EMAIL`, so there is no second copy to keep in step. `leaks.allow`
  drops from fourteen entries to six -- two email addresses, the shared
  fixture one and the `issue admin selftest` store identity, which is shipped
  runtime code and so cannot import a test constant. A new test has no
  address to invent.
  Shrinking that list is itself the point: an `allow` entry suppresses a
  `deny` hit inside its span, so each one is an unreviewed override of the
  deny list -- a bare-username address at a fixture domain reports only as
  `email`, and allowing the address quiets the username token entirely, which
  is the shape of a leak this project has already shipped once.
  Guarded by `scripts/check-fixture-emails`, riding `make test` and
  `project-meta.sh` rather than only the publish gate: every email-shaped
  literal in the public view must be the shared identity or an explicit
  `leaks.allow` entry, no allowlisted address may be unused, and no entry may
  span a deny token. Both sides are derived -- the address from the constant,
  the allowlist and the public file set from `.publish.yaml` -- and the checker
  refuses rather than reporting clean when either derivation comes back empty.
  Dev-tree only; nothing ships. (IM-268)
- Error, usage, and help text across thirteen verbs named the retired flat
  binaries that v3.0.0 tombstoned and v3.1.0 deleted, so the CLI was teaching
  callers commands that no longer exist. `issue admin migrate --bogus` printed
  a usage block headed `migrate-to-store`; `issue admin init-store --help`
  printed four copy-pasteable `init-issue-store ...` examples; `issue create
  -h` told the caller to run `init-issue-project`; every `issue history`
  diagnostic was prefixed with its flat name (`issue-history: --limit must
  be ...`), including the gh-style `--json` field-selection error, the one
  message specifically designed for an agent to key on; and `issue admin
  selftest`'s entire PASS report named seven retired binaries -- in the verb
  whose only job is confirming an install works. An agent reading any of
  those reasonably retries the named command and gets command-not-found.
  Every one is now the current `issue <verb>` form.
  The remedy is structural rather than ~95 corrections: each module declares
  its name once as `PROG = "issue <verb>"` and formats every diagnostic,
  usage line, and `prog=` keyword through it, so the surface manifest records
  exactly one name per verb and the self-naming rule is one comparison per
  verb instead of a grep over ~187 source occurrences (most of which are
  legitimate lineage docstrings). Three things fell out of doing it that way:
  `admin selftest`'s retired-name routing table was DELETED rather than
  exempted -- it keyed its CLI invocations on flat names and fell back to a
  flat sibling that cannot exist, so re-keying on the consolidated verb path
  removed the table and the eight message prefixes built from its keys;
  `issue transition` bound its prefix as a function-scope lowercase local,
  which no manifest field had been reading; and `issue create`'s hand-written
  usage line was correct but hand-copied, so it now formats through `PROG`
  too. Dev-tree lint added with it, every acceptance rule derived rather than
  listed: a printed name must be the verb's own prog, a prefix or subcommand
  extension of any verb's prog, or an error-condition key read from the
  `error_class` attributes in `lib/errors.py`. A verb that prints no command
  name is not required to declare one, so no declaration exists without a
  consumer. Five verification guards that had pinned the retired strings now
  assert the current ones; four of those were asserting a `--help` "banner"
  that in fact matched only the qualified lineage note the clause permits, so
  they proved nothing and now name the live verb. (IM-239)
- The CLI surface manifest's hand-declared fields are now checked against the
  code rather than against the manifest. `docs/cli-surface.json` is two
  artifacts in one file: the argparse-sourced half genuinely tracks the code,
  but six field families (`SURFACE_CLASS`, `SURFACE_STORE`,
  `SURFACE_STRUCTURED_ERRORS`, `SURFACE_GENERATION_FIELDS`,
  `SURFACE_SYNONYMS`, `SURFACE_MANUAL_FLAGS`) are module constants, and for
  those the regeneration diff test was TAUTOLOGICAL -- both sides read the same
  constant, so it could only detect that someone had edited a declaration,
  never that the declaration was wrong. Two were already wrong:
  `SURFACE_GENERATION_FIELDS` was declared complete on two verbs while
  `issue create --json` emitted a wall-clock `created` and
  `issue note --json` a wall-clock `date` (so the tree that introduced
  `surface.explicit-output-mode`'s ambient-value clause already violated it),
  and `SURFACE_STRUCTURED_ERRORS` read `unconverted` on all 28 verbs, which
  made the conversion ratchet unfalsifiable. Each family now terminates at
  something that is not another declaration: the passthrough verbs' flags come
  from an AST walk of the argv loop they describe (a mismatch either way fails
  the manifest BUILD, not merely a test); the ambient output fields are
  MEASURED against each verb's real `--json` by the new
  `tests/test_surface_ambient_fields.py`, which drives all 28 `--json` verbs
  against a fixture store dated 2020 in its frontmatter, bodies, and git commit
  dates, so a value carrying the run's own clock can only be ambient;
  `store == "flag"` is checked against the flag registrations, with the two
  real gaps (`admin reap`, `admin reindex`) carried as a named shrink-only
  waiver instead of the prose `# gap:` comments that would go silently false;
  the `structured_errors` converted set is compared against the
  `surface.structured-errors` clause text parsed out of
  `docs/requirements.md`, so converting a verb and amending the clause cannot
  drift apart; and a `SURFACE_SYNONYMS` entry naming a spelling the verb does
  not accept is now a dead declaration that fails. Each guard ships a negative
  test that injects the violation and asserts it fails. Dev-tree only -- no
  shipped behavior change. (IM-262)
- The surface manifest recorded no program name at all for the three verbs
  whose self-naming has drifted furthest, so a `surface.self-naming` lint keyed
  on `prog.declared` would have reported clean on exactly them.
  `issue admin selftest` and `issue admin install-skills` build their parsers
  with `prefix_chars=chr(0)` and pass no `prog=`, and `issue transition` binds
  its message prefix as a function-scope `prog = "transition-issue"` that the
  harvest did not look for -- while `admin selftest`'s whole PASS report names
  seven retired binaries and both passthrough verbs print a hand-written
  `Usage:` line naming a retired flat binary. The manifest now also records,
  derived by AST: lowercase `prog` assignments, every command-name-shaped
  `<name>: ` message prefix a module prints, and the program name in any
  hand-written `usage:` / `Synopsis:` block. Matching is shape-based rather
  than keyed to a list of retired names, which would itself be an unguarded
  declaration. Recording only -- the drifted text is corrected by IM-239.
  (IM-262)
- The public README Quickstart failed at step 5 as written -- the third
  Quickstart breakage in a shipped release, after IM-231's missing `git init`
  and the v3.2.1 search example. Step 4 completed the store's only issue, so
  step 5's `issue ready --prefix MYP`, commented "see what is claimable right
  now", was guaranteed to print an error and exit 1 for every new user who ran
  the block top to bottom. `ready` lists OPEN work, so it is meaningful only
  before the lifecycle steps, not after; the order is now create -> ready ->
  start/complete -> show/search. Step 2 is also executable now rather than a
  `cd` into a directory the reader has not created yet. The guard added for
  the FIRST breakage could not catch this one and did not: it claimed in its
  own header to run the quickstart "exactly as the README documents it" while
  being a hand-written re-implementation that had drifted in three ways -- it
  skipped README step 4 entirely (so `start`/`complete` never ran and `ready`
  was called while the issue was still open, accidentally testing the correct
  order while the README documented a broken one), it passed the retired
  `--repo` synonym where the README documents `--prefix`, and it passed a
  `--non-interactive` the README does not. The README is now the ground
  truth: the guard EXTRACTS the fenced block under `## Quickstart` and runs it
  line by line, asserting each exits 0, with no placeholder substitution --
  `HOME` is pinned to a throwaway tree so the block's own `~` paths expand
  inside it, and a separate assertion requires every executed command to
  appear literally in `README.md`. Any future change to the README's steps,
  flags, or order is exercised with no edit to the guard. Also corrected: the
  README said `issue admin init-project` "writes the config and sentinel for
  you". It writes the sentinel and `.prefix`; `~/.config/issue-mgmt/config` is
  written only on the interactive-prompt path, never on the `--store` flow the
  Quickstart documents -- so a user told the config was written for them, who
  later runs a verb from a directory with no sentinel, hits the
  `reason=store-unresolvable` payload instead. All three persistence facts are
  now pinned by assertions. (IM-266)
- The shipped cheat sheet's only statement about argument POSITION was wrong
  for four of the five flags it named. It said `--store`, `--json`,
  `--lock-timeout`, `--no-reindex` and `--version` were "accepted before the
  verb args"; in fact the dispatcher attaches the first four PER VERB, so
  `issue --store ROOT show IM-001` exits 2 reading `ROOT` as the verb, and
  only `--version` worked. The sheet installs next to the skills and is what a
  session reads to learn the CLI, so a session that learned flag placement
  there wrote commands that failed. It now states that flags follow the verb,
  that `--version`/`--help` are the dispatcher's own, and that which verb takes
  which flag is not uniform. Its read-verb exit guidance also gave only the
  grep convention; it now carries both per-class rules from
  `output.exit-codes` plus the two non-empty cases a caller must not read as a
  zero result (absent `--prefix` as exit 2 `error=unknown-prefix`, and an
  unusable store as `reason=store-unresolvable`). The sheet's content had no
  guard of any kind: every test touching it checked only that it gets
  INSTALLED, so its verb and skill inventories were correct by luck rather
  than construction. New `scripts/check-cheatsheet` diffs them against
  `docs/cli-surface.json` and the skills directory, and the new
  `tests/verification/cheatsheet.sh` asserts the placement claim the only
  honest way -- by EXECUTING each claimed placement and requiring each
  per-verb flag to be rejected before the verb and accepted after it.
  Verb-token detection is scoped to inline code spans and fenced blocks
  rather than filtered through a deny list of prose words, so the check needs
  no hand-maintained list; the tradeoff and its accepted limit are recorded on
  IM-267. (IM-267)
- Two shipped skills told the agent that a zero-result history query exits 0.
  The CLI has returned 1 since IM-238 flipped the enumeration reads in this
  same phase, and both skills' own error tables read exit 1 as "legacy mode
  active / store root not a git repo / prefix directory missing" -- so a
  perfectly normal empty `issue history search` or `issue history activity`
  was reported to the user as a broken store. The IM-228 guard
  (`skill-exit-codes.sh`) stayed green throughout, because it checks only the
  exit-code CEILING and never which code a skill maps to a condition. Both
  skills now state 1 and explain that 1 is double-booked, with the stderr line
  as the discriminator rather than the code. Fixed alongside three more
  declarations in the same artifact class: `issue-create` documented
  `--prefix` as forwarded to `issue create`, which has no such flag (it is
  `--repo`), so the agent got exit 2 `unrecognized arguments` and the skill's
  own table reads exit 2 as a bad argument VALUE; `issue-block` asserted that
  "the CLI does not have a special `unblock` verb", which it has had since
  v3.0.0; and the same file restated the legal-transition matrix and had
  drifted from it, omitting `cancelled -> blocked`. That restatement is
  removed rather than corrected -- `state.canonical-states` already requires
  the matrix not be duplicated in skills, and correcting a copy leaves the
  mechanism that drifted. New `scripts/check-skill-contract` adds the
  condition-level checks the ceiling check cannot make, each derived from
  ground truth: a read skill's zero-result code against its verb's class in
  the surface manifest, `concurrent-edit` membership on every mutating verb
  from the `EXIT_*` constants, and each documented flag against the verb it is
  declared passed to. `skill-exit-codes.sh` also widens from
  `.claude/skills/` to every shipped markdown surface that names an exit code
  -- the installed cheat sheet and the two `share/store-template/` files that
  `issue admin init-store` copies into every new store, which IM-228 had to
  correct by hand for exactly this reason. (IM-265)
- `issue list --json title_match` exited 2 with `unknown --json field` while
  bare `issue list --json` emitted `title_match` on every row -- the verb
  rejected selection of a field it demonstrably produced. Shipped in v3.3.1.
  `lib/cli/list.py` and `lib/cli/search.py` each carried a hand-maintained
  `VALID_JSON_FIELDS` tuple, both commented as a restatement of one function's
  output (`search.IssueMatch.to_dict`), and IM-232 updated only `search`'s copy
  when it added the field. That also broke `cli.list`'s promise that `list`'s
  output shape matches `issue search` run with an empty query. Both tuples are
  now DERIVED from the row builder via a new `IssueMatch.json_fields()`
  classmethod, so a key added to `to_dict` is selectable on both verbs by
  construction rather than by remembering to edit two more places. The guards
  that were missing: a test drives all nine field-selecting read verbs through
  the real CLI and requires each declared set to equal the keys it actually
  emits -- in both directions, since a declared-but-unemitted field is accepted
  and then silently dropped -- exercising `show` across its three modes so no
  verb needs a conditional-field waiver; `issue-list.sh` gained the
  `list`/`search ""` parity section the `cli.list` clause never had (the script
  had never invoked `search` at all); and the unknown-field assertion now pins
  the valid set the error advertises, plus that every advertised field is
  really selectable. The old assertion checked only that the error named the
  BAD field, which stayed true for the whole life of the defect. (IM-263)
- The Claude Code skill chain (`.claude/skills/` -> tarball -> formula ->
  `<pkgshare>/skills/` -> `~/.claude/skills/`) carried no set-or-count
  assertion against ground truth at any link, and `LICENSE` had never shipped.
  `gen-formula` enumerated the skill files by hand and silently omitted
  `issue-dep` and `issue-note`; its only guard compared the generated formula
  against a second hand-written list in `im-029-homebrew.sh` that had declared
  13 of the 15 shipped skills since v2.0.0, so neither side was ever compared
  to the skills directory. The failure direction was the quiet one -- a formula
  naming a file the tarball lacks fails `brew install` loudly, while a tarball
  skill the formula omits installs nothing and fails nothing, and
  `<pkgshare>/skills/` is the only place `issue admin install-skills` reads
  from. `issue-note` is a mutating skill, so an agent-facing surface was
  silently absent with nothing red. The formula now installs the staged
  `skills` DIRECTORY, the way `lib` and `store-template` already were, so it
  names no skill and has no list to drift; every test-side skill name and
  count is derived from `.claude/skills/<name>-dev/`. (IM-264)
- `LICENSE` is now in the distribution tarball and installed under `doc/`. It
  was tracked from v3.1.0 and present in none of the three hand-maintained
  packaging lists while the formula declared `license "MIT"`, so a
  brew-installed `issue-mgmt` carried no license text. Both halves of that gap
  are closed structurally rather than by adding a fourth list entry: the `tar`
  include list is derived from the staging tree (sorted, so the archive stays
  byte-reproducible), making staged-but-untarred impossible, and the new
  build-time `scripts/check-tarball-sources` fails `make dist` when a path
  declared in `SOURCES` has no content-identical member in the built tarball --
  matching by sha256 rather than by path, so it survives the staging renames
  without a second copy of the rename rules. That assertion is the one that
  would have caught IM-145. (IM-264)
- `issue list` and `issue search` reported an unresolvable issue store by exiting
  1 with zero bytes on both streams -- indistinguishable from "matched nothing"
  under the grep convention those verbs follow, so an unconfigured store looked
  exactly like an empty one. All four enumeration reads (`list`, `search`,
  `index`, `ready`) now report an unusable store through one structured payload:
  `error=precondition-failed reason=store-unresolvable`, the same condition as a
  one-line JSON object under `--json`, exit 1, naming the path in `store=` when a
  root resolved but was absent. `index` previously emitted unbranchable prose and
  `ready` was already correct; they are now the same shape. Legacy `.issues/` mode
  is unaffected -- an existing corpus is still a usable corpus, and a genuine
  zero-result there remains a silent exit 1. (IM-253)
- `issue admin init-project` exited through an unhandled `FileNotFoundError`
  traceback when the resolved store root did not exist: it lazy-seeded
  `ISSUE-TEMPLATE.md` into the directory without first checking the directory was
  there, handing a caller a Python stack trace where a branchable payload was
  expected. It now refuses with the same structured payload as above, pointing at
  `issue admin init-store`. (IM-252)
- `issue admin init-project` no longer synthesizes `$HOME/issues-store` when its
  store-root prompt reads an empty line or EOF, and no longer persists that guess
  to `~/.config/issue-mgmt/config`. `issue admin init-project </dev/null` reached
  that built-in default by EOF and then failed inside it; `docs/requirements.md`
  `substrate.store-root-resolution` states that no built-in default path is
  shipped. A piped answer is still a real answer and is still accepted -- only an
  empty read refuses. (IM-252)
- User-facing messages from `issue ready` and `issue admin init-project` prefixed
  themselves with the retired flat binary names (`issue-ready:`,
  `init-issue-project:`) rather than the verb a caller can actually run. Both now
  name their current form. (IM-253, IM-252)
- `issue edit <id> --set status=done` told the caller to "use `transition-issue`
  to change status" -- a binary retired in v3.0.0. The guarded-field message is
  the one place the CLI hands a caller a command to run next, so an agent
  following it invoked something that no longer exists. It now names
  `issue transition`. (IM-254, IM-239)
- `issue admin selftest` returned a bare exit 1 with nothing on either stream
  when `git config --global` failed inside its temp HOME -- the one failure path
  in the smoke that did not name itself. It now fails by name like every other
  check. (IM-240)

## [v3.3.1] - 2026-08-14

### Changed
- Deleted the vestigial `specs/interchange/` directory -- reference scripts and a
  JSON schema describing the frontmatter-to-bd projection for the `beads` workflow
  engine retired in v2.11.0. bd is gone, nothing imported or shipped these
  artifacts (dev-tree only, excluded from the tarball), and the schema duplicated
  the frontmatter it described. The workflow-interface concept now lives only
  where it is authoritative: `docs/requirements.md` / `docs/spec.md` "Workflow
  engine (frontmatter-native)" (IM-233).
- Removed the dead sibling-subprocess reindex path (`resolve_reindex` /
  `run_reindex`, plus `tests/test_reindex.py`) from `lib/reindex.py`. Since the
  v3.0.0 consolidation every mutating verb regenerates INDEX.md in-process via
  `reindex_after_mutation`, and the flat `reindex-issues` binary is a tombstone
  stub, so nothing resolved or subprocessed a sibling regenerator anymore. Also
  corrected stale docstrings/comments (in `lib/reindex_core.py`,
  `lib/cli/admin_reindex.py`, `lib/frontmatter.py`, `lib/cli/admin_init_store.py`)
  that still asserted a live bash twin or a pending "WP7" cutover the v3.0.0
  consolidation already completed (IM-234).

### Packaging notes
- The Makefile migrated to release-mgmt template schema 18. Schema 17 adds a
  `strict-leaks` pre-publish gate to `release-github` (the public release fails
  closed if any personal-data/host token leaks), and schema 18 builds the
  released tarball from the `publish-source` scrub mirror, so the installable
  tarball's bytes and formula sha256 match the scrubbed public repo (RM-147 /
  DOUG-080).

## [v3.3.0] - 2026-08-08

### Changed
- `issue search` now matches an issue's **title** as well as its body, so an
  issue is found by what it is about even when its body is empty (the common
  case right after `issue create`) -- e.g. `issue search dry-run` finds an issue
  titled "add --dry-run flag". Previously the free-text query scanned the body
  only; the title (a frontmatter field) was reachable solely through the
  `--status`/`--type`/`--prefix` filters. The frontmatter filters and exit
  conventions are unchanged (IM-232).

### Added
- The `issue search --json` per-issue object gains a `title_match` boolean
  (true when the query hit the title), alongside the existing `body_matches`
  list; `--json title_match` is selectable in the gh-style field list. TSV
  output is unchanged (it already shows the title). New verification
  `tests/verification/search-issues.sh` title-matching section, plus the
  README Quickstart search step is now exercised by
  `tests/verification/im-231-quickstart.sh` so the documented flow can't
  silently break (IM-232).
