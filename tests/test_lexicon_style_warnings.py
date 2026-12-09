"""Validation tests for the cross-genre style warnings lexicon.

The lexicon ships as real repo data under ``lexicons/style_warnings.json`` with
``lexicon_type == "warning"``; these tests load it through the production loader
and exercise the compiled scanner's ``style_warning`` routing and the resolver's
domain-only ``ban_refs`` guard.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from cfl.ac_automaton import normalize_text_1to1
from cfl.resolver import (
    LexiconRegistry,
    load_lexicon_file,
    resolve_rules,
)
from cfl.scanner import CompiledScanner
from cfl.script_purity import load_script_purity_maps

REPO_ROOT = Path(__file__).resolve().parents[1]
LEXICON_PATH = REPO_ROOT / "lexicons" / "style_warnings.json"
LEXICON_KEY = "lexicon:style_warnings"

ALLOWED_CATEGORIES = {
    "机械对话标签",
    "高频网文套话",
    "情绪动作堆砌",
    "常见翻译腔",
    "水字数填充",
    "AI微表情与眼神",
    "AI情绪与生理动作",
    "AI过渡与评述套语",
}

REQUIRED_TERMS = {
    "淡淡道",
    "冷笑道",
    "沉声道",
    "倒吸一口凉气",
    "恐怖如斯",
    "嘴角勾起一抹弧度",
}


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def raw_json() -> dict:
    return json.loads(LEXICON_PATH.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def pack():
    return load_lexicon_file(LEXICON_PATH)


@pytest.fixture(scope="module")
def scanner() -> CompiledScanner:
    registry = LexiconRegistry.from_dirs(REPO_ROOT)
    plan = resolve_rules(registry)
    return CompiledScanner.from_plan(
        plan,
        include_style_warnings=True,
        script_mode="off",
    )


# ---------------------------------------------------------------------------
# 1. Metadata
# ---------------------------------------------------------------------------


def test_loads_with_expected_metadata(pack) -> None:
    assert pack.schema_version == "1.0"
    assert pack.lexicon_type == "warning"
    assert pack.lexicon_key == LEXICON_KEY
    assert pack.version == "1.1.0"
    assert pack.name == "跨题材风格预警库"
    assert pack.description


# ---------------------------------------------------------------------------
# 2. Entry quality
# ---------------------------------------------------------------------------


def test_entry_quality(pack) -> None:
    entries = pack.entries
    assert len(entries) >= 130

    normalized: list[str] = []
    for entry in entries:
        assert entry.term
        assert entry.term == entry.term.strip()
        assert entry.match_mode == "literal"
        assert entry.category in ALLOWED_CATEGORIES
        assert entry.note and entry.note.strip()
        assert entry.enabled is True
        assert isinstance(entry.min_occurrences, int)
        assert entry.min_occurrences >= 1
        normalized.append(normalize_text_1to1(entry.term))

    # Zero normalized duplicates.
    assert len(normalized) == len(set(normalized))


# ---------------------------------------------------------------------------
# 3. Required entries
# ---------------------------------------------------------------------------


def test_required_terms_present(pack) -> None:
    by_term = {entry.term: entry for entry in pack.entries}
    assert REQUIRED_TERMS <= set(by_term)
    # Mechanical dialogue tags use the tuned threshold of 3.
    assert by_term["淡淡道"].min_occurrences == 3
    # Egregious clichés fire on the first occurrence.
    assert by_term["倒吸一口凉气"].min_occurrences == 1
    assert by_term["恐怖如斯"].min_occurrences == 1
    assert by_term["嘴角勾起一抹弧度"].min_occurrences == 1


# ---------------------------------------------------------------------------
# 4. min_occurrences threshold & style_warning routing
# ---------------------------------------------------------------------------


def test_dialogue_tag_below_threshold_is_silent(
    scanner: CompiledScanner,
) -> None:
    report = scanner.scan_text("淡淡道。淡淡道。")
    assert report.hits == []
    assert report.warnings == []


def test_dialogue_tag_at_threshold_warns(
    scanner: CompiledScanner,
) -> None:
    report = scanner.scan_text("淡淡道淡淡道淡淡道")

    assert report.hits == []
    assert report.has_hard_issues is False
    assert len(report.warnings) == 3
    for hit in report.warnings:
        assert hit.term == "淡淡道"
        assert hit.channel == "style_warning"
        assert hit.occurrences == 3
        assert hit.sources == (LEXICON_KEY,)


def test_cliche_phrases_warn_but_never_hard_ban(
    scanner: CompiledScanner,
) -> None:
    report = scanner.scan_text("众人倒吸一口凉气，直呼恐怖如斯。")

    assert report.hits == []
    terms = {hit.term for hit in report.warnings}
    assert {"倒吸一口凉气", "恐怖如斯"} <= terms
    for hit in report.warnings:
        assert hit.channel == "style_warning"


def test_style_warnings_can_be_disabled() -> None:
    registry = LexiconRegistry.from_dirs(REPO_ROOT)
    plan = resolve_rules(registry)
    scanner = CompiledScanner.from_plan(
        plan,
        include_style_warnings=False,
        script_mode="off",
    )
    report = scanner.scan_text("淡淡道淡淡道淡淡道")
    assert report.warnings == []


def test_substring_threshold_consistency(pack) -> None:
    literal_entries = [
        (entry, normalize_text_1to1(entry.term))
        for entry in pack.entries
        if entry.enabled and entry.match_mode == "literal"
    ]

    for a, norm_a in literal_entries:
        for b, norm_b in literal_entries:
            if a is b:
                continue
            if norm_a in norm_b:
                assert a.min_occurrences >= b.min_occurrences, (
                    "substring threshold inconsistency: "
                    f"{a.term!r} (min_occurrences={a.min_occurrences}) is a "
                    f"substring of {b.term!r} "
                    f"(min_occurrences={b.min_occurrences}); the shorter term "
                    "must not fire earlier than its superstring"
                )


def test_ai_flavor_tiered_thresholds_and_containment(
    scanner: CompiledScanner,
) -> None:
    # -- min_occurrences == 1: fires on first occurrence ---------------------
    report = scanner.scan_text("他眸底闪过一丝冷意，语气平淡得像在说天气。")
    assert report.hits == []
    assert {h.term for h in report.warnings} == {
        "眸底闪过",
        "语气平淡得像",
    }
    for hit in report.warnings:
        assert hit.channel == "style_warning"

    # -- min_occurrences == 2 ----------------------------------------------
    quiet = scanner.scan_text("他喉结微动，指节泛白，长长吐出一口气。")
    assert quiet.warnings == []
    assert quiet.hits == []

    doubled = scanner.scan_text(
        "他喉结微动，指节泛白，长长吐出一口气。"
        "她喉结微动，指节泛白，长长吐出一口气。"
    )
    assert doubled.hits == []
    assert {h.term for h in doubled.warnings} == {
        "喉结微动",
        "指节泛白",
        "长长吐出一口气",
    }
    for hit in doubled.warnings:
        assert hit.occurrences == 2
        assert hit.channel == "style_warning"

    # -- min_occurrences == 3 ----------------------------------------------
    twice_a = scanner.scan_text(
        "那一瞬间，他觉得这就够了。那一瞬间，他又想这就够了。"
    )
    assert twice_a.warnings == []

    thrice_a = scanner.scan_text(
        "那一瞬间，他觉得这就够了。那一瞬间，他又想这就够了。这就够了。"
    )
    assert {h.term for h in thrice_a.warnings} == {"这就够了"}
    for hit in thrice_a.warnings:
        assert hit.occurrences == 3

    twice_b = scanner.scan_text(
        "他握紧了拳头，打破了沉默，空气中弥漫着潮气，说不上为什么。"
        "她握紧了拳头，打破了沉默，空气中弥漫着潮气，说不上为什么。"
    )
    assert twice_b.warnings == []

    thrice_b = scanner.scan_text(
        "他握紧了拳头，打破了沉默，空气中弥漫着潮气，说不上为什么。"
        "她握紧了拳头，打破了沉默，空气中弥漫着潮气，说不上为什么。"
        "他又握紧了拳头。"
    )
    assert {h.term for h in thrice_b.warnings} == {"握紧了拳头"}
    for hit in thrice_b.warnings:
        assert hit.occurrences == 3

    # -- partial-overlap exemption ------------------------------------------
    overlapped = scanner.scan_text(
        "他带着一丝不易察觉地冷笑。她带着一丝不易察觉地皱眉。"
    )
    assert {h.term for h in overlapped.warnings} == {"带着一丝不易察觉"}

    bare = scanner.scan_text("他不易察觉地叹气。她不易察觉地摇头。")
    assert {h.term for h in bare.warnings} == {"不易察觉地"}
    for hit in bare.warnings:
        assert hit.occurrences == 2

    # -- containment dedupe: 勾起一抹 ⊂ 嘴角勾起一抹弧度 -------------------
    single_gou = scanner.scan_text("他嘴角勾起一抹弧度。")
    assert {h.term for h in single_gou.warnings} == {"嘴角勾起一抹弧度"}
    assert len(single_gou.warnings) == 1

    double_gou = scanner.scan_text("他嘴角勾起一抹弧度。她嘴角勾起一抹弧度。")
    assert {h.term for h in double_gou.warnings} == {"嘴角勾起一抹弧度"}

    # -- containment threshold preservation: 眼中闪过一丝 ⊂ 眼中闪过一丝寒芒 --
    single_han = scanner.scan_text("他眼中闪过一丝寒芒。")
    assert single_han.warnings == []

    double_han = scanner.scan_text("他眼中闪过一丝寒芒。她眼中闪过一丝寒芒。")
    assert {h.term for h in double_han.warnings} == {"眼中闪过一丝寒芒"}

    mixed_han = scanner.scan_text("他眼中闪过一丝寒芒，她眼中闪过一丝笑意。")
    assert {h.term for h in mixed_han.warnings} == {"眼中闪过一丝"}
    for hit in mixed_han.warnings:
        assert hit.occurrences == 2

    # -- Traditional Chinese recall ----------------------------------------
    registry = LexiconRegistry.from_dirs(REPO_ROOT)
    plan = resolve_rules(registry)
    hant_scanner = CompiledScanner.from_plan(
        plan,
        include_style_warnings=True,
        script_mode="zh-Hant",
        script_maps=load_script_purity_maps(),
    )
    hant_report = hant_scanner.scan_text(
        "他眸底閃過冷意，吐出一口濁氣，又吐出一口濁氣。"
    )
    assert hant_report.script_hits == []
    assert hant_report.hits == []
    assert {h.term for h in hant_report.warnings} == {
        "眸底闪过",
        "吐出一口浊气",
    }


def test_translationese_native_chinese_not_flagged(
    scanner: CompiledScanner,
) -> None:
    # Native Chinese uses that must never trip the translationese warnings.
    native = scanner.scan_text(
        "店伙计端来一壶热茶，掌柜对天发誓绝无虚言，老兄请留步。"
    )
    assert native.warnings == []
    assert native.hits == []

    idiom = scanner.scan_text(
        "真是活见鬼了，大白天见鬼不成，他以为自己白日见鬼。"
    )
    assert idiom.warnings == []
    assert idiom.hits == []

    # Narrow replacement entry: "嘿，伙计" fires on the first occurrence only.
    greet = scanner.scan_text("嘿，伙计，这事交给我。")
    greet_warnings = [w for w in greet.warnings if w.term == "嘿，伙计"]
    assert len(greet_warnings) == 1
    greet_hit = greet_warnings[0]
    assert greet_hit.channel == "style_warning"
    assert greet_hit.occurrences == 1
    assert greet.hits == []

    # Replacement entry: "我发誓" needs two occurrences before warning.
    once = scanner.scan_text("我发誓今天不再迟到。")
    assert once.warnings == []

    twice = scanner.scan_text("我发誓。我发誓这次一定做到。")
    swear_warnings = [w for w in twice.warnings if w.term == "我发誓"]
    assert swear_warnings
    assert {w.term for w in twice.warnings} == {"我发誓"}
    for swear_hit in swear_warnings:
        assert swear_hit.channel == "style_warning"
        assert swear_hit.occurrences == 2
    assert twice.hits == []

    # Standalone "见鬼" still fires; only native idiom spans are exempt.
    standalone = scanner.scan_text("见鬼！这锁怎么打不开。")
    ghost_warnings = [w for w in standalone.warnings if w.term == "见鬼"]
    assert len(ghost_warnings) == 1
    ghost_hit = ghost_warnings[0]
    assert ghost_hit.channel == "style_warning"
    assert ghost_hit.occurrences == 1
    assert standalone.hits == []

    # Traditional Chinese input folds to the simplified entry, and the
    # traditional script itself is not reported as a purity violation.
    registry = LexiconRegistry.from_dirs(REPO_ROOT)
    plan = resolve_rules(registry)
    hant_scanner = CompiledScanner.from_plan(
        plan,
        include_style_warnings=True,
        script_mode="zh-Hant",
        script_maps=load_script_purity_maps(),
    )
    hant_report = hant_scanner.scan_text("嘿，夥計，這事交給我。")
    assert hant_report.script_hits == []
    assert hant_report.hits == []
    assert len(hant_report.warnings) == 1
    assert hant_report.warnings[0].term == "嘿，伙计"
    assert hant_report.warnings[0].matched_text == "嘿，夥計"
    assert hant_report.warnings[0].channel == "style_warning"


# ---------------------------------------------------------------------------
# 5. Warning lexicons cannot be referenced as ban_refs
# ---------------------------------------------------------------------------


def test_style_lexicon_rejected_as_ban_ref(tmp_path: Path) -> None:
    rules_dir = tmp_path / "rules"
    rules_dir.mkdir()
    (rules_dir / "bad.json").write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "version": "1.0.0",
                "rule_key": "rule:bad",
                "name": "Bad Rule",
                "description": "",
                "ban_refs": [LEXICON_KEY],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    registry = LexiconRegistry.from_dirs(REPO_ROOT, [tmp_path])
    with pytest.raises(ValueError):
        resolve_rules(registry, rule_keys=["rule:bad"])
