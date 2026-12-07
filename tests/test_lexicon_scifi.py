"""Validation tests for the curated sci-fi domain lexicon.

The lexicon ships as real repo data under ``lexicons/scifi.json``; these tests
load it through the production loader and exercise the compiled scanner
against it.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from cfl.ac_automaton import normalize_text_1to1
from cfl.resolver import LexiconRegistry, load_lexicon_file, resolve_rules
from cfl.scanner import CompiledScanner

REPO_ROOT = Path(__file__).resolve().parents[1]
LEXICON_PATH = REPO_ROOT / "lexicons" / "scifi.json"

OTHER_LEXICON_PATHS = {
    "wuxia": REPO_ROOT / "lexicons" / "wuxia.json",
    "xianxia": REPO_ROOT / "lexicons" / "xianxia.json",
    "xuanhuan": REPO_ROOT / "lexicons" / "xuanhuan.json",
    "urban_modern": REPO_ROOT / "lexicons" / "urban_modern.json",
    "historical": REPO_ROOT / "lexicons" / "historical.json",
}

ALLOWED_CATEGORIES = {
    "星际航行",
    "人工智能与赛博",
    "高能武器与机甲",
    "生物科技",
    "物理与宇宙",
    "太空设施",
}

# Every core term the Task 9 spec requires (``培养基`` is de-risked to
# ``生物培养舱``).
REQUIRED_TERMS = {
    # 星际航行
    "跃迁引擎",
    "曲率驱动",
    "曲率引擎",
    "超空间跃迁",
    "虫洞",
    "星舰",
    "星际战舰",
    "恒星际",
    "光速航行",
    "超光速",
    "亚光速",
    "引力弹弓",
    "空间折叠",
    "星门",
    "空间站",
    "轨道电梯",
    "戴森球",
    "太空殖民地",
    "生态穹顶",
    "休眠舱",
    "冬眠舱",
    "气闸舱",
    "推进器",
    "反重力",
    "人工重力",
    "星图",
    "跃迁坐标",
    # 人工智能与赛博
    "人工智能",
    "AI",
    "智脑",
    "主控智脑",
    "量子计算机",
    "义体",
    "赛博义体",
    "脑机接口",
    "神经接驳",
    "意识上传",
    "数字生命",
    "仿生人",
    "人形机器人",
    "全息投影",
    "全息屏幕",
    "虚拟现实",
    "增强现实",
    "机械外骨骼",
    "芯片植入",
    "义眼",
    "黑客入侵",
    "算力集群",
    # 高能武器与机甲 / 物理与宇宙
    "反物质",
    "反物质炮",
    "激光炮",
    "脉冲步枪",
    "粒子束",
    "等离子炮",
    "电磁轨道炮",
    "能量护盾",
    "偏导护盾",
    "引力波武器",
    "歼星舰",
    "机甲",
    "动力装甲",
    "量子通信",
    "超时空通信",
    "引力透镜",
    "暗物质",
    "暗能量",
    "奇点",
    "事件视界",
    "高维空间",
    "维度折叠",
    "时间膨胀",
    "平行宇宙",
    "熵增",
    # 生物科技
    "纳米机器人",
    "纳米修复",
    "克隆舱",
    "克隆人",
    "基因编辑",
    "基因改造",
    "基因药剂",
    "生物芯片",
    "低温冷冻",
    "生物培养舱",
    "合成人",
    "端粒酶",
    "突变体",
    # 2026-12 扩充（设定词，非真实科学术语）
    "曲率航行",
    "星际航道",
    "戴森云",
    "冷冻休眠",
    "神经直连",
    "意识备份",
    "维度裂隙",

}


def _build_scanner(script_mode: str = "off") -> CompiledScanner:
    registry = LexiconRegistry.from_dirs(REPO_ROOT)
    plan = resolve_rules(
        registry,
        extra_ban_refs=[
            {"lexicon_key": "lexicon:scifi", "mode": "hard_ban"}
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


def test_loads_with_expected_metadata(pack) -> None:
    assert pack.schema_version == "1.0"
    assert pack.lexicon_type == "domain"
    assert pack.lexicon_key == "lexicon:scifi"
    assert pack.version == "1.1.1"
    assert pack.name == "科幻词库"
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
    assert len(entries) >= 165

    normalized: list[str] = []
    for entry in entries:
        assert entry.term
        assert entry.term == entry.term.strip()
        assert entry.match_mode == "literal"
        assert entry.category in ALLOWED_CATEGORIES
        assert entry.min_occurrences == 1
        assert entry.note and entry.note.strip()
        assert entry.enabled is True
        normalized.append(normalize_text_1to1(entry.term))

    assert len(normalized) == len(set(normalized))


def test_required_terms_present(pack) -> None:
    terms = {entry.term for entry in pack.entries}
    assert REQUIRED_TERMS <= terms


def test_no_overlap_with_existing_lexicons(pack) -> None:
    own_terms = {entry.term for entry in pack.entries}
    for name, path in OTHER_LEXICON_PATHS.items():
        assert own_terms.isdisjoint(_load_terms(path)), name


def test_positive_detection(scanner: CompiledScanner) -> None:
    text = "星舰启动跃迁引擎穿过虫洞，全息投影显示AI智脑正调控纳米机器人修复义体。"
    report = scanner.scan_text(text)

    assert report.script_hits == []
    assert {hit.term for hit in report.hits} == {
        "星舰",
        "跃迁引擎",
        "虫洞",
        "全息投影",
        "AI",
        "智脑",
        "纳米机器人",
        "义体",
    }
    for hit in report.hits:
        assert hit.channel == "hard_ban"
        assert hit.category in ALLOWED_CATEGORIES
        assert hit.note


def test_ascii_ai_requires_word_boundary(scanner: CompiledScanner) -> None:
    report = scanner.scan_text("AI系统")
    assert {hit.term for hit in report.hits} == {"AI"}

    for text in ("mail", "email", "detail"):
        assert "AI" not in {hit.term for hit in scanner.scan_text(text).hits}
        assert scanner.scan_text(text).hits == []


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
        # Real modern science/tech news prose: real science terms are ordinary
        # vocabulary, so none of the stage-2 setting terms may fire here.
        "科研团队用量子计算研究新材料，芯片制程继续缩小，"
        "集成电路产业链也在调整，半导体设备订单增加。",
        "工厂装了机械手和激光器，用等离子体设备处理表面，"
        "纳米材料与纳米颗粒的应用越来越广。",
        "这颗卫星靠引力场调整轨道，地面用激光雷达监测大气层，"
        "环境监测站同步记录辐射数据。",
        "他学习深度学习，训练模型参数，也在做数字孪生工厂，"
        "机器人学和无人机配送都是热门方向。",
        # Real standard vocabulary that must never be treated as a genre term:
        # 深空探测 is an official programme name, 基因剪刀 the CRISPR nickname,
        # 神经毒素 a health-agency term, 蜂群无人机 a defence-reporting term.
        "航天局召开新闻发布会，公布了新一轮深空探测计划，"
        "同时推进离子推进与太阳帆试验。",
        "这篇报道说，基因剪刀技术再度获奖，科学家用它做定向进化，"
        "人造子宫的伦理问题也引发讨论。",
        "卫健委通报称，这批产品含有强烈神经毒素，"
        "刑侦部门已介入调查。",
        "军事频道介绍了蜂群无人机与战斗机器人，"
        "无人集群作战成为新趋势。",
    ],
)
def test_zero_false_positives_on_non_scifi_text(
    scanner: CompiledScanner, text: str
) -> None:
    report = scanner.scan_text(text)
    assert report.hits == []
    assert report.warnings == []


def test_configured_exemption_suppresses_modern_usage(
    scanner: CompiledScanner,
) -> None:
    # ``奇点`` and ``低温冷冻`` are exempted inside common modern compounds.
    assert scanner.scan_text("他报考了奇点大学，又去奇点汽车面试。").hits == []
    assert scanner.scan_text("超市里的低温冷冻食品需要冷链运输。").hits == []

    # The same terms still fire outside their exemption spans.
    fired = {
        hit.term
        for hit in scanner.scan_text(
            "时空在奇点附近扭曲，低温冷冻让细胞进入休眠。"
        ).hits
    }
    assert {"奇点", "低温冷冻"} <= fired


def test_modern_collocation_exemption_aircraft_carrier(
    scanner: CompiledScanner,
) -> None:
    # ``母舰`` inside the real-world ``航空母舰`` compound must not trigger.
    assert scanner.scan_text("海军航空母舰编队出海演训。").hits == []

    # The standalone sci-fi sense still fires.
    fired = {hit.term for hit in scanner.scan_text("外星母舰降临近地轨道。").hits}
    assert {"母舰"} <= fired
