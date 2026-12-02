"""The one expired-lease reaper: the scan, the locked per-issue reap, and the
post-pass reindex, shared by `issue admin reap` and the `start` / `ready`
auto-reap (IM-301).

The evidence review (design 2a "Reap amendment") found the reaper is
session-start *flow*, not admin: organic use stopped the day the
`/issue-start` skill stopped prompting it. So `issue start` and
`issue ready` run the reap automatically before they act
(``auto_reap``), while the manual `issue admin reap` override keeps its
own surface (`--dry-run`, exit codes, JSON) and drives the same
``scan_expired`` + ``reap_one`` pair. Before IM-301 the scan and the
per-issue reap were carried twice, once here and once in
``admin_reap.py``; now there is one copy, so a reaped issue is committed
with the identical `reap <id>` message on either path by construction.

What still differs between the two paths is deliberate and lives in the
callers: the manual reaper warns on stderr about an unreadable file and
stops on the first per-issue contract error (exit 3 on a lock timeout);
the auto-reap is best-effort -- it skips unreadable files silently,
swallows every per-issue failure (lock timeout, non-git store, commit
rejection), and never breaks the start/ready operation it precedes.

A reap is a mutation -- it stamps ``updated:`` and commits ``reap <id>``
-- so the INDEX rows it touches go stale unless the index is regenerated
(``cli.auto-reindex``). ``reindex_after_reap`` is that regeneration, kept
here so the manual (`issue admin reap`) and opportunistic (`issue ready`)
reap paths cannot drift: one pass, one index write, best-effort (IM-271).
`issue start` deliberately does NOT call it -- its own claim reindexes the
whole store immediately afterwards, which covers anything the reap
reclaimed.

Named with a leading underscore so the verb-discovery walk in
``lib/cli/__init__`` skips it (it declares no ``VERB``).
"""

from __future__ import annotations

import datetime

import backend
import frontmatter
import lease

NOTES_SECTION = "Implementation Notes"


def append_note_line(body_text, note):
    """Append one line to ## Implementation Notes (create if absent)."""
    if frontmatter.find_section(body_text, NOTES_SECTION) is None:
        if body_text and not body_text.endswith("\n"):
            body_text += "\n"
        if body_text and not body_text.endswith("\n\n"):
            body_text += "\n"
        body_text += f"## {NOTES_SECTION}\n"
    return frontmatter.edit_section(body_text, NOTES_SECTION, "append", note)


def scan_expired(be, prefixes, now, *, on_unreadable=None):
    """Unlocked scan pass: the issues whose claim is present and expired.

    Lists the backend's issues (``prefixes`` is a set, or None for
    everything it holds). An issue that cannot be read is skipped;
    ``on_unreadable(locator, exc)`` is called first when given (the manual
    reaper's stderr warning). Returns candidate dicts; ``reap_one``
    re-verifies each inside the write before clearing anything. Raises
    ``OSError`` when the store itself cannot be listed.
    """
    candidates = []
    for record in be.list(prefixes, on_unreadable=on_unreadable):
        fm_lines = record.fm_lines
        claim = lease.get_claim(fm_lines)
        if claim is None or lease.lease_is_active(fm_lines, now=now):
            continue
        try:
            generation = lease.get_claim_generation(fm_lines)
        except ValueError:
            generation = None
        candidates.append({
            "id": record.id,
            "assignee": claim.get("assignee"),
            "lease_until": lease.get_lease_until(fm_lines),
            "claim_generation": generation,
        })
    return candidates


def reap_one(be, issue_id, lock_timeout, now):
    """Re-verify expiry + clear claim + note + commit one issue.

    One ``backend.update``: the transform sees the record the write will
    replace, so a claim that was renewed, released, or re-claimed with a
    valid lease between the unlocked scan and the write is left alone
    (the reaper never touches a valid lease). Returns the reaped-claim
    record, or None when there was nothing to reap. The index is not
    regenerated here -- once per pass, by ``reindex_after_reap``.
    """
    today = datetime.date.today().isoformat()
    out = {}

    def transform(record):
        fm_lines, body_text = record.fm_lines, record.body
        claim = lease.get_claim(fm_lines)
        if claim is None or lease.lease_is_active(fm_lines, now=now):
            return None  # state moved between scan and write; leave it
        lease_until = lease.get_lease_until(fm_lines)
        try:
            generation = lease.get_claim_generation(fm_lines)
        except ValueError:
            generation = None
        body_text = append_note_line(
            body_text,
            f"{today}: claim: expired lease for {claim.get('assignee')} "
            f"reaped (lease_until {lease_until}, generation "
            f"{generation} preserved)",
        )
        lease.clear_claim(fm_lines)
        frontmatter.set_field(fm_lines, "updated", today)
        out["record"] = {
            "id": issue_id,
            "assignee": claim.get("assignee"),
            "lease_until": lease_until,
            "claim_generation": generation,
        }
        return fm_lines, body_text

    try:
        be.update(issue_id, transform, message=f"reap {issue_id}",
                  reindex=False, lock_timeout=lock_timeout)
    except backend.NotFound:
        return None
    return out.get("record")


def auto_reap(be, *, prefixes=None, lock_timeout=None):
    """Best-effort reap of every expired lease the backend holds.

    `prefixes` restricts the pass to those prefixes -- a set, or None for
    everything. It takes a set rather than one prefix because `ready`
    scopes by `--prefix PFX[,PFX...]` (IM-236) and reaps exactly the scope
    it is about to read; `start` passes the single prefix of the issue it
    is claiming. Returns the list of reaped records. Never raises: any
    per-issue failure is swallowed so the caller proceeds regardless. A
    missing store, or a legacy (unmigrated) tree, is a silent no-op.
    """
    try:
        if be.legacy or not be.available():
            return []
    except OSError:
        return []
    # A backend with no lease has nothing to reap, and the opportunistic
    # pass must not turn a read into a refusal (IM-304).
    if (backend.UNSUPPORTED in (backend.strength(be, "claim.lease"),
                                backend.strength(be, "write.conditional"))):
        return []
    now = lease.now_utc()
    reaped = []
    try:
        candidates = scan_expired(be, prefixes, now)
    except OSError:
        return reaped
    for c in candidates:
        try:
            record = reap_one(be, c["id"], lock_timeout, now)
        except Exception:
            # Best-effort: a lock timeout, non-git store, or commit
            # rejection must not break the start/ready op that follows.
            continue
        if record is not None:
            reaped.append(record)
    return reaped


def reindex_after_reap(be, *, to_stderr: bool = False) -> None:
    """Best-effort whole-store INDEX regeneration after a reap pass.

    Called ONCE per pass, never per reclaimed issue: the regenerator is
    whole-store, so N calls would be N redundant index writes under the
    index lock. Honors ``ISSUE_MGMT_NO_AUTOCOMMIT`` the way every other
    mutating verb does (an outer mutation owns the commit, so the index is
    written bare). The backend's reindex swallows its own failures, which
    is what keeps the opportunistic reap from ever failing the start/ready
    operation it precedes.
    """
    be.reindex(notices_to_stderr=to_stderr)
