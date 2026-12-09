"""Tests for ``cfl.validator`` and ``cfl.manifest`` plus their CLI wrappers.

The validator tests use small synthetic repositories under ``tmp_path`` so each
failure mode is isolated; the manifest tests exercise both the shipped
repository and temporary copies for determinism/tamper detection.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path, PurePosixPath

import pytest

from cfl.manifest import (
    AssetDiff,
    build_manifest,
    check_manifest,
    diff_manifest,
    parse_common_words_meta,
    resolve_safe_path,
    sha256_file,
    validate_manifest_relpath,
    write_manifest,
)
from cfl.validator import (
    validate_asset_bytes,
    validate_boundary_dict_text,
    validate_common_words_text,
    validate_lexicon_data,
    validate_repository,
    validate_rule_data,
    validate_script_purity_document,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
HEX64 = re.compile(r"^[0-9a-f]{64}$")
ISO_UTC = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")


# ---------------------------------------------------------------------------
# Fixture helpers
# ---------------------------------------------------------------------------


def valid_script_purity(**overrides: object) -> dict[str, object]:
    data: dict[str, object] = {
        "schema_version": "1.0",
        "version": "1.0.0",
        "strict_pairs": {},
        "trad_only_to_simp": {},
        "fold_only_trad_to_simp": {},
        "simp_only_to_trad_candidates": {},
    }
    data.update(overrides)
    return data


def valid_lexicon(
    key: str = "lexicon:base",
    lexicon_type: str = "domain",
    entries: list[dict[str, object]] | None = None,
) -> dict[str, object]:
    if entries is None:
        entries = [
            {
                "term": "基础词",
                "match_mode": "literal",
                "min_occurrences": 1,
                "enabled": True,
            }
        ]
    return {
        "schema_version": "1.0",
        "version": "1.0.0",
        "lexicon_key": key,
        "lexicon_type": lexicon_type,
        "name": "测试词库",
        "exemptions": [],
        "entries": entries,
    }


def valid_rule(
    rule_key: str = "rule:base",
    ban_refs: list[object] | None = None,
    allow_refs: list[object] | None = None,
    extra_terms: list[object] | None = None,
    scale_patterns: list[object] | None = None,
) -> dict[str, object]:
    if ban_refs is None:
        ban_refs = [{"lexicon_key": "lexicon:base", "mode": "hard_ban"}]
    return {
        "schema_version": "1.0",
        "version": "1.0.0",
        "rule_key": rule_key,
        "name": "测试规则",
        "match_genres": ["测试"],
        "ban_refs": ban_refs,
        "allow_refs": [] if allow_refs is None else allow_refs,
        "extra_terms": [] if extra_terms is None else extra_terms,
        "scale_patterns": (
            [] if scale_patterns is None else scale_patterns
        ),
    }


def make_repo(
    tmp_path: Path,
    *,
    lexicons: dict[str, dict[str, object]] | None = None,
    rules: dict[str, dict[str, object]] | None = None,
    script_purity: dict[str, object] | None = None,
    common_words: str | None = None,
    boundary_dict: str | None = None,
) -> Path:
    root = tmp_path / "repo"
    (root / "lexicons").mkdir(parents=True)
    (root / "rules").mkdir(parents=True)
    (root / "common").mkdir(parents=True)

    if lexicons is None:
        lexicons = {"base": valid_lexicon()}
    if rules is None:
        rules = {"base": valid_rule()}

    for name, data in lexicons.items():
        (root / "lexicons" / f"{name}.json").write_text(
            json.dumps(data, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    for name, data in rules.items():
        (root / "rules" / f"{name}.json").write_text(
            json.dumps(data, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    purity = script_purity if script_purity is not None else valid_script_purity()
    (root / "common" / "script_purity.json").write_text(
        json.dumps(purity, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    if common_words is not None:
        (root / "common" / "common_words_zh.txt").write_text(
            common_words, encoding="utf-8"
        )
    if boundary_dict is not None:
        (root / "common" / "zh_boundary_dict.txt").write_text(
            boundary_dict, encoding="utf-8"
        )
    return root


def has_error(errors: list[str], *needles: str) -> bool:
    return any(all(needle in error for needle in needles) for error in errors)


def copy_shipped_repo(tmp_path: Path) -> Path:
    dest = tmp_path / "copy"
    shutil.copytree(REPO_ROOT / "lexicons", dest / "lexicons")
    shutil.copytree(REPO_ROOT / "rules", dest / "rules")
    (dest / "common").mkdir()
    shutil.copy2(
        REPO_ROOT / "common" / "script_purity.json",
        dest / "common" / "script_purity.json",
    )
    shutil.copy2(
        REPO_ROOT / "common" / "common_words_zh.txt",
        dest / "common" / "common_words_zh.txt",
    )
    boundary_src = REPO_ROOT / "common" / "zh_boundary_dict.txt"
    if boundary_src.is_file():
        shutil.copy2(boundary_src, dest / "common" / "zh_boundary_dict.txt")
    return dest


def write_json(path: Path, data: object) -> None:
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


# ---------------------------------------------------------------------------
# Validator: happy path
# ---------------------------------------------------------------------------


def test_real_repository_is_valid() -> None:
    errors, warnings = validate_repository(REPO_ROOT)
    assert errors == []
    assert warnings == []


def test_valid_synthetic_repository(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    errors, warnings = validate_repository(root)
    assert errors == []
    assert warnings == []


# ---------------------------------------------------------------------------
# Validator: negative lexicon/rules cases
# ---------------------------------------------------------------------------


def test_missing_lexicon_reference(tmp_path: Path) -> None:
    rules = {
        "bad": valid_rule(
            ban_refs=[{"lexicon_key": "lexicon:missing", "mode": "hard_ban"}],
            allow_refs=["lexicon:missing"],
        )
    }
    root = make_repo(tmp_path, rules=rules)
    errors, _ = validate_repository(root)
    assert has_error(errors, "unknown lexicon reference", "lexicon:missing")


def test_rule_reference_rejected(tmp_path: Path) -> None:
    rules = {
        "bad": valid_rule(
            ban_refs=[{"lexicon_key": "rule:base", "mode": "hard_ban"}],
            allow_refs=["rule:base"],
        )
    }
    root = make_repo(tmp_path, rules=rules)
    errors, _ = validate_repository(root)
    assert has_error(errors, "must start with 'lexicon:'", "rule:base")


def test_warning_lexicon_reference_rejected(tmp_path: Path) -> None:
    lexicons = {
        "base": valid_lexicon(),
        "warn": valid_lexicon(
            key="lexicon:warn", lexicon_type="warning"
        ),
    }
    rules = {
        "bad": valid_rule(
            ban_refs=[{"lexicon_key": "lexicon:warn", "mode": "hard_ban"}],
            allow_refs=["lexicon:warn"],
        )
    }
    root = make_repo(tmp_path, lexicons=lexicons, rules=rules)
    errors, _ = validate_repository(root)
    assert has_error(errors, "must be a domain lexicon", "lexicon:warn")


def test_common_words_overlap_with_lexicon_rejected(tmp_path: Path) -> None:
    root = make_repo(
        tmp_path,
        common_words="# version: 1.0.0\n基础词\n",
    )
    errors, _ = validate_repository(root)
    assert has_error(errors, "基础词", "overlap")
    assert has_error(errors, "基础词", "lexicon:base")

    warning_entries = [
        {
            "term": "测试预警词",
            "match_mode": "literal",
            "min_occurrences": 1,
            "enabled": True,
        }
    ]
    lexicons = {
        "base": valid_lexicon(),
        "warn": valid_lexicon(
            key="lexicon:warn",
            lexicon_type="warning",
            entries=warning_entries,
        ),
    }
    warning_root = make_repo(
        tmp_path / "warning",
        lexicons=lexicons,
        common_words="# version: 1.0.0\n测试预警词\n",
    )
    warning_errors, _ = validate_repository(warning_root)
    assert has_error(warning_errors, "测试预警词", "overlap")
    assert has_error(warning_errors, "测试预警词", "lexicon:warn")


def test_level_field_on_domain_entry_rejected(tmp_path: Path) -> None:
    entries = [
        {
            "term": "基础词",
            "match_mode": "literal",
            "min_occurrences": 1,
            "level": "high",
        }
    ]
    root = make_repo(
        tmp_path, lexicons={"base": valid_lexicon(entries=entries)}
    )
    errors, _ = validate_repository(root)
    assert has_error(errors, "level")


def test_invalid_ban_ref_mode_rejected(tmp_path: Path) -> None:
    rules = {
        "bad": valid_rule(
            ban_refs=[
                {"lexicon_key": "lexicon:base", "mode": "soft_ban"}
            ]
        )
    }
    root = make_repo(tmp_path, rules=rules)
    errors, _ = validate_repository(root)
    assert has_error(errors, "mode must be one of", "soft_ban")


def test_uncompilable_regex_entry_and_scale_pattern(tmp_path: Path) -> None:
    entries = [
        {
            "term": "(",
            "match_mode": "regex",
            "min_occurrences": 1,
        }
    ]
    rules = {
        "bad": valid_rule(scale_patterns=[{"term": "("}])
    }
    root = make_repo(
        tmp_path,
        lexicons={"base": valid_lexicon(entries=entries)},
        rules=rules,
    )
    errors, _ = validate_repository(root)
    regex_errors = [e for e in errors if "invalid regular expression" in e]
    assert len(regex_errors) >= 2, errors


def test_empty_and_whitespace_padded_terms_rejected(tmp_path: Path) -> None:
    entries = [
        {"term": "", "match_mode": "literal"},
        {"term": " leading", "match_mode": "literal"},
        {"term": "trailing ", "match_mode": "literal"},
    ]
    root = make_repo(
        tmp_path, lexicons={"base": valid_lexicon(entries=entries)}
    )
    errors, _ = validate_repository(root)
    assert has_error(errors, "term must be a non-empty string")
    assert has_error(errors, "leading or trailing whitespace")


def test_normalized_duplicate_terms_in_one_lexicon(tmp_path: Path) -> None:
    entries = [
        {"term": "KPI", "match_mode": "literal", "min_occurrences": 1},
        {"term": "ｋｐｉ", "match_mode": "literal", "min_occurrences": 1},
    ]
    root = make_repo(
        tmp_path, lexicons={"base": valid_lexicon(entries=entries)}
    )
    errors, _ = validate_repository(root)
    assert has_error(errors, "duplicate literal term")


def test_min_occurrences_must_be_positive_int_not_bool(
    tmp_path: Path,
) -> None:
    entries = [
        {"term": "甲", "match_mode": "literal", "min_occurrences": 0},
        {"term": "乙", "match_mode": "literal", "min_occurrences": True},
    ]
    root = make_repo(
        tmp_path, lexicons={"base": valid_lexicon(entries=entries)}
    )
    errors, _ = validate_repository(root)
    occurrences_errors = [
        e for e in errors if "min_occurrences" in e
    ]
    assert len(occurrences_errors) >= 2, errors


def test_script_purity_invariant_violation(tmp_path: Path) -> None:
    purity = valid_script_purity(strict_pairs={"A": "A"})
    root = make_repo(tmp_path, script_purity=purity)
    errors, _ = validate_repository(root)
    assert has_error(errors, "must not map to itself")


def test_missing_script_purity_file_rejected(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    (root / "common" / "script_purity.json").unlink()
    errors, _ = validate_repository(root)
    assert has_error(errors, "missing required script purity file")


def test_validate_boundary_dict_text_rules() -> None:
    assert (
        validate_boundary_dict_text(
            "# version: 1.0.0\n严禁\n地方\n地方官\n"
        )
        == []
    )

    assert validate_boundary_dict_text(123)
    assert validate_boundary_dict_text("")
    assert validate_boundary_dict_text("# version: 1.0.0\n\n")

    assert validate_boundary_dict_text("# version: 1.1.0\n禁\n") == []
    assert (
        validate_boundary_dict_text("# version: 1.1.0\n着 188584\n手表 324\n")
        == []
    )
    assert validate_boundary_dict_text("# version: 1.0.0\n狂风暴雨\n")
    assert validate_boundary_dict_text("# version: 1.0.0\n5G\n")
    assert validate_boundary_dict_text("# version: 1.0.0\n 严禁\n")
    assert validate_boundary_dict_text("# version: 1.0.0\n严禁 \n")
    assert validate_boundary_dict_text("# version: 1.0.0\n严禁\n严禁\n")

    assert (
        validate_boundary_dict_text(
            "# version: 1.1.0\n离开 7600\n开荒 99\n地方官 12\n"
        )
        == []
    )
    assert (
        validate_boundary_dict_text(
            "# version: 1.1.0\n离开 7600\n严禁\n"
        )
        == []
    )
    assert validate_boundary_dict_text("# version: 1.1.0\n离开 0\n")
    assert validate_boundary_dict_text("# version: 1.1.0\n离开 007\n")
    assert validate_boundary_dict_text("# version: 1.1.0\n离开 -3\n")
    assert validate_boundary_dict_text("# version: 1.1.0\n离开 1.5\n")
    assert validate_boundary_dict_text("# version: 1.1.0\n离开 abc\n")
    assert validate_boundary_dict_text("# version: 1.1.0\n离开  7600\n")
    assert validate_boundary_dict_text("# version: 1.1.0\n离开\t7600\n")
    assert validate_boundary_dict_text("# version: 1.1.0\n离开\u30007600\n")
    assert validate_boundary_dict_text("# version: 1.1.0\n离开\u2028地方\n")
    assert validate_boundary_dict_text("# version: 1.1.0\n离开 7600 extra\n")
    assert validate_boundary_dict_text("# version: 1.1.0\n离开 7600\n离开 10\n")


def test_boundary_dict_allows_domain_lexicon_overlap(tmp_path: Path) -> None:
    root = make_repo(
        tmp_path,
        lexicons={
            "base": valid_lexicon(
                entries=[
                    {
                        "term": "禁地",
                        "match_mode": "literal",
                        "min_occurrences": 1,
                        "enabled": True,
                    }
                ]
            )
        },
        boundary_dict="# version: 1.0.0\n严禁\n禁地\n",
    )
    assert validate_repository(root) == ([], [])

    bad_root = make_repo(
        tmp_path / "bad",
        boundary_dict="# version: 1.0.0\n狂风暴雨\n",
    )
    errors, _ = validate_repository(bad_root)
    assert errors


# ---------------------------------------------------------------------------
# Validator: cross-lexicon overlap is only a warning
# ---------------------------------------------------------------------------


def test_cross_lexicon_overlap_is_warning_not_error(tmp_path: Path) -> None:
    lexicons = {
        "a": valid_lexicon(
            key="lexicon:a",
            entries=[
                {"term": "KPI", "match_mode": "literal", "min_occurrences": 1}
            ],
        ),
        "b": valid_lexicon(
            key="lexicon:b",
            entries=[
                {"term": "kpi", "match_mode": "literal", "min_occurrences": 1}
            ],
        ),
    }
    rules = {
        "base": valid_rule(
            ban_refs=[{"lexicon_key": "lexicon:a", "mode": "hard_ban"}]
        )
    }
    root = make_repo(tmp_path, lexicons=lexicons, rules=rules)
    errors, warnings = validate_repository(root)
    assert errors == []
    assert len(warnings) == 1, warnings
    warning = warnings[0]
    assert "cross-lexicon overlap" in warning
    assert "lexicon:a" in warning and "lexicon:b" in warning


# ---------------------------------------------------------------------------
# Manifest: real repository
# ---------------------------------------------------------------------------


def test_real_manifest_schema_and_hashes() -> None:
    manifest = build_manifest(REPO_ROOT)

    assert list(manifest) == [
        "schema_version",
        "package_version",
        "generated_at",
        "lexicons",
        "rules",
        "common",
    ]
    assert manifest["schema_version"] == "1.0"
    assert manifest["package_version"] == "1.0.0"
    assert ISO_UTC.match(manifest["generated_at"])

    lexicons = manifest["lexicons"]
    assert list(lexicons) == sorted(lexicons)
    expected_lexicon_keys = set()
    for path in sorted((REPO_ROOT / "lexicons").glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        expected_lexicon_keys.add(data["lexicon_key"])
        entry = lexicons[data["lexicon_key"]]
        assert entry["path"] == path.relative_to(REPO_ROOT).as_posix()
        assert entry["version"] == data["version"]
        assert entry["lexicon_type"] == data["lexicon_type"]
        assert entry["name"] == data["name"]
        assert entry["term_count"] == len(data["entries"])
        assert HEX64.match(entry["sha256"])
        assert entry["sha256"] == sha256_file(path)
    assert set(lexicons) == expected_lexicon_keys

    rules = manifest["rules"]
    assert list(rules) == sorted(rules)
    expected_rule_keys = set()
    for path in sorted((REPO_ROOT / "rules").glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        expected_rule_keys.add(data["rule_key"])
        entry = rules[data["rule_key"]]
        assert entry["path"] == path.relative_to(REPO_ROOT).as_posix()
        assert entry["version"] == data["version"]
        assert entry["name"] == data["name"]
        assert entry["ref_count"] == len(data["ban_refs"]) + len(
            data["allow_refs"]
        )
        assert HEX64.match(entry["sha256"])
        assert entry["sha256"] == sha256_file(path)
    assert set(rules) == expected_rule_keys


def test_real_manifest_common_assets() -> None:
    manifest = build_manifest(REPO_ROOT)
    common = manifest["common"]

    purity_path = REPO_ROOT / "common" / "script_purity.json"
    purity_data = json.loads(purity_path.read_text(encoding="utf-8"))
    purity = common["script_purity"]
    assert purity["path"] == "common/script_purity.json"
    assert purity["version"] == purity_data["version"]
    assert purity["strict_pair_count"] == len(purity_data["strict_pairs"])
    assert purity["trad_only_count"] == len(
        purity_data["trad_only_to_simp"]
    )
    assert purity["fold_only_count"] == len(
        purity_data["fold_only_trad_to_simp"]
    )
    assert purity["simp_only_count"] == len(
        purity_data["simp_only_to_trad_candidates"]
    )
    assert purity["total_fold_count"] == (
        purity["strict_pair_count"]
        + purity["trad_only_count"]
        + purity["fold_only_count"]
    )
    assert HEX64.match(purity["sha256"])
    assert purity["sha256"] == sha256_file(purity_path)

    words_path = REPO_ROOT / "common" / "common_words_zh.txt"
    version, word_count = parse_common_words_meta(words_path, "0.0.0")
    words = common["common_words_zh"]
    assert words["path"] == "common/common_words_zh.txt"
    assert words["version"] == version
    assert words["version"] == "1.1.0"
    assert words["word_count"] == word_count
    assert HEX64.match(words["sha256"])
    assert words["sha256"] == sha256_file(words_path)

    bdict_path = REPO_ROOT / "common" / "zh_boundary_dict.txt"
    b_version, b_word_count = parse_common_words_meta(bdict_path, "0.0.0")
    bdict = common["zh_boundary_dict"]
    assert bdict["path"] == "common/zh_boundary_dict.txt"
    assert bdict["version"] == b_version == "1.1.0"
    assert bdict["word_count"] == b_word_count
    assert bdict["word_count"] >= 30000
    assert HEX64.match(bdict["sha256"])
    assert bdict["sha256"] == sha256_file(bdict_path)

    assert list(common) == [
        "script_purity",
        "common_words_zh",
        "zh_boundary_dict",
    ]


def test_build_boundary_dict_select_and_render_validate() -> None:
    from tools.build_boundary_dict import (
        DEFAULT_VERSION,
        _parse_word_frequencies,
        _render,
        _select_top_words,
    )

    assert DEFAULT_VERSION == "1.1.0"

    _, parsed, eligible = _parse_word_frequencies(
        "甲甲 inf\n乙乙 nan\n丙丙 0\n丁丁 -5\n离开 7600\n"
    )
    assert parsed == {"离开": 7600}
    assert eligible == 1

    rows = _select_top_words({"离开": 7600, "开荒": 99, "严禁": 0, "地方": 120}, 3)
    assert rows == [("地方", 120), ("开荒", 99), ("离开", 7600)]

    zero_rows = _select_top_words({"严禁": 0, "地方": -5}, 2)
    assert zero_rows == [("严禁", 1), ("地方", 1)]

    rendered = _render(
        rows,
        version=DEFAULT_VERSION,
        source="https://example.invalid/dict.txt",
        date="2026-12-08",
        top=3,
    )
    assert "# version: 1.1.0" in rendered
    assert "# format: word freq" in rendered
    assert "离开 7600" in rendered
    assert validate_boundary_dict_text(rendered) == []

    # Single-character words are kept unconditionally; only 2-3 char words
    # are truncated to ``top`` by frequency.
    mixed_rows = _select_top_words(
        {"着": 188584, "离开": 7600, "开荒": 99, "严禁": 0, "地方": 120}, 3
    )
    assert mixed_rows == [
        ("地方", 120),
        ("开荒", 99),
        ("着", 188584),
        ("离开", 7600),
    ]

    mixed_rendered = _render(
        mixed_rows,
        version=DEFAULT_VERSION,
        source="https://example.invalid/dict.txt",
        date="2026-12-08",
        top=3,
    )
    assert (
        "# filter: pure CJK all 1-char + top 3 2-3 char by frequency"
        in mixed_rendered
    )
    assert validate_boundary_dict_text(mixed_rendered) == []


def test_real_manifest_check_passes() -> None:
    assert check_manifest(REPO_ROOT) == []


# ---------------------------------------------------------------------------
# Manifest: determinism, generated_at and drift detection
# ---------------------------------------------------------------------------


def test_write_manifest_is_byte_identical_and_preserves_generated_at(
    tmp_path: Path,
) -> None:
    root = copy_shipped_repo(tmp_path)

    first_path = write_manifest(root)
    first_bytes = first_path.read_bytes()

    second_path = write_manifest(root)
    second_bytes = second_path.read_bytes()
    assert first_bytes == second_bytes

    manifest = json.loads(second_bytes.decode("utf-8"))
    original_generated_at = manifest["generated_at"]
    assert ISO_UTC.match(original_generated_at)

    # Force a distinct old timestamp and confirm the next write keeps it.
    manifest["generated_at"] = "2000-01-01T00:00:00Z"
    write_json(first_path, manifest)
    old_bytes = first_path.read_bytes()

    write_manifest(root)
    preserved_bytes = first_path.read_bytes()
    assert preserved_bytes == old_bytes
    preserved = json.loads(preserved_bytes.decode("utf-8"))
    assert preserved["generated_at"] == "2000-01-01T00:00:00Z"


def test_check_manifest_ignores_generated_at(tmp_path: Path) -> None:
    root = copy_shipped_repo(tmp_path)
    path = write_manifest(root)

    manifest = json.loads(path.read_text(encoding="utf-8"))
    manifest["generated_at"] = "1999-12-31T23:59:59Z"
    write_json(path, manifest)

    assert check_manifest(root) == []


def test_check_manifest_detects_tampered_hash_and_count(
    tmp_path: Path,
) -> None:
    root = copy_shipped_repo(tmp_path)
    path = write_manifest(root)

    manifest = json.loads(path.read_text(encoding="utf-8"))
    first_key = sorted(manifest["lexicons"])[0]
    manifest["lexicons"][first_key]["sha256"] = "0" * 64
    write_json(path, manifest)
    hash_diffs = check_manifest(root)
    assert hash_diffs
    assert any("sha256" in diff for diff in hash_diffs)

    manifest = json.loads(path.read_text(encoding="utf-8"))
    manifest["lexicons"][first_key]["term_count"] += 1
    write_json(path, manifest)
    count_diffs = check_manifest(root)
    assert count_diffs
    assert any("term_count" in diff for diff in count_diffs)


def test_check_manifest_detects_edited_source_file(tmp_path: Path) -> None:
    root = copy_shipped_repo(tmp_path)
    write_manifest(root)

    lexicon_path = sorted((root / "lexicons").glob("*.json"))[0]
    data = json.loads(lexicon_path.read_text(encoding="utf-8"))
    data["entries"].append(
        {"term": "额外词", "match_mode": "literal", "min_occurrences": 1}
    )
    write_json(lexicon_path, data)

    diffs = check_manifest(root)
    assert diffs


def test_check_manifest_missing_or_invalid(tmp_path: Path) -> None:
    root = copy_shipped_repo(tmp_path)
    assert check_manifest(root)

    (root / "manifest.json").write_text("{not json", encoding="utf-8")
    invalid_diffs = check_manifest(root)
    assert invalid_diffs
    assert any("invalid JSON" in diff for diff in invalid_diffs)


def test_check_manifest_detects_bool_count_tamper(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    path = write_manifest(root)

    manifest = json.loads(path.read_text(encoding="utf-8"))
    assert manifest["lexicons"]["lexicon:base"]["term_count"] == 1
    # JSON ``true`` loads as Python ``True``; ``1 == True`` must not hide it.
    manifest["lexicons"]["lexicon:base"]["term_count"] = True
    write_json(path, manifest)

    diffs = check_manifest(root)
    assert diffs
    assert any(
        "term_count" in diff and "type" in diff for diff in diffs
    ), diffs


def test_check_manifest_handles_corrupted_source_json(
    tmp_path: Path,
) -> None:
    root = make_repo(tmp_path)
    write_manifest(root)

    (root / "lexicons" / "base.json").write_text(
        "{not valid json", encoding="utf-8"
    )

    diffs = check_manifest(root)
    assert diffs
    assert any("cannot build manifest" in diff for diff in diffs), diffs


def test_write_manifest_replaces_malformed_generated_at(
    tmp_path: Path,
) -> None:
    root = make_repo(tmp_path)
    path = write_manifest(root)

    manifest = json.loads(path.read_text(encoding="utf-8"))
    manifest["generated_at"] = "not-a-timestamp"
    write_json(path, manifest)

    write_manifest(root)
    replaced = json.loads(path.read_text(encoding="utf-8"))
    assert replaced["generated_at"] != "not-a-timestamp"
    assert ISO_UTC.match(replaced["generated_at"])


# ---------------------------------------------------------------------------
# CLI smoke tests
# ---------------------------------------------------------------------------


def test_cli_validate_exits_zero() -> None:
    result = subprocess.run(
        [sys.executable, str(REPO_ROOT / "tools" / "validate.py")],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_cli_build_manifest_check_exits_zero() -> None:
    result = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "tools" / "build_manifest.py"),
            "--check",
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_cli_validate_flags_broken_fixture(tmp_path: Path) -> None:
    root = make_repo(
        tmp_path,
        lexicons={
            "base": valid_lexicon(
                entries=[
                    {
                        "term": "(",
                        "match_mode": "regex",
                        "min_occurrences": 1,
                    }
                ]
            )
        },
    )
    result = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "tools" / "validate.py"),
            "--root",
            str(root),
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 1
    assert "invalid regular expression" in result.stdout


# ---------------------------------------------------------------------------
# Validation primitives: single-file / byte-level
# ---------------------------------------------------------------------------


def _real_bytes(relpath: str) -> bytes:
    return (REPO_ROOT / relpath).read_bytes()


def _real_json(relpath: str) -> object:
    return json.loads(_real_bytes(relpath).decode("utf-8"))


def test_validate_lexicon_data_valid_and_key_mismatch() -> None:
    data = _real_json("lexicons/wuxia.json")

    assert validate_lexicon_data(data) == []
    assert validate_lexicon_data(data, expected_key="lexicon:wuxia") == []

    mismatch = validate_lexicon_data(data, expected_key="lexicon:other")
    assert has_error(mismatch, "key mismatch")

    entries = [
        {
            "term": "基础词",
            "match_mode": "literal",
            "min_occurrences": 1,
            "level": "high",
        }
    ]
    level_errors = validate_lexicon_data(
        valid_lexicon(entries=entries)
    )
    assert has_error(level_errors, "level")

    for bad_exemptions in ("not-a-list", [""], [123]):
        entries = [
            {
                "term": "基础词",
                "match_mode": "literal",
                "exemptions": bad_exemptions,
            }
        ]
        errors = validate_lexicon_data(valid_lexicon(entries=entries))
        assert errors, bad_exemptions
        assert any("exemptions" in error for error in errors), errors

    for bad in ([], 42):
        errors = validate_lexicon_data(bad)
        assert errors
        assert has_error(errors, "top-level JSON value must be an object")


def test_validate_rule_data_standalone_vs_cross_file() -> None:
    standalone = valid_rule(
        ban_refs=[{"lexicon_key": "lexicon:future_pack", "mode": "hard_ban"}],
    )
    assert validate_rule_data(standalone, known_lexicon_types=None) == []

    regex_errors = validate_rule_data(
        valid_rule(scale_patterns=[{"term": "("}]),
        known_lexicon_types=None,
    )
    assert has_error(regex_errors, "invalid regular expression")

    mode_errors = validate_rule_data(
        valid_rule(
            ban_refs=[
                {"lexicon_key": "lexicon:future_pack", "mode": "soft_ban"}
            ]
        ),
        known_lexicon_types=None,
    )
    assert has_error(mode_errors, "mode must be one of")

    prefix_errors = validate_rule_data(
        valid_rule(allow_refs=["rule:other"]),
        known_lexicon_types=None,
    )
    assert has_error(prefix_errors, "must start with 'lexicon:'")

    key_errors = validate_rule_data(
        valid_rule(), expected_key="rule:other"
    )
    assert has_error(key_errors, "key mismatch")

    unknown_errors = validate_rule_data(
        standalone,
        known_lexicon_types={"lexicon:wuxia": "domain"},
    )
    assert has_error(unknown_errors, "unknown lexicon reference")
    assert has_error(unknown_errors, "lexicon:future_pack")


def test_validate_script_purity_document_and_common_words_text() -> None:
    purity = _real_json("common/script_purity.json")
    assert validate_script_purity_document(purity) == []

    bad_version = validate_script_purity_document(
        valid_script_purity(schema_version="2.0")
    )
    assert has_error(bad_version, "schema_version")

    assert validate_script_purity_document([])

    unhashable_purity = valid_script_purity(strict_pairs={"A": {"x": 1}})
    unhashable_errors = validate_script_purity_document(unhashable_purity)
    assert has_error(unhashable_errors, "single character")

    real_text = (REPO_ROOT / "common" / "common_words_zh.txt").read_text(
        encoding="utf-8"
    )
    assert validate_common_words_text(real_text) == []

    assert validate_common_words_text("# only a comment\n\n   \n")
    assert validate_common_words_text("")


def test_validate_asset_bytes_all_types_and_tamper_cases() -> None:
    def digest(raw: bytes) -> str:
        return hashlib.sha256(raw).hexdigest()

    cases = [
        ("lexicon", "lexicon:wuxia", "lexicons/wuxia.json"),
        ("rule", "rule:wuxia", "rules/wuxia.json"),
        ("common", "script_purity", "common/script_purity.json"),
        ("common", "common_words_zh", "common/common_words_zh.txt"),
    ]
    for asset_type, key, relpath in cases:
        raw = _real_bytes(relpath)
        assert (
            validate_asset_bytes(
                asset_type, key, raw, expected_sha256=digest(raw)
            )
            == []
        ), (asset_type, key)
        assert (
            validate_asset_bytes(
                asset_type, key, raw, expected_sha256=digest(raw).upper()
            )
            == []
        ), (asset_type, key, "uppercase")

    wuxia_bytes = _real_bytes("lexicons/wuxia.json")

    for bad_sha in ("", "not-a-hex", "a" * 63):
        errors = validate_asset_bytes(
            "lexicon", "lexicon:wuxia", wuxia_bytes, expected_sha256=bad_sha
        )
        assert errors
        assert any("sha256" in error for error in errors), errors
        assert any(
            "invalid" in error or "format" in error for error in errors
        ), errors
        assert not any("mismatch" in error for error in errors), errors

    mismatch = validate_asset_bytes(
        "lexicon", "lexicon:wuxia", wuxia_bytes, expected_sha256="0" * 64
    )
    assert has_error(mismatch, "sha256", "mismatch")

    assert has_error(
        validate_asset_bytes(
            "lexicon", "lexicon:wuxia", b"\xff\xfe", expected_sha256=None
        ),
        "invalid UTF-8",
    )
    assert has_error(
        validate_asset_bytes(
            "lexicon", "lexicon:wuxia", b"{bad", expected_sha256=None
        ),
        "invalid JSON",
    )
    assert has_error(
        validate_asset_bytes(
            "lexicon", "lexicon:wuxia", b"[]", expected_sha256=None
        ),
        "must be an object",
    )
    assert has_error(
        validate_asset_bytes("unknown", "whatever", b"{}", expected_sha256=None),
        "unknown asset_type",
    )
    assert has_error(
        validate_asset_bytes(
            "common", "other_common", b"word", expected_sha256=None
        ),
        "unknown common asset key",
    )
    assert has_error(
        validate_asset_bytes(
            "lexicon", "lexicon:other", wuxia_bytes, expected_sha256=None
        ),
        "mismatch",
    )
    assert has_error(
        validate_asset_bytes(
            "common",
            "script_purity",
            b'{"schema_version":"1.0","strict_pairs":{"A":{"x":1}}}',
            expected_sha256=None,
        ),
        "single character",
    )


def test_validate_asset_bytes_zh_boundary_dict() -> None:
    raw = _real_bytes("common/zh_boundary_dict.txt")
    digest = hashlib.sha256(raw).hexdigest()

    assert (
        validate_asset_bytes(
            "common", "zh_boundary_dict", raw, expected_sha256=digest
        )
        == []
    )

    invalid = validate_asset_bytes(
        "common",
        "zh_boundary_dict",
        b"# version: 1.0.0\n5G\n",
        expected_sha256=None,
    )
    assert invalid


# ---------------------------------------------------------------------------
# Manifest diff primitives: safe paths and offline diffing
# ---------------------------------------------------------------------------


def _lexicon_bytes(version: str, key: str = "lexicon:base") -> bytes:
    return json.dumps(
        {
            "schema_version": "1.0",
            "version": version,
            "lexicon_key": key,
            "lexicon_type": "domain",
            "name": "测试词库",
            "entries": [],
        },
        ensure_ascii=False,
        indent=2,
    ).encode("utf-8")


def _sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _write_bytes(path: Path, raw: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)


def _manifest_entry(path: str, version: str, sha256: str) -> dict[str, str]:
    return {"path": path, "version": version, "sha256": sha256}


def test_validate_manifest_relpath_accepts_valid_and_rejects_unsafe() -> None:
    for rel_path in (
        "lexicons/wuxia.json",
        "rules/wuxia.json",
        "common/script_purity.json",
        "common/common_words_zh.txt",
    ):
        result = validate_manifest_relpath(rel_path)
        assert isinstance(result, PurePosixPath)
        assert result.as_posix() == rel_path

    for bad in (
        "",
        "/etc/passwd",
        "lexicons/../secret.json",
        "lexicons/./wuxia.json",
        "lexicons\\wuxia.json",
        "C:/lexicons/wuxia.json",
        "lexicons/wuxia.json\x00",
        "tools/evil.py",
        "../manifest.json",
        "lexicons/",
        "lexicons//wuxia.json",
    ):
        with pytest.raises(ValueError):
            validate_manifest_relpath(bad)


def test_resolve_safe_path_blocks_symlink_escape(tmp_path: Path) -> None:
    override = tmp_path / "override"
    target = override / "lexicons" / "wuxia.json"
    _write_bytes(target, b"{}")

    resolved = resolve_safe_path(override, "lexicons/wuxia.json")
    assert resolved == (override / "lexicons" / "wuxia.json").resolve()
    assert resolved.is_relative_to(override.resolve())

    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.json").write_text("{}", encoding="utf-8")

    # A symlinked intermediate directory escaping the root must be rejected.
    escaped_dir_root = tmp_path / "escaped_dir_root"
    escaped_dir_root.mkdir()
    (escaped_dir_root / "lexicons").symlink_to(
        outside, target_is_directory=True
    )
    with pytest.raises(ValueError):
        resolve_safe_path(escaped_dir_root, "lexicons/wuxia.json")

    # A symlinked file pointing outside the root must be rejected too.
    escaped_file_root = tmp_path / "escaped_file_root"
    (escaped_file_root / "rules").mkdir(parents=True)
    (escaped_file_root / "rules" / "evil.json").symlink_to(
        outside / "secret.json"
    )
    with pytest.raises(ValueError):
        resolve_safe_path(escaped_file_root, "rules/evil.json")

    # A dangling symlink pointing outside the root must also be rejected.
    dangling_root = tmp_path / "dangling_root"
    (dangling_root / "rules").mkdir(parents=True)
    (dangling_root / "rules" / "dangling.json").symlink_to(
        outside / "nonexistent.json"
    )
    with pytest.raises(ValueError):
        resolve_safe_path(dangling_root, "rules/dangling.json")

    # A symlink loop must raise ValueError rather than unhandled RuntimeError.
    loop_root = tmp_path / "loop_root"
    (loop_root / "rules").mkdir(parents=True)
    (loop_root / "rules" / "loop_a.json").symlink_to(
        loop_root / "rules" / "loop_b.json"
    )
    (loop_root / "rules" / "loop_b.json").symlink_to(
        loop_root / "rules" / "loop_a.json"
    )
    with pytest.raises(ValueError):
        resolve_safe_path(loop_root, "rules/loop_a.json")

    # A symlink staying inside the root is permitted.
    inroot_link = override / "lexicons" / "alias.json"
    inroot_link.symlink_to(target)
    assert resolve_safe_path(override, "lexicons/alias.json") == target.resolve()


def test_diff_manifest_handles_unreadable_local_file(tmp_path: Path) -> None:
    base_dir = tmp_path / "base"
    unreadable = base_dir / "lexicons" / "locked.json"
    payload = _lexicon_bytes("1.0.0")
    _write_bytes(unreadable, payload)

    remote_manifest = {
        "schema_version": "1.0",
        "lexicons": {
            "lexicon:locked": {
                "path": "lexicons/locked.json",
                "version": "1.0.0",
                "sha256": _sha256_bytes(payload),
            }
        },
        "rules": {},
        "common": {},
    }

    unreadable.chmod(0o000)
    try:
        try:
            unreadable.read_bytes()
        except PermissionError:
            pass
        else:
            pytest.skip("current user bypasses chmod 000")

        diffs = diff_manifest(remote_manifest, base_dir)
        assert len(diffs) == 1
        assert diffs[0].status == "update_available"
        assert diffs[0].local_sha256 is None
        assert diffs[0].local_version is None
    finally:
        unreadable.chmod(0o644)


def test_diff_manifest_statuses_and_override_precedence(
    tmp_path: Path,
) -> None:
    base_dir = tmp_path / "base"
    override_dir = tmp_path / "override"

    unchanged = _lexicon_bytes("1.0.0")
    updated_new = _lexicon_bytes("2.0.0")
    stale_old = _lexicon_bytes("1.0.0")
    corrupt = b"{not json"
    words = "# version: 2.0.0\n天地\n玄黄\n".encode("utf-8")
    boundary_words = "# version: 1.2.0\n严禁\n地方\n".encode("utf-8")
    brand_new_sha = _sha256_bytes(b"brand-new-remote-bytes")

    _write_bytes(base_dir / "lexicons" / "unchanged.json", unchanged)
    _write_bytes(base_dir / "lexicons" / "updated.json", stale_old)
    _write_bytes(override_dir / "lexicons" / "updated.json", updated_new)
    _write_bytes(base_dir / "lexicons" / "stale.json", stale_old)
    _write_bytes(override_dir / "lexicons" / "corrupt.json", corrupt)
    _write_bytes(override_dir / "common" / "common_words_zh.txt", words)
    _write_bytes(
        override_dir / "common" / "zh_boundary_dict.txt", boundary_words
    )

    remote_manifest = {
        "schema_version": "1.0",
        "package_version": "1.0.0",
        "lexicons": {
            "unchanged": _manifest_entry(
                "lexicons/unchanged.json", "1.0.0", _sha256_bytes(unchanged)
            ),
            "updated": _manifest_entry(
                "lexicons/updated.json", "2.0.0", _sha256_bytes(updated_new)
            ),
            "stale": _manifest_entry(
                "lexicons/stale.json", "2.0.0", _sha256_bytes(updated_new)
            ),
            "brand_new": _manifest_entry(
                "lexicons/brand_new.json", "1.0.0", brand_new_sha
            ),
            "corrupt": _manifest_entry(
                "lexicons/corrupt.json", "1.0.0", _sha256_bytes(updated_new)
            ),
        },
        "rules": {},
        "common": {
            "common_words_zh": _manifest_entry(
                "common/common_words_zh.txt", "2.0.0", _sha256_bytes(words)
            ),
            "zh_boundary_dict": _manifest_entry(
                "common/zh_boundary_dict.txt",
                "1.2.0",
                _sha256_bytes(boundary_words),
            ),
        },
    }

    diffs = diff_manifest(remote_manifest, base_dir, override_dir)
    assert all(isinstance(item, AssetDiff) for item in diffs)
    by_key = {(item.asset_type, item.key): item for item in diffs}

    # Deterministic ordering: sections in order, keys sorted within a section.
    assert [item.key for item in diffs if item.asset_type == "lexicon"] == [
        "brand_new",
        "corrupt",
        "stale",
        "unchanged",
        "updated",
    ]
    assert [item.asset_type for item in diffs] == [
        "lexicon",
        "lexicon",
        "lexicon",
        "lexicon",
        "lexicon",
        "common",
        "common",
    ]

    unchanged_diff = by_key[("lexicon", "unchanged")]
    assert unchanged_diff.status == "up_to_date"
    assert unchanged_diff.local_version == "1.0.0"
    assert unchanged_diff.remote_version == "1.0.0"
    assert unchanged_diff.local_sha256 == unchanged_diff.remote_sha256
    assert unchanged_diff.path == "lexicons/unchanged.json"

    # override_dir wins over the stale copy in base_dir.
    updated_diff = by_key[("lexicon", "updated")]
    assert updated_diff.status == "up_to_date"
    assert updated_diff.local_version == "2.0.0"
    assert updated_diff.local_sha256 == _sha256_bytes(updated_new)

    stale_diff = by_key[("lexicon", "stale")]
    assert stale_diff.status == "update_available"
    assert stale_diff.local_version == "1.0.0"
    assert stale_diff.local_sha256 == _sha256_bytes(stale_old)
    assert stale_diff.local_sha256 != stale_diff.remote_sha256

    new_diff = by_key[("lexicon", "brand_new")]
    assert new_diff.status == "new"
    assert new_diff.local_version is None
    assert new_diff.local_sha256 is None

    corrupt_diff = by_key[("lexicon", "corrupt")]
    assert corrupt_diff.status == "update_available"
    assert corrupt_diff.local_version is None
    assert corrupt_diff.local_sha256 == _sha256_bytes(corrupt)

    words_diff = by_key[("common", "common_words_zh")]
    assert words_diff.status == "up_to_date"
    assert words_diff.local_version == "2.0.0"
    assert words_diff.path == "common/common_words_zh.txt"

    bdict_diff = by_key[("common", "zh_boundary_dict")]
    assert bdict_diff.status == "up_to_date"
    assert bdict_diff.local_version == "1.2.0"
    assert bdict_diff.path == "common/zh_boundary_dict.txt"

    payload = new_diff.to_dict()
    assert set(payload) == {
        "asset_type",
        "key",
        "path",
        "local_version",
        "remote_version",
        "local_sha256",
        "remote_sha256",
        "status",
    }
    assert json.loads(json.dumps(payload)) == payload


def test_diff_manifest_rejects_bad_schema_sections_fields_or_directory_collision(
    tmp_path: Path,
) -> None:
    base_dir = tmp_path / "base"
    override_dir = tmp_path / "override"
    raw = _lexicon_bytes("1.0.0")
    _write_bytes(base_dir / "lexicons" / "base.json", raw)
    good_sha = _sha256_bytes(raw)

    def valid_remote() -> dict[str, object]:
        return {
            "schema_version": "1.0",
            "package_version": "1.0.0",
            "lexicons": {
                "base": _manifest_entry(
                    "lexicons/base.json", "1.0.0", good_sha
                )
            },
            "rules": {},
            "common": {},
        }

    bad_schema = valid_remote()
    bad_schema["schema_version"] = "2.0"
    with pytest.raises(ValueError):
        diff_manifest(bad_schema, base_dir)

    missing_section = valid_remote()
    missing_section.pop("rules")
    with pytest.raises(ValueError):
        diff_manifest(missing_section, base_dir)

    non_dict_section = valid_remote()
    non_dict_section["lexicons"] = []
    with pytest.raises(ValueError):
        diff_manifest(non_dict_section, base_dir)

    bad_path = valid_remote()
    bad_path["lexicons"] = {
        "base": _manifest_entry("../escape.json", "1.0.0", good_sha)
    }
    with pytest.raises(ValueError):
        diff_manifest(bad_path, base_dir)

    bad_sha = valid_remote()
    bad_sha["lexicons"] = {
        "base": _manifest_entry("lexicons/base.json", "1.0.0", "bad")
    }
    with pytest.raises(ValueError):
        diff_manifest(bad_sha, base_dir)

    empty_version = valid_remote()
    empty_version["lexicons"] = {
        "base": _manifest_entry("lexicons/base.json", "", good_sha)
    }
    with pytest.raises(ValueError):
        diff_manifest(empty_version, base_dir)

    # Uppercase remote hashes are normalized to lowercase and still match.
    uppercase_remote = valid_remote()
    uppercase_remote["lexicons"] = {
        "base": _manifest_entry(
            "lexicons/base.json", "1.0.0", good_sha.upper()
        )
    }
    uppercase_diffs = diff_manifest(uppercase_remote, base_dir)
    assert len(uppercase_diffs) == 1
    assert uppercase_diffs[0].remote_sha256 == good_sha
    assert uppercase_diffs[0].status == "up_to_date"

    # A directory at the override target must fail, not fall back to base_dir.
    (override_dir / "lexicons" / "base.json").mkdir(parents=True)
    with pytest.raises(ValueError):
        diff_manifest(valid_remote(), base_dir, override_dir)

    # A directory at the base target must fail as well when no override hit.
    (base_dir / "lexicons" / "base.json").unlink()
    (base_dir / "lexicons" / "base.json").mkdir()
    with pytest.raises(ValueError):
        diff_manifest(valid_remote(), base_dir)

