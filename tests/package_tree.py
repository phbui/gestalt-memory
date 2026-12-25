"""The gestalt-memory command for the tests: the installed package when there is one, else the same tree laid out from pyproject.toml.

The public CI installs the built wheel and runs these tests against it. Elsewhere the files are copied to the places that pyproject.toml gives
them in the wheel, so a file that the package forgets fails here too. pyproject.toml and the sample notes stand at the root of the public tree
and under publish/overlay/ in the source tree."""
from __future__ import annotations

import importlib.metadata
import os
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
FIXTURE = REPO / "tests" / "fixtures" / "notes"


def shipped(rel: str) -> Path:
    """The file that the public tree holds at `rel`."""
    over = REPO / "publish" / "overlay" / rel
    return over if over.exists() else REPO / rel


def installed() -> bool:
    try:
        importlib.metadata.version("gestalt-memory")
    except importlib.metadata.PackageNotFoundError:
        return False
    return True


def lay_out(dest: Path) -> Path:
    """Copy the package's files to `dest` as the wheel holds them."""
    wheel = tomllib.loads(shipped("pyproject.toml").read_text(encoding="utf-8"))["tool"]["hatch"]["build"]["targets"]["wheel"]
    for package in wheel["packages"]:
        shutil.copytree(REPO / package, dest / Path(package).name, ignore=shutil.ignore_patterns("__pycache__"))
    for src, to in wheel["force-include"].items():
        (dest / to).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(shipped(src), dest / to)
    return dest


def clean_env(home: Path, **extra: str) -> dict[str, str]:
    """This process's environment without its GESTALT_ and Hugging Face settings, with an empty home folder."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GESTALT_", "HF_", "TRANSFORMERS_", "PYTHONPATH", "XDG_CACHE", "LOCALAPPDATA"))}
    home.mkdir(parents=True, exist_ok=True)
    return {**env, "HOME": str(home), "PYTHONIOENCODING": "utf-8", **extra}


class Command:
    """`gestalt-memory` in an empty home folder, started from a folder that holds no code."""

    def __init__(self, tree: Path | None, home: Path):
        self.home, self.env = home, clean_env(home)
        self.argv = [shutil.which("gestalt-memory") or "gestalt-memory"] if tree is None else [sys.executable, "-m", "gestalt_core.cli"]
        if tree is not None:
            self.env["PYTHONPATH"] = str(tree)

    def run(self, *args, stdin: str = "", **env: str) -> subprocess.CompletedProcess:
        return subprocess.run([*self.argv, *map(str, args)], input=stdin, env={**self.env, **env}, cwd=self.home, capture_output=True,
                              text=True, encoding="utf-8", timeout=60)

    def files(self) -> list[str]:
        """Every file below the home folder."""
        return sorted(p.relative_to(self.home).as_posix() for p in self.home.rglob("*") if p.is_file())
