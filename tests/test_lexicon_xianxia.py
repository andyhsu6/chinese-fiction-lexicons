"""Validation tests for the curated xianxia domain lexicon.

The lexicon ships as real repo data under ``lexicons/xianxia.json``; these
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
LEXICON_PATH = REPO_ROOT / "lexicons" / "xianxia.json"
WUXIA_PATH = REPO_ROOT / "lexicons" / "wuxia.json"

ALLOWED_CATEGORIES = {
    "灵气境界",
    "法宝丹药",
    "宗门秘境",
    "术法神通",
    "天劫大道",
    "妖灵精怪",
}

REQUIRED_TERMS = {
    "灵气",
    "筑基",
    "金丹",
    "元婴",
    "化神",
    "渡劫",
    "法宝",
    "乾坤袋",
    "神通",
    # 2026-12 扩充
    "散仙",
    "地仙",
    "灵草",
    "三昧真火",
    "妖兽",
    "灵兽",
    "精怪",
    "妖气",
    "天雷",
    "洞天福地",
}


def _build_scanner(script_mode: str) -> CompiledScanner:
    registry = LexiconRegistry.from_dirs(REPO_ROOT)
    plan = resolve_rules(
        registry,
        extra_ban_refs=[{"lexicon_key": "lexicon:xianxia", "mode": "hard_ban"}],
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


@pytest.fixture(scope="module")
def hant_scanner() -> CompiledScanner:
    return _build_scanner("zh-Hant")


def test_loads_with_expected_metadata(pack) -> None:
    assert pack.schema_version == "1.0"
    assert pack.lexicon_type == "domain"
    assert pack.lexicon_key == "lexicon:xianxia"
    assert pack.version == "1.1.2"
    assert pack.name == "修仙/仙侠词库"
    assert pack.description
    assert pack.exemptions == ("灵丹妙药",)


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
    assert len(entries) >= 150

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


def test_no_overlap_with_wuxia_lexicon(pack) -> None:
    wuxia_terms = {
        entry["term"]
        for entry in json.loads(WUXIA_PATH.read_text(encoding="utf-8"))[
            "entries"
        ]
    }
    assert wuxia_terms.isdisjoint({entry.term for entry in pack.entries})


def test_positive_detection(scanner: CompiledScanner) -> None:
    text = "他吸收天地灵气突破筑基，祭出本命法宝并取出乾坤袋。"
    report = scanner.scan_text(text)

    assert report.script_hits == []
    terms = {hit.term for hit in report.hits}
    assert terms == {"灵气", "筑基", "本命法宝", "乾坤袋"}
    # ``本命法宝`` is the longer span and absorbs the nested ``法宝`` hit.
    assert "法宝" not in terms
    for hit in report.hits:
        assert hit.channel == "hard_ban"
        assert hit.category in ALLOWED_CATEGORIES
        assert hit.note


def test_idiom_exemptions_yield_zero_hits(scanner: CompiledScanner) -> None:
    text = "八仙过海各显神通，这并非什么灵丹妙药，也无神通广大之能。"
    report = scanner.scan_text(text)
    assert report.hits == []
    assert report.warnings == []


def test_zh_hant_scan_folds_and_exempts(
    hant_scanner: CompiledScanner,
) -> None:
    text = "他取出乾坤袋，眾人各顯神通，此乃靈丹妙藥。"
    report = hant_scanner.scan_text(text)

    assert report.script_hits == []
    terms = {hit.term for hit in report.hits}
    assert terms == {"乾坤袋"}
    assert "神通" not in terms
    assert "灵丹" not in terms


@pytest.mark.parametrize(
    "text",
    [
        "他运起内力，施展轻功跃上屋檐，反手掷出飞镖，点倒两名江湖汉子。",
        "周末他回到出租屋，打开外卖软件点了一份牛肉面，顺手把洗好的衣服晾在阳台。"
        "楼下的便利店二十四小时营业，街角的咖啡馆放着轻音乐。",
        "长安城的市集上，商贩挑着担子叫卖，胡商牵着骆驼穿过朱雀大街。"
        "衙门里的书吏正在誊抄户籍，城外的农户忙着收割粟米。",
        # Idioms covered by term-level exemptions must stay clean.
        "他相信天道酬勤，做事讲究因果关系，乐于功德无量的善举，常走康庄大道。",
    ],
)
def test_zero_false_positives_on_non_xianxia_text(
    scanner: CompiledScanner, text: str
) -> None:
    report = scanner.scan_text(text)
    assert report.hits == []
    assert report.warnings == []


def test_modern_collocation_exemptions_and_weak_signal_thresholds(
    scanner: CompiledScanner,
) -> None:
    modern_texts = [
        "这是品牌的制胜法宝，也是这家老字号的传家法宝。",
        "他走在林荫大道上，穿过滨江大道，又在世纪大道换乘地铁。",
        "这片市场曾被视为商业禁地，更是投资人的情感禁地。",
        "历史上那个傀儡政权不过是提线傀儡罢了。",
        "运动员必须克服心魔、战胜心魔，才能发挥出真正水平。",
        "这份报告做了详尽的因果分析，并在景区功德箱前合影留念。",
    ]
    for text in modern_texts:
        report = scanner.scan_text(text)
        assert report.hits == [], text
        assert report.warnings == [], text

    # Weak-signal terms need two occurrences, so a single casual mention is clean.
    weak = scanner.scan_text("这两件事互为因果，也算一件功德。")
    assert weak.hits == []

    genuine = scanner.scan_text(
        "他祭出法宝、悟透大道、闯入禁地、炼制傀儡，却生出心魔。"
    )
    terms = {hit.term for hit in genuine.hits}
    assert {"法宝", "大道", "禁地", "傀儡", "心魔"} <= terms

    repeated = scanner.scan_text(
        "前世因果缠身，今生再续因果；修得无上功德，积攒天地功德。"
    )
    terms = {hit.term for hit in repeated.hits}
    assert {"因果", "功德"} <= terms


def test_karma_and_luck_require_two_occurrences(
    pack, scanner: CompiledScanner
) -> None:
    """``业力``/``气运`` are weak signals: casual single mentions must be clean."""
    occurrences = {entry.term: entry.min_occurrences for entry in pack.entries}
    assert occurrences["业力"] == 2
    assert occurrences["气运"] == 2

    single = scanner.scan_text("这点业力不必挂怀，他只盼今年气运顺遂。")
    assert single.hits == []

    repeated = scanner.scan_text(
        "旧的业力未消，新的业力又至；自身气运不足，难凭气运取胜。"
    )
    assert {"业力", "气运"} <= {hit.term for hit in repeated.hits}
