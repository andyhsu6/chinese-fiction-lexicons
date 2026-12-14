"""Validation tests for the curated historical domain lexicon.

The lexicon ships as real repo data under ``lexicons/historical.json``; these
tests load it through the production loader and exercise the compiled scanner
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
LEXICON_PATH = REPO_ROOT / "lexicons" / "historical.json"

OTHER_LEXICON_PATHS = {
    "wuxia": REPO_ROOT / "lexicons" / "wuxia.json",
    "xianxia": REPO_ROOT / "lexicons" / "xianxia.json",
    "xuanhuan": REPO_ROOT / "lexicons" / "xuanhuan.json",
    "urban_modern": REPO_ROOT / "lexicons" / "urban_modern.json",
}

ALLOWED_CATEGORIES = {
    "官制朝堂",
    "礼法称谓",
    "古代器物",
    "货币历法",
    "军制刑律",
    "科举文教",
}

# Every core term the Task 8 spec requires, using the de-risked substitutes
# (``大司马`` for bare ``司马``, ``大太监`` for bare ``公公``).
REQUIRED_TERMS = {
    # 官制朝堂
    "尚书省",
    "中书省",
    "门下省",
    "御史台",
    "翰林院",
    "锦衣卫",
    "东厂",
    "枢密院",
    "军机处",
    "内阁大学士",
    "六部尚书",
    "大理寺",
    "太常寺",
    "鸿胪寺",
    "刺史",
    "知府",
    "县令",
    "巡抚",
    "总督",
    "节度使",
    "钦差大臣",
    "太守",
    "郡守",
    "京兆尹",
    "丞相",
    "宰相",
    "御史大夫",
    "侍郎",
    "大司马",
    # 礼法称谓
    "微臣",
    "奴婢",
    "臣妾",
    "下官",
    "卑职",
    "本官",
    "本宫",
    "哀家",
    "孤王",
    "寡人",
    "圣旨",
    "诏书",
    "懿旨",
    "册封",
    "赐婚",
    "封禅",
    "祭天",
    "朝贺",
    "叩首",
    "行礼如仪",
    "三拜九叩",
    "贵妃",
    "皇贵妃",
    "太子妃",
    "郡主",
    "驸马",
    "世子",
    "大太监",
    "宦官",
    # 古代器物
    "驿站",
    "八百里加急",
    "铜钱",
    "银票",
    "纹银",
    "碎银",
    "官银",
    "交子",
    "钱庄",
    "当铺",
    "更漏",
    "日晷",
    "沙漏",
    "宣纸",
    "徽墨",
    "端砚",
    "竹简",
    "帛书",
    "玉玺",
    "虎符",
    "兵符",
    "圣旨匣",
    "轿子",
    "八抬大轿",
    "马车",
    "酒肆",
    "茶楼",
    "客栈",
    "青楼",
    "画舫",
    "烽火台",
    "城楼",
    "辕门",
    "帅帐",
    "令箭",
    "尚方宝剑",
    "免死金牌",
    "斩立决",
    "流放宁古塔",
    "凌迟",
    "发配边疆",
    # 科举文教与历法
    "殿试",
    "会试",
    "乡试",
    "状元",
    "榜眼",
    "探花",
    "举人",
    "秀才",
    "国子监",
    "书院",
    "科举",
    "八股文",
    "时辰",
    "子时",
    "寅时",
    "午时",
    "亥时",
    "一炷香",
    "半柱香",
    # 2026-12 扩充：取自《清史稿》职官/刑法/选举志、《宋史》职官志、
    # 《新唐书》百官志、《汉书》百官公卿表，逐条语料佐证后收录。
    "都察院",
    "布政使",
    "按察使",
    "军机大臣",
    "昭仪",
    "婕妤",
    "亲王",
    "贝勒",
    "顶戴",
    "朝珠",
    "宝钞",
    "漕运",
    "八旗",
    "提督",
    "廷尉",
    "三法司",
    "贡院",
    "进士",
    "祭酒",
}


def _build_scanner(script_mode: str = "off") -> CompiledScanner:
    registry = LexiconRegistry.from_dirs(REPO_ROOT)
    plan = resolve_rules(
        registry,
        extra_ban_refs=[
            {"lexicon_key": "lexicon:historical", "mode": "hard_ban"}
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
    assert pack.lexicon_key == "lexicon:historical"
    assert pack.version == "1.1.2"
    assert pack.name == "历史古风词库"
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
    # Only a quality floor is asserted; the curated pack keeps growing and the
    # exact count is not part of the contract.
    assert len(entries) >= 200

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
    for name, path in OTHER_LEXICON_PATHS.items():
        assert own_terms.isdisjoint(_load_terms(path)), name


def test_positive_detection(scanner: CompiledScanner) -> None:
    text = (
        "微臣奉圣旨前往御史台复命，沿途驿站以银票结算，"
        "待子时更漏将尽方回翰林院。"
    )
    report = scanner.scan_text(text)

    assert report.script_hits == []
    assert {hit.term for hit in report.hits} == {
        "微臣",
        "圣旨",
        "御史台",
        "驿站",
        "银票",
        "子时",
        "更漏",
        "翰林院",
    }
    for hit in report.hits:
        assert hit.channel == "hard_ban"
        assert hit.category in ALLOWED_CATEGORIES
        assert hit.note


@pytest.mark.parametrize(
    "text",
    [
        # Ordinary urban modern life, including the modern senses of 公公,
        # 司马 (surname) and 大人 (adult), which must not trigger.
        "周末他回到出租屋，打开外卖软件点了份牛肉面，顺手把洗好的衣服晾在阳台。"
        "楼下的便利店二十四小时营业，街角的咖啡馆放着轻音乐。"
        "公公在客厅逗孙子玩，邻居司马先生过来串门，大人小孩都笑作一团。",
        # Sci-fi setting.
        "舰长盯着全息星图，曲率引擎低鸣，机械臂将补给舱推入气闸。"
        "舰队穿过虫洞，主控电脑计算跃迁坐标。",
        # Plain everyday routine.
        "他早上挤地铁上班，中午在食堂吃了碗面，下午开了两个会，"
        "晚上回家辅导孩子写作业。",
        # Modern furniture and idiom senses of 太师/八旗, covered by pack-level
        # exemptions.
        "爷爷躺在堂屋的太师椅上摇着蒲扇，说当年厂里分房的事。"
        "别摆你那八旗子弟的谱，都什么年代了，谁还吃这一套。",
    ],
)
def test_zero_false_positives_on_non_historical_text(
    scanner: CompiledScanner, text: str
) -> None:
    report = scanner.scan_text(text)
    assert report.hits == []
    assert report.warnings == []


def test_configured_exemption_suppresses_modern_usage(
    scanner: CompiledScanner,
) -> None:
    # ``驿站`` is exempted inside the modern courier-station phrase.
    courier = scanner.scan_text("他到楼下的快递驿站取了个包裹。")
    assert courier.hits == []

    # ``状元`` is exempted inside the modern exam idiom.
    exam = scanner.scan_text("县里出了个高考状元，街坊都说行行出状元。")
    assert "状元" not in {hit.term for hit in exam.hits}

    # The same terms still fire outside their exemption spans.
    historical = scanner.scan_text("沿途驿站换马，他高中状元后衣锦还乡。")
    fired = {hit.term for hit in historical.hits}
    assert {"驿站", "状元"} <= fired


def test_modern_collocation_exemptions_mache_and_shalou(
    scanner: CompiledScanner,
) -> None:
    # ``马车`` is exempted inside the economic ``三驾马车`` metaphor, and
    # ``沙漏`` inside the modern UI loading-icon sense.
    assert scanner.scan_text("消费、投资和出口是拉动经济的三驾马车。").hits == []
    assert (
        scanner.scan_text("网页加载时屏幕上转着一个沙漏图标，旁边显示沙漏计时。").hits
        == []
    )

    # Genuine historical usage still fires outside those exemption spans.
    fired = {
        hit.term
        for hit in scanner.scan_text(
            "官道上驶来一辆马车，案头的沙漏已经见底，"
            "他翻过沙漏重新计时。"
        ).hits
    }
    assert {"马车", "沙漏"} <= fired


def test_shalou_requires_two_occurrences(pack, scanner: CompiledScanner) -> None:
    """``沙漏`` is a weak signal: a single modern mention must stay clean."""

    occurrences = {entry.term: entry.min_occurrences for entry in pack.entries}
    assert occurrences["沙漏"] == 2

    single = scanner.scan_text("书桌角落摆着一个沙漏，窗外车流不息。")
    assert "沙漏" not in {hit.term for hit in single.hits}

    repeated = scanner.scan_text("案头沙漏将尽，他翻转沙漏，又添了一炷香。")
    assert "沙漏" in {hit.term for hit in repeated.hits}


def test_three_char_historical_compounds_not_swallowed_by_boundary_dict(
    scanner: CompiledScanner,
) -> None:
    text = "左丞相与右丞相议事，总督府、都督府各派武进士前来护卫。"
    fired = {hit.term for hit in scanner.scan_text(text).hits}
    assert {"左丞相", "右丞相", "总督府", "都督府", "武进士"} <= fired
