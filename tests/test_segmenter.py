from pathlib import Path
import os
import pytest
from cfl.segmenter import (
    BuiltinZhSegmenter,
    build_boundary_sets,
    get_builtin_segmenter,
    is_pure_cjk,
    load_boundary_dict,
    load_boundary_dict_with_freqs,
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


def test_load_boundary_dict_with_freqs_parses_both_formats_and_rejects_invalid(
    tmp_path: Path,
) -> None:
    dict_file = tmp_path / "dict.txt"
    dict_file.write_text(
        "# version: 2.0.0\n严禁\n离开 7600\n严禁 7\n地方 12\n",
        encoding="utf-8",
    )
    freqs, max_len = load_boundary_dict_with_freqs(dict_file)
    # Legacy "<word>" lines default to frequency 1; duplicates keep the max.
    assert freqs == {"严禁": 7, "离开": 7600, "地方": 12}
    assert max_len == 2

    # An external mutation of the returned copy must not poison the cache.
    freqs["新词"] = 999
    assert "新词" not in load_boundary_dict_with_freqs(dict_file)[0]

    # Empty and comment-only files are valid and yield no entries.
    empty_file = tmp_path / "empty.txt"
    empty_file.write_text("", encoding="utf-8")
    assert load_boundary_dict_with_freqs(empty_file) == ({}, 0)
    comment_file = tmp_path / "comments.txt"
    comment_file.write_text("# only\n#comments\n", encoding="utf-8")
    assert load_boundary_dict_with_freqs(comment_file) == ({}, 0)

    # The stat cache is invalidated when the file is overwritten.
    dict_file.write_text("严禁\n", encoding="utf-8")
    st = dict_file.stat()
    os.utime(dict_file, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
    assert load_boundary_dict_with_freqs(dict_file) == ({"严禁": 1}, 2)

    # Legacy loader still exposes the frozenset view.
    words, max_word_len = load_boundary_dict(dict_file)
    assert isinstance(words, frozenset)
    assert words == frozenset({"严禁"}) and max_word_len == 2

    bad_file = tmp_path / "bad.txt"

    def _reload(text: str) -> None:
        bad_file.write_text(text, encoding="utf-8")
        st = bad_file.stat()
        os.utime(bad_file, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
        load_boundary_dict_with_freqs(bad_file)

    for bad_line in (
        "离开 0\n",
        "离开 007\n",
        "离开 -3\n",
        "离开 1.5\n",
        "离开 abc\n",
        "离开  7600\n",
        "离开\t7600\n",
        "离开\u30007600\n",
        "离开\x0b7600\n",
        "离开\u20287600\n",
        "离开 1 2\n",
    ):
        with pytest.raises(ValueError):
            _reload(bad_line)


def test_load_boundary_dict_with_freqs_matches_validator_on_whitespace_and_bom(
    tmp_path: Path,
) -> None:
    # Pure-whitespace lines (tab / full-width space) and tab-indented comment
    # lines are skipped exactly like validate_boundary_dict_text().
    dict_file = tmp_path / "dict.txt"
    dict_file.write_text(
        "\t\n\u3000\n\t# note\n离开 7600\n", encoding="utf-8"
    )
    assert load_boundary_dict_with_freqs(dict_file) == ({"离开": 7600}, 2)

    # A UTF-8 BOM on the first data line is stripped before parsing.
    bom_file = tmp_path / "bom.txt"
    bom_file.write_bytes(b"\xef\xbb\xbf\xe7\xa6\xbb\xe5\xbc\x80 7600\n")
    assert load_boundary_dict_with_freqs(bom_file) == ({"离开": 7600}, 2)

    # In-word / in-column whitespace is still rejected.
    bad_file = tmp_path / "bad_ws.txt"
    for bad_line in ("\t离开 7600\n", "离开\t7600\n"):
        bad_file.write_text(bad_line, encoding="utf-8")
        st = bad_file.stat()
        os.utime(bad_file, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
        with pytest.raises(ValueError):
            load_boundary_dict_with_freqs(bad_file)


def test_builtin_segmenter_validates_max_word_len() -> None:
    for bad in (True, -1, 2.5):
        with pytest.raises(ValueError):
            BuiltinZhSegmenter(frozenset({"离开"}), max_word_len=bad)

    # ``0`` stays valid for an empty base dictionary.
    seg = BuiltinZhSegmenter(frozenset(), max_word_len=0)
    assert seg("离开") == [(0, 1), (1, 2)]


def test_builtin_segmenter_dag_resolves_oov_tie_by_frequency() -> None:
    seg = BuiltinZhSegmenter({"离开": 7600, "开荒": 99}, max_word_len=2)
    assert seg("离开荒湖") == [(0, 2), (2, 3), (3, 4)]
    assert seg("他去开荒") == [(0, 1), (1, 2), (2, 4)]


def test_builtin_segmenter_extra_words_protects_novel_entities_and_preserves_base_probs() -> (
    None
):
    base = {"离开": 7600, "开荒": 99}
    seg_extras = BuiltinZhSegmenter(base, max_word_len=2, extra_words=["陆开", "荒湖"])
    assert seg_extras("陆开荒年") == [(0, 2), (2, 3), (3, 4)]

    # A same-name proper noun from extra_words overrides the base frequency.
    seg_override = BuiltinZhSegmenter(base, max_word_len=2, extra_words=["开荒"])
    assert seg_override("离开荒湖") == [(0, 1), (1, 3), (3, 4)]

    # Compound proper nouns are never split back into their parts.
    for words, max_len in (({"离开": 7600}, 2), (frozenset(), 0)):
        seg = BuiltinZhSegmenter(
            words, max_len, extra_words=["青云", "剑派", "青云剑派"]
        )
        assert seg("青云剑派") == [(0, 4)]

    # An empty base dictionary still honours extra words.
    seg_only_extra = BuiltinZhSegmenter(frozenset(), 0, extra_words=["荒湖"])
    assert seg_only_extra("荒湖") == [(0, 2)]

    # Junk extra words are discarded and fall back to single characters.
    seg_junk = BuiltinZhSegmenter(frozenset(), 0, extra_words=["", "A", "单"])
    assert seg_junk("荒湖") == [(0, 1), (1, 2)]

    # An over-long base word must not leak in through a long-extra prefix.
    seg_no_leak = BuiltinZhSegmenter(
        {"超长四字": 100000, "严禁": 10},
        max_word_len=2,
        extra_words=["超长五字词"],
    )
    assert seg_no_leak("超长四字") != [(0, 4)]

    # A long proper noun is still matched as a whole.
    seg_long = BuiltinZhSegmenter(
        frozenset(), 0, extra_words=["天元大陆青云剑派"]
    )
    assert (2, 10) in seg_long("来到天元大陆青云剑派大门")

    # Adding extra words must not disturb the base probability space.
    many_extras = [f"专名{chr(0x4E00 + i)}" for i in range(200)]
    seg_without = BuiltinZhSegmenter({"甲乙": 100, "乙丙": 99}, max_word_len=2)
    seg_with = BuiltinZhSegmenter(
        {"甲乙": 100, "乙丙": 99}, max_word_len=2, extra_words=many_extras
    )
    assert seg_without("甲乙丙") == [(0, 2), (2, 3)]
    assert seg_with("甲乙丙") == [(0, 2), (2, 3)]
    assert seg_with._oov_logp == seg_without._oov_logp

    # Misuse fails fast instead of silently degrading.
    for bad_extras in ("陆开", b"ab", [123]):
        with pytest.raises(TypeError):
            BuiltinZhSegmenter(frozenset(), 0, extra_words=bad_extras)
    for bad_words in (
        {"单": 0},
        {"离开": 1.5},
        {"超长四字": True},
        {"离开": -1},
    ):
        with pytest.raises(ValueError):
            BuiltinZhSegmenter(bad_words, max_word_len=2)


def test_get_builtin_segmenter_extra_words_does_not_pollute_cache(
    tmp_path: Path,
) -> None:
    dict_file = tmp_path / "dict.txt"
    dict_file.write_text("离开 7600\n开荒 99\n", encoding="utf-8")

    s1 = get_builtin_segmenter(dict_file)
    s2 = get_builtin_segmenter(dict_file, extra_words=(w for w in ["陆开"]))
    s3 = get_builtin_segmenter(dict_file)

    assert s1 is s3
    assert s2 is not s1
    assert s1("陆开荒年") == [(0, 1), (1, 3), (3, 4)]
    assert s2("陆开荒年") == [(0, 2), (2, 3), (3, 4)]

    # Validation must happen before the file is touched.
    for bad_extras in ("陆开", [123]):
        with pytest.raises(TypeError):
            get_builtin_segmenter(
                tmp_path / "nonexistent.txt", extra_words=bad_extras
            )


def test_builtin_segmenter_single_char_freq_resolves_function_word_collision() -> (
    None
):
    # A high-frequency single char ``着`` beats the cross-boundary word
    # ``着手``, so ``手表`` is segmented correctly instead of ``着手``.
    seg_with_1char = BuiltinZhSegmenter(
        {"着": 188584, "表": 6017, "着手": 1241, "手表": 324},
        max_word_len=2,
    )
    assert seg_with_1char("盯着手表") == [(0, 1), (1, 2), (2, 4)]

    # Without the single-char frequencies the DAG prefers ``着手``.
    seg_no_1char = BuiltinZhSegmenter(
        {"着手": 1241, "手表": 324}, max_word_len=2
    )
    assert seg_no_1char("盯着手表") == [(0, 1), (1, 3), (3, 4)]

    # Pure single-char base dictionary plus a 2-char extra word still works.
    seg_extra = BuiltinZhSegmenter(
        {"着": 188584}, max_word_len=1, extra_words=["荒湖"]
    )
    assert seg_extra("着荒湖") == [(0, 1), (1, 3)]
