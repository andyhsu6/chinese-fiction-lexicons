"""Tests for ``cfl.validator`` and ``cfl.manifest`` plus their CLI wrappers.

The validator tests use small synthetic repositories under ``tmp_path`` so each
failure mode is isolated; the manifest tests exercise both the shipped
repository and temporary copies for determinism/tamper detection.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

from cfl.manifest import (
    build_manifest,
    check_manifest,
    parse_common_words_meta,
    sha256_file,
    write_manifest,
)
from cfl.validator import validate_repository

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
    assert words["version"] == "1.0.0"
    assert words["word_count"] == word_count
    assert HEX64.match(words["sha256"])
    assert words["sha256"] == sha256_file(words_path)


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
