"""Validation tests for the curated GameLit / System domain lexicon.

The lexicon ships as real repo data under ``lexicons/gamelit.json``; these tests
load it through the production loader and exercise the compiled scanner
against it, including ASCII word-boundary precision and ``zh-Hant`` folding.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from cfl.ac_automaton import normalize_text_1to1
from cfl.resolver import LexiconRegistry, load_lexicon_file, resolve_rules
from cfl.scanner import CompiledScanner

REPO_ROOT = Path(__file__).resolve().parents[1]
LEXICON_PATH = REPO_ROOT / "lexicons" / "gamelit.json"

OTHER_LEXICON_PATHS = {
    "wuxia": REPO_ROOT / "lexicons" / "wuxia.json",
    "xianxia": REPO_ROOT / "lexicons" / "xianxia.json",
    "xuanhuan": REPO_ROOT / "lexicons" / "xuanhuan.json",
    "urban_modern": REPO_ROOT / "lexicons" / "urban_modern.json",
    "historical": REPO_ROOT / "lexicons" / "historical.json",
    "scifi": REPO_ROOT / "lexicons" / "scifi.json",
}

ALLOWED_CATEGORIES = {
    "属性面板",
    "系统提示",
    "副本机制",
    "游戏数值",
    "ASCII术语",
    "装备技能",
}

REQUIRED_TERMS = {
    # 属性面板与系统提示
    "属性面板",
    "属性点",
    "自由属性点",
    "经验值",
    "升级提示",
    "技能树",
    "技能点",
    "冷却时间",
    "系统",
    "系统提示",
    "系统面板",
    "系统商城",
    "系统任务",
    "主线任务",
    "支线任务",
    "隐藏任务",
    "任务追踪",
    "成就系统",
    "签到奖励",
    "抽奖轮盘",
    "好感度",
    "仇恨值",
    "战斗力数值",
    "血条",
    "蓝条",
    "经验条",
    "等级上限",
    "满级",
    "新手村",
    "新手礼包",
    "转职任务",
    # 副本机制
    "副本",
    "团队副本",
    "单人副本",
    "隐藏副本",
    "刷副本",
    "开荒",
    "团灭",
    "通关奖励",
    "Boss",
    "大Boss",
    "野外Boss",
    "世界Boss",
    "NPC",
    "掉落",
    "爆装备",
    "红名",
    "白名",
    "安全区",
    "复活点",
    "回城卷轴",
    "传送点",
    "排行榜",
    "战力榜",
    "公会战",
    "竞技场",
    "段位",
    "排位赛",
    "匹配机制",
    "外挂",
    "作弊码",
    "存档",
    "读档",
    "删档",
    "内测",
    "公测",
    "游戏追踪",
    "游戏界面",
    "游戏背包",
    "物品栏",
    "装备栏",
    "时装栏",
    "拍卖行",
    "世界频道",
    "组队频道",
    # 游戏数值与 ASCII 术语
    "HP",
    "MP",
    "Buff",
    "Debuff",
    "DPS",
    "EXP",
    "CD",
    "AOE",
    "PVP",
    "PVE",
    "GM",
    "PK",
    "OT",
    "暴击率",
    "闪避率",
    "命中率",
    "防御力",
    "攻击力",
    "生命值",
    "法力值",
    "耐力值",
    "敏捷值",
    "智力值",
    "幸运值",
    "装备强化",
    "宝石镶嵌",
    "套装效果",
    "词条属性",
    "稀有度",
    "史诗装备",
    "传说装备",
    "神器装备",
    "技能冷却",
    "被动技能",
    "主动技能",
    "大招",
    "控制技能",
}


def _build_scanner(script_mode: str = "off") -> CompiledScanner:
    registry = LexiconRegistry.from_dirs(REPO_ROOT)
    plan = resolve_rules(
        registry,
        extra_ban_refs=[
            {"lexicon_key": "lexicon:gamelit", "mode": "hard_ban"}
        ],
    )
    return CompiledScanner.from_plan(
        plan,
        include_style_warnings=False,
        script_mode=script_mode,
    )


def _load_terms(path: Path) -> set[str]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    return {entry["term"] for entry in raw["entries"]}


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
    assert pack.lexicon_key == "lexicon:gamelit"
    assert pack.version == "1.0.1"
    assert pack.name == "游戏/系统流词库"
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
    assert 85 <= len(entries) <= 115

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


def test_mp_and_system_exemptions(pack) -> None:
    by_term = {entry.term: entry for entry in pack.entries}

    mp = by_term["MP"]
    assert "MP3" in mp.exemptions
    assert "MP4" in mp.exemptions

    # ``系统`` must carry modern non-gamelit compounds so that ordinary
    # technical text is not flagged.
    system = by_term["系统"]
    assert "系统" not in system.exemptions
    for exemption in (
        "操作系统",
        "生态系统",
        "神经系统",
        "免疫系统",
        "消化系统",
        "呼吸系统",
        "导航系统",
        "监控系统",
        "供水系统",
        "供电系统",
        "空调系统",
        "文件系统",
        "银行系统",
        "交通系统",
        "教育系统",
        "医疗系统",
        "支付系统",
        "安保系统",
        "电力系统",
        "排水系统",
        "物流系统",
        "征信系统",
    ):
        assert exemption in system.exemptions


def test_system_and_safe_zone_do_not_flag_modern_compounds(
    scanner: CompiledScanner,
) -> None:
    """Ordinary technical/institutional prose must stay clean.

    ``系统`` is a legitimate modern word; only its gamelit sense is a signal.
    ``安全区`` likewise appears inside the everyday ``安全区域`` collocation.
    """

    report = scanner.scan_text(
        "银行系统完成升级，支付系统与交通系统的接口重新联调。"
    )
    assert report.hits == []

    safe_zone = scanner.scan_text("施工方先划出安全区域，再安排夜间作业。")
    assert "安全区" not in {hit.term for hit in safe_zone.hits}

    assert "安全区" in {
        hit.term
        for hit in scanner.scan_text(
            "玩家退回安全区补血，随后又离开安全区。"
        ).hits
    }


def test_weak_copy_mechanic_terms_require_two_occurrences(
    pack, scanner: CompiledScanner
) -> None:
    """``掉落``/``安全区``/``段位`` are weak signals borrowed by everyday prose."""

    occurrences = {entry.term: entry.min_occurrences for entry in pack.entries}
    assert occurrences["掉落"] == 2
    assert occurrences["安全区"] == 2
    assert occurrences["段位"] == 2

    single = scanner.scan_text(
        "花盆从阳台掉落，他在公司的段位不低，工地围出了安全区。"
    )
    fired = {hit.term for hit in single.hits}
    assert "掉落" not in fired
    assert "安全区" not in fired
    assert "段位" not in fired

    repeated = scanner.scan_text(
        "首领掉落了一把长剑，小怪掉落金币；对方段位更高，段位差摆在那里；"
        "这片地图设了安全区，安全区内不得开红。"
    )
    assert {"掉落", "安全区", "段位"} <= {hit.term for hit in repeated.hits}


def test_no_overlap_with_existing_lexicons(pack) -> None:
    own_terms = {entry.term for entry in pack.entries}
    for name, path in OTHER_LEXICON_PATHS.items():
        assert own_terms.isdisjoint(_load_terms(path)), name


def test_positive_detection(scanner: CompiledScanner) -> None:
    text = (
        "Buff和Debuff交替，DPS拉满，EXP暴涨，"
        "最终推倒Boss，NPC在一旁提示。"
    )
    report = scanner.scan_text(text)

    assert report.script_hits == []
    assert {hit.term for hit in report.hits} == {
        "Buff",
        "Debuff",
        "DPS",
        "EXP",
        "Boss",
        "NPC",
    }
    for hit in report.hits:
        assert hit.channel == "hard_ban"
        assert hit.category in ALLOWED_CATEGORIES
        assert hit.note


def test_ascii_letter_boundary(scanner: CompiledScanner) -> None:
    # ``HP100`` must still match ``HP``: digits are not letter boundaries.
    assert [hit.term for hit in scanner.scan_text("HP100").hits] == ["HP"]
    # ``PHP`` must not match ``HP`` because of the adjacent ASCII letter.
    assert scanner.scan_text("PHP").hits == []

    for text in ("buffer", "export", "bosses"):
        assert scanner.scan_text(text).hits == []


def test_mp_media_exemptions(scanner: CompiledScanner) -> None:
    assert [hit.term for hit in scanner.scan_text("MP不足").hits] == ["MP"]

    media = scanner.scan_text("听着MP3和MP4播放器")
    assert [hit.term for hit in media.hits] == []
    assert "MP" not in {hit.term for hit in media.hits}


def test_hant_folding_catches_traditional_spans(
    hant_scanner: CompiledScanner,
) -> None:
    cases = {
        "系統": ("系统", "系統"),
        "遊戲追蹤": ("游戏追踪", "遊戲追蹤"),
        "屬性面板": ("属性面板", "屬性面板"),
    }
    for text, (term, matched_text) in cases.items():
        report = hant_scanner.scan_text(text)
        assert report.script_hits == []
        hits = [hit for hit in report.hits if hit.term == term]
        assert len(hits) == 1, text
        assert hits[0].matched_text == matched_text
        assert hits[0].start == 0
        assert hits[0].end == len(text)


@pytest.mark.parametrize(
    "text",
    [
        # Wuxia.
        "他提剑掠过竹林，掌风震落一地竹叶，远处客栈灯火摇曳，"
        "江湖中人围坐饮酒，谈笑间尽是快意恩仇。",
        # Xianxia.
        "少年盘膝坐于灵台之上，运转心法引动天地灵气，"
        "丹田内金丹缓缓旋转，周遭云雾翻涌如潮。",
        # Historical.
        "御史奉旨巡查州县，沿途驿站换马，夜里在衙署批阅公文，"
        "案头烛火明灭。",
        # Plain everyday routine.
        "周末他回到出租屋，打开外卖软件点了份牛肉面，"
        "顺手把洗好的衣服晾在阳台；楼下的便利店二十四小时营业，"
        "街角咖啡馆放着轻音乐。",
        # Modern technical text with the mandated exemptions.
        "他先启动了操作系统，又讲了半天生态系统，"
        "还翻出老照片里的MP3和MP4，顺便调试了一段PHP代码。",
        "医院的神经系统和免疫系统都很重要，空调系统和供水系统也要定期检修。",
    ],
)
def test_zero_false_positives_on_non_gamelit_text(
    scanner: CompiledScanner, text: str
) -> None:
    report = scanner.scan_text(text)
    assert report.hits == []
    assert report.warnings == []
