#!/usr/bin/env bash
# Verification script for IM-346: one claim identity per worker, and
# session state that resolves from every worktree of the repo.
#
# The skills are prompt files, so this script runs the bash blocks they
# document -- extracted verbatim from share/issue-mgmt/skills/, with only
# the `<id>` placeholder and the ACTOR_ARG value filled in -- against the
# branch CLI and a throwaway store:
#
#   (a) actor resolution: --actor, then ISSUE_ACTOR, then claude-code-<ppid>
#   (b) two actors in one process are fenced: B's claim on A's issue exits 4
#   (c) a claim recorded from the primary tree supplies --claim-generation to
#       a /issue-complete run from a linked worktree (exit 0, issue done)
#   (d) a sibling actor's run finds no record of that claim: no generation,
#       so it cannot borrow the claimant's guard
#   (e) a stale record (claim reclaimed since) is refused with exit 5
#
# Run from the project root:
#     tests/verification/im-346-session-identity.sh

set -u

# Hard-isolate from the caller's real store and actor.
unset ISSUE_STORE_ROOT
unset ISSUE_ACTOR

PROJECT_ROOT=$(cd "$(dirname "$0")/../.." && pwd)
. "$(dirname "$0")/lib.sh"
TRANSITION="$(resolve_cli transition-issue)"
SHOW="$(resolve_cli issue-show)"
SKILLS="$PROJECT_ROOT/share/issue-mgmt/skills"

PASS=0
FAIL=0
pass() { echo "PASS: $*"; PASS=$((PASS+1)); }
fail() { echo "FAIL: $*"; FAIL=$((FAIL+1)); }
assert_eq() {
    if [ "$1" = "$2" ]; then pass "$3 ($2)"; else fail "$3: expected '$1', got '$2'"; fi
}

WORKDIR="$(mktemp -d -t im-346-identity.XXXXXX)"
trap 'rm -rf "$WORKDIR"' EXIT

# --- throwaway store --------------------------------------------------------
STORE="$WORKDIR/store"
mkdir -p "$STORE/TS"
for n in 001 002; do
    cat > "$STORE/TS/TS-$n.md" <<EOF
---
id: TS-$n
title: "Fixture TS-$n"
type: chore
status: open
priority: medium
created: 2026-12-07
updated: 2026-12-07
branch: ""
tags: []
---

## Summary

Fixture.

## Implementation Notes

EOF
done
( cd "$STORE" && git init -q . && git -c user.name=t -c user.email="$FIXTURE_EMAIL" add -A \
    && git -c user.name=t -c user.email="$FIXTURE_EMAIL" commit -qm fixture )
export ISSUE_STORE_ROOT="$STORE"
export GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL="$FIXTURE_EMAIL"
export GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL="$FIXTURE_EMAIL"

# --- a project repo with a linked worktree ---------------------------------
PRIMARY="$WORKDIR/project"
LINKED="$WORKDIR/project-linked"
git init -q "$PRIMARY"
git -C "$PRIMARY" commit -q --allow-empty -m init
git -C "$PRIMARY" worktree add -q "$LINKED" -b side

# skill_block <skill> <marker> -- the first ```bash fence at or after the
# line containing <marker>, verbatim.
skill_block() {
    python3 - "$SKILLS/$1.md" "$2" <<'PY'
import sys
lines = open(sys.argv[1]).read().split("\n")
start = next(i for i, l in enumerate(lines) if sys.argv[2] in l)
i = next(j for j in range(start, len(lines)) if lines[j].strip() == "```bash")
k = next(j for j in range(i + 1, len(lines)) if lines[j].strip() == "```")
print("\n".join(lines[i + 1:k]))
PY
}

# fill <block> <id> <actor-arg> -- substitute the two placeholders.
fill() {
    printf '%s\n' "$1" | sed -e "s/<id>/$2/g" \
        -e "s/^ACTOR_ARG=\"\".*/ACTOR_ARG=\"$3\"/"
}

IDENTITY=$(skill_block issue-start "## Session identity and state")
PERSIST=$(skill_block issue-start "**Step 4 -- persist session state.**")
COMPLETE_GUARD=$(skill_block issue-complete "First read the claim generation")

# run_in <dir> <script> -- run a filled block in bash from <dir>.
run_in() { ( cd "$1" && bash -c "$2" ); }

echo "== (a) actor resolution order =="
# COVERS: dist.skills-session-identity
OUT=$(ISSUE_ACTOR=env-actor run_in "$PRIMARY" "$(fill "$IDENTITY" X flag-actor)"$'\necho "$ACTOR"')
assert_eq flag-actor "$OUT" "(a) --actor wins over ISSUE_ACTOR"
OUT=$(ISSUE_ACTOR=env-actor run_in "$PRIMARY" "$(fill "$IDENTITY" X "")"$'\necho "$ACTOR"')
assert_eq env-actor "$OUT" "(a) ISSUE_ACTOR used without --actor"
OUT=$(run_in "$PRIMARY" "$(fill "$IDENTITY" X "")"$'\necho "$ACTOR"')
case "$OUT" in
    claude-code-[0-9]*) pass "(a) default is claude-code-<ppid> ($OUT)" ;;
    *) fail "(a) default actor: got '$OUT'" ;;
esac

echo "== (b) two actors in one process are fenced =="
# COVERS: dist.skills-session-identity
ACTOR_A="claude-code-$$.TS-001"
ACTOR_B="claude-code-$$.TS-002"
CLAIM_JSON=$("$TRANSITION" TS-001 --claim "$ACTOR_A" --json --no-reindex 2>/dev/null)
assert_eq 0 "$?" "(b) actor A claims TS-001"
"$TRANSITION" TS-001 --claim "$ACTOR_B" --json --no-reindex >/dev/null 2>&1
assert_eq 4 "$?" "(b) actor B's claim on TS-001 exits 4 (lost-race)"

echo "== (c) claim recorded in the primary tree guards a linked-tree completion =="
# COVERS: dist.skills-session-identity
# /issue-start step 4, run from the primary tree, as actor A.
run_in "$PRIMARY" "$(fill "$IDENTITY" TS-001 "$ACTOR_A")
CLAIM_JSON='$CLAIM_JSON'
$(printf '%s\n' "$PERSIST" | sed -e 's/<id>/TS-001/g')"
STATE_FILE="$PRIMARY/.git/issue-mgmt-sessions/$ACTOR_A.json"
if [ -f "$STATE_FILE" ]; then
    pass "(c) state written under the git common dir, keyed by actor"
else
    fail "(c) no state file at $STATE_FILE"
fi
# /issue-complete's guard block, run from the linked worktree, as actor A.
GUARD_OUT=$(run_in "$LINKED" "$(fill "$COMPLETE_GUARD" TS-001 "$ACTOR_A")"$'\necho "$GUARD"' 2>/dev/null)
assert_eq "--claim-generation 1" "$GUARD_OUT" "(c) linked worktree reads the primary tree's generation"
"$TRANSITION" TS-001 done $GUARD_OUT --json --no-reindex >/dev/null 2>&1
assert_eq 0 "$?" "(c) guarded completion from the linked worktree exits 0"
STATUS=$("$SHOW" TS-001 --frontmatter --json | python3 -c 'import json,sys; print(json.load(sys.stdin)["frontmatter"]["status"])')
assert_eq done "$STATUS" "(c) TS-001 is done"

echo "== (d) a sibling actor cannot borrow the claimant's generation =="
# COVERS: dist.skills-session-identity
CLAIM_JSON_2=$("$TRANSITION" TS-002 --claim "$ACTOR_A" --json --no-reindex 2>/dev/null)
ERR=$(run_in "$LINKED" "$(fill "$COMPLETE_GUARD" TS-002 "$ACTOR_B")"$'\necho "GUARD=$GUARD"' 2>&1)
GUARD_B=$(printf '%s\n' "$ERR" | sed -n 's/^GUARD=//p')
assert_eq "" "$GUARD_B" "(d) actor B's state has no record for A's claim"

echo "== (e) a stale record is refused =="
# COVERS: dist.skills-session-identity
# Release A's claim on TS-002 and re-claim as B: A's recorded generation is now behind.
run_in "$PRIMARY" "$(fill "$IDENTITY" TS-002 "$ACTOR_A")
CLAIM_JSON='$CLAIM_JSON_2'
$(printf '%s\n' "$PERSIST" | sed -e 's/<id>/TS-002/g')"
"$TRANSITION" TS-002 --release --no-reindex >/dev/null 2>&1
"$TRANSITION" TS-002 --claim "$ACTOR_B" --json --no-reindex >/dev/null 2>&1
GUARD_A=$(run_in "$LINKED" "$(fill "$COMPLETE_GUARD" TS-002 "$ACTOR_A")"$'\necho "$GUARD"' 2>/dev/null)
"$TRANSITION" TS-002 done $GUARD_A --json --no-reindex >/dev/null 2>&1
assert_eq 5 "$?" "(e) completion on a stale record exits 5 (stale-local-view)"

echo
echo "RESULT: $PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ] || exit 1
exit 0
