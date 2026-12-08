#!/usr/bin/env python3
"""Surface vocabulary linter -- the validator half of IM-246.

`docs/cli-surface.json` (IM-245) records WHAT the `issue` CLI's argument
surface is, extracted from the argparse registrations. This module records
what that surface is allowed to MEAN -- `docs/cli-vocabulary.json`, the flag
vocabulary registry -- and checks the manifest against it.

The division of labour matters. The manifest is derived from code, so it is
ground truth about spellings, value spaces, and synonym links. The registry
is a declaration of intent: one concept per flag name, one canonical
spelling per concept, and the deviations a documented capability licenses.
Every registry entry is therefore checked against the manifest in BOTH
directions, per IM-261's rule: an unregistered flag name fails, and a
registered name, declared deviation, collision, or exemption that the
surface no longer carries fails as obsolete. A declaration that cannot go
stale is a declaration doing no work.

Checks, each keyed to the `surface.*` requirement it enforces:

  registry-completeness   surface.vocabulary-registry
  meaning-uniformity      surface.one-meaning-per-flag
  value-space             surface.one-meaning-per-flag
  synonym-uniformity      surface.vocabulary-registry
  positional-vocabulary   surface.vocabulary-registry +
                          surface.one-meaning-per-flag (IM-288)
  class-contract          surface.verb-class-contract
  long-flags-only         surface.long-flags-only
  semantic-declarations   surface.semantic-uniformity (IM-341)
  semantic-uniformity     surface.semantic-uniformity (IM-341)
  verb-parity             surface.semantic-uniformity (IM-341)

The first seven are syntactic: concepts are atoms, so a new flag always
passed by registering a new concept, and two concepts that are the same
operation in two grammars were invisible (create --set-section-file vs
edit --section ... --replace-file, IM-342). The last three are the
semantic layer: every concept declares WHAT it does -- operation, target,
source, grammar, from closed vocabularies in the registry's `semantics`
block -- plus the nearest existing concept and why it is distinct. Two
concepts with one (operation, target, source) are one operation spelled
twice, and a concept on one verb of a declared sibling family must have
its operation on every member. The labels are self-declared, so relabelling
evades the mechanical half; the nearest-concept justification is what a
reviewer reads at the registration step to catch that (docs/plan.md
"Convention: surface governance").

Two clauses are deliberately NOT implemented here, each because another
authority already owns it and a second implementation would be a second
declaration of one rule:

  surface.self-naming          IM-239 built it as `SelfNamingTests` in
                               tests/test_cli_surface.py, keyed on each
                               verb's PROG declaration.
  surface.verb-class-contract  the `--store` column only -- IM-245 checks
                               the four-valued `store` declaration against
                               the registrations in the same test module.

The clauses no manifest can answer (structured error payloads, tracebacks,
non-interactive refusal, dry-run coverage, exit-code space) are recorded in
the registry's `unenforced` table with the issue that owns each, and
`tests/test_surface_lint.py` asserts that every `surface.*` requirement is
either enforced by a check here or listed there -- so the gap between the
adopted clauses and what is mechanically checked is itself visible and
shrink-only.

Waivers live in the registry's `waivers` list, each naming the open issue
that owns the finding. A waiver is itself checked: one that matches no
finding is obsolete (the baseline shrinks, never grows quietly), and one
whose issue has been closed is a failure rather than a silent pass.

The `unenforced` table's owners are resolved the same way (IM-282): an
entry whose only ownership is `issues` is a tracked measurement gap, so
each named issue that is closed or missing from the store is a failure --
the drift this closes survived a release because waiver owners were
resolved and unenforced owners were not. An entry carrying `enforced_by`
names an existing authority and needs no open issue.
"""

from __future__ import annotations

import json
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
REGISTRY_PATH = REPO_ROOT / "docs" / "cli-vocabulary.json"
MANIFEST_PATH = REPO_ROOT / "docs" / "cli-surface.json"
REQUIREMENTS_PATH = REPO_ROOT / "docs" / "requirements.md"

SCHEMA = 2

SEMANTIC_CLAUSE = "surface.semantic-uniformity"
# The four fields every concept declares for the semantic layer, each drawn
# from the same-named vocabulary in the registry's `semantics` block.
SEMANTIC_FIELDS = (("operation", "operations"), ("target", "targets"),
                   ("source", "sources"), ("grammar", "grammars"))

# A flag's value space, normalized away from the argparse implementation
# detail the manifest records. `--help` is registered three different ways
# across the surface (`help` with nargs 0, `help` with nargs None, and
# `store_true` on the hand-rolled argv verbs) and means the same thing in
# all three, so the raw action name cannot be the unit of comparison.
#
# Three axes, each agent-visible:
#   arity        none | optional | one     -- what one occurrence takes
#   accumulation single | repeatable       -- whether occurrences compose
#   shape        scalar | list | pair      -- the shape of one value
#
# Accumulation is in deliberately: `--status open --status done` returns
# both statuses on `index` and silently drops the first on `list`, which is
# the agent-visible failure the clause exists to catch (IM-269).
#
# `type` is deliberately OUT. It reads as a divergence on `--limit` (int on
# `index`/`ready`, unset on the history verbs) and is not one: `issue
# history show X --limit abc` exits 2 exactly as `issue index --limit abc`
# does, because the history verbs validate the coercion outside argparse.
# Measured 2026-11-09, before this axis set was fixed.
VALUELESS_ACTIONS = frozenset(
    {"store_true", "store_false", "help", "version", "count"})
REPEATING_ACTIONS = frozenset(
    {"append", "append_const", "OrderedFlagAction"})

CLOSED_STATUSES = frozenset({"done", "cancelled"})


class LintError(Exception):
    """The lint could not run: unreadable or incoherent inputs."""


class Finding:
    """One lint finding. `key` is the identity a waiver matches on."""

    __slots__ = ("clause", "check", "key", "detail")

    def __init__(self, clause, check, key, detail):
        self.clause = clause
        self.check = check
        self.key = key
        self.detail = detail

    def __repr__(self):  # pragma: no cover - debugging aid
        return f"<Finding {self.check} {self.key}>"

    def as_dict(self):
        return {"clause": self.clause, "check": self.check, "key": self.key,
                "detail": self.detail}


def value_space(flag) -> str:
    """Normalize one manifest flag entry to its value space."""
    if flag["action"] in VALUELESS_ACTIONS or flag["nargs"] == 0:
        return "none"
    arity = "optional" if flag["nargs"] == "?" else "one"
    accumulation = ("repeatable" if flag["action"] in REPEATING_ACTIONS
                    else "single")
    metavar = flag["metavar"] or ""
    if "[," in metavar:
        shape = "list"
    elif "=" in metavar:
        shape = "pair"
    else:
        shape = "scalar"
    return f"{arity}/{accumulation}/{shape}"


# --------------------------------------------------------------------------
# registry


def load_registry(path=None):
    path = Path(path) if path else REGISTRY_PATH
    if not path.is_file():
        raise LintError(f"no vocabulary registry at {path}")
    try:
        registry = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as e:
        raise LintError(f"{path}: {e}")
    return validate_registry(registry)


def validate_registry(registry):
    """Fail loud on a registry that cannot be reasoned about.

    These are authoring errors, not surface findings: a flag pointing at an
    unknown concept would make "one meaning per flag" unanswerable, so it
    cannot be waived into the baseline.
    """
    if registry.get("schema") != SCHEMA:
        raise LintError(f"registry schema {registry.get('schema')!r} is not "
                        f"the expected {SCHEMA}")
    concepts = registry.get("concepts")
    flags = registry.get("flags")
    if not isinstance(concepts, dict) or not concepts:
        raise LintError("registry declares no concepts")
    if not isinstance(flags, dict) or not flags:
        raise LintError("registry declares no flags")

    for cid, concept in sorted(concepts.items()):
        for field in ("meaning", "canonical", "value_space"):
            if not concept.get(field):
                raise LintError(f"concept {cid!r} declares no {field}")
        if concept["canonical"] not in flags:
            raise LintError(f"concept {cid!r} names canonical spelling "
                            f"{concept['canonical']} which is not in `flags`")

    for name, decl in sorted(flags.items()):
        if not name.startswith("-"):
            raise LintError(f"registry key {name!r} is not a flag")
        if decl.get("concept") not in concepts:
            raise LintError(f"flag {name} points at unknown concept "
                            f"{decl.get('concept')!r}")
        for override in decl.get("overrides", []):
            if override.get("concept") not in concepts:
                raise LintError(f"flag {name} overrides to unknown concept "
                                f"{override.get('concept')!r}")
            if not override.get("verbs"):
                raise LintError(f"flag {name} declares an override naming no "
                                f"verbs")
            if not override.get("issue"):
                raise LintError(
                    f"flag {name} overrides to {override['concept']!r} with "
                    f"no owning issue; a second meaning for one spelling is "
                    f"a collision, and a collision needs an owner")

    positionals = registry.get("positionals", [])
    if not isinstance(positionals, list):
        raise LintError("registry `positionals` is not a list")
    seen = set()
    for row in positionals:
        if not isinstance(row, dict) or not row.get("verb") \
                or not row.get("dest"):
            raise LintError(f"positional row {row!r} names no verb/dest")
        cid = row.get("concept")
        where = f"positional {row['dest']!r} on {row['verb']}"
        if cid is not None and cid not in concepts:
            raise LintError(f"{where} points at unknown concept {cid!r}")
        if cid is None and not row.get("meaning"):
            raise LintError(f"{where} declares neither a concept nor a "
                            f"meaning -- a declaration that says nothing "
                            f"does no work")
        if cid is None and row.get("licensed_by"):
            raise LintError(f"{where} carries `licensed_by` but names no "
                            f"concept; only a concept row has a spelling "
                            f"divergence to license")
        if cid is not None and row.get("meaning"):
            raise LintError(f"{where} declares a `meaning` alongside concept "
                            f"{cid!r}; the concept owns the meaning -- use "
                            f"`note` for context")
        key = (row["verb"], row["dest"], cid)
        if key in seen:
            raise LintError(f"duplicate declaration for {where}")
        seen.add(key)

    for ex in registry.get("class_contract", {}).get("exemptions", []):
        if not isinstance(ex, dict) or not ex.get("verb") \
                or not ex.get("flag"):
            raise LintError(f"exemption {ex!r} names no verb/flag")
        where = f"exemption for {ex['flag']} on {ex['verb']}"
        if not ex.get("reason"):
            raise LintError(f"{where} declares no reason")
        if not ex.get("decided_by"):
            raise LintError(
                f"{where} names no deciding issue; an exemption is a "
                f"permanent licence recorded through a decision issue, and "
                f"a tracked gap belongs in `waivers` under an open owner")
    validate_semantics(registry)
    return registry


def validate_semantics(registry):
    """Fail loud on a `semantics` block that cannot be reasoned about.

    A concept MISSING a semantic field is a lint finding (the field's
    presence is the registration obligation); a concept naming a value
    outside the declared vocabulary is an authoring error, like a flag
    pointing at an unknown concept -- "same operation" is unanswerable
    over a vocabulary nobody closed.
    """
    sem = registry.get("semantics")
    if not isinstance(sem, dict):
        raise LintError("registry declares no `semantics` block")
    for _, vocab in SEMANTIC_FIELDS:
        if not isinstance(sem.get(vocab), dict) or not sem[vocab]:
            raise LintError(f"`semantics` declares no {vocab} vocabulary")
    for name, grammar in sorted(sem["grammars"].items()):
        if not isinstance(grammar, dict) or not grammar.get("meaning") \
                or not isinstance(grammar.get("parity"), bool):
            raise LintError(f"grammar {name!r} needs a `meaning` and a "
                            f"boolean `parity`")
    concepts = registry["concepts"]

    for cid, concept in sorted(concepts.items()):
        for field, vocab in SEMANTIC_FIELDS:
            value = concept.get(field)
            if value is not None and value not in sem[vocab]:
                raise LintError(f"concept {cid!r} declares {field} "
                                f"{value!r}, which is not in the `semantics` "
                                f"{vocab} vocabulary -- extend the "
                                f"vocabulary deliberately, or pick an "
                                f"existing value")
        nearest = concept.get("nearest")
        if nearest is None:
            continue
        if not isinstance(nearest, dict) or "concept" not in nearest:
            raise LintError(f"concept {cid!r} declares a `nearest` that is "
                            f"not {{concept, why}}")
        other = nearest["concept"]
        if other is not None and (other not in concepts or other == cid):
            raise LintError(f"concept {cid!r} names nearest concept "
                            f"{other!r}, which is not another registered "
                            f"concept")

    names = set()
    for family in sem.get("families", []):
        for field in ("name", "verbs", "targets", "decided_by"):
            if not family.get(field):
                raise LintError(f"family {family!r} declares no {field}")
        if len(family["verbs"]) < 2:
            raise LintError(f"family {family['name']!r} names fewer than "
                            f"two verbs; parity needs siblings")
        for target in family["targets"]:
            if target not in sem["targets"]:
                raise LintError(f"family {family['name']!r} scopes unknown "
                                f"target {target!r}")
        if family["name"] in names:
            raise LintError(f"duplicate family {family['name']!r}")
        names.add(family["name"])

    for ex in sem.get("parity_exemptions", []):
        for field in ("family", "verb", "concept", "reason", "decided_by"):
            if not ex.get(field):
                raise LintError(
                    f"parity exemption {ex!r} declares no {field}; an "
                    f"exemption is a permanent licence recorded through a "
                    f"decision issue, and a tracked gap belongs in `waivers` "
                    f"under an open owner")
        if ex["family"] not in names:
            raise LintError(f"parity exemption names unknown family "
                            f"{ex['family']!r}")
        if ex["concept"] not in concepts:
            raise LintError(f"parity exemption names unknown concept "
                            f"{ex['concept']!r}")

    for lic in sem.get("licenses", []):
        pair = lic.get("concepts")
        if not isinstance(pair, list) or len(set(pair)) != 2 \
                or any(c not in concepts for c in pair):
            raise LintError(f"semantic licence {lic!r} must name exactly two "
                            f"registered concepts")
        if not lic.get("licensed_by") or not lic.get("reason"):
            raise LintError(f"semantic licence for {pair} needs "
                            f"`licensed_by` and `reason`")


def concept_for(decl, verb_path) -> str:
    """The concept a flag carries ON THIS VERB (overrides win)."""
    for override in decl.get("overrides", []):
        if verb_path in override["verbs"]:
            return override["concept"]
    return decl["concept"]


def spellings_of(registry, cid) -> list:
    """Every spelling whose DEFAULT concept is `cid`, canonical first.

    Overrides are collisions, not synonyms, so a spelling that merely
    collides into this concept on some verbs is excluded -- otherwise
    `--prefix` would read as a synonym of the prefix-operand concept it
    collides with on `admin init-project` / `admin migrate`.
    """
    canonical = registry["concepts"][cid]["canonical"]
    rest = sorted(name for name, decl in registry["flags"].items()
                  if decl["concept"] == cid and name != canonical)
    owned = [name for name, decl in registry["flags"].items()
             if decl["concept"] == cid]
    return ([canonical] + rest) if canonical in owned else rest


def requirement_keys(path=None) -> set:
    """Every `[REQ: key]` tag in requirements.md.

    A licensed value-space deviation cites one of these, so the licence
    terminates in the requirements document rather than in a string the
    registry made up.
    """
    path = Path(path) if path else REQUIREMENTS_PATH
    if not path.is_file():
        raise LintError(f"no requirements document at {path}")
    text = path.read_text(encoding="utf-8")
    keys, marker, start = set(), "[REQ:", 0
    while True:
        at = text.find(marker, start)
        if at < 0:
            return keys
        end = text.find("]", at)
        if end < 0:
            return keys
        keys.add(text[at + len(marker):end].strip())
        start = end


def manifest_from_disk(path=None):
    path = Path(path) if path else MANIFEST_PATH
    if not path.is_file():
        raise LintError(f"no surface manifest at {path}; run "
                        f"`make cli-surface`")
    return json.loads(path.read_text(encoding="utf-8"))


def flag_uses(manifest) -> dict:
    """flag name -> list of (verb path, verb class, flag entry)."""
    uses = {}
    for verb in manifest["verbs"]:
        for flag in verb["flags"]:
            for name in flag["names"]:
                uses.setdefault(name, []).append(
                    (verb["path"], verb["verb_class"], flag))
    return uses


def positional_uses(manifest) -> dict:
    """(verb path, dest) -> positional entry."""
    uses = {}
    for verb in manifest["verbs"]:
        for pos in verb.get("positionals", []):
            uses[(verb["path"], pos["dest"])] = pos
    return uses


# --------------------------------------------------------------------------
# checks


def check_registry_completeness(manifest, registry, findings, **_):
    """surface.vocabulary-registry, in both directions."""
    uses = flag_uses(manifest)
    declared = registry["flags"]

    for name in sorted(uses):
        if name not in declared:
            verbs = sorted({path for path, _, _ in uses[name]})
            shown = ", ".join(verbs[:4]) + (", ..." if len(verbs) > 4 else "")
            findings.append(Finding(
                "surface.vocabulary-registry", "registry-completeness",
                f"unregistered-flag:{name}",
                f"{name} appears on {len(verbs)} verb(s) ({shown}) but is "
                f"not in the vocabulary registry -- register the vocabulary "
                f"first, so adding a flag name stays a deliberate act"))

    for name, decl in sorted(declared.items()):
        if name not in uses:
            findings.append(Finding(
                "surface.vocabulary-registry", "registry-completeness",
                f"obsolete-spelling:{name}",
                f"the registry declares {name} (concept "
                f"{decl['concept']!r}), which no verb offers; an entry for a "
                f"spelling that does not exist cannot go stale against the "
                f"code -- remove it"))


def check_meaning_uniformity(manifest, registry, findings, **_):
    """surface.one-meaning-per-flag.

    Two mechanisms, because meaning is not machine-derivable:

    1. Every declared COLLISION -- one spelling overridden to a second
       concept on named verbs -- surfaces as a finding that must be waived
       to the issue that owns it, and is checked for obsolescence. This
       is how `--section` carried both a `NAME=TEXT` seed operand on
       `create` and a selector elsewhere until IM-257 respelled the
       operand, and how `--repo` carried both "scope to this prefix" and
       "the repo basename" and `--type` the dependency kind on `dep`,
       until IM-270 retired those spellings -- each time the obsolescence
       half of this check required the override to go with the fix. No
       override is declared today.
    2. Every DERIVABLE signal of an undeclared second meaning fails. A
       spelling bound to two argparse destinations under one concept is
       that signal. The proxy is sound but incomplete: a second meaning
       under the SAME dest is invisible to it (`--prefix` was declared
       that way on `admin init-project` / `admin migrate` until IM-236
       settled that the read and write uses are one concept). The other
       historical blind spot -- a concept spelled positionally on some
       verb -- is closed by `check_positional_vocabulary` (IM-288), which
       reads the explicit `positionals` table rather than any dest proxy.
    """
    uses = flag_uses(manifest)

    for name, decl in sorted(registry["flags"].items()):
        for override in decl.get("overrides", []):
            live = {path for path, _, _ in uses.get(name, [])}
            covered = sorted(set(override["verbs"]) & live)
            if not covered:
                findings.append(Finding(
                    "surface.one-meaning-per-flag", "meaning-uniformity",
                    f"obsolete-collision:{name}:{override['concept']}",
                    f"{name} is declared to carry concept "
                    f"{override['concept']!r} on "
                    f"{', '.join(sorted(override['verbs']))}, where it is no "
                    f"longer registered -- the collision is gone, so remove "
                    f"the override"))
                continue
            findings.append(Finding(
                "surface.one-meaning-per-flag", "meaning-uniformity",
                f"meaning-collision:{name}:{override['concept']}",
                f"{name} means {decl['concept']!r} on the rest of the "
                f"surface and {override['concept']!r} on "
                f"{', '.join(covered)}; one spelling, two concepts "
                f"({override['issue']})"))

    by_concept = {}
    for name, decl in registry["flags"].items():
        for path, _, flag in uses.get(name, []):
            cid = concept_for(decl, path)
            by_concept.setdefault(cid, {}).setdefault(
                flag["dest"] or "None", set()).add(f"{name}@{path}")

    for cid, concept in sorted(registry["concepts"].items()):
        actual = by_concept.get(cid, {})
        declared_dests = set(concept.get("dests", []))
        for dest in sorted(set(actual) - declared_dests):
            where = ", ".join(sorted(actual[dest]))
            findings.append(Finding(
                "surface.one-meaning-per-flag", "meaning-uniformity",
                f"dest-divergence:{cid}:{dest}",
                f"concept {cid!r} binds the undeclared destination {dest!r} "
                f"({where}). Either the spelling carries a second meaning "
                f"there -- declare the collision and give it an owning "
                f"issue -- or the destinations differ internally only, in "
                f"which case declare {dest!r} in the concept's `dests`"))
        for dest in sorted(declared_dests - set(actual)):
            findings.append(Finding(
                "surface.one-meaning-per-flag", "meaning-uniformity",
                f"obsolete-dest:{cid}:{dest}",
                f"concept {cid!r} declares the destination {dest!r}, which "
                f"no registration binds any more"))


def check_value_space(manifest, registry, findings, *, req_keys=None, **_):
    """surface.one-meaning-per-flag's value-space half.

    A concept declares one default value space. Every registration carrying
    that concept must match it, unless a declared deviation covers that
    verb -- and a deviation is licensed only by a documented capability,
    cited as a requirement key that exists in requirements.md.
    """
    if req_keys is None:
        req_keys = requirement_keys()
    uses = flag_uses(manifest)

    registrations = {}
    for name, decl in registry["flags"].items():
        for path, _, flag in uses.get(name, []):
            registrations.setdefault(concept_for(decl, path), []).append(
                (name, path, value_space(flag)))

    for cid, concept in sorted(registry["concepts"].items()):
        mine = sorted(registrations.get(cid, []))
        actual_by_verb = {}
        for _, path, space in mine:
            actual_by_verb.setdefault(path, set()).add(space)

        licensed = {}
        for deviation in concept.get("deviations", []):
            key = deviation.get("licensed_by")
            if key not in req_keys:
                findings.append(Finding(
                    "surface.one-meaning-per-flag", "value-space",
                    f"unknown-license:{cid}:{key}",
                    f"concept {cid!r} licenses a value-space deviation with "
                    f"{key!r}, which is not a [REQ:] key in "
                    f"docs/requirements.md -- a licence cites a documented "
                    f"capability, or it is not a licence"))
            space = deviation["value_space"]
            verbs = list(deviation["verbs"])
            if not any(space in actual_by_verb.get(verb, set())
                       for verb in verbs):
                findings.append(Finding(
                    "surface.one-meaning-per-flag", "value-space",
                    f"obsolete-deviation:{cid}:{space}",
                    f"concept {cid!r} declares a {space!r} deviation on "
                    f"{', '.join(sorted(verbs))}, which no registration has "
                    f"any more -- the surface converged, so drop the licence"))
            for verb in verbs:
                licensed[verb] = space

        for name, path, actual in mine:
            expected = licensed.get(path, concept["value_space"])
            if actual != expected:
                findings.append(Finding(
                    "surface.one-meaning-per-flag", "value-space",
                    f"value-space:{name}@{path}",
                    f"{name} on `{path}` takes {actual!r}; concept {cid!r} "
                    f"declares {expected!r}. Value-space variation is "
                    f"licensed only by a documented capability, never by "
                    f"local convenience"))


def check_synonym_uniformity(manifest, registry, findings, **_):
    """surface.vocabulary-registry's synonym half.

    "A spelling accepted for a concept on any verb is accepted for that
    concept on every verb where the concept appears." The concept appears
    on a verb when the verb accepts any of its spellings, which is the only
    reading the surface can answer. Help text may still present one
    canonical spelling per verb -- acceptance is the obligation, not
    advertisement.
    """
    for cid in sorted(registry["concepts"]):
        declared = set(spellings_of(registry, cid))
        if len(declared) < 2:
            continue
        for verb in manifest["verbs"]:
            registered = {name for flag in verb["flags"]
                          for name in flag["names"]}
            accepted = registered & declared
            # A spelling that collides into another concept here is not
            # this concept's appearance on the verb.
            accepted = {name for name in accepted
                        if concept_for(registry["flags"][name],
                                       verb["path"]) == cid}
            if not accepted:
                continue
            for name in sorted(declared - accepted):
                if concept_for(registry["flags"][name],
                               verb["path"]) != cid:
                    continue
                findings.append(Finding(
                    "surface.vocabulary-registry", "synonym-uniformity",
                    f"synonym-gap:{cid}@{verb['path']}:{name}",
                    f"`{verb['path']}` accepts {', '.join(sorted(accepted))} "
                    f"for concept {cid!r} but not {name}; a synonym set is "
                    f"uniform wherever the concept appears, so an agent need "
                    f"not re-learn the spelling per verb"))


def check_positional_vocabulary(manifest, registry, findings, *,
                                req_keys=None, **_):
    """The positional half of the vocabulary (IM-288).

    The spelling obligation binds positionals as well as flags
    (`surface.one-meaning-per-flag`), so a write operand cannot leave the
    vocabulary by being positional. A positional has no spelling to key on
    and its dest is an implementation detail -- measured: a dest-keyed match
    finds zero of the three known instances -- so the mapping is declared
    explicitly in the registry's `positionals` table, one row per fact:
    either "this verb names registered concept X positionally" (a `concept`
    row) or "this operand is verb-local" (a `meaning` row).

    Three findings, mirroring the flag checks:

    - `unregistered-positional` / `obsolete-positional`: completeness in
      both directions (`surface.vocabulary-registry`), so adding a
      positional stays a deliberate act and a row cannot outlive its
      operand. Obsolete rows are unwaivable, like every obsolete
      declaration.
    - `positional-spelling`: a concept row whose concept carries any live
      flag spelling is one concept in two shapes -- the agent that learned
      the flag on a neighboring verb exits 2 here -- unless the row carries
      `licensed_by`, a [REQ:] key naming the documented capability that
      makes the positional form deliberate (the same licence currency the
      value-space deviations use). An unknown key is an unwaivable
      `unknown-license` finding.

    `synonym-uniformity` has no positional half (there is no second
    spelling to accept), and `value-space` is deliberately not extended:
    a positional's arity and shape are the verb's grammar, recorded per
    verb in the manifest and reviewed on its diff.
    """
    if req_keys is None:
        req_keys = requirement_keys()
    uses = positional_uses(manifest)
    live_flags = flag_uses(manifest)
    declared = {}
    for row in registry.get("positionals", []):
        declared.setdefault((row["verb"], row["dest"]), []).append(row)

    for verb_path, dest in sorted(set(uses) - set(declared)):
        findings.append(Finding(
            "surface.vocabulary-registry", "positional-vocabulary",
            f"unregistered-positional:{verb_path}:{dest}",
            f"`{verb_path}` carries the positional {dest!r}, which the "
            f"vocabulary registry does not declare -- declare the registered "
            f"concept it names, or its verb-local meaning, so the positional "
            f"half of the surface stays inside the vocabulary"))

    for verb_path, dest in sorted(set(declared) - set(uses)):
        findings.append(Finding(
            "surface.vocabulary-registry", "positional-vocabulary",
            f"obsolete-positional:{verb_path}:{dest}",
            f"the registry declares a positional {dest!r} on `{verb_path}`, "
            f"which the surface no longer carries; a row for an operand that "
            f"does not exist cannot go stale against the code -- remove it"))

    for (verb_path, dest), rows in sorted(declared.items()):
        if (verb_path, dest) not in uses:
            continue
        for row in rows:
            cid = row.get("concept")
            if not cid:
                continue
            spellings = [name for name in spellings_of(registry, cid)
                         if name in live_flags]
            if not spellings:
                continue
            licence = row.get("licensed_by")
            if licence is not None:
                if licence not in req_keys:
                    findings.append(Finding(
                        "surface.one-meaning-per-flag",
                        "positional-vocabulary",
                        f"unknown-license:{cid}@{verb_path}:{licence}",
                        f"the positional {dest!r} on `{verb_path}` licenses "
                        f"its spelling of {cid!r} with {licence!r}, which is "
                        f"not a [REQ:] key in docs/requirements.md -- a "
                        f"licence cites a documented capability, or it is "
                        f"not a licence"))
                continue
            findings.append(Finding(
                "surface.one-meaning-per-flag", "positional-vocabulary",
                f"positional-spelling:{cid}@{verb_path}",
                f"`{verb_path}` names concept {cid!r} in its positional "
                f"{dest!r} while the surface spells that concept "
                f"{', '.join(spellings)}; one concept, two shapes -- an "
                f"agent that learned the flag on a neighboring verb exits 2 "
                f"here. Converge the spelling, or license the operand with "
                f"the requirement key documenting it"))


def check_class_contract(manifest, registry, findings, **_):
    """surface.verb-class-contract, minus the `--store` column.

    Exemptions are declared per (verb, flag) with a reason and the decision
    issue that vetted it (`decided_by`, enforced by validate_registry), and
    are shrink-only: an exemption for a verb that has since gained the flag
    fails, so the list cannot outlive the gap it describes. An exemption is
    a permanent licence that the flag's concept does not apply to the verb;
    a tracked gap belongs in the waiver channel under an open owner.
    """
    contract = registry.get("class_contract", {})
    exemptions = {(e["verb"], e["flag"]): e
                  for e in contract.get("exemptions", [])}
    claimed = set()

    for verb in manifest["verbs"]:
        names = {name for flag in verb["flags"] for name in flag["names"]}
        obliged = list(contract.get("all", []))
        obliged += list(contract.get("by_class", {}).get(
            verb["verb_class"], []))
        for flag_name in obliged:
            exempt = (verb["path"], flag_name) in exemptions
            if flag_name in names:
                if exempt:
                    claimed.add((verb["path"], flag_name))
                    findings.append(Finding(
                        "surface.verb-class-contract", "class-contract",
                        f"obsolete-exemption:{verb['path']}:{flag_name}",
                        f"`{verb['path']}` is exempted from {flag_name} and "
                        f"now registers it -- remove the exemption rather "
                        f"than leaving one that covers nothing"))
                continue
            if exempt:
                claimed.add((verb["path"], flag_name))
                continue
            findings.append(Finding(
                "surface.verb-class-contract", "class-contract",
                f"class-contract:{verb['path']}:{flag_name}",
                f"`{verb['path']}` declares class {verb['verb_class']!r}, "
                f"whose contract obliges {flag_name}, and does not offer it"))

    for path, flag_name in sorted(set(exemptions) - claimed):
        findings.append(Finding(
            "surface.verb-class-contract", "class-contract",
            f"unreachable-exemption:{path}:{flag_name}",
            f"the exemption for {flag_name} on `{path}` names no obligation "
            f"the contract makes -- a stale verb path, or a flag that verb's "
            f"class never required"))


def check_long_flags_only(manifest, registry, findings, **_):
    """surface.long-flags-only: `-h` is the only registered short flag."""
    allowed = set(registry.get("short_flags", ["-h"]))
    for verb in manifest["verbs"]:
        for flag in verb["flags"]:
            for name in flag["names"]:
                if len(name) == 2 and name.startswith("-") and (
                        not name.startswith("--")) and name not in allowed:
                    findings.append(Finding(
                        "surface.long-flags-only", "long-flags-only",
                        f"short-flag:{name}@{verb['path']}",
                        f"`{verb['path']}` registers the short flag {name}; "
                        f"admitting one requires a registry entry recorded "
                        f"through a decision issue"))


# --------------------------------------------------------------------------
# semantic layer (IM-341)


def semantic_tuple(concept):
    """(operation, target, source), or None when any field is undeclared."""
    values = tuple(concept.get(field) for field in
                   ("operation", "target", "source"))
    return None if None in values else values


def live_concepts_by_verb(manifest, registry) -> dict:
    """verb path -> set of concept ids that verb carries through a flag."""
    carried = {}
    uses = flag_uses(manifest)
    for name, decl in registry["flags"].items():
        for path, _, _ in uses.get(name, []):
            carried.setdefault(path, set()).add(concept_for(decl, path))
    return carried


def check_semantic_declarations(manifest, registry, findings, **_):
    """Every concept declares what it does and what it is nearest to.

    Missing fields are findings, not authoring errors: the registration
    obligation is the point, and a field's PRESENCE is checkable even
    though its truth is a reviewer's call. Both findings are unwaivable --
    a concept that declares nothing cannot be measured by the rules below,
    so waiving it would hide it from them.
    """
    for cid, concept in sorted(registry["concepts"].items()):
        missing = [field for field, _ in SEMANTIC_FIELDS
                   if not concept.get(field)]
        if missing:
            findings.append(Finding(
                SEMANTIC_CLAUSE, "semantic-declarations",
                f"semantic-fields:{cid}",
                f"concept {cid!r} declares no {', '.join(missing)}; every "
                f"concept states its operation, target, source, and grammar "
                f"so two concepts that are one operation can be seen"))
        nearest = concept.get("nearest")
        if not isinstance(nearest, dict) or not str(
                nearest.get("why") or "").strip():
            findings.append(Finding(
                SEMANTIC_CLAUSE, "semantic-declarations",
                f"nearest-concept:{cid}",
                f"concept {cid!r} names no nearest existing concept with a "
                f"reason it is distinct (or concept null with \"none -- "
                f"first of its operation\"); the justification is what the "
                f"registration review reads, because the labels alone can "
                f"be chosen to evade the mechanical check"))


def _pair_key(registry, a, b):
    """Canonical spellings, sorted, so the key names the surface element
    and stays stable whichever concept is visited first."""
    names = sorted(registry["concepts"][c]["canonical"] for c in (a, b))
    return "+".join(names)


def check_semantic_uniformity(manifest, registry, findings, *,
                              req_keys=None, **_):
    """Same operation, one concept, one grammar.

    Two live concepts sharing (operation, target, source) are one operation
    registered twice. Differing grammars is a `grammar-split` -- the
    IM-342 instance, a fused NAME=PATH operand on create and a selector
    plus an op flag on edit; matching grammars under two spellings is a
    `spelling-split`. Either is licensed only by a requirement key naming
    the capability that makes the split deliberate (`semantics.licenses`),
    the same licence currency the value-space deviations use.
    """
    if req_keys is None:
        req_keys = requirement_keys()
    concepts = registry["concepts"]
    live = set()
    for carried in live_concepts_by_verb(manifest, registry).values():
        live |= carried

    groups = {}
    for cid in sorted(live):
        key = semantic_tuple(concepts[cid])
        if key is not None:
            groups.setdefault(key, []).append(cid)

    licences = {}
    for lic in registry["semantics"].get("licenses", []):
        a, b = sorted(lic["concepts"])
        licences[(a, b)] = lic
    seen_pairs = set()

    for key, members in sorted(groups.items()):
        for i, a in enumerate(members):
            for b in members[i + 1:]:
                pair = tuple(sorted((a, b)))
                seen_pairs.add(pair)
                lic = licences.get(pair)
                pair_key = _pair_key(registry, a, b)
                if lic is not None:
                    if lic["licensed_by"] not in req_keys:
                        findings.append(Finding(
                            SEMANTIC_CLAUSE, "semantic-uniformity",
                            f"unknown-license:{pair_key}:"
                            f"{lic['licensed_by']}",
                            f"the semantic licence for {pair_key} cites "
                            f"{lic['licensed_by']!r}, which is not a [REQ:] "
                            f"key in docs/requirements.md"))
                    continue
                ga = concepts[a].get("grammar")
                gb = concepts[b].get("grammar")
                op = "/".join(key)
                if ga != gb:
                    findings.append(Finding(
                        SEMANTIC_CLAUSE, "semantic-uniformity",
                        f"grammar-split:{pair_key}",
                        f"{concepts[a]['canonical']} ({a}, {ga}) and "
                        f"{concepts[b]['canonical']} ({b}, {gb}) are one "
                        f"operation ({op}) in two grammars; an agent that "
                        f"learned one carries it to the other and exits 2. "
                        f"Converge the grammar, or license the split with "
                        f"the requirement key documenting it"))
                else:
                    findings.append(Finding(
                        SEMANTIC_CLAUSE, "semantic-uniformity",
                        f"spelling-split:{pair_key}",
                        f"{concepts[a]['canonical']} ({a}) and "
                        f"{concepts[b]['canonical']} ({b}) are one operation "
                        f"({op}) in one grammar ({ga}) under two concepts; "
                        f"one operation is one concept with one spelling"))

    for pair, lic in sorted(licences.items()):
        if pair not in seen_pairs:
            findings.append(Finding(
                SEMANTIC_CLAUSE, "semantic-uniformity",
                f"obsolete-semantic-license:{_pair_key(registry, *pair)}",
                f"the semantic licence for {', '.join(pair)} covers no "
                f"split any more -- the concepts converged or diverged in "
                f"meaning, so drop the licence"))


def check_verb_parity(manifest, registry, findings, **_):
    """Sibling verbs offer the same operations on the targets they share.

    A declared family (create/edit first) scopes a set of targets; every
    concept carried by one member whose target is in scope and whose
    grammar takes part in parity (modifiers and selectors qualify another
    flag's operation, so they are measured through it) must have its
    (operation, target, source) on every other member. A gap is a finding,
    waivable to an open owner; a permanent "does not apply" is a
    `parity_exemptions` row naming the decision issue, shrink-only like a
    class-contract exemption.
    """
    sem = registry["semantics"]
    concepts = registry["concepts"]
    grammars = sem["grammars"]
    carried = live_concepts_by_verb(manifest, registry)
    live_paths = {v["path"] for v in manifest["verbs"]}
    exemptions = {(e["family"], e["verb"], e["concept"]): e
                  for e in sem.get("parity_exemptions", [])}
    claimed = set()

    for family in sem.get("families", []):
        name = family["name"]
        for path in family["verbs"]:
            if path not in live_paths:
                findings.append(Finding(
                    SEMANTIC_CLAUSE, "verb-parity",
                    f"obsolete-family-verb:{name}:{path}",
                    f"family {name!r} names `{path}`, which the surface no "
                    f"longer carries"))
        scope = set(family["targets"])

        def in_scope(cid):
            c = concepts[cid]
            return (semantic_tuple(c) is not None and c["target"] in scope
                    and grammars.get(c.get("grammar"), {}).get("parity"))

        offered = {path: {semantic_tuple(concepts[c])
                          for c in carried.get(path, set()) if in_scope(c)}
                   for path in family["verbs"]}
        for path in family["verbs"]:
            for cid in sorted(c for c in carried.get(path, set())
                              if in_scope(c)):
                want = semantic_tuple(concepts[cid])
                for other in family["verbs"]:
                    if other == path or other not in live_paths:
                        continue
                    ex_key = (name, other, cid)
                    if want in offered[other]:
                        if ex_key in exemptions:
                            claimed.add(ex_key)
                            findings.append(Finding(
                                SEMANTIC_CLAUSE, "verb-parity",
                                f"obsolete-parity-exemption:"
                                f"{concepts[cid]['canonical']}@{other}",
                                f"`{other}` is exempted from {cid!r} and now "
                                f"offers its operation -- remove the "
                                f"exemption"))
                        continue
                    if ex_key in exemptions:
                        claimed.add(ex_key)
                        continue
                    findings.append(Finding(
                        SEMANTIC_CLAUSE, "verb-parity",
                        f"verb-parity:{concepts[cid]['canonical']}@{other}",
                        f"`{path}` offers {concepts[cid]['canonical']} "
                        f"({'/'.join(want)}) and its sibling `{other}` "
                        f"(family {name!r}) offers no concept with that "
                        f"operation; an agent that learned it on one sibling "
                        f"exits 2 on the other. Add it, or record why the "
                        f"operation does not apply there"))

    for key in sorted(set(exemptions) - claimed):
        fam, path, cid = key
        findings.append(Finding(
            SEMANTIC_CLAUSE, "verb-parity",
            f"unreachable-parity-exemption:{fam}:{cid}@{path}",
            f"the parity exemption for {cid!r} on `{path}` (family {fam!r}) "
            f"names no obligation the family makes -- the concept left the "
            f"family's scope, or no sibling carries it"))


# --------------------------------------------------------------------------
# waiver reconciliation

CHECKS = (
    check_registry_completeness,
    check_meaning_uniformity,
    check_value_space,
    check_synonym_uniformity,
    check_positional_vocabulary,
    check_class_contract,
    check_long_flags_only,
    check_semantic_declarations,
    check_semantic_uniformity,
    check_verb_parity,
)

# A waiver can never suppress a finding ABOUT the declarations themselves.
# Otherwise the baseline could be made to stop shrinking by waiving the
# check that enforces the shrinking.
UNWAIVABLE_PREFIXES = (
    "dest-divergence:",
    "obsolete-waiver:", "closed-waiver-issue:", "obsolete-spelling:",
    "obsolete-deviation:", "obsolete-dest:", "obsolete-exemption:",
    "obsolete-collision:", "unreachable-exemption:", "unknown-license:",
    "unknown-exemption-decision:",
    "obsolete-positional:",
    "unowned-unenforced:",
    "semantic-fields:", "nearest-concept:",
    "obsolete-semantic-license:", "obsolete-parity-exemption:",
    "unreachable-parity-exemption:", "obsolete-family-verb:",
)


def lint(manifest, registry, *, issue_status=None, req_keys=None):
    """Run every check and reconcile findings against the waiver baseline.

    Returns (unwaived, waived) where `waived` pairs each suppressed finding
    with the waiver that suppressed it. `issue_status` is an optional
    callable mapping an issue id to its status; when given, a waiver naming
    a closed issue is itself a finding, so is an `unenforced` entry whose
    ownership rests on a closed or missing issue (an entry naming an
    `enforced_by` authority needs no open issue -- IM-282), and so is an
    exemption whose `decided_by` the store does not have (closed is fine --
    that field is provenance, not ownership). It is injected rather than resolved
    here so the checks stay hermetic: tests point it at a fixture, the CLI
    points it at the real store.
    """
    findings = []
    for check in CHECKS:
        check(manifest, registry, findings, req_keys=req_keys)

    waivers = {w["key"]: w for w in registry.get("waivers", [])}
    found = {f.key for f in findings}

    for key in sorted(waivers):
        waiver = waivers[key]
        clause = waiver.get("clause", "surface.vocabulary-registry")
        if key not in found:
            findings.append(Finding(
                clause, "waiver-baseline", f"obsolete-waiver:{key}",
                f"the {waiver['issue']} waiver for {key!r} matches no "
                f"finding -- the violation is gone and the waiver is all "
                f"that is left. The baseline is shrink-only: remove it"))
        if issue_status is not None:
            status = issue_status(waiver["issue"])
            if status in CLOSED_STATUSES:
                findings.append(Finding(
                    clause, "waiver-baseline", f"closed-waiver-issue:{key}",
                    f"{waiver['issue']} is {status}, so its waiver for "
                    f"{key!r} has no owner; either the fix landed (remove "
                    f"the waiver) or it did not (reopen the issue)"))
            elif status is None:
                findings.append(Finding(
                    clause, "waiver-baseline", f"closed-waiver-issue:{key}",
                    f"the waiver for {key!r} names {waiver['issue']}, which "
                    f"the store does not have"))

    if issue_status is not None:
        for entry in registry.get("unenforced", []):
            if entry.get("enforced_by"):
                # An existing authority satisfies the entry; its `issues`
                # list, if any, is context rather than ownership (IM-282).
                continue
            for issue_id in entry.get("issues", []):
                status = issue_status(issue_id)
                if status in CLOSED_STATUSES:
                    findings.append(Finding(
                        entry["clause"], "unenforced-owner",
                        f"unowned-unenforced:{entry['clause']}:{issue_id}",
                        f"the `unenforced` entry for {entry['clause']} names "
                        f"{issue_id} as an owner, and that issue is "
                        f"{status} -- either the measurement landed (name "
                        f"it in `enforced_by`) or it did not (give the gap "
                        f"an open owner). A closed owner is how this table "
                        f"drifted through a release unnoticed (IM-282)"))
                elif status is None:
                    findings.append(Finding(
                        entry["clause"], "unenforced-owner",
                        f"unowned-unenforced:{entry['clause']}:{issue_id}",
                        f"the `unenforced` entry for {entry['clause']} names "
                        f"{issue_id} as an owner, which the store does not "
                        f"have"))

        for ex in registry.get("class_contract", {}).get("exemptions", []):
            if issue_status(ex["decided_by"]) is None:
                findings.append(Finding(
                    "surface.verb-class-contract", "class-contract",
                    f"unknown-exemption-decision:{ex['verb']}:{ex['flag']}",
                    f"the exemption for {ex['flag']} on `{ex['verb']}` "
                    f"records {ex['decided_by']} as the decision that "
                    f"vetted it, which the store does not have. An "
                    f"exemption's decided_by is provenance, so a closed "
                    f"decision issue is fine -- a missing one is not"))

        sem = registry.get("semantics", {})
        decisions = [(f"family:{fam['name']}", fam["decided_by"])
                     for fam in sem.get("families", [])]
        decisions += [(f"parity:{ex['verb']}:{ex['concept']}",
                       ex["decided_by"])
                      for ex in sem.get("parity_exemptions", [])]
        for where, issue_id in decisions:
            if issue_status(issue_id) is None:
                findings.append(Finding(
                    SEMANTIC_CLAUSE, "verb-parity",
                    f"unknown-exemption-decision:{where}",
                    f"the {where} declaration records {issue_id} as the "
                    f"decision that vetted it, which the store does not "
                    f"have"))

    unwaived, waived = [], []
    for finding in findings:
        waivable = not finding.key.startswith(UNWAIVABLE_PREFIXES)
        if waivable and finding.key in waivers:
            waived.append((finding, waivers[finding.key]))
        else:
            unwaived.append(finding)
    return unwaived, waived
