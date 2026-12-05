"""Validation tests for the cross-genre style warnings lexicon.

The lexicon ships as real repo data under ``lexicons/style_warnings.json`` with
``lexicon_type == "warning"``; these tests load it through the production loader
and exercise the compiled scanner's ``style_warning`` routing and the resolver's
domain-only ``ban_refs`` guard.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from cfl.ac_automaton import normalize_text_1to1
from cfl.resolver import (
    LexiconRegistry,
    load_lexicon_file,
    resolve_rules,
)
from cfl.scanner import CompiledScanner

REPO_ROOT = Path(__file__).resolve().parents[1]
LEXICON_PATH = REPO_ROOT / "lexicons" / "style_warnings.json"
LEXICON_KEY = "lexicon:style_warnings"

ALLOWED_CATEGORIES = {
    "机械对话标签",
    "高频网文套话",
    "情绪动作堆砌",
    "常见翻译腔",
    "水字数填充",
}

REQUIRED_TERMS = {
    "淡淡道",
    "冷笑道",
    "沉声道",
    "倒吸一口凉气",
    "恐怖如斯",
    "嘴角勾起一抹弧度",
}


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def raw_json() -> dict:
    return json.loads(LEXICON_PATH.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def pack():
    return load_lexicon_file(LEXICON_PATH)


@pytest.fixture(scope="module")
def scanner() -> CompiledScanner:
    registry = LexiconRegistry.from_dirs(REPO_ROOT)
    plan = resolve_rules(registry)
    return CompiledScanner.from_plan(
        plan,
        include_style_warnings=True,
        script_mode="off",
    )


# ---------------------------------------------------------------------------
# 1. Metadata
# ---------------------------------------------------------------------------


def test_loads_with_expected_metadata(pack) -> None:
    assert pack.schema_version == "1.0"
    assert pack.lexicon_type == "warning"
    assert pack.lexicon_key == LEXICON_KEY
    assert pack.version == "1.0.0"
    assert pack.name == "跨题材风格预警库"
    assert pack.description


# ---------------------------------------------------------------------------
# 2. Entry quality
# ---------------------------------------------------------------------------


def test_entry_quality(pack) -> None:
    entries = pack.entries
    assert len(entries) >= 65

    normalized: list[str] = []
    for entry in entries:
        assert entry.term
        assert entry.term == entry.term.strip()
        assert entry.match_mode == "literal"
        assert entry.category in ALLOWED_CATEGORIES
        assert entry.note and entry.note.strip()
        assert entry.enabled is True
        assert isinstance(entry.min_occurrences, int)
        assert entry.min_occurrences >= 1
        normalized.append(normalize_text_1to1(entry.term))

    # Zero normalized duplicates.
    assert len(normalized) == len(set(normalized))


# ---------------------------------------------------------------------------
# 3. Required entries
# ---------------------------------------------------------------------------


def test_required_terms_present(pack) -> None:
    by_term = {entry.term: entry for entry in pack.entries}
    assert REQUIRED_TERMS <= set(by_term)
    # Mechanical dialogue tags use the tuned threshold of 3.
    assert by_term["淡淡道"].min_occurrences == 3
    # Egregious clichés fire on the first occurrence.
    assert by_term["倒吸一口凉气"].min_occurrences == 1
    assert by_term["恐怖如斯"].min_occurrences == 1
    assert by_term["嘴角勾起一抹弧度"].min_occurrences == 1


# ---------------------------------------------------------------------------
# 4. min_occurrences threshold & style_warning routing
# ---------------------------------------------------------------------------


def test_dialogue_tag_below_threshold_is_silent(
    scanner: CompiledScanner,
) -> None:
    report = scanner.scan_text("淡淡道。淡淡道。")
    assert report.hits == []
    assert report.warnings == []


def test_dialogue_tag_at_threshold_warns(
    scanner: CompiledScanner,
) -> None:
    report = scanner.scan_text("淡淡道淡淡道淡淡道")

    assert report.hits == []
    assert report.has_hard_issues is False
    assert len(report.warnings) == 3
    for hit in report.warnings:
        assert hit.term == "淡淡道"
        assert hit.channel == "style_warning"
        assert hit.occurrences == 3
        assert hit.sources == (LEXICON_KEY,)


def test_cliche_phrases_warn_but_never_hard_ban(
    scanner: CompiledScanner,
) -> None:
    report = scanner.scan_text("众人倒吸一口凉气，直呼恐怖如斯。")

    assert report.hits == []
    terms = {hit.term for hit in report.warnings}
    assert {"倒吸一口凉气", "恐怖如斯"} <= terms
    for hit in report.warnings:
        assert hit.channel == "style_warning"


def test_style_warnings_can_be_disabled() -> None:
    registry = LexiconRegistry.from_dirs(REPO_ROOT)
    plan = resolve_rules(registry)
    scanner = CompiledScanner.from_plan(
        plan,
        include_style_warnings=False,
        script_mode="off",
    )
    report = scanner.scan_text("淡淡道淡淡道淡淡道")
    assert report.warnings == []


# ---------------------------------------------------------------------------
# 5. Warning lexicons cannot be referenced as ban_refs
# ---------------------------------------------------------------------------


def test_style_lexicon_rejected_as_ban_ref(tmp_path: Path) -> None:
    rules_dir = tmp_path / "rules"
    rules_dir.mkdir()
    (rules_dir / "bad.json").write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "version": "1.0.0",
                "rule_key": "rule:bad",
                "name": "Bad Rule",
                "description": "",
                "ban_refs": [LEXICON_KEY],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    registry = LexiconRegistry.from_dirs(REPO_ROOT, [tmp_path])
    with pytest.raises(ValueError):
        resolve_rules(registry, rule_keys=["rule:bad"])
