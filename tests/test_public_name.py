"""The public name is gestalt-memory everywhere a reader or a user meets it. The old name stays in recorded results and the published past."""
import re
import subprocess

import package_tree
import pytest

OLD = "gestalt" + "-core"
# Files that may hold the old name, and why.
ALLOWED = {
    "CHANGELOG.md": "the entry of a published version",
    "tools/gestalt_core/__init__.py": "names the design note of the import package",
}
RECORDED = re.compile(r"^evals/retrieval/(results/|baseline)|^docs/.*\.json$")


def _public_files() -> dict[str, str]:
    """{path in the public tree: path here}. The source tree also holds private files, so there only the folders that ship whole count."""
    r = subprocess.run(["git", "-C", str(package_tree.REPO), "ls-files", "-z"], capture_output=True, text=True)
    names = [n for n in r.stdout.split("\0") if n]
    if not names:
        pytest.skip("not a git checkout")
    over = "publish/overlay/"
    if any(n.startswith(over) for n in names):
        shipped = {n: n for n in names if n.startswith(("tools/gestalt_core/", "tools/gestalt", "evals/retrieval/")) or n in ("AGENTS.md", "docker-compose.yml", "pytest.ini")}
        return shipped | {n.removeprefix(over): n for n in names if n.startswith(over)}
    return {n: n for n in names}


def test_the_old_name_is_gone_from_the_public_files():
    hits = []
    for public, here in _public_files().items():
        path = package_tree.REPO / here
        if public in ALLOWED or RECORDED.match(public) or public == "tests/test_public_name.py" or not path.is_file():
            continue
        text = path.read_bytes().decode("utf-8", errors="replace")
        hits += [f"{here}:{i}" for i, line in enumerate(text.splitlines(), 1) if OLD in line.lower()]
    assert hits == []


def test_the_package_the_command_and_the_registry_entry_share_one_name():
    import json
    import tomllib

    project = tomllib.loads(package_tree.shipped("pyproject.toml").read_text(encoding="utf-8"))["project"]
    server = json.loads(package_tree.shipped("server.json").read_text(encoding="utf-8"))
    assert project["name"] == "gestalt-memory" and list(project["scripts"]) == ["gestalt-memory"]
    assert server["name"] == "io.github.phbui/gestalt-memory" and [p["identifier"] for p in server["packages"]] == ["gestalt-memory"]
    assert len(server["description"]) <= 100, "the registry refuses a longer one"
