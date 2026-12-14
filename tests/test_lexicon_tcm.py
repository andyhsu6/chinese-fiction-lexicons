"""Validation tests for the curated TCM (中医中药) domain lexicon.

The lexicon ships as real repo data under ``lexicons/tcm.json``; these tests
load it through the production loader and exercise the compiled scanner.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from cfl.ac_automaton import normalize_text_1to1
from cfl.resolver import LexiconRegistry, load_lexicon_file, resolve_rules
from cfl.scanner import CompiledScanner

REPO_ROOT = Path(__file__).resolve().parents[1]
LEXICON_PATH = REPO_ROOT / "lexicons" / "tcm.json"
COMMON_WORDS_PATH = REPO_ROOT / "common" / "common_words_zh.txt"

ALLOWED_CATEGORIES = {
    "中药本草",
    "方剂成药",
    "针灸经络",
    "证候病机",
    "诊法脉象",
    "医理治法",
    "医籍医史",
}

REQUIRED_TERMS = {
    "甘草",
    "黄芪",
    "当归",
    "白术",
    "茯苓",
    "柴胡",
    "桂枝",
    "足三里穴",
    "气滞血瘀证",
    "脾胃气虚证",
    "伤寒论",
    "辨证",
    "四君子汤",
}


def _build_scanner(script_mode: str) -> CompiledScanner:
    registry = LexiconRegistry.from_dirs(REPO_ROOT)
    plan = resolve_rules(
        registry,
        extra_ban_refs=[{"lexicon_key": "lexicon:tcm", "mode": "hard_ban"}],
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
    assert pack.lexicon_key == "lexicon:tcm"
    assert pack.version == "1.1.1"
    assert pack.name == "中医中药词库"
    assert pack.description
    assert pack.exemptions == ()


def test_no_level_field_on_any_entry(raw_json: dict) -> None:
    entries = raw_json["entries"]
    assert entries
    for entry in entries:
        assert "level" not in entry
    assert '"level"' not in json.dumps(raw_json, ensure_ascii=False)


def test_entry_quality(pack) -> None:
    entries = pack.entries
    assert 3000 <= len(entries) <= 4000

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


REMOVED_EVERYDAY_AND_CULTURAL_TERMS = {
    # 日常食材/动植物/器物
    "山楂",
    "木瓜",
    "杏仁",
    "槟榔",
    "牡蛎",
    "百合",
    "菊花",
    "薄荷",
    "蜈蚣",
    "丁香",
    "沉香",
    "朱砂",
    "琥珀",
    "石膏",
    "磁石",
    "饴糖",
    "龙骨",
    # 泛文化/武侠/通用医疗/地名
    "阴阳",
    "五行",
    "正气",
    "邪气",
    "常山",
    "内伤",
    "命门",
    "开窍",
    "养生",
    "病因",
    "脉动",
    "药材",
    "药方",
    "汤药",
    "气血",
    "经脉",
    "经络",
}


def test_removed_everyday_and_cultural_terms_absent(pack) -> None:
    assert len(REMOVED_EVERYDAY_AND_CULTURAL_TERMS) == 34
    terms = {entry.term for entry in pack.entries}
    assert REMOVED_EVERYDAY_AND_CULTURAL_TERMS.isdisjoint(terms)
    assert len(pack.entries) == 3461


def test_no_overlap_with_common_words_or_other_lexicons(pack) -> None:
    common = {
        line.strip()
        for line in COMMON_WORDS_PATH.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    }
    terms = {entry.term for entry in pack.entries}
    assert terms.isdisjoint(common)

    for path in sorted((REPO_ROOT / "lexicons").glob("*.json")):
        if path == LEXICON_PATH:
            continue
        other = json.loads(path.read_text(encoding="utf-8"))
        other_terms = {
            entry["term"]
            for entry in other.get("entries", [])
            if isinstance(entry, dict) and isinstance(entry.get("term"), str)
        }
        assert terms.isdisjoint(other_terms), path.name


FORBIDDEN_MODERN_SUBSTRINGS = (
    "口服",
    "综合症",
    "综合征",
    "细胞",
    "注射液",
    "胶囊",
    "颗粒",
    "软膏",
    "凝胶",
    "洗剂",
    "喷雾剂",
    "滴眼液",
    "抗生素",
    "维生素",
    "激素",
    "基因",
    "蛋白",
    "手术",
    "麻醉",
    "造影",
    "超声",
    "激光",
    "磁共振",
    "检查",
    "测定",
    "试验",
    "培养",
    "模型",
    "心理",
    "疗法",
    "诊断",
    "病理",
    "生理",
    "解剖",
    "临床",
    "护理",
    "康复",
    "预防",
    "保健",
)


def test_no_modern_medical_substrings(pack) -> None:
    for entry in pack.entries:
        for marker in FORBIDDEN_MODERN_SUBSTRINGS:
            assert marker not in entry.term, (entry.term, marker)


MALFORMED_TERMS = {
    "否定例证",
    "肯定例证",
    "方名柴胡疏肝散",
    "更有丹栀逍遥散",
    "阴虚火旺自可煎",
    "麦冬加入长寿丸",
    "并平脉辨证",
    "金匮贤气丸",
    "金缩固精丸",
    "金负固精丸",
    "半夏白木天麻汤",
    "甘麦在枣汤",
    "神曲丸磁朱丸",
    "膈下逐淤汤",
    "血府逐淤汤",
    "身痛逐淤汤",
    "茵陈四逆散",
    "通脉四逆散",
    "防己茯苓丸",
    "玄明粉丸",
    "霍朴夏苓汤",
    "脾胃专虚精微不运证",
}


def test_no_known_malformed_terms(pack) -> None:
    terms = {entry.term for entry in pack.entries}
    assert terms.isdisjoint(MALFORMED_TERMS)


def test_no_concatenated_syndrome_terms(pack) -> None:
    for entry in pack.entries:
        if entry.category == "证候病机":
            assert entry.term.count("证") == 1, entry.term


def test_positive_detection(scanner: CompiledScanner) -> None:
    text = (
        "他先诊脉，再取黄芪、当归与甘草，又取足三里穴施针，"
        "辨证为脾胃气虚证。"
    )
    report = scanner.scan_text(text)

    assert report.script_hits == []
    terms = {hit.term for hit in report.hits}
    assert terms == {
        "黄芪",
        "当归",
        "甘草",
        "足三里穴",
        "辨证",
        "脾胃气虚证",
    }
    for hit in report.hits:
        assert hit.channel == "hard_ban"
        assert hit.category in ALLOWED_CATEGORIES
        assert hit.note


def test_wenli_respects_word_boundary_without_losing_medical_usage(
    scanner: CompiledScanner,
) -> None:
    """``温里`` must not fire across the genuine word boundary in ``余温里``."""

    report = scanner.scan_text("掌心余温里还残留着茶香。")
    assert "温里" not in {hit.term for hit in report.hits}

    medical = scanner.scan_text("中医治法讲究温里散寒。")
    assert "温里" in {hit.term for hit in medical.hits}


def test_damp_heat_requires_two_occurrences(
    pack, scanner: CompiledScanner
) -> None:
    """``湿热`` is a weak signal: weather/body feel mentions must stay clean."""

    occurrences = {entry.term: entry.min_occurrences for entry in pack.entries}
    assert occurrences["湿热"] == 2

    single = scanner.scan_text("南方天气湿热，晾在阳台的衣服两天没干。")
    assert "湿热" not in {hit.term for hit in single.hits}

    repeated = scanner.scan_text("证属湿热内蕴，湿热之邪久留不去。")
    assert "湿热" in {hit.term for hit in repeated.hits}


@pytest.mark.parametrize(
    "text",
    [
        "周末他回到出租屋，打开外卖软件点了一份牛肉面，顺手把洗好的衣服晾在阳台。"
        "楼下的便利店二十四小时营业，街角的咖啡馆放着轻音乐。",
        "长安城的市集上，商贩挑着担子叫卖，胡商牵着骆驼穿过朱雀大街。"
        "衙门里的书吏正在誊抄户籍，城外的农户忙着收割粟米。",
    ],
)
def test_zero_false_positives_on_non_tcm_text(
    scanner: CompiledScanner, text: str
) -> None:
    report = scanner.scan_text(text)
    assert report.hits == []
    assert report.warnings == []


@pytest.mark.parametrize("genre", ["都市", "武侠"])
def test_tcm_unbound_by_default_and_opt_in_warning_works(genre: str) -> None:
    registry = LexiconRegistry.from_dirs(REPO_ROOT)

    # By default the TCM lexicon is neither banned nor allowed for these genres.
    default_plan = resolve_rules(registry, genre=genre)
    assert "lexicon:tcm" not in default_plan.effective_ban_refs

    default_scanner = CompiledScanner.from_plan(
        default_plan, include_style_warnings=False, script_mode="off"
    )
    default_report = default_scanner.scan_text(
        "他抓起黄芪，忽然感知到一缕灵气。"
    )
    default_hits = {hit.term for hit in default_report.hits}
    default_warnings = {warning.term for warning in default_report.warnings}
    assert "灵气" in default_hits
    assert "黄芪" not in default_warnings
    assert "黄芪" not in default_hits

    # Opting in with warning_only makes TCM terms warnings, not hard hits.
    opt_in_plan = resolve_rules(
        registry,
        genre=genre,
        extra_ban_refs=[{"lexicon_key": "lexicon:tcm", "mode": "warning_only"}],
    )
    assert opt_in_plan.effective_ban_refs["lexicon:tcm"] == "warning_only"

    opt_in_scanner = CompiledScanner.from_plan(
        opt_in_plan, include_style_warnings=False, script_mode="off"
    )
    opt_in_report = opt_in_scanner.scan_text(
        "他抓起黄芪，又按压足三里穴，忽然感知到一缕灵气。"
    )
    opt_in_hits = {hit.term for hit in opt_in_report.hits}
    opt_in_warnings = {warning.term for warning in opt_in_report.warnings}
    assert "灵气" in opt_in_hits
    assert "黄芪" in opt_in_warnings
    assert "足三里穴" in opt_in_warnings
    assert "黄芪" not in opt_in_hits
    assert "足三里穴" not in opt_in_hits


def test_compound_genre_applies_tcm_and_urban_rules() -> None:
    registry = LexiconRegistry.from_dirs(REPO_ROOT)
    plan = resolve_rules(registry, genre="都市中医")
    assert "rule:tcm" in plan.applied_rules
    assert "rule:urban" in plan.applied_rules
