#!/usr/bin/env python3
"""Opt-in, one-time AI note enricher for lexicon JSON files.

Usage::

    python3 tools/enrich_notes.py <lexicon.json> [--batch-size 30]
        [--timeout 30] [--dry-run]

The tool fills only entries whose ``note`` is empty or whitespace-only. It
never overwrites an existing note. Each completed batch is persisted
atomically, so a failure on a later batch preserves all earlier batches.

Environment variables (only read when a real HTTP call is made):

* ``CFL_LLM_BASE_URL``
* ``CFL_LLM_API_KEY``
* ``CFL_LLM_MODEL``

API keys and ``Authorization`` headers are never printed, logged, or embedded
in error messages. Only the Python standard library is used.
"""

from __future__ import annotations

import argparse
import json
import os
import stat
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

__all__ = [
    "call_openai_compatible_batch",
    "enrich_lexicon_file",
    "main",
]

_SYSTEM_PROMPT = (
    "You are a meticulous Chinese fiction editor. For every term the user "
    "sends, reply with a concise cross-genre rewriting note (at most 30 "
    "Chinese characters) that helps an author replace genre-locked wording. "
    "Reply with a single strict JSON object mapping each term to its note. "
    "Do not use Markdown fences and do not add commentary."
)


# ---------------------------------------------------------------------------
# HTTP client
# ---------------------------------------------------------------------------


def urlopen(*args: Any, **kwargs: Any) -> Any:
    """Indirection around :func:`urllib.request.urlopen`.

    Keeping a module-level seam lets tests mock either this name or
    ``urllib.request.urlopen`` without touching real networking.
    """

    return urllib.request.urlopen(*args, **kwargs)


def _extract_json_object(content: str) -> dict[str, Any]:
    """Parse a JSON object from model content, tolerating Markdown fences."""

    text = content.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].strip().startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    return json.loads(text)


def call_openai_compatible_batch(
    entries: list[dict[str, Any]],
    meta: dict[str, Any],
    *,
    base_url: str,
    api_key: str,
    model: str,
    timeout: float = 30.0,
) -> dict[str, str]:
    """Ask an OpenAI-compatible chat endpoint for per-term notes.

    Raises :class:`RuntimeError` with a sanitized message on HTTP, network,
    timeout, or response-shape failures. The message never contains the API
    key or any request header.
    """

    terms = [
        str(entry.get("term", "")).strip()
        for entry in entries
        if isinstance(entry, dict) and str(entry.get("term", "")).strip()
    ]

    user_payload = {
        "meta": meta,
        "terms": terms,
    }
    payload = {
        "model": model,
        "temperature": 0.2,
        "messages": [
            {"role": "system", "content": _SYSTEM_PROMPT},
            {
                "role": "user",
                "content": json.dumps(
                    user_payload, ensure_ascii=False, indent=2
                ),
            },
        ],
    }
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    url = base_url.rstrip("/") + "/chat/completions"
    request = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
    )

    try:
        with urlopen(request, timeout=timeout) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        raise RuntimeError(
            f"LLM request failed with HTTP {exc.code}: {exc.reason}"
        ) from None
    except urllib.error.URLError as exc:
        raise RuntimeError(f"LLM request failed: {exc.reason}") from None
    except TimeoutError:
        raise RuntimeError("LLM request timed out") from None
    except OSError as exc:
        detail = exc.strerror or "network error"
        raise RuntimeError(f"LLM request failed: {detail}") from None

    try:
        if isinstance(raw, bytes):
            decoded = raw.decode("utf-8")
        else:
            decoded = str(raw)
        envelope = json.loads(decoded)
        content = envelope["choices"][0]["message"]["content"]
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise RuntimeError(
            "LLM response was not valid UTF-8 JSON"
        ) from None
    except (KeyError, IndexError, TypeError):
        raise RuntimeError(
            "LLM response JSON did not contain chat completion content"
        ) from None

    if not isinstance(content, str):
        raise RuntimeError(
            "LLM response JSON did not contain chat completion content"
        )

    try:
        mapping = _extract_json_object(content)
    except json.JSONDecodeError:
        raise RuntimeError(
            "LLM response content was not valid JSON"
        ) from None

    if not isinstance(mapping, dict):
        raise RuntimeError("LLM response content must be a JSON object")

    return {
        str(key): str(value)
        for key, value in mapping.items()
        if str(key).strip() and str(value).strip()
    }


# ---------------------------------------------------------------------------
# Atomic persistence
# ---------------------------------------------------------------------------


def _atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    """Write *data* to *path* atomically with a trailing newline."""

    directory = path.parent
    original_mode = (
        stat.S_IMODE(path.stat().st_mode) if path.exists() else None
    )
    temp_name = ""
    handle = tempfile.NamedTemporaryFile(
        "w",
        encoding="utf-8",
        dir=directory,
        prefix=path.name + ".",
        suffix=".tmp",
        delete=False,
    )
    try:
        temp_name = handle.name
        with handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        if original_mode is not None:
            os.chmod(temp_name, original_mode)
        os.replace(temp_name, path)
        temp_name = ""
    finally:
        if temp_name:
            try:
                os.unlink(temp_name)
            except OSError:
                pass


# ---------------------------------------------------------------------------
# Enrichment
# ---------------------------------------------------------------------------


def _is_blank_note(entry: dict[str, Any]) -> bool:
    return not str(entry.get("note") or "").strip()


def _resolve_env_caller(timeout: float) -> Callable[
    [list[dict[str, Any]], dict[str, Any]], dict[str, str]
]:
    """Build the default caller, reading environment variables lazily."""

    base_url = os.environ.get("CFL_LLM_BASE_URL", "").strip()
    api_key = os.environ.get("CFL_LLM_API_KEY", "").strip()
    model = os.environ.get("CFL_LLM_MODEL", "").strip()

    missing = [
        name
        for name, value in (
            ("CFL_LLM_BASE_URL", base_url),
            ("CFL_LLM_API_KEY", api_key),
            ("CFL_LLM_MODEL", model),
        )
        if not value
    ]
    if missing:
        raise ValueError(
            "missing required environment variable(s): " + ", ".join(missing)
        )

    def _caller(
        batch_entries: list[dict[str, Any]], meta: dict[str, Any]
    ) -> dict[str, str]:
        return call_openai_compatible_batch(
            batch_entries,
            meta,
            base_url=base_url,
            api_key=api_key,
            model=model,
            timeout=timeout,
        )

    return _caller


def enrich_lexicon_file(
    path: Path,
    *,
    llm_caller: Callable[
        [list[dict[str, Any]], dict[str, Any]], dict[str, str]
    ]
    | None = None,
    batch_size: int = 30,
    timeout: float = 30.0,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Fill empty notes in *path*, persisting atomically after each batch."""

    if batch_size < 1:
        raise ValueError("batch_size must be >= 1")
    if timeout <= 0:
        raise ValueError("timeout must be > 0")

    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"lexicon file not found: {path}")

    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("lexicon JSON top-level value must be an object")

    entries = raw.get("entries")
    if not isinstance(entries, list):
        raise ValueError("lexicon JSON must contain an 'entries' list")

    pending = [
        entry
        for entry in entries
        if isinstance(entry, dict) and _is_blank_note(entry)
    ]

    if dry_run:
        return {
            "pending": len(pending),
            "updated": 0,
            "batches": (
                (len(pending) + batch_size - 1) // batch_size
                if pending
                else 0
            ),
            "dry_run": True,
        }

    meta = {
        "lexicon_key": str(raw.get("lexicon_key", "")),
        "name": str(raw.get("name", "")),
        "description": str(raw.get("description", "")),
    }

    caller = llm_caller
    updated = 0
    batches_completed = 0

    for start in range(0, len(pending), batch_size):
        if caller is None:
            caller = _resolve_env_caller(timeout)

        batch = pending[start : start + batch_size]
        result = caller(batch, dict(meta))
        if not isinstance(result, dict):
            raise RuntimeError("llm_caller must return a mapping")

        for entry in batch:
            if not _is_blank_note(entry):
                continue
            term = str(entry.get("term", "")).strip()
            note = result.get(term)
            if note is None:
                continue
            note_text = str(note)
            if note_text.strip():
                entry["note"] = note_text
                updated += 1

        _atomic_write_json(path, raw)
        batches_completed += 1

    return {
        "pending": len(pending),
        "updated": updated,
        "batches_completed": batches_completed,
        "dry_run": False,
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Fill empty lexicon notes with concise cross-genre hints via an "
            "OpenAI-compatible endpoint."
        ),
    )
    parser.add_argument("lexicon", help="Path to a lexicon JSON file.")
    parser.add_argument(
        "--batch-size",
        type=int,
        default=30,
        help="Number of pending entries per request (default: 30).",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=30.0,
        help="Per-request timeout in seconds (default: 30).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Report pending work without calling the model or writing files.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    try:
        summary = enrich_lexicon_file(
            Path(args.lexicon),
            batch_size=args.batch_size,
            timeout=args.timeout,
            dry_run=args.dry_run,
        )
    except (ValueError, OSError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
