"""DAG rule resolver: load lexicons/rules and compute a resolved scan plan.

Only the Python standard library is used. This module deliberately performs
*no* JSON-schema validation beyond the contract-critical checks described in
the Task 3 spec; the broader data validator lives elsewhere.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from cfl.ac_automaton import normalize_text_1to1
from cfl.models import (
    BanRef,
    BanRule,
    LexiconEntry,
    LexiconPack,
    ScalePattern,
)

__all__ = [
    "load_lexicon_file",
    "load_rule_file",
    "LexiconRegistry",
    "ResolvedEntry",
    "ResolvedPlan",
    "resolve_rules",
]

_VALID_LEXICON_TYPES = ("domain", "warning")
_VALID_MATCH_MODES = ("literal", "regex")
_VALID_BAN_MODES = ("hard_ban", "warning_only")

_HARD_BAN = "hard_ban"
_WARNING_ONLY = "warning_only"
_STYLE_WARNING = "style_warning"


# ---------------------------------------------------------------------------
# Low-level parsing helpers
# ---------------------------------------------------------------------------


def _read_json(path: Path) -> dict[str, Any]:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"{path}: top-level JSON value must be an object")
    return raw


def _as_str_tuple(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        return (value,) if value else ()
    if isinstance(value, (list, tuple)):
        return tuple(str(item) for item in value if isinstance(item, (str, int)))
    return ()


def _parse_entry(data: Any, *, where: str) -> LexiconEntry:
    if not isinstance(data, dict):
        raise ValueError(f"{where}: entry must be an object, got {type(data)!r}")
    term = data.get("term")
    if not isinstance(term, str) or not term:
        raise ValueError(f"{where}: entry 'term' must be a non-empty string")

    match_mode = data.get("match_mode", "literal")
    if match_mode not in _VALID_MATCH_MODES:
        raise ValueError(
            f"{where}: invalid match_mode {match_mode!r}; "
            f"expected one of {_VALID_MATCH_MODES}"
        )

    min_occurrences = data.get("min_occurrences", 1)
    if (
        not isinstance(min_occurrences, int)
        or isinstance(min_occurrences, bool)
        or min_occurrences < 1
    ):
        raise ValueError(
            f"{where}: min_occurrences must be an integer >= 1, "
            f"got {min_occurrences!r}"
        )

    enabled = data.get("enabled", True)
    if not isinstance(enabled, bool):
        enabled = bool(enabled)

    return LexiconEntry(
        term=term,
        match_mode=match_mode,
        category=str(data.get("category", "")),
        min_occurrences=min_occurrences,
        note=str(data.get("note", "")),
        exemptions=_as_str_tuple(data.get("exemptions")),
        enabled=enabled,
    )


def _coerce_ban_ref(item: Any) -> BanRef:
    if isinstance(item, BanRef):
        key = item.lexicon_key
        mode = item.mode
    elif isinstance(item, str):
        key = item
        mode = _HARD_BAN
    elif isinstance(item, dict):
        key = item.get("lexicon_key")
        mode = item.get("mode", _HARD_BAN)
    else:
        raise ValueError(
            f"invalid ban_ref {item!r}; expected BanRef, dict or str"
        )

    if not isinstance(key, str) or not key:
        raise ValueError(f"invalid ban_ref lexicon_key {key!r}")
    if mode not in _VALID_BAN_MODES:
        raise ValueError(
            f"invalid ban_ref mode {mode!r}; expected one of {_VALID_BAN_MODES}"
        )
    return BanRef(lexicon_key=key, mode=mode)


def _coerce_entry(item: Any, *, where: str) -> LexiconEntry:
    if isinstance(item, LexiconEntry):
        return item
    if isinstance(item, str):
        if not item:
            raise ValueError(f"{where}: extra term must be a non-empty string")
        return LexiconEntry(term=item)
    if isinstance(item, dict):
        return _parse_entry(item, where=where)
    raise ValueError(
        f"{where}: expected LexiconEntry, dict or str, got {type(item)!r}"
    )


# ---------------------------------------------------------------------------
# File loaders
# ---------------------------------------------------------------------------


def load_lexicon_file(path: Path) -> LexiconPack:
    """Parse and minimally validate a lexicon JSON file."""

    path = Path(path)
    raw = _read_json(path)

    lexicon_type = raw.get("lexicon_type", "domain")
    if lexicon_type not in _VALID_LEXICON_TYPES:
        raise ValueError(
            f"{path}: invalid lexicon_type {lexicon_type!r}; "
            f"expected one of {_VALID_LEXICON_TYPES}"
        )

    entries_raw = raw.get("entries", [])
    if not isinstance(entries_raw, list):
        raise ValueError(f"{path}: 'entries' must be a list")

    entries: list[LexiconEntry] = []
    for index, item in enumerate(entries_raw):
        if not isinstance(item, dict):
            raise ValueError(
                f"{path}: entries[{index}] must be an object"
            )
        if lexicon_type == "domain" and "level" in item:
            raise ValueError(
                f"{path}: domain lexicon entry {item.get('term')!r} must not "
                "contain a 'level' field"
            )
        entries.append(_parse_entry(item, where=f"{path}: entries[{index}]"))

    return LexiconPack(
        lexicon_key=str(raw.get("lexicon_key", "")),
        name=str(raw.get("name", "")),
        lexicon_type=lexicon_type,
        version=str(raw.get("version", "1.0.0")),
        schema_version=str(raw.get("schema_version", "1.0")),
        description=str(raw.get("description", "")),
        exemptions=_as_str_tuple(raw.get("exemptions")),
        entries=tuple(entries),
        source_path=str(path),
    )


def load_rule_file(path: Path) -> BanRule:
    """Parse and minimally validate a rule JSON file."""

    path = Path(path)
    raw = _read_json(path)

    ban_refs_raw = raw.get("ban_refs", [])
    if not isinstance(ban_refs_raw, list):
        raise ValueError(f"{path}: 'ban_refs' must be a list")
    ban_refs = tuple(_coerce_ban_ref(item) for item in ban_refs_raw)

    allow_refs_raw = raw.get("allow_refs", [])
    if not isinstance(allow_refs_raw, list):
        raise ValueError(f"{path}: 'allow_refs' must be a list")
    allow_refs: list[str] = []
    for item in allow_refs_raw:
        if isinstance(item, str):
            key = item
        elif isinstance(item, dict):
            key = item.get("lexicon_key")
        else:
            raise ValueError(
                f"{path}: invalid allow_ref {item!r}; expected str or dict"
            )
        if not isinstance(key, str) or not key:
            raise ValueError(f"{path}: invalid allow_ref lexicon_key {key!r}")
        allow_refs.append(key)

    extra_terms_raw = raw.get("extra_terms", [])
    if not isinstance(extra_terms_raw, list):
        raise ValueError(f"{path}: 'extra_terms' must be a list")
    extra_terms = tuple(
        _coerce_entry(item, where=f"{path}: extra_terms")
        for item in extra_terms_raw
    )

    scale_raw = raw.get("scale_patterns", [])
    if not isinstance(scale_raw, list):
        raise ValueError(f"{path}: 'scale_patterns' must be a list")
    scale_patterns: list[ScalePattern] = []
    for item in scale_raw:
        if isinstance(item, str):
            scale_patterns.append(ScalePattern(term=item))
        elif isinstance(item, dict):
            term = item.get("term")
            if not isinstance(term, str) or not term:
                raise ValueError(
                    f"{path}: scale_patterns entry 'term' must be a "
                    "non-empty string"
                )
            scale_patterns.append(
                ScalePattern(
                    term=term,
                    category=str(item.get("category", "")),
                    note=str(item.get("note", "")),
                )
            )
        else:
            raise ValueError(
                f"{path}: invalid scale_pattern {item!r}; "
                "expected str or dict"
            )

    return BanRule(
        rule_key=str(raw.get("rule_key", "")),
        name=str(raw.get("name", "")),
        version=str(raw.get("version", "1.0.0")),
        schema_version=str(raw.get("schema_version", "1.0")),
        description=str(raw.get("description", "")),
        match_genres=_as_str_tuple(raw.get("match_genres")),
        ban_refs=ban_refs,
        allow_refs=tuple(allow_refs),
        extra_terms=extra_terms,
        scale_patterns=tuple(scale_patterns),
        exemptions=_as_str_tuple(raw.get("exemptions")),
        source_path=str(path),
    )


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------


@dataclass
class LexiconRegistry:
    """All discovered lexicon packs and ban rules keyed by their identifiers."""

    lexicons: dict[str, LexiconPack] = field(default_factory=dict)
    rules: dict[str, BanRule] = field(default_factory=dict)

    @classmethod
    def from_dirs(
        cls,
        root_dir: Path,
        extra_dirs: Iterable[Path] = (),
    ) -> "LexiconRegistry":
        registry = cls()
        base_dirs = [Path(root_dir)]
        base_dirs.extend(Path(item) for item in extra_dirs)

        for base in base_dirs:
            lexicon_dir = base / "lexicons"
            if lexicon_dir.is_dir():
                for path in sorted(lexicon_dir.glob("*.json")):
                    pack = load_lexicon_file(path)
                    registry.lexicons[pack.lexicon_key] = pack

            rule_dir = base / "rules"
            if rule_dir.is_dir():
                for path in sorted(rule_dir.glob("*.json")):
                    rule = load_rule_file(path)
                    registry.rules[rule.rule_key] = rule

        return registry

    def warning_packs(self) -> list[LexiconPack]:
        """Return every ``lexicon_type == "warning"`` pack sorted by key."""

        return sorted(
            (
                pack
                for pack in self.lexicons.values()
                if pack.lexicon_type == "warning"
            ),
            key=lambda pack: pack.lexicon_key,
        )


# ---------------------------------------------------------------------------
# Resolved plan data
# ---------------------------------------------------------------------------


@dataclass
class ResolvedEntry:
    """A single entry bound to its source and target channel."""

    entry: LexiconEntry
    source: str
    channel: str
    lexicon_exemptions: tuple[str, ...] = ()


@dataclass
class ResolvedPlan:
    """A fully resolved, deterministic scan plan."""

    genre: str = ""
    applied_rules: tuple[str, ...] = ()
    effective_ban_refs: dict[str, str] = field(default_factory=dict)
    allowed_lexicon_keys: tuple[str, ...] = ()
    hard_ban_entries: tuple[ResolvedEntry, ...] = ()
    warning_only_entries: tuple[ResolvedEntry, ...] = ()
    scale_patterns: tuple[tuple[ScalePattern, str], ...] = ()
    global_exemptions: tuple[str, ...] = ()
    warning_packs: list[LexiconPack] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Resolution
# ---------------------------------------------------------------------------


def _normalize_genre(value: str) -> str:
    return "".join(value.split()).casefold()


def resolve_rules(
    registry: LexiconRegistry,
    *,
    genre: str = "",
    rule_keys: Iterable[str] | None = None,
    disabled_ban_refs: Iterable[str] = (),
    extra_ban_refs: Iterable[BanRef | dict | str] = (),
    extra_forbidden_terms: Iterable[str | dict | LexiconEntry] = (),
    exempt_terms: Iterable[str] = (),
) -> ResolvedPlan:
    """Resolve the four-step merge pipeline into a :class:`ResolvedPlan`."""

    matched_rules: list[BanRule] = []

    if rule_keys is not None:
        for key in rule_keys:
            rule = registry.rules.get(key)
            if rule is None:
                raise ValueError(f"unknown rule_key {key!r}")
            matched_rules.append(rule)
    elif genre.strip():
        normalized_genre = _normalize_genre(genre)
        for key in sorted(registry.rules):
            rule = registry.rules[key]
            for keyword in rule.match_genres:
                token = keyword.strip().casefold()
                if token and token in normalized_genre:
                    matched_rules.append(rule)
                    break

    def _validate_domain_lexicon_ref(ref: str) -> str:
        if not isinstance(ref, str) or not ref.startswith("lexicon:"):
            raise ValueError(
                f"invalid lexicon reference {ref!r}; expected a "
                "'lexicon:...' key"
            )
        pack = registry.lexicons.get(ref)
        if pack is None:
            raise ValueError(f"unknown lexicon reference {ref!r}")
        if pack.lexicon_type != "domain":
            raise ValueError(
                f"lexicon reference {ref!r} must be a domain lexicon, "
                f"got {pack.lexicon_type!r}"
            )
        return ref

    # Step 1: merge ban_refs across all matched rules (hard_ban wins).
    merged: dict[str, str] = {}
    for rule in matched_rules:
        for ref in rule.ban_refs:
            key = _validate_domain_lexicon_ref(ref.lexicon_key)
            if ref.mode not in _VALID_BAN_MODES:
                raise ValueError(
                    f"invalid ban_ref mode {ref.mode!r} for {key!r}"
                )
            if key not in merged or (
                merged[key] == _WARNING_ONLY and ref.mode == _HARD_BAN
            ):
                merged[key] = ref.mode

    # Step 2: subtract disabled_ban_refs.
    for key in disabled_ban_refs:
        merged.pop(key, None)

    # Step 3: merge extra_ban_refs (hard_ban wins on conflict).
    for item in extra_ban_refs:
        ref = _coerce_ban_ref(item)
        key = _validate_domain_lexicon_ref(ref.lexicon_key)
        if key not in merged or (
            merged[key] == _WARNING_ONLY and ref.mode == _HARD_BAN
        ):
            merged[key] = ref.mode

    # Step 4: subtract allow_refs (always wins).
    allow_keys: list[str] = []
    for rule in matched_rules:
        for key in rule.allow_refs:
            _validate_domain_lexicon_ref(key)
            if key not in allow_keys:
                allow_keys.append(key)
    allow_set = set(allow_keys)
    for key in allow_set:
        merged.pop(key, None)

    effective_ban_refs = dict(sorted(merged.items()))

    # Term-level allowed sets collected from every allow_refs pack.
    allowed_literal_norms: set[str] = set()
    allowed_regex_terms: set[str] = set()
    for key in allow_keys:
        for entry in registry.lexicons[key].entries:
            if not entry.enabled:
                continue
            if entry.match_mode == "literal":
                allowed_literal_norms.add(normalize_text_1to1(entry.term))
            elif entry.match_mode == "regex":
                allowed_regex_terms.add(entry.term)

    def _is_allowed(entry: LexiconEntry) -> bool:
        if entry.match_mode == "literal":
            return normalize_text_1to1(entry.term) in allowed_literal_norms
        if entry.match_mode == "regex":
            return entry.term in allowed_regex_terms
        return False

    hard_ban_entries: list[ResolvedEntry] = []
    warning_only_entries: list[ResolvedEntry] = []

    # Enabled entries from effective_ban_refs packs.
    for key in sorted(effective_ban_refs):
        pack = registry.lexicons[key]
        channel = effective_ban_refs[key]
        for entry in pack.entries:
            if not entry.enabled or _is_allowed(entry):
                continue
            resolved = ResolvedEntry(
                entry=entry,
                source=key,
                channel=channel,
                lexicon_exemptions=tuple(pack.exemptions),
            )
            if channel == _HARD_BAN:
                hard_ban_entries.append(resolved)
            else:
                warning_only_entries.append(resolved)

    # Rule-level extra_terms (hard ban, subject to allowed_terms subtraction).
    for rule in matched_rules:
        for entry in rule.extra_terms:
            if not entry.enabled or _is_allowed(entry):
                continue
            hard_ban_entries.append(
                ResolvedEntry(
                    entry=entry,
                    source=rule.rule_key,
                    channel=_HARD_BAN,
                )
            )

    # Caller-level extra_forbidden_terms (hard ban, NOT subtracted).
    for item in extra_forbidden_terms:
        entry = _coerce_entry(item, where="extra_forbidden_terms")
        if not entry.enabled:
            continue
        hard_ban_entries.append(
            ResolvedEntry(
                entry=entry,
                source="caller:extra_forbidden_terms",
                channel=_HARD_BAN,
            )
        )

    # Scale patterns from every matched rule.
    scale_patterns: list[tuple[ScalePattern, str]] = []
    for rule in matched_rules:
        for pattern in rule.scale_patterns:
            scale_patterns.append((pattern, rule.rule_key))

    # Merged global exemptions, deterministic and de-duplicated.
    global_exemptions: list[str] = []
    seen_exemptions: set[str] = set()

    def _add_exemptions(values: Iterable[str]) -> None:
        for value in values:
            if value and value not in seen_exemptions:
                seen_exemptions.add(value)
                global_exemptions.append(value)

    for key in sorted(effective_ban_refs):
        _add_exemptions(registry.lexicons[key].exemptions)
    for rule in matched_rules:
        _add_exemptions(rule.exemptions)
    _add_exemptions(exempt_terms)

    return ResolvedPlan(
        genre=genre,
        applied_rules=tuple(rule.rule_key for rule in matched_rules),
        effective_ban_refs=effective_ban_refs,
        allowed_lexicon_keys=tuple(allow_keys),
        hard_ban_entries=tuple(hard_ban_entries),
        warning_only_entries=tuple(warning_only_entries),
        scale_patterns=tuple(scale_patterns),
        global_exemptions=tuple(global_exemptions),
        warning_packs=registry.warning_packs(),
    )
