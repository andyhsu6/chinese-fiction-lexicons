#!/usr/bin/env python3
"""Build or verify the deterministic hot-update ``manifest.json``.

Usage::

    python3 tools/build_manifest.py [--root PATH] [--check] \
        [--package-version 1.0.0]

Without ``--check`` the manifest is (re)generated atomically. With ``--check``
the existing manifest is compared against the current repository state and the
tool exits ``1`` on any drift. Only the Python standard library is used.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from cfl.manifest import check_manifest, write_manifest  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Build or verify the repository manifest.json."
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=_REPO_ROOT,
        help="Repository root (default: the repository containing this tool)",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verify the existing manifest instead of writing a new one",
    )
    parser.add_argument(
        "--package-version",
        default="1.0.0",
        help="Package version recorded in the manifest (default: 1.0.0)",
    )
    args = parser.parse_args(argv)

    if args.check:
        diffs = check_manifest(args.root)
        for diff in diffs:
            print(f"drift: {diff}")
        if diffs:
            print(f"FAILED: {len(diffs)} manifest difference(s)")
            return 1
        print("OK: manifest.json matches the repository")
        return 0

    path = write_manifest(args.root, package_version=args.package_version)
    manifest = json.loads(path.read_text(encoding="utf-8"))
    print(f"wrote {path}")
    print(
        "lexicons: {lexicons}, rules: {rules}, common assets: {common}".format(
            lexicons=len(manifest.get("lexicons", {})),
            rules=len(manifest.get("rules", {})),
            common=len(manifest.get("common", {})),
        )
    )
    print(f"generated_at: {manifest.get('generated_at')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
