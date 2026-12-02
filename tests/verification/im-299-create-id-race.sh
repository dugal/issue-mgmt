#!/usr/bin/env bash
# im-299-create-id-race.sh -- pre-merge verification for IM-299.
#
# `issue create` must allocate its id and write its file under one lock,
# and the write must be atomic and exclusive-create, so concurrent
# creates in one prefix never pick the same id and never overwrite each
# other's file (P2: multi-session concurrency is the baseline).
#
# Checks:
#   [1] N concurrent `issue create` calls against one prefix in a
#       throwaway store: N distinct ids, N files, every title present
#       exactly once (no lost file), N `create <id>` commits, clean tree.
#   [2] A holder of the per-prefix id-allocation lock makes a contending
#       create lose with exit 3 `concurrent-edit` (structured stderr, no
#       traceback, no file written) -- deterministic proof that allocation
#       sits under the lock, independent of scheduler timing.
#
# Every store here is a `mktemp -d` throwaway; ISSUE_STORE_ROOT is unset
# so the operator's real store can never be the target.
#
# Run from the project root:
#     tests/verification/im-299-create-id-race.sh

set -u
unset ISSUE_STORE_ROOT

PROJECT_ROOT=$(cd "$(dirname "$0")/../.." && pwd)
. "$(dirname "$0")/lib.sh"
ISSUE="$ISSUE_MGMT_BIN/issue"
CONCURRENCY_PY="$PROJECT_ROOT/lib/concurrency.py"

N="${IM299_N:-16}"

PASS=0
FAIL=0
pass() { echo "PASS: $*"; PASS=$((PASS+1)); }
fail() { echo "FAIL: $*"; FAIL=$((FAIL+1)); }

WORKDIR=$(mktemp -d -t im299-verify.XXXXXX)
trap 'rm -rf "$WORKDIR"' EXIT

mk_store() {
    local path="$WORKDIR/$1"
    mkdir -p "$path"
    git -C "$path" init -q
    git -C "$path" config user.email "$FIXTURE_EMAIL"
    git -C "$path" config user.name test
    printf 'proj:IM\n' > "$path/.repos"
    git -C "$path" add .repos
    git -C "$path" commit -q -m "init store"
    echo "$path"
}

# ---------------------------------------------------------------------------
echo
echo "[1] $N concurrent creates in one prefix"
STORE=$(mk_store store1)
OUT="$WORKDIR/out1"
mkdir -p "$OUT"
GO="$WORKDIR/go1"

i=1
while [ "$i" -le "$N" ]; do
    (
        # Barrier: every child spins until the go file appears, so the
        # whole batch races rather than trickling in.
        while [ ! -e "$GO" ]; do sleep 0.01; done
        cd "$WORKDIR" && "$ISSUE" create --store "$STORE" --repo proj \
            --lock-timeout 120 --json "Race title $i" chore low \
            > "$OUT/$i.json" 2> "$OUT/$i.err"
        echo $? > "$OUT/$i.rc"
    ) &
    i=$((i+1))
done
touch "$GO"
wait

nonzero=0
tracebacks=0
i=1
while [ "$i" -le "$N" ]; do
    rc=$(cat "$OUT/$i.rc" 2>/dev/null || echo missing)
    [ "$rc" = "0" ] || nonzero=$((nonzero+1))
    grep -q "Traceback" "$OUT/$i.err" && tracebacks=$((tracebacks+1))
    i=$((i+1))
done
# COVERS: principles.p2
[ "$nonzero" -eq 0 ] && pass "all $N creates exited 0" \
    || fail "$nonzero of $N creates exited non-zero (see stderr below)"
[ "$tracebacks" -eq 0 ] && pass "no create exited through a traceback" \
    || fail "$tracebacks create(s) printed a traceback"

ids_reported=$(cat "$OUT"/*.json 2>/dev/null \
    | python3 -c 'import sys,json
for line in sys.stdin:
    line=line.strip()
    if line: print(json.loads(line)["id"])' | sort)
n_reported=$(printf '%s\n' "$ids_reported" | grep -c . )
n_unique=$(printf '%s\n' "$ids_reported" | grep . | sort -u | wc -l | tr -d ' ')
dups=$(printf '%s\n' "$ids_reported" | grep . | uniq -d | tr '\n' ' ')
# COVERS: concurrency.primitives
[ "$n_unique" -eq "$N" ] && [ "$n_reported" -eq "$N" ] \
    && pass "$N distinct ids reported" \
    || fail "ids reported=$n_reported unique=$n_unique duplicated: ${dups:-none}"

n_files=$(ls "$STORE/IM/" | grep -c '^IM-[0-9]*\.md$')
[ "$n_files" -eq "$N" ] && pass "$N issue files on disk" \
    || fail "expected $N issue files, found $n_files (lost file)"

lost=""
i=1
while [ "$i" -le "$N" ]; do
    hits=$(grep -l "^title: \"\{0,1\}Race title $i\"\{0,1\}$" "$STORE"/IM/IM-*.md 2>/dev/null | wc -l | tr -d ' ')
    [ "$hits" -eq 1 ] || lost="$lost $i(x$hits)"
    i=$((i+1))
done
[ -z "$lost" ] && pass "every title present in exactly one file" \
    || fail "titles missing or duplicated on disk:$lost"

# COVERS: concurrency.auto-commit-per-mutation
n_commits=$(git -C "$STORE" log --format=%s | grep -c '^create IM-')
n_commit_ids=$(git -C "$STORE" log --format=%s | grep '^create IM-' | sort -u | wc -l | tr -d ' ')
[ "$n_commits" -eq "$N" ] && [ "$n_commit_ids" -eq "$N" ] \
    && pass "$N distinct 'create <id>' commits" \
    || fail "create commits=$n_commits distinct=$n_commit_ids (expected $N)"

dirty=$(git -C "$STORE" status --porcelain | grep -v '\.locks/' )
[ -z "$dirty" ] && pass "store working tree clean" \
    || fail "store left dirty: $dirty"

if [ "$FAIL" -gt 0 ]; then
    echo "--- reported ids ---"; printf '%s\n' "$ids_reported" | tr '\n' ' '; echo
    echo "--- files ---"; ls "$STORE/IM/" | tr '\n' ' '; echo
    for f in "$OUT"/*.err; do
        body=$(grep -v '^Reindexed' "$f" | head -5)
        [ -n "$body" ] && { echo "--- $(basename "$f") ---"; echo "$body"; }
    done
fi

# ---------------------------------------------------------------------------
echo
echo "[2] held id-allocation lock -> contending create loses with exit 3"
STORE2=$(mk_store store2)
LOCK=$(cd "$PROJECT_ROOT/lib" && python3 -c \
    'import sys, concurrency; print(concurrency.create_lock_path(sys.argv[1]))' \
    "$STORE2/IM" 2>/dev/null)
if [ -z "$LOCK" ]; then
    fail "concurrency.create_lock_path is not defined (no id-allocation lock)"
else
    HELD="$WORKDIR/held2"
    python3 "$CONCURRENCY_PY" flock-run "$LOCK" --timeout 10 -- \
        sh -c "touch '$HELD'; sleep 4" &
    holder=$!
    end=$((SECONDS + 10))
    while [ ! -e "$HELD" ] && [ "$SECONDS" -lt "$end" ]; do sleep 0.05; done
    out=$(cd "$WORKDIR" && "$ISSUE" create --store "$STORE2" --repo proj \
        --lock-timeout 0.3 --json "Loser" chore low 2>&1 >/dev/null)
    rc=$?
    wait "$holder" 2>/dev/null
    # COVERS: concurrency.exit-17
    [ "$rc" -eq 3 ] && pass "contending create exits 3 under a held lock" \
        || fail "expected exit 3, got $rc: $out"
    printf '%s' "$out" | grep -q '"error": *"concurrent-edit"\|concurrent-edit' \
        && pass "loser stderr names concurrent-edit" \
        || fail "loser stderr lacks concurrent-edit: $out"
    printf '%s' "$out" | grep -q Traceback \
        && fail "loser printed a traceback" || pass "loser printed no traceback"
    ls "$STORE2/IM/"IM-*.md >/dev/null 2>&1 \
        && fail "loser wrote an issue file" || pass "loser wrote no issue file"
    # And once the holder is gone the same create succeeds.
    (cd "$WORKDIR" && "$ISSUE" create --store "$STORE2" --repo proj \
        "Winner" chore low >/dev/null 2>&1)
    [ -f "$STORE2/IM/IM-001.md" ] && pass "create succeeds once the lock frees" \
        || fail "create after lock release did not produce IM-001"
fi

echo
echo "Summary: $PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
