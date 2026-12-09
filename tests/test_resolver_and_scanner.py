"""Tests for the DAG rule resolver and the compiled local scanner.

Every fixture is synthetic and built under ``tmp_path``; nothing here depends
on the real ``lexicons/`` or ``rules/`` directories.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from cfl.resolver import (
    LexiconRegistry,
    load_lexicon_file,
    load_rule_file,
    resolve_rules,
)
from cfl.scanner import CompiledScanner


# ---------------------------------------------------------------------------
# Fixture builders
# ---------------------------------------------------------------------------


def _write_json(directory: Path, filename: str, data: dict) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / filename).write_text(
        json.dumps(data, ensure_ascii=False), encoding="utf-8"
    )


def _lexicon(
    lexicon_key: str,
    entries: list,
    *,
    lexicon_type: str = "domain",
    name: str = "Lexicon",
    exemptions: list | None = None,
) -> dict:
    return {
        "schema_version": "1.0",
        "version": "1.0.0",
        "lexicon_key": lexicon_key,
        "lexicon_type": lexicon_type,
        "name": name,
        "description": "",
        "exemptions": exemptions or [],
        "entries": entries,
    }


def _rule(rule_key: str, *, name: str = "Rule", **extra) -> dict:
    data = {
        "schema_version": "1.0",
        "version": "1.0.0",
        "rule_key": rule_key,
        "name": name,
        "description": "",
    }
    data.update(extra)
    return data


def _make_workspace(
    base: Path,
    lexicons: dict[str, dict] | None = None,
    rules: dict[str, dict] | None = None,
) -> None:
    for filename, data in (lexicons or {}).items():
        _write_json(base / "lexicons", filename, data)
    for filename, data in (rules or {}).items():
        _write_json(base / "rules", filename, data)


def _base_registry(tmp_path: Path) -> LexiconRegistry:
    """Domain ``lexicon:a`` (terms 甲/乙) plus warning ``lexicon:w``."""

    _make_workspace(
        tmp_path,
        {
            "a.json": _lexicon(
                "lexicon:a", [{"term": "甲"}, {"term": "乙"}]
            ),
            "w.json": _lexicon(
                "lexicon:w",
                [{"term": "淡淡道"}],
                lexicon_type="warning",
            ),
        },
    )
    return LexiconRegistry.from_dirs(tmp_path)


# ---------------------------------------------------------------------------
# load_lexicon_file
# ---------------------------------------------------------------------------


def test_load_lexicon_file_parses_pack(tmp_path: Path) -> None:
    path = tmp_path / "lex.json"
    _write_json(
        tmp_path,
        "lex.json",
        _lexicon(
            "lexicon:a",
            [
                {
                    "term": "甲",
                    "match_mode": "literal",
                    "category": "类",
                    "note": "注",
                    "min_occurrences": 2,
                }
            ],
        ),
    )
    pack = load_lexicon_file(path)
    assert pack.lexicon_key == "lexicon:a"
    assert pack.lexicon_type == "domain"
    assert pack.source_path == str(path)
    entry = pack.entries[0]
    assert entry.term == "甲"
    assert entry.min_occurrences == 2
    assert entry.category == "类"
    assert entry.note == "注"


def test_load_lexicon_file_rejects_level_on_domain(tmp_path: Path) -> None:
    path = tmp_path / "lex.json"
    _write_json(
        tmp_path,
        "lex.json",
        _lexicon("lexicon:a", [{"term": "甲", "level": 1}]),
    )
    with pytest.raises(ValueError):
        load_lexicon_file(path)


def test_load_lexicon_file_allows_level_on_warning(tmp_path: Path) -> None:
    path = tmp_path / "w.json"
    _write_json(
        tmp_path,
        "w.json",
        _lexicon(
            "lexicon:w", [{"term": "甲", "level": 1}], lexicon_type="warning"
        ),
    )
    pack = load_lexicon_file(path)
    assert pack.lexicon_type == "warning"
    assert pack.entries[0].term == "甲"


@pytest.mark.parametrize(
    "entry",
    [
        {"term": "甲", "match_mode": "fuzzy"},
        {"term": "甲", "min_occurrences": 0},
    ],
)
def test_load_lexicon_file_rejects_invalid_entry(
    tmp_path: Path, entry: dict
) -> None:
    path = tmp_path / "lex.json"
    _write_json(tmp_path, "lex.json", _lexicon("lexicon:a", [entry]))
    with pytest.raises(ValueError):
        load_lexicon_file(path)


def test_load_lexicon_file_rejects_invalid_type(tmp_path: Path) -> None:
    path = tmp_path / "lex.json"
    _write_json(
        tmp_path,
        "lex.json",
        _lexicon("lexicon:a", [{"term": "甲"}], lexicon_type="style"),
    )
    with pytest.raises(ValueError):
        load_lexicon_file(path)


# ---------------------------------------------------------------------------
# load_rule_file
# ---------------------------------------------------------------------------


def test_load_rule_file_parses_refs_terms_and_patterns(
    tmp_path: Path,
) -> None:
    path = tmp_path / "rule.json"
    _write_json(
        tmp_path,
        "rule.json",
        _rule(
            "rule:a",
            match_genres=["都市"],
            ban_refs=[
                "lexicon:a",
                {"lexicon_key": "lexicon:b", "mode": "warning_only"},
            ],
            allow_refs=["lexicon:c"],
            extra_terms=[
                "额外",
                {"term": "正则", "match_mode": "regex", "min_occurrences": 2},
            ],
            scale_patterns=["一剑.{0,4}开山"],
            exemptions=["豁免"],
        ),
    )
    rule = load_rule_file(path)
    assert rule.rule_key == "rule:a"
    assert rule.match_genres == ("都市",)
    assert rule.ban_refs[0].lexicon_key == "lexicon:a"
    assert rule.ban_refs[0].mode == "hard_ban"
    assert rule.ban_refs[1].mode == "warning_only"
    assert rule.allow_refs == ("lexicon:c",)
    assert rule.extra_terms[0].term == "额外"
    assert rule.extra_terms[1].match_mode == "regex"
    assert rule.scale_patterns[0].term == "一剑.{0,4}开山"
    assert rule.exemptions == ("豁免",)


def test_load_rule_file_rejects_invalid_ban_mode(tmp_path: Path) -> None:
    path = tmp_path / "rule.json"
    _write_json(
        tmp_path,
        "rule.json",
        _rule(
            "rule:a",
            ban_refs=[{"lexicon_key": "lexicon:a", "mode": "soft"}],
        ),
    )
    with pytest.raises(ValueError):
        load_rule_file(path)


# ---------------------------------------------------------------------------
# LexiconRegistry.from_dirs
# ---------------------------------------------------------------------------


def test_registry_discovers_and_overrides(tmp_path: Path) -> None:
    root = tmp_path / "root"
    extra = tmp_path / "extra"
    _make_workspace(
        root,
        {
            "a.json": _lexicon("lexicon:a", [{"term": "甲"}]),
            "w.json": _lexicon(
                "lexicon:w", [{"term": "淡淡道"}], lexicon_type="warning"
            ),
        },
        {"r.json": _rule("rule:r", ban_refs=["lexicon:a"])},
    )
    _make_workspace(
        extra,
        {
            "a2.json": _lexicon("lexicon:a", [{"term": "丙"}]),
            "b.json": _lexicon("lexicon:b", [{"term": "丁"}]),
        },
        {"r2.json": _rule("rule:r", match_genres=["科幻"])},
    )

    registry = LexiconRegistry.from_dirs(root, [extra])

    assert set(registry.lexicons) == {
        "lexicon:a",
        "lexicon:w",
        "lexicon:b",
    }
    # Extra dir wins on key collision.
    assert registry.lexicons["lexicon:a"].entries[0].term == "丙"
    assert registry.rules["rule:r"].match_genres == ("科幻",)
    assert [p.lexicon_key for p in registry.warning_packs()] == [
        "lexicon:w"
    ]


def test_registry_missing_subdirs_are_skipped(tmp_path: Path) -> None:
    registry = LexiconRegistry.from_dirs(tmp_path / "does-not-exist")
    assert registry.lexicons == {}
    assert registry.rules == {}


# ---------------------------------------------------------------------------
# DAG and type enforcement
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "kwargs",
    [
        {"rule_keys": ["rule:bad"]},
    ],
)
def test_unknown_explicit_rule_key_raises(
    tmp_path: Path, kwargs: dict
) -> None:
    registry = _base_registry(tmp_path)
    with pytest.raises(ValueError):
        resolve_rules(registry, **kwargs)


@pytest.mark.parametrize(
    "ref",
    ["rule:x", "lexicon:missing", "lexicon:w"],
)
def test_invalid_ban_ref_rejected(tmp_path: Path, ref: str) -> None:
    registry = _base_registry(tmp_path)
    _make_workspace(
        tmp_path,
        {},
        {"bad.json": _rule("rule:bad", ban_refs=[ref])},
    )
    registry = LexiconRegistry.from_dirs(tmp_path)
    with pytest.raises(ValueError):
        resolve_rules(registry, rule_keys=["rule:bad"])


@pytest.mark.parametrize(
    "ref",
    ["rule:x", "lexicon:missing", "lexicon:w"],
)
def test_invalid_allow_ref_rejected(tmp_path: Path, ref: str) -> None:
    registry = _base_registry(tmp_path)
    _make_workspace(
        tmp_path,
        {},
        {"bad.json": _rule("rule:bad", allow_refs=[ref])},
    )
    registry = LexiconRegistry.from_dirs(tmp_path)
    with pytest.raises(ValueError):
        resolve_rules(registry, rule_keys=["rule:bad"])


@pytest.mark.parametrize("ref", ["rule:x", "lexicon:w", "lexicon:missing"])
def test_invalid_extra_ban_ref_rejected(tmp_path: Path, ref: str) -> None:
    registry = _base_registry(tmp_path)
    with pytest.raises(ValueError):
        resolve_rules(registry, extra_ban_refs=[ref])


# ---------------------------------------------------------------------------
# Genre matching & explicit rule_keys
# ---------------------------------------------------------------------------


def _genre_registry(tmp_path: Path) -> LexiconRegistry:
    _make_workspace(
        tmp_path,
        {"a.json": _lexicon("lexicon:a", [{"term": "甲"}])},
        {
            "a.json": _rule(
                "rule:a",
                match_genres=["都市", "XianXia"],
                ban_refs=["lexicon:a"],
            ),
            "b.json": _rule(
                "rule:b", match_genres=["科幻"], ban_refs=["lexicon:a"]
            ),
        },
    )
    return LexiconRegistry.from_dirs(tmp_path)


def test_genre_matching_is_case_and_space_insensitive(
    tmp_path: Path,
) -> None:
    registry = _genre_registry(tmp_path)
    plan = resolve_rules(registry, genre="都市 XIANXIA")
    assert plan.applied_rules == ("rule:a",)
    assert plan.effective_ban_refs == {"lexicon:a": "hard_ban"}


def test_explicit_rule_keys_override_genre(tmp_path: Path) -> None:
    registry = _genre_registry(tmp_path)
    plan = resolve_rules(registry, genre="都市", rule_keys=["rule:b"])
    assert plan.applied_rules == ("rule:b",)


def test_empty_and_unmatched_genre_yield_zero_bans(
    tmp_path: Path,
) -> None:
    registry = _genre_registry(tmp_path)
    for genre in ("", "   ", "武侠"):
        plan = resolve_rules(registry, genre=genre)
        assert plan.applied_rules == ()
        assert plan.effective_ban_refs == {}
        assert plan.hard_ban_entries == ()
        assert plan.warning_only_entries == ()


# ---------------------------------------------------------------------------
# Four-step lexicon-level merge pipeline
# ---------------------------------------------------------------------------


def test_hard_ban_wins_when_merging_rules(tmp_path: Path) -> None:
    _make_workspace(
        tmp_path,
        {"a.json": _lexicon("lexicon:a", [{"term": "甲"}])},
        {
            "w.json": _rule(
                "rule:w",
                ban_refs=[{"lexicon_key": "lexicon:a", "mode": "warning_only"}],
            ),
            "h.json": _rule("rule:h", ban_refs=["lexicon:a"]),
        },
    )
    registry = LexiconRegistry.from_dirs(tmp_path)
    plan = resolve_rules(registry, rule_keys=["rule:w", "rule:h"])
    assert plan.effective_ban_refs == {"lexicon:a": "hard_ban"}
    assert len(plan.hard_ban_entries) == 1
    assert plan.warning_only_entries == ()


def test_disabled_plus_extra_warning_only_downgrades(tmp_path: Path) -> None:
    _make_workspace(
        tmp_path,
        {"a.json": _lexicon("lexicon:a", [{"term": "甲"}])},
        {"r.json": _rule("rule:r", ban_refs=["lexicon:a"])},
    )
    registry = LexiconRegistry.from_dirs(tmp_path)
    plan = resolve_rules(
        registry,
        rule_keys=["rule:r"],
        disabled_ban_refs=["lexicon:a"],
        extra_ban_refs=[{"lexicon_key": "lexicon:a", "mode": "warning_only"}],
    )
    assert plan.effective_ban_refs == {"lexicon:a": "warning_only"}
    assert plan.hard_ban_entries == ()
    assert len(plan.warning_only_entries) == 1

    scanner = CompiledScanner.from_plan(plan, script_mode="off")
    report = scanner.scan_text("甲")
    assert report.hits == []
    assert [hit.term for hit in report.warnings] == ["甲"]


def test_allow_refs_override_ban_and_extra_ban(tmp_path: Path) -> None:
    _make_workspace(
        tmp_path,
        {
            "a.json": _lexicon("lexicon:a", [{"term": "甲"}]),
        },
        {
            "r.json": _rule(
                "rule:r",
                ban_refs=["lexicon:a"],
                allow_refs=["lexicon:a"],
            )
        },
    )
    registry = LexiconRegistry.from_dirs(tmp_path)
    plan = resolve_rules(
        registry, rule_keys=["rule:r"], extra_ban_refs=["lexicon:a"]
    )
    assert plan.effective_ban_refs == {}
    assert plan.allowed_lexicon_keys == ("lexicon:a",)
    assert plan.hard_ban_entries == ()


def test_term_level_literal_subtraction(tmp_path: Path) -> None:
    _make_workspace(
        tmp_path,
        {
            "a.json": _lexicon(
                "lexicon:a", [{"term": "妖"}, {"term": "怪"}]
            ),
            "allow.json": _lexicon(
                "lexicon:allow", [{"term": "妖"}]
            ),
        },
        {
            "r.json": _rule(
                "rule:r",
                ban_refs=["lexicon:a"],
                allow_refs=["lexicon:allow"],
            )
        },
    )
    registry = LexiconRegistry.from_dirs(tmp_path)
    plan = resolve_rules(registry, rule_keys=["rule:r"])
    terms = {resolved.entry.term for resolved in plan.hard_ban_entries}
    assert terms == {"怪"}


def test_term_level_regex_subtraction(tmp_path: Path) -> None:
    _make_workspace(
        tmp_path,
        {
            "a.json": _lexicon(
                "lexicon:a",
                [{"term": "妖.*", "match_mode": "regex"}],
            ),
            "allow.json": _lexicon(
                "lexicon:allow",
                [{"term": "妖.*", "match_mode": "regex"}],
            ),
        },
        {
            "r.json": _rule(
                "rule:r",
                ban_refs=["lexicon:a"],
                allow_refs=["lexicon:allow"],
            )
        },
    )
    registry = LexiconRegistry.from_dirs(tmp_path)
    plan = resolve_rules(registry, rule_keys=["rule:r"])
    assert plan.hard_ban_entries == ()


def test_rule_extra_terms_subtracted_but_caller_terms_not(
    tmp_path: Path,
) -> None:
    _make_workspace(
        tmp_path,
        {
            "a.json": _lexicon("lexicon:a", [{"term": "甲"}]),
            "allow.json": _lexicon(
                "lexicon:allow", [{"term": "额外"}]
            ),
        },
        {
            "r.json": _rule(
                "rule:r",
                ban_refs=["lexicon:a"],
                allow_refs=["lexicon:allow"],
                extra_terms=["额外"],
            )
        },
    )
    registry = LexiconRegistry.from_dirs(tmp_path)
    plan = resolve_rules(
        registry,
        rule_keys=["rule:r"],
        extra_forbidden_terms=["额外"],
    )

    by_source = {(r.source, r.entry.term) for r in plan.hard_ban_entries}
    # Rule extra_term was suppressed by allowed_terms.
    assert ("rule:r", "额外") not in by_source
    # Caller extra_forbidden_term survives.
    assert ("caller:extra_forbidden_terms", "额外") in by_source


# ---------------------------------------------------------------------------
# warning_packs propagation
# ---------------------------------------------------------------------------


def test_warning_packs_feed_scanner_without_registry(tmp_path: Path) -> None:
    _make_workspace(
        tmp_path,
        {
            "a.json": _lexicon("lexicon:a", [{"term": "甲"}]),
            "w.json": _lexicon(
                "lexicon:w",
                [{"term": "淡淡道"}],
                lexicon_type="warning",
            ),
        },
        {"r.json": _rule("rule:r", ban_refs=["lexicon:a"])},
    )
    registry = LexiconRegistry.from_dirs(tmp_path)
    plan = resolve_rules(registry, rule_keys=["rule:r"])

    assert [p.lexicon_key for p in plan.warning_packs] == ["lexicon:w"]

    with_style = CompiledScanner.from_plan(
        plan, include_style_warnings=True, script_mode="off"
    )
    report = with_style.scan_text("淡淡道")
    assert [hit.term for hit in report.warnings] == ["淡淡道"]
    assert report.warnings[0].channel == "style_warning"

    without_style = CompiledScanner.from_plan(
        plan, include_style_warnings=False, script_mode="off"
    )
    assert without_style.scan_text("淡淡道").warnings == []


# ---------------------------------------------------------------------------
# Frozen per-channel pipeline
# ---------------------------------------------------------------------------


def _single_lexicon_scanner(
    tmp_path: Path,
    entries: list[dict],
    *,
    include_style_warnings: bool = True,
) -> CompiledScanner:
    _make_workspace(
        tmp_path,
        {"a.json": _lexicon("lexicon:a", entries)},
        {"r.json": _rule("rule:r", ban_refs=["lexicon:a"])},
    )
    registry = LexiconRegistry.from_dirs(tmp_path)
    plan = resolve_rules(registry, rule_keys=["rule:r"])
    return CompiledScanner.from_plan(
        plan,
        include_style_warnings=include_style_warnings,
        script_mode="off",
    )


def test_under_threshold_long_term_never_swallows_short(
    tmp_path: Path,
) -> None:
    scanner = _single_lexicon_scanner(
        tmp_path,
        [
            {"term": "狂风暴雨", "min_occurrences": 3},
            {"term": "暴雨", "min_occurrences": 1},
        ],
    )

    single = scanner.scan_text("狂风暴雨")
    assert [hit.term for hit in single.hits] == ["暴雨"]

    repeated = scanner.scan_text("狂风暴雨狂风暴雨狂风暴雨")
    assert [hit.term for hit in repeated.hits] == [
        "狂风暴雨",
        "狂风暴雨",
        "狂风暴雨",
    ]
    assert all(hit.term != "暴雨" for hit in repeated.hits)


def test_cross_channel_dedup_isolation_style_warning(
    tmp_path: Path,
) -> None:
    _make_workspace(
        tmp_path,
        {
            "a.json": _lexicon("lexicon:a", [{"term": "短"}]),
            "w.json": _lexicon(
                "lexicon:w",
                [{"term": "短长长"}],
                lexicon_type="warning",
            ),
        },
        {"r.json": _rule("rule:r", ban_refs=["lexicon:a"])},
    )
    registry = LexiconRegistry.from_dirs(tmp_path)
    plan = resolve_rules(registry, rule_keys=["rule:r"])
    scanner = CompiledScanner.from_plan(
        plan, include_style_warnings=True, script_mode="off"
    )

    report = scanner.scan_text("短长长")
    assert [hit.term for hit in report.hits] == ["短"]
    assert [hit.term for hit in report.warnings] == ["短长长"]


def test_cross_channel_dedup_isolation_warning_only(
    tmp_path: Path,
) -> None:
    _make_workspace(
        tmp_path,
        {
            "a.json": _lexicon("lexicon:a", [{"term": "短"}]),
            "w.json": _lexicon(
                "lexicon:w", [{"term": "短长长"}]
            ),
        },
        {
            "r.json": _rule(
                "rule:r",
                ban_refs=[
                    "lexicon:a",
                    {"lexicon_key": "lexicon:w", "mode": "warning_only"},
                ],
            )
        },
    )
    registry = LexiconRegistry.from_dirs(tmp_path)
    plan = resolve_rules(registry, rule_keys=["rule:r"])
    scanner = CompiledScanner.from_plan(plan, script_mode="off")

    report = scanner.scan_text("短长长")
    assert [hit.term for hit in report.hits] == ["短"]
    assert [hit.term for hit in report.warnings] == ["短长长"]


def test_same_span_same_term_multi_lexicon_merge(tmp_path: Path) -> None:
    _make_workspace(
        tmp_path,
        {
            "a.json": _lexicon(
                "lexicon:a", [{"term": "邪", "category": "catA"}]
            ),
            "b.json": _lexicon(
                "lexicon:b", [{"term": "邪", "note": "noteB"}]
            ),
        },
        {
            "r.json": _rule(
                "rule:r", ban_refs=["lexicon:a", "lexicon:b"]
            )
        },
    )
    registry = LexiconRegistry.from_dirs(tmp_path)
    plan = resolve_rules(registry, rule_keys=["rule:r"])
    scanner = CompiledScanner.from_plan(plan, script_mode="off")

    hits = scanner.scan_text("邪").hits
    assert len(hits) == 1
    hit = hits[0]
    assert hit.term == "邪"
    assert hit.matched_text == "邪"
    assert hit.sources == ("lexicon:a", "lexicon:b")
    assert hit.note == "noteB"
    assert hit.category == "catA"
    assert hit.occurrences == 1


# ---------------------------------------------------------------------------
# Three-side synchronized zh-Hant scanning
# ---------------------------------------------------------------------------


def _hant_scanner(tmp_path: Path) -> CompiledScanner:
    _make_workspace(
        tmp_path,
        {
            "hant.json": _lexicon(
                "lexicon:hant",
                [
                    {"term": "系统"},
                    {"term": "发动"},
                    {"term": "手表"},
                    {"term": "电视台"},
                    {"term": "乾坤袋"},
                    {"term": "瞭望塔"},
                    {"term": "神通"},
                    {"term": "过海"},
                    {
                        "term": "一剑.{0,4}开山",
                        "match_mode": "regex",
                        "category": "尺度",
                    },
                ],
                exemptions=["各显神通"],
            )
        },
        {
            "r.json": _rule(
                "rule:r",
                ban_refs=["lexicon:hant"],
                scale_patterns=[
                    {"term": "一剑.{0,4}开山", "category": "尺度规则"}
                ],
            )
        },
    )
    registry = LexiconRegistry.from_dirs(tmp_path)
    plan = resolve_rules(registry, rule_keys=["rule:r"])
    return CompiledScanner.from_plan(plan, script_mode="zh-Hant")


def test_zh_hant_matches_simplified_entries(tmp_path: Path) -> None:
    scanner = _hant_scanner(tmp_path)
    text = "系統發動手錶電視臺乾坤袋瞭望塔"
    report = scanner.scan_text(text)

    by_term = {hit.term: hit for hit in report.hits}
    expected = {
        "系统": "系統",
        "发动": "發動",
        "手表": "手錶",
        "电视台": "電視臺",
        "乾坤袋": "乾坤袋",
        "瞭望塔": "瞭望塔",
    }
    for term, traditional in expected.items():
        assert term in by_term, f"missing {term}"
        assert by_term[term].matched_text == traditional
        assert text[by_term[term].start:by_term[term].end] == traditional
    assert report.script_hits == []


def test_zh_hant_simplified_exemption_suppresses_only_its_term(
    tmp_path: Path,
) -> None:
    scanner = _hant_scanner(tmp_path)
    report = scanner.scan_text("八仙過海各顯神通")

    terms = {hit.term for hit in report.hits}
    assert "神通" not in terms
    assert "过海" in terms
    assert report.script_hits == []


def test_zh_hant_regex_and_scale_patterns_match_traditional(
    tmp_path: Path,
) -> None:
    scanner = _hant_scanner(tmp_path)
    text = "一劍開山"
    report = scanner.scan_text(text)

    regex_hits = [
        hit for hit in report.hits if hit.term == "一剑.{0,4}开山"
    ]
    assert regex_hits
    assert all(hit.matched_text == "一劍開山" for hit in regex_hits)
    assert all(hit.start == 0 and hit.end == 4 for hit in regex_hits)
    assert report.script_hits == []


def test_invalid_script_mode_rejected(tmp_path: Path) -> None:
    registry = _base_registry(tmp_path)
    plan = resolve_rules(registry)
    with pytest.raises(ValueError):
        CompiledScanner.from_plan(plan, script_mode="zh-XX")


# ---------------------------------------------------------------------------
# scan_directory
# ---------------------------------------------------------------------------


def test_scan_directory_is_sorted_and_deterministic(
    tmp_path: Path,
) -> None:
    scanner = _single_lexicon_scanner(tmp_path, [{"term": "甲"}])
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "b.txt").write_text("甲", encoding="utf-8")
    (docs / "a.txt").write_text("甲甲", encoding="utf-8")
    (docs / "c.md").write_text("甲", encoding="utf-8")

    reports = scanner.scan_directory(docs)
    assert [report.label for report in reports] == ["a.txt", "b.txt"]
    assert [hit.term for hit in reports[0].hits] == ["甲", "甲"]
    assert [hit.term for hit in reports[1].hits] == ["甲"]


def test_match_hit_occurrences_is_per_document_not_summable(
    tmp_path: Path,
) -> None:
    scanner = _single_lexicon_scanner(tmp_path, [{"term": "甲"}])
    report = scanner.scan_text("前甲中甲后甲")

    assert len(report.hits) == 3
    assert all(hit.occurrences == 3 for hit in report.hits)
    spans = [(hit.start, hit.end) for hit in report.hits]
    assert len(set(spans)) == 3
    assert spans == [(1, 2), (3, 4), (5, 6)]


# ---------------------------------------------------------------------------
# Chinese word-boundary disambiguation & segmenter hook
# ---------------------------------------------------------------------------


def test_zh_boundary_builtin_suppresses_cross_boundary_and_keeps_real_hit(
    tmp_path: Path,
) -> None:
    _make_workspace(
        tmp_path,
        {"a.json": _lexicon("lexicon:a", [{"term": "禁地"}])},
        {"r.json": _rule("rule:r", ban_refs=["lexicon:a"])},
    )
    plan = resolve_rules(
        LexiconRegistry.from_dirs(tmp_path), rule_keys=["rule:r"]
    )

    scanner = CompiledScanner.from_plan(plan, script_mode="off")
    assert scanner.scan_text("这里严禁地方官员进入").hits == []
    assert [h.term for h in scanner.scan_text("他闯入禁地").hits] == [
        "禁地"
    ]

    off_scanner = CompiledScanner.from_plan(
        plan, script_mode="off", zh_boundary_mode="off"
    )
    assert [
        h.term for h in off_scanner.scan_text("这里严禁地方官员进入").hits
    ] == ["禁地"]


def test_zh_boundary_custom_segmenter_lazy_and_single_pass(
    tmp_path: Path,
) -> None:
    _make_workspace(
        tmp_path,
        {
            "a.json": _lexicon("lexicon:a", [{"term": "禁地"}]),
            "w.json": _lexicon(
                "lexicon:w", [{"term": "绝世"}], lexicon_type="warning"
            ),
        },
        {"r.json": _rule("rule:r", ban_refs=["lexicon:a"])},
    )
    plan = resolve_rules(
        LexiconRegistry.from_dirs(tmp_path), rule_keys=["rule:r"]
    )

    seen: list[str] = []

    def spy(text: str) -> list[tuple[int, int]]:
        seen.append(text)
        if text == "严禁地方":
            return [(0, 2), (2, 4)]
        return [(0, 2), (2, 4), (5, 7), (7, 9)]

    scanner = CompiledScanner.from_plan(
        plan,
        include_style_warnings=True,
        script_mode="off",
        segmenter=spy,
    )
    scanner.scan_text("今天天气很好")
    assert seen == []

    report = scanner.scan_text("闯入禁地，绝世高手")
    assert [h.term for h in report.hits] == ["禁地"]
    assert [h.term for h in report.warnings] == ["绝世"]
    assert len(seen) == 1

    seen_hant: list[str] = []

    def spy_hant(text: str) -> list[tuple[int, int]]:
        seen_hant.append(text)
        return [(0, 2), (2, 4)]

    hant_scanner = CompiledScanner.from_plan(
        plan,
        include_style_warnings=False,
        script_mode="zh-Hant",
        segmenter=spy_hant,
    )
    hant_report = hant_scanner.scan_text("嚴禁地方")
    assert seen_hant == ["严禁地方"]
    assert hant_report.hits == []


def test_zh_boundary_runs_before_min_occurrences(
    tmp_path: Path,
) -> None:
    _make_workspace(
        tmp_path,
        {
            "a.json": _lexicon(
                "lexicon:a",
                [{"term": "禁地", "min_occurrences": 2}],
            )
        },
        {"r.json": _rule("rule:r", ban_refs=["lexicon:a"])},
    )
    plan = resolve_rules(
        LexiconRegistry.from_dirs(tmp_path), rule_keys=["rule:r"]
    )
    scanner = CompiledScanner.from_plan(plan, script_mode="off")

    assert scanner.scan_text("严禁地方，再次严禁地方").hits == []
    # Discriminative ordering check: 1 genuine hit + 1 cross-boundary false
    # positive must drop to 1 (< min_occurrences=2) and yield [].
    assert scanner.scan_text("闯入禁地，但严禁地方官员进入").hits == []

    hits = scanner.scan_text("闯入禁地，再次闯入禁地").hits
    assert [h.term for h in hits] == ["禁地", "禁地"]
    assert all(h.occurrences == 2 for h in hits)


def test_zh_boundary_max_len_parameter(tmp_path: Path) -> None:
    _make_workspace(
        tmp_path,
        {"a.json": _lexicon("lexicon:a", [{"term": "禁地方"}])},
        {"r.json": _rule("rule:r", ban_refs=["lexicon:a"])},
    )
    plan = resolve_rules(
        LexiconRegistry.from_dirs(tmp_path), rule_keys=["rule:r"]
    )

    def short_segmenter(text: str) -> list[tuple[int, int]]:
        return [(0, 2), (2, 4)]

    scanner2 = CompiledScanner.from_plan(
        plan,
        script_mode="off",
        segmenter=short_segmenter,
        zh_boundary_max_len=2,
    )
    assert [h.term for h in scanner2.scan_text("严禁地方").hits] == [
        "禁地方"
    ]

    scanner3 = CompiledScanner.from_plan(
        plan,
        script_mode="off",
        segmenter=short_segmenter,
        zh_boundary_max_len=3,
    )
    assert scanner3.scan_text("严禁地方").hits == []


def test_zh_boundary_fail_fast_validation(tmp_path: Path) -> None:
    _make_workspace(
        tmp_path,
        {"a.json": _lexicon("lexicon:a", [{"term": "甲"}])},
        {"r.json": _rule("rule:r", ban_refs=["lexicon:a"])},
    )
    plan = resolve_rules(
        LexiconRegistry.from_dirs(tmp_path), rule_keys=["rule:r"]
    )

    with pytest.raises(ValueError):
        CompiledScanner.from_plan(
            plan, script_mode="off", zh_boundary_mode="strict"
        )
    with pytest.raises(ValueError):
        CompiledScanner.from_plan(
            plan, script_mode="off", zh_boundary_max_len=0
        )
    with pytest.raises(ValueError):
        CompiledScanner.from_plan(
            plan, script_mode="off", zh_boundary_max_len=-1
        )
    with pytest.raises(ValueError):
        CompiledScanner.from_plan(
            plan, script_mode="off", zh_boundary_max_len=True
        )
    with pytest.raises(FileNotFoundError):
        CompiledScanner.from_plan(
            plan,
            script_mode="off",
            boundary_dict_path=tmp_path / "missing.txt",
        )


def test_zh_boundary_fail_open_on_empty_segmenter(
    tmp_path: Path,
) -> None:
    _make_workspace(
        tmp_path,
        {"a.json": _lexicon("lexicon:a", [{"term": "禁地"}])},
        {"r.json": _rule("rule:r", ban_refs=["lexicon:a"])},
    )
    plan = resolve_rules(
        LexiconRegistry.from_dirs(tmp_path), rule_keys=["rule:r"]
    )

    scanner = CompiledScanner.from_plan(
        plan, script_mode="off", segmenter=lambda s: []
    )
    assert [h.term for h in scanner.scan_text("闯入禁地").hits] == [
        "禁地"
    ]

    scanner2 = CompiledScanner.from_plan(
        plan,
        script_mode="off",
        segmenter=lambda s: [(-1, 2), (10, 20)],
    )
    assert [h.term for h in scanner2.scan_text("闯入禁地").hits] == [
        "禁地"
    ]


def test_zh_boundary_fail_open_on_partial_segmenter_coverage(
    tmp_path: Path,
) -> None:
    _make_workspace(
        tmp_path,
        {"a.json": _lexicon("lexicon:a", [{"term": "禁地"}])},
        {"r.json": _rule("rule:r", ban_refs=["lexicon:a"])},
    )
    plan = resolve_rules(
        LexiconRegistry.from_dirs(tmp_path), rule_keys=["rule:r"]
    )

    partial = CompiledScanner.from_plan(
        plan, script_mode="off", segmenter=lambda s: [(0, 2)]
    )
    # Hit at [3, 5) is uncovered by [(0, 2)] -> fail-open, must not be dropped.
    assert [h.term for h in partial.scan_text("他闯入禁地做了坏事").hits] == [
        "禁地"
    ]
    # Hit at [1, 3) is only half-covered by [(0, 2)] -> fail-open.
    assert [h.term for h in partial.scan_text("严禁地方").hits] == ["禁地"]

    full = CompiledScanner.from_plan(
        plan, script_mode="off", segmenter=lambda s: [(0, 2), (2, 4)]
    )
    assert full.scan_text("严禁地方").hits == []


def _boundary_fixture(tmp_path: Path):
    _make_workspace(
        tmp_path,
        {"a.json": _lexicon("lexicon:a", [{"term": "开荒"}])},
        {"r.json": _rule("rule:r", ban_refs=["lexicon:a"])},
    )
    bdict = tmp_path / "bdict.txt"
    bdict.write_text("离开 7600\n开荒 99\n", encoding="utf-8")
    plan = resolve_rules(
        LexiconRegistry.from_dirs(tmp_path), rule_keys=["rule:r"]
    )
    return plan, bdict


def test_zh_boundary_extra_words_suppresses_entity_collision(
    tmp_path: Path,
) -> None:
    plan, bdict = _boundary_fixture(tmp_path)

    baseline = CompiledScanner.from_plan(
        plan, script_mode="off", boundary_dict_path=bdict
    )
    assert [
        h.term for h in baseline.scan_text("陆开荒年").hits
    ] == ["开荒"]

    with_extra = CompiledScanner.from_plan(
        plan,
        script_mode="off",
        boundary_dict_path=bdict,
        boundary_extra_words=["陆开"],
    )
    assert with_extra.scan_text("陆开荒年").hits == []
    assert [h.term for h in with_extra.scan_text("他去开荒").hits] == ["开荒"]

    with_generator = CompiledScanner.from_plan(
        plan,
        script_mode="off",
        boundary_dict_path=bdict,
        boundary_extra_words=(w for w in ["陆开"]),
    )
    assert with_generator.scan_text("陆开荒年").hits == []
    assert [h.term for h in with_generator.scan_text("他去开荒").hits] == [
        "开荒"
    ]

    off_scanner = CompiledScanner.from_plan(
        plan,
        script_mode="off",
        zh_boundary_mode="off",
        boundary_extra_words=["陆开"],
    )
    # Silently ignored when boundary filtering is disabled.
    assert [h.term for h in off_scanner.scan_text("陆开荒年").hits] == ["开荒"]

    with pytest.raises(TypeError):
        CompiledScanner.from_plan(
            plan,
            script_mode="off",
            zh_boundary_mode="off",
            boundary_extra_words="陆开",
        )
    with pytest.raises(TypeError):
        CompiledScanner.from_plan(
            plan,
            script_mode="off",
            zh_boundary_mode="off",
            boundary_extra_words=[123],
        )

    def whole(text: str) -> list[tuple[int, int]]:
        return [(0, len(text))]

    with pytest.raises(ValueError):
        CompiledScanner.from_plan(
            plan,
            script_mode="off",
            segmenter=whole,
            boundary_extra_words=["陆开"],
        )
    with pytest.raises(ValueError):
        CompiledScanner.from_plan(
            plan,
            script_mode="off",
            segmenter=whole,
            boundary_extra_words=["", "  "],
        )

    # Empty extra words does not conflict with a custom segmenter.
    combined = CompiledScanner.from_plan(
        plan,
        script_mode="off",
        segmenter=whole,
        boundary_extra_words=(),
    )
    assert isinstance(combined, CompiledScanner)


def test_zh_boundary_extra_words_folds_traditional_in_zh_hant_mode(
    tmp_path: Path,
) -> None:
    plan, bdict = _boundary_fixture(tmp_path)

    baseline = CompiledScanner.from_plan(
        plan, script_mode="zh-Hant", boundary_dict_path=bdict
    )
    assert [h.term for h in baseline.scan_text("陸開荒年").hits] == ["开荒"]

    with_extra = CompiledScanner.from_plan(
        plan,
        script_mode="zh-Hant",
        boundary_dict_path=bdict,
        boundary_extra_words=["陸開"],
    )
    assert with_extra.scan_text("陸開荒年").hits == []
    assert [h.term for h in with_extra.scan_text("他去開荒").hits] == ["开荒"]
