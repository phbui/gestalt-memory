"""Print the CHANGELOG.md entry of one version, for the text of its GitHub release: python3 tests/changelog_section.py 0.2.0"""
import re
import sys
from pathlib import Path


def section(text: str, version: str) -> str:
    """The text below `## <version>, <date>`, up to the next heading of that level. An absent or empty entry is an error."""
    m = re.search(rf"^## {re.escape(version)}(?:, [^\n]*)?\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    if not m or not m.group(1).strip():
        raise SystemExit(f"CHANGELOG.md has no text for version {version}")
    return m.group(1).strip() + "\n"


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    sys.stdout.write(section((Path(__file__).resolve().parent.parent / "CHANGELOG.md").read_text(encoding="utf-8"), sys.argv[1]))
