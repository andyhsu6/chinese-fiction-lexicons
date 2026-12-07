from pathlib import Path
import os
import pytest
from cfl.segmenter import (
    BuiltinZhSegmenter,
    build_boundary_sets,
    get_builtin_segmenter,
    is_pure_cjk,
    load_boundary_dict,
)


def test_is_pure_cjk() -> None:
    assert is_pure_cjk("禁地") is True
    assert is_pure_cjk("筑基期") is True
    assert is_pure_cjk("") is False
    assert is_pure_cjk("5G") is False
    assert is_pure_cjk("禁地1") is False


def test_builtin_segmenter_cross_boundary_and_mixed_offsets() -> None:
    seg = BuiltinZhSegmenter(frozenset({"严禁", "地方", "都市"}), max_word_len=2)
    text = "A1，严禁地方！都市"
    spans = seg(text)
    assert [(text[s:e], s, e) for s, e in spans] == [
        ("严禁", 3, 5),
        ("地方", 5, 7),
        ("都市", 8, 10),
    ]
    starts, ends = build_boundary_sets(spans, len(text))
    # 禁地 is at [4, 6): neither 4 in starts nor 6 in ends.
    assert not (4 in starts and 6 in ends)


def test_builtin_segmenter_tie_breaker_prefers_fewer_tokens_then_bmm() -> None:
    # "研究生命": FMM -> ["研究生", "命"] (2 tokens, 1 single), BMM -> ["研究", "生命"] (2 tokens, 0 singles)
    seg = BuiltinZhSegmenter(frozenset({"研究生", "研究", "生命"}), max_word_len=3)
    spans = seg("研究生命")
    assert spans == [(0, 2), (2, 4)]

    # Exact tie on (token_count, single_count): FMM -> ["甲乙", "丙"], BMM -> ["甲", "乙丙"] => BMM wins.
    seg_tie = BuiltinZhSegmenter(frozenset({"甲乙", "乙丙"}), max_word_len=2)
    assert seg_tie("甲乙丙") == [(0, 1), (1, 3)]


def test_build_boundary_sets_filters_invalid_and_fails_open() -> None:
    assert build_boundary_sets([], text_len=5) is None
    assert build_boundary_sets([(-1, 2), (3, 3), (4, 6)], text_len=5) is None
    starts, ends = build_boundary_sets([(-1, 2), (0, 2), (2, 4)], text_len=4)
    assert starts == frozenset({0, 2})
    assert ends == frozenset({2, 4})


def test_load_boundary_dict_stat_cache_invalidates_on_overwrite(tmp_path: Path) -> None:
    dict_file = tmp_path / "dict.txt"
    dict_file.write_text("# version: 1.0.0\n严禁\n", encoding="utf-8")
    words1, max1 = load_boundary_dict(dict_file)
    assert words1 == frozenset({"严禁"}) and max1 == 2

    dict_file.write_text("# version: 1.0.1\n严禁\n地方\n地方官\n", encoding="utf-8")
    # Bump mtime explicitly in case filesystem resolution is coarse.
    st = dict_file.stat()
    os.utime(dict_file, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
    words2, max2 = load_boundary_dict(dict_file)
    assert words2 == frozenset({"严禁", "地方", "地方官"}) and max2 == 3

    seg = get_builtin_segmenter(dict_file)
    assert seg("严禁地方官") == [(0, 2), (2, 5)]


def test_load_boundary_dict_missing_file_raises(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        load_boundary_dict(tmp_path / "missing.txt")
