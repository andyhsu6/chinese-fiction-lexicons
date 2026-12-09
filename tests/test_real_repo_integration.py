"""End-to-end integration tests against the real repository data.

Unlike ``test_resolver_and_scanner.py`` (which builds synthetic fixtures under
``tmp_path``), this module loads the shipped ``lexicons/`` and ``rules/``
directories through :meth:`LexiconRegistry.from_dirs` and verifies the full
load -> resolve -> compile -> scan pipeline.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from cfl.models import BanRef
from cfl.resolver import LexiconRegistry, resolve_rules
from cfl.scanner import CompiledScanner
from cfl.script_purity import load_script_purity_maps

REPO_ROOT = Path(__file__).resolve().parents[1]

PRESET_RULE_KEYS = {
    "rule:wuxia",
    "rule:urban",
    "rule:historical",
    "rule:xianxia",
    "rule:scifi",
    "rule:tcm",
}

DOMAIN_LEXICON_KEYS = {
    "lexicon:wuxia",
    "lexicon:xianxia",
    "lexicon:xuanhuan",
    "lexicon:urban_modern",
    "lexicon:historical",
    "lexicon:scifi",
    "lexicon:gamelit",
    "lexicon:tcm",
}

EXPECTED_BAN_MODES = {
    "rule:wuxia": {
        "lexicon:xianxia": "hard_ban",
        "lexicon:xuanhuan": "hard_ban",
        "lexicon:urban_modern": "hard_ban",
        "lexicon:scifi": "hard_ban",
        "lexicon:gamelit": "hard_ban",
    },
    "rule:urban": {
        "lexicon:wuxia": "hard_ban",
        "lexicon:xianxia": "hard_ban",
        "lexicon:xuanhuan": "hard_ban",
        "lexicon:scifi": "hard_ban",
        "lexicon:gamelit": "warning_only",
        "lexicon:historical": "warning_only",
    },
    "rule:historical": {
        "lexicon:urban_modern": "hard_ban",
        "lexicon:scifi": "hard_ban",
        "lexicon:xianxia": "hard_ban",
        "lexicon:xuanhuan": "hard_ban",
        "lexicon:gamelit": "hard_ban",
        "lexicon:wuxia": "warning_only",
    },
    "rule:xianxia": {
        "lexicon:urban_modern": "hard_ban",
        "lexicon:scifi": "hard_ban",
        "lexicon:xuanhuan": "hard_ban",
        "lexicon:gamelit": "hard_ban",
    },
    "rule:scifi": {
        "lexicon:xianxia": "hard_ban",
        "lexicon:xuanhuan": "hard_ban",
        "lexicon:wuxia": "hard_ban",
        "lexicon:historical": "hard_ban",
        "lexicon:gamelit": "warning_only",
    },
    "rule:tcm": {
        "lexicon:xianxia": "hard_ban",
        "lexicon:xuanhuan": "hard_ban",
        "lexicon:scifi": "hard_ban",
        "lexicon:gamelit": "hard_ban",
        "lexicon:wuxia": "warning_only",
    },
}

EXPECTED_ALLOW_REFS = {
    "rule:wuxia": {"lexicon:wuxia", "lexicon:historical"},
    "rule:urban": {"lexicon:urban_modern"},
    "rule:historical": {"lexicon:historical"},
    "rule:xianxia": {"lexicon:xianxia", "lexicon:wuxia", "lexicon:historical"},
    "rule:scifi": {"lexicon:scifi", "lexicon:urban_modern"},
    "rule:tcm": {"lexicon:tcm", "lexicon:historical", "lexicon:urban_modern"},
}


@pytest.fixture(scope="module")
def registry() -> LexiconRegistry:
    return LexiconRegistry.from_dirs(REPO_ROOT)


@pytest.fixture(scope="module")
def script_maps():
    return load_script_purity_maps()


def _compile(
    registry: LexiconRegistry,
    script_maps,
    genre: str,
    *,
    script_mode: str = "zh-Hans",
    **resolve_kwargs,
):
    plan = resolve_rules(registry, genre=genre, **resolve_kwargs)
    scanner = CompiledScanner.from_plan(
        plan, script_mode=script_mode, script_maps=script_maps
    )
    return plan, scanner


# ---------------------------------------------------------------------------
# Discovery and reference integrity
# ---------------------------------------------------------------------------


def test_real_repo_discovers_all_presets_and_references(
    registry: LexiconRegistry,
) -> None:
    assert set(registry.rules) == PRESET_RULE_KEYS
    assert set(registry.lexicons) == DOMAIN_LEXICON_KEYS | {
        "lexicon:style_warnings"
    }
    assert (
        registry.lexicons["lexicon:style_warnings"].lexicon_type == "warning"
    )
    for key in DOMAIN_LEXICON_KEYS:
        assert registry.lexicons[key].lexicon_type == "domain"

    for rule_key, rule in registry.rules.items():
        assert rule.schema_version == "1.0"
        assert rule.version == "1.1.0"
        assert rule.match_genres
        assert rule.rule_key == rule_key

        actual_ban_modes = {
            ref.lexicon_key: ref.mode for ref in rule.ban_refs
        }
        assert actual_ban_modes == EXPECTED_BAN_MODES[rule_key]
        for lexicon_key, mode in actual_ban_modes.items():
            pack = registry.lexicons[lexicon_key]
            assert pack.lexicon_type == "domain"
            assert mode in {"hard_ban", "warning_only"}

        assert set(rule.allow_refs) == EXPECTED_ALLOW_REFS[rule_key]
        for lexicon_key in rule.allow_refs:
            assert registry.lexicons[lexicon_key].lexicon_type == "domain"

        for pattern in rule.scale_patterns:
            re.compile(pattern.term)
            assert pattern.term

        for entry in rule.extra_terms:
            assert entry.term


# ---------------------------------------------------------------------------
# Single-genre cross-genre scanning
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    (
        "genre",
        "text",
        "expected_rule",
        "expected_hard_terms",
        "absent_from_hits",
        "expected_warning_terms",
    ),
    [
        (
            "武侠",
            "他灵气涌动，掏出手机，看到系统，望向星舰。",
            "rule:wuxia",
            {"灵气", "手机", "系统", "星舰"},
            set(),
            set(),
        ),
        (
            "都市",
            "他灵气涌动，驾驶星舰，掏出手机。",
            "rule:urban",
            {"灵气", "星舰"},
            {"手机"},
            set(),
        ),
        (
            "历史",
            "他掏出手机，感知灵气，运转内力。",
            "rule:historical",
            {"手机", "灵气"},
            set(),
            {"内力"},
        ),
        (
            "修仙",
            "他掏出手机，驾驶星舰，修炼灵气与内力。",
            "rule:xianxia",
            {"手机", "星舰"},
            {"灵气", "内力"},
            set(),
        ),
        (
            "科幻",
            "星舰上的灵气与内力交织，他掏出手机。",
            "rule:scifi",
            {"灵气", "内力"},
            {"星舰", "手机"},
            set(),
        ),
    ],
)
def test_single_genre_cross_genre_hits(
    registry: LexiconRegistry,
    script_maps,
    genre: str,
    text: str,
    expected_rule: str,
    expected_hard_terms: set[str],
    absent_from_hits: set[str],
    expected_warning_terms: set[str],
) -> None:
    plan, scanner = _compile(registry, script_maps, genre)
    assert plan.applied_rules == (expected_rule,)

    report = scanner.scan_text(text)
    hit_terms = {hit.term for hit in report.hits}
    assert expected_hard_terms <= hit_terms
    assert not (absent_from_hits & hit_terms)
    assert all(hit.channel == "hard_ban" for hit in report.hits)

    warning_terms = {hit.term for hit in report.warnings}
    assert expected_warning_terms <= warning_terms


def test_wuxia_idiom_exemption(registry: LexiconRegistry, script_maps) -> None:
    _, scanner = _compile(registry, script_maps, "武侠")
    report = scanner.scan_text("他笑道：八仙过海各显神通。众人都懂。")

    assert report.hits == []
    assert all("神通" not in hit.matched_text for hit in report.hits)


def test_wuxia_scale_pattern_triggers(
    registry: LexiconRegistry, script_maps
) -> None:
    _, scanner = _compile(registry, script_maps, "武侠")
    report = scanner.scan_text("他一剑开山，震碎百丈巨石。")

    matches = [
        hit
        for hit in report.hits
        if hit.matched_text == "一剑开山"
        and hit.match_mode == "regex"
        and hit.category == "武侠战力尺度膨胀"
        and "rule:wuxia" in hit.sources
    ]
    assert len(matches) == 1


def test_style_warnings_use_warning_channel(
    registry: LexiconRegistry, script_maps
) -> None:
    _, scanner = _compile(registry, script_maps, "武侠")
    report = scanner.scan_text("他淡淡道。她又淡淡道。第三人淡淡道。")

    style_hits = [
        hit for hit in report.warnings if hit.channel == "style_warning"
    ]
    assert any(hit.term == "淡淡道" for hit in style_hits)
    assert all(hit.channel == "style_warning" for hit in style_hits)
    assert all(hit.term != "淡淡道" for hit in report.hits)


# ---------------------------------------------------------------------------
# Compound genre: 都市修仙
# ---------------------------------------------------------------------------


def test_compound_genre_allows_both_and_keeps_scifi_banned(
    registry: LexiconRegistry, script_maps
) -> None:
    plan, scanner = _compile(registry, script_maps, "都市修仙")

    assert set(plan.applied_rules) == {"rule:urban", "rule:xianxia"}
    assert "lexicon:urban_modern" in plan.allowed_lexicon_keys
    assert "lexicon:xianxia" in plan.allowed_lexicon_keys

    allowed_report = scanner.scan_text(
        "他拿着手机，坐着高铁，查看KPI报表；"
        "灵气涌入丹田，他开始筑基，祭出法宝。"
    )
    assert allowed_report.hits == []

    banned_report = scanner.scan_text("星舰启动跃迁引擎，穿过虫洞。")
    banned_terms = {hit.term for hit in banned_report.hits}
    assert {"星舰", "跃迁引擎", "虫洞"} <= banned_terms


# ---------------------------------------------------------------------------
# Pure Traditional (zh-Hant) end-to-end
# ---------------------------------------------------------------------------


TRADITIONAL_CHAPTER = (
    "靈氣，築基。系統。發動。復甦。手錶，電視臺。"
    "遊戲追蹤，乾坤袋。眾人各顯神通。他一劍開山，震碎百丈巨石。"
)

EXPECTED_TRADITIONAL_SPANS = {
    "靈氣",
    "築基",
    "系統",
    "手錶",
    "電視臺",
    "遊戲追蹤",
    "乾坤袋",
    "一劍開山",
}


def test_pure_traditional_chapter_end_to_end(
    registry: LexiconRegistry, script_maps
) -> None:
    _, scanner = _compile(registry, script_maps, "武侠", script_mode="zh-Hant")
    report = scanner.scan_text(TRADITIONAL_CHAPTER, label="chapter")

    assert report.script_hits == []
    assert {hit.matched_text for hit in report.hits} == (
        EXPECTED_TRADITIONAL_SPANS
    )
    assert all(hit.channel == "hard_ban" for hit in report.hits)


def test_traditional_mixed_simplified_script_hits(
    registry: LexiconRegistry, script_maps
) -> None:
    _, scanner = _compile(registry, script_maps, "武侠", script_mode="zh-Hant")
    report = scanner.scan_text("他发，当，团。")

    assert [
        (hit.char, hit.suggested) for hit in report.script_hits
    ] == [("发", "發/髮"), ("当", "當/噹"), ("团", "團/糰")]
    assert all(hit.mode == "zh-Hant" for hit in report.script_hits)


# ---------------------------------------------------------------------------
# Safety and override behaviour
# ---------------------------------------------------------------------------


def test_empty_genre_is_safe(registry: LexiconRegistry, script_maps) -> None:
    plan, scanner = _compile(registry, script_maps, "")
    assert plan.applied_rules == ()

    report = scanner.scan_text("灵气 筑基 手机 星舰")
    assert report.applied_rules == ()
    assert report.hits == []


def test_disabled_and_downgraded_ban_ref(
    registry: LexiconRegistry, script_maps
) -> None:
    plan, scanner = _compile(
        registry,
        script_maps,
        "武侠",
        disabled_ban_refs=["lexicon:xianxia"],
        extra_ban_refs=[BanRef("lexicon:xianxia", "warning_only")],
    )
    assert plan.effective_ban_refs["lexicon:xianxia"] == "warning_only"

    report = scanner.scan_text("灵气涌动，筑基成功。")
    assert all(hit.term not in {"灵气", "筑基"} for hit in report.hits)

    downgraded = {
        hit.term: hit.channel
        for hit in report.warnings
        if hit.term in {"灵气", "筑基"}
    }
    assert downgraded == {"灵气": "warning_only", "筑基": "warning_only"}


MODERN_PROSE_SAMPLES = [
    # Crammed stress sample: modern senses of terms that earlier drafts banned.
    (
        "公司按丛林法则运作，这次升职纯属机缘巧合。他受了外伤，医生说还得接骨，"
        "好在找到了特效药这个解药。周末看擂台赛，回家路上经过黑店，还被长老会叫去谈话。"
        "他自称闭关进修，实则靠人生历练顿悟，担心流量反噬。桌上摆着匕首和铠甲模型，"
        "墙上挂着神殿挂画，几人酒后聊起魔兽世界和巨龙传说，抱怨霉运带来的怨气，"
        "打游戏时聊僵尸粉，说咒语，去酒馆，谈黑道白道，讲衣钵相传，念出师不利。"
    ),
    # Natural samples: ordinary prose, no genre intent.
    "周末去动物园，饲养员介绍，山魈是猴科里体型最大的种类之一，引来不少游客拍照。",
    (
        "他总觉得自己在亲戚堆里矮人一头，回村后把邻居当成魑魅魍魉，处处提防。"
        "矿区煤层自燃引发了地火，消防队连续奋战三天才控制住。"
    ),
    (
        "这套拳法讲究发力的整体性，教练要求学员先练好基本功。"
        "这部日式怨灵题材的恐怖片口碑不错，吓得观众不敢关灯。"
    ),
    (
        "游戏攻略建议先囤金疮药，再去挑战关卡。"
        "网络段子说，再乱停车就把你送进六扇门。"
        "社区活动报道提到舞狮、狮子吼和双修课程。"
    ),
    (
        "寒假去三亚亚龙湾度假，海景很好。新年祝词写着飞龙在天，事业腾飞。"
        "白泽科技发布了新款扫地机器人，龙威集团也参展了。"
    ),
    (
        "他读了《道德经》，对道家内丹术产生兴趣，周末去道观看山门和灵泉，"
        "还拍了几件法器。"
    ),
    (
        "这款游戏里，玩家可以扮演龙骑士，带着半精灵和暗精灵队友，"
        "一路打魔物和骷髅兵。"
    ),
    "这次城市马拉松组委会向各地跑团广发英雄帖，报名通道一开就爆了。",
    "这款茶饮主打灵草配方，再配一勺灵液调味。",
    "纪录片解说提到剑招拆解、走镖规矩与师门传承。",
    "直播间在卖龙息辣椒，主播被辣得直喝水。",
]


@pytest.mark.parametrize("text", MODERN_PROSE_SAMPLES)
def test_modern_prose_has_no_genre_hits(
    registry: LexiconRegistry, script_maps, text: str
) -> None:
    """Ordinary modern prose must not trip any genre lexicon.

    Regression guard for weak-signal candidates that read as genre terms in
    isolation but are ordinary modern Chinese in context: animal names
    (山魈), idioms (矮人一头/魑魅魍魉/飞龙在天), geology (地火), brands
    (白泽/龙威), and place names (亚龙湾).
    """

    _, scanner = _compile(registry, script_maps, "都市")
    report = scanner.scan_text(text)
    assert report.hits == []
    assert report.warnings == []


def test_real_repo_urban_cross_boundary_suppression(
    registry: LexiconRegistry, script_maps
) -> None:
    """Shipped urban rule must not report ``禁地`` for cross-boundary text."""

    _, scanner = _compile(registry, script_maps, "都市")

    for text in (
        "这里严禁地方官员私自进入。",
        "请核对门禁地址后再登记。",
        "他被软禁地点至今不明。",
    ):
        report = scanner.scan_text(text)
        assert all(hit.term != "禁地" for hit in report.hits), (
            text,
            report.hits,
        )

    for text in ("他擅闯宗门禁地。", "众人误闯入禁地深处。"):
        report = scanner.scan_text(text)
        assert any(hit.term == "禁地" for hit in report.hits), (
            text,
            report.hits,
        )


def test_rule_wuxia_boundary_dag_adversarial_regression(
    registry: LexiconRegistry, script_maps
) -> None:
    """DAG-segmentation guard against real boundary-dict false positives.

    The shipped ``common/zh_boundary_dict.txt`` feeds the built-in segmenter so
    that ``开荒``/``筑基`` are not reported when they only appear as a
    cross-word substring (``离开荒湖``, ``建筑基础``). Genuine genre terms must
    still be recalled, and book-level proper nouns can be protected through
    ``boundary_extra_words``.
    """

    plan, scanner = _compile(registry, script_maps, "武侠")

    false_positives = [
        ("他离开荒湖往北走去", "开荒"),
        ("刚离开荒村不久", "开荒"),
        ("老夫离开荒庙三年了", "开荒"),
        ("他们决定离开荒坡", "开荒"),
        ("建筑基础十分牢固", "筑基"),
        ("建筑基座已经坍塌", "筑基"),
    ]
    for text, forbidden in false_positives:
        report = scanner.scan_text(text)
        assert all(hit.term != forbidden for hit in report.hits), (
            text,
            forbidden,
            report.hits,
        )

    true_positives = [
        ("他去开荒", {"开荒"}),
        ("大家一起开荒副本", {"开荒", "副本"}),
        ("先开荒再建城", {"开荒"}),
        ("他在密室闭关筑基", {"筑基"}),
        ("脑海里响起系统声音", {"系统"}),
        ("系统提示音突然响起", {"系统提示"}),
        ("他拿出手机看了一眼", {"手机"}),
        ("还盯着手表看电视台的新闻", {"手表", "电视台"}),
        ("他戴着手表", {"手表"}),
        ("他拿着手表", {"手表"}),
        ("在手表上", {"手表"}),
    ]
    for text, expected_terms in true_positives:
        report = scanner.scan_text(text)
        hit_terms = {hit.term for hit in report.hits}
        assert expected_terms <= hit_terms, (text, expected_terms, report.hits)

    name_text = "陆开荒年出生在北方"
    default_report = scanner.scan_text(name_text)
    assert any(hit.term == "开荒" for hit in default_report.hits)

    protected_scanner = CompiledScanner.from_plan(
        plan,
        script_mode="zh-Hans",
        script_maps=script_maps,
        boundary_extra_words=["陆开"],
    )
    protected_report = protected_scanner.scan_text(name_text)
    assert all(hit.term != "开荒" for hit in protected_report.hits)


# ---------------------------------------------------------------------------
# Cross-genre exemptions, tcm self-collision and zero-regression guards
# ---------------------------------------------------------------------------

WUXIA_EXEMPT_SAMPLE = (
    "他身为外门弟子，常在内门弟子与亲传弟子间奔走，先去执法堂和戒律堂"
    "听训，又到藏经阁整理旧典，请太上长老指点剑诀、剑罡与剑芒，夜里在"
    "丹房炼丹、炼制丹药，闲时参悟气海运行、反复参悟古谱，偶尔辟谷、坐化，"
    "看傀儡起舞，观羽化之景，心魔渐消，只觉山门禁地有阵法守护，重返山门"
    "更觉经脉舒畅、气血充盈，沉香缭绕、阴阳调和。"
)

WUXIA_HARD_SAMPLE = (
    "他初入筑基之境，以灵石换得储物袋，施展御剑飞行，布下护山大阵与传送阵，"
    "守着炼丹炉，操纵傀儡术，历经心魔劫，又取金丹、灵丹，元神显化应龙之影。"
)

HISTORICAL_EXEMPT_SAMPLE = (
    "他守在禁地与山门之间，重回山门见老僧坐化、道人炼丹，炉中丹药将成，"
    "寺里傀儡静立，藏经阁内阵法森严，众人辟谷清修，丹房灯火不熄，壁画"
    "描绘羽化旧事，心魔难扰，唯有参悟经义、静心参悟，戒律堂钟声悠远。"
)

HISTORICAL_HARD_SAMPLE = (
    "他修成心魔劫，布下护山大阵与传送阵，守着炼丹炉炼制筑基丹，"
    "外门弟子挥出剑罡，气海翻涌。"
)

TCM_SELF_COLLISION_SAMPLE = (
    "他诊脉后记为气海穴与气海俞穴，开具化金丹、小金丹、振灵丹与活络效灵丹，"
    "辨为元神外脱证，又取马应龙麝香痔疮膏备用。"
)

TCM_STANDALONE_SAMPLE = "金丹，灵丹，元神，元神出窍，气海，应龙。"

URBAN_SCIFI_ZERO_REGRESSION_SAMPLE = (
    "他闯入山门禁地演练阵法，又在藏经阁炼丹服下丹药并操纵傀儡。"
    # ``山门`` carries ``min_occurrences == 2`` in ``lexicon:xianxia``, so the
    # paragraph adds a second natural mention while still containing the
    # prescribed sentence verbatim.
    "他再次返回山门，独自清理禁地阵法。"
)


def _scanner_for(
    registry: LexiconRegistry, script_maps, genre: str
) -> CompiledScanner:
    plan = resolve_rules(registry, genre=genre)
    return CompiledScanner.from_plan(
        plan,
        include_style_warnings=False,
        script_mode="zh-Hans",
        script_maps=script_maps,
    )


def test_cross_genre_exemptions_and_tcm_self_collision_guards(
    registry: LexiconRegistry, script_maps
) -> None:
    """Cross-genre exemption words stay silent while real bans still fire."""

    wuxia_scanner = _scanner_for(registry, script_maps, "武侠")
    report = wuxia_scanner.scan_text(WUXIA_EXEMPT_SAMPLE)
    assert report.hits == []
    assert report.warnings == []

    report = wuxia_scanner.scan_text(WUXIA_HARD_SAMPLE)
    wuxia_hard_terms = {
        "筑基",
        "灵石",
        "储物袋",
        "御剑飞行",
        "护山大阵",
        "传送阵",
        "炼丹炉",
        "傀儡术",
        "心魔劫",
        "金丹",
        "灵丹",
        "元神",
        "应龙",
    }
    assert wuxia_hard_terms <= {hit.term for hit in report.hits}
    assert all(
        hit.channel == "hard_ban"
        for hit in report.hits
        if hit.term in wuxia_hard_terms
    )

    historical_scanner = _scanner_for(registry, script_maps, "历史")
    report = historical_scanner.scan_text(HISTORICAL_EXEMPT_SAMPLE)
    assert report.hits == []
    assert report.warnings == []

    report = historical_scanner.scan_text(HISTORICAL_HARD_SAMPLE)
    historical_hard_terms = {
        "心魔劫",
        "护山大阵",
        "传送阵",
        "炼丹炉",
        "筑基丹",
        "外门弟子",
        "剑罡",
        "气海",
    }
    assert historical_hard_terms <= {hit.term for hit in report.hits}
    assert all(
        hit.channel == "hard_ban"
        for hit in report.hits
        if hit.term in historical_hard_terms
    )

    tcm_scanner = _scanner_for(registry, script_maps, "中医")
    report = tcm_scanner.scan_text(TCM_SELF_COLLISION_SAMPLE)
    assert report.hits == []

    report = tcm_scanner.scan_text(TCM_STANDALONE_SAMPLE)
    tcm_standalone_terms = {"金丹", "灵丹", "元神", "元神出窍", "气海", "应龙"}
    assert tcm_standalone_terms <= {hit.term for hit in report.hits}
    assert all(
        hit.channel == "hard_ban"
        for hit in report.hits
        if hit.term in tcm_standalone_terms
    )

    # 都市/科幻 zero regression: wuxia/xianxia vocabulary stays hard-banned.
    expected_terms = {
        "山门",
        "禁地",
        "阵法",
        "藏经阁",
        "炼丹",
        "丹药",
        "傀儡",
    }
    for genre in ("都市", "科幻"):
        scanner = _scanner_for(registry, script_maps, genre)
        report = scanner.scan_text(URBAN_SCIFI_ZERO_REGRESSION_SAMPLE)
        assert expected_terms <= {hit.term for hit in report.hits}
        assert all(
            hit.channel == "hard_ban"
            for hit in report.hits
            if hit.term in expected_terms
        )


def test_all_preset_rules_have_zero_allow_ref_self_collisions(
    registry: LexiconRegistry,
) -> None:
    """Every preset rule's allowed literal terms must not trip its own bans."""

    collisions = []
    for rule_key, rule in sorted(registry.rules.items()):
        plan = resolve_rules(registry, genre=rule.match_genres[0])
        scanner = CompiledScanner.from_plan(
            plan,
            include_style_warnings=False,
            script_mode="off",
        )
        for lexicon_key in rule.allow_refs:
            pack = registry.lexicons[lexicon_key]
            for entry in pack.entries:
                if not entry.enabled or entry.match_mode != "literal":
                    continue
                report = scanner.scan_text(entry.term)
                for hit in report.hits:
                    collisions.append(
                        (rule_key, lexicon_key, entry.term, hit.term)
                    )
    assert collisions == []
