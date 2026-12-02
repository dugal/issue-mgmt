#!/usr/bin/env bash
# im-303-backend-descriptor.sh -- pre-merge verification for IM-303.
#
# The per-repo backend descriptor `.issues/.backend` (one line,
# `<backend>:<locator>`) joins the one store-resolution chain in
# lib/storeresolve.py:
#
#     --store -> ISSUE_STORE_ROOT -> .backend -> .migrated-to-store
#     (read as fs:<payload>) -> legacy .issues/
#
#   [1] An `fs:` descriptor routes reads and writes to its store.
#   [2] The descriptor outranks the sentinel.
#   [3] ISSUE_STORE_ROOT and --store outrank the descriptor.
#   [4] An empty or malformed descriptor is refused as corrupt routing
#       state: exit 1, reason=corrupt-backend-descriptor, the file named.
#   [5] An unknown scheme is refused naming the backend: exit 1,
#       reason=unknown-backend backend=<scheme>; one-line JSON under --json.
#   [6] A sentinel-only project resolves exactly as before.
#   [7] `admin snapshot`'s walk-up honors the descriptor too.
#
# Every store is a `mktemp -d` throwaway; ISSUE_STORE_ROOT is unset so the
# operator's real store can never be the target.
#
# Run from the project root:
#   tests/verification/im-303-backend-descriptor.sh

set -u
unset ISSUE_STORE_ROOT ISSUE_MGMT_NO_AUTOCOMMIT ISSUE_MGMT_ROOT

PROJECT_ROOT=$(cd "$(dirname "$0")/../.." && pwd)
. "$(dirname "$0")/lib.sh"
ISSUE="$ISSUE_MGMT_BIN/issue"

PASS=0
FAIL=0
pass() { echo "PASS: $*"; PASS=$((PASS+1)); }
fail() { echo "FAIL: $*"; FAIL=$((FAIL+1)); }

WORKDIR=$(mktemp -d -t im-303.XXXXXX)
trap 'rm -rf "$WORKDIR"' EXIT
WORKDIR=$(cd "$WORKDIR" && pwd -P)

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

A=$(mk_store store-a)
B=$(mk_store store-b)

PROJ="$WORKDIR/proj"
mkdir -p "$PROJ/.issues"
printf 'ZZ\n' > "$PROJ/.issues/.prefix"
DESC="$PROJ/.issues/.backend"
SENT="$PROJ/.issues/.migrated-to-store"
cd "$PROJ" || exit 1

# ids STORE -- the ids `issue list` reports when resolution picks the store.
ids() { "$ISSUE" list --json "$@" 2>/dev/null \
    | python3 -c 'import json,sys; print(" ".join(r["id"] for r in json.load(sys.stdin)))'; }

# Seed one distinguishable issue in each store (via --store, which needs
# no project routing).
"$ISSUE" create "lives in A" feature low --repo proj --store "$A" >/dev/null 2>&1
"$ISSUE" create "lives in B" feature low --repo proj --store "$B" >/dev/null 2>&1
"$ISSUE" create "second in B" feature low --repo proj --store "$B" >/dev/null 2>&1
# A holds ZZ-001; B holds ZZ-001 and ZZ-002.

# ---------------------------------------------------------------------------
echo
echo "[1] an fs: descriptor routes to its store"
printf 'fs:%s\n' "$A" > "$DESC"
got=$(ids)
# COVERS: substrate.store-root-resolution
# COVERS: backend.routing
[ "$got" = "ZZ-001" ] \
    && pass "list reads store A through the descriptor" \
    || fail "list via descriptor returned [$got], want [ZZ-001]"
"$ISSUE" create "via descriptor" bug low --repo proj >/dev/null 2>"$WORKDIR/err" \
    && [ -f "$A/ZZ/ZZ-002.md" ] && [ ! -f "$B/ZZ/ZZ-003.md" ] \
    && pass "create writes into store A through the descriptor" \
    || fail "create via descriptor: $(cat "$WORKDIR/err")"

# ---------------------------------------------------------------------------
echo
echo "[2] the descriptor outranks the sentinel"
printf '%s\n' "$B" > "$SENT"
got=$(ids)
# COVERS: substrate.store-root-resolution
[ "$got" = "ZZ-001 ZZ-002" ] && grep -q "via descriptor" "$A/ZZ/ZZ-002.md" \
    && "$ISSUE" show ZZ-002 2>/dev/null | grep -q "via descriptor" \
    && pass "descriptor (A) wins over sentinel (B)" \
    || fail "descriptor vs sentinel: list [$got]"

# ---------------------------------------------------------------------------
echo
echo "[3] ISSUE_STORE_ROOT and --store outrank the descriptor"
"$ISSUE" create "env wins" bug low --repo proj --store "$B" >/dev/null 2>&1
# B now holds ZZ-001..ZZ-003; A holds ZZ-001..ZZ-002.
got=$(ISSUE_STORE_ROOT="$B" ids)
# COVERS: substrate.store-root-resolution
[ "$got" = "ZZ-001 ZZ-002 ZZ-003" ] \
    && pass "ISSUE_STORE_ROOT (B) outranks the descriptor (A)" \
    || fail "env vs descriptor: list [$got]"
got=$(ids --store "$B")
[ "$got" = "ZZ-001 ZZ-002 ZZ-003" ] \
    && pass "--store (B) outranks the descriptor (A)" \
    || fail "--store vs descriptor: list [$got]"
printf 'github:owner/repo\n' > "$DESC"
got=$(ISSUE_STORE_ROOT="$B" ids)
[ "$got" = "ZZ-001 ZZ-002 ZZ-003" ] \
    && pass "env leg short-circuits an unusable descriptor" \
    || fail "env leg did not short-circuit the unknown backend: [$got]"

# ---------------------------------------------------------------------------
echo
echo "[4] an empty or malformed descriptor is corrupt routing state"
for content in "" "   " "no-scheme-here" "fs:" "FS:/x" "fs:/a
fs:/b"; do
    printf '%s\n' "$content" > "$DESC"
    "$ISSUE" show ZZ-001 >"$WORKDIR/out" 2>"$WORKDIR/err"; rc=$?
    label=$(printf '%s' "$content" | tr '\n' '|')
    # COVERS: substrate.store-root-resolution
    if [ "$rc" -eq 1 ] \
            && grep -q 'error=precondition-failed' "$WORKDIR/err" \
            && grep -q 'reason=corrupt-backend-descriptor' "$WORKDIR/err" \
            && grep -q "descriptor=$DESC" "$WORKDIR/err" \
            && ! grep -q Traceback "$WORKDIR/err" \
            && [ ! -s "$WORKDIR/out" ]; then
        pass "descriptor [$label] refused: exit 1, corrupt-backend-descriptor, file named"
    else
        fail "descriptor [$label]: exit $rc, stderr: $(cat "$WORKDIR/err")"
    fi
done
: > "$DESC"
"$ISSUE" list --json >/dev/null 2>"$WORKDIR/err"; rc=$?
python3 - "$WORKDIR/err" "$DESC" <<'PY' && [ "$rc" -eq 1 ] \
    && pass "empty descriptor under --json: one-line JSON, reason=corrupt-backend-descriptor" \
    || fail "empty descriptor --json: exit $rc, stderr: $(cat "$WORKDIR/err")"
import json, sys
text = open(sys.argv[1]).read().strip()
assert "\n" not in text, text
obj = json.loads(text)
assert obj["exit"] == 1 and obj["error"] == "precondition-failed", obj
assert obj["reason"] == "corrupt-backend-descriptor", obj
assert obj["descriptor"] == sys.argv[2], obj
PY

# ---------------------------------------------------------------------------
echo
echo "[5] an unknown backend scheme is refused naming the backend"
printf 'github:owner/repo\n' > "$DESC"
"$ISSUE" show ZZ-001 >"$WORKDIR/out" 2>"$WORKDIR/err"; rc=$?
# COVERS: substrate.store-root-resolution
# COVERS: backend.routing
if [ "$rc" -eq 1 ] \
        && grep -q 'reason=unknown-backend' "$WORKDIR/err" \
        && grep -q 'backend=github' "$WORKDIR/err" \
        && grep -q "descriptor=$DESC" "$WORKDIR/err" \
        && ! grep -q Traceback "$WORKDIR/err"; then
    pass "show refuses github: exit 1, reason=unknown-backend backend=github"
else
    fail "unknown backend: exit $rc, stderr: $(cat "$WORKDIR/err")"
fi
"$ISSUE" create "nope" bug low --repo proj --json >"$WORKDIR/out" 2>"$WORKDIR/err"; rc=$?
python3 - "$WORKDIR/err" <<'PY' && [ "$rc" -eq 1 ] && [ ! -s "$WORKDIR/out" ] \
    && pass "create --json refuses github: one-line JSON naming the backend" \
    || fail "unknown backend --json: exit $rc, stderr: $(cat "$WORKDIR/err")"
import json, sys
text = open(sys.argv[1]).read().strip()
assert "\n" not in text, text
obj = json.loads(text)
assert obj["exit"] == 1, obj
assert obj["reason"] == "unknown-backend", obj
assert obj["backend"] == "github", obj
assert obj["known"] == "fs", obj
PY
[ ! -f "$A/ZZ/ZZ-003.md" ] && [ ! -f "$B/ZZ/ZZ-004.md" ] \
    && pass "the refused create wrote nothing to either store" \
    || fail "the refused create wrote an issue file"

# ---------------------------------------------------------------------------
echo
echo "[6] a sentinel-only project resolves exactly as before"
rm -f "$DESC"
got=$(ids)
# COVERS: substrate.store-root-resolution
# COVERS: backend.routing
[ "$got" = "ZZ-001 ZZ-002 ZZ-003" ] \
    && pass "sentinel-only project reads store B" \
    || fail "sentinel-only: list [$got]"
: > "$SENT"
"$ISSUE" show ZZ-001 >/dev/null 2>"$WORKDIR/err"; rc=$?
[ "$rc" -eq 1 ] && grep -q 'reason=corrupt-sentinel' "$WORKDIR/err" \
    && pass "empty sentinel still refused as corrupt-sentinel (IM-294 unchanged)" \
    || fail "empty sentinel: exit $rc, stderr: $(cat "$WORKDIR/err")"
rm -f "$SENT"
"$ISSUE" show ZZ-001 >/dev/null 2>"$WORKDIR/err"; rc=$?
[ "$rc" -ne 0 ] && ! grep -q 'reason=corrupt' "$WORKDIR/err" \
    && pass "neither file: legacy mode, no routing refusal (exit $rc)" \
    || fail "neither file: exit $rc, stderr: $(cat "$WORKDIR/err")"

# ---------------------------------------------------------------------------
echo
echo "[7] admin snapshot's walk-up honors the descriptor"
mkdir -p "$PROJ/sub/dir"
printf 'fs:%s\n' "$A" > "$DESC"
printf 'stray\n' > "$A/stray.txt"
out=$(cd "$PROJ/sub/dir" && HOME="$WORKDIR/home" "$ISSUE" admin snapshot --json 2>"$WORKDIR/err"); rc=$?
store=$(printf '%s' "$out" | python3 -c 'import json,sys; print(json.load(sys.stdin)["store"])' 2>/dev/null)
[ "$rc" -eq 0 ] && [ "$store" = "$A" ] \
    && pass "snapshot from a subdirectory resolves store A via the descriptor" \
    || fail "snapshot via descriptor: exit $rc, store [$store], stderr: $(cat "$WORKDIR/err")"
printf 'jira:PROJ\n' > "$DESC"
(cd "$PROJ/sub/dir" && HOME="$WORKDIR/home" "$ISSUE" admin snapshot) >/dev/null 2>"$WORKDIR/err"; rc=$?
[ "$rc" -eq 1 ] && grep -q 'reason=unknown-backend' "$WORKDIR/err" \
        && grep -q 'backend=jira' "$WORKDIR/err" \
    && pass "snapshot refuses an unknown backend rather than walking past it" \
    || fail "snapshot unknown backend: exit $rc, stderr: $(cat "$WORKDIR/err")"

echo
echo "im-303-backend-descriptor: $PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
