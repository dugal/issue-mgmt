"""backend_local -- the local markdown store behind the backend interface.

The reference backend (see ``lib/backend.py``): every capability at full
strength. It serves both local layouts -- the central store
(``<store>/<PREFIX>/<ID>.md``, git-managed) and a legacy in-repo
``.issues/`` directory (``store_root`` None).

This module owns what the verb handlers used to do by hand around every
write: the per-issue lock, the snapshot taken before the read, the
verify-unchanged check, the atomic write, the INDEX regeneration, and the
store commit (with its catchup sweep). The sequence is unchanged; it now
exists once.

Stdlib only; imports nothing from ``lib/cli/``.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

import backend
import concurrency
import errors
import frontmatter
import history
import idresolve
import reindex
import storeresolve
import storescan


def _no_autocommit():
    """True when ``ISSUE_MGMT_NO_AUTOCOMMIT`` hands the commit to an outer
    mutation: writes land on disk and nothing here commits."""
    return bool(os.environ.get("ISSUE_MGMT_NO_AUTOCOMMIT"))


class LocalBackend(backend.Backend):
    """Issues as markdown files on this machine.

    ``store_root`` is the central store, or None for a legacy
    ``.issues/`` directory; ``anchor`` is the project's ``.issues/``
    directory. Both are local facts a handler may show the user but never
    needs to operate on.
    """

    name = "local"

    def __init__(self, store_root, anchor):
        self.store_root = Path(store_root) if store_root is not None else None
        self.anchor = Path(anchor) if anchor is not None else None

    @classmethod
    def open(cls, anchor=None, cli_store=None):
        if anchor is None:
            anchor = storeresolve.find_project_anchor()
        return cls(storeresolve.resolve_store_root(anchor, cli_store), anchor)

    @property
    def resolved_store_root(self):
        """The store root with symlinks followed -- the path the history
        verbs run git in and report. None in legacy mode."""
        if self.store_root is None:
            return None
        return self.store_root.expanduser().resolve()

    @property
    def legacy(self):
        """True for a legacy ``.issues/`` directory (no central store)."""
        return self.store_root is None

    def available(self, *, legacy_ok=False):
        """True when there is a corpus to read: the store directory
        exists, or -- for verbs that serve legacy mode -- the ``.issues/``
        directory does."""
        if self.store_root is not None:
            return self.store_root.is_dir()
        return bool(legacy_ok and self.anchor is not None
                    and self.anchor.is_dir())

    # -- discovery ---------------------------------------------------------

    def capabilities(self):
        return {name: backend.ENFORCED for name in backend.CAPABILITIES}

    def scopes(self):
        return idresolve._known_prefixes(self.store_root, self.anchor)

    def has_scope(self, scope):
        return self._scope_dir(scope).is_dir()

    def registered_scope(self, repo_name):
        """``repo_name``'s prefix from ``<store>/.repos``, or None."""
        if self.store_root is None:
            return None
        registry = self.store_root / ".repos"
        if not registry.is_file():
            return None
        for raw in registry.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or ":" not in line:
                continue
            name, _, prefix = line.partition(":")
            if name.strip() == repo_name:
                return prefix.strip()
        return None

    def declared_scope(self):
        """The project's ``.issues/.prefix`` value (stripped; possibly
        empty), or None when the file does not exist."""
        if self.anchor is None:
            return None
        prefix_file = self.anchor / ".prefix"
        if not prefix_file.is_file():
            return None
        return prefix_file.read_text(encoding="utf-8").strip()

    def store_label(self):
        """The store root, or -- in legacy mode -- the absolute
        ``.issues/`` directory. The issue file is
        ``<store>/<prefix>/<id>.md`` in store mode and ``<store>/<id>.md``
        in legacy mode."""
        if self.store_root is not None:
            return storeresolve.store_display(self.store_root)
        if self.anchor is None:
            return None
        return os.path.abspath(str(self.anchor))

    # -- paths (local internals) ---------------------------------------------

    def _paths(self, issue_id, *, emit_note=None):
        return idresolve.resolve_issue_paths(
            issue_id, self.store_root, self.anchor, emit_note=emit_note
        )

    def _scope_dir(self, scope):
        """The directory holding ``scope``'s issue files."""
        if self.store_root is None:
            return self.anchor
        return self.store_root / scope

    def _rel(self, path):
        """``path`` relative to the store root, for git."""
        return Path(path).resolve().relative_to(self.store_root.resolve())

    def _reindex(self, *, suppress_commit, to_stderr):
        reindex.reindex_after_mutation(
            self.store_root, self.anchor,
            suppress_commit=suppress_commit, to_stderr=to_stderr,
        )

    # -- reads ---------------------------------------------------------------

    def resolve(self, raw_id, *, emit_note=None):
        res = self._paths(raw_id, emit_note=emit_note)
        return backend.Resolved(
            res.canonical_id, res.prefix, res.normalized,
            res.issue_file.is_file(), res.issue_file,
        )

    def get(self, issue_id):
        path = self._paths(issue_id).issue_file
        snapshot = concurrency.capture_state(path)
        if snapshot.is_absent():
            raise backend.NotFound(issue_id, path)
        fm_lines, body = frontmatter.read_issue(path)
        return backend.Record(path.stem, fm_lines, body, snapshot, path)

    def list(self, scopes=None, statuses=None, types=None, *,
             on_unreadable=None):
        for path in storescan.iter_issue_files(
            self.store_root, scopes, anchor=self.anchor
        ):
            try:
                fm_lines, body = frontmatter.read_issue(path)
            except (OSError, ValueError) as e:
                if on_unreadable is not None:
                    on_unreadable(path, e)
                continue
            if statuses is not None and \
                    frontmatter.get_field(fm_lines, "status") not in statuses:
                continue
            if types is not None and \
                    frontmatter.get_field(fm_lines, "type") not in types:
                continue
            yield backend.Record(path.stem, fm_lines, body, None, path)

    # -- writes --------------------------------------------------------------

    def template(self, scope):
        root = Path(__file__).resolve().parents[1]
        candidates = []
        if self.store_root is not None:
            candidates.append(self.store_root / scope / "ISSUE-TEMPLATE.md")
            candidates.append(self.store_root / "ISSUE-TEMPLATE.md")
        candidates.append(root / "share" / "issue-mgmt" / "ISSUE-TEMPLATE.md")
        candidates.append(root / "ISSUE-TEMPLATE.md")
        for cand in candidates:
            if cand.is_file():
                return cand.read_text(encoding="utf-8")
        return None

    def _next_id(self, issues_dir, scope):
        max_n = 0
        num_re = re.compile(rf"^{re.escape(scope)}-(\d+)$")
        for f in issues_dir.glob(f"{scope}-*.md"):
            m = num_re.match(f.stem)
            if m:
                max_n = max(max_n, int(m.group(1)))
        return f"{scope}-{max_n + 1:03d}"

    def create(self, scope, render, *, message=None, reindex=True,
               lock_timeout=None, notices_to_stderr=False, on_written=None):
        if lock_timeout is None:
            lock_timeout = concurrency.DEFAULT_LOCK_TIMEOUT
        issues_dir = self._scope_dir(scope)
        if self.store_root is not None:
            issues_dir.mkdir(parents=True, exist_ok=True)
        no_autocommit = _no_autocommit()
        autocommit = self.store_root is not None and not no_autocommit

        # Id allocation and the write happen under ONE per-scope create
        # lock, taken outside the store commit lock, and the write is
        # exclusive-create: two concurrent creates can neither pick the
        # same id nor overwrite each other.
        with concurrency.create_lock(issues_dir, timeout=lock_timeout):
            issue_id = self._next_id(issues_dir, scope)
            path = issues_dir / f"{issue_id}.md"
            content = render(issue_id)
            created = backend.Created(issue_id, scope, path)

            def write(*, suppress_commit):
                try:
                    concurrency.atomic_create(path, content)
                except FileExistsError:
                    # Only a writer that bypasses the create lock (a hand
                    # edit) can land here.
                    raise errors.ConcurrentEdit(
                        "issue file appeared during allocation",
                        resource=str(path),
                    )
                if on_written is not None:
                    on_written(created)
                if reindex:
                    self._reindex(suppress_commit=suppress_commit,
                                  to_stderr=notices_to_stderr)

            if autocommit:
                commit_paths = [
                    f"{scope}/{path.name}", f"{scope}/INDEX.md", "INDEX.md",
                ]
                msg = message(issue_id) if message else f"create {issue_id}"
                with concurrency.store_mutation(
                    self.store_root, commit_paths, msg,
                    lock_timeout=lock_timeout,
                ):
                    write(suppress_commit=True)
            else:
                write(suppress_commit=no_autocommit)
        return created

    def update(self, issue_id, transform, *, message, reindex=True,
               lock_timeout=None, notices_to_stderr=False):
        """See ``backend.Backend.update``.

        The INDEX files ride in this change's commit exactly when it
        regenerates them (``reindex``); otherwise the commit holds the
        issue file alone.
        """
        if lock_timeout is None:
            lock_timeout = concurrency.DEFAULT_LOCK_TIMEOUT
        res = self._paths(issue_id)
        path = res.issue_file
        with concurrency.flock_acquire(
            res.lock_path, timeout=lock_timeout, resource=str(path)
        ):
            snapshot = concurrency.capture_state(path)
            if snapshot.is_absent():
                raise backend.NotFound(res.canonical_id, path)
            fm_lines, body = frontmatter.read_issue(path)
            record = backend.Record(
                res.canonical_id, fm_lines, body, snapshot, path
            )
            out = transform(record)
            if out is None:
                return False
            new_fm, new_body = out
            new_text = frontmatter.serialize_issue(new_fm, new_body)

            def write(*, suppress_commit):
                # Hand-edit detection: someone (or some non-locking tool)
                # touched the file between the snapshot and now.
                concurrency.verify_unchanged(
                    path, snapshot, resource=str(path)
                )
                concurrency.atomic_write(path, new_text)
                if reindex:
                    self._reindex(suppress_commit=suppress_commit,
                                  to_stderr=notices_to_stderr)

            no_autocommit = _no_autocommit()
            if self.store_root is not None and not no_autocommit:
                commit_paths = [self._rel(path)]
                if reindex:
                    commit_paths += [
                        Path(res.prefix) / "INDEX.md", Path("INDEX.md"),
                    ]
                with concurrency.store_mutation(
                    self.store_root, commit_paths, message
                ):
                    write(suppress_commit=True)
            else:
                write(suppress_commit=no_autocommit)
        return True

    def reindex(self, *, notices_to_stderr=False):
        """Regenerate the INDEX once, outside any single update (the
        reaper's once-per-pass regeneration). Best-effort."""
        self._reindex(suppress_commit=_no_autocommit(),
                      to_stderr=notices_to_stderr)

    # -- history -------------------------------------------------------------

    def _history_root(self):
        if self.store_root is None:
            raise history.HistoryError(
                "history needs a store; this project is in legacy mode"
            )
        return self.resolved_store_root

    def history_log(self, issue_id, limit=None):
        return history.git_log(
            self._history_root(), history.rel_path_for(issue_id), limit=limit
        )

    def history_ref(self, at):
        return history.resolve_ref(self._history_root(), at)

    def history_at(self, issue_id, revision):
        return history.git_show(
            self._history_root(), revision, history.rel_path_for(issue_id)
        )

    def read_at(self, issue_id, ref):
        path = self._paths(issue_id).issue_file
        return concurrency.git_show(self.store_root, ref, self._rel(path))

    def history_search(self, term, scopes=None, since=None):
        return history.git_pickaxe(
            self._history_root(), term, prefixes=scopes, since=since
        )

    def activity(self, since=None, scopes=None, limit=None):
        return history.git_activity(
            self._history_root(), since=since, prefixes=scopes, limit=limit
        )
