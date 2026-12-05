"""Import and clean native IME lexicons for the Chinese fiction lexicon system.

This module turns Sogou ``.scel`` binaries and Rime/plain/CSV/JSON term lists
into a *cleaned preview* and, optionally, a deterministic Spec §2.1 JSON
lexicon. It is deliberately defensive: every binary length is validated before
being consumed and every malformed input raises :class:`ValueError` instead of
silently producing partial data.

Only the Python standard library is used.
"""

from __future__ import annotations

import csv
import io
import json
import os
import struct
import tempfile
import unicodedata
from pathlib import Path
from typing import Iterable, Iterator

from cfl.ac_automaton import normalize_text_1to1
from cfl.models import ImportPreviewItem, ImportPreviewResult

__all__ = [
    "load_common_words",
    "parse_scel_bytes",
    "parse_rime_dict_yaml",
    "parse_plain_txt",
    "parse_csv_text",
    "parse_json_terms",
    "preview_import",
    "commit_import_to_lexicon",
    "DEFAULT_COMMON_WORDS_PATH",
]

_REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_COMMON_WORDS_PATH = _REPO_ROOT / "common" / "common_words_zh.txt"

#: Sogou ``.scel`` fixed offsets.
_SCEL_MAGIC = b"\x40\x15\x00\x00"
_SCEL_VALID_HEADER_BYTES = (0x00, 0x44, 0x45)
_SCEL_TITLE_START = 0x130
_SCEL_TITLE_END = 0x338
_SCEL_PINYIN_COUNT_OFFSET = 0x1540
_SCEL_PINYIN_TABLE_OFFSET = 0x1544
_SCEL_MAX_PINYIN_COUNT = 20000

_HEADER_TERM_LABELS = ("term", "词条")
_DEFAULT_CATEGORY = "导入词条"
_LEVEL_FIELD = "level"


# ---------------------------------------------------------------------------
# Common word list
# ---------------------------------------------------------------------------


def load_common_words(path: Path | None = None) -> set[str]:
    """Load the everyday common-word suppression list.

    ``path`` defaults to ``<repo_root>/common/common_words_zh.txt``. Lines that
    start with ``#`` (after optional leading whitespace) and blank lines are
    ignored; every remaining line is stripped and returned as a set.
    """

    target = Path(path) if path is not None else DEFAULT_COMMON_WORDS_PATH
    words: set[str] = set()
    for raw in target.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        words.add(line)
    return words


# ---------------------------------------------------------------------------
# Sogou ``.scel`` binary parser
# ---------------------------------------------------------------------------


def parse_scel_bytes(
    data: bytes, *, max_bytes: int = 50 * 1024 * 1024
) -> tuple[str, list[str]]:
    """Parse a Sogou ``.scel`` cell dictionary.

    Returns ``(title, words)``. The word-table offset is discovered by walking
    the variable-length pinyin table rather than assuming the standard
    ``0x2628`` offset, so non-standard dictionaries parse too. All structural
    violations raise :class:`ValueError`.
    """

    if len(data) > max_bytes:
        raise ValueError(
            f"scel payload too large: {len(data)} bytes > max {max_bytes}"
        )
    if len(data) < _SCEL_PINYIN_TABLE_OFFSET:
        raise ValueError(
            "scel payload too short for header: "
            f"{len(data)} < {_SCEL_PINYIN_TABLE_OFFSET}"
        )

    if data[0:4] != _SCEL_MAGIC:
        raise ValueError(f"bad scel magic: {data[0:4]!r}")
    if data[4] not in _SCEL_VALID_HEADER_BYTES:
        raise ValueError(f"bad scel header byte 4: {data[4]:#04x}")
    if data[5:8] != b"CS\x01":
        raise ValueError(f"bad scel format marker: {data[5:8]!r}")

    try:
        raw_title = data[_SCEL_TITLE_START:_SCEL_TITLE_END].decode("utf-16-le")
    except UnicodeDecodeError as exc:  # pragma: no cover - defensive
        raise ValueError(f"scel title is not valid UTF-16LE: {exc}") from exc
    title = raw_title.split("\x00", 1)[0].strip()

    if len(data) < _SCEL_PINYIN_TABLE_OFFSET:
        raise ValueError("scel payload truncated before pinyin table")
    pinyin_count = struct.unpack_from("<I", data, _SCEL_PINYIN_COUNT_OFFSET)[0]
    if not 0 < pinyin_count <= _SCEL_MAX_PINYIN_COUNT:
        raise ValueError(f"invalid scel pinyin_count: {pinyin_count}")

    pos = _SCEL_PINYIN_TABLE_OFFSET
    for _ in range(pinyin_count):
        if pos + 4 > len(data):
            raise ValueError("scel pinyin record header truncated")
        _index, py_len = struct.unpack_from("<HH", data, pos)
        pos += 4
        if py_len % 2 != 0:
            raise ValueError(f"odd scel pinyin length: {py_len}")
        if pos + py_len > len(data):
            raise ValueError("scel pinyin record payload truncated")
        pos += py_len

    words: list[str] = []
    while pos < len(data):
        if pos + 4 > len(data):
            raise ValueError("scel word-group header truncated")
        same_count, py_idx_bytes = struct.unpack_from("<HH", data, pos)
        pos += 4
        if same_count < 1:
            raise ValueError(f"invalid scel same_count: {same_count}")
        if py_idx_bytes % 2 != 0:
            raise ValueError(f"odd scel pinyin index length: {py_idx_bytes}")
        if pos + py_idx_bytes > len(data):
            raise ValueError("scel pinyin index payload truncated")
        pos += py_idx_bytes

        for _ in range(same_count):
            if pos + 2 > len(data):
                raise ValueError("scel word length truncated")
            word_len = struct.unpack_from("<H", data, pos)[0]
            pos += 2
            if word_len % 2 != 0:
                raise ValueError(f"odd scel word length: {word_len}")
            if pos + word_len > len(data):
                raise ValueError("scel word payload truncated")
            try:
                word = data[pos : pos + word_len].decode("utf-16-le")
            except UnicodeDecodeError as exc:
                raise ValueError(f"scel word is not valid UTF-16LE: {exc}") from exc
            pos += word_len

            if pos + 2 > len(data):
                raise ValueError("scel word extension length truncated")
            ext_len = struct.unpack_from("<H", data, pos)[0]
            pos += 2
            if pos + ext_len > len(data):
                raise ValueError("scel word extension payload truncated")
            pos += ext_len

            cleaned = word.strip()
            if cleaned:
                words.append(cleaned)

    return title, words


# ---------------------------------------------------------------------------
# Text-based formats
# ---------------------------------------------------------------------------


def _looks_like_yaml_metadata(line: str) -> bool:
    """Return ``True`` for a bare ``key: value`` YAML metadata line."""

    if "\t" in line:
        return False
    if line in ("---", "..."):
        return True
    if ":" not in line:
        return False
    key = line.split(":", 1)[0].strip()
    return bool(key) and all(
        ch.isascii() and (ch.isalnum() or ch in "_-.") for ch in key
    )


def parse_rime_dict_yaml(text: str) -> list[str]:
    """Extract terms from a Rime ``*.dict.yaml`` file.

    The YAML frontmatter (everything up to and including a ``...`` line) is
    skipped. When no ``...`` delimiter exists, leading ``key: value`` metadata
    lines are skipped heuristically. Each remaining line yields its first
    tab-separated column.
    """

    lines = text.splitlines()

    delimiter = None
    for index, line in enumerate(lines):
        if line.strip() == "...":
            delimiter = index
            break

    if delimiter is not None:
        lines = lines[delimiter + 1 :]
        skip_metadata = False
    else:
        skip_metadata = True

    terms: list[str] = []
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if skip_metadata and _looks_like_yaml_metadata(stripped):
            continue
        term = line.split("\t", 1)[0].strip()
        if term:
            terms.append(term)
    return terms


def parse_plain_txt(text: str) -> list[tuple[str, str]]:
    """Parse a plain term list, optionally ``term<tab|comma>category``."""

    rows: list[tuple[str, str]] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "\t" in line:
            parts = line.split("\t")
            term = parts[0].strip()
            category = parts[1].strip() if len(parts) > 1 else ""
        elif "," in line:
            term, _, category = line.partition(",")
            term = term.strip()
            category = category.strip()
        else:
            term = line
            category = ""
        if term:
            rows.append((term, category))
    return rows


def parse_csv_text(text: str) -> list[tuple[str, str]]:
    """Parse a CSV term list using the stdlib :mod:`csv` reader."""

    reader = csv.reader(io.StringIO(text))
    rows: list[tuple[str, str]] = []
    header_pending = True
    for record in reader:
        if not record:
            continue
        first = record[0].strip()
        if not first:
            continue
        if header_pending:
            header_pending = False
            if first.lower() in _HEADER_TERM_LABELS:
                continue
        if first.startswith("#"):
            continue
        category = record[1].strip() if len(record) > 1 else ""
        rows.append((first, category))
    return rows


def parse_json_terms(text: str) -> list[tuple[str, str]]:
    """Parse JSON terms from a list of strings, list of objects or lexicon."""

    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid JSON term file: {exc}") from exc

    if isinstance(data, dict):
        entries = data.get("entries")
        if not isinstance(entries, list):
            raise ValueError("unsupported JSON structure: object without 'entries' list")
        return _parse_json_sequence(entries)

    if isinstance(data, list):
        return _parse_json_sequence(data)

    raise ValueError(f"unsupported JSON structure: {type(data).__name__}")


def _parse_json_sequence(sequence: list) -> list[tuple[str, str]]:
    rows: list[tuple[str, str]] = []
    for item in sequence:
        if isinstance(item, str):
            term = item.strip()
            if term:
                rows.append((term, ""))
        elif isinstance(item, dict):
            term = item.get("term")
            if not isinstance(term, str):
                raise ValueError("JSON entry object is missing a string 'term'")
            term = term.strip()
            if term:
                category = item.get("category", "")
                rows.append((term, str(category) if category else ""))
        else:
            raise ValueError(
                "unsupported JSON entry type: "
                f"{type(item).__name__} (expected string or object)"
            )
    return rows


# ---------------------------------------------------------------------------
# Preview / cleaning
# ---------------------------------------------------------------------------


def _has_meaningful_char(text: str) -> bool:
    """Return ``True`` when *text* contains a letter, digit or CJK ideograph."""

    for ch in text:
        category = unicodedata.category(ch)
        if category[0] in ("L", "N"):
            return True
        code = ord(ch)
        if 0x3400 <= code <= 0x4DBF or 0x4E00 <= code <= 0x9FFF:
            return True
    return False


def _coerce_term(raw: object) -> tuple[str, str]:
    """Return ``(term, category)`` from a ``str`` or 2-tuple/list."""

    if isinstance(raw, str):
        return raw, ""
    if isinstance(raw, (tuple, list)) and len(raw) == 2:
        term, category = raw
        return str(term), str(category) if category else ""
    return str(raw), ""


def preview_import(
    raw_terms: Iterable[str | tuple[str, str]],
    *,
    existing_terms: Iterable[str] = (),
    common_words: set[str] | None = None,
    max_len: int = 12,
    source_name: str = "",
) -> ImportPreviewResult:
    """Classify raw imported terms into keep/common/duplicate/filtered groups."""

    if common_words is None:
        common_words = load_common_words()

    result = ImportPreviewResult(source_name=source_name)
    seen_norms: set[str] = {
        normalize_text_1to1(term.strip())
        for term in existing_terms
        if term.strip()
    }

    for raw in raw_terms:
        term, category = _coerce_term(raw)
        stripped = term.strip()
        norm = normalize_text_1to1(stripped)
        result.total_raw += 1

        if not stripped:
            result.filtered.append(
                ImportPreviewItem(
                    term=stripped, category=category, status="filtered", reason="empty"
                )
            )
            continue

        if len(stripped) < 2:
            result.filtered.append(
                ImportPreviewItem(
                    term=stripped,
                    category=category,
                    status="filtered",
                    reason="single_char",
                )
            )
            continue

        if len(stripped) > max_len:
            result.filtered.append(
                ImportPreviewItem(
                    term=stripped,
                    category=category,
                    status="filtered",
                    reason="too_long",
                )
            )
            continue

        if stripped.isdecimal():
            result.filtered.append(
                ImportPreviewItem(
                    term=stripped,
                    category=category,
                    status="filtered",
                    reason="pure_digits",
                )
            )
            continue

        if not _has_meaningful_char(stripped):
            result.filtered.append(
                ImportPreviewItem(
                    term=stripped,
                    category=category,
                    status="filtered",
                    reason="pure_punctuation",
                )
            )
            continue

        if norm in seen_norms:
            result.duplicates.append(
                ImportPreviewItem(
                    term=stripped,
                    category=category,
                    status="duplicate",
                    reason="duplicate",
                )
            )
            continue

        if stripped in common_words or norm in common_words:
            result.common_flagged.append(
                ImportPreviewItem(
                    term=stripped,
                    category=category,
                    status="common_word",
                    reason="common_word",
                )
            )
            seen_norms.add(norm)
            continue

        result.kept.append(
            ImportPreviewItem(
                term=stripped, category=category, status="keep", reason=""
            )
        )
        seen_norms.add(norm)

    return result


# ---------------------------------------------------------------------------
# Commit to a Spec §2.1 lexicon
# ---------------------------------------------------------------------------


def _iter_commit_terms(
    items: Iterable[ImportPreviewItem | str],
    default_category: str,
    include_common: bool,
) -> Iterator[tuple[str, str]]:
    for item in items:
        if isinstance(item, ImportPreviewItem):
            allowed = item.status == "keep" or (
                include_common and item.status == "common_word"
            )
            if allowed:
                yield item.term, (item.category or default_category)
        elif isinstance(item, str):
            yield item, default_category
        elif isinstance(item, (tuple, list)) and len(item) == 2:
            term, category = item
            yield str(term), (str(category) if category else default_category)


def _write_json_atomic(path: Path, data: object) -> None:
    """Write *data* as deterministic UTF-8 JSON, replacing *path* atomically."""

    serialized = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp"
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(serialized)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def commit_import_to_lexicon(
    path: Path,
    items: Iterable[ImportPreviewItem | str],
    *,
    lexicon_key: str,
    name: str,
    description: str = "",
    default_category: str = _DEFAULT_CATEGORY,
    include_common: bool = False,
) -> int:
    """Create or merge a domain lexicon JSON file from imported items.

    Only ``keep`` items (plus ``common_word`` items when ``include_common`` is
    true) are considered. Entries are de-duplicated against the existing file
    by normalized term. Returns the number of newly added entries.
    """

    path = Path(path)
    candidates = list(_iter_commit_terms(items, default_category, include_common))

    if path.exists():
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError(f"{path}: top-level JSON value must be an object")
        entries = raw.get("entries", [])
        if not isinstance(entries, list):
            raise ValueError(f"{path}: 'entries' must be a list")
        for entry in entries:
            if isinstance(entry, dict):
                entry.pop(_LEVEL_FIELD, None)
        raw.setdefault("schema_version", "1.0")
        raw.setdefault("version", "1.0.0")
        raw.setdefault("lexicon_key", lexicon_key)
        raw.setdefault("lexicon_type", "domain")
        raw.setdefault("name", name)
        raw.setdefault("description", description)
        raw.setdefault("exemptions", [])
        data = raw
    else:
        data = {
            "schema_version": "1.0",
            "version": "1.0.0",
            "lexicon_key": lexicon_key,
            "lexicon_type": "domain",
            "name": name,
            "description": description,
            "exemptions": [],
            "entries": [],
        }
        entries = data["entries"]

    existing_norms: set[str] = set()
    for entry in entries:
        if isinstance(entry, dict):
            term = entry.get("term")
            if isinstance(term, str) and term.strip():
                existing_norms.add(normalize_text_1to1(term.strip()))

    added = 0
    for term, category in candidates:
        stripped = term.strip()
        if not stripped:
            continue
        norm = normalize_text_1to1(stripped)
        if norm in existing_norms:
            continue
        entries.append(
            {
                "term": stripped,
                "match_mode": "literal",
                "category": category.strip() or default_category,
                "min_occurrences": 1,
                "note": "",
                "exemptions": [],
                "enabled": True,
            }
        )
        existing_norms.add(norm)
        added += 1

    data["entries"] = entries
    _write_json_atomic(path, data)
    return added
