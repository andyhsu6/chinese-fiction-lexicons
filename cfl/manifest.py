"""Deterministic hot-update manifest builder for the lexicon repository.

Only the Python standard library is used. A manifest records every shipped
lexicon, rule and common asset together with its version, counts and SHA-256 so
clients can detect and fetch updates without re-reading the whole repository.

See Spec §2.4 for the exact manifest protocol.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

__all__ = [
    "sha256_file",
    "parse_common_words_meta",
    "build_manifest",
    "check_manifest",
    "write_manifest",
]

_SCHEMA_VERSION = "1.0"
_COMMON_WORDS_VERSION_RE = re.compile(r"#\s*version:\s*(\S+)")
_GENERATED_AT_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$"
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def sha256_file(path: Path) -> str:
    """Return the lowercase hexadecimal SHA-256 digest of *path*."""

    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def parse_common_words_meta(
    path: Path, default_version: str
) -> tuple[str, int]:
    """Return ``(version, word_count)`` for a common-words text file.

    The version comes from a first-line ``# version: X`` comment when present
    and falls back to *default_version*. ``word_count`` counts non-empty,
    non-comment lines.
    """

    lines = Path(path).read_text(encoding="utf-8").splitlines()
    version = default_version
    if lines:
        match = _COMMON_WORDS_VERSION_RE.search(lines[0])
        if match is not None:
            version = match.group(1)
    word_count = sum(
        1
        for line in lines
        if line.strip() and not line.lstrip().startswith("#")
    )
    return version, word_count


def _relative_posix(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix()


def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


# ---------------------------------------------------------------------------
# Building
# ---------------------------------------------------------------------------


def build_manifest(
    root_dir: Path,
    *,
    package_version: str = "1.0.0",
    generated_at: str | None = None,
) -> dict[str, Any]:
    """Build a fresh manifest mapping for the repository at *root_dir*."""

    root = Path(root_dir).resolve()
    if generated_at is None:
        generated_at = datetime.now(timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )

    lexicons: dict[str, Any] = {}
    lexicon_dir = root / "lexicons"
    if lexicon_dir.is_dir():
        for path in sorted(lexicon_dir.glob("*.json")):
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError(f"{path}: top-level JSON value must be an object")
            key = str(data.get("lexicon_key", ""))
            lexicons[key] = {
                "path": _relative_posix(path, root),
                "version": str(data.get("version", "")),
                "lexicon_type": str(data.get("lexicon_type", "")),
                "name": str(data.get("name", "")),
                "term_count": len(_as_list(data.get("entries"))),
                "sha256": sha256_file(path),
            }

    rules: dict[str, Any] = {}
    rule_dir = root / "rules"
    if rule_dir.is_dir():
        for path in sorted(rule_dir.glob("*.json")):
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError(f"{path}: top-level JSON value must be an object")
            key = str(data.get("rule_key", ""))
            ban_refs = _as_list(data.get("ban_refs"))
            allow_refs = _as_list(data.get("allow_refs"))
            rules[key] = {
                "path": _relative_posix(path, root),
                "version": str(data.get("version", "")),
                "name": str(data.get("name", "")),
                "ref_count": len(ban_refs) + len(allow_refs),
                "sha256": sha256_file(path),
            }

    common: dict[str, Any] = {}

    script_purity_path = root / "common" / "script_purity.json"
    if script_purity_path.is_file():
        data = json.loads(script_purity_path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError(
                f"{script_purity_path}: top-level JSON value must be an object"
            )
        strict_pairs = data.get("strict_pairs")
        trad_only = data.get("trad_only_to_simp")
        fold_only = data.get("fold_only_trad_to_simp")
        simp_only = data.get("simp_only_to_trad_candidates")
        strict_count = len(strict_pairs) if isinstance(strict_pairs, dict) else 0
        trad_count = len(trad_only) if isinstance(trad_only, dict) else 0
        fold_count = len(fold_only) if isinstance(fold_only, dict) else 0
        simp_count = len(simp_only) if isinstance(simp_only, dict) else 0
        common["script_purity"] = {
            "path": _relative_posix(script_purity_path, root),
            "version": str(data.get("version", "")),
            "strict_pair_count": strict_count,
            "trad_only_count": trad_count,
            "fold_only_count": fold_count,
            "simp_only_count": simp_count,
            "total_fold_count": strict_count + trad_count + fold_count,
            "sha256": sha256_file(script_purity_path),
        }

    common_words_path = root / "common" / "common_words_zh.txt"
    if common_words_path.is_file():
        version, word_count = parse_common_words_meta(
            common_words_path, "1.0.0"
        )
        common["common_words_zh"] = {
            "path": _relative_posix(common_words_path, root),
            "version": version,
            "word_count": word_count,
            "sha256": sha256_file(common_words_path),
        }

    return {
        "schema_version": _SCHEMA_VERSION,
        "package_version": package_version,
        "generated_at": generated_at,
        "lexicons": dict(sorted(lexicons.items())),
        "rules": dict(sorted(rules.items())),
        "common": common,
    }


# ---------------------------------------------------------------------------
# Checking
# ---------------------------------------------------------------------------


def _strip_generated_at(manifest: dict[str, Any]) -> dict[str, Any]:
    return {
        key: value
        for key, value in manifest.items()
        if key != "generated_at"
    }


def _diff_values(
    expected: Any, actual: Any, path: str, diffs: list[str]
) -> None:
    """Recursively append differences of *actual* against *expected*.

    Type equality is checked before value equality so that Python's
    ``1 == True`` / ``0 == False`` coercion cannot hide a bool-vs-int drift
    (for example a tampered JSON ``term_count: true``).
    """

    if isinstance(expected, dict) and isinstance(actual, dict):
        for key in expected:
            child = f"{path}.{key}"
            if key not in actual:
                diffs.append(f"{child}: missing key")
            else:
                _diff_values(expected[key], actual[key], child, diffs)
        for key in actual:
            if key not in expected:
                diffs.append(f"{path}.{key}: unexpected key")
        return

    if isinstance(expected, list) and isinstance(actual, list):
        if len(expected) != len(actual):
            diffs.append(
                f"{path}: length {len(actual)} != expected {len(expected)}"
            )
        for index, (expected_item, actual_item) in enumerate(
            zip(expected, actual)
        ):
            _diff_values(
                expected_item,
                actual_item,
                f"{path}[{index}]",
                diffs,
            )
        return

    if type(expected) is not type(actual):
        diffs.append(
            f"{path}: type {type(actual).__name__} != expected "
            f"{type(expected).__name__} ({actual!r} != {expected!r})"
        )
        return

    if expected != actual:
        diffs.append(f"{path}: {actual!r} != expected {expected!r}")


def check_manifest(
    root_dir: Path, *, package_version: str | None = None
) -> list[str]:
    """Return drift messages comparing on-disk data to ``manifest.json``.

    ``generated_at`` is intentionally ignored. When *package_version* is
    given explicitly it is verified against the manifest; otherwise the
    manifest's own value (falling back to ``"1.0.0"``) is reused. Returns an
    empty list iff the manifest is present and consistent with the current
    repository state.
    """

    root = Path(root_dir).resolve()
    manifest_path = root / "manifest.json"
    if not manifest_path.is_file():
        return [f"{manifest_path}: manifest.json is missing"]

    try:
        text = manifest_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return [f"{manifest_path}: cannot read manifest.json: {exc}"]

    try:
        existing = json.loads(text)
    except json.JSONDecodeError as exc:
        return [f"{manifest_path}: invalid JSON: {exc}"]

    if not isinstance(existing, dict):
        return [f"{manifest_path}: manifest.json must contain a JSON object"]

    if package_version is None:
        package_version = existing.get("package_version", "1.0.0")
        if not isinstance(package_version, str) or not package_version:
            package_version = "1.0.0"

    try:
        fresh = build_manifest(root, package_version=package_version)
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        return [
            f"{manifest_path}: cannot build manifest from repository: {exc}"
        ]

    diffs: list[str] = []
    _diff_values(
        _strip_generated_at(fresh),
        _strip_generated_at(existing),
        "manifest",
        diffs,
    )
    return diffs


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------


def _serialize(manifest: dict[str, Any]) -> str:
    return json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"


def write_manifest(
    root_dir: Path, *, package_version: str = "1.0.0"
) -> Path:
    """Atomically write a deterministic ``manifest.json`` and return its path.

    When an existing manifest already matches every field except
    ``generated_at`` (including ``package_version``), its ``generated_at`` is
    preserved so repeated writes stay byte-identical.
    """

    root = Path(root_dir).resolve()
    manifest_path = root / "manifest.json"

    fresh = build_manifest(root, package_version=package_version)

    if manifest_path.is_file():
        try:
            existing = json.loads(
                manifest_path.read_text(encoding="utf-8")
            )
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            existing = None
        if isinstance(existing, dict):
            expected = _strip_generated_at(fresh)
            actual = _strip_generated_at(existing)
            existing_generated_at = existing.get("generated_at")
            if (
                actual == expected
                and isinstance(existing_generated_at, str)
                and _GENERATED_AT_RE.match(existing_generated_at) is not None
            ):
                fresh["generated_at"] = existing_generated_at

    payload = _serialize(fresh)
    temp_file = tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        dir=root,
        prefix=".manifest-",
        suffix=".tmp",
        delete=False,
    )
    temp_name = temp_file.name
    try:
        with temp_file:
            temp_file.write(payload)
            temp_file.flush()
            os.fsync(temp_file.fileno())
        os.replace(temp_name, manifest_path)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)

    return manifest_path
