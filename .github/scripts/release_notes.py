#!/usr/bin/env python3
"""Prints the CHANGELOG.md section for a version, for the GitHub release body.

Usage: release_notes.py 1.8.0
Exits with an error when the section is missing, so a release cannot ship
without notes.
"""

import re
import sys
from pathlib import Path

CHANGELOG = Path(__file__).resolve().parents[2] / "CHANGELOG.md"


def section(text: str, version: str) -> str:
    lines, inside, out = text.splitlines(), False, []
    heading = re.compile(r"^##\s+v?" + re.escape(version) + r"(?:\s|$)")
    for line in lines:
        if line.startswith("## "):
            if inside:
                break
            inside = bool(heading.match(line))
            continue
        if inside:
            out.append(line)
    return "\n".join(out).strip()


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    version = argv[1].lstrip("v")
    body = section(CHANGELOG.read_text(encoding="utf-8"), version)
    if not body:
        print(f"::error::В CHANGELOG.md нет раздела «## {version}»", file=sys.stderr)
        return 1
    print(body)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
