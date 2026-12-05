"""Deterministic builder for ``common/script_purity.json``.

The authoritative source is ``common/tongyong_annex1_source.tsv``, a structured
copy of 《通用规范汉字表》（2013）附件 1. The builder partitions every simplified
character together with its traditional / variant glyphs into four disjoint
mappings:

* ``strict_pairs``: strict 1:1 traditional -> simplified pairs.
* ``trad_only_to_simp``: traditional-only glyphs that fold onto a simplified
  character but must not be flagged in ``zh-Hant`` text.
* ``fold_only_trad_to_simp``: characters that are only folded for lexicon
  matching (never reported as mixed script).
* ``simp_only_to_trad_candidates``: pure simplified characters that are invalid
  in Traditional text, together with their multiple traditional candidates.

Only the Python standard library is used. Run this module directly to
regenerate the JSON table:

    python3 tools/build_script_purity.py [--source PATH] [--output PATH]
"""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

__all__ = [
    "build_script_purity_dict",
    "SOURCE_PATH",
    "OUTPUT_PATH",
]

_REPO_ROOT = Path(__file__).resolve().parent.parent
SOURCE_PATH = _REPO_ROOT / "common" / "tongyong_annex1_source.tsv"
OUTPUT_PATH = _REPO_ROOT / "common" / "script_purity.json"

_SCHEMA_VERSION = "1.0"
_VERSION = "1.0.0"
_AUTHORITY = (
    "《通用规范汉字表》（2013）附件1《规范字与繁体字、异体字对照表》"
    "+ 港台通行繁体补齐"
)
_DESCRIPTION = (
    "权威常用汉字简繁四分区对照库（严格双射表 + 纯繁独占多对一表"
    " + 仅折叠多对一表 + 纯简独占多候选表）"
)

# Explicit fold-only entries: characters that must never be reported as mixed
# script even though they map onto a simplified character.
_FOLD_EXPLICIT: dict[str, str] = {
    "麼": "么",  # U+9EBC, standard Traditional form of 么 (U+9EBD is a variant)
}

# HK/TW 1:1 promotions that are preferred over the Annex 1 side form.
_CURATED_STRICT: dict[str, str] = {
    "眾": "众",
    "雞": "鸡",
    "牆": "墙",
    "豔": "艳",
    "淨": "净",
    "異": "异",
    "棄": "弃",
    "淚": "泪",
    "強": "强",
    "攜": "携",
    "疊": "叠",
    "蹤": "踪",
    "決": "决",
    "災": "灾",
    "恥": "耻",
}

# Traditional-only glyphs whose simplified form is also legal in Traditional,
# plus the secondary traditional variants named by the atomic spec.
_CURATED_TRAD: dict[str, str] = {
    "衆": "众",
    "鷄": "鸡",
    "墻": "墙",
    "艷": "艳",
    "豓": "艳",
    "遊": "游",
    "註": "注",
    "誌": "志",
    "採": "采",
    "洩": "泄",
    "傑": "杰",
    "跡": "迹",
    "蹟": "迹",
    "祕": "秘",
    "嶽": "岳",
    "裡": "里",
    "裏": "里",
    "甦": "苏",
    "滙": "汇",
    "罈": "坛",
    "衹": "只",
    "隻": "只",
}

# 33 pure-simplified characters together with their >=2 Traditional candidates.
_SIMP_ONLY: dict[str, str] = {
    # 21 Annex 1 ``has_tilde == 0`` multi-to-one groups (``只`` is excluded
    # because it is legal in TW Traditional).
    "历": "歷/曆",
    "饥": "飢/饑",
    "汇": "匯/彙",
    "发": "發/髮",
    "当": "當/噹",
    "团": "團/糰",
    "尽": "盡/儘",
    "纤": "纖/縴",
    "坛": "壇/罎/罈",
    "坝": "壩/垻",
    "苏": "蘇/甦/囌",
    "卤": "鹵/滷",
    "弥": "彌/瀰",
    "钟": "鐘/鍾",
    "复": "復/複",
    "须": "須/鬚",
    "获": "獲/穫",
    "恶": "惡/噁",
    "脏": "髒/臟",
    "摆": "擺/襬",
    "签": "簽/籤",
    # 12 pure-simplified dual HK/TW standard forms.
    "赞": "贊/讚",
    "鉴": "鑑/鑒",
    "启": "啟/啓",
    "线": "線/綫",
    "为": "為/爲",
    "说": "說/説",
    "并": "並/併",
    "叙": "敘/敍",
    "个": "個/箇",
    "馆": "館/舘",
    "卫": "衛/衞",
    "宝": "寶/寳",
}

_DUAL_NORMS = frozenset(
    "赞鉴启线为说并叙个馆卫宝"
)

# Source rows whose complete ``trads`` + ``variants`` columns are inherited as
# secondary traditional forms for the curated overrides above.
_CURATED_SOURCE_NORMS: tuple[str, ...] = tuple(
    "众鸡墙艳"
    "净异弃泪强携叠踪决灾耻"
    "游注志采泄杰迹秘岳里苏汇坛只"
)


@dataclass(frozen=True)
class _AnnexRow:
    index: str
    norm: str
    has_tilde: str
    trads: str
    variants: str
    trads_in_8105: str


def _read_source(source_path: Path) -> list[_AnnexRow]:
    """Parse the structured Annex 1 TSV into rows."""

    rows: list[_AnnexRow] = []
    for line_number, raw in enumerate(
        source_path.read_text(encoding="utf-8").splitlines(), start=1
    ):
        line = raw.rstrip("\r\n")
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) != 6:
            raise ValueError(
                f"{source_path}:{line_number}: expected 6 tab-separated columns, "
                f"got {len(parts)}"
            )
        index, norm, has_tilde, trads, variants, trads_in_8105 = parts
        if has_tilde not in ("0", "1"):
            raise ValueError(
                f"{source_path}:{line_number}: invalid has_tilde {has_tilde!r}"
            )
        rows.append(
            _AnnexRow(
                index=index,
                norm=norm,
                has_tilde=has_tilde,
                trads=trads,
                variants=variants,
                trads_in_8105=trads_in_8105,
            )
        )
    if not rows:
        raise ValueError(f"{source_path}: no data rows found")
    return rows


def _place_trad(
    trad: dict[str, str],
    char: str,
    simplified: str,
    fold: dict[str, str],
    strict: dict[str, str],
) -> None:
    """Add ``char -> simplified`` to ``trad`` unless a higher table owns it."""

    if not char:
        return
    if char in fold or char in strict:
        return
    existing = trad.get(char)
    if existing is not None:
        if existing != simplified:
            raise ValueError(
                f"conflicting traditional mapping for {char!r}: "
                f"{existing!r} vs {simplified!r}"
            )
        return
    trad[char] = simplified


def _normalize_partitions(
    strict: dict[str, str],
    trad: dict[str, str],
    fold: dict[str, str],
    simp: dict[str, str],
) -> None:
    """Demote every invalid ``strict`` pair deterministically.

    A pair is demoted to ``trad_only_to_simp`` when it would break bijection,
    when ``key == value``, when the key also appears in the value set, or when
    its value collides with a key of any other partition.
    """

    changed = True
    while changed:
        changed = False
        strict_values = set(strict.values())
        for key in list(strict):
            value = strict[key]
            demote = (
                key == value
                or key in strict_values
                or value in trad
                or value in fold
                or value in simp
            )
            if not demote:
                continue
            del strict[key]
            changed = True
            if (
                key not in fold
                and key not in simp
                and key not in trad
                and key != value
            ):
                trad[key] = value


def _build_partitions(
    rows: Iterable[_AnnexRow],
) -> dict[str, dict[str, str]]:
    """Compute the four disjoint partitions from parsed Annex 1 rows."""

    row_list = list(rows)
    by_norm: dict[str, _AnnexRow] = {}
    for row in row_list:
        if row.norm in by_norm:
            raise ValueError(f"duplicate normative character {row.norm!r}")
        by_norm[row.norm] = row

    # 1. Fold-only characters.
    fold: dict[str, str] = {}
    for row in row_list:
        for char in row.trads_in_8105:
            existing = fold.get(char)
            if existing is not None and existing != row.norm:
                raise ValueError(
                    f"conflicting fold mapping for {char!r}: "
                    f"{existing!r} vs {row.norm!r}"
                )
            fold[char] = row.norm
    for char, simplified in _FOLD_EXPLICIT.items():
        existing = fold.get(char)
        if existing is not None and existing != simplified:
            raise ValueError(
                f"conflicting explicit fold mapping for {char!r}: "
                f"{existing!r} vs {simplified!r}"
            )
        fold[char] = simplified

    # 2. Curated overrides and pure-simplified candidates.
    strict = dict(_CURATED_STRICT)
    trad = dict(_CURATED_TRAD)
    simp = dict(_SIMP_ONLY)

    # 3. All traditional forms of the 96 multi-to-one groups and the 12 dual
    #    HK/TW standard forms.
    group_rows = [
        row
        for row in row_list
        if row.has_tilde == "1"
        or (row.has_tilde == "0" and len(row.trads) > 1)
        or row.norm in _DUAL_NORMS
    ]
    for row in group_rows:
        for char in row.trads + row.variants:
            _place_trad(trad, char, row.norm, fold, strict)

    # 4. Secondary traditional variants of the curated source rows.
    for norm in _CURATED_SOURCE_NORMS:
        row = by_norm[norm]
        for char in row.trads + row.variants:
            _place_trad(trad, char, norm, fold, strict)

    # 5. Every candidate glyph must exist and fold back onto its key.
    for key, value in simp.items():
        candidates = value.split("/")
        for candidate in candidates:
            if candidate in fold:
                if fold[candidate] != key:
                    raise ValueError(
                        f"candidate {candidate!r} folds to "
                        f"{fold[candidate]!r}, expected {key!r}"
                    )
            elif candidate in strict:
                raise ValueError(
                    f"candidate {candidate!r} is in strict_pairs, expected "
                    f"trad_only_to_simp[{candidate!r}] == {key!r}"
                )
            elif candidate in trad:
                if trad[candidate] != key:
                    raise ValueError(
                        f"candidate {candidate!r} maps to {trad[candidate]!r}, "
                        f"expected {key!r}"
                    )
            else:
                trad[candidate] = key

    # 6. Remaining Annex 1 rows become strict 1:1 pairs where safe.
    for row in row_list:
        if row.has_tilde != "0" or len(row.trads) != 1:
            continue
        char = row.trads
        if char in fold or char in trad or char in strict:
            continue
        if row.norm in simp:
            continue
        if row.norm in strict.values():
            continue
        strict[char] = row.norm

    _normalize_partitions(strict, trad, fold, simp)
    return {
        "strict_pairs": dict(sorted(strict.items())),
        "trad_only_to_simp": dict(sorted(trad.items())),
        "fold_only_trad_to_simp": dict(sorted(fold.items())),
        "simp_only_to_trad_candidates": dict(sorted(simp.items())),
    }


def _validate_script_purity_data(data: dict[str, object]) -> list[str]:
    """Return human-readable invariant violations (empty when valid)."""

    errors: list[str] = []
    tables: dict[str, dict[str, str]] = {}
    for name in (
        "strict_pairs",
        "trad_only_to_simp",
        "fold_only_trad_to_simp",
        "simp_only_to_trad_candidates",
    ):
        value = data.get(name)
        if not isinstance(value, dict):
            errors.append(f"{name} must be a mapping")
            value = {}
        tables[name] = value

    strict = tables["strict_pairs"]
    trad = tables["trad_only_to_simp"]
    fold = tables["fold_only_trad_to_simp"]
    simp = tables["simp_only_to_trad_candidates"]

    for name in ("strict_pairs", "trad_only_to_simp", "fold_only_trad_to_simp"):
        for key, value in tables[name].items():
            if not isinstance(key, str) or len(key) != 1:
                errors.append(f"{name} key {key!r} must be a single character")
            if not isinstance(value, str) or len(value) != 1:
                errors.append(f"{name}[{key!r}] must be a single character")
            elif key == value:
                errors.append(f"{name}[{key!r}] must not map to itself")

    combined = {**trad, **fold}
    for key, value in simp.items():
        if not isinstance(key, str) or len(key) != 1:
            errors.append(
                f"simp_only_to_trad_candidates key {key!r} must be a single "
                "character"
            )
        if not isinstance(value, str) or not value:
            errors.append(
                f"simp_only_to_trad_candidates[{key!r}] must be a non-empty "
                "string"
            )
            continue
        candidates = value.split("/")
        if len(candidates) < 2:
            errors.append(
                f"simp_only_to_trad_candidates[{key!r}] must list at least two "
                "candidates"
            )
        if len(set(candidates)) != len(candidates):
            errors.append(
                f"simp_only_to_trad_candidates[{key!r}] has duplicate "
                "candidates"
            )
        for candidate in candidates:
            if len(candidate) != 1:
                errors.append(
                    f"simp_only_to_trad_candidates[{key!r}] candidate "
                    f"{candidate!r} must be a single character"
                )
                continue
            if candidate == key:
                errors.append(
                    f"simp_only_to_trad_candidates[{key!r}] candidate must "
                    "differ from its key"
                )
                continue
            target = combined.get(candidate)
            if target is None:
                errors.append(
                    f"candidate {candidate!r} for {key!r} is missing from "
                    "trad_only_to_simp | fold_only_trad_to_simp"
                )
            elif target != key:
                errors.append(
                    f"candidate {candidate!r} folds to {target!r}, expected "
                    f"{key!r}"
                )

    names = list(tables)
    for i, first in enumerate(names):
        for second in names[i + 1 :]:
            overlap = set(tables[first]) & set(tables[second])
            if overlap:
                errors.append(
                    f"key sets {first} and {second} overlap: "
                    f"{sorted(overlap)!r}"
                )

    strict_values = list(strict.values())
    if len(set(strict_values)) != len(strict):
        errors.append("strict_pairs values are not unique (not bijective)")
    if set(strict) & set(strict_values):
        errors.append("strict_pairs keys and values overlap")
    overlap_other = set(strict_values) & (set(trad) | set(fold) | set(simp))
    if overlap_other:
        errors.append(
            "strict_pairs values overlap other table keys: "
            f"{sorted(overlap_other)!r}"
        )
    return errors


def build_script_purity_dict(source_path: Path = SOURCE_PATH) -> dict:
    """Build the deterministic four-partition dictionary from the TSV source."""

    rows = _read_source(Path(source_path))
    partitions = _build_partitions(rows)
    data: dict[str, object] = {
        "schema_version": _SCHEMA_VERSION,
        "version": _VERSION,
        "authority": _AUTHORITY,
        "description": _DESCRIPTION,
        **partitions,
    }

    errors = _validate_script_purity_data(data)
    if errors:
        raise ValueError(
            "generated script purity data violates invariants:\n"
            + "\n".join(errors)
        )

    if len(partitions["strict_pairs"]) < 2000:
        raise ValueError("strict_pairs count below 2000")
    if len(partitions["trad_only_to_simp"]) < 200:
        raise ValueError("trad_only_to_simp count below 200")
    if len(partitions["simp_only_to_trad_candidates"]) < 30:
        raise ValueError("simp_only_to_trad_candidates count below 30")
    total_fold = len(
        set(partitions["strict_pairs"])
        | set(partitions["trad_only_to_simp"])
        | set(partitions["fold_only_trad_to_simp"])
    )
    if total_fold < 2500:
        raise ValueError("t2s_fold_map count below 2500")
    return data


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source",
        type=Path,
        default=SOURCE_PATH,
        help="path to the structured Annex 1 TSV",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=OUTPUT_PATH,
        help="path to write the generated JSON table",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)

    data = build_script_purity_dict(args.source)
    serialized = json.dumps(
        data, ensure_ascii=False, indent=2, sort_keys=True
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(serialized + "\n", encoding="utf-8")

    print(
        "Wrote "
        f"{args.output} "
        f"(strict={len(data['strict_pairs'])}, "
        f"trad_only={len(data['trad_only_to_simp'])}, "
        f"fold_only={len(data['fold_only_trad_to_simp'])}, "
        f"simp_only={len(data['simp_only_to_trad_candidates'])})"
    )
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
