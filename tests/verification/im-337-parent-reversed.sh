#!/usr/bin/env bash
# Verification script for IM-337 -- `--parent` does not silently under-report
# a family whose parent-child edges were recorded in reverse (the parent
# carrying edges to its children, against the direction contract).
#
# Exercises, on each of `issue list`, `issue search ""`, and `issue ready`:
#   - reversed family: result is the contract's answer (empty), and stderr
#     names the reversed edges and the `issue dep` fix
#   - mixed family: contract-direction children are listed; only the
#     reversed-only edge is named; a mutual edge is not
#   - normal family: no notice
#   - --json stdout stays parseable JSON (the notice is stderr only)
#
# Run from the project root:
#     tests/verification/im-337-parent-reversed.sh

set -u

PROJECT_ROOT=$(cd "$(dirname "$0")/../.." && pwd)
. "$(dirname "$0")/lib.sh"
ISSUE="$ISSUE_MGMT_BIN/issue"

PASS=0
FAIL=0

pass() { echo "PASS: $*"; PASS=$((PASS+1)); }
fail() { echo "FAIL: $*"; FAIL=$((FAIL+1)); }

assert_eq() {
    if [ "$1" = "$2" ]; then
        pass "$3 ($2)"
    else
        fail "$3: expected '$1', got '$2'"
    fi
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

TMPDIR_ROOT=$(mktemp -d -t im-337-verify.XXXXXX)
trap 'rm -rf "$TMPDIR_ROOT"' EXIT
STORE="$TMPDIR_ROOT/store"
# Pin the store: never read or write the operator's store.
export ISSUE_STORE_ROOT="$STORE"

make_issue() {
    # make_issue <id> [<parent-child target>...]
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
        echo "created: 2026-12-03"
        echo "updated: 2026-12-03"
        if [ $# -gt 0 ]; then
            echo "depends_on:"
            for t in "$@"; do
                echo "  - to: $t"
                echo "    type: parent-child"
            done
        fi
        echo "---"
        echo ""
        echo "## Summary"
        echo ""
        echo "Body for $id."
    } > "$STORE/$pfx/$id.md"
}

# Reversed family: RR-001 carries the edges.
make_issue RR-001 RR-002 RR-003
make_issue RR-002
make_issue RR-003
# Mixed family: MM-002 contract child, MM-003 reversed-only, MM-004 mutual.
make_issue MM-001 MM-003 MM-004
make_issue MM-002 MM-001
make_issue MM-003
make_issue MM-004 MM-001
# Normal family.
make_issue NN-001
make_issue NN-002 NN-001

run_verb() {
    # run_verb <verb> <parent>; sets OUT, ERR, RC
    local verb=$1 parent=$2
    if [ "$verb" = "search" ]; then
        "$ISSUE" search "" --json id --parent "$parent" \
            > "$TMPDIR_ROOT/out" 2> "$TMPDIR_ROOT/err"
    else
        "$ISSUE" "$verb" --json id --parent "$parent" \
            > "$TMPDIR_ROOT/out" 2> "$TMPDIR_ROOT/err"
    fi
    RC=$?
    OUT=$(cat "$TMPDIR_ROOT/out")
    ERR=$(cat "$TMPDIR_ROOT/err")
}

json_ok() {
    python3 -c 'import json,sys; json.load(sys.stdin)' < "$TMPDIR_ROOT/out"
}

for VERB in list search ready; do
    echo
    echo "[$VERB] reversed family"
    run_verb "$VERB" RR-001
    # COVERS: workflow.parent-child-direction
    assert_eq "1" "$RC" "$VERB --parent RR-001 exits 1 (no contract children)"
    assert_contains "note: --parent RR-001:" "$ERR" "$VERB names the reversed parent on stderr"
    assert_contains "RR-002, RR-003" "$ERR" "$VERB names every reversed target"
    assert_contains "issue dep add RR-002 parent-child:RR-001" "$ERR" "$VERB names the issue dep fix"
    if json_ok; then pass "$VERB --json stdout still parses"; else fail "$VERB --json stdout does not parse"; fi
    assert_not_contains "note:" "$OUT" "$VERB keeps the notice off stdout"

    echo
    echo "[$VERB] mixed family"
    run_verb "$VERB" MM-001
    # COVERS: workflow.parent-child-direction
    assert_eq "0" "$RC" "$VERB --parent MM-001 exits 0"
    assert_contains "MM-002" "$OUT" "$VERB lists the contract-direction child"
    assert_contains "MM-004" "$OUT" "$VERB lists the mutual child"
    assert_contains "edge(s) to MM-003;" "$ERR" "$VERB names only the reversed-only edge"

    echo
    echo "[$VERB] normal family"
    run_verb "$VERB" NN-001
    assert_eq "0" "$RC" "$VERB --parent NN-001 exits 0"
    assert_contains "NN-002" "$OUT" "$VERB lists the child"
    assert_not_contains "note:" "$ERR" "$VERB is silent for a contract-direction family"
done

echo
echo "Summary: $PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
