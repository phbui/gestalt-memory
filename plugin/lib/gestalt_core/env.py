"""Load <root>/.env into os.environ the way tools/gestalt does (`set -a; . .env`), so a Python entry point called directly sees the same settings.

Supported lines: `KEY=value`, `export KEY=value`, single or double quotes around the value, `#` comment lines. A variable that is already set wins.
"""
import os
from pathlib import Path

from gestalt_core import paths


def parse(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        key, sep, val = line.partition("=")
        key, val = key.strip(), val.strip()
        if not sep or not key.isidentifier():
            continue
        if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
            val = val[1:-1]
        out[key] = val
    return out


def load(root: Path | None = None) -> dict[str, str]:
    """Set every variable from <root>/.env that the environment lacks. Returns what it set. A missing or unreadable file sets nothing."""
    path = (root or paths.gestalt_dir()) / ".env"
    try:
        values = parse(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    applied = {k: v for k, v in values.items() if k not in os.environ}
    os.environ.update(applied)
    return applied
