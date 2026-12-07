#!/usr/bin/env python3
"""Audit a chapter file or directory against the local lexicon rules.

Usage::

    python3 tools/check_text.py <file_or_dir> [--genre <题材>]
        [--rule <rule_key>] [--script-mode zh-Hans|zh-Hant|off]
        [--extra-dir <dir>] [--root <dir>] [--pattern "*.txt"]
        [--no-style-warnings] [--no-zh-boundary]
        [--zh-boundary-max-len N] [--json]

Exit codes follow the Task 15 spec exactly:

* ``0`` -- clean or warnings only.
* ``1`` -- at least one hard-ban hit or script-purity hit.
* ``2`` -- invalid arguments, missing path, or a config/rule/IO load error.

Only the Python standard library is used and no LLM is contacted.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from cfl.models import ScanReport  # noqa: E402
from cfl.resolver import LexiconRegistry, resolve_rules  # noqa: E402
from cfl.scanner import CompiledScanner  # noqa: E402

_SCRIPT_MODES = ("zh-Hans", "zh-Hant", "off")


class _CliError(Exception):
    """A user-facing error that must map to exit code 2."""


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Audit Chinese fiction text against local lexicons.",
    )
    parser.add_argument(
        "target",
        help="A chapter file or a directory to scan.",
    )
    parser.add_argument(
        "--genre",
        default="",
        help="Genre name used to auto-select ban rules (e.g. 武侠).",
    )
    parser.add_argument(
        "--rule",
        action="append",
        default=None,
        dest="rules",
        metavar="RULE_KEY",
        help="Explicit ban rule key; may be repeated.",
    )
    parser.add_argument(
        "--script-mode",
        choices=_SCRIPT_MODES,
        default="zh-Hans",
        help="Script purity mode (default: zh-Hans).",
    )
    parser.add_argument(
        "--extra-dir",
        action="append",
        default=[],
        dest="extra_dirs",
        metavar="DIR",
        help="Additional root containing lexicons/ and rules/; may be repeated.",
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=_REPO_ROOT,
        help="Repository root (default: the repository containing this tool).",
    )
    parser.add_argument(
        "--pattern",
        default="*.txt",
        help="Glob pattern used for directory scans (default: *.txt).",
    )
    parser.add_argument(
        "--no-style-warnings",
        action="store_true",
        help="Disable the built-in style warning lexicon.",
    )
    parser.add_argument(
        "--no-zh-boundary",
        action="store_true",
        help="Disable Chinese word-boundary disambiguation.",
    )
    parser.add_argument(
        "--zh-boundary-max-len",
        type=int,
        default=2,
        help="Max pure-CJK term length for boundary checking (default: 2).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit machine-readable JSON on stdout.",
    )
    return parser


def _compile_scanner(args: argparse.Namespace) -> CompiledScanner:
    root = Path(args.root)
    if not root.is_dir():
        raise _CliError(f"root directory not found: {root}")

    extra_dirs: list[Path] = []
    for raw in args.extra_dirs:
        extra = Path(raw)
        if not extra.is_dir():
            raise _CliError(f"extra directory not found: {extra}")
        extra_dirs.append(extra)

    try:
        registry = LexiconRegistry.from_dirs(root, extra_dirs=extra_dirs)
    except (ValueError, OSError) as exc:
        raise _CliError(f"failed to load lexicons/rules: {exc}") from None

    try:
        plan = resolve_rules(
            registry,
            genre=args.genre,
            rule_keys=args.rules,
        )
    except (ValueError, OSError) as exc:
        raise _CliError(f"failed to resolve rules: {exc}") from None

    if (
        args.genre.strip()
        and not args.rules
        and not plan.applied_rules
    ):
        raise _CliError(f"genre {args.genre!r} matched no rules")

    root_dict = root / "common" / "zh_boundary_dict.txt"
    try:
        scanner = CompiledScanner.from_plan(
            plan,
            include_style_warnings=not args.no_style_warnings,
            script_mode=args.script_mode,
            zh_boundary_mode="off" if args.no_zh_boundary else "auto",
            zh_boundary_max_len=args.zh_boundary_max_len,
            boundary_dict_path=root_dict if root_dict.is_file() else None,
        )
    except (ValueError, OSError) as exc:
        raise _CliError(f"failed to build scanner: {exc}") from None

    return scanner


def _scan_target(
    scanner: CompiledScanner, args: argparse.Namespace
) -> list[ScanReport]:
    target = Path(args.target)
    if not target.exists():
        raise _CliError(f"target not found: {target}")

    if target.is_file():
        try:
            text = target.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            raise _CliError(f"target is not valid UTF-8: {target}") from None
        except OSError as exc:
            raise _CliError(f"failed to read target: {exc}") from None
        return [scanner.scan_text(text, label=target.name)]

    if target.is_dir():
        try:
            return scanner.scan_directory(target, pattern=args.pattern)
        except UnicodeDecodeError:
            raise _CliError(
                f"a file under {target} is not valid UTF-8"
            ) from None
        except (ValueError, OSError) as exc:
            raise _CliError(
                f"failed to scan directory: {exc}"
            ) from None

    raise _CliError(f"target is neither a file nor a directory: {target}")


def _report_to_dict(report: ScanReport) -> dict:
    return report.to_dict()


def _print_human(reports: list[ScanReport]) -> None:
    for report in reports:
        label = report.label or "<text>"
        print(
            f"{label}: {len(report.hits)} hard, "
            f"{len(report.script_hits)} script, "
            f"{len(report.warnings)} warning(s)"
        )
        for hit in report.hits:
            print(
                f"  hard: {hit.term} at {hit.start} "
                f"(channel={hit.channel})"
            )
        for hit in report.script_hits:
            print(
                f"  script: {hit.char} -> {hit.suggested} at {hit.index}"
            )
        for warning in report.warnings:
            print(f"  warning: {warning.term} at {warning.start}")


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    try:
        scanner = _compile_scanner(args)
        reports = _scan_target(scanner, args)
    except _CliError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    has_hard_issues = any(report.has_hard_issues for report in reports)

    if args.as_json:
        payload = {
            "genre": args.genre,
            "script_mode": args.script_mode,
            "applied_rules": list(scanner.applied_rules),
            "has_hard_issues": has_hard_issues,
            "report_count": len(reports),
            "reports": [_report_to_dict(report) for report in reports],
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        if not reports and Path(args.target).is_dir():
            print(
                "notice: no files matched pattern "
                f"{args.pattern!r} under {args.target}",
                file=sys.stderr,
            )
        _print_human(reports)

    return 1 if has_hard_issues else 0


if __name__ == "__main__":
    raise SystemExit(main())
