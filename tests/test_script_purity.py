"""Tests for the four-partition script purity builder, table and checker."""

from __future__ import annotations

import copy
import json
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

from cfl.script_purity import (
    ScriptPurityMaps,
    check_script_purity,
    load_script_purity_maps,
    validate_script_purity_data,
)
from tools.build_script_purity import (
    OUTPUT_PATH,
    SOURCE_PATH,
    build_script_purity_dict,
)

TABLE_NAMES = (
    "strict_pairs",
    "trad_only_to_simp",
    "fold_only_trad_to_simp",
    "simp_only_to_trad_candidates",
)


@pytest.fixture(scope="module")
def raw_data() -> dict:
    return json.loads(OUTPUT_PATH.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def maps() -> ScriptPurityMaps:
    return load_script_purity_maps()


def _clone(raw_data: dict) -> dict:
    return copy.deepcopy(raw_data)


# ---------------------------------------------------------------------------
# JSON schema and mathematical invariants
# ---------------------------------------------------------------------------


def test_json_metadata(raw_data: dict) -> None:
    assert raw_data["schema_version"] == "1.0"
    assert raw_data["version"] == "1.0.0"
    assert "通用规范汉字表" in raw_data["authority"]
    assert raw_data["description"]
    for name in TABLE_NAMES:
        assert isinstance(raw_data[name], dict) and raw_data[name]


@pytest.mark.parametrize(
    "table", ["strict_pairs", "trad_only_to_simp", "fold_only_trad_to_simp"]
)
def test_invariant_single_char_and_no_self_mapping(
    raw_data: dict, table: str
) -> None:
    for key, value in raw_data[table].items():
        assert len(key) == 1
        assert len(value) == 1
        assert key != value


def test_invariant_simp_candidates(raw_data: dict) -> None:
    combined = {
        **raw_data["trad_only_to_simp"],
        **raw_data["fold_only_trad_to_simp"],
    }
    candidates = raw_data["simp_only_to_trad_candidates"]
    assert len(candidates) >= 30
    for key, value in candidates.items():
        assert len(key) == 1
        parts = value.split("/")
        assert len(parts) >= 2
        assert len(set(parts)) == len(parts)
        for candidate in parts:
            assert len(candidate) == 1
            assert candidate != key
            assert combined.get(candidate) == key


def test_invariant_key_sets_pairwise_disjoint(raw_data: dict) -> None:
    keys = {name: set(raw_data[name]) for name in TABLE_NAMES}
    for i, first in enumerate(TABLE_NAMES):
        for second in TABLE_NAMES[i + 1 :]:
            assert keys[first].isdisjoint(keys[second])


def test_invariant_strict_bijection(raw_data: dict) -> None:
    strict = raw_data["strict_pairs"]
    assert len(set(strict.values())) == len(strict)
    assert set(strict).isdisjoint(set(strict.values()))


def test_invariant_strict_values_disjoint_from_other_keys(raw_data: dict) -> None:
    strict_values = set(raw_data["strict_pairs"].values())
    other_keys = (
        set(raw_data["trad_only_to_simp"])
        | set(raw_data["fold_only_trad_to_simp"])
        | set(raw_data["simp_only_to_trad_candidates"])
    )
    assert strict_values.isdisjoint(other_keys)


def test_validate_accepts_real_data(raw_data: dict) -> None:
    assert validate_script_purity_data(raw_data) == []


def test_coverage_thresholds(raw_data: dict, maps: ScriptPurityMaps) -> None:
    assert len(raw_data["strict_pairs"]) >= 2000
    assert len(raw_data["trad_only_to_simp"]) >= 200
    assert len(raw_data["simp_only_to_trad_candidates"]) >= 30
    assert len(maps.t2s_fold_map) >= 2500


def test_derived_maps(raw_data: dict, maps: ScriptPurityMaps) -> None:
    strict = raw_data["strict_pairs"]
    trad = raw_data["trad_only_to_simp"]
    fold = raw_data["fold_only_trad_to_simp"]
    simp = raw_data["simp_only_to_trad_candidates"]

    assert maps.strict_pairs == strict
    assert maps.trad_only_to_simp == trad
    assert maps.fold_only_trad_to_simp == fold
    assert maps.simp_only_to_trad_candidates == simp
    assert maps.hans_forbidden_map == {**strict, **trad}
    assert maps.hant_forbidden_map == {
        **{value: key for key, value in strict.items()},
        **simp,
    }
    assert maps.t2s_fold_map == {**strict, **trad, **fold}
    assert maps.version == raw_data["version"]
    assert maps.schema_version == raw_data["schema_version"]
    assert len(maps.t2s_fold_map) == len(strict) + len(trad) + len(fold)


def test_maps_dataclass_is_frozen(maps: ScriptPurityMaps) -> None:
    with pytest.raises(FrozenInstanceError):
        maps.version = "changed"  # type: ignore[misc]


# ---------------------------------------------------------------------------
# Negative validation tests: each invariant violation is detected
# ---------------------------------------------------------------------------


def test_validate_rejects_multi_char_key(raw_data: dict) -> None:
    data = _clone(raw_data)
    data["strict_pairs"]["劍劍"] = "剑"
    errors = validate_script_purity_data(data)
    assert any("single character" in error for error in errors)


def test_validate_rejects_multi_char_value(raw_data: dict) -> None:
    data = _clone(raw_data)
    data["fold_only_trad_to_simp"]["㐀"] = "干干"
    errors = validate_script_purity_data(data)
    assert any("single character" in error for error in errors)


def test_validate_rejects_self_mapping(raw_data: dict) -> None:
    data = _clone(raw_data)
    data["trad_only_to_simp"]["㐀"] = "㐀"
    errors = validate_script_purity_data(data)
    assert any("map to itself" in error for error in errors)


def test_validate_rejects_too_few_candidates(raw_data: dict) -> None:
    data = _clone(raw_data)
    data["simp_only_to_trad_candidates"]["发"] = "發"
    errors = validate_script_purity_data(data)
    assert any("at least two candidates" in error for error in errors)


def test_validate_rejects_duplicate_candidates(raw_data: dict) -> None:
    data = _clone(raw_data)
    data["simp_only_to_trad_candidates"]["发"] = "發/發"
    errors = validate_script_purity_data(data)
    assert any("duplicate candidates" in error for error in errors)


def test_validate_rejects_candidate_equal_to_key(raw_data: dict) -> None:
    data = _clone(raw_data)
    data["simp_only_to_trad_candidates"]["发"] = "发/髮"
    errors = validate_script_purity_data(data)
    assert any("differ from its key" in error for error in errors)


def test_validate_rejects_missing_candidate(raw_data: dict) -> None:
    data = _clone(raw_data)
    data["simp_only_to_trad_candidates"]["㐀"] = "㐁/㐂"
    errors = validate_script_purity_data(data)
    assert any("missing from" in error for error in errors)


def test_validate_rejects_candidate_wrong_target(raw_data: dict) -> None:
    data = _clone(raw_data)
    data["simp_only_to_trad_candidates"]["㐀"] = "發/髮"
    errors = validate_script_purity_data(data)
    assert any("folds to" in error for error in errors)


def test_validate_rejects_key_set_overlap(raw_data: dict) -> None:
    data = _clone(raw_data)
    data["trad_only_to_simp"]["劍"] = "剑"
    errors = validate_script_purity_data(data)
    assert any("overlap" in error for error in errors)


def test_validate_rejects_non_bijective_strict(raw_data: dict) -> None:
    data = _clone(raw_data)
    data["strict_pairs"]["㐀"] = "剑"
    errors = validate_script_purity_data(data)
    assert any("not unique" in error or "bijective" in error for error in errors)


def test_validate_rejects_strict_key_value_overlap(raw_data: dict) -> None:
    data = _clone(raw_data)
    data["strict_pairs"]["剑"] = "㐀"
    errors = validate_script_purity_data(data)
    assert any("keys and values overlap" in error for error in errors)


def test_validate_rejects_strict_value_in_other_keys(raw_data: dict) -> None:
    data = _clone(raw_data)
    data["fold_only_trad_to_simp"]["剑"] = "見"
    errors = validate_script_purity_data(data)
    assert any("overlap other table keys" in error for error in errors)


def test_validate_rejects_non_mapping_table(raw_data: dict) -> None:
    data = _clone(raw_data)
    data["strict_pairs"] = []
    errors = validate_script_purity_data(data)
    assert any("must be a mapping" in error for error in errors)


def test_load_rejects_invalid_data(tmp_path: Path, raw_data: dict) -> None:
    data = _clone(raw_data)
    data["strict_pairs"]["㐀"] = "㐀"
    bad = tmp_path / "bad_script_purity.json"
    bad.write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    with pytest.raises(ValueError):
        load_script_purity_maps(bad)


def test_load_accepts_custom_path(tmp_path: Path, raw_data: dict) -> None:
    good = tmp_path / "script_purity.json"
    good.write_text(json.dumps(raw_data, ensure_ascii=False), encoding="utf-8")
    loaded = load_script_purity_maps(good)
    assert loaded.strict_pairs == raw_data["strict_pairs"]
    assert loaded.t2s_fold_map


# ---------------------------------------------------------------------------
# Key placement in the four partitions
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "traditional, simplified",
    [
        ("雲", "云"),
        ("發", "发"),
        ("髮", "发"),
        ("後", "后"),
        ("遊", "游"),
        ("註", "注"),
        ("衆", "众"),
        ("鷄", "鸡"),
        ("墻", "墙"),
        ("艷", "艳"),
        ("豓", "艳"),
    ],
)
def test_trad_only_placement(
    raw_data: dict, traditional: str, simplified: str
) -> None:
    assert raw_data["trad_only_to_simp"].get(traditional) == simplified
    assert traditional not in raw_data["strict_pairs"]


@pytest.mark.parametrize(
    "traditional, simplified",
    [
        ("眾", "众"),
        ("雞", "鸡"),
        ("牆", "墙"),
        ("豔", "艳"),
        ("淨", "净"),
        ("異", "异"),
        ("棄", "弃"),
        ("淚", "泪"),
        ("強", "强"),
        ("攜", "携"),
        ("疊", "叠"),
        ("蹤", "踪"),
        ("決", "决"),
        ("災", "灾"),
        ("恥", "耻"),
    ],
)
def test_curated_strict_placement(
    raw_data: dict, traditional: str, simplified: str
) -> None:
    assert raw_data["strict_pairs"].get(traditional) == simplified


@pytest.mark.parametrize(
    "traditional, simplified",
    [
        ("剋", "克"),
        ("乾", "干"),
        ("藉", "借"),
        ("瞭", "了"),
        ("麼", "么"),
        ("麽", "么"),
        ("夥", "伙"),
        ("徵", "征"),
        ("苧", "苎"),
    ],
)
def test_fold_only_placement(
    raw_data: dict, traditional: str, simplified: str
) -> None:
    assert raw_data["fold_only_trad_to_simp"].get(traditional) == simplified


@pytest.mark.parametrize(
    "simplified, candidates",
    [
        ("发", "發/髮"),
        ("当", "當/噹"),
        ("团", "團/糰"),
        ("历", "歷/曆"),
        ("钟", "鐘/鍾"),
        ("苏", "蘇/甦/囌"),
        ("坛", "壇/罎/罈"),
    ],
)
def test_simp_only_placement(
    raw_data: dict, simplified: str, candidates: str
) -> None:
    assert raw_data["simp_only_to_trad_candidates"].get(simplified) == candidates


def test_zhi_is_not_simp_only(raw_data: dict) -> None:
    assert "只" not in raw_data["simp_only_to_trad_candidates"]


# ---------------------------------------------------------------------------
# zh-Hans checking
# ---------------------------------------------------------------------------


def test_zh_hans_catches_strict_pairs(maps: ScriptPurityMaps) -> None:
    text = "劍靈眾淨強"
    hits = check_script_purity(text, maps=maps)
    assert [hit.char for hit in hits] == list(text)
    assert [hit.suggested for hit in hits] == ["剑", "灵", "众", "净", "强"]
    assert [hit.index for hit in hits] == list(range(len(text)))
    assert all(hit.mode == "zh-Hans" for hit in hits)


def test_zh_hans_catches_trad_only(maps: ScriptPurityMaps) -> None:
    text = "雲發後遊註"
    hits = check_script_purity(text, maps=maps)
    assert [hit.char for hit in hits] == list(text)
    assert [hit.suggested for hit in hits] == ["云", "发", "后", "游", "注"]


@pytest.mark.parametrize("text", ["乾坤", "狼藉", "瞭望", "挨剋"])
def test_zh_hans_ignores_fold_only(maps: ScriptPurityMaps, text: str) -> None:
    assert check_script_purity(text, maps=maps) == []


# ---------------------------------------------------------------------------
# zh-Hant checking
# ---------------------------------------------------------------------------


def test_zh_hant_catches_strict_values(maps: ScriptPurityMaps) -> None:
    text = "剑灵众净强"
    hits = check_script_purity(text, mode="zh-Hant", maps=maps)
    assert [hit.char for hit in hits] == list(text)
    assert [hit.suggested for hit in hits] == ["劍", "靈", "眾", "淨", "強"]
    assert all(hit.mode == "zh-Hant" for hit in hits)


@pytest.mark.parametrize(
    "char, expected",
    [
        ("发", "發/髮"),
        ("当", "當/噹"),
        ("团", "團/糰"),
        ("历", "歷/曆"),
        ("钟", "鐘/鍾"),
    ],
)
def test_zh_hant_catches_simp_only(
    maps: ScriptPurityMaps, char: str, expected: str
) -> None:
    hits = check_script_purity(char, mode="zh-Hant", maps=maps)
    assert len(hits) == 1
    assert hits[0].char == char
    assert hits[0].suggested == expected
    assert hits[0].index == 0


def test_zh_hant_has_zero_false_positives(maps: ScriptPurityMaps) -> None:
    text = "人云亦云、皇后游泳、制度建筑、注意乾坤、一片狼藉、只是如此"
    assert check_script_purity(text, mode="zh-Hant", maps=maps) == []


# ---------------------------------------------------------------------------
# t2s folding
# ---------------------------------------------------------------------------


def test_t2s_fold_map_folds_expected_text(maps: ScriptPurityMaps) -> None:
    source = "風雲再起、系統發動、電視臺手錶、遊戲追蹤、乾坤復甦"
    folded = "".join(maps.t2s_fold_map.get(char, char) for char in source)
    assert folded == "风云再起、系统发动、电视台手表、游戏追踪、干坤复苏"


# ---------------------------------------------------------------------------
# Modes, exemptions, context and index ordering
# ---------------------------------------------------------------------------


def test_mode_off_returns_empty(maps: ScriptPurityMaps) -> None:
    assert check_script_purity("劍發", mode="off", maps=maps) == []


def test_invalid_mode_raises(maps: ScriptPurityMaps) -> None:
    with pytest.raises(ValueError):
        check_script_purity("劍", mode="zh-HK", maps=maps)


def test_default_maps_load_without_explicit_maps() -> None:
    hits = check_script_purity("劍")
    assert len(hits) == 1
    assert hits[0].suggested == "剑"


def test_exemptions_suppress_zh_hans_hits(maps: ScriptPurityMaps) -> None:
    text = "前劍中劍"
    assert [hit.index for hit in check_script_purity(text, maps=maps)] == [1, 3]
    hits = check_script_purity(text, maps=maps, exemptions=["前劍"])
    assert [hit.index for hit in hits] == [3]


def test_exemptions_suppress_zh_hant_simplified(maps: ScriptPurityMaps) -> None:
    text = "他发，发的甲"
    assert [
        hit.index
        for hit in check_script_purity(text, mode="zh-Hant", maps=maps)
    ] == [1, 3]
    hits = check_script_purity(
        text, mode="zh-Hant", maps=maps, exemptions=["他发"]
    )
    assert [hit.index for hit in hits] == [3]


def test_empty_exemptions_are_ignored(maps: ScriptPurityMaps) -> None:
    text = "前劍中劍"
    hits = check_script_purity(text, maps=maps, exemptions=["", ""])
    assert [hit.index for hit in hits] == [1, 3]


def test_context_snippet_and_exact_index(maps: ScriptPurityMaps) -> None:
    text = "甲" * 5 + "劍" + "乙" * 5
    hits = check_script_purity(text, maps=maps)
    assert len(hits) == 1
    hit = hits[0]
    assert hit.char == "劍"
    assert hit.suggested == "剑"
    assert hit.index == 5
    assert hit.context == text

    short = check_script_purity(text, maps=maps, context_radius=2)
    assert short[0].context == text[3:8]


def test_hits_are_ordered_by_index(maps: ScriptPurityMaps) -> None:
    text = "劍甲靈乙發"
    hits = check_script_purity(text, maps=maps)
    assert [hit.index for hit in hits] == [0, 2, 4]


# ---------------------------------------------------------------------------
# Builder determinism and committed-table reproducibility
# ---------------------------------------------------------------------------


def test_builder_is_deterministic() -> None:
    first = build_script_purity_dict(SOURCE_PATH)
    second = build_script_purity_dict(SOURCE_PATH)
    assert first == second


def test_committed_json_matches_builder(raw_data: dict) -> None:
    assert build_script_purity_dict(SOURCE_PATH) == raw_data
