"""Tests for the native IME lexicon importer and cleaner (Task 13).

All fixtures are synthetic. The Sogou ``.scel`` fixtures are built byte by byte
so that every defensive branch of the parser can be exercised without shipping
binary blobs.
"""

from __future__ import annotations

import json
import re
import struct
import subprocess
import sys
from pathlib import Path

import pytest

from cfl.ac_automaton import normalize_text_1to1
from cfl.importer import (
    commit_import_to_lexicon,
    load_common_words,
    parse_csv_text,
    parse_json_terms,
    parse_plain_txt,
    parse_rime_dict_yaml,
    parse_scel_bytes,
    preview_import,
)
from cfl.models import ImportPreviewItem
from cfl.resolver import load_lexicon_file
from cfl.script_purity import check_script_purity

_REPO_ROOT = Path(__file__).resolve().parent.parent
_SCEL_MAGIC = b"\x40\x15\x00\x00"


# ---------------------------------------------------------------------------
# Synthetic Sogou .scel builder
# ---------------------------------------------------------------------------


def build_scel(
    word_groups: list[list[str]],
    *,
    pinyin_lengths: list[int],
    title: str = "测试词库",
    header_byte: int = 0x44,
    magic: bytes = _SCEL_MAGIC,
) -> bytes:
    """Build a minimal but structurally valid ``.scel`` payload."""

    buf = bytearray()
    buf += magic
    buf += bytes([header_byte])
    buf += b"CS\x01"
    buf += b"\x00" * (0x130 - len(buf))

    title_bytes = title.encode("utf-16-le")[: 0x338 - 0x130]
    buf += title_bytes
    buf += b"\x00" * (0x338 - len(buf))
    buf += b"\x00" * (0x1540 - len(buf))

    buf += struct.pack("<I", len(pinyin_lengths))
    for index, length in enumerate(pinyin_lengths):
        buf += struct.pack("<HH", index, length)
        buf += b"\x00" * length

    for words in word_groups:
        py_index = struct.pack("<H", 0)
        buf += struct.pack("<HH", len(words), len(py_index))
        buf += py_index
        for word in words:
            encoded = word.encode("utf-16-le")
            buf += struct.pack("<H", len(encoded))
            buf += encoded
            ext = b"\x00\x00"
            buf += struct.pack("<H", len(ext))
            buf += ext
    return bytes(buf)


def word_table_offset(pinyin_lengths: list[int]) -> int:
    return 0x1544 + sum(4 + length for length in pinyin_lengths)


# ---------------------------------------------------------------------------
# .scel parsing
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("header_byte", [0x00, 0x44, 0x45])
def test_scel_header_byte_variants(header_byte: int) -> None:
    data = build_scel(
        [["你好", "您好"]], pinyin_lengths=[2, 2], header_byte=header_byte
    )
    title, words = parse_scel_bytes(data)
    assert title == "测试词库"
    assert words == ["你好", "您好"]


def test_scel_standard_offset_2628() -> None:
    lengths = [2] * 412 + [1848]
    assert word_table_offset(lengths) == 0x2628
    data = build_scel([["世界"]], pinyin_lengths=lengths)
    title, words = parse_scel_bytes(data)
    assert title == "测试词库"
    assert words == ["世界"]


@pytest.mark.parametrize("count", [5, 500])
def test_scel_nonstandard_offsets(count: int) -> None:
    lengths = [2] * count
    offset = word_table_offset(lengths)
    assert offset != 0x2628
    data = build_scel([["词条甲"]], pinyin_lengths=lengths)
    _title, words = parse_scel_bytes(data)
    assert words == ["词条甲"]


def test_scel_multi_word_groups_and_title() -> None:
    data = build_scel(
        [["你好", "您好", "你们好"], ["再见"], ["谢谢", "多谢"]],
        pinyin_lengths=[2, 2, 2],
        title="我的输入法词库",
    )
    title, words = parse_scel_bytes(data)
    assert title == "我的输入法词库"
    assert words == ["你好", "您好", "你们好", "再见", "谢谢", "多谢"]


def test_scel_rejects_wrong_magic() -> None:
    data = build_scel([["词"]], pinyin_lengths=[2], magic=b"\x00\x00\x00\x00")
    with pytest.raises(ValueError):
        parse_scel_bytes(data)


def test_scel_rejects_bad_header_byte() -> None:
    data = build_scel([["词"]], pinyin_lengths=[2], header_byte=0x99)
    with pytest.raises(ValueError):
        parse_scel_bytes(data)


def test_scel_rejects_bad_format_marker() -> None:
    data = bytearray(build_scel([["词"]], pinyin_lengths=[2]))
    data[5] = ord("X")
    with pytest.raises(ValueError):
        parse_scel_bytes(bytes(data))


def test_scel_rejects_truncated_header() -> None:
    with pytest.raises(ValueError):
        parse_scel_bytes(_SCEL_MAGIC + b"\x44CS\x01")


def test_scel_rejects_zero_pinyin_count() -> None:
    data = build_scel([], pinyin_lengths=[])
    with pytest.raises(ValueError):
        parse_scel_bytes(data)


def test_scel_rejects_huge_pinyin_count() -> None:
    data = bytearray(build_scel([["词"]], pinyin_lengths=[2]))
    struct.pack_into("<I", data, 0x1540, 20001)
    with pytest.raises(ValueError):
        parse_scel_bytes(bytes(data))


def test_scel_rejects_truncated_pinyin_header() -> None:
    data = build_scel([["词"]], pinyin_lengths=[2])[: 0x1544 + 3]
    with pytest.raises(ValueError):
        parse_scel_bytes(data)


def test_scel_rejects_odd_pinyin_length() -> None:
    data = bytearray(build_scel([["词"]], pinyin_lengths=[2]))
    struct.pack_into("<H", data, 0x1544 + 2, 3)
    with pytest.raises(ValueError):
        parse_scel_bytes(bytes(data))


def test_scel_rejects_truncated_pinyin_payload() -> None:
    data = build_scel([["词"]], pinyin_lengths=[2])[: 0x1544 + 5]
    with pytest.raises(ValueError):
        parse_scel_bytes(data)


def test_scel_rejects_odd_word_length() -> None:
    lengths = [2]
    data = bytearray(build_scel([["你好"]], pinyin_lengths=lengths))
    offset = word_table_offset(lengths)
    struct.pack_into("<H", data, offset + 6, 3)
    with pytest.raises(ValueError):
        parse_scel_bytes(bytes(data))


def test_scel_rejects_truncated_word_payload() -> None:
    lengths = [2]
    full = build_scel([["你好"]], pinyin_lengths=lengths)
    offset = word_table_offset(lengths)
    truncated = full[: offset + 6 + 2]
    with pytest.raises(ValueError):
        parse_scel_bytes(truncated)


def test_scel_rejects_truncated_extension_payload() -> None:
    lengths = [2]
    data = bytearray(build_scel([["你好"]], pinyin_lengths=lengths))
    offset = word_table_offset(lengths)
    word_bytes_len = len("你好".encode("utf-16-le"))
    ext_len_at = offset + 6 + 2 + word_bytes_len
    struct.pack_into("<H", data, ext_len_at, 999)
    with pytest.raises(ValueError):
        parse_scel_bytes(bytes(data))


def test_scel_rejects_oversized_payload() -> None:
    with pytest.raises(ValueError):
        parse_scel_bytes(b"\x00" * 10, max_bytes=5)


# ---------------------------------------------------------------------------
# Text formats
# ---------------------------------------------------------------------------


def test_parse_rime_dict_yaml_with_delimiter() -> None:
    text = (
        "# Rime dictionary\n"
        "---\n"
        "name: luna_pinyin\n"
        "version: '1.0'\n"
        "...\n"
        "你好\tn i hao\t100\n"
        "世界\tshi jie\t50\n"
        "# comment\n"
        "\n"
    )
    assert parse_rime_dict_yaml(text) == ["你好", "世界"]


def test_parse_rime_dict_yaml_without_delimiter_skips_metadata() -> None:
    text = (
        "name: my_dict\n"
        "sort: by_weight\n"
        "use_preset_vocabulary: true\n"
        "你好\tn i\n"
        "世界\tshi jie\n"
    )
    assert parse_rime_dict_yaml(text) == ["你好", "世界"]


def test_parse_plain_txt_variants() -> None:
    text = "# header\n词语甲\n词语乙\t类别A\n词语丙,类别B\n\n"
    assert parse_plain_txt(text) == [
        ("词语甲", ""),
        ("词语乙", "类别A"),
        ("词语丙", "类别B"),
    ]


def test_parse_csv_text_skips_header_and_comments() -> None:
    text = "term,category\n词语甲,类别A\n词语乙\n#ignored,x\n词语丙,类别C\n"
    assert parse_csv_text(text) == [
        ("词语甲", "类别A"),
        ("词语乙", ""),
        ("词语丙", "类别C"),
    ]


def test_parse_csv_text_chinese_header() -> None:
    text = "词条,分类\n词语甲,类别A\n"
    assert parse_csv_text(text) == [("词语甲", "类别A")]


def test_parse_json_terms_list_of_strings() -> None:
    assert parse_json_terms('["词甲", "词乙"]') == [("词甲", ""), ("词乙", "")]


def test_parse_json_terms_list_of_objects() -> None:
    text = '[{"term": "词甲", "category": "类A"}, {"term": "词乙"}]'
    assert parse_json_terms(text) == [("词甲", "类A"), ("词乙", "")]


def test_parse_json_terms_lexicon_object() -> None:
    text = '{"entries": ["词甲", {"term": "词乙", "category": "类B"}]}'
    assert parse_json_terms(text) == [("词甲", ""), ("词乙", "类B")]


@pytest.mark.parametrize("bad", ['{"foo": []}', "42", '"just a string"'])
def test_parse_json_terms_rejects_unsupported(bad: str) -> None:
    with pytest.raises(ValueError):
        parse_json_terms(bad)


# ---------------------------------------------------------------------------
# Common word list
# ---------------------------------------------------------------------------


def test_common_words_file_header_and_size() -> None:
    path = _REPO_ROOT / "common" / "common_words_zh.txt"
    first_line = path.read_text(encoding="utf-8").splitlines()[0]
    assert first_line == "# version: 1.1.0"
    words = load_common_words()
    assert 3000 <= len(words) <= 5000
    assert "时候" in words
    assert "朋友" in words


def test_common_words_zero_overlap_and_script_purity() -> None:
    path = _REPO_ROOT / "common" / "common_words_zh.txt"
    words = [
        line
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]

    for line in words:
        assert line == line.strip()
        assert re.fullmatch(r"[\u4e00-\u9fff]{2,4}", line), line

    assert len({normalize_text_1to1(w) for w in words}) == len(words)
    assert check_script_purity("\n".join(words), mode="zh-Hans") == []

    literal_terms: set[str] = set()
    lexicon_paths = sorted((_REPO_ROOT / "lexicons").glob("*.json"))
    assert len(lexicon_paths) == 8
    for lexicon_path in lexicon_paths:
        data = json.loads(lexicon_path.read_text(encoding="utf-8"))
        for entry in data["entries"]:
            if entry.get("match_mode", "literal") != "literal":
                continue
            literal_terms.add(normalize_text_1to1(entry["term"]))

    assert {normalize_text_1to1(w) for w in words}.isdisjoint(literal_terms)

    forbidden_markers = {
        "手机",
        "电话",
        "地铁",
        "自行车",
        "高铁",
        "总裁",
        "客栈",
        "师兄",
        "丹药",
        "副本",
    }
    assert forbidden_markers.isdisjoint(words)


# ---------------------------------------------------------------------------
# preview_import
# ---------------------------------------------------------------------------


def test_preview_dedup_existing_inbatch_and_normalized() -> None:
    result = preview_import(
        ["世界", "世界", "ＡＢＣ"],
        existing_terms=["ABC"],
        common_words=set(),
    )
    assert [item.term for item in result.kept] == ["世界"]
    duplicates = {item.term for item in result.duplicates}
    assert duplicates == {"世界", "ＡＢＣ"}


def test_preview_filters() -> None:
    result = preview_import(
        ["", "   ", "人", "12345", "！？。", "一二三四五六七八九十甲乙丙"],
        common_words=set(),
    )
    reasons = [item.reason for item in result.filtered]
    assert reasons == [
        "empty",
        "empty",
        "single_char",
        "pure_digits",
        "pure_punctuation",
        "too_long",
    ]


def test_preview_max_len_override() -> None:
    result = preview_import(["四字词条"], common_words=set(), max_len=3)
    assert result.filtered[0].reason == "too_long"


def test_preview_common_word_flagging() -> None:
    result = preview_import(["时候"], common_words={"时候"})
    assert not result.kept
    assert len(result.common_flagged) == 1
    item = result.common_flagged[0]
    assert item.status == "common_word"
    assert item.reason == "common_word"


def test_preview_counts_total_raw() -> None:
    result = preview_import(["甲词", "人", "时候"], common_words={"时候"})
    assert result.total_raw == 3
    assert len(result.kept) == 1


# ---------------------------------------------------------------------------
# commit_import_to_lexicon
# ---------------------------------------------------------------------------


def test_commit_creates_spec_json(tmp_path: Path) -> None:
    out = tmp_path / "lexicons" / "custom.json"
    items = [
        ImportPreviewItem(term="词语甲", category="类A", status="keep"),
        ImportPreviewItem(term="词语乙", status="keep"),
    ]
    added = commit_import_to_lexicon(
        out, items, lexicon_key="lexicon:custom", name="自定义词库"
    )
    assert added == 2

    raw = json.loads(out.read_text(encoding="utf-8"))
    assert raw["schema_version"] == "1.0"
    assert raw["version"] == "1.0.0"
    assert raw["lexicon_key"] == "lexicon:custom"
    assert raw["lexicon_type"] == "domain"
    assert "level" not in json.dumps(raw)
    assert all("level" not in entry for entry in raw["entries"])

    pack = load_lexicon_file(out)
    assert [entry.term for entry in pack.entries] == ["词语甲", "词语乙"]

    text = out.read_text(encoding="utf-8")
    assert "词语甲" in text  # ensure_ascii=False
    assert text.endswith("\n")


def test_commit_merges_without_duplicating(tmp_path: Path) -> None:
    out = tmp_path / "merge.json"
    first = [
        ImportPreviewItem(term="词语甲", status="keep"),
        ImportPreviewItem(term="词语乙", status="keep"),
    ]
    assert (
        commit_import_to_lexicon(
            out, first, lexicon_key="lexicon:merge", name="Merge"
        )
        == 2
    )

    second = [
        ImportPreviewItem(term="词语乙", status="keep"),
        ImportPreviewItem(term="词语丙", status="keep"),
    ]
    assert (
        commit_import_to_lexicon(
            out, second, lexicon_key="lexicon:merge", name="Merge"
        )
        == 1
    )
    pack = load_lexicon_file(out)
    assert [entry.term for entry in pack.entries] == ["词语甲", "词语乙", "词语丙"]


def test_commit_respects_include_common(tmp_path: Path) -> None:
    common_item = [ImportPreviewItem(term="时候", status="common_word")]

    without = tmp_path / "without.json"
    assert (
        commit_import_to_lexicon(
            without, common_item, lexicon_key="lexicon:c1", name="C1"
        )
        == 0
    )

    with_common = tmp_path / "with.json"
    assert (
        commit_import_to_lexicon(
            with_common,
            common_item,
            lexicon_key="lexicon:c2",
            name="C2",
            include_common=True,
        )
        == 1
    )


def test_commit_dedupes_by_normalized_term(tmp_path: Path) -> None:
    out = tmp_path / "norm.json"
    assert (
        commit_import_to_lexicon(
            out,
            [ImportPreviewItem(term="ABC", status="keep")],
            lexicon_key="lexicon:norm",
            name="Norm",
        )
        == 1
    )
    assert (
        commit_import_to_lexicon(
            out,
            [ImportPreviewItem(term="abc", status="keep")],
            lexicon_key="lexicon:norm",
            name="Norm",
        )
        == 0
    )


def test_commit_accepts_plain_strings(tmp_path: Path) -> None:
    out = tmp_path / "plain.json"
    assert (
        commit_import_to_lexicon(
            out, ["词语丁"], lexicon_key="lexicon:plain", name="Plain"
        )
        == 1
    )
    pack = load_lexicon_file(out)
    assert pack.entries[0].term == "词语丁"
    assert pack.entries[0].category == "导入词条"


# ---------------------------------------------------------------------------
# CLI smoke tests
# ---------------------------------------------------------------------------


def _run_cli(args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(_REPO_ROOT / "tools" / "import_ime.py"), *args],
        cwd=_REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


def test_cli_preview_json(tmp_path: Path) -> None:
    source = tmp_path / "words.txt"
    source.write_text("词语甲\n词语乙\n人\n123\n！！！\n", encoding="utf-8")

    proc = _run_cli([str(source), "--preview", "--json"])
    assert proc.returncode == 0, proc.stderr
    payload = json.loads(proc.stdout)
    assert payload["counts"]["kept"] == 2
    assert payload["counts"]["filtered"] == 3
    assert {item["term"] for item in payload["kept"]} == {"词语甲", "词语乙"}


def test_cli_commits_output(tmp_path: Path) -> None:
    source = tmp_path / "words.txt"
    source.write_text("词语甲\n词语乙\n人\n", encoding="utf-8")
    out = tmp_path / "out.json"

    proc = _run_cli(
        [
            str(source),
            "--output",
            str(out),
            "--lexicon-key",
            "lexicon:cli",
            "--name",
            "CLI 词库",
        ]
    )
    assert proc.returncode == 0, proc.stderr
    pack = load_lexicon_file(out)
    assert [entry.term for entry in pack.entries] == ["词语甲", "词语乙"]
    assert pack.lexicon_key == "lexicon:cli"


def test_cli_missing_file_exits_2(tmp_path: Path) -> None:
    proc = _run_cli([str(tmp_path / "does-not-exist.txt"), "--preview"])
    assert proc.returncode == 2
