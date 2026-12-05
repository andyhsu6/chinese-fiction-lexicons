"""Strict 1:1 normalization and a pure-Python Aho-Corasick matcher.

Only the standard library is used. The normalization step guarantees that the
normalized string has exactly the same length as the input, so match offsets
can always be sliced back against the original text.
"""

from __future__ import annotations

import unicodedata
from collections import deque
from typing import Any, Iterable

__all__ = [
    "normalize_text_1to1",
    "is_ascii_word",
    "check_ascii_boundary",
    "AhoCorasickMatcher",
    "filter_exempt_spans",
    "dedupe_contained_hits",
]

_ASCII_UPPER_A = ord("A")
_ASCII_UPPER_Z = ord("Z")
_ASCII_LOWER_A = ord("a")
_ASCII_LOWER_Z = ord("z")
_ASCII_ZERO = ord("0")
_ASCII_NINE = ord("9")

# Per-character memo tables for the default (no char_map) normalization path.
# They are keyed by the input character and hold only single-character results.
_FOLD_CACHE: dict[str, str] = {}
_NOFOLD_CACHE: dict[str, str] = {}


def _is_ascii_letter(ch: str) -> bool:
    return bool(ch) and (
        _ASCII_UPPER_A <= ord(ch) <= _ASCII_UPPER_Z
        or _ASCII_LOWER_A <= ord(ch) <= _ASCII_LOWER_Z
    )


def _is_ascii_alnum(ch: str) -> bool:
    if not ch:
        return False
    code = ord(ch)
    return (
        _ASCII_UPPER_A <= code <= _ASCII_UPPER_Z
        or _ASCII_LOWER_A <= code <= _ASCII_LOWER_Z
        or _ASCII_ZERO <= code <= _ASCII_NINE
    )


def _validate_char_map(char_map: dict[str, str] | None) -> None:
    """Validate that every ``char_map`` key and value is a single character."""

    if char_map is None:
        return
    for key, value in char_map.items():
        if len(key) != 1 or len(value) != 1:
            raise ValueError(
                "char_map keys and values must each have length 1: "
                f"{key!r} -> {value!r}"
            )


def _normalize_with_cache(
    text: str,
    char_map: dict[str, str] | None,
    fold_ascii_case: bool,
    cache: dict[str, str],
) -> str:
    """Normalize *text* 1:1 using a caller-supplied per-character cache."""

    if not text:
        return text

    out: list[str] = []
    append = out.append
    for original in text:
        mapped = cache.get(original)
        if mapped is None:
            ch = unicodedata.normalize("NFKC", original)
            if len(ch) != 1:
                ch = original
            if fold_ascii_case and "A" <= ch <= "Z":
                ch = chr(ord(ch) + 32)
            if char_map is not None:
                ch = char_map.get(ch, ch)
            cache[original] = ch
            mapped = ch
        append(mapped)
    return "".join(out)


def normalize_text_1to1(
    text: str,
    char_map: dict[str, str] | None = None,
    *,
    fold_ascii_case: bool = True,
) -> str:
    """Normalize *text* while guaranteeing ``len(result) == len(text)``.

    Each character is processed independently, in this order:

    1. NFKC is applied only when it still yields a single character.
    2. ASCII ``A-Z`` are lowercased (never non-ASCII characters).
    3. ``char_map`` is applied **after** the single-char NFKC step and the
       ASCII ``A-Z`` lowercasing, so mapped targets are used verbatim.

    ``char_map`` keys and values must each be exactly one character long.
    """

    _validate_char_map(char_map)

    if char_map is None:
        cache = _FOLD_CACHE if fold_ascii_case else _NOFOLD_CACHE
    else:
        cache = {}
    return _normalize_with_cache(text, char_map, fold_ascii_case, cache)


def is_ascii_word(term: str) -> bool:
    """Return ``True`` for non-empty ASCII text containing a letter or digit."""

    if not term:
        return False
    has_alnum = False
    for ch in term:
        if ord(ch) >= 128:
            return False
        if (
            _ASCII_UPPER_A <= ord(ch) <= _ASCII_UPPER_Z
            or _ASCII_LOWER_A <= ord(ch) <= _ASCII_LOWER_Z
            or _ASCII_ZERO <= ord(ch) <= _ASCII_NINE
        ):
            has_alnum = True
    return has_alnum


def check_ascii_boundary(
    norm_text: str,
    start: int,
    end: int,
    norm_term: str,
) -> bool:
    """Return ``True`` when *norm_term* has valid ASCII word boundaries.

    The boundary rules are intentionally class-based (see Spec §1.4):

    * Pure ASCII letter terms (``[A-Za-z]+``) forbid adjacent ASCII **letters**
      only. This lets ``HP`` match in ``HP100`` while still rejecting it inside
      ``PHP``. Cross-class collisions such as ``MP3``/``MP4`` are intentionally
      allowed at this layer and are expected to be handled through per-entry
      exemptions rather than by tightening letter boundaries.
    * Terms containing a digit or underscore (``5G``, ``996``, ``P0``) forbid
      adjacent ASCII **alphanumerics**, so ``5G`` is rejected inside ``25G``
      and ``15GB``.
    * Endpoint-symbol terms (``C++``, ``.NET``) are checked per endpoint: an
      alphanumeric endpoint forbids an adjacent alphanumeric, while a symbol
      endpoint forbids an adjacent identical symbol. Thus ``C++`` matches in
      ``用C++开发`` but not in ``C+++`` or ``AC++``.
    """

    if not is_ascii_word(norm_term):
        return True

    left = norm_text[start - 1] if start > 0 else ""
    right = norm_text[end] if end < len(norm_text) else ""

    pure_letters = all(_is_ascii_letter(ch) for ch in norm_term)
    if pure_letters:
        return not _is_ascii_letter(left) and not _is_ascii_letter(right)

    has_digit_or_underscore = any(
        ("0" <= ch <= "9") or ch == "_" for ch in norm_term
    )
    if has_digit_or_underscore:
        return not _is_ascii_alnum(left) and not _is_ascii_alnum(right)

    # Endpoint symbols such as ``C++`` or ``.NET``.
    first = norm_term[0]
    last = norm_term[-1]
    if _is_ascii_alnum(first):
        if _is_ascii_alnum(left):
            return False
    elif left == first:
        return False
    if _is_ascii_alnum(last):
        if _is_ascii_alnum(right):
            return False
    elif right == last:
        return False
    return True


class AhoCorasickMatcher:
    """Pure-Python Aho-Corasick automaton with 1:1 normalization."""

    def __init__(
        self,
        patterns: Iterable[tuple[str, Any]],
        *,
        char_map: dict[str, str] | None = None,
    ) -> None:
        # Validate once, then reuse an instance-level cache for every pattern
        # insertion and match call.
        _validate_char_map(char_map)
        self._char_map = char_map
        self._norm_cache: dict[str, str] = {}

        # goto[state][char] -> next state
        self._goto: list[dict[str, int]] = [{}]
        self._fail: list[int] = [0]
        # out[state] -> list of (original_term, payload)
        self._out: list[list[tuple[str, Any]]] = [[]]

        goto = self._goto
        fail = self._fail
        out = self._out
        for term, payload in patterns:
            if not term:
                continue
            norm = _normalize_with_cache(
                term, char_map, True, self._norm_cache
            )
            if not norm:
                continue
            state = 0
            for ch in norm:
                children = goto[state]
                nxt = children.get(ch)
                if nxt is None:
                    nxt = len(goto)
                    children[ch] = nxt
                    goto.append({})
                    fail.append(0)
                    out.append([])
                state = nxt
            out[state].append((term, payload))

        self._build_failure_links()

    def _build_failure_links(self) -> None:
        goto = self._goto
        fail = self._fail
        out = self._out
        queue: deque[int] = deque()
        for nxt in goto[0].values():
            queue.append(nxt)

        while queue:
            state = queue.popleft()
            fail_state = fail[state]
            for ch, nxt in goto[state].items():
                f = fail_state
                while f and ch not in goto[f]:
                    f = fail[f]
                candidate = goto[f].get(ch)
                if candidate is not None and candidate != nxt:
                    fail[nxt] = candidate
                else:
                    fail[nxt] = 0
                inherited = out[fail[nxt]]
                if inherited:
                    out[nxt] = out[nxt] + inherited
                queue.append(nxt)

    def iter_matches(
        self,
        text: str,
        *,
        normalized: str | None = None,
    ) -> list[tuple[int, int, str, Any]]:
        """Return ``(start, end, original_term, payload)`` matches in *text*.

        When ``normalized`` is provided it must have been produced with the
        same ``char_map`` used to build this matcher and with
        ``fold_ascii_case=True``; otherwise the offsets and patterns may not
        line up. If omitted, *text* is normalized with the matcher's own
        ``char_map`` (ASCII case folded).
        """

        if normalized is not None:
            if len(normalized) != len(text):
                raise ValueError(
                    "normalized text length must match original text length: "
                    f"{len(normalized)} != {len(text)}"
                )
            norm = normalized
        else:
            norm = _normalize_with_cache(
                text, self._char_map, True, self._norm_cache
            )

        goto = self._goto
        fail = self._fail
        out = self._out
        results: list[tuple[int, int, str, Any]] = []
        state = 0
        for index, ch in enumerate(norm):
            while state and ch not in goto[state]:
                state = fail[state]
            state = goto[state].get(ch, 0)
            outputs = out[state]
            if outputs:
                end = index + 1
                for term, payload in outputs:
                    results.append((end - len(term), end, term, payload))
        return results


def filter_exempt_spans(
    hits: Iterable[tuple[int, int, str, Any]],
    exempt_spans: Iterable[tuple[int, int, str | None]],
) -> list[tuple[int, int, str, Any]]:
    """Drop hits fully contained in an exempt span.

    A span with ``target_term is None`` exempts every term; otherwise only the
    matching term is exempted.
    """

    spans = list(exempt_spans)
    if not spans:
        return list(hits)

    kept: list[tuple[int, int, str, Any]] = []
    for hit in hits:
        h_start, h_end, h_term, _ = hit
        suppressed = False
        for e_start, e_end, target in spans:
            if e_start <= h_start and h_end <= e_end:
                if target is None or target == h_term:
                    suppressed = True
                    break
        if not suppressed:
            kept.append(hit)
    return kept


def dedupe_contained_hits(
    hits: Iterable[tuple[int, int, str, Any]],
) -> list[tuple[int, int, str, Any]]:
    """Remove hits strictly contained in a strictly longer hit, then sort."""

    items = list(hits)
    kept: list[tuple[int, int, str, Any]] = []
    for hit in items:
        s1, e1 = hit[0], hit[1]
        length1 = e1 - s1
        contained = any(
            other is not hit
            and other[0] <= s1
            and e1 <= other[1]
            and (other[1] - other[0]) > length1
            for other in items
        )
        if not contained:
            kept.append(hit)
    kept.sort(key=lambda h: (h[0], -(h[1] - h[0]), h[2]))
    return kept
