"""Check a built package before it is published: python3 tests/check_dist.py dist

It compares the wheel with pyproject.toml and the repository, file by file, checks the eight scored files against the hashes stored with the
published scores, and looks for names that belong to one person's machines. It prints every problem and ends with 1 when there is one."""
import hashlib
import json
import re
import sys
import tarfile
import tomllib
import zipfile
from email.parser import Parser
from pathlib import Path

import package_tree

PRIVATE = {  # what each pattern finds, and the made-up forms that may ship
    "a tailnet host name": r"[\w-]+\.ts\.net\b",
    "a tailnet address": r"\b100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d{1,3}\.\d{1,3}\b",
    "a home folder": r"/(?:home|Users)/(?!user\b|you\b|runner\b)\w+",
    "an email address": r"\b[\w.+-]+@(?!example\.|\w+\.example\.)[\w-]+\.(?:com|org|net|edu|io|dev)\b",
}


def wheel_files() -> dict[str, bytes]:
    """Every file the wheel must hold beside its metadata, with the bytes it must have."""
    wheel = tomllib.loads(package_tree.shipped("pyproject.toml").read_text(encoding="utf-8"))["tool"]["hatch"]["build"]["targets"]["wheel"]
    files = {to: package_tree.shipped(src).read_bytes() for src, to in wheel["force-include"].items()}
    for package in wheel["packages"]:
        folder = package_tree.REPO / package
        files |= {f"{folder.name}/{p.relative_to(folder).as_posix()}": p.read_bytes() for p in folder.rglob("*.py")}
    return files


def private_names(where: str, files: dict[str, bytes]) -> list[str]:
    out = []
    for name, data in sorted(files.items()):
        text = data.decode("utf-8", errors="replace")
        out += [f"{where} {name}: holds {what}" for what, pattern in PRIVATE.items() if re.search(pattern, text)]
    return out


def check(dist: Path, version: str) -> list[str]:
    wheels, sdists = sorted(dist.glob("*.whl")), sorted(dist.glob("*.tar.gz"))
    if len(wheels) != 1 or len(sdists) != 1:
        return [f"{dist} must hold one wheel and one source archive, found {len(wheels)} and {len(sdists)}"]
    with zipfile.ZipFile(wheels[0]) as z:
        wheel = {n: z.read(n) for n in z.namelist() if not n.endswith("/")}
    with tarfile.open(sdists[0]) as t:
        sdist = {m.name.split("/", 1)[1]: t.extractfile(m).read() for m in t.getmembers() if m.isfile()}
    meta = {n: b for n, b in wheel.items() if ".dist-info/" in n}
    code, want = {n: b for n, b in wheel.items() if n not in meta}, wheel_files()
    bad = [f"wheel: {n} is missing" for n in sorted(want.keys() - code.keys())]
    bad += [f"wheel: {n} is not in pyproject.toml's list" for n in sorted(code.keys() - want.keys())]
    bad += [f"wheel: {n} differs from the repository" for n in sorted(want.keys() & code.keys()) if want[n] != code[n]]

    tree = "gestalt_core/_tree/"
    stored = json.loads(code.get(tree + "evals/retrieval/results/summary.json", b'{"environment": {"code_sha256": {}}}'))["environment"]["code_sha256"]
    if len(stored) != 8:
        bad.append(f"summary.json names {len(stored)} scored files, not 8")
    bad += [f"wheel: {rel} is not the scored file" for rel, sha in stored.items() if hashlib.sha256(code.get(tree + rel, b"")).hexdigest() != sha]

    metadata = Parser().parsestr(next((b.decode("utf-8") for n, b in meta.items() if n.endswith("/METADATA")), ""))
    if (metadata["Name"], metadata["Version"]) != ("gestalt-memory", version):
        bad.append(f"metadata: {metadata['Name']} {metadata['Version']}, expected gestalt-memory {version}")
    base = [r for r in metadata.get_all("Requires-Dist") or [] if "extra ==" not in r]
    if len(base) != 1 or not base[0].startswith("mcp"):
        bad.append(f"metadata: the plain install must need mcp alone, it needs {base}")
    if metadata["Author-email"] or metadata["Maintainer-email"]:
        bad.append("metadata: names an email address")
    bad += [f"wheel: the {n} file is missing" for n in ("LICENSE", "NOTICE", "THIRD-PARTY-NOTICES.md") if not any(m.endswith(f"/licenses/{n}") for m in meta)]
    return bad + private_names("wheel", wheel) + private_names("sdist", sdist)


def main() -> int:
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    problems = check(Path(sys.argv[1]), package_tree.shipped("VERSION").read_text(encoding="utf-8").strip())
    print("\n".join(problems) or "The package holds the listed files, the eight scored files are unchanged, and no private name was found.")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
