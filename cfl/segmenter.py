"""Pure-CJK boundary segmentation for Chinese boundary-dictionary lookups.

Only the standard library is used. :class:`BuiltinZhSegmenter` splits each
maximal CJK run with forward/backward maximum matching against a word set and
returns ``(start, end)`` offsets into the *original* text, so the caller can
use those offsets as hard token boundaries (e.g. to reject a lexicon term that
straddles two genuine words).

The dictionary is loaded from ``common/zh_boundary_dict.txt`` by default and
cached on ``(st_mtime_ns, st_size)`` so repeated calls stay cheap.
"""

from __future__ import annotations

from bisect import bisect_right
from pathlib import Path
from typing import Callable, Iterable

from cfl.ac_automaton import normalize_text_1to1

__all__ = [
    "Segmenter",
    "DEFAULT_BOUNDARY_DICT_PATH",
    "is_pure_cjk",
    "load_boundary_dict",
    "BuiltinZhSegmenter",
    "get_builtin_segmenter",
    "build_boundary_sets",
    "build_boundary_index",
    "span_is_covered",
]

Segmenter = Callable[[str], Iterable[tuple[int, int]]]

DEFAULT_BOUNDARY_DICT_PATH: Path = (
    Path(__file__).resolve().parents[1] / "common" / "zh_boundary_dict.txt"
)

_CJK_MIN_BASIC = "\u3400"
_CJK_MAX_BASIC = "\u4dbf"
_CJK_MIN_UNIFIED = "\u4e00"
_CJK_MAX_UNIFIED = "\u9fff"

# path -> (st_mtime_ns, st_size, words, max_word_len)
_DICT_CACHE: dict[Path, tuple[int, int, frozenset[str], int]] = {}

# path -> ((st_mtime_ns, st_size), segmenter)
_SEGMENTER_CACHE: dict[Path, tuple[tuple[int, int], "BuiltinZhSegmenter"]] = {}


def _is_cjk_char(ch: str) -> bool:
    """Return ``True`` iff *ch* is in the CJK extension-A or unified block."""

    return bool(ch) and (
        _CJK_MIN_BASIC <= ch <= _CJK_MAX_BASIC
        or _CJK_MIN_UNIFIED <= ch <= _CJK_MAX_UNIFIED
    )


def is_pure_cjk(text: str) -> bool:
    """Return ``True`` iff *text* is non-empty and every character is CJK."""

    return bool(text) and all(_is_cjk_char(ch) for ch in text)


def load_boundary_dict(path: Path | None = None) -> tuple[frozenset[str], int]:
    """Load the boundary word set from *path* (default: shipped dictionary).

    Lines are stripped; blank lines and ``#`` comments are skipped. Every
    surviving line is normalized via :func:`normalize_text_1to1`. The parsed
    result is cached per resolved path and invalidated when the file's
    ``st_mtime_ns`` or ``st_size`` changes.
    """

    target = Path(path or DEFAULT_BOUNDARY_DICT_PATH).resolve()
    st = target.stat()
    mtime_ns = st.st_mtime_ns
    size = st.st_size

    cached = _DICT_CACHE.get(target)
    if cached is not None and cached[0] == mtime_ns and cached[1] == size:
        return cached[2], cached[3]

    words: set[str] = set()
    with target.open("r", encoding="utf-8") as handle:
        for line in handle.read().splitlines():
            raw = line.strip()
            if not raw or raw.startswith("#"):
                continue
            word = normalize_text_1to1(raw)
            if word:
                words.add(word)

    max_word_len = max((len(word) for word in words), default=0)
    frozen = frozenset(words)
    _DICT_CACHE[target] = (mtime_ns, size, frozen, max_word_len)
    _SEGMENTER_CACHE.pop(target, None)
    return frozen, max_word_len


def _forward_max_match(
    run: str,
    words: frozenset[str],
    max_word_len: int,
) -> list[tuple[int, int]]:
    """Greedy longest-match segmentation scanning left to right."""

    n = len(run)
    tokens: list[tuple[int, int]] = []
    i = 0
    while i < n:
        limit = min(max_word_len, n - i)
        for length in range(limit, 0, -1):
            if run[i : i + length] in words:
                tokens.append((i, i + length))
                i += length
                break
        else:
            tokens.append((i, i + 1))
            i += 1
    return tokens


def _backward_max_match(
    run: str,
    words: frozenset[str],
    max_word_len: int,
) -> list[tuple[int, int]]:
    """Greedy longest-match segmentation scanning right to left, then reversed."""

    j = len(run)
    tokens: list[tuple[int, int]] = []
    while j > 0:
        limit = min(max_word_len, j)
        for length in range(limit, 0, -1):
            if run[j - length : j] in words:
                tokens.append((j - length, j))
                j -= length
                break
        else:
            tokens.append((j - 1, j))
            j -= 1
    tokens.reverse()
    return tokens


def _score(tokens: list[tuple[int, int]]) -> tuple[int, int]:
    """Rank a segmentation by (token count, number of single-char tokens)."""

    return len(tokens), sum(1 for s, e in tokens if e - s == 1)


class BuiltinZhSegmenter:
    """Segment pure-CJK runs with FMM/BMM maximum matching.

    Non-CJK characters are never part of a token; each output ``(start, end)``
    pair addresses the original ``text`` passed to :meth:`__call__`.
    """

    def __init__(self, words: frozenset[str], max_word_len: int) -> None:
        self._words = words
        self._max_word_len = max(0, int(max_word_len))

    def __call__(self, text: str) -> list[tuple[int, int]]:
        if not text:
            return []

        spans: list[tuple[int, int]] = []
        n = len(text)
        index = 0
        while index < n:
            if not _is_cjk_char(text[index]):
                index += 1
                continue
            run_start = index
            index += 1
            while index < n and _is_cjk_char(text[index]):
                index += 1
            run_end = index
            run = text[run_start:run_end]

            if self._max_word_len <= 1 or not self._words:
                spans.extend(
                    (run_start + i, run_start + i + 1)
                    for i in range(len(run))
                )
                continue

            fmm = _forward_max_match(run, self._words, self._max_word_len)
            bmm = _backward_max_match(run, self._words, self._max_word_len)
            chosen = bmm if _score(bmm) <= _score(fmm) else fmm
            spans.extend((run_start + s, run_start + e) for s, e in chosen)

        return spans


def get_builtin_segmenter(path: Path | None = None) -> BuiltinZhSegmenter:
    """Return a segmenter for *path*, reusing it while the file is unchanged."""

    target = Path(path or DEFAULT_BOUNDARY_DICT_PATH).resolve()
    words, max_word_len = load_boundary_dict(target)

    dict_entry = _DICT_CACHE[target]
    stamp = (dict_entry[0], dict_entry[1])
    cached = _SEGMENTER_CACHE.get(target)
    if cached is not None and cached[0] == stamp:
        return cached[1]

    segmenter = BuiltinZhSegmenter(words, max_word_len)
    _SEGMENTER_CACHE[target] = (stamp, segmenter)
    return segmenter


def build_boundary_index(
    spans: Iterable[tuple[int, int]],
    text_len: int,
) -> (
    tuple[
        frozenset[int],
        frozenset[int],
        tuple[tuple[int, int], ...],
    ]
    | None
):
    """Build token start/end sets plus coalesced covered intervals.

    Spans are validated with the same rules as :func:`build_boundary_sets`
    (non-``int`` members, ``bool`` members, negative or empty or out-of-range
    offsets are dropped). When no valid span survives, ``None`` is returned.

    The surviving spans are merged into sorted, disjoint, coalesced half-open
    intervals so callers can check whether a whole matched range lies inside
    the union of segmenter output.
    """

    starts: set[int] = set()
    ends: set[int] = set()
    valid: list[tuple[int, int]] = []
    for s, e in spans:
        if isinstance(s, bool) or isinstance(e, bool):
            continue
        if not isinstance(s, int) or not isinstance(e, int):
            continue
        if 0 <= s < e <= text_len:
            starts.add(s)
            ends.add(e)
            valid.append((s, e))

    if not starts:
        return None

    valid.sort()
    merged: list[tuple[int, int]] = []
    for s, e in valid:
        if merged and s <= merged[-1][1]:
            prev_start, prev_end = merged[-1]
            if e > prev_end:
                merged[-1] = (prev_start, e)
        else:
            merged.append((s, e))

    return frozenset(starts), frozenset(ends), tuple(merged)


def span_is_covered(
    covered: tuple[tuple[int, int], ...],
    start: int,
    end: int,
) -> bool:
    """Return ``True`` iff ``[start, end)`` lies inside one covered interval.

    Because *covered* is sorted, disjoint and coalesced, the range is fully
    covered by the union of the original spans iff a single interval contains
    both of its endpoints.
    """

    if not covered:
        return False
    index = bisect_right(covered, (start, float("inf"))) - 1
    if index < 0:
        return False
    iv_start, iv_end = covered[index]
    return iv_start <= start and end <= iv_end


def build_boundary_sets(
    spans: Iterable[tuple[int, int]],
    text_len: int,
) -> tuple[frozenset[int], frozenset[int]] | None:
    """Split *spans* into token start/end sets, or ``None`` when fail-open.

    Invalid spans (non-int members, ``bool`` members, negative or empty or
    out-of-range offsets) are dropped. When no valid span survives, ``None``
    is returned so callers can disable boundary filtering for that text.
    """

    index = build_boundary_index(spans, text_len)
    if index is None:
        return None
    starts, ends, _covered = index
    return starts, ends
