"""Unit tests for cfl.models and cfl.ac_automaton."""

from __future__ import annotations

import dataclasses
import time

import pytest

import cfl.ac_automaton as ac_automaton
from cfl.ac_automaton import (
    AhoCorasickMatcher,
    check_ascii_boundary,
    dedupe_contained_hits,
    filter_exempt_spans,
    is_ascii_word,
    normalize_text_1to1,
)
from cfl.models import (
    BanRef,
    BanRule,
    ImportPreviewItem,
    ImportPreviewResult,
    LexiconEntry,
    LexiconPack,
    MatchHit,
    ScanReport,
    ScalePattern,
    ScriptHit,
)


# ---------------------------------------------------------------------------
# cfl.models
# ---------------------------------------------------------------------------


def test_lexicon_entry_has_no_level_field() -> None:
    entry = LexiconEntry(term="示例")
    assert not hasattr(entry, "level")
    assert "level" not in {field.name for field in dataclasses.fields(LexiconEntry)}


def test_lexicon_entry_defaults() -> None:
    entry = LexiconEntry(term="示例")
    assert entry.match_mode == "literal"
    assert entry.category == ""
    assert entry.min_occurrences == 1
    assert entry.note == ""
    assert entry.exemptions == ()
    assert entry.enabled is True


def test_models_construct_with_expected_defaults() -> None:
    pack = LexiconPack(lexicon_key="k", name="N")
    assert pack.lexicon_type == "domain"
    assert pack.version == "1.0.0"
    assert pack.schema_version == "1.0"
    assert pack.entries == ()

    ref = BanRef(lexicon_key="k")
    assert ref.mode == "hard_ban"

    scale = ScalePattern(term="万")
    assert scale.category == "" and scale.note == ""

    rule = BanRule(rule_key="r", name="R")
    assert rule.match_genres == ()
    assert rule.ban_refs == ()
    assert rule.allow_refs == ()
    assert rule.extra_terms == ()
    assert rule.scale_patterns == ()
    assert rule.exemptions == ()

    item = ImportPreviewItem(term="t")
    assert item.status == "keep" and item.reason == ""

    result = ImportPreviewResult()
    assert result.total_raw == 0
    assert result.kept == [] and result.common_flagged == []
    assert result.duplicates == [] and result.filtered == []


def test_match_hit_to_dict() -> None:
    hit = MatchHit(
        term="法宝",
        matched_text="法宝",
        start=1,
        end=3,
        channel="hard_ban",
        category="item",
        sources=("lexicon:a",),
    )
    data = hit.to_dict()
    assert data["term"] == "法宝"
    assert data["start"] == 1 and data["end"] == 3
    assert data["channel"] == "hard_ban"
    assert data["match_mode"] == "literal"
    assert data["occurrences"] == 1


def test_script_hit_to_dict() -> None:
    hit = ScriptHit(char="裏", suggested="里", index=3, mode="zh-Hans")
    data = hit.to_dict()
    assert data == {
        "char": "裏",
        "suggested": "里",
        "index": 3,
        "mode": "zh-Hans",
        "context": "",
    }


def test_scan_report_has_hard_issues_and_to_dict() -> None:
    report = ScanReport()
    assert report.has_hard_issues is False
    assert report.script_mode == "zh-Hans"

    hit = MatchHit(term="法宝", matched_text="法宝", start=0, end=2, channel="hard_ban")
    warning = MatchHit(
        term="忽然", matched_text="忽然", start=5, end=7, channel="style_warning"
    )
    report.warnings.append(warning)
    assert report.has_hard_issues is False

    report.hits.append(hit)
    assert report.has_hard_issues is True

    script_hit = ScriptHit(char="裏", suggested="里", index=8, mode="zh-Hans")
    report.script_hits.append(script_hit)

    data = report.to_dict()
    assert data["label"] == "" and data["genre"] == ""
    assert data["applied_rules"] == []
    assert data["hits"][0]["term"] == "法宝"
    assert data["warnings"][0]["channel"] == "style_warning"
    assert data["script_hits"][0]["char"] == "裏"


# ---------------------------------------------------------------------------
# normalize_text_1to1
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("ch", ["…", "™", "ﬁ", "½", "㈱", "İ"])
def test_single_char_normalization_preserves_length(ch: str) -> None:
    norm = normalize_text_1to1(ch)
    assert len(norm) == 1
    # The original character is kept because its NFKC form is not length 1
    # (or, for İ, because non-ASCII is never case-folded).
    assert norm == ch


def test_normalization_preserves_offsets_on_tricky_text() -> None:
    text = "甲……好™字ﬁ典½㈱İ尾"
    norm = normalize_text_1to1(text)
    assert len(norm) == len(text)

    matcher = AhoCorasickMatcher([("好", "p")])
    hits = matcher.iter_matches(text)
    assert len(hits) == 1
    start, end, term, payload = hits[0]
    assert text[start:end] == "好"
    assert term == "好" and payload == "p"


def test_fullwidth_folds_to_ascii() -> None:
    assert normalize_text_1to1("ＫＰＩ") == "kpi"
    assert normalize_text_1to1("ＫＰＩ", fold_ascii_case=False) == "KPI"


def test_char_map_validation() -> None:
    with pytest.raises(ValueError):
        normalize_text_1to1("abc", {"ab": "x"})
    with pytest.raises(ValueError):
        normalize_text_1to1("abc", {"a": "xy"})


def test_char_map_folds_one_to_one() -> None:
    char_map = {"乾": "干"}
    assert normalize_text_1to1("乾坤袋", char_map) == "干坤袋"
    assert len(normalize_text_1to1("乾坤袋", char_map)) == 3


# ---------------------------------------------------------------------------
# AhoCorasickMatcher: pattern normalization & payload retention
# ---------------------------------------------------------------------------


def test_pattern_normalization_matches_fullwidth_and_lowercase() -> None:
    matcher = AhoCorasickMatcher([("KPI", "p")])
    for text in ("ＫＰＩ", "kpi"):
        hits = matcher.iter_matches(text)
        assert hits == [(0, 3, "KPI", "p")]
        assert text[hits[0][0] : hits[0][1]] == text


def test_pattern_char_map_matches_both_surfaces() -> None:
    matcher = AhoCorasickMatcher([("乾坤袋", "p")], char_map={"乾": "干"})
    for text in ("干坤袋", "乾坤袋"):
        hits = matcher.iter_matches(text)
        assert hits == [(0, 3, "乾坤袋", "p")]
        assert text[hits[0][0] : hits[0][1]] == text


def test_duplicate_normalized_patterns_keep_all_payloads() -> None:
    matcher = AhoCorasickMatcher([("法宝", "lexicon:a"), ("法宝", "lexicon:b")])
    hits = matcher.iter_matches("祭出法宝")
    same_span = [hit for hit in hits if hit[0] == 2 and hit[1] == 4]
    assert len(same_span) == 2
    assert {(hit[2], hit[3]) for hit in same_span} == {
        ("法宝", "lexicon:a"),
        ("法宝", "lexicon:b"),
    }


def test_iter_matches_accepts_precomputed_normalized_text() -> None:
    matcher = AhoCorasickMatcher([("kpi", "p")])
    text = "ＫＰＩ"
    normalized = normalize_text_1to1(text)
    assert matcher.iter_matches(text, normalized=normalized) == [(0, 3, "kpi", "p")]

    with pytest.raises(ValueError):
        matcher.iter_matches(text, normalized="ab")


def test_empty_patterns_are_skipped() -> None:
    matcher = AhoCorasickMatcher([("", "p"), ("好", "q")])
    assert matcher.iter_matches("好") == [(0, 1, "好", "q")]


# ---------------------------------------------------------------------------
# ASCII boundary checks
# ---------------------------------------------------------------------------


def test_is_ascii_word() -> None:
    assert is_ascii_word("AI") is True
    assert is_ascii_word("5G") is True
    assert is_ascii_word("C++") is True
    assert is_ascii_word("") is False
    assert is_ascii_word("中文") is False
    assert is_ascii_word("++") is False


def _valid_hits(text: str, term: str) -> list[tuple[int, int, str, str]]:
    """Run the matcher then keep only hits with valid ASCII boundaries."""
    matcher = AhoCorasickMatcher([(term, "p")])
    norm = normalize_text_1to1(text)
    return [
        hit
        for hit in matcher.iter_matches(text, normalized=norm)
        if check_ascii_boundary(norm, hit[0], hit[1], normalize_text_1to1(term))
    ]


def test_ascii_boundary_letters() -> None:
    assert _valid_hits("mail", "AI") == []
    assert _valid_hits("AI", "AI") == [(0, 2, "AI", "p")]
    assert _valid_hits("AI 助手", "AI") != []

    assert _valid_hits("HP100", "HP") == [(0, 2, "HP", "p")]
    assert _valid_hits("PHP", "HP") == []


def test_ascii_boundary_digits() -> None:
    assert _valid_hits("5G", "5G") == [(0, 2, "5G", "p")]
    assert _valid_hits("25G", "5G") == []
    assert _valid_hits("15GB", "5G") == []

    assert _valid_hits("996", "996") == [(0, 3, "996", "p")]
    assert _valid_hits("1996", "996") == []


def test_ascii_boundary_endpoint_symbols() -> None:
    hits = _valid_hits("用C++开发", "C++")
    assert hits == [(1, 4, "C++", "p")]
    assert "用C++开发"[hits[0][0] : hits[0][1]] == "C++"
    assert _valid_hits("C+++", "C++") == []
    assert _valid_hits("AC++", "C++") == []


def test_check_ascii_boundary_non_ascii_term_always_true() -> None:
    assert check_ascii_boundary("中文", 0, 2, "中文") is True


def test_check_ascii_boundary_direct() -> None:
    assert check_ascii_boundary("hp100", 0, 2, "hp") is True
    assert check_ascii_boundary("php", 1, 3, "hp") is False
    assert check_ascii_boundary("25g", 1, 3, "5g") is False
    assert check_ascii_boundary("用c++开发", 1, 4, "c++") is True
    assert check_ascii_boundary("c+++", 0, 3, "c++") is False


def test_check_ascii_boundary_intentional_cross_class_cases() -> None:
    # Pure-letter terms only forbid adjacent ASCII letters, so mixed
    # letter/digit neighbours are intentionally accepted (Spec §1.4).
    assert check_ascii_boundary("hp100", 0, 2, "hp") is True
    assert check_ascii_boundary("2ai", 1, 3, "ai") is True
    assert check_ascii_boundary("ai5", 0, 2, "ai") is True
    assert check_ascii_boundary("ai_b", 0, 2, "ai") is True

    # Terms containing a digit/underscore forbid adjacent alphanumerics.
    assert check_ascii_boundary("x_5g", 2, 4, "5g") is True
    assert check_ascii_boundary("25g", 1, 3, "5g") is False
    assert check_ascii_boundary("15gb", 1, 3, "5g") is False


def test_large_char_map_validated_once_and_matches(monkeypatch) -> None:
    calls: list[int] = []
    real_validate = ac_automaton._validate_char_map

    def counting_validate(char_map):
        calls.append(1)
        return real_validate(char_map)

    monkeypatch.setattr(ac_automaton, "_validate_char_map", counting_validate)

    char_map = {chr(0x4E00 + i): chr(0x6000 + i) for i in range(3000)}
    patterns = [(chr(0x4E00 + i), f"p{i}") for i in range(2000)]

    started = time.perf_counter()
    matcher = AhoCorasickMatcher(patterns, char_map=char_map)
    init_ms = (time.perf_counter() - started) * 1000.0

    # char_map is validated exactly once, not once per pattern.
    assert len(calls) == 1

    mapped_text = "".join(chr(0x6000 + i) for i in range(2000))
    hits = matcher.iter_matches(mapped_text)
    assert len(hits) == 2000
    assert {hit[2] for hit in hits} == {term for term, _ in patterns}

    original_text = "".join(chr(0x4E00 + i) for i in range(2000))
    assert len(matcher.iter_matches(original_text)) == 2000

    print(
        f"\nlarge char_map init: 3000 entries, 2000 patterns, {init_ms:.2f} ms"
    )


# ---------------------------------------------------------------------------
# Exemptions
# ---------------------------------------------------------------------------


def test_filter_exempt_spans_global() -> None:
    hits = [(2, 4, "神通", "p2"), (2, 3, "神", "p3")]
    assert filter_exempt_spans(hits, [(1, 4, None)]) == []


def test_filter_exempt_spans_term_specific() -> None:
    hits = [(2, 4, "神通", "p2"), (2, 3, "神", "p3")]
    kept = filter_exempt_spans(hits, [(2, 4, "神通")])
    assert kept == [(2, 3, "神", "p3")]


def test_filter_exempt_spans_end_to_end() -> None:
    matcher = AhoCorasickMatcher([("神通", "p2"), ("神", "p3")])
    text = "各显神通"
    hits = matcher.iter_matches(text)
    assert (2, 4, "神通", "p2") in hits

    kept = filter_exempt_spans(hits, [(2, 4, "神通")])
    terms = {hit[2] for hit in kept}
    assert "神通" not in terms
    assert "神" in terms

    assert filter_exempt_spans(hits, [(0, len(text), None)]) == []


# ---------------------------------------------------------------------------
# Containment dedupe
# ---------------------------------------------------------------------------


def test_dedupe_contained_hits_keeps_longest() -> None:
    matcher = AhoCorasickMatcher([("本命法宝", "long"), ("法宝", "short")])
    text = "祭出本命法宝"
    hits = matcher.iter_matches(text)
    deduped = dedupe_contained_hits(hits)
    assert [hit[2] for hit in deduped] == ["本命法宝"]
    assert deduped[0][3] == "long"
    assert text[deduped[0][0] : deduped[0][1]] == "本命法宝"


def test_dedupe_preserves_same_span_multi_payload() -> None:
    matcher = AhoCorasickMatcher([("法宝", "a"), ("法宝", "b")])
    hits = matcher.iter_matches("法宝")
    deduped = dedupe_contained_hits(hits)
    assert len(deduped) == 2
    assert {(hit[0], hit[1], hit[3]) for hit in deduped} == {
        (0, 2, "a"),
        (0, 2, "b"),
    }


def test_dedupe_sorts_deterministically() -> None:
    hits = [
        (5, 7, "乙", "p"),
        (0, 2, "甲", "p"),
        (0, 4, "甲乙丙丁", "p"),
        (0, 2, "甲", "q"),
        (5, 7, "乙", "q"),
    ]
    deduped = dedupe_contained_hits(hits)
    assert [(h[0], h[1], h[2]) for h in deduped] == [
        (0, 4, "甲乙丙丁"),
        (5, 7, "乙"),
        (5, 7, "乙"),
    ]


# ---------------------------------------------------------------------------
# End-to-end benchmark
# ---------------------------------------------------------------------------


def test_end_to_end_benchmark_under_150ms() -> None:
    alphabet = [chr(0x4E00 + i) for i in range(300)]
    text = "".join(alphabet[(i * 7 + 3) % len(alphabet)] for i in range(5000))

    patterns: list[tuple[str, int]] = []
    for i in range(19900):
        term = (
            alphabet[i % len(alphabet)]
            + alphabet[(i // len(alphabet)) % len(alphabet)]
            + f"{i:05d}"
        )
        patterns.append((term, i))
    # Add some patterns that actually occur in the text.
    for i in range(100):
        start = (i * 47) % (len(text) - 3)
        patterns.append((text[start : start + 3], 100000 + i))

    matcher = AhoCorasickMatcher(patterns)

    # Time only the end-to-end scan: normalization + matching. Building the
    # automaton is a separate one-off indexing cost and is excluded.
    start_time = time.perf_counter()
    normalized = normalize_text_1to1(text)
    hits = matcher.iter_matches(text, normalized=normalized)
    elapsed_ms = (time.perf_counter() - start_time) * 1000.0

    print(f"\nend-to-end scan benchmark: {len(patterns)} patterns, "
          f"{len(text)} chars, {len(hits)} hits, {elapsed_ms:.2f} ms")
    assert len(normalized) == len(text)
    assert len(hits) >= 100
    assert elapsed_ms < 150.0, f"too slow: {elapsed_ms:.2f} ms"
