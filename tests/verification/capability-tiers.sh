#!/usr/bin/env bash
# capability-tiers.sh -- pre-merge and post-publish verification for the
# capability-tiered backend contract (IM-304, phase-backend-seam).
#
#   [1] The discovery read, through the real CLI: `issue capabilities`
#       names every capability, the local store declares each one
#       enforced, the text and --json forms agree, field selection
#       projects, and the read answers with no usable store.
#   [2] The advisory report on the local store: every verb that can need
#       a named capability carries `advisory: []` under --json.
#   [3] The reworded P2 reaches a scaffolded store's README and LAYOUT.
#   [4] (dev tree only) The refusal and the advisory report against a
#       test backend that declares gaps: tests/test_capabilities.py.
#
# Every store here is a `mktemp -d` throwaway; ISSUE_STORE_ROOT is unset
# so the operator's real store can never be the target.
#
# Run from the project root (dev tree), or with ISSUE_MGMT_BIN pointing
# at an installed build's bin directory:
#     tests/verification/capability-tiers.sh

set -u
unset ISSUE_STORE_ROOT ISSUE_MGMT_NO_AUTOCOMMIT ISSUE_MGMT_ROOT

PROJECT_ROOT=$(cd "$(dirname "$0")/../.." && pwd)
. "$(dirname "$0")/lib.sh"
ISSUE="$ISSUE_MGMT_BIN/issue"

PASS=0
FAIL=0
pass() { echo "PASS: $*"; PASS=$((PASS+1)); }
fail() { echo "FAIL: $*"; FAIL=$((FAIL+1)); }

WORKDIR=$(mktemp -d -t capability-tiers.XXXXXX)
trap 'rm -rf "$WORKDIR"' EXIT

STORE="$WORKDIR/store"
mkdir -p "$STORE" "$WORKDIR/elsewhere" "$WORKDIR/nostore"
git -C "$STORE" init -q
git -C "$STORE" config user.email "$FIXTURE_EMAIL"
git -C "$STORE" config user.name test
printf 'proj:ZZ\n' > "$STORE/.repos"
printf '.locks/\n' > "$STORE/.gitignore"
git -C "$STORE" add .repos .gitignore
git -C "$STORE" commit -q -m "init store"

run() { ( cd "$WORKDIR/elsewhere" && "$ISSUE" "$@" --store "$STORE" ); }
jget() { python3 -c 'import json,sys; d=json.load(sys.stdin); print(eval(sys.argv[1], {"d": d}))' "$1"; }

EXPECTED="write.conditional claim.lease deps.blocks deps.parent-child deps.related deps.discovered-from state.blocked history.log history.at history.search body.sections"

echo "[1] discovery read"

# COVERS: backend.capability-tiers
TEXT=$(run capabilities); RC=$?
[ "$RC" -eq 0 ] && pass "capabilities exits 0" || fail "capabilities exit $RC"
NAMES=$(printf '%s\n' "$TEXT" | cut -f1 | tr '\n' ' ' | sed 's/ $//')
[ "$NAMES" = "$EXPECTED" ] \
    && pass "text lists every capability in table order" \
    || fail "text capability list: $NAMES"
STRENGTHS=$(printf '%s\n' "$TEXT" | cut -f2 | sort -u | tr '\n' ' ' | sed 's/ $//')
# COVERS: backend.capability-tiers
[ "$STRENGTHS" = "enforced" ] \
    && pass "local store declares every capability enforced" \
    || fail "local strengths: $STRENGTHS"

JSON=$(run capabilities --json)
[ "$(printf '%s' "$JSON" | jget 'd["backend"]')" = "local" ] \
    && pass "--json names the backend" || fail "--json backend"
[ "$(printf '%s' "$JSON" | jget 'd["store"]')" = "$STORE" ] \
    && pass "--json store is the store root" || fail "--json store"
JNAMES=$(printf '%s' "$JSON" | jget '" ".join(r["capability"] for r in d["capabilities"])')
[ "$JNAMES" = "$EXPECTED" ] \
    && pass "--json and text list the same capabilities" \
    || fail "--json capability list: $JNAMES"
KEYS=$(run capabilities --json strength,capability \
    | jget '",".join(sorted({",".join(r) for r in d["capabilities"]}))')
[ "$KEYS" = "strength,capability" ] \
    && pass "field selection projects each row, in order" \
    || fail "field selection keys: $KEYS"
ERR=$(run capabilities --json nope 2>&1 >/dev/null); RC=$?
[ "$RC" -eq 2 ] && printf '%s' "$ERR" | grep -q '"reason":"bad-json-field"' \
    && pass "unknown field is a branchable usage error" \
    || fail "unknown field: rc=$RC $ERR"

# COVERS: backend.capability-tiers
OUT=$( cd "$WORKDIR/nostore" && "$ISSUE" capabilities --json ); RC=$?
[ "$RC" -eq 0 ] && [ "$(printf '%s' "$OUT" | jget 'd["backend"]')" = "local" ] \
    && pass "answerable with no usable store" \
    || fail "no-store read: rc=$RC"

echo "[2] advisory key on the local store"

run create "first probe" feature high --repo proj >/dev/null
run create "second probe" bug low --repo proj >/dev/null

advisory_empty() {
    local label="$1"; shift
    local out
    out=$(run "$@" --json 2>/dev/null)
    # COVERS: backend.capability-tiers
    if [ "$(printf '%s' "$out" | jget '(d[0] if isinstance(d, list) else d)["advisory"]')" = "[]" ]; then
        pass "$label carries advisory: []"
    else
        fail "$label advisory: $out"
    fi
}

advisory_empty "edit" edit ZZ-001 --set priority=low
advisory_empty "note" note ZZ-001 "a note"
advisory_empty "dep add" dep add ZZ-002 blocks:ZZ-001
advisory_empty "dep list" dep list ZZ-002
advisory_empty "show" show ZZ-001
advisory_empty "show --section" show ZZ-001 --section Summary
advisory_empty "create --set-section" create "third probe" bug low --repo proj --set-section "Summary=Pitch."
advisory_empty "ready" ready
advisory_empty "start" start ZZ-001 --claim actor-a
advisory_empty "transition --renew" transition ZZ-001 --renew
advisory_empty "block" block ZZ-001 --reason waiting
advisory_empty "unblock" unblock ZZ-001
advisory_empty "complete" complete ZZ-001
advisory_empty "cancel" cancel ZZ-002
advisory_empty "admin reap" admin reap
advisory_empty "history show" history show ZZ-001
advisory_empty "history at" history at ZZ-001 --at HEAD
advisory_empty "history search" history search probe
advisory_empty "history activity" history activity --since ""

echo "[3] reworded P2 in a scaffolded store"

NEW="$WORKDIR/new-store"
( cd "$WORKDIR/elsewhere" && "$ISSUE" admin init-store --store "$NEW" >/dev/null 2>&1 )
for f in README.md LAYOUT.md; do
    # COVERS: principles.p2
    if grep -q "strongest precondition it can provide" "$NEW/$f" \
        && grep -q "never reports a guarantee the backend cannot give" "$NEW/$f"; then
        pass "$f carries the reworded P2"
    else
        fail "$f lacks the reworded P2"
    fi
done

echo "[4] refusal and advisory against a backend that declares gaps"

if [ -f "$PROJECT_ROOT/tests/test_capabilities.py" ] \
    && [ "$ISSUE_MGMT_BIN" = "$PROJECT_ROOT/scripts" ]; then
    # COVERS: backend.capability-tiers
    if ( cd "$PROJECT_ROOT" && python3 -m unittest tests.test_capabilities ) \
        >"$WORKDIR/unit.log" 2>&1; then
        pass "tests/test_capabilities.py (refusal + advisory, gap backend)"
    else
        fail "tests/test_capabilities.py"; tail -20 "$WORKDIR/unit.log"
    fi
else
    echo "SKIP: gap-backend tests run from the dev tree only"
fi

echo
echo "capability-tiers: $PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
