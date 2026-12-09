"""Compiled local scanner that executes a :class:`ResolvedPlan`.

Only the Python standard library is used. The scanner freezes one execution
pipeline per channel (hard vs warning) so that a longer warning hit can never
swallow a shorter hard-ban hit, and an under-threshold long term can never
swallow a valid short term.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path

from cfl.ac_automaton import (
    AhoCorasickMatcher,
    check_ascii_boundary,
    dedupe_contained_hits,
    filter_exempt_spans,
    normalize_text_1to1,
)
from cfl.models import LexiconEntry, MatchHit, ScanReport
from cfl.resolver import ResolvedPlan
from cfl.script_purity import (
    ScriptPurityMaps,
    check_script_purity,
    load_script_purity_maps,
)
from cfl.segmenter import (
    Segmenter,
    build_boundary_index,
    get_builtin_segmenter,
    is_pure_cjk,
    span_is_covered,
)

__all__ = ["CompiledScanner"]

_VALID_SCRIPT_MODES = ("zh-Hans", "zh-Hant", "off")
_VALID_ZH_BOUNDARY_MODES = ("auto", "off")

_HARD_BAN = "hard_ban"


# ---------------------------------------------------------------------------
# Internal bindings and channel data
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _Bind:
    """Everything one scanner pattern needs to emit a :class:`MatchHit`."""

    term: str
    match_mode: str
    source: str
    channel: str
    category: str
    note: str
    min_occurrences: int
    entry_exemptions: tuple[str, ...] = ()
    norm_term: str = ""
    needs_zh_boundary: bool = False


@dataclass
class _Channel:
    literal_binds: list[_Bind] = field(default_factory=list)
    regex_pairs: list[tuple[re.Pattern[str], _Bind]] = field(
        default_factory=list
    )
    exempt_terms: tuple[str, ...] = ()
    term_exemptions: dict[str, tuple[str, ...]] = field(default_factory=dict)
    matcher: AhoCorasickMatcher | None = None


def _bind_from_entry(
    entry: LexiconEntry,
    source: str,
    channel: str,
    fold_map: dict[str, str] | None,
    zh_boundary_max_len: int,
) -> _Bind:
    match_mode = entry.match_mode
    if match_mode not in ("literal", "regex"):
        match_mode = "literal"
    norm_term = normalize_text_1to1(
        entry.term, char_map=fold_map, fold_ascii_case=True
    )
    needs_zh_boundary = (
        match_mode == "literal"
        and is_pure_cjk(norm_term)
        and 2 <= len(norm_term) <= zh_boundary_max_len
    )
    return _Bind(
        term=entry.term,
        match_mode=match_mode,
        source=source,
        channel=channel,
        category=entry.category,
        note=entry.note,
        min_occurrences=entry.min_occurrences,
        entry_exemptions=tuple(entry.exemptions),
        norm_term=norm_term,
        needs_zh_boundary=needs_zh_boundary,
    )


def _aggregate_term_exemptions(
    binds: list[_Bind],
) -> dict[str, tuple[str, ...]]:
    aggregated: dict[str, list[str]] = {}
    for bind in binds:
        if not bind.entry_exemptions:
            continue
        bucket = aggregated.setdefault(bind.term, [])
        for term in bind.entry_exemptions:
            if term and term not in bucket:
                bucket.append(term)
    return {term: tuple(values) for term, values in aggregated.items()}


class CompiledScanner:
    """A scanner compiled from a :class:`ResolvedPlan`."""

    def __init__(
        self,
        *,
        genre: str,
        applied_rules: tuple[str, ...],
        global_exemptions: tuple[str, ...],
        script_mode: str,
        script_maps: ScriptPurityMaps | None,
        fold_map: dict[str, str] | None,
        hard: _Channel,
        warning: _Channel,
        segmenter: Segmenter | None = None,
        zh_boundary_mode: str = "auto",
        zh_boundary_max_len: int = 2,
    ) -> None:
        self.genre = genre
        self.applied_rules = applied_rules
        self._global_exemptions = global_exemptions
        self.script_mode = script_mode
        self.script_maps = script_maps
        self._fold_map = fold_map
        self._hard = hard
        self._warning = warning
        self._segmenter = segmenter
        self.zh_boundary_mode = zh_boundary_mode
        self.zh_boundary_max_len = zh_boundary_max_len

    # -- construction -------------------------------------------------------

    @classmethod
    def from_plan(
        cls,
        plan: ResolvedPlan,
        *,
        include_style_warnings: bool = True,
        script_mode: str = "zh-Hans",
        script_maps: ScriptPurityMaps | None = None,
        segmenter: Segmenter | None = None,
        zh_boundary_mode: str = "auto",
        zh_boundary_max_len: int = 2,
        boundary_dict_path: Path | None = None,
        boundary_extra_words: Iterable[str] = (),
    ) -> "CompiledScanner":
        if script_mode not in _VALID_SCRIPT_MODES:
            raise ValueError(
                f"invalid script_mode {script_mode!r}; "
                f"expected one of {_VALID_SCRIPT_MODES}"
            )

        if zh_boundary_mode not in _VALID_ZH_BOUNDARY_MODES:
            raise ValueError(
                f"invalid zh_boundary_mode {zh_boundary_mode!r}; "
                f"expected one of {_VALID_ZH_BOUNDARY_MODES}"
            )

        if (
            not isinstance(zh_boundary_max_len, int)
            or isinstance(zh_boundary_max_len, bool)
            or zh_boundary_max_len < 1
        ):
            raise ValueError(
                f"invalid zh_boundary_max_len {zh_boundary_max_len!r}; "
                f"expected a positive int"
            )

        if isinstance(boundary_extra_words, (str, bytes)):
            raise TypeError(
                "boundary_extra_words must be an iterable of str, not str or bytes"
            )
        extra_tuple = tuple(boundary_extra_words)
        for item in extra_tuple:
            if not isinstance(item, str):
                raise TypeError(
                    "boundary_extra_words must contain only str items"
                )

        if (
            zh_boundary_mode == "auto"
            and segmenter is not None
            and extra_tuple
        ):
            raise ValueError(
                "cannot pass both a custom segmenter and non-empty "
                "boundary_extra_words"
            )

        if script_mode != "off" and script_maps is None:
            script_maps = load_script_purity_maps()

        fold_map = (
            script_maps.t2s_fold_map
            if script_mode == "zh-Hant" and script_maps is not None
            else None
        )

        if zh_boundary_mode == "off":
            active_segmenter: Segmenter | None = None
        elif segmenter is not None:
            active_segmenter = segmenter
        else:
            if fold_map and extra_tuple:
                effective_extra_words = tuple(
                    normalize_text_1to1(
                        word,
                        char_map=fold_map,
                        fold_ascii_case=False,
                    )
                    for word in extra_tuple
                )
            else:
                effective_extra_words = extra_tuple
            active_segmenter = get_builtin_segmenter(
                boundary_dict_path, extra_words=effective_extra_words
            )

        # Hard channel: hard-ban entries plus scale patterns.
        hard = _Channel()
        for resolved in plan.hard_ban_entries:
            bind = _bind_from_entry(
                resolved.entry,
                resolved.source,
                resolved.channel,
                fold_map,
                zh_boundary_max_len,
            )
            cls._add_bind(hard, bind, fold_map)
        for scale_pattern, rule_key in plan.scale_patterns:
            bind = _Bind(
                term=scale_pattern.term,
                match_mode="regex",
                source=rule_key,
                channel=_HARD_BAN,
                category=scale_pattern.category,
                note=scale_pattern.note,
                min_occurrences=1,
            )
            cls._add_bind(hard, bind, fold_map)
        hard.exempt_terms = tuple(plan.global_exemptions)
        hard.term_exemptions = _aggregate_term_exemptions(
            hard.literal_binds
        )
        hard.term_exemptions.update(
            _aggregate_term_exemptions([bind for _, bind in hard.regex_pairs])
        )
        if hard.literal_binds:
            hard.matcher = AhoCorasickMatcher(
                [(bind.term, bind) for bind in hard.literal_binds],
                char_map=fold_map,
            )

        # Warning channel: warning-only entries plus optional style warnings.
        warning = _Channel()
        for resolved in plan.warning_only_entries:
            bind = _bind_from_entry(
                resolved.entry,
                resolved.source,
                resolved.channel,
                fold_map,
                zh_boundary_max_len,
            )
            cls._add_bind(warning, bind, fold_map)

        pack_exemptions: list[str] = []
        if include_style_warnings:
            for pack in plan.warning_packs:
                for entry in pack.entries:
                    if not entry.enabled:
                        continue
                    bind = _bind_from_entry(
                        entry,
                        pack.lexicon_key,
                        "style_warning",
                        fold_map,
                        zh_boundary_max_len,
                    )
                    cls._add_bind(warning, bind, fold_map)
                pack_exemptions.extend(pack.exemptions)

        warning.exempt_terms = _merge_terms(
            plan.global_exemptions, pack_exemptions
        )
        warning.term_exemptions = _aggregate_term_exemptions(
            warning.literal_binds
        )
        warning.term_exemptions.update(
            _aggregate_term_exemptions(
                [bind for _, bind in warning.regex_pairs]
            )
        )
        if warning.literal_binds:
            warning.matcher = AhoCorasickMatcher(
                [(bind.term, bind) for bind in warning.literal_binds],
                char_map=fold_map,
            )

        return cls(
            genre=plan.genre,
            applied_rules=plan.applied_rules,
            global_exemptions=plan.global_exemptions,
            script_mode=script_mode,
            script_maps=script_maps,
            fold_map=fold_map,
            hard=hard,
            warning=warning,
            segmenter=active_segmenter,
            zh_boundary_mode=zh_boundary_mode,
            zh_boundary_max_len=zh_boundary_max_len,
        )

    @staticmethod
    def _add_bind(
        channel: _Channel,
        bind: _Bind,
        fold_map: dict[str, str] | None,
    ) -> None:
        if bind.match_mode == "literal":
            channel.literal_binds.append(bind)
        else:
            pattern_source = bind.term
            if fold_map:
                pattern_source = normalize_text_1to1(
                    pattern_source,
                    char_map=fold_map,
                    fold_ascii_case=False,
                )
            channel.regex_pairs.append(
                (re.compile(pattern_source), bind)
            )

    # -- scanning -----------------------------------------------------------

    def scan_text(self, text: str, *, label: str = "") -> ScanReport:
        norm_text = normalize_text_1to1(
            text, char_map=self._fold_map, fold_ascii_case=True
        )
        if self._fold_map:
            regex_text = normalize_text_1to1(
                text, char_map=self._fold_map, fold_ascii_case=False
            )
        else:
            regex_text = text

        boundary_computed = False
        boundary_index: (
            tuple[
                frozenset[int],
                frozenset[int],
                tuple[tuple[int, int], ...],
            ]
            | None
        ) = None

        def get_boundaries() -> (
            tuple[
                frozenset[int],
                frozenset[int],
                tuple[tuple[int, int], ...],
            ]
            | None
        ):
            nonlocal boundary_computed, boundary_index
            if not boundary_computed:
                boundary_computed = True
                if self._segmenter is not None:
                    seg_text = (
                        regex_text
                        if self._fold_map
                        else normalize_text_1to1(
                            text, char_map=None, fold_ascii_case=False
                        )
                    )
                    boundary_index = build_boundary_index(
                        self._segmenter(seg_text), len(seg_text)
                    )
            return boundary_index

        hits = self._scan_channel(
            text, norm_text, regex_text, self._hard, get_boundaries
        )
        warnings = self._scan_channel(
            text, norm_text, regex_text, self._warning, get_boundaries
        )
        script_hits = check_script_purity(
            text,
            mode=self.script_mode,
            maps=self.script_maps,
            exemptions=self._global_exemptions,
        )

        return ScanReport(
            label=label,
            genre=self.genre,
            script_mode=self.script_mode,
            applied_rules=self.applied_rules,
            hits=hits,
            warnings=warnings,
            script_hits=script_hits,
        )

    def scan_directory(
        self, dir_path: Path, *, pattern: str = "*.txt"
    ) -> list[ScanReport]:
        base = Path(dir_path)
        reports: list[ScanReport] = []
        for path in sorted(base.glob(pattern)):
            if not path.is_file():
                continue
            content = path.read_text(encoding="utf-8")
            try:
                label = str(path.relative_to(base))
            except ValueError:
                label = path.name
            reports.append(self.scan_text(content, label=label))
        return reports

    # -- internals ----------------------------------------------------------

    def _scan_channel(
        self,
        text: str,
        norm_text: str,
        regex_text: str,
        channel: _Channel,
        get_boundaries: Callable[
            [],
            tuple[
                frozenset[int],
                frozenset[int],
                tuple[tuple[int, int], ...],
            ]
            | None,
        ],
    ) -> list[MatchHit]:
        # 1. Raw literal and regex hits.
        raw: list[tuple[int, int, _Bind]] = []

        if channel.matcher is not None:
            for start, end, _term, bind in channel.matcher.iter_matches(
                text, normalized=norm_text
            ):
                # 2. ASCII word boundary check for literal hits.
                if not check_ascii_boundary(
                    norm_text, start, end, bind.norm_term
                ):
                    continue
                raw.append((start, end, bind))

        for pattern, bind in channel.regex_pairs:
            for match in pattern.finditer(regex_text):
                start, end = match.span()
                if end <= start:
                    continue
                raw.append((start, end, bind))

        # 2b. CJK word boundary check for short pure-CJK literal hits.
        if self._segmenter is not None and any(
            bind.needs_zh_boundary for _start, _end, bind in raw
        ):
            bounds = get_boundaries()
            if bounds is not None:
                starts, ends, covered = bounds
                raw = [
                    (start, end, bind)
                    for start, end, bind in raw
                    if not bind.needs_zh_boundary
                    or not span_is_covered(covered, start, end)
                    or (start in starts and end in ends)
                ]

        # 3. Scoped exemption filtering.
        spans = self._exempt_spans(text, norm_text, channel)
        tupled: list[tuple[int, int, str, _Bind]] = [
            (start, end, bind.term, bind) for start, end, bind in raw
        ]
        if spans:
            tupled = filter_exempt_spans(tupled, spans)

        # 4. min_occurrences filtering (frequency per term + mode).
        positions: dict[tuple[str, str], set[tuple[int, int]]] = defaultdict(
            set
        )
        for start, end, term, bind in tupled:
            positions[(term, bind.match_mode)].add((start, end))

        def frequency(term: str, mode: str) -> int:
            return len(positions[(term, mode)])

        tupled = [
            hit
            for hit in tupled
            if frequency(hit[2], hit[3].match_mode)
            >= hit[3].min_occurrences
        ]

        # 5. Same-span same-term multi-lexicon merge.
        grouped: dict[tuple[int, int, str], list[_Bind]] = {}
        order: list[tuple[int, int, str]] = []
        for start, end, term, bind in tupled:
            key = (start, end, term)
            bucket = grouped.get(key)
            if bucket is None:
                grouped[key] = [bind]
                order.append(key)
            else:
                bucket.append(bind)

        merged: list[tuple[int, int, str, MatchHit]] = []
        for key in order:
            start, end, term = key
            binds = grouped[key]
            sources: list[str] = []
            note = ""
            category = ""
            for bind in binds:
                if bind.source not in sources:
                    sources.append(bind.source)
                if not note and bind.note:
                    note = bind.note
                if not category and bind.category:
                    category = bind.category

            mode = binds[0].match_mode
            hit = MatchHit(
                term=term,
                matched_text=text[start:end],
                start=start,
                end=end,
                channel=binds[0].channel,
                category=category,
                note=note,
                sources=tuple(sources),
                match_mode=mode,
                occurrences=frequency(term, mode),
            )
            merged.append((start, end, term, hit))

        # 6. Per-channel containment dedupe.
        kept = dedupe_contained_hits(merged)
        return [item[3] for item in kept]

    def _exempt_spans(
        self,
        text: str,
        norm_text: str,
        channel: _Channel,
    ) -> list[tuple[int, int, str | None]]:
        spans: list[tuple[int, int, str | None]] = []

        if channel.exempt_terms:
            terms = [
                (term, index)
                for index, term in enumerate(channel.exempt_terms)
                if term
            ]
            if terms:
                matcher = AhoCorasickMatcher(
                    terms, char_map=self._fold_map
                )
                for start, end, _term, _payload in matcher.iter_matches(
                    text, normalized=norm_text
                ):
                    spans.append((start, end, None))

        if channel.term_exemptions:
            patterns: list[tuple[str, str]] = []
            for term, exemptions in channel.term_exemptions.items():
                for exemption in exemptions:
                    if exemption:
                        patterns.append((exemption, term))
            if patterns:
                matcher = AhoCorasickMatcher(
                    patterns, char_map=self._fold_map
                )
                for start, end, _term, target in matcher.iter_matches(
                    text, normalized=norm_text
                ):
                    spans.append((start, end, target))

        return spans


def _merge_terms(
    base: tuple[str, ...], extra: list[str]
) -> tuple[str, ...]:
    merged: list[str] = []
    seen: set[str] = set()
    for value in base:
        if value and value not in seen:
            seen.add(value)
            merged.append(value)
    for value in extra:
        if value and value not in seen:
            seen.add(value)
            merged.append(value)
    return tuple(merged)
