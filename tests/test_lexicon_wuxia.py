"""Validation tests for the curated wuxia domain lexicon.

The lexicon ships as real repo data under ``lexicons/wuxia.json``; these
tests load it through the production loader and exercise the compiled
scanner against it.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from cfl.ac_automaton import normalize_text_1to1
from cfl.resolver import LexiconRegistry, load_lexicon_file, resolve_rules
from cfl.scanner import CompiledScanner

REPO_ROOT = Path(__file__).resolve().parents[1]
LEXICON_PATH = REPO_ROOT / "lexicons" / "wuxia.json"

ALLOWED_CATEGORIES = {
    "内功心法",
    "江湖门派",
    "招式轻功",
    "兵器暗器",
    "江湖称谓",
    "江湖规矩",
}


@pytest.fixture(scope="module")
def raw_json() -> dict:
    return json.loads(LEXICON_PATH.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def pack():
    return load_lexicon_file(LEXICON_PATH)


@pytest.fixture(scope="module")
def scanner() -> CompiledScanner:
    registry = LexiconRegistry.from_dirs(REPO_ROOT)
    plan = resolve_rules(
        registry,
        extra_ban_refs=[{"lexicon_key": "lexicon:wuxia", "mode": "hard_ban"}],
    )
    return CompiledScanner.from_plan(
        plan, include_style_warnings=False, script_mode="off"
    )


def test_loads_with_expected_metadata(pack) -> None:
    assert pack.schema_version == "1.0"
    assert pack.lexicon_type == "domain"
    assert pack.lexicon_key == "lexicon:wuxia"
    assert pack.version == "1.1.1"
    assert pack.name == "武侠词库"
    assert pack.description


def test_no_level_field_on_any_entry(raw_json: dict) -> None:
    entries = raw_json["entries"]
    assert entries
    for entry in entries:
        assert "level" not in entry
    # Guard against a stray nested "level" key anywhere in the payload.
    assert '"level"' not in json.dumps(raw_json, ensure_ascii=False)


def test_entry_quality(pack) -> None:
    entries = pack.entries
    # Only a quality floor is asserted; the curated pack keeps growing.
    assert len(entries) >= 140

    normalized: list[str] = []
    for entry in entries:
        assert entry.term
        assert entry.term == entry.term.strip()
        assert entry.match_mode == "literal"
        assert entry.category in ALLOWED_CATEGORIES
        # Weak-signal entries may require 2+ occurrences to suppress casual mentions.
        assert entry.min_occurrences in (1, 2)
        assert entry.note and entry.note.strip()
        assert entry.enabled is True
        normalized.append(normalize_text_1to1(entry.term))

    assert len(normalized) == len(set(normalized))


def test_positive_detection(scanner: CompiledScanner) -> None:
    text = "他运起丹田真气，施展轻功跃上屋檐，反手掷出三枚飞镖。"
    report = scanner.scan_text(text)

    assert report.script_hits == []
    assert {hit.term for hit in report.hits} == {"丹田真气", "轻功", "飞镖"}
    for hit in report.hits:
        assert hit.channel == "hard_ban"
        assert hit.category in ALLOWED_CATEGORIES
        assert hit.note


@pytest.mark.parametrize(
    "text",
    [
        "周末他回到出租屋，打开外卖软件点了一份牛肉面，顺手把洗好的衣服晾在阳台。"
        "楼下的便利店二十四小时营业，街角的咖啡馆放着轻音乐。",
        "长安城的市集上，商贩挑着担子叫卖，胡商牵着骆驼穿过朱雀大街。"
        "衙门里的书吏正在誊抄户籍，城外的农户忙着收割粟米。",
    ],
)
def test_zero_false_positives_on_non_wuxia_text(
    scanner: CompiledScanner, text: str
) -> None:
    report = scanner.scan_text(text)
    assert report.hits == []
    assert report.warnings == []


def test_configured_exemption_suppresses_generic_term(
    scanner: CompiledScanner,
) -> None:
    # ``内力`` is exempted inside the physics idiom ``内力作用``.
    report = scanner.scan_text("物理课上，老师讲解内力作用与外力平衡的区别。")
    assert report.hits == []

    # The same term still fires outside its exemption span.
    plain = scanner.scan_text("他催动内力，击退了对手。")
    assert {hit.term for hit in plain.hits} == {"内力"}


def test_modern_collocation_exemptions(scanner: CompiledScanner) -> None:
    modern_texts = [
        "这家企业多年来坚持苦练内功，企业修炼内功才能行稳致远。",
        "酒吧墙上挂着一块飞镖盘，周末还有飞镖比赛。",
        "学术讨论应当抛开门派之见。",
    ]
    for text in modern_texts:
        report = scanner.scan_text(text)
        assert report.hits == [], text
        assert report.warnings == [], text

    genuine = scanner.scan_text("他在密室修炼内功，反手掷出飞镖，独闯各家门派。")
    terms = {hit.term for hit in genuine.hits}
    assert {"内功", "飞镖", "门派"} <= terms
