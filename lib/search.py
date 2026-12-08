"""Search and filter primitives for issue files.

Used by `issue search` / `issue list`. Pure read-only: no locks, no
writes. The CLI builds a Matcher from --syntax + <query>, lists the issue
corpus through the storage backend, applies frontmatter filters, and
asks the matcher for body matches.

Public surface:

    class BodyMatch           -- {line, text}
    class IssueMatch          -- one result row; `to_dict()` is the
                                 authoritative --json shape and
                                 `json_fields()` its key tuple
    class FrontmatterFilter   -- prefix / status / type / parent allowlists; AND across fields
    class SubstringMatcher    -- case-insensitive (default) literal substring
    class RegexMatcher        -- Python re; --syntax regex
    class NoBodyFilter        -- empty query: pass-through, populates no body_matches

    matcher = build_matcher(syntax, query, case_sensitive=False)
    for record in backend.list(scopes):
        match = match_record(record, matcher, ff, backend.store_label())

Matchers expose an `is_filter` boolean so callers can short-circuit
the body scan when no body filter is active (empty query).

Body match line numbers are file-absolute (counting from line 1 of
the issue file) so callers can navigate directly with editors. Each
matcher reports body-text-relative line numbers in isolation;
match_issue translates by adding `len(fm_lines) + 2` (opening fence +
fm content + closing fence).

A future Lucene matcher plugs into the same Matcher contract:
it adds `--syntax lucene` to build_matcher and produces BodyMatch
records consistent with the existing shape. Field-scoped Lucene
clauses against frontmatter ANDs with the explicit FrontmatterFilter.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable, List, Optional, Set

import deps
import frontmatter
import idresolve
import inbound
import storescan

# Aliased to the single shared grammar in lib/idresolve.py.
PREFIX_RE = idresolve.PREFIX_RE
_ID_RE = idresolve.ID_RE


@dataclass
class BodyMatch:
    line: int
    text: str

    def to_dict(self) -> dict:
        return {"line": self.line, "text": self.text}


@dataclass
class IssueMatch:
    id: str
    store: Optional[str]
    title: str
    status: str
    priority: str
    type: str
    body_matches: List[BodyMatch] = field(default_factory=list)
    title_match: bool = False
    # Matching edges under --references, else None; the JSON key is present
    # exactly when the flag was given (a function of argv, IM-354).
    references: Optional[List[dict]] = None

    def to_dict(self) -> dict:
        d = {
            "id": self.id,
            "store": self.store,
            "title": self.title,
            "status": self.status,
            "priority": self.priority,
            "type": self.type,
            "title_match": self.title_match,
            "body_matches": [bm.to_dict() for bm in self.body_matches],
        }
        if self.references is not None:
            d["references"] = [dict(e) for e in self.references]
        return d

    @classmethod
    def json_fields(cls) -> tuple:
        """Top-level keys of ``to_dict()``, in emission order.

        The `--json <fields>` selection set for every verb that renders
        rows through this class (`issue list`, `issue search`). Derived
        from a probe row rather than restated, so a key added to
        ``to_dict`` becomes selectable by construction -- IM-263 shipped
        for two releases because two copies of this list were maintained
        by hand and IM-232 updated only one.
        """
        probe = cls(
            id="", store=None, title="", status="", priority="", type="",
            references=[],
        )
        return tuple(probe.to_dict().keys())


class NoBodyFilter:
    """Matcher that accepts every body and reports no line matches.

    Selected when the positional query is empty -- callers want
    frontmatter-only filtering. `is_filter` is False so match_issue
    skips the body scan entirely.
    """

    is_filter = False
    query = ""

    def search(self, body_text: str) -> List[BodyMatch]:  # pragma: no cover
        return []


class SubstringMatcher:
    """Literal substring match, line-scoped. Case-insensitive by default."""

    is_filter = True

    def __init__(self, query: str, *, case_sensitive: bool = False) -> None:
        self.query = query
        self.case_sensitive = case_sensitive
        self._needle = query if case_sensitive else query.lower()

    def search(self, body_text: str) -> List[BodyMatch]:
        out: List[BodyMatch] = []
        for lineno, line in enumerate(body_text.splitlines(), start=1):
            hay = line if self.case_sensitive else line.lower()
            if self._needle in hay:
                out.append(BodyMatch(line=lineno, text=line))
        return out


class RegexMatcher:
    """Python re.search, line-scoped. Case-insensitive by default."""

    is_filter = True

    def __init__(self, query: str, *, case_sensitive: bool = False) -> None:
        self.query = query
        self.case_sensitive = case_sensitive
        flags = 0 if case_sensitive else re.IGNORECASE
        try:
            self._re = re.compile(query, flags)
        except re.error as e:
            raise ValueError(f"invalid regex: {e}") from e

    def search(self, body_text: str) -> List[BodyMatch]:
        out: List[BodyMatch] = []
        for lineno, line in enumerate(body_text.splitlines(), start=1):
            if self._re.search(line):
                out.append(BodyMatch(line=lineno, text=line))
        return out


SUPPORTED_SYNTAXES = ("substring", "regex")


def build_matcher(
    syntax: str,
    query: str,
    *,
    case_sensitive: bool = False,
):
    """Construct a matcher for (syntax, query).

    Empty query short-circuits to NoBodyFilter regardless of syntax.
    Unknown syntax raises ValueError; the CLI maps that to exit 2.
    """
    if query == "":
        return NoBodyFilter()
    if syntax == "substring":
        return SubstringMatcher(query, case_sensitive=case_sensitive)
    if syntax == "regex":
        return RegexMatcher(query, case_sensitive=case_sensitive)
    raise ValueError(
        f"unknown --syntax {syntax!r}; supported: {{{', '.join(SUPPORTED_SYNTAXES)}}}"
    )


@dataclass
class FrontmatterFilter:
    """AND-of-allowlists for prefix / status / type / parent. None means
    accept-all. `parents` holds canonical ids; an issue passes when any of
    its parent-child edges points at one of them (IM-329)."""

    prefixes: Optional[Set[str]] = None
    statuses: Optional[Set[str]] = None
    types: Optional[Set[str]] = None
    parents: Optional[Set[str]] = None
    # (kind_or_None, canonical id) specs from --references (IM-354).
    references: Optional[Set[tuple]] = None

    def accepts(self, fm_lines, id_value: str) -> bool:
        if self.prefixes is not None:
            prefix = _extract_prefix(id_value)
            if prefix not in self.prefixes:
                return False
        if self.statuses is not None:
            status = frontmatter.get_field(fm_lines, "status")
            if status not in self.statuses:
                return False
        if self.types is not None:
            ftype = frontmatter.get_field(fm_lines, "type")
            if ftype not in self.types:
                return False
        if self.parents is not None:
            if not inbound.matches(fm_lines, inbound.parent_specs(self.parents)):
                return False
        if self.references is not None:
            if not inbound.matches(fm_lines, self.references):
                return False
        return True


def parse_csv_set(value) -> Optional[Set[str]]:
    """Parse a filter flag's value into a set, or None when unset.

    Accepts either a single comma-separated string or the list an
    `action="append"` flag produces, so a filter registered as repeatable
    flattens the repeated AND the comma form through one path (IM-269).
    Mixing them in one invocation is therefore supported by construction:
    `--status open --status done,cancelled` yields all three.

    Empty / whitespace-only input becomes None (accept-all), matching the
    behavior of an absent flag. Whitespace around individual items is
    trimmed.
    """
    if value is None:
        return None
    chunks = [value] if isinstance(value, str) else value
    parts = {
        item.strip()
        for chunk in chunks
        for item in chunk.split(",")
        if item.strip()
    }
    return parts or None


def match_record(
    record,
    matcher,
    ff: FrontmatterFilter,
    store: Optional[str] = None,
) -> Optional[IssueMatch]:
    """Return an IssueMatch when filters + matcher accept a backend record.

    A record whose frontmatter carries no `id` is skipped (return None);
    structural validation is `issue admin validate`'s job.
    """
    fm_lines, body_text = record.fm_lines, record.body

    id_value = frontmatter.get_field(fm_lines, "id")
    if not id_value:
        return None

    if not ff.accepts(fm_lines, id_value):
        return None

    title = frontmatter.get_field(fm_lines, "title") or ""
    title_match = False
    if matcher.is_filter:
        # The free-text query matches the title as well as the body, so an
        # issue is found by what it is about even when the body is empty
        # (the common case right after creation). The title lives in
        # frontmatter, which is otherwise reached only by the --status/
        # --type/--prefix filters; matching it here is a text hit, not a
        # filter. Reuse the same matcher on the one-line title string.
        body_matches = matcher.search(body_text)
        title_match = bool(matcher.search(title))
        if not body_matches and not title_match:
            return None
        # Translate body-text-relative line numbers to file-absolute so
        # consumers can navigate directly (e.g. vim +<N> <file>).
        offset = len(fm_lines) + 2
        for bm in body_matches:
            bm.line += offset
    else:
        body_matches = []

    return IssueMatch(
        id=id_value,
        store=store,
        title=title,
        status=frontmatter.get_field(fm_lines, "status") or "",
        priority=frontmatter.get_field(fm_lines, "priority") or "",
        type=frontmatter.get_field(fm_lines, "type") or "",
        body_matches=body_matches,
        title_match=title_match,
        references=(inbound.matching_edges(fm_lines, ff.references)
                    if ff.references is not None else None),
    )


def search(backend, matcher, ff: FrontmatterFilter) -> List[IssueMatch]:
    """High-level: list the backend's issues in scope + match. Returns the
    matches in the backend's listing order. Records the backend cannot
    read are skipped silently."""
    out: List[IssueMatch] = []
    store = backend.store_label()
    for record in backend.list(ff.prefixes):
        m = match_record(record, matcher, ff, store)
        if m is not None:
            out.append(m)
    return out


_extract_prefix = storescan.stem_prefix
