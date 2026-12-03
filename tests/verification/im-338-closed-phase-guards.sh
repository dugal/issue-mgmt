#!/usr/bin/env bash
# Verification script for IM-338: closed-phase membership guards.
#
#   1. A parent-child edge to a done/cancelled issue of type phase is
#      refused on `issue dep add` and `issue edit --add-dep`
#      (exit 1, reason=closed-phase), including from another prefix.
#   2. Closing an issue of type phase that has active parent-child
#      children is refused on complete / cancel / transition
#      (exit 1, reason=open-children) unless --allow-open-children.
#
# Every mutation runs against a throwaway store pinned by
# ISSUE_STORE_ROOT; the operator's store is never touched.
#
# Run from the project root:
#     tests/verification/im-338-closed-phase-guards.sh

set -u

PROJECT_ROOT=$(cd "$(dirname "$0")/../.." && pwd)
. "$(dirname "$0")/lib.sh"
ISSUE="$ISSUE_MGMT_BIN/issue"

PASS=0
FAIL=0

pass() { echo "PASS: $*"; PASS=$((PASS+1)); }
fail() { echo "FAIL: $*"; FAIL=$((FAIL+1)); }

expect() {
    # expect RC NEEDLE LABEL -- the last command's rc and stderr ($OUT)
    if [ "$RC" = "$1" ] && { [ -z "$2" ] || printf '%s' "$OUT" | grep -qF -- "$2"; }; then
        pass "$3"
    else
        fail "$3: expected rc=$1 + '$2', got rc=$RC: $OUT"
    fi
}

WORKDIR="$(mktemp -d -t im-338.XXXXXX)"
trap 'rm -rf "$WORKDIR"' EXIT
STORE="$WORKDIR/store"
export ISSUE_STORE_ROOT="$STORE"

mk() {
    # mk ID TYPE STATUS [PARENT]
    local pfx="${1%%-*}"
    mkdir -p "$STORE/$pfx"
    {
        printf -- '---\nid: %s\ntitle: "Issue %s"\ntype: %s\nstatus: %s\n' \
            "$1" "$1" "$2" "$3"
        printf 'priority: medium\ncreated: 2026-12-01\nupdated: 2026-12-01\n'
        if [ -n "${4:-}" ]; then
            printf 'depends_on:\n  - to: %s\n    type: parent-child\n' "$4"
        fi
        printf -- '---\n\n## Summary\n\nBody.\n'
    } > "$STORE/$pfx/$1.md"
}

mk AA-001 phase done
mk AA-002 phase cancelled
mk AA-003 phase in-progress
mk AA-004 chore open AA-003
mk BB-001 bug in-progress AA-003
mk AA-005 chore open
git -C "$STORE" init -q
git -C "$STORE" config user.email "$FIXTURE_EMAIL"
git -C "$STORE" config user.name test
git -C "$STORE" add -A
git -C "$STORE" commit -qm init

run() { OUT=$("$ISSUE" "$@" 2>&1 >/dev/null); RC=$?; }

echo "=== join guard ==="
# COVERS: workflow.closed-phase-guards
run dep add AA-005 parent-child:AA-001
expect 1 "reason=closed-phase" "dep add to a done phase is refused"
run edit AA-005 --add-dep parent-child:AA-002
expect 1 "phase_status=cancelled" "edit --add-dep to a cancelled phase is refused"
# COVERS: workflow.closed-phase-guards
run dep add BB-001 parent-child:AA-001
expect 1 "phase=AA-001" "a cross-prefix child joining a closed phase is refused"
run dep add AA-005 parent-child:AA-003
expect 0 "" "joining an open phase is accepted"

echo "=== close guard ==="
# COVERS: workflow.closed-phase-guards
run complete AA-003
expect 1 "children=AA-004:open,AA-005:open,BB-001:in-progress" \
    "complete lists active children across prefixes"
run cancel AA-003
expect 1 "reason=open-children" "cancel is refused the same way"
run transition AA-003 done
expect 1 "reason=open-children" "the transition primitive is refused too"
# COVERS: workflow.closed-phase-guards
run complete AA-003 --allow-open-children
expect 0 "" "--allow-open-children closes the phase"
if grep -qF "with active children (--allow-open-children): AA-004 (open)" \
        "$STORE/AA/AA-003.md"; then
    pass "the override closure is recorded in Implementation Notes"
else
    fail "the override closure note is missing"
fi

echo
echo "Summary: $PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
