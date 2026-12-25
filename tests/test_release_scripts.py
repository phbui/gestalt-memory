"""The scripts of the release workflow: the package check and the changelog text."""
import io
import re
import shutil
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

import changelog_section
import check_dist
import package_tree
import pytest

INFO = "gestalt_memory-0.1.0.dist-info"
METADATA = "Metadata-Version: 2.4\nName: gestalt-memory\nVersion: 0.1.0\nRequires-Dist: mcp<1.30,>=1.0\nRequires-Dist: torch; extra == 'bench'\n\nText\n"


def _dist(tmp_path: Path, change=lambda files: None, metadata: str = METADATA, sdist: dict | None = None) -> Path:
    """A stand-in for `uv build`: a wheel laid out from pyproject.toml, changed by the test, and a small source archive."""
    tree = package_tree.lay_out(tmp_path / "tree")
    files = {p.relative_to(tree).as_posix(): p.read_bytes() for p in tree.rglob("*") if p.is_file()}
    files[f"{INFO}/METADATA"] = metadata.encode()
    files |= {f"{INFO}/licenses/{n}": b"text" for n in ("LICENSE", "NOTICE", "THIRD-PARTY-NOTICES.md")}
    change(files)
    dist = tmp_path / "dist"
    dist.mkdir()
    with zipfile.ZipFile(dist / "gestalt_memory-0.1.0-py3-none-any.whl", "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    with tarfile.open(dist / "gestalt_memory-0.1.0.tar.gz", "w:gz") as t:
        for name, data in (sdist or {"VERSION": b"0.1.0\n"}).items():
            info = tarfile.TarInfo(f"gestalt_memory-0.1.0/{name}")
            info.size = len(data)
            t.addfile(info, io.BytesIO(data))
    return dist


def _problems(dist: Path) -> list[str]:
    """The problems beside the private names, which only the exported sources are free of."""
    return [p for p in check_dist.check(dist, "0.1.0") if ": holds " not in p]


def test_a_complete_package_has_no_problem(tmp_path):
    assert _problems(_dist(tmp_path)) == []


RANK = "gestalt_core/_tree/tools/gestalt_rank.py"


@pytest.mark.parametrize("change, words", [
    (lambda f: f.pop("gestalt_core/cli.py"), ["gestalt_core/cli.py is missing"]),
    (lambda f: f.update({"gestalt_core/notes.txt": b"x"}), ["gestalt_core/notes.txt is not in pyproject.toml's list"]),
    (lambda f: f.update({RANK: f[RANK] + b"\n"}), [f"{RANK} differs", "tools/gestalt_rank.py is not the scored file"]),
    (lambda f: f.pop(f"{INFO}/licenses/NOTICE"), ["NOTICE file is missing"]),
])
def test_a_changed_package_is_named(tmp_path, change, words):
    out = "\n".join(_problems(_dist(tmp_path, change)))
    assert all(w in out for w in words), out


@pytest.mark.parametrize("metadata, word", [
    (METADATA.replace("Version: 0.1.0", "Version: 0.1.1"), "expected gestalt-memory 0.1.0"),
    (METADATA.replace("Requires-Dist: mcp<1.30,>=1.0\n", "Requires-Dist: mcp\nRequires-Dist: numpy\n"), "must need mcp alone"),
    (METADATA.replace("Name:", "Author-email: someone@example.com\nName:"), "email address"),
])
def test_wrong_metadata_is_named(tmp_path, metadata, word):
    assert word in "\n".join(_problems(_dist(tmp_path, metadata=metadata)))


def test_private_names_are_found_in_both_files_and_made_up_ones_pass():
    dot = "."  # joined here, so this file does not hold the forms it looks for
    private = {"a": f"node7.tail0{dot}ts.net", "b": f"100{dot}101.7.8", "c": "/ho" + "me/alice/notes", "d": f"alice@mail{dot}org",
               "e": f"node.example.ts{dot}net"}
    found = check_dist.private_names("wheel", {k: v.encode() for k, v in private.items()})
    assert [re.search(r"wheel (\w): holds", p).group(1) for p in found] == ["a", "b", "c", "d", "e"]
    assert check_dist.private_names("sdist", {"x": b"node.example 192.0.2.1 /home/user/notes you@example.com 1.2@3"}) == []


def test_a_folder_without_one_wheel_and_one_archive_is_refused(tmp_path):
    assert "one wheel" in check_dist.check(tmp_path, "0.1.0")[0]
    script = package_tree.REPO / "tests" / "check_dist.py"
    r = subprocess.run([sys.executable, str(script), str(tmp_path)], capture_output=True, text=True)
    assert r.returncode == 1 and "one wheel" in r.stdout


LOG = "# Changelog\n\nIntro.\n\n## 0.2.0, 2026-12-30\n\n- New command.\n\n### Notes\n\nMore.\n\n## 0.1.0, 2026-10-12\n\nFirst.\n"


def test_the_changelog_entry_of_one_version_is_printed():
    assert changelog_section.section(LOG, "0.2.0") == "- New command.\n\n### Notes\n\nMore.\n"
    assert changelog_section.section(LOG, "0.1.0") == "First.\n"


@pytest.mark.parametrize("text, version", [(LOG, "0.3.0"), (LOG, "0.2"), ("## 1.0.0, 2026-12-30\n\n## 0.9.0, 2026-12-01\n\nx\n", "1.0.0")])
def test_a_missing_or_empty_entry_stops_the_release(text, version):
    with pytest.raises(SystemExit):
        changelog_section.section(text, version)


def test_the_current_version_has_an_entry():
    version = package_tree.shipped("VERSION").read_text(encoding="utf-8").strip()
    assert changelog_section.section(package_tree.shipped("CHANGELOG.md").read_text(encoding="utf-8"), version)


@pytest.mark.skipif(not shutil.which("bash"), reason="needs bash")
def test_the_install_check_stops_on_another_version(tmp_path):
    """uv is replaced by a script that installs a command of version 0.1.0, so the comparison itself is under test."""
    stub = tmp_path / "bin" / "uv"
    stub.parent.mkdir()
    stub.write_text("""#!/usr/bin/env bash
if [ "$1" = venv ]; then
  mkdir -p "$3/bin"
  printf '#!/bin/sh\\n[ "$1" = --version ] && echo "gestalt-memory 0.1.0" || echo "1. sample-rank-fusion.md > Why ranks and not scores"\\n' > "$3/bin/gestalt-memory"
  chmod +x "$3/bin/gestalt-memory"
fi
case "$*" in *9.9.9*) exit 1 ;; esac
""")
    stub.chmod(0o755)
    env = {**package_tree.clean_env(tmp_path / "home"), "WAIT_S": "0"}
    env["PATH"] = f"{stub.parent}:{env['PATH']}"
    script = package_tree.REPO / "tests" / "check_release_install.sh"

    def run(index, version):
        return subprocess.run(["bash", str(script), index, version], env=env, cwd=tmp_path, capture_output=True, text=True, timeout=60)

    ok = run("none", "0.1.0")
    assert ok.returncode == 0 and ok.stdout.splitlines()[-1] == "OK: gestalt-memory 0.1.0 from none", ok.stderr
    wrong = run("none", "0.2.0")
    assert wrong.returncode == 1 and "expected 'gestalt-memory 0.2.0'" in wrong.stderr
    absent = run("pypi", "9.9.9")
    assert absent.returncode == 1 and "could not be installed from: pypi" in absent.stderr
