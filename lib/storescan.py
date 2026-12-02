"""storescan -- the one whole-store issue-file enumerator (IM-301, IM-308).

Every verb that reads "every issue in scope" walks the store through this
module: `search` / `list` / `index` (via ``search.search``), `ready`'s sweep,
the reaper (manual `issue admin reap` and the opportunistic `start` /
`ready` reap), and the INDEX regenerator.

There is ONE definition of the issue set (IM-308), so every consumer --
and the backend interface's `list` operation -- sees the same files:

- Store mode: ``<store>/<PREFIX>/<PREFIX>-<digits>.md``. The directory
  name matches the prefix grammar, the file stem matches the id grammar,
  and the stem's prefix equals the directory it sits in.
- Legacy mode: ``<anchor>/<PREFIX>-<digits>.md`` -- any id-shaped stem,
  since one legacy directory may hold more than one prefix.

Everything else is not an issue: ``INDEX.md``, templates
(``ISSUE-TEMPLATE.md``, any ``*-TEMPLATE`` stem), stray markdown, an id
filed under another prefix's directory, and any file in a directory whose
name is not a prefix. The walk is always sorted (directories, then files).

IM-301 merged four hand-rolled walks into this module but kept each
consumer's own selection predicate, because they disagreed and unifying
them was a behavior change; IM-308 made that change.

Stdlib only; imports nothing from ``lib/cli/``.
"""

from __future__ import annotations

from pathlib import Path

import idresolve

PREFIX_RE = idresolve.PREFIX_RE
ID_RE = idresolve.ID_RE


def is_issue_file(path, owner=None) -> bool:
    """True when ``path`` is named like an issue file.

    The stem must match the id grammar. When ``owner`` (a prefix) is
    given, the stem's prefix must equal it -- the store-mode rule that an
    issue lives in its own prefix directory.
    """
    m = ID_RE.match(Path(path).stem)
    if not m:
        return False
    return owner is None or m.group(1) == owner


def prefix_dirs(store_root, prefixes=None):
    """Sorted ``<store>/<PREFIX>`` directories, optionally scoped.

    A directory counts when its name matches the prefix grammar; when
    ``prefixes`` (a set) is given, only those names are kept. Raises
    ``OSError`` when ``store_root`` cannot be listed -- callers that must
    tolerate a missing store check it first.
    """
    return [
        d for d in sorted(Path(store_root).iterdir())
        if d.is_dir() and PREFIX_RE.match(d.name)
        and (prefixes is None or d.name in prefixes)
    ]


def dir_files(directory, owner=None):
    """Yield the sorted issue files in one directory.

    ``owner`` is the prefix the directory belongs to (a store prefix
    directory); leave it None for a legacy ``.issues/`` directory.
    """
    for f in sorted(Path(directory).glob("*.md")):
        if is_issue_file(f, owner):
            yield f


def stem_prefix(id_or_stem: str) -> str:
    """The prefix of an id or file stem: the id grammar's prefix group,
    else everything before the last ``-``, else the whole string."""
    m = ID_RE.match(id_or_stem)
    if m:
        return m.group(1)
    if "-" in id_or_stem:
        return id_or_stem.rsplit("-", 1)[0]
    return id_or_stem


def iter_issue_files(store_root, prefixes=None, *, anchor=None):
    """Yield the issue-file paths in scope, sorted.

    Store mode (``store_root`` not None): each prefix directory
    (``prefix_dirs``), then the issue files it owns. A missing store
    yields nothing.

    Legacy mode (``store_root`` None): the issue files in the ``anchor``
    (``.issues/``) directory; ``prefixes`` filters on each stem's prefix.
    A missing anchor yields nothing.
    """
    if store_root is None:
        if anchor is None or not Path(anchor).is_dir():
            return
        for f in dir_files(anchor):
            if prefixes is not None and stem_prefix(f.stem) not in prefixes:
                continue
            yield f
        return
    store_root = Path(store_root)
    if not store_root.is_dir():
        return
    for d in prefix_dirs(store_root, prefixes):
        yield from dir_files(d, d.name)
