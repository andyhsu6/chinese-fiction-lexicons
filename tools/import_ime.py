#!/usr/bin/env python3
"""Command-line importer/cleaner for native IME lexicons.

Thin standard-library wrapper around :mod:`cfl.importer`. It auto-detects the
input format from the file suffix, prints a cleaning preview, and optionally
commits the cleaned entries into a Spec §2.1 domain lexicon JSON file.

Examples::

    python3 tools/import_ime.py my.dict.yaml --preview
    python3 tools/import_ime.py my.scel --preview --json
    python3 tools/import_ime.py words.txt --output lexicons/custom.json \
        --lexicon-key lexicon:custom --name "自定义词库"
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Iterable

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:  # allow running directly from a checkout
    sys.path.insert(0, str(_REPO_ROOT))

from cfl.importer import (  # noqa: E402  (import after sys.path tweak)
    commit_import_to_lexicon,
    parse_csv_text,
    parse_json_terms,
    parse_plain_txt,
    parse_rime_dict_yaml,
    parse_scel_bytes,
    preview_import,
)
from cfl.models import ImportPreviewResult  # noqa: E402

__all__ = ["detect_format", "load_raw_terms", "main"]

_YAML_SUFFIXES = (".dict.yaml", ".yaml", ".yml")


def detect_format(path: Path) -> str:
    """Return the logical format name for *path* based on its suffix."""

    name = path.name.lower()
    if name.endswith(".scel"):
        return "scel"
    if name.endswith(_YAML_SUFFIXES):
        return "yaml"
    if name.endswith(".csv"):
        return "csv"
    if name.endswith(".json"):
        return "json"
    if name.endswith(".txt"):
        return "txt"
    raise ValueError(f"unsupported input format for {path.name!r}")


def load_raw_terms(path: Path) -> list[str | tuple[str, str]]:
    """Read *path* and return raw terms for :func:`preview_import`."""

    fmt = detect_format(path)
    if fmt == "scel":
        _title, words = parse_scel_bytes(path.read_bytes())
        return list(words)
    text = path.read_text(encoding="utf-8")
    if fmt == "yaml":
        return list(parse_rime_dict_yaml(text))
    if fmt == "csv":
        return list(parse_csv_text(text))
    if fmt == "json":
        return list(parse_json_terms(text))
    return list(parse_plain_txt(text))


def _preview_payload(result: ImportPreviewResult) -> dict:
    return {
        "source_name": result.source_name,
        "total_raw": result.total_raw,
        "counts": {
            "kept": len(result.kept),
            "common_flagged": len(result.common_flagged),
            "duplicates": len(result.duplicates),
            "filtered": len(result.filtered),
        },
        "kept": [asdict(item) for item in result.kept],
        "common_flagged": [asdict(item) for item in result.common_flagged],
        "duplicates": [asdict(item) for item in result.duplicates],
        "filtered": [asdict(item) for item in result.filtered],
    }


def _print_preview(result: ImportPreviewResult, *, as_json: bool) -> None:
    if as_json:
        print(json.dumps(_preview_payload(result), ensure_ascii=False, indent=2))
        return
    counts = (
        f"kept={len(result.kept)} "
        f"common_flagged={len(result.common_flagged)} "
        f"duplicates={len(result.duplicates)} "
        f"filtered={len(result.filtered)}"
    )
    print(f"Source: {result.source_name} (raw={result.total_raw})")
    print(f"Preview: {counts}")
    for item in result.kept:
        print(f"  keep: {item.term} [{item.category}]")
    for item in result.common_flagged:
        print(f"  common: {item.term}")
    for item in result.filtered:
        print(f"  filtered({item.reason}): {item.term!r}")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Import and clean native IME lexicons."
    )
    parser.add_argument("input_file", type=Path, help="input .scel/.yaml/.csv/.json/.txt")
    parser.add_argument(
        "--preview", action="store_true", help="only print a cleaning preview"
    )
    parser.add_argument(
        "--output", type=Path, default=None, help="commit cleaned entries to this JSON"
    )
    parser.add_argument(
        "--lexicon-key", default="lexicon:custom", help="lexicon_key for new files"
    )
    parser.add_argument("--name", default="自定义词库", help="lexicon display name")
    parser.add_argument("--category", default="导入词条", help="default entry category")
    parser.add_argument(
        "--include-common",
        action="store_true",
        help="also commit everyday common words",
    )
    parser.add_argument(
        "--max-len", type=int, default=12, help="maximum term length in characters"
    )
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    return parser


def main(argv: Iterable[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    if not args.input_file.is_file():
        print(f"error: input file not found: {args.input_file}", file=sys.stderr)
        return 2

    try:
        raw_terms = load_raw_terms(args.input_file)
        result = preview_import(
            raw_terms,
            max_len=args.max_len,
            source_name=args.input_file.name,
        )
    except (ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.output is not None and not args.preview:
        selected = list(result.kept)
        if args.include_common:
            selected.extend(result.common_flagged)
        try:
            added = commit_import_to_lexicon(
                args.output,
                selected,
                lexicon_key=args.lexicon_key,
                name=args.name,
                description="",
                default_category=args.category,
                include_common=True,
            )
        except (ValueError, OSError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2

        if args.json:
            print(
                json.dumps(
                    {
                        "output": str(args.output),
                        "added": added,
                        "source_name": result.source_name,
                        "total_raw": result.total_raw,
                        "counts": {
                            "kept": len(result.kept),
                            "common_flagged": len(result.common_flagged),
                            "duplicates": len(result.duplicates),
                            "filtered": len(result.filtered),
                        },
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
        else:
            print(
                f"Committed {added} new entr{'y' if added == 1 else 'ies'} "
                f"to {args.output}"
            )
            print(
                f"Source: {result.source_name} (raw={result.total_raw}); "
                f"kept={len(result.kept)} "
                f"common_flagged={len(result.common_flagged)} "
                f"duplicates={len(result.duplicates)} "
                f"filtered={len(result.filtered)}"
            )
        return 0

    _print_preview(result, as_json=args.json)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
