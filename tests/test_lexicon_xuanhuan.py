"""Validation tests for the curated xuanhuan / western-fantasy lexicon.

The lexicon ships as real repo data under ``lexicons/xuanhuan.json``; these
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
LEXICON_PATH = REPO_ROOT / "lexicons" / "xuanhuan.json"
WUXIA_PATH = REPO_ROOT / "lexicons" / "wuxia.json"
XIANXIA_PATH = REPO_ROOT / "lexicons" / "xianxia.json"

ALLOWED_CATEGORIES = {
    "斗气魔力",
    "魔法斗技",
    "血脉领域",
    "异界种族",
    "职业公会",
    "奇幻器物",
}

REQUIRED_TERMS = {
    "斗气",
    "魔法师",
    "大魔导师",
    "禁咒",
    "血脉觉醒",
    "精灵族",
    "圣骑士",
    "炼金术士",
    "魔晶",
    # 2026-12 扩充
    "凶兽",
    "异兽",
    "亚龙",
    "九尾狐",
    "应龙",
    "龙骑士",
    "世界树",
    "魔法学院",
}


def _build_scanner(script_mode: str) -> CompiledScanner:
    registry = LexiconRegistry.from_dirs(REPO_ROOT)
    plan = resolve_rules(
        registry,
        extra_ban_refs=[{"lexicon_key": "lexicon:xuanhuan", "mode": "hard_ban"}],
    )
    return CompiledScanner.from_plan(
        plan,
        include_style_warnings=False,
        script_mode=script_mode,
    )


@pytest.fixture(scope="module")
def raw_json() -> dict:
    return json.loads(LEXICON_PATH.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def pack():
    return load_lexicon_file(LEXICON_PATH)


@pytest.fixture(scope="module")
def scanner() -> CompiledScanner:
    return _build_scanner("off")


def test_loads_with_expected_metadata(pack) -> None:
    assert pack.schema_version == "1.0"
    assert pack.lexicon_type == "domain"
    assert pack.lexicon_key == "lexicon:xuanhuan"
    assert pack.version == "1.1.1"
    assert pack.name == "玄幻/西幻词库"
    assert pack.description
    assert pack.exemptions == ()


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


def test_required_terms_present(pack) -> None:
    terms = {entry.term for entry in pack.entries}
    assert REQUIRED_TERMS <= terms


def test_no_overlap_with_existing_lexicons(pack) -> None:
    own_terms = {entry.term for entry in pack.entries}
    wuxia_terms = {
        entry["term"]
        for entry in json.loads(WUXIA_PATH.read_text(encoding="utf-8"))[
            "entries"
        ]
    }
    xianxia_terms = {
        entry["term"]
        for entry in json.loads(XIANXIA_PATH.read_text(encoding="utf-8"))[
            "entries"
        ]
    }
    assert own_terms.isdisjoint(wuxia_terms)
    assert own_terms.isdisjoint(xianxia_terms)


def test_positive_detection(scanner: CompiledScanner) -> None:
    text = (
        "大魔导师挥动法杖吟唱禁咒，身旁的圣骑士激发斗气护盾，"
        "从精灵族长老手中接过魔晶。"
    )
    report = scanner.scan_text(text)

    assert report.script_hits == []
    terms = {hit.term for hit in report.hits}
    assert terms == {
        "大魔导师",
        "法杖",
        "禁咒",
        "圣骑士",
        "斗气护盾",
        "精灵族",
        "魔晶",
    }
    # ``大魔导师`` absorbs the nested ``魔导师``; ``斗气护盾`` absorbs ``斗气``.
    assert "魔导师" not in terms
    assert "斗气" not in terms
    for hit in report.hits:
        assert hit.channel == "hard_ban"
        assert hit.category in ALLOWED_CATEGORIES
        assert hit.note


@pytest.mark.parametrize(
    "text",
    [
        # Ordinary urban life.
        "周末他回到出租屋，打开外卖软件点了一份牛肉面，顺手把洗好的衣服晾在阳台。"
        "楼下的便利店二十四小时营业，街角的咖啡馆放着轻音乐。",
        # Ordinary historical setting.
        "长安城的市集上，商贩挑着担子叫卖，胡商牵着骆驼穿过朱雀大街。"
        "衙门里的书吏正在誊抄户籍，城外的农户忙着收割粟米。",
        # Wuxia-flavoured text must not trigger the fantasy lexicon.
        "他运起内力，施展轻功跃上屋檐，反手掷出飞镖，点倒两名江湖汉子。",
        # Xianxia-flavoured text must not trigger the fantasy lexicon.
        "他盘膝而坐，吸收天地灵气，祭出飞剑斩向妖兽，心中默念清心咒。",
        # Plain idiom / everyday prose.
        "他相信知识就是力量，做事讲究脚踏实地，乐于助人，常走宽阔的大路。",
    ],
)
def test_zero_false_positives_on_non_xuanhuan_text(
    scanner: CompiledScanner, text: str
) -> None:
    report = scanner.scan_text(text)
    assert report.hits == []
    assert report.warnings == []


def test_modern_collocation_exemptions_and_weak_signal_thresholds(
    scanner: CompiledScanner,
) -> None:
    modern_texts = [
        "他们俩经常为这点小事互相斗气，劝他别斗气了。",
        "这首曲子有种神奇魔力，听起来令人沉醉。",
    ]
    for text in modern_texts:
        report = scanner.scan_text(text)
        assert report.hits == [], text
        assert report.warnings == [], text

    # Weak-signal terms need two occurrences, so a single casual mention is clean.
    weak = scanner.scan_text("这座老城总有种说不出的魔力。")
    assert weak.hits == []

    genuine = scanner.scan_text(
        "骑士周身斗气暴涨，法阵中的魔力翻涌，魔力几乎凝成实质。"
    )
    terms = {hit.term for hit in genuine.hits}
    assert {"斗气", "魔力"} <= terms
