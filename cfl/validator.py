"""Repository-level validation for lexicons, rules and common assets.

Only the Python standard library is used. :func:`validate_repository` returns a
pair ``(errors, warnings)``; ``errors`` describe contract violations while
``warnings`` describe non-fatal data-quality concerns (for example the same
normalized term appearing in two domain lexicons).
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from cfl.ac_automaton import normalize_text_1to1
from cfl.script_purity import validate_script_purity_data

__all__ = ["validate_repository"]

_VALID_LEXICON_TYPES = ("domain", "warning")
_VALID_MATCH_MODES = ("literal", "regex")
_VALID_BAN_MODES = ("hard_ban", "warning_only")


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def _is_nonempty_str(value: Any) -> bool:
    return isinstance(value, str) and bool(value)


def _load_json_object(path: Path, errors: list[str]) -> dict[str, Any] | None:
    """Read *path* as a UTF-8 JSON object, appending any problem to *errors*."""

    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        errors.append(f"{path}: cannot read UTF-8 text: {exc}")
        return None
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        errors.append(f"{path}: invalid JSON: {exc}")
        return None
    if not isinstance(data, dict):
        errors.append(f"{path}: top-level JSON value must be an object")
        return None
    return data


def _check_min_occurrences(
    value: Any, location: str, errors: list[str]
) -> None:
    if (
        not isinstance(value, int)
        or isinstance(value, bool)
        or value < 1
    ):
        errors.append(
            f"{location}: min_occurrences must be an integer >= 1, "
            f"got {value!r}"
        )


# ---------------------------------------------------------------------------
# Lexicons
# ---------------------------------------------------------------------------


def _validate_lexicon_file(
    path: Path,
    errors: list[str],
    lexicon_types: dict[str, str],
    overlap_terms: dict[str, dict[str, set[str]]],
) -> None:
    data = _load_json_object(path, errors)
    if data is None:
        return

    if data.get("schema_version") != "1.0":
        errors.append(f"{path}: schema_version must be '1.0'")

    version = data.get("version")
    if not _is_nonempty_str(version):
        errors.append(f"{path}: version must be a non-empty string")

    key = data.get("lexicon_key")
    key_valid = isinstance(key, str) and key.startswith("lexicon:")
    if not key_valid:
        errors.append(
            f"{path}: lexicon_key must be a string starting with 'lexicon:'"
        )

    lex_type = data.get("lexicon_type")
    if lex_type not in _VALID_LEXICON_TYPES:
        errors.append(
            f"{path}: lexicon_type must be one of {_VALID_LEXICON_TYPES}, "
            f"got {lex_type!r}"
        )

    name = data.get("name")
    if not _is_nonempty_str(name):
        errors.append(f"{path}: name must be a non-empty string")

    entries = data.get("entries")
    if not isinstance(entries, list):
        errors.append(f"{path}: entries must be a list")
        entries = []

    exemptions = data.get("exemptions")
    if exemptions is not None:
        if not isinstance(exemptions, list):
            errors.append(f"{path}: exemptions must be a list")
        else:
            for index, item in enumerate(exemptions):
                if not _is_nonempty_str(item):
                    errors.append(
                        f"{path}: exemptions[{index}] must be a non-empty "
                        "string"
                    )

    if key_valid:
        if key in lexicon_types:
            errors.append(f"{path}: duplicate lexicon_key {key!r}")
        else:
            lexicon_types[key] = (
                lex_type if lex_type in _VALID_LEXICON_TYPES else "domain"
            )

    seen_literal: dict[str, str] = {}
    seen_regex: dict[str, str] = {}

    for index, entry in enumerate(entries):
        location = f"{path}: entries[{index}]"
        if not isinstance(entry, dict):
            errors.append(f"{location}: entry must be an object")
            continue

        if lex_type == "domain" and "level" in entry:
            errors.append(
                f"{location}: domain lexicon entries must not contain a "
                "'level' field"
            )

        term = entry.get("term")
        term_ok = False
        if not isinstance(term, str):
            errors.append(f"{location}: term must be a string")
        elif not term:
            errors.append(f"{location}: term must be a non-empty string")
        elif term != term.strip():
            errors.append(
                f"{location}: term {term!r} must not have leading or "
                "trailing whitespace"
            )
        else:
            term_ok = True

        match_mode = entry.get("match_mode", "literal")
        if match_mode not in _VALID_MATCH_MODES:
            errors.append(
                f"{location}: match_mode must be one of {_VALID_MATCH_MODES}, "
                f"got {match_mode!r}"
            )

        if "min_occurrences" in entry:
            _check_min_occurrences(
                entry["min_occurrences"], location, errors
            )

        if "enabled" in entry and not isinstance(entry["enabled"], bool):
            errors.append(
                f"{location}: enabled must be a boolean, "
                f"got {entry['enabled']!r}"
            )

        if term_ok and match_mode == "regex":
            try:
                re.compile(term)
            except re.error as exc:
                errors.append(
                    f"{location}: invalid regular expression {term!r}: {exc}"
                )

        if not term_ok:
            continue

        if match_mode == "literal":
            normalized = normalize_text_1to1(term)
            if normalized in seen_literal:
                errors.append(
                    f"{location}: duplicate literal term {term!r} "
                    f"(normalizes to {normalized!r}, already used by "
                    f"{seen_literal[normalized]!r})"
                )
            else:
                seen_literal[normalized] = term

            if (
                lex_type == "domain"
                and key_valid
                and entry.get("enabled", True) is True
            ):
                per_key = overlap_terms.setdefault(normalized, {})
                per_key.setdefault(key, set()).add(term)
        elif match_mode == "regex":
            if term in seen_regex:
                errors.append(
                    f"{location}: duplicate regex term {term!r}"
                )
            else:
                seen_regex[term] = term


# ---------------------------------------------------------------------------
# Rules
# ---------------------------------------------------------------------------


def _check_domain_ref(
    reference: str,
    location: str,
    errors: list[str],
    lexicon_types: dict[str, str],
) -> None:
    if not reference.startswith("lexicon:"):
        errors.append(
            f"{location}: lexicon reference {reference!r} must start with "
            "'lexicon:'"
        )
        return
    if reference not in lexicon_types:
        errors.append(
            f"{location}: unknown lexicon reference {reference!r}"
        )
        return
    if lexicon_types[reference] != "domain":
        errors.append(
            f"{location}: lexicon reference {reference!r} must be a domain "
            f"lexicon, got {lexicon_types[reference]!r}"
        )


def _validate_extra_term(
    item: Any, location: str, errors: list[str]
) -> None:
    if isinstance(item, str):
        if not item:
            errors.append(f"{location}: term must be a non-empty string")
        elif item != item.strip():
            errors.append(
                f"{location}: term {item!r} must not have leading or "
                "trailing whitespace"
            )
        return

    if not isinstance(item, dict):
        errors.append(f"{location}: must be a string or object")
        return

    term = item.get("term")
    term_ok = False
    if not isinstance(term, str):
        errors.append(f"{location}: term must be a string")
    elif not term:
        errors.append(f"{location}: term must be a non-empty string")
    elif term != term.strip():
        errors.append(
            f"{location}: term {term!r} must not have leading or trailing "
            "whitespace"
        )
    else:
        term_ok = True

    match_mode = item.get("match_mode", "literal")
    if match_mode not in _VALID_MATCH_MODES:
        errors.append(
            f"{location}: match_mode must be one of {_VALID_MATCH_MODES}, "
            f"got {match_mode!r}"
        )

    if "min_occurrences" in item:
        _check_min_occurrences(item["min_occurrences"], location, errors)

    if term_ok and match_mode == "regex":
        try:
            re.compile(term)
        except re.error as exc:
            errors.append(
                f"{location}: invalid regular expression {term!r}: {exc}"
            )


def _validate_scale_pattern(
    item: Any, location: str, errors: list[str]
) -> None:
    if isinstance(item, str):
        term = item
    elif isinstance(item, dict):
        term = item.get("term")
    else:
        errors.append(f"{location}: must be a string or object")
        return

    if not isinstance(term, str) or not term:
        errors.append(f"{location}: term must be a non-empty string")
        return

    try:
        re.compile(term)
    except re.error as exc:
        errors.append(
            f"{location}: invalid regular expression {term!r}: {exc}"
        )



# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


def validate_repository(root_dir: Path) -> tuple[list[str], list[str]]:
    """Validate the repository rooted at *root_dir*.

    Returns ``(errors, warnings)``. ``errors`` must be empty for a valid data
    set; ``warnings`` reports cross-lexicon overlaps that are suspicious but
    not contract violations.
    """

    root = Path(root_dir)
    errors: list[str] = []
    warnings: list[str] = []

    lexicon_types: dict[str, str] = {}
    overlap_terms: dict[str, dict[str, set[str]]] = {}
    seen_rule_keys: set[str] = set()

    lexicon_dir = root / "lexicons"
    if lexicon_dir.is_dir():
        for path in sorted(lexicon_dir.glob("*.json")):
            _validate_lexicon_file(
                path, errors, lexicon_types, overlap_terms
            )

    rule_dir = root / "rules"
    if rule_dir.is_dir():
        for path in sorted(rule_dir.glob("*.json")):
            data = _load_json_object(path, errors)
            if data is None:
                continue
            rule_key = data.get("rule_key")
            if isinstance(rule_key, str) and rule_key:
                if rule_key in seen_rule_keys:
                    errors.append(
                        f"{path}: duplicate rule_key {rule_key!r}"
                    )
                else:
                    seen_rule_keys.add(rule_key)
            _validate_rule_file_from_data(
                path, data, errors, lexicon_types
            )

    for normalized in sorted(overlap_terms):
        per_key = overlap_terms[normalized]
        if len(per_key) < 2:
            continue
        keys = sorted(per_key)
        variants = sorted(
            {raw for raws in per_key.values() for raw in raws}
        )
        warnings.append(
            "cross-lexicon overlap: term "
            f"{normalized!r} (variants: "
            f"{', '.join(repr(v) for v in variants)}) appears in domain "
            f"lexicons: {', '.join(keys)}"
        )

    script_purity_path = root / "common" / "script_purity.json"
    if not script_purity_path.is_file():
        errors.append(
            f"{script_purity_path}: missing required script purity file"
        )
    else:
        data = _load_json_object(script_purity_path, errors)
        if data is not None:
            if data.get("schema_version") != "1.0":
                errors.append(
                    f"{script_purity_path}: schema_version must be '1.0'"
                )
            errors.extend(validate_script_purity_data(data))

    common_words_path = root / "common" / "common_words_zh.txt"
    if common_words_path.exists():
        try:
            text = common_words_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            errors.append(
                f"{common_words_path}: must be valid UTF-8 text: {exc}"
            )
        else:
            word_lines = [
                line
                for line in text.splitlines()
                if line.strip() and not line.lstrip().startswith("#")
            ]
            if not word_lines:
                errors.append(
                    f"{common_words_path}: must contain at least one "
                    "non-comment word"
                )

    return errors, warnings


def _validate_rule_file_from_data(
    path: Path,
    data: dict[str, Any],
    errors: list[str],
    lexicon_types: dict[str, str],
) -> None:
    """Validate an already-parsed rule object (avoids a second file read)."""

    if data.get("schema_version") != "1.0":
        errors.append(f"{path}: schema_version must be '1.0'")

    version = data.get("version")
    if not _is_nonempty_str(version):
        errors.append(f"{path}: version must be a non-empty string")

    rule_key = data.get("rule_key")
    if not (isinstance(rule_key, str) and rule_key.startswith("rule:")):
        errors.append(
            f"{path}: rule_key must be a string starting with 'rule:'"
        )

    name = data.get("name")
    if not _is_nonempty_str(name):
        errors.append(f"{path}: name must be a non-empty string")

    genres = data.get("match_genres")
    if not isinstance(genres, list):
        errors.append(f"{path}: match_genres must be a list")
    else:
        for index, genre in enumerate(genres):
            if (
                not isinstance(genre, str)
                or not genre
                or genre != genre.strip()
            ):
                errors.append(
                    f"{path}: match_genres[{index}] must be a non-empty "
                    "trimmed string"
                )

    ban_refs = data.get("ban_refs")
    if not isinstance(ban_refs, list):
        errors.append(f"{path}: ban_refs must be a list")
        ban_refs = []

    allow_refs = data.get("allow_refs")
    if not isinstance(allow_refs, list):
        errors.append(f"{path}: allow_refs must be a list")
        allow_refs = []

    for index, ref in enumerate(ban_refs):
        location = f"{path}: ban_refs[{index}]"
        if isinstance(ref, str):
            if not ref:
                errors.append(
                    f"{location}: lexicon reference must be a non-empty string"
                )
            else:
                _check_domain_ref(ref, location, errors, lexicon_types)
        elif isinstance(ref, dict):
            ref_key = ref.get("lexicon_key")
            if not _is_nonempty_str(ref_key):
                errors.append(
                    f"{location}: lexicon_key must be a non-empty string"
                )
            mode = ref.get("mode")
            if mode not in _VALID_BAN_MODES:
                errors.append(
                    f"{location}: mode must be one of {_VALID_BAN_MODES}, "
                    f"got {mode!r}"
                )
            if _is_nonempty_str(ref_key):
                _check_domain_ref(
                    ref_key, location, errors, lexicon_types
                )
        else:
            errors.append(
                f"{location}: ban_ref must be a string or object"
            )

    for index, ref in enumerate(allow_refs):
        location = f"{path}: allow_refs[{index}]"
        if not isinstance(ref, str):
            errors.append(
                f"{location}: allow_ref must be a string lexicon reference"
            )
            continue
        if not ref:
            errors.append(
                f"{location}: lexicon reference must be a non-empty string"
            )
            continue
        _check_domain_ref(ref, location, errors, lexicon_types)

    extra_terms = data.get("extra_terms")
    if extra_terms is not None:
        if not isinstance(extra_terms, list):
            errors.append(f"{path}: extra_terms must be a list")
        else:
            for index, item in enumerate(extra_terms):
                _validate_extra_term(
                    item, f"{path}: extra_terms[{index}]", errors
                )

    scale_patterns = data.get("scale_patterns")
    if scale_patterns is not None:
        if not isinstance(scale_patterns, list):
            errors.append(f"{path}: scale_patterns must be a list")
        else:
            for index, item in enumerate(scale_patterns):
                _validate_scale_pattern(
                    item, f"{path}: scale_patterns[{index}]", errors
                )
