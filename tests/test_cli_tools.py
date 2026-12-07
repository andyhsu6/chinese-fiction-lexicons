"""Tests for the Task 15 local audit and note-enrichment CLIs."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import urllib.error
from pathlib import Path
from typing import Any

import pytest

from tools.enrich_notes import (
    call_openai_compatible_batch,
    enrich_lexicon_file,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
CHECK_TEXT = REPO_ROOT / "tools" / "check_text.py"
ENRICH_NOTES = REPO_ROOT / "tools" / "enrich_notes.py"

CLEAN_WUXIA = "他站在山巅，望着远方，心中一片宁静。\n"
HARD_BAN_TEXT = "他掏出手机，感应着天地灵气。\n"
WARNINGS_ONLY_TEXT = "淡淡道。淡淡道。淡淡道。他站在山巅。\n"
SCRIPT_HANS_TEXT = "他仗劍而立，望着远方。\n"
SCRIPT_HANT_TEXT = "他站在山巔，望著遠方，心中一片寧靜。发\n"

LLM_ENV_KEYS = ("CFL_LLM_BASE_URL", "CFL_LLM_API_KEY", "CFL_LLM_MODEL")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _run(
    *args: Any,
    env_overrides: dict[str, str] | None = None,
    drop_llm_env: bool = False,
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    if drop_llm_env:
        for key in LLM_ENV_KEYS:
            env.pop(key, None)
    if env_overrides:
        env.update(env_overrides)
    return subprocess.run(
        [sys.executable, *[str(arg) for arg in args]],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )


def _write_text(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


def _write_lexicon(path: Path, notes: list[str]) -> dict[str, Any]:
    data = {
        "lexicon_key": "lexicon:test",
        "name": "Test Lexicon",
        "lexicon_type": "domain",
        "entries": [
            {"term": f"t{index}", "note": note}
            for index, note in enumerate(notes)
        ],
    }
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return data


# ---------------------------------------------------------------------------
# check_text.py -- hard ban
# ---------------------------------------------------------------------------


def test_check_text_hard_ban_exits_1(tmp_path: Path) -> None:
    chapter = _write_text(tmp_path / "chapter.txt", HARD_BAN_TEXT)

    result = _run(CHECK_TEXT, chapter, "--genre", "武侠", "--json")

    assert result.returncode == 1
    payload = json.loads(result.stdout)
    assert payload["has_hard_issues"] is True
    assert payload["report_count"] == 1
    assert payload["reports"][0]["hits"]
    hit_terms = {hit["term"] for hit in payload["reports"][0]["hits"]}
    assert {"灵气", "手机"} <= hit_terms


# ---------------------------------------------------------------------------
# check_text.py -- script purity
# ---------------------------------------------------------------------------


def test_check_text_script_purity_hans_exits_1(tmp_path: Path) -> None:
    chapter = _write_text(tmp_path / "chapter.txt", SCRIPT_HANS_TEXT)

    result = _run(CHECK_TEXT, chapter, "--genre", "武侠", "--json")

    assert result.returncode == 1
    payload = json.loads(result.stdout)
    assert payload["has_hard_issues"] is True
    script_hits = payload["reports"][0]["script_hits"]
    assert script_hits
    assert any(hit["char"] == "劍" for hit in script_hits)


def test_check_text_script_purity_hant_exits_1(tmp_path: Path) -> None:
    chapter = _write_text(tmp_path / "chapter.txt", SCRIPT_HANT_TEXT)

    result = _run(
        CHECK_TEXT,
        chapter,
        "--genre",
        "武侠",
        "--script-mode",
        "zh-Hant",
        "--json",
    )

    assert result.returncode == 1
    payload = json.loads(result.stdout)
    assert payload["has_hard_issues"] is True
    assert payload["script_mode"] == "zh-Hant"
    script_hits = payload["reports"][0]["script_hits"]
    assert script_hits
    assert any(hit["char"] == "发" for hit in script_hits)


# ---------------------------------------------------------------------------
# check_text.py -- clean and warnings-only
# ---------------------------------------------------------------------------


def test_check_text_clean_exits_0(tmp_path: Path) -> None:
    chapter = _write_text(tmp_path / "chapter.txt", CLEAN_WUXIA)

    result = _run(CHECK_TEXT, chapter, "--genre", "武侠", "--json")

    assert result.returncode == 0
    payload = json.loads(result.stdout)
    assert payload["has_hard_issues"] is False
    report = payload["reports"][0]
    assert report["hits"] == []
    assert report["script_hits"] == []


def test_check_text_warnings_only_exits_0(tmp_path: Path) -> None:
    chapter = _write_text(tmp_path / "chapter.txt", WARNINGS_ONLY_TEXT)

    result = _run(CHECK_TEXT, chapter, "--genre", "武侠", "--json")

    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["has_hard_issues"] is False
    report = payload["reports"][0]
    assert report["hits"] == []
    assert report["script_hits"] == []
    assert report["warnings"]
    assert any(hit["term"] == "淡淡道" for hit in report["warnings"])


# ---------------------------------------------------------------------------
# check_text.py -- argument and configuration errors
# ---------------------------------------------------------------------------


def test_check_text_missing_target_exits_2(tmp_path: Path) -> None:
    result = _run(
        CHECK_TEXT,
        tmp_path / "does-not-exist.txt",
        "--genre",
        "武侠",
        "--json",
    )

    assert result.returncode == 2
    assert result.stderr.strip()


def test_check_text_unknown_rule_exits_2(tmp_path: Path) -> None:
    chapter = _write_text(tmp_path / "chapter.txt", CLEAN_WUXIA)

    result = _run(
        CHECK_TEXT,
        chapter,
        "--rule",
        "rule:nonexistent",
        "--json",
    )

    assert result.returncode == 2
    assert result.stderr.strip()


def test_check_text_unknown_genre_exits_2(tmp_path: Path) -> None:
    chapter = _write_text(tmp_path / "chapter.txt", CLEAN_WUXIA)

    result = _run(
        CHECK_TEXT,
        chapter,
        "--genre",
        "不存在的题材",
        "--json",
    )

    assert result.returncode == 2
    assert "不存在的题材" in result.stderr
    assert "matched no rules" in result.stderr


# ---------------------------------------------------------------------------
# check_text.py -- directory scan and extra-dir override
# ---------------------------------------------------------------------------


def test_check_text_directory_scan_uses_pattern(tmp_path: Path) -> None:
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    _write_text(corpus / "a.txt", HARD_BAN_TEXT)
    _write_text(corpus / "b.md", HARD_BAN_TEXT)

    result = _run(
        CHECK_TEXT,
        corpus,
        "--genre",
        "武侠",
        "--pattern",
        "*.txt",
        "--json",
    )

    assert result.returncode == 1
    payload = json.loads(result.stdout)
    assert payload["report_count"] == 1
    assert payload["reports"][0]["label"] == "a.txt"
    assert payload["reports"][0]["hits"]


def test_check_text_extra_dir_overrides_lexicon(tmp_path: Path) -> None:
    extra = tmp_path / "extra"
    (extra / "lexicons").mkdir(parents=True)
    (extra / "lexicons" / "xianxia.json").write_text(
        json.dumps(
            {
                "lexicon_key": "lexicon:xianxia",
                "name": "Custom Xianxia",
                "lexicon_type": "domain",
                "entries": [
                    {"term": "自定义禁词", "category": "custom"}
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    overridden = _write_text(
        tmp_path / "overridden.txt", "自定义禁词出现了。\n"
    )
    original = _write_text(tmp_path / "original.txt", "灵气出现了。\n")

    overridden_result = _run(
        CHECK_TEXT,
        overridden,
        "--rule",
        "rule:wuxia",
        "--extra-dir",
        extra,
        "--json",
    )
    assert overridden_result.returncode == 1
    overridden_payload = json.loads(overridden_result.stdout)
    assert any(
        hit["term"] == "自定义禁词"
        for hit in overridden_payload["reports"][0]["hits"]
    )

    original_result = _run(
        CHECK_TEXT,
        original,
        "--rule",
        "rule:wuxia",
        "--extra-dir",
        extra,
        "--json",
    )
    assert original_result.returncode == 0
    original_payload = json.loads(original_result.stdout)
    assert original_payload["reports"][0]["hits"] == []


def test_check_text_zh_boundary_default_and_disable_flag(
    tmp_path: Path,
) -> None:
    cross = _write_text(
        tmp_path / "cross.txt", "这里严禁地方官员私自进入。\n"
    )

    default_result = _run(
        CHECK_TEXT, cross, "--genre", "都市", "--json"
    )
    assert default_result.returncode == 0
    default_payload = json.loads(default_result.stdout)
    assert default_payload["has_hard_issues"] is False
    assert default_payload["reports"][0]["hits"] == []

    disabled_result = _run(
        CHECK_TEXT,
        cross,
        "--genre",
        "都市",
        "--no-zh-boundary",
        "--json",
    )
    assert disabled_result.returncode == 1
    disabled_payload = json.loads(disabled_result.stdout)
    assert disabled_payload["has_hard_issues"] is True
    assert any(
        hit["term"] == "禁地"
        for hit in disabled_payload["reports"][0]["hits"]
    )

    real_hit = _write_text(
        tmp_path / "real.txt", "他误入了一处禁地。\n"
    )
    real_result = _run(CHECK_TEXT, real_hit, "--genre", "都市", "--json")
    assert real_result.returncode == 1
    real_payload = json.loads(real_result.stdout)
    assert any(
        hit["term"] == "禁地"
        for hit in real_payload["reports"][0]["hits"]
    )

    invalid_len_result = _run(
        CHECK_TEXT,
        cross,
        "--genre",
        "都市",
        "--zh-boundary-max-len",
        "0",
        "--json",
    )
    assert invalid_len_result.returncode == 2
    assert invalid_len_result.stderr.strip()

    custom_root = tmp_path / "custom_root"
    (custom_root / "lexicons").mkdir(parents=True)
    (custom_root / "rules").mkdir()
    (custom_root / "common").mkdir()
    (custom_root / "lexicons" / "a.json").write_text(
        json.dumps(
            {
                "lexicon_key": "lexicon:a",
                "name": "Custom A",
                "lexicon_type": "domain",
                "entries": [{"term": "甲乙", "category": "custom"}],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (custom_root / "rules" / "r.json").write_text(
        json.dumps(
            {
                "rule_key": "rule:r",
                "name": "Custom Rule",
                "match_genres": ["测试"],
                "ban_refs": ["lexicon:a"],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (custom_root / "common" / "zh_boundary_dict.txt").write_text(
        "# version: 1.0.0\n丙甲\n乙丁\n",
        encoding="utf-8",
    )

    sample = _write_text(tmp_path / "custom.txt", "丙甲乙丁\n")
    custom_result = _run(
        CHECK_TEXT,
        sample,
        "--root",
        custom_root,
        "--genre",
        "测试",
        "--script-mode",
        "off",
        "--json",
    )
    assert custom_result.returncode == 0

    custom_disabled_result = _run(
        CHECK_TEXT,
        sample,
        "--root",
        custom_root,
        "--genre",
        "测试",
        "--script-mode",
        "off",
        "--no-zh-boundary",
        "--json",
    )
    assert custom_disabled_result.returncode == 1
    custom_disabled_payload = json.loads(custom_disabled_result.stdout)
    assert any(
        hit["term"] == "甲乙"
        for hit in custom_disabled_payload["reports"][0]["hits"]
    )


# ---------------------------------------------------------------------------
# enrich_notes.py -- note filling rules
# ---------------------------------------------------------------------------


def test_enrich_fills_only_empty_notes(tmp_path: Path) -> None:
    lexicon = tmp_path / "lexicon.json"
    _write_lexicon(lexicon, ["", "KEEP THIS", "   "])

    calls: list[list[str]] = []

    def caller(
        entries: list[dict[str, Any]], meta: dict[str, Any]
    ) -> dict[str, str]:
        calls.append([entry["term"] for entry in entries])
        return {
            entry["term"]: f"note-{entry['term']}" for entry in entries
        }

    summary = enrich_lexicon_file(lexicon, llm_caller=caller)

    assert summary == {
        "pending": 2,
        "updated": 2,
        "batches_completed": 1,
        "dry_run": False,
    }
    assert calls == [["t0", "t2"]]

    data = json.loads(lexicon.read_text(encoding="utf-8"))
    notes = [entry["note"] for entry in data["entries"]]
    assert notes[0] == "note-t0"
    assert notes[1] == "KEEP THIS"
    assert notes[2] == "note-t2"


def test_enrich_never_overwrites_existing_note(tmp_path: Path) -> None:
    lexicon = tmp_path / "lexicon.json"
    _write_lexicon(lexicon, ["", "ORIGINAL"])

    def caller(
        entries: list[dict[str, Any]], meta: dict[str, Any]
    ) -> dict[str, str]:
        return {"t0": "generated", "t1": "REPLACEMENT"}

    enrich_lexicon_file(lexicon, llm_caller=caller)

    data = json.loads(lexicon.read_text(encoding="utf-8"))
    assert data["entries"][0]["note"] == "generated"
    assert data["entries"][1]["note"] == "ORIGINAL"


def test_enrich_looks_up_stripped_term(tmp_path: Path) -> None:
    lexicon = tmp_path / "lexicon.json"
    lexicon.write_text(
        json.dumps(
            {
                "lexicon_key": "lexicon:test",
                "name": "Padded Terms",
                "lexicon_type": "domain",
                "entries": [{"term": "  灵气  ", "note": ""}],
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    def caller(
        entries: list[dict[str, Any]], meta: dict[str, Any]
    ) -> dict[str, str]:
        return {"灵气": "stripped-key note"}

    summary = enrich_lexicon_file(lexicon, llm_caller=caller)

    assert summary["updated"] == 1
    data = json.loads(lexicon.read_text(encoding="utf-8"))
    assert data["entries"][0]["note"] == "stripped-key note"


def test_enrich_preserves_file_permissions(tmp_path: Path) -> None:
    lexicon = tmp_path / "lexicon.json"
    _write_lexicon(lexicon, [""])
    os.chmod(lexicon, 0o644)

    def caller(
        entries: list[dict[str, Any]], meta: dict[str, Any]
    ) -> dict[str, str]:
        return {entry["term"]: "note" for entry in entries}

    enrich_lexicon_file(lexicon, llm_caller=caller)

    assert stat.S_IMODE(lexicon.stat().st_mode) == 0o644


# ---------------------------------------------------------------------------
# enrich_notes.py -- atomic per-batch persistence
# ---------------------------------------------------------------------------


def test_enrich_persists_completed_batches_before_failure(
    tmp_path: Path,
) -> None:
    lexicon = tmp_path / "lexicon.json"
    _write_lexicon(lexicon, [""] * 5)

    def caller(
        entries: list[dict[str, Any]], meta: dict[str, Any]
    ) -> dict[str, str]:
        terms = {entry["term"] for entry in entries}
        if "t2" in terms:
            raise RuntimeError("simulated batch 2 failure")
        return {entry["term"]: f"note-{entry['term']}" for entry in entries}

    with pytest.raises(RuntimeError):
        enrich_lexicon_file(lexicon, llm_caller=caller, batch_size=2)

    # The file must still be valid UTF-8 JSON and contain batch 1 only.
    raw_text = lexicon.read_text(encoding="utf-8")
    data = json.loads(raw_text)
    notes = [entry["note"] for entry in data["entries"]]
    assert notes[0] == "note-t0"
    assert notes[1] == "note-t1"
    assert notes[2:] == ["", "", ""]


# ---------------------------------------------------------------------------
# enrich_notes.py -- dry run
# ---------------------------------------------------------------------------


def test_enrich_dry_run_does_not_call_or_write(tmp_path: Path) -> None:
    lexicon = tmp_path / "lexicon.json"
    _write_lexicon(lexicon, [""] * 5)
    original_bytes = lexicon.read_bytes()

    def caller(
        entries: list[dict[str, Any]], meta: dict[str, Any]
    ) -> dict[str, str]:
        raise AssertionError("llm_caller must not be called in dry-run")

    summary = enrich_lexicon_file(
        lexicon, llm_caller=caller, batch_size=2, dry_run=True
    )

    assert summary == {
        "pending": 5,
        "updated": 0,
        "batches": 3,
        "dry_run": True,
    }
    assert lexicon.read_bytes() == original_bytes


def test_enrich_dry_run_cli_exits_0_without_env(tmp_path: Path) -> None:
    lexicon = tmp_path / "lexicon.json"
    _write_lexicon(lexicon, [""] * 2)
    original_bytes = lexicon.read_bytes()

    result = _run(ENRICH_NOTES, lexicon, "--dry-run", drop_llm_env=True)

    assert result.returncode == 0, result.stderr
    assert lexicon.read_bytes() == original_bytes
    summary = json.loads(result.stdout)
    assert summary["dry_run"] is True
    assert summary["pending"] == 2


# ---------------------------------------------------------------------------
# enrich_notes.py -- secret sanitization
# ---------------------------------------------------------------------------


def test_http_error_message_never_leaks_api_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret = "DUMMY_SECRET_TOKEN_XYZ"
    http_error = urllib.error.HTTPError(
        "https://example.invalid/chat/completions",
        500,
        "server error",
        {},
        None,
    )

    def fake_urlopen(*args: Any, **kwargs: Any) -> Any:
        raise http_error

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)

    with pytest.raises(RuntimeError) as excinfo:
        call_openai_compatible_batch(
            [{"term": "灵气"}],
            {},
            base_url="https://example.invalid",
            api_key=secret,
            model="dummy-model",
        )

    message = str(excinfo.value)
    assert secret not in message
    assert "Authorization" not in message


def test_cli_stderr_never_leaks_api_key(tmp_path: Path) -> None:
    lexicon = tmp_path / "lexicon.json"
    _write_lexicon(lexicon, [""])
    secret = "DUMMY_SECRET_TOKEN_XYZ"

    result = _run(
        ENRICH_NOTES,
        lexicon,
        "--timeout",
        "2",
        env_overrides={
            "CFL_LLM_BASE_URL": "http://127.0.0.1:1/v1",
            "CFL_LLM_API_KEY": secret,
            "CFL_LLM_MODEL": "dummy-model",
        },
    )

    assert result.returncode == 2
    assert result.stderr.strip()
    assert secret not in result.stderr
    assert secret not in result.stdout
    assert "Authorization" not in result.stderr


def test_cli_missing_env_vars_exits_2(tmp_path: Path) -> None:
    lexicon = tmp_path / "lexicon.json"
    _write_lexicon(lexicon, [""])

    result = _run(ENRICH_NOTES, lexicon, drop_llm_env=True)

    assert result.returncode == 2
    assert result.stderr.strip()
    assert "CFL_LLM" in result.stderr
