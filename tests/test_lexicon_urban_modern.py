"""Validation tests for the curated urban-modern domain lexicon.

The lexicon ships as real repo data under ``lexicons/urban_modern.json``; these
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
LEXICON_PATH = REPO_ROOT / "lexicons" / "urban_modern.json"
WUXIA_PATH = REPO_ROOT / "lexicons" / "wuxia.json"
XIANXIA_PATH = REPO_ROOT / "lexicons" / "xianxia.json"
XUANHUAN_PATH = REPO_ROOT / "lexicons" / "xuanhuan.json"

ALLOWED_CATEGORIES = {
    "电子通讯",
    "职场金融",
    "现代交通",
    "生活器具",
    "现代医疗教育",
    "现代娱乐媒介",
    "城市居住",
}

REQUIRED_TERMS = {
    "KPI",
    "PPT",
    "5G",
    "996",
    "WiFi",
    "APP",
    "CEO",
    "GPS",
    "SUV",
    "CPU",
    "手机",
    "微信",
    "二维码",
    "短信",
    "朋友圈",
    "直播间",
    "热搜",
    "充电宝",
    "蓝牙耳机",
    "笔记本电脑",
    "平板电脑",
    "路由器",
    "服务器",
    "防火墙",
    "股市",
    "股票",
    "董事会",
    "上市公司",
    "股权",
    "风险投资",
    "写字楼",
    "打卡",
    "加班",
    "年终奖",
    "绩效考核",
    "劳动合同",
    "高铁",
    "地铁",
    "红绿灯",
    "斑马线",
    "高速公路",
    "立交桥",
    "网约车",
    "出租车",
    "私家车",
    "新能源车",
    "电梯",
    "自动扶梯",
    "空调",
    "冰箱",
    "洗衣机",
    "微波炉",
    "电磁炉",
    "手表",
    "电视台",
    "电影院",
    "演唱会",
    "咖啡馆",
    "便利店",
    "外卖",
    "快递",
    "超市",
    "商场",
    "信用卡",
    "银行卡",
    "扫码支付",
    "身份证",
    "护照",
    "驾照",
    "监控摄像头",
    "指纹锁",
    "防盗门",
    "CT机",
    "心电图",
    "输液瓶",
    "听诊器",
    "手术室",
    "高考",
    "大学宿舍",
    "塑料袋",
    "保温杯",
    "打火机",
    "手电筒",
    "圆珠笔",
    "签字笔",
    "支付宝",
    "抖音",
    "直播带货",
    "打工人",
    "融资",
    "共享单车",
    "三甲医院",
    "学区房",
    "剧本杀",
    "打印机",
    "复印机",
    "投影仪",
}


def _build_scanner(script_mode: str) -> CompiledScanner:
    registry = LexiconRegistry.from_dirs(REPO_ROOT)
    plan = resolve_rules(
        registry,
        extra_ban_refs=[
            {"lexicon_key": "lexicon:urban_modern", "mode": "hard_ban"}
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
    assert pack.lexicon_key == "lexicon:urban_modern"
    assert pack.version == "1.1.1"
    assert pack.name == "都市现代词库"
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
    assert 200 <= len(entries) <= 240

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
    assert own_terms.isdisjoint(_load_terms(WUXIA_PATH))
    assert own_terms.isdisjoint(_load_terms(XIANXIA_PATH))
    assert own_terms.isdisjoint(_load_terms(XUANHUAN_PATH))


def test_positive_detection(scanner: CompiledScanner) -> None:
    text = (
        "他早上用手机扫码支付，转了几条微信，抬头看见高铁从红绿灯旁驶过，"
        "进了电梯开了空调，还盯着手表看电视台的新闻。"
    )
    report = scanner.scan_text(text)

    assert report.script_hits == []
    assert {hit.term for hit in report.hits} == {
        "手机",
        "扫码支付",
        "微信",
        "高铁",
        "红绿灯",
        "电梯",
        "空调",
        "手表",
        "电视台",
    }
    for hit in report.hits:
        assert hit.channel == "hard_ban"
        assert hit.category in ALLOWED_CATEGORIES
        assert hit.note


@pytest.mark.parametrize(
    "text, expected_term, expected_matched_text",
    [
        ("ＫＰＩ", "KPI", "ＫＰＩ"),
        ("5G网络", "5G", "5G"),
        ("996工作制", "996", "996"),
        ("连上WiFi", "WiFi", "WiFi"),
        ("掏出手机", "手机", "手机"),
        ("乘坐高铁", "高铁", "高铁"),
        ("抬起手表", "手表", "手表"),
        ("打开电视台", "电视台", "电视台"),
    ],
)
def test_ascii_and_core_positive_detection(
    scanner: CompiledScanner,
    text: str,
    expected_term: str,
    expected_matched_text: str,
) -> None:
    report = scanner.scan_text(text)
    matched = {hit.term: hit.matched_text for hit in report.hits}
    assert expected_term in matched
    assert matched[expected_term] == expected_matched_text


@pytest.mark.parametrize(
    "text, forbidden_terms",
    [
        ("25G", {"5G"}),
        ("15GB", {"5G"}),
        ("1996", {"996"}),
        ("APPT", {"PPT", "APP"}),
        ("SKIPPING", {"KPI"}),
    ],
)
def test_ascii_boundary_precision(
    scanner: CompiledScanner,
    text: str,
    forbidden_terms: set[str],
) -> None:
    report = scanner.scan_text(text)
    assert forbidden_terms.isdisjoint({hit.term for hit in report.hits})


def test_zh_hant_scan_matches_traditional_spans() -> None:
    text = "他抬手看手錶，又留意電視臺的新聞。"
    scanner = _build_scanner("zh-Hant")
    report = scanner.scan_text(text)

    matched = {hit.term: hit for hit in report.hits}
    assert "手表" in matched
    assert "电视台" in matched

    hand = matched["手表"]
    assert hand.matched_text == "手錶"
    assert (hand.start, hand.end) == (
        text.index("手錶"),
        text.index("手錶") + len("手錶"),
    )

    tv = matched["电视台"]
    assert tv.matched_text == "電視臺"
    assert (tv.start, tv.end) == (
        text.index("電視臺"),
        text.index("電視臺") + len("電視臺"),
    )


@pytest.mark.parametrize(
    "text",
    [
        # Ordinary historical setting.
        "长安城的市集上，商贩挑着担子叫卖，胡商牵着骆驼穿过朱雀大街。"
        "衙门里的书吏正在誊抄户籍，城外的农户忙着收割粟米。",
        # Wuxia-flavoured text must not trigger the urban lexicon.
        "他运起内力，施展轻功跃上屋檐，反手掷出飞镖，点倒两名江湖汉子。",
        # Xianxia-flavoured text must not trigger the urban lexicon.
        "他盘膝而坐，吸收天地灵气，祭出飞剑斩向妖兽，心中默念清心咒。",
        # Classical battlefield prose.
        "将军披甲执戟，率领铁骑冲阵，帐中军师正翻阅竹简兵书。",
    ],
)
def test_zero_false_positives_on_non_urban_text(
    scanner: CompiledScanner, text: str
) -> None:
    report = scanner.scan_text(text)
    assert report.hits == []
    assert report.warnings == []


def test_new_markers_positive_detection(scanner: CompiledScanner) -> None:
    text = (
        "他用支付宝下单，刷着抖音，又在微信群里约人看直播带货；"
        "公司的融资和裁员传得沸沸扬扬，打工人只关心年终奖。"
        "周末他骑共享单车去三甲医院体检，顺路看了眼学区房。"
    )
    report = scanner.scan_text(text)

    matched = {hit.term for hit in report.hits}
    expected = {
        "支付宝",
        "抖音",
        "微信群",
        "直播带货",
        "融资",
        "裁员",
        "打工人",
        "共享单车",
        "三甲医院",
        "学区房",
    }
    assert expected <= matched
    for hit in report.hits:
        if hit.term in expected:
            assert hit.channel == "hard_ban"
            assert hit.category in ALLOWED_CATEGORIES
            assert hit.note


@pytest.mark.parametrize(
    "text, expected_terms",
    [
        (
            "那穿越来的公子掏出手机扫码，又点开支付宝看直播带货，满座宾客面面相觑。",
            {"手机", "支付宝", "直播带货"},
        ),
        (
            "营中军师竟拿出无人机侦察，营帐里还挂着健康码，将军看得目瞪口呆。",
            {"无人机", "健康码"},
        ),
    ],
)
def test_modern_markers_hard_ban_in_ancient_setting(
    scanner: CompiledScanner, text: str, expected_terms: set[str]
) -> None:
    report = scanner.scan_text(text)
    matched = {hit.term for hit in report.hits}
    assert expected_terms <= matched
    assert all(
        hit.channel == "hard_ban" for hit in report.hits if hit.term in expected_terms
    )


@pytest.mark.parametrize(
    "text",
    [
        "厩中骡马跳槽嘶鸣，闹了一夜，马夫提灯去瞧。",
        "众将卸甲方才得歇，帐外又传来急报。",
        "马车位于坡下，车夫正倚着车辕打盹。",
        "部落围猎头人，猎罢分肉而食。",
        "田宅估值几何，须请中人作保。",
        "县学每岁秋招贤士，寒门子弟纷纷赴考。",
        "他变卖田产物业费用度日，终至一贫如洗。",
        "轻骑连夜追番兵，至天明方返。",
        "潮水涨停，舟不得发，众人只好在渡口等候。",
        "县衙发票签差，拘提人犯到案。",
        "一行人赶往牛市，买两匹牛做脚力。",
        "农家副业，采桑饲蚕而已。",
        "地契上业主姓名画押俱全。",
        "盐务票房书吏核算票引。",
        "城外小区烟火稠密，鸡犬相闻。",
        "公文限行十日必达。",
        "他以房产按揭，约期偿还。",
        "他使一招追星赶月，长剑直取咽喉。",
        "连夜延医保胎，母子平安。",
        "官军连夜追剧寇，直至山下。",
        "儒者主播文教，泽被乡里。",
        "乡民结团建堡，以御流寇。",
        "乡绅捐财报效军需，以报效朝廷。",
        "店家鞭打车马，先行为他探路。",
        "他身子躺平在草堆上，动弹不得。",
        "官道堵车骑不得进。",
        "他每旬必周报于上官。",
    ],
)
def test_classical_boundary_probes_have_no_hits(
    scanner: CompiledScanner, text: str
) -> None:
    report = scanner.scan_text(text)
    assert report.hits == []
    assert report.warnings == []


def test_classical_cross_boundary_and_dakazi_exemptions(
    scanner: CompiledScanner,
) -> None:
    # ``手机`` is suppressed by Chinese word-boundary disambiguation inside
    # ``下手机会``; ``打卡`` is exempted inside the classical ``打卡子``.
    assert scanner.scan_text("他伸手接住，下手机会稍纵即逝。").hits == []
    assert scanner.scan_text("官兵在关口打卡子查验路引。").hits == []

    # Genuine urban usage still fires.
    fired = {
        hit.term for hit in scanner.scan_text("他掏出手机刷了打卡记录。").hits
    }
    assert {"手机", "打卡"} <= fired


def test_three_char_anachronism_compounds_not_swallowed_by_boundary_dict(
    scanner: CompiledScanner,
) -> None:
    text = (
        "他给师弟打电话，走出地铁站直奔飞机场；"
        "屋里摆着电冰箱、空调器和电话机，电话铃响个不停，"
        "他刚从门诊部和基金会回来。"
    )
    fired = {hit.term for hit in scanner.scan_text(text).hits}
    assert {
        "打电话",
        "地铁站",
        "飞机场",
        "电冰箱",
        "空调器",
        "电话机",
        "电话铃",
        "门诊部",
        "基金会",
    } <= fired
