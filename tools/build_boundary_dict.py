#!/usr/bin/env python3
"""Build the reproducible ``common/zh_boundary_dict.txt`` boundary dictionary.

Usage::

    python3 tools/build_boundary_dict.py [--input PATH] [--source-url URL] \
        [--top N] [--version X] [--output PATH] [--date YYYY-MM-DD]

Without ``--input`` the word-frequency list is downloaded from
*--source-url* (jieba's ``dict.txt`` by default); pass ``--input`` for a fully
offline, reproducible build. Only pure-CJK words of 2-3 characters survive the
filter, which keeps single characters and long idioms out of the boundary set.
Only the Python standard library is used.
"""

from __future__ import annotations

import argparse
import datetime
import json
import sys
import urllib.request
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from cfl.ac_automaton import normalize_text_1to1  # noqa: E402
from cfl.segmenter import is_pure_cjk  # noqa: E402

DEFAULT_SOURCE_URL = (
    "https://raw.githubusercontent.com/fxsjy/jieba/master/jieba/dict.txt"
)
DEFAULT_OUTPUT = _REPO_ROOT / "common" / "zh_boundary_dict.txt"
DEFAULT_TOP = 40000
DEFAULT_VERSION = "1.0.0"

_PRESENT_WORDS = ("严禁", "地方", "门禁", "软禁", "监禁", "违禁", "查禁")
_ABSENT_WORDS = ("狂风暴雨", "八仙过海")


def _read_source_text(args: argparse.Namespace) -> str:
    """Return the source word-frequency text from *args* (file or URL)."""

    if args.input is not None:
        return args.input.read_text(encoding="utf-8-sig")

    with urllib.request.urlopen(args.source_url, timeout=60) as response:
        payload = response.read()
    return payload.decode("utf-8-sig")


def _parse_word_frequencies(text: str) -> tuple[int, dict[str, float], int]:
    """Parse ``word freq [pos]`` lines into ``(raw_lines, freqs, eligible)``.

    ``freqs`` is keyed by normalized word and keeps the maximum frequency seen,
    so normalization-induced duplicates collapse to their strongest entry.
    ``eligible`` counts the lines that pass the pure-CJK 2-3 character filter.
    """

    raw_lines = 0
    eligible = 0
    freqs: dict[str, float] = {}

    for line in text.splitlines():
        if not line.strip():
            continue
        raw_lines += 1

        parts = line.split()
        if len(parts) < 2:
            continue
        try:
            freq: float = int(parts[1])
        except ValueError:
            try:
                freq = float(parts[1])
            except ValueError:
                continue

        word = normalize_text_1to1(parts[0])
        if not is_pure_cjk(word) or not 2 <= len(word) <= 3:
            continue

        eligible += 1
        freqs[word] = max(freqs.get(word, float("-inf")), freq)

    return raw_lines, freqs, eligible


def _select_top_words(freqs: dict[str, float], top: int) -> list[str]:
    """Return the top *top* words by frequency, sorted lexicographically."""

    ranked = sorted(freqs.items(), key=lambda item: (-item[1], item[0]))
    return sorted(word for word, _ in ranked[:top])


def _load_lexicon_2char_literals() -> set[str]:
    """Return every built-in 2-character literal term, normalized."""

    literals: set[str] = set()
    lexicon_dir = _REPO_ROOT / "lexicons"
    if not lexicon_dir.is_dir():
        return literals

    for path in sorted(lexicon_dir.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        entries = data.get("entries") if isinstance(data, dict) else None
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            term = entry.get("term")
            if not isinstance(term, str) or not term:
                continue
            if entry.get("match_mode", "literal") != "literal":
                continue
            normalized = normalize_text_1to1(term)
            if len(normalized) == 2:
                literals.add(normalized)
    return literals


def _render(words: list[str], *, version: str, source: str, date: str, top: int) -> str:
    lines = [
        f"# version: {version}",
        f"# source: {source}",
        "# license: MIT (fxsjy/jieba)",
        f"# generated_at: {date}",
        (
            f"# filter: pure CJK 2-3 char top {top} by frequency "
            "(excludes 1-char and >=4-char idioms)"
        ),
    ]
    lines.extend(words)
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Build the reproducible zh boundary dictionary from a "
            "word-frequency list."
        )
    )
    parser.add_argument(
        "--input",
        type=Path,
        default=None,
        help="Local dict.txt file (omit to download --source-url)",
    )
    parser.add_argument(
        "--source-url",
        default=DEFAULT_SOURCE_URL,
        help=f"Download URL recorded in the header (default: {DEFAULT_SOURCE_URL})",
    )
    parser.add_argument(
        "--top",
        type=int,
        default=DEFAULT_TOP,
        help=f"Keep this many words by frequency (default: {DEFAULT_TOP})",
    )
    parser.add_argument(
        "--version",
        default=DEFAULT_VERSION,
        help=f"Dictionary version recorded in the header (default: {DEFAULT_VERSION})",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help="Output path (default: common/zh_boundary_dict.txt)",
    )
    parser.add_argument(
        "--date",
        default=None,
        help="Generation date as YYYY-MM-DD (default: today)",
    )
    args = parser.parse_args(argv)

    if args.top < 1:
        parser.error("--top must be >= 1")

    if args.date is None:
        date = datetime.date.today().isoformat()
    else:
        try:
            date = datetime.date.fromisoformat(args.date).isoformat()
        except ValueError:
            parser.error(f"--date must be YYYY-MM-DD, got {args.date!r}")

    text = _read_source_text(args)
    raw_lines, freqs, eligible = _parse_word_frequencies(text)
    words = _select_top_words(freqs, args.top)

    payload = _render(
        words,
        version=args.version,
        source=args.source_url,
        date=date,
        top=args.top,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(payload)

    builtin_2char = _load_lexicon_2char_literals()
    overlap = sorted(builtin_2char.intersection(words))

    print(f"raw_lines: {raw_lines}")
    print(f"eligible_2_3_cjk: {eligible}")
    print(f"kept_count: {len(words)}")
    print(f"output_path: {args.output}")
    print(f"overlap_with_builtin_2char_literals: {len(overlap)}")
    if overlap:
        print(f"overlap_sample: {' '.join(overlap[:20])}")

    word_set = set(words)
    present = [word for word in _PRESENT_WORDS if word in word_set]
    absent = [word for word in _ABSENT_WORDS if word not in word_set]
    print(f"spot_check_present: {' '.join(present) or '-'}")
    print(f"spot_check_absent: {' '.join(absent) or '-'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
