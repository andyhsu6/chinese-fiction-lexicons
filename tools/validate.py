#!/usr/bin/env python3
"""Validate the repository's lexicons, rules and common assets.

Usage::

    python3 tools/validate.py [--root PATH]

Exits ``0`` when no errors are found and ``1`` otherwise. Warnings never
affect the exit status. Only the Python standard library is used.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from cfl.validator import validate_repository  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate lexicons, rules and common asset files."
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=_REPO_ROOT,
        help="Repository root (default: the repository containing this tool)",
    )
    args = parser.parse_args(argv)

    errors, warnings = validate_repository(args.root)

    for warning in warnings:
        print(f"warning: {warning}")
    for error in errors:
        print(f"error: {error}")

    if errors:
        print(f"FAILED: {len(errors)} error(s), {len(warnings)} warning(s)")
        return 1

    print(f"OK: 0 errors, {len(warnings)} warning(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
