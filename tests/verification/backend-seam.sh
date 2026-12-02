#!/usr/bin/env bash
# backend-seam.sh -- pre-merge and post-publish verification for the
# backend interface (IM-302, phase-backend-seam).
#
# Every verb outside the local-only admin set reaches storage through
# lib/backend.py, with the local store as the only backend. This script
# proves the seam did not change what the verbs do:
#
#   [1] The mechanical boundary check (dev tree only): no handler imports
#       a storage module or does file I/O of its own.
#   [2] One full issue lifecycle in a throwaway store, driven only through
#       the CLI: every mutation makes exactly one commit with its stable
#       message, the working tree is clean after each, and every read
#       verb sees the result.
#   [3] The write guards that now run inside the backend's update: the
#       blocks-cycle refusal, the claim race, the stale generation, the
#       unchanged-since check, and the lock-timeout concurrent-edit.
#   [4] Legacy `.issues/` mode: the same interface serves an unmigrated
#       project.
#   [5] `--store` selects the backend's store on read and write verbs.
#
# Every store here is a `mktemp -d` throwaway; ISSUE_STORE_ROOT is unset
# so the operator's real store can never be the target.
#
# Run from the project root (dev tree), or with ISSUE_MGMT_BIN pointing
# at an installed build's bin directory:
#     tests/verification/backend-seam.sh

set -u
unset ISSUE_STORE_ROOT ISSUE_MGMT_NO_AUTOCOMMIT ISSUE_MGMT_ROOT

PROJECT_ROOT=$(cd "$(dirname "$0")/../.." && pwd)
. "$(dirname "$0")/lib.sh"
ISSUE="$ISSUE_MGMT_BIN/issue"

PASS=0
FAIL=0
pass() { echo "PASS: $*"; PASS=$((PASS+1)); }
fail() { echo "FAIL: $*"; FAIL=$((FAIL+1)); }

WORKDIR=$(mktemp -d -t backend-seam.XXXXXX)
trap 'rm -rf "$WORKDIR"' EXIT

mk_store() {
    local path="$WORKDIR/$1"
    mkdir -p "$path"
    git -C "$path" init -q
    git -C "$path" config user.email "$FIXTURE_EMAIL"
    git -C "$path" config user.name test
    printf 'proj:ZZ\n' > "$path/.repos"
    printf '.locks/\n' > "$path/.gitignore"
    git -C "$path" add .repos .gitignore
    git -C "$path" commit -q -m "init store"
    echo "$path"
}

head_subject() { git -C "$1" log -1 --format=%s; }
commit_count() { git -C "$1" rev-list --count HEAD; }
tree_clean() { [ -z "$(git -C "$1" status --porcelain)" ]; }
jget() { python3 -c 'import json,sys; d=json.load(sys.stdin); print(eval(sys.argv[1], {"d": d}))' "$1"; }

# mutate STORE EXPECTED_SUBJECT LABEL -- CMD...
# Run one mutating command; assert exit 0, exactly one new commit with the
# expected subject, and a clean working tree.
mutate() {
    local store="$1" want="$2" label="$3"; shift 4
    local before after subject
    before=$(commit_count "$store")
    if ! "$@" >"$WORKDIR/out" 2>"$WORKDIR/err"; then
        fail "$label: command failed: $(cat "$WORKDIR/err")"
        return
    fi
    after=$(commit_count "$store")
    subject=$(head_subject "$store")
    if [ $((after - before)) -eq 1 ] && [ "$subject" = "$want" ] \
            && tree_clean "$store"; then
        pass "$label: one commit '$subject', clean tree"
    else
        fail "$label: commits +$((after - before)), subject '$subject' (want '$want'), status: $(git -C "$store" status --porcelain | tr '\n' ' ')"
    fi
}

# refuse WANT_EXIT WANT_TEXT LABEL -- CMD...
# Run a command that must be refused; assert the exit code, the stderr
# text, and that no traceback escaped.
refuse() {
    local want_rc="$1" want_text="$2" label="$3"; shift 4
    local rc
    "$@" >"$WORKDIR/out" 2>"$WORKDIR/err"
    rc=$?
    if [ "$rc" -eq "$want_rc" ] && grep -q -- "$want_text" "$WORKDIR/err" \
            && ! grep -q Traceback "$WORKDIR/err"; then
        pass "$label: exit $rc, $want_text"
    else
        fail "$label: exit $rc (want $want_rc), stderr: $(cat "$WORKDIR/err")"
    fi
}

mkdir -p "$WORKDIR/elsewhere"
cd "$WORKDIR/elsewhere" || exit 1

# ---------------------------------------------------------------------------
echo
echo "[1] the boundary is checked mechanically"
if [ -f "$PROJECT_ROOT/tests/test_backend_seam.py" ]; then
    if (cd "$PROJECT_ROOT" && python3 -m unittest tests.test_backend_seam \
            >"$WORKDIR/seam.log" 2>&1); then
        pass "no handler reaches around the backend interface"
    else
        fail "seam check failed: $(tail -20 "$WORKDIR/seam.log")"
    fi
else
    echo "SKIP: tests/test_backend_seam.py is dev-tree only (installed build)"
fi

# ---------------------------------------------------------------------------
echo
echo "[2] one lifecycle through the interface, store mode"
S=$(mk_store store)
I() { "$ISSUE" "$@" --store "$S"; }

mutate "$S" "create ZZ-001" "create" -- \
    "$ISSUE" create "first issue" feature high --repo proj --store "$S" --json
mutate "$S" "create ZZ-002" "create (second id)" -- \
    "$ISSUE" create "second issue" bug low --repo proj --store "$S" --json
mutate "$S" "edit ZZ-001" "edit" -- \
    "$ISSUE" edit zz-1 --set priority=medium --store "$S" --json
mutate "$S" "note ZZ-001" "note" -- \
    "$ISSUE" note ZZ-001 "progress line" --store "$S" --json
mutate "$S" "dep ZZ-002" "dep add" -- \
    "$ISSUE" dep add ZZ-002 blocks:ZZ-001 --store "$S" --json
mutate "$S" "claim ZZ-001" "start (claim)" -- \
    "$ISSUE" start ZZ-001 --claim alice --branch feat-x --store "$S" --json
mutate "$S" "renew ZZ-001" "renew" -- \
    "$ISSUE" transition ZZ-001 --renew --lease-ttl 7200 --store "$S" --json
mutate "$S" "release ZZ-001" "release" -- \
    "$ISSUE" transition ZZ-001 --release --store "$S" --json
mutate "$S" "transition ZZ-001 blocked -- waiting" "block" -- \
    "$ISSUE" block ZZ-001 --reason waiting --store "$S" --json
mutate "$S" "transition ZZ-001 in-progress" "unblock" -- \
    "$ISSUE" unblock ZZ-001 --store "$S" --json
mutate "$S" "transition ZZ-001 done -- shipped" "complete" -- \
    "$ISSUE" complete ZZ-001 --summary shipped --store "$S" --json
mutate "$S" "transition ZZ-002 cancelled" "cancel" -- \
    "$ISSUE" cancel ZZ-002 --store "$S" --json

# Reads see what the writes left.
out=$(I show ZZ-001 --json 2>/dev/null)
if [ "$(echo "$out" | jget 'd["frontmatter"]["status"]')" = "done" ] \
        && [ "$(echo "$out" | jget 'd["frontmatter"]["priority"]')" = "medium" ] \
        && echo "$out" | grep -q "progress line"; then
    pass "show reads the edited, noted, completed issue"
else
    fail "show: $out"
fi
if [ "$(I list --status done --json 2>/dev/null | jget '[m["id"] for m in d]')" = "['ZZ-001']" ]; then
    pass "list filters by status"
else
    fail "list --status done: $(I list --status done --json 2>&1)"
fi
if [ "$(I search "progress line" --json 2>/dev/null | jget '[m["id"] for m in d]')" = "['ZZ-001']" ]; then
    pass "search finds the note text"
else
    fail "search: $(I search "progress line" --json 2>&1)"
fi
if I index --json 2>/dev/null | jget 'sum(g["count"] for g in d["groups"])' | grep -qx 2; then
    pass "index counts both issues"
else
    fail "index: $(I index --json 2>&1)"
fi
if [ "$(I dep list ZZ-002 2>/dev/null)" = "blocks:ZZ-001" ]; then
    pass "dep list reads the edge"
else
    fail "dep list: $(I dep list ZZ-002 2>&1)"
fi
n=$(I history show ZZ-001 --json 2>/dev/null | jget 'len(d["commits"])')
if [ "$n" -ge 8 ]; then
    pass "history show lists the issue's commits ($n)"
else
    fail "history show: $n commits"
fi
first=$(git -C "$S" log --format=%H --reverse -- ZZ/ZZ-001.md | head -1)
if I history at ZZ-001 --at "$first" 2>/dev/null | grep -q "priority: high"; then
    pass "history at reads the issue as first created"
else
    fail "history at: $(I history at ZZ-001 --at "$first" 2>&1 | head -5)"
fi
if I history search "progress line" --json 2>/dev/null | jget '[c["subject"] for c in d["commits"]]' | grep -q "note ZZ-001"; then
    pass "history search finds the commit that added the note"
else
    fail "history search: $(I history search "progress line" --json 2>&1)"
fi
if I history activity --since "" --json 2>/dev/null | jget 'sorted(a["id"] for a in d["issues"])' | grep -q "ZZ-001.*ZZ-002"; then
    pass "history activity groups commits by issue"
else
    fail "history activity: $(I history activity --since "" --json 2>&1)"
fi

# ready: a third issue blocked on an open one is filtered; unblocking it
# makes it ready.
I create "third" chore low --repo proj >/dev/null 2>&1
I create "fourth" chore low --repo proj >/dev/null 2>&1
I dep add ZZ-004 blocks:ZZ-003 >/dev/null 2>&1
if [ "$(I ready --json 2>/dev/null | jget '[r["id"] for r in d["ready"]]')" = "['ZZ-003']" ]; then
    pass "ready excludes the issue blocked on an open one"
else
    fail "ready: $(I ready --json 2>&1)"
fi
I complete ZZ-003 >/dev/null 2>&1
if [ "$(I ready --json 2>/dev/null | jget '[r["id"] for r in d["ready"]]')" = "['ZZ-004']" ]; then
    pass "ready includes it once the blocker is done"
else
    fail "ready after complete: $(I ready --json 2>&1)"
fi

# ---------------------------------------------------------------------------
echo
echo "[3] the write guards run inside the backend's update"
refuse 1 "dependency-cycle" "blocks cycle" -- \
    "$ISSUE" dep add ZZ-003 blocks:ZZ-004 --store "$S"
before=$(commit_count "$S")
I create "fifth" chore low --repo proj >/dev/null 2>&1
gen=$(I transition ZZ-005 --claim alice --json 2>/dev/null | jget 'd["claim_generation"]')
refuse 4 "lost-race" "second claimant loses the race" -- \
    "$ISSUE" transition ZZ-005 --claim bob --store "$S"
refuse 5 "stale-local-view" "stale claim generation" -- \
    "$ISSUE" edit ZZ-005 --set priority=high --claim-generation $((gen + 1)) --store "$S"
sha=$(git -C "$S" rev-parse HEAD)
I edit ZZ-005 --section Summary --replace "first text" >/dev/null 2>&1
refuse 3 "concurrent-edit" "section changed since the caller's read" -- \
    "$ISSUE" edit ZZ-005 --section Summary --replace "second text" \
        --if-unchanged-since "$sha" --store "$S"
python3 - "$S/ZZ/.locks/ZZ-005.lock" "$WORKDIR/held" <<'PY' &
import fcntl, sys, time, os
os.makedirs(os.path.dirname(sys.argv[1]), exist_ok=True)
fh = open(sys.argv[1], "a+")
fcntl.flock(fh, fcntl.LOCK_EX)
open(sys.argv[2], "w").close()
time.sleep(6)
PY
holder=$!
for _ in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20; do
    [ -f "$WORKDIR/held" ] && break
    python3 -c 'import time; time.sleep(0.1)'
done
refuse 3 "concurrent-edit" "held per-issue lock times out" -- \
    "$ISSUE" note ZZ-005 "blocked writer" --lock-timeout 0.5 --store "$S"
kill "$holder" 2>/dev/null
wait "$holder" 2>/dev/null
if tree_clean "$S" && ! grep -q "blocked writer\|second text" "$S/ZZ/ZZ-005.md"; then
    pass "refused writes left no change and a clean tree"
else
    fail "a refused write changed the store: $(git -C "$S" status --porcelain)"
fi

# ---------------------------------------------------------------------------
echo
echo "[4] legacy .issues/ mode through the same interface"
L="$WORKDIR/legacy"
mkdir -p "$L/.issues"
printf 'LG\n' > "$L/.issues/.prefix"
(
    cd "$L" || exit 1
    "$ISSUE" create "legacy issue" chore low --json >"$WORKDIR/lout" 2>"$WORKDIR/lerr" \
        && "$ISSUE" edit LG-001 --set priority=high >>"$WORKDIR/lout" 2>>"$WORKDIR/lerr" \
        && "$ISSUE" note lg-1 "legacy note" >>"$WORKDIR/lout" 2>>"$WORKDIR/lerr" \
        && "$ISSUE" start LG-001 --claim alice >>"$WORKDIR/lout" 2>>"$WORKDIR/lerr" \
        && "$ISSUE" complete LG-001 >>"$WORKDIR/lout" 2>>"$WORKDIR/lerr"
)
if [ $? -eq 0 ] && grep -q "status: done" "$L/.issues/LG-001.md" \
        && grep -q "priority: high" "$L/.issues/LG-001.md" \
        && grep -q "legacy note" "$L/.issues/LG-001.md" \
        && grep -q "LG-001" "$L/.issues/INDEX.md"; then
    pass "create, edit, note, start, complete in a legacy directory"
else
    fail "legacy lifecycle: $(cat "$WORKDIR/lerr")"
fi
if [ "$(cd "$L" && "$ISSUE" list --json 2>/dev/null | jget '[m["id"] for m in d]')" = "['LG-001']" ] \
        && (cd "$L" && "$ISSUE" show LG-001 2>/dev/null | grep -q "legacy note"); then
    pass "list and show read the legacy directory"
else
    fail "legacy reads: $(cd "$L" && "$ISSUE" list --json 2>&1)"
fi
refuse 1 "legacy-mode" "history refuses legacy mode" -- \
    sh -c "cd '$L' && '$ISSUE' history show LG-001"

# ---------------------------------------------------------------------------
echo
echo "[5] --store selects the store, over ISSUE_STORE_ROOT"
T=$(mk_store other)
"$ISSUE" create "other store issue" chore low --repo proj --store "$T" >/dev/null 2>&1
if [ "$(ISSUE_STORE_ROOT="$S" "$ISSUE" show ZZ-001 --store "$T" --json 2>/dev/null | jget 'd["frontmatter"]["title"]')" = "other store issue" ]; then
    pass "show --store reads the named store"
else
    fail "show --store: $(ISSUE_STORE_ROOT="$S" "$ISSUE" show ZZ-001 --store "$T" --json 2>&1)"
fi
ISSUE_STORE_ROOT="$S" "$ISSUE" edit ZZ-001 --set priority=high --store "$T" >/dev/null 2>&1
if [ "$(head_subject "$T")" = "edit ZZ-001" ] \
        && grep -q "priority: high" "$T/ZZ/ZZ-001.md" \
        && grep -q "priority: medium" "$S/ZZ/ZZ-001.md"; then
    pass "edit --store writes the named store and leaves the other alone"
else
    fail "edit --store: T='$(head_subject "$T")'"
fi

echo
echo "backend-seam: $PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
