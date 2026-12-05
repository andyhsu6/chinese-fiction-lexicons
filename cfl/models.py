"""Dataclass models for Chinese fiction lexicon scanning.

Standard library only: zero third-party runtime dependencies.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

__all__ = [
    "LexiconEntry",
    "LexiconPack",
    "BanRef",
    "ScalePattern",
    "BanRule",
    "MatchHit",
    "ScriptHit",
    "ScanReport",
    "ImportPreviewItem",
    "ImportPreviewResult",
]


@dataclass
class LexiconEntry:
    """A single lexicon entry.

    Match mode is either literal text or a regular expression. There is
    deliberately no ``level`` field.
    """

    term: str
    match_mode: str = "literal"
    category: str = ""
    min_occurrences: int = 1
    note: str = ""
    exemptions: tuple[str, ...] = ()
    enabled: bool = True


@dataclass
class LexiconPack:
    """A named collection of lexicon entries."""

    lexicon_key: str
    name: str
    lexicon_type: str = "domain"
    version: str = "1.0.0"
    schema_version: str = "1.0"
    description: str = ""
    exemptions: tuple[str, ...] = ()
    entries: tuple[LexiconEntry, ...] = ()
    source_path: str = ""


@dataclass
class BanRef:
    """A reference from a ban rule to a lexicon pack."""

    lexicon_key: str
    mode: str = "hard_ban"


@dataclass
class ScalePattern:
    """A pattern describing scale/inflation phrasing."""

    term: str
    category: str = ""
    note: str = ""


@dataclass
class BanRule:
    """A rule combining ban references, allowances and extra terms."""

    rule_key: str
    name: str
    version: str = "1.0.0"
    schema_version: str = "1.0"
    description: str = ""
    match_genres: tuple[str, ...] = ()
    ban_refs: tuple[BanRef, ...] = ()
    allow_refs: tuple[str, ...] = ()
    extra_terms: tuple[LexiconEntry, ...] = ()
    scale_patterns: tuple[ScalePattern, ...] = ()
    exemptions: tuple[str, ...] = ()
    source_path: str = ""


@dataclass
class MatchHit:
    """One term occurrence span found while scanning a single text.

    Each matched span produces its own ``MatchHit`` entry (with its own
    ``start``/``end`` and ``matched_text``). ``occurrences`` records the total
    number of occurrences of ``(term, match_mode)`` within that single scanned
    document/chapter for contextual display only. Downstream multi-chapter
    aggregators MUST count ``MatchHit`` items (+1 per hit) and MUST NOT sum
    ``hit.occurrences`` across hits (which would square single-document counts).
    """

    term: str
    matched_text: str
    start: int
    end: int
    channel: str
    category: str = ""
    note: str = ""
    sources: tuple[str, ...] = ()
    match_mode: str = "literal"
    occurrences: int = 1

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ScriptHit:
    """A simplified/traditional script variant hit."""

    char: str
    suggested: str
    index: int
    mode: str
    context: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ScanReport:
    """Result of scanning a single document.

    ``hits`` (hard-ban channel) and ``warnings`` (warning channel) are both
    span-expanded lists: every matched occurrence yields one :class:`MatchHit`.
    ``has_hard_issues`` is ``bool(hits or script_hits)``; warnings alone keep
    ``has_hard_issues`` as ``False``.
    """

    label: str = ""
    genre: str = ""
    script_mode: str = "zh-Hans"
    applied_rules: tuple[str, ...] = ()
    hits: list[MatchHit] = field(default_factory=list)
    warnings: list[MatchHit] = field(default_factory=list)
    script_hits: list[ScriptHit] = field(default_factory=list)

    @property
    def has_hard_issues(self) -> bool:
        return bool(self.hits or self.script_hits)

    def to_dict(self) -> dict[str, Any]:
        return {
            "label": self.label,
            "genre": self.genre,
            "script_mode": self.script_mode,
            "applied_rules": list(self.applied_rules),
            "hits": [hit.to_dict() for hit in self.hits],
            "warnings": [hit.to_dict() for hit in self.warnings],
            "script_hits": [hit.to_dict() for hit in self.script_hits],
        }


@dataclass
class ImportPreviewItem:
    """One item in an import preview."""

    term: str
    category: str = ""
    status: str = "keep"
    reason: str = ""


@dataclass
class ImportPreviewResult:
    """Grouped result of previewing a lexicon import."""

    source_name: str = ""
    total_raw: int = 0
    kept: list[ImportPreviewItem] = field(default_factory=list)
    common_flagged: list[ImportPreviewItem] = field(default_factory=list)
    duplicates: list[ImportPreviewItem] = field(default_factory=list)
    filtered: list[ImportPreviewItem] = field(default_factory=list)
