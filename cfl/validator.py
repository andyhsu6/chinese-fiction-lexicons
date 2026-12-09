"""Repository-level validation for lexicons, rules and common assets.

Only the Python standard library is used. :func:`validate_repository` returns a
pair ``(errors, warnings)``; ``errors`` describe contract violations while
``warnings`` describe non-fatal data-quality concerns (for example the same
normalized term appearing in two domain lexicons).

The single-file primitives (:func:`validate_lexicon_data`,
:func:`validate_rule_data`, :func:`validate_script_purity_document`,
:func:`validate_common_words_text` and :func:`validate_asset_bytes`) are the
single source of truth: :func:`validate_repository` delegates to them.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from cfl.ac_automaton import normalize_text_1to1
from cfl.script_purity import validate_script_purity_data
from cfl.segmenter import is_pure_cjk

__all__ = [
    "validate_repository",
    "validate_lexicon_data",
    "validate_rule_data",
    "validate_script_purity_document",
    "validate_common_words_text",
    "validate_boundary_dict_text",
    "validate_asset_bytes",
]

_VALID_LEXICON_TYPES = ("domain", "warning")
_VALID_MATCH_MODES = ("literal", "regex")
_VALID_BAN_MODES = ("hard_ban", "warning_only")
_SHA256_RE = re.compile(r"[0-9a-fA-F]{64}")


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


def _check_exemption_list(
    exemptions: Any, location: str, errors: list[str]
) -> None:
    if not isinstance(exemptions, list):
        errors.append(f"{location}: exemptions must be a list")
        return
    for index, item in enumerate(exemptions):
        if not _is_nonempty_str(item):
            errors.append(
                f"{location}: exemptions[{index}] must be a non-empty string"
            )


# ---------------------------------------------------------------------------
# Lexicons
# ---------------------------------------------------------------------------


def validate_lexicon_data(
    data: Any,
    *,
    expected_key: str | None = None,
    source: str = "<lexicon>",
) -> list[str]:
    """Validate a single lexicon object; never raises on malformed *data*."""

    if not isinstance(data, dict):
        return [f"{source}: top-level JSON value must be an object"]

    errors: list[str] = []

    if data.get("schema_version") != "1.0":
        errors.append(f"{source}: schema_version must be '1.0'")

    version = data.get("version")
    if not _is_nonempty_str(version):
        errors.append(f"{source}: version must be a non-empty string")

    key = data.get("lexicon_key")
    key_valid = isinstance(key, str) and key.startswith("lexicon:")
    if not key_valid:
        errors.append(
            f"{source}: lexicon_key must be a string starting with 'lexicon:'"
        )
    if expected_key is not None and key != expected_key:
        errors.append(
            f"{source}: lexicon_key mismatch: expected {expected_key!r}, "
            f"got {key!r}"
        )

    lex_type = data.get("lexicon_type")
    if lex_type not in _VALID_LEXICON_TYPES:
        errors.append(
            f"{source}: lexicon_type must be one of {_VALID_LEXICON_TYPES}, "
            f"got {lex_type!r}"
        )

    name = data.get("name")
    if not _is_nonempty_str(name):
        errors.append(f"{source}: name must be a non-empty string")

    entries = data.get("entries")
    if not isinstance(entries, list):
        errors.append(f"{source}: entries must be a list")
        entries = []

    exemptions = data.get("exemptions")
    if exemptions is not None:
        _check_exemption_list(exemptions, source, errors)

    seen_literal: dict[str, str] = {}
    seen_regex: dict[str, str] = {}

    for index, entry in enumerate(entries):
        location = f"{source}: entries[{index}]"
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

        if "exemptions" in entry:
            _check_exemption_list(
                entry["exemptions"], location, errors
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
        elif match_mode == "regex":
            if term in seen_regex:
                errors.append(
                    f"{location}: duplicate regex term {term!r}"
                )
            else:
                seen_regex[term] = term

    return errors


def _validate_lexicon_file(
    path: Path,
    errors: list[str],
    lexicon_types: dict[str, str],
    overlap_terms: dict[str, dict[str, set[str]]],
    all_lexicon_literals: dict[str, set[str]],
) -> None:
    data = _load_json_object(path, errors)
    if data is None:
        return

    errors.extend(validate_lexicon_data(data, source=str(path)))

    key = data.get("lexicon_key")
    key_valid = isinstance(key, str) and key.startswith("lexicon:")
    lex_type = data.get("lexicon_type")

    if key_valid:
        if key in lexicon_types:
            errors.append(f"{path}: duplicate lexicon_key {key!r}")
        else:
            lexicon_types[key] = (
                lex_type if lex_type in _VALID_LEXICON_TYPES else "domain"
            )

    entries = data.get("entries")
    if not isinstance(entries, list):
        return

    owner = key if key_valid else str(path)
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        term = entry.get("term")
        if not isinstance(term, str) or not term or term != term.strip():
            continue
        if entry.get("match_mode", "literal") != "literal":
            continue
        normalized = normalize_text_1to1(term)
        all_lexicon_literals.setdefault(normalized, set()).add(owner)

    if lex_type != "domain" or not key_valid:
        return

    for entry in entries:
        if not isinstance(entry, dict):
            continue
        term = entry.get("term")
        if not isinstance(term, str) or not term or term != term.strip():
            continue
        if entry.get("match_mode", "literal") != "literal":
            continue
        if entry.get("enabled", True) is not True:
            continue
        normalized = normalize_text_1to1(term)
        per_key = overlap_terms.setdefault(normalized, {})
        per_key.setdefault(key, set()).add(term)


# ---------------------------------------------------------------------------
# Rules
# ---------------------------------------------------------------------------


def _check_domain_ref(
    reference: str,
    location: str,
    errors: list[str],
    known_lexicon_types: Mapping[str, str] | None,
) -> None:
    if not reference.startswith("lexicon:"):
        errors.append(
            f"{location}: lexicon reference {reference!r} must start with "
            "'lexicon:'"
        )
        return
    if known_lexicon_types is None:
        return
    if reference not in known_lexicon_types:
        errors.append(
            f"{location}: unknown lexicon reference {reference!r}"
        )
        return
    if known_lexicon_types[reference] != "domain":
        errors.append(
            f"{location}: lexicon reference {reference!r} must be a domain "
            f"lexicon, got {known_lexicon_types[reference]!r}"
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

    if "exemptions" in item:
        _check_exemption_list(item["exemptions"], location, errors)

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


def validate_rule_data(
    data: Any,
    *,
    expected_key: str | None = None,
    known_lexicon_types: Mapping[str, str] | None = None,
    source: str = "<rule>",
) -> list[str]:
    """Validate a single rule object; never raises on malformed *data*."""

    if not isinstance(data, dict):
        return [f"{source}: top-level JSON value must be an object"]

    errors: list[str] = []

    if data.get("schema_version") != "1.0":
        errors.append(f"{source}: schema_version must be '1.0'")

    version = data.get("version")
    if not _is_nonempty_str(version):
        errors.append(f"{source}: version must be a non-empty string")

    rule_key = data.get("rule_key")
    if not (isinstance(rule_key, str) and rule_key.startswith("rule:")):
        errors.append(
            f"{source}: rule_key must be a string starting with 'rule:'"
        )
    if expected_key is not None and rule_key != expected_key:
        errors.append(
            f"{source}: rule_key mismatch: expected {expected_key!r}, "
            f"got {rule_key!r}"
        )

    name = data.get("name")
    if not _is_nonempty_str(name):
        errors.append(f"{source}: name must be a non-empty string")

    genres = data.get("match_genres")
    if not isinstance(genres, list):
        errors.append(f"{source}: match_genres must be a list")
    else:
        for index, genre in enumerate(genres):
            if (
                not isinstance(genre, str)
                or not genre
                or genre != genre.strip()
            ):
                errors.append(
                    f"{source}: match_genres[{index}] must be a non-empty "
                    "trimmed string"
                )

    ban_refs = data.get("ban_refs")
    if not isinstance(ban_refs, list):
        errors.append(f"{source}: ban_refs must be a list")
        ban_refs = []

    allow_refs = data.get("allow_refs")
    if not isinstance(allow_refs, list):
        errors.append(f"{source}: allow_refs must be a list")
        allow_refs = []

    for index, ref in enumerate(ban_refs):
        location = f"{source}: ban_refs[{index}]"
        if isinstance(ref, str):
            if not ref:
                errors.append(
                    f"{location}: lexicon reference must be a non-empty string"
                )
            else:
                _check_domain_ref(
                    ref, location, errors, known_lexicon_types
                )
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
                    ref_key, location, errors, known_lexicon_types
                )
        else:
            errors.append(
                f"{location}: ban_ref must be a string or object"
            )

    for index, ref in enumerate(allow_refs):
        location = f"{source}: allow_refs[{index}]"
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
        _check_domain_ref(ref, location, errors, known_lexicon_types)

    extra_terms = data.get("extra_terms")
    if extra_terms is not None:
        if not isinstance(extra_terms, list):
            errors.append(f"{source}: extra_terms must be a list")
        else:
            for index, item in enumerate(extra_terms):
                _validate_extra_term(
                    item, f"{source}: extra_terms[{index}]", errors
                )

    scale_patterns = data.get("scale_patterns")
    if scale_patterns is not None:
        if not isinstance(scale_patterns, list):
            errors.append(f"{source}: scale_patterns must be a list")
        else:
            for index, item in enumerate(scale_patterns):
                _validate_scale_pattern(
                    item, f"{source}: scale_patterns[{index}]", errors
                )

    exemptions = data.get("exemptions")
    if exemptions is not None:
        _check_exemption_list(exemptions, source, errors)

    return errors


# ---------------------------------------------------------------------------
# Common assets
# ---------------------------------------------------------------------------


def validate_script_purity_document(
    data: Any, *, source: str = "<script_purity>"
) -> list[str]:
    """Validate a script purity document; never raises on malformed *data*."""

    if not isinstance(data, dict):
        return [f"{source}: top-level JSON value must be an object"]

    errors: list[str] = []
    if data.get("schema_version") != "1.0":
        errors.append(f"{source}: schema_version must be '1.0'")
    errors.extend(validate_script_purity_data(data))
    return errors


def validate_common_words_text(
    text: Any, *, source: str = "<common_words>"
) -> list[str]:
    """Validate the plain-text common word list; never raises."""

    if not isinstance(text, str):
        return [f"{source}: must be a string"]

    word_lines = [
        line
        for line in text.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    if not word_lines:
        return [f"{source}: must contain at least one non-comment word"]
    return []


def validate_boundary_dict_text(
    text: Any, *, source: str = "<zh_boundary_dict>"
) -> list[str]:
    """Validate the plain-text boundary dictionary; never raises.

    Accepted line formats are ``<word>`` (legacy) and ``<word> <freq>`` where
    ``freq`` is a canonical positive integer separated by a single ASCII
    space.  Every non-blank, non-comment line must carry a pure-CJK word of 1
    to 3 characters with no surrounding whitespace and no normalized
    duplicate.  Single-character word frequencies are supported alongside
    2-3 character words; words of 4 or more characters (idioms/compounds) are
    still rejected.
    """

    if not isinstance(text, str):
        return [f"{source}: must be a string"]

    errors: list[str] = []
    seen: dict[str, int] = {}
    seen_word_lines = 0

    normalized_text = text.replace("\r\n", "\n").replace("\r", "\n")

    for lineno, line in enumerate(normalized_text.split("\n"), start=1):
        if not line.strip():
            continue
        if line.lstrip().startswith("#"):
            continue

        seen_word_lines += 1

        if line != line.strip():
            errors.append(
                f"{source}: line {lineno}: word {line!r} must not have "
                "leading or trailing whitespace"
            )
            continue

        parts = line.split(" ")
        if len(parts) == 1:
            word = parts[0]
            if any(ch.isspace() for ch in word):
                errors.append(
                    f"{source}: line {lineno}: word {line!r} must be "
                    "'<word>' or '<word> <freq>'"
                )
                continue
        elif len(parts) == 2:
            word, freq_raw = parts[0], parts[1]
            if any(ch.isspace() for ch in word):
                errors.append(
                    f"{source}: line {lineno}: word {line!r} must be "
                    "'<word>' or '<word> <freq>'"
                )
                continue
            if not (
                freq_raw.isascii()
                and freq_raw.isdigit()
                and not freq_raw.startswith("0")
            ):
                errors.append(
                    f"{source}: line {lineno}: freq {freq_raw!r} must be a "
                    "canonical positive integer"
                )
                continue
        else:
            errors.append(
                f"{source}: line {lineno}: word {line!r} must be "
                "'<word>' or '<word> <freq>'"
            )
            continue

        if not is_pure_cjk(word):
            errors.append(
                f"{source}: line {lineno}: word {word!r} must be pure CJK"
            )

        if not 1 <= len(word) <= 3:
            errors.append(
                f"{source}: line {lineno}: word {word!r} length must be 1 to "
                f"3, got {len(word)}"
            )

        normalized = normalize_text_1to1(word)
        if normalized in seen:
            errors.append(
                f"{source}: line {lineno}: duplicate word {word!r} "
                f"(first seen at line {seen[normalized]})"
            )
        else:
            seen[normalized] = lineno

    if seen_word_lines == 0:
        errors.append(f"{source}: must contain at least one non-comment word")

    return errors


def validate_asset_bytes(
    asset_type: str,
    key: str,
    raw_bytes: bytes,
    *,
    expected_sha256: str | None = None,
) -> list[str]:
    """Validate raw asset bytes for *asset_type* / *key*; never raises."""

    source = f"{asset_type}:{key}"

    if not isinstance(raw_bytes, (bytes, bytearray)):
        return [f"{source}: raw_bytes must be bytes"]

    if expected_sha256 is not None:
        if not isinstance(expected_sha256, str) or _SHA256_RE.fullmatch(
            expected_sha256
        ) is None:
            return [
                f"{source}: invalid expected_sha256 format: "
                f"{expected_sha256!r}"
            ]
        actual_sha256 = hashlib.sha256(raw_bytes).hexdigest()
        if actual_sha256 != expected_sha256.lower():
            return [
                f"{source}: sha256 mismatch: expected "
                f"{expected_sha256.lower()}, got {actual_sha256}"
            ]

    try:
        text = bytes(raw_bytes).decode("utf-8")
    except UnicodeDecodeError as exc:
        return [f"{source}: invalid UTF-8: {exc}"]

    if asset_type == "lexicon":
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            return [f"{source}: invalid JSON: {exc}"]
        return validate_lexicon_data(data, expected_key=key, source=source)

    if asset_type == "rule":
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            return [f"{source}: invalid JSON: {exc}"]
        return validate_rule_data(
            data,
            expected_key=key,
            known_lexicon_types=None,
            source=source,
        )

    if asset_type == "common":
        if key == "script_purity":
            try:
                data = json.loads(text)
            except json.JSONDecodeError as exc:
                return [f"{source}: invalid JSON: {exc}"]
            return validate_script_purity_document(data, source=source)
        if key == "common_words_zh":
            return validate_common_words_text(text, source=source)
        if key == "zh_boundary_dict":
            return validate_boundary_dict_text(text, source=source)
        return [f"{source}: unknown common asset key {key!r}"]

    return [f"{source}: unknown asset_type {asset_type!r}"]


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
    all_lexicon_literals: dict[str, set[str]] = {}
    seen_rule_keys: set[str] = set()

    lexicon_dir = root / "lexicons"
    if lexicon_dir.is_dir():
        for path in sorted(lexicon_dir.glob("*.json")):
            _validate_lexicon_file(
                path,
                errors,
                lexicon_types,
                overlap_terms,
                all_lexicon_literals,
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
            errors.extend(
                validate_rule_data(
                    data,
                    known_lexicon_types=lexicon_types,
                    source=str(path),
                )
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
            errors.extend(
                validate_script_purity_document(
                    data, source=str(script_purity_path)
                )
            )

    common_words_path = root / "common" / "common_words_zh.txt"
    if common_words_path.exists():
        try:
            text = common_words_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            errors.append(
                f"{common_words_path}: must be valid UTF-8 text: {exc}"
            )
        else:
            errors.extend(
                validate_common_words_text(
                    text, source=str(common_words_path)
                )
            )
            collisions: dict[str, str] = {}
            for line in text.splitlines():
                word = line.strip()
                if not word or word.startswith("#"):
                    continue
                normalized = normalize_text_1to1(word)
                if (
                    normalized in all_lexicon_literals
                    and normalized not in collisions
                ):
                    collisions[normalized] = word
            for normalized in sorted(collisions):
                word = collisions[normalized]
                errors.append(
                    f"{common_words_path}: common word {word!r} overlaps "
                    "with lexicon literal entry in "
                    f"{', '.join(sorted(all_lexicon_literals[normalized]))}"
                )

    boundary_dict_path = root / "common" / "zh_boundary_dict.txt"
    if boundary_dict_path.exists():
        try:
            text = boundary_dict_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            errors.append(
                f"{boundary_dict_path}: must be valid UTF-8 text: {exc}"
            )
        else:
            errors.extend(
                validate_boundary_dict_text(
                    text, source=str(boundary_dict_path)
                )
            )

    return errors, warnings
