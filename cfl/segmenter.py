"""Pure-CJK boundary segmentation for Chinese boundary-dictionary lookups.

Only the standard library is used. :class:`BuiltinZhSegmenter` splits each
maximal CJK run with a unigram log-probability DAG (dynamic programming over
all dictionary matches) and returns ``(start, end)`` offsets into the
*original* text, so the caller can use those offsets as hard token boundaries
(e.g. to reject a lexicon term that straddles two genuine words).

The dictionary is loaded from ``common/zh_boundary_dict.txt`` by default and
cached on ``(st_mtime_ns, st_size)`` so repeated calls stay cheap. Dictionary
lines may be either ``<word>`` (frequency defaults to ``1``) or
``<word> <freq>``.
"""

from __future__ import annotations

import math
from bisect import bisect_right
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path

from cfl.ac_automaton import normalize_text_1to1

__all__ = [
    "Segmenter",
    "DEFAULT_BOUNDARY_DICT_PATH",
    "is_pure_cjk",
    "load_boundary_dict",
    "load_boundary_dict_with_freqs",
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

# path -> (st_mtime_ns, st_size, freqs, max_word_len)
_DICT_CACHE: dict[Path, tuple[int, int, dict[str, int], int]] = {}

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


def _load_boundary_dict_cached(target: Path) -> tuple[dict[str, int], int]:
    """Load and cache ``(freqs, max_word_len)`` for *target*.

    The returned ``freqs`` dict is the cached instance itself (zero copy);
    public wrappers must hand out a copy instead.
    """

    st = target.stat()
    mtime_ns = st.st_mtime_ns
    size = st.st_size

    cached = _DICT_CACHE.get(target)
    if cached is not None and cached[0] == mtime_ns and cached[1] == size:
        return cached[2], cached[3]

    freqs: dict[str, int] = {}
    with target.open("r", encoding="utf-8-sig") as handle:
        for lineno, line in enumerate(handle, start=1):
            stripped = line.rstrip("\r\n")
            if not stripped.strip():
                continue
            if stripped.lstrip().startswith("#"):
                continue
            raw = stripped.strip(" ")
            parts = raw.split(" ")
            if len(parts) == 1:
                word_raw = parts[0]
                if not word_raw or any(ch.isspace() for ch in word_raw):
                    raise ValueError(
                        f"{target}:{lineno}: word must not contain whitespace: {raw!r}"
                    )
                freq = 1
            elif len(parts) == 2:
                word_raw, freq_raw = parts[0], parts[1]
                if not word_raw or any(ch.isspace() for ch in word_raw):
                    raise ValueError(
                        f"{target}:{lineno}: word must not contain whitespace: {raw!r}"
                    )
                if not (
                    freq_raw.isascii()
                    and freq_raw.isdigit()
                    and not freq_raw.startswith("0")
                ):
                    raise ValueError(
                        f"{target}:{lineno}: frequency must be a positive integer: {raw!r}"
                    )
                freq = int(freq_raw)
            else:
                raise ValueError(
                    f"{target}:{lineno}: expected '<word>' or '<word> <freq>': {raw!r}"
                )
            word = normalize_text_1to1(word_raw)
            if word:
                freqs[word] = max(freqs.get(word, 0), freq)

    max_word_len = max((len(word) for word in freqs), default=0)
    _DICT_CACHE[target] = (mtime_ns, size, freqs, max_word_len)
    _SEGMENTER_CACHE.pop(target, None)
    return freqs, max_word_len


def load_boundary_dict_with_freqs(
    path: Path | None = None,
) -> tuple[dict[str, int], int]:
    """Load ``(freqs, max_word_len)`` from *path*; ``freqs`` is a fresh copy.

    Lines are stripped of the trailing newline and surrounding ASCII spaces,
    then normalized via :func:`normalize_text_1to1`. Lines with an explicit
    frequency keep the larger value when the same normalized word repeats.
    """

    target = Path(path or DEFAULT_BOUNDARY_DICT_PATH).resolve()
    freqs, max_word_len = _load_boundary_dict_cached(target)
    return dict(freqs), max_word_len


def load_boundary_dict(path: Path | None = None) -> tuple[frozenset[str], int]:
    """Load the boundary word set from *path* (default: shipped dictionary).

    Comment/blank lines are skipped; each surviving line is either ``<word>``
    or ``<word> <freq>`` and is normalized via :func:`normalize_text_1to1`.
    The parsed result is cached per resolved path and invalidated when the
    file's ``st_mtime_ns`` or ``st_size`` changes.
    """

    target = Path(path or DEFAULT_BOUNDARY_DICT_PATH).resolve()
    freqs, max_word_len = _load_boundary_dict_cached(target)
    return frozenset(freqs), max_word_len


def _validate_extra_words(extra_words: Iterable[str]) -> tuple[str, ...]:
    """Validate *extra_words* and materialize it into a tuple."""

    if isinstance(extra_words, (str, bytes)):
        raise TypeError("extra_words must be an iterable of str, not a string")
    items = tuple(extra_words)
    for item in items:
        if not isinstance(item, str):
            raise TypeError("extra_words must contain only str items")
    return items


class BuiltinZhSegmenter:
    """Segment pure-CJK runs with a unigram log-probability DAG.

    Non-CJK characters are never part of a token; each output ``(start, end)``
    pair addresses the original ``text`` passed to :meth:`__call__`. Ties are
    resolved in favour of the longer trailing word, which keeps compound
    proper nouns intact.
    """

    def __init__(
        self,
        words: frozenset[str] | Mapping[str, int],
        max_word_len: int,
        *,
        extra_words: Iterable[str] = (),
    ) -> None:
        extra_items = _validate_extra_words(extra_words)

        if isinstance(words, Mapping):
            for word, freq in words.items():
                if (
                    not isinstance(freq, int)
                    or isinstance(freq, bool)
                    or freq < 1
                ):
                    raise ValueError(
                        f"frequency for {word!r} must be a positive int, got {freq!r}"
                    )
            raw_freqs = dict(words)
        else:
            raw_freqs = {word: 1 for word in words}

        if (
            isinstance(max_word_len, bool)
            or not isinstance(max_word_len, int)
            or max_word_len < 0
        ):
            raise ValueError(
                f"max_word_len must be a non-negative int, got {max_word_len!r}"
            )
        max_word_len_cap = max_word_len
        base_words = {
            word: freq
            for word, freq in raw_freqs.items()
            if 1 <= len(word) <= max_word_len_cap
        }
        self._base_max_word_len = max((len(word) for word in base_words), default=0)

        cleaned_extras: list[str] = []
        seen_extras: set[str] = set()
        for raw_w in extra_items:
            word = normalize_text_1to1(raw_w.strip())
            if not is_pure_cjk(word) or len(word) < 2:
                continue
            if word in seen_extras:
                continue
            seen_extras.add(word)
            cleaned_extras.append(word)

        self._long_extra_prefixes: frozenset[str] = frozenset()
        self._extra_max_word_len: int = 0
        self._log_map: dict[str, float] = {}
        self._oov_logp: float = 0.0

        if base_words:
            base_total = sum(base_words.values())
            base_min_freq = min(base_words.values())
            base_max_freq = max(base_words.values())
            extra_weight = max(base_max_freq, 1) * 10
            denom = max(base_total, extra_weight * 2)
            log_total = math.log(denom)
            self._oov_logp = math.log(max(base_min_freq * 0.05, 0.05)) - log_total
            self._log_map = {
                word: math.log(freq) - log_total
                for word, freq in base_words.items()
            }
            extra_logp = math.log(extra_weight) - log_total
            for word in cleaned_extras:
                self._log_map[word] = extra_logp
        elif cleaned_extras:
            denom = len(cleaned_extras) + 1
            log_total = math.log(denom)
            self._oov_logp = math.log(0.05) - log_total
            self._log_map = {word: -log_total for word in cleaned_extras}
        else:
            self._log_map = {}
            self._oov_logp = 0.0

        long_extras = [
            word for word in cleaned_extras if len(word) > self._base_max_word_len
        ]
        if long_extras:
            self._long_extra_prefixes = frozenset(word[:2] for word in long_extras)
            self._extra_max_word_len = max(len(word) for word in long_extras)
        self._max_word_len = max(
            self._base_max_word_len, self._extra_max_word_len
        )

    def _segment_run(self, run: str) -> list[tuple[int, int]]:
        """Return run-local ``(start, end)`` spans for one CJK run."""

        m = len(run)
        if not self._log_map or self._max_word_len <= 1:
            return [(i, i + 1) for i in range(m)]

        dp: list[tuple[float, int]] = [(0.0, m)] * (m + 1)
        log_map = self._log_map
        oov_logp = self._oov_logp
        base_max = self._base_max_word_len
        long_prefixes = self._long_extra_prefixes
        extra_max = self._extra_max_word_len

        for i in range(m - 1, -1, -1):
            best_score = log_map.get(run[i], oov_logp) + dp[i + 1][0]
            best_end = i + 1
            rem = m - i
            lim = base_max if base_max < rem else rem
            if long_prefixes and rem > lim and run[i : i + 2] in long_prefixes:
                lim = extra_max if extra_max < rem else rem
            for length in range(2, lim + 1):
                w_logp = log_map.get(run[i : i + length])
                if w_logp is not None:
                    cand = w_logp + dp[i + length][0]
                    tol = max(1e-12, abs(best_score) * 1e-12)
                    if cand > best_score + tol:
                        best_score = cand
                        best_end = i + length
            dp[i] = (best_score, best_end)

        spans: list[tuple[int, int]] = []
        pos = 0
        while pos < m:
            nxt = dp[pos][1]
            spans.append((pos, nxt))
            pos = nxt
        return spans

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
            spans.extend(
                (run_start + s, run_start + e) for s, e in self._segment_run(run)
            )

        return spans


def get_builtin_segmenter(
    path: Path | None = None,
    *,
    extra_words: Iterable[str] = (),
) -> BuiltinZhSegmenter:
    """Return a segmenter for *path*, reusing it while the file is unchanged.

    When *extra_words* is non-empty the segmenter is built fresh and never
    stored in the module cache, so the cached default segmenter is unaffected.
    """

    extra_tuple = _validate_extra_words(extra_words)
    target = Path(path or DEFAULT_BOUNDARY_DICT_PATH).resolve()
    freqs, max_word_len = _load_boundary_dict_cached(target)

    if extra_tuple:
        return BuiltinZhSegmenter(freqs, max_word_len, extra_words=extra_tuple)

    dict_entry = _DICT_CACHE[target]
    stamp = (dict_entry[0], dict_entry[1])
    cached = _SEGMENTER_CACHE.get(target)
    if cached is not None and cached[0] == stamp:
        return cached[1]

    segmenter = BuiltinZhSegmenter(freqs, max_word_len)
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
