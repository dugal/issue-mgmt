#!/usr/bin/env bash
# Verification script for inbound edge views (IM-348, IM-354): every
# dependency edge is visible from its target.
#
# Exercises, against a throwaway store:
#   - `issue show` on a target prints a Children block (parent-child edges
#     pointing at it) and a Referenced by block (the other kinds)
#   - whole-issue `--json` carries `children` and `referenced_by`
#   - `issue list --references ID` returns every issue with an edge to ID,
#     of any kind; `--references KIND:ID` narrows to one kind
#   - an issue with no inbound edges shows neither block
#
# Run from the project root:
#     tests/verification/inbound-edges.sh

set -u

PROJECT_ROOT=$(cd "$(dirname "$0")/../.." && pwd)
. "$(dirname "$0")/lib.sh"
ISSUE="$ISSUE_MGMT_BIN/issue"

PASS=0
FAIL=0
pass() { echo "PASS: $*"; PASS=$((PASS+1)); }
fail() { echo "FAIL: $*"; FAIL=$((FAIL+1)); }
assert_eq() {
    if [ "$1" = "$2" ]; then pass "$3 ($2)"; else fail "$3: expected '$1', got '$2'"; fi
}
assert_contains() {
    if echo "$2" | grep -qF -- "$1"; then
        pass "$3 (contains '$1')"
    else
        fail "$3: '$1' not found in:"
        echo "$2" | sed 's/^/  | /'
    fi
}
assert_not_contains() {
    if echo "$2" | grep -qF -- "$1"; then
        fail "$3: '$1' should not appear in:"
        echo "$2" | sed 's/^/  | /'
    else
        pass "$3 (does not contain '$1')"
    fi
}

TMPDIR_ROOT=$(mktemp -d -t inbound-edges-verify.XXXXXX)
trap 'rm -rf "$TMPDIR_ROOT"' EXIT
STORE="$TMPDIR_ROOT/store"
# Pin the store: never read or write the operator's store.
export ISSUE_STORE_ROOT="$STORE"

make_issue() {
    # make_issue <id> [<kind>:<target>...]
    local id=$1
    shift
    local pfx=${id%%-*}
    mkdir -p "$STORE/$pfx"
    {
        echo "---"
        echo "id: $id"
        echo "title: \"Sample $id\""
        echo "type: chore"
        echo "status: open"
        echo "priority: medium"
        echo "created: 2026-12-08"
        echo "updated: 2026-12-08"
        if [ $# -gt 0 ]; then
            echo "depends_on:"
            for e in "$@"; do
                echo "  - to: ${e#*:}"
                echo "    type: ${e%%:*}"
            done
        fi
        echo "---"
        echo ""
        echo "## Summary"
        echo ""
        echo "Body for $id."
    } > "$STORE/$pfx/$id.md"
}

# EE-001 is the target. EE-002 is its child, EE-003 relates to it, and
# EE-004 (another prefix) was discovered from it. EE-005 has no edge.
make_issue EE-001
make_issue EE-002 parent-child:EE-001
make_issue EE-003 related:EE-001
make_issue FF-001 discovered-from:EE-001
make_issue EE-005

echo "[show] target with inbound edges"
OUT=$("$ISSUE" show EE-001 2>&1)
# COVERS: workflow.inbound-edges
assert_contains "Children" "$OUT" "show prints a Children block"
assert_contains "EE-002" "$OUT" "Children lists the parent-child child"
assert_contains "Referenced by" "$OUT" "show prints a Referenced by block"
assert_contains "EE-003" "$OUT" "Referenced by lists the related edge"
assert_contains "FF-001" "$OUT" "Referenced by lists a cross-prefix edge"

echo
echo "[show --json] target with inbound edges"
JSON=$("$ISSUE" show EE-001 --json 2>/dev/null)
# COVERS: workflow.inbound-edges
KEYS=$(echo "$JSON" | python3 -c '
import json, sys
d = json.load(sys.stdin)
d = d[0] if isinstance(d, list) else d
c = sorted(x["id"] for x in d.get("children", []))
r = sorted(x["id"] for x in d.get("referenced_by", []))
print(",".join(c) + "|" + ",".join(r))' 2>&1)
assert_eq "EE-002|EE-003,FF-001" "$KEYS" "--json children | referenced_by ids"

echo
echo "[show] issue with no inbound edges"
OUT=$("$ISSUE" show EE-005 2>&1)
assert_not_contains "Children" "$OUT" "no Children block when empty"
assert_not_contains "Referenced by" "$OUT" "no Referenced by block when empty"

echo
echo "[list --references]"
OUT=$("$ISSUE" list --references EE-001 2>&1)
# COVERS: workflow.inbound-edges
for id in EE-002 EE-003 FF-001; do
    assert_contains "$id" "$OUT" "--references EE-001 finds $id"
done
assert_not_contains "EE-005" "$OUT" "--references EE-001 omits an issue with no edge"

OUT=$("$ISSUE" list --references related:EE-001 2>&1)
# COVERS: workflow.inbound-edges
assert_contains "EE-003" "$OUT" "--references related:EE-001 finds the related edge"
assert_not_contains "EE-002" "$OUT" "--references related:EE-001 omits the parent-child edge"
assert_not_contains "FF-001" "$OUT" "--references related:EE-001 omits the discovered-from edge"

echo
echo "Summary: $PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
