#!/usr/bin/env python3
"""ci_local.py: run the jobs of .github/workflows/ci.yaml here, the way a GitHub runner runs them (2026-12-15).

PR #6 merged green on every local gate and red on GitHub (run 49494837465). The local runner had psutil, fastapi, TERM, uv and
a decrypted corpus, and the runner had none of them. This driver reads ci.yaml itself, so a job or step added there runs here
with no second list to keep in step. Each job gets:
  - a checkout of the commit as CI sees it: `git archive` with the git-crypt smudge off, so knowledge/ and personal/ stay
    ciphertext, at <out>/<job>/work/gestalt (the runner's layout, which install.sh --quick depends on), as its own git repo;
  - a fresh HOME and an environment built from nothing: no TERM, no TMUX, no uv, no ~/.local/bin, CI=true;
  - for actions/setup-python, a fresh venv of that Python version (uv venv --seed), so pip installs only what the job installs;
  - every `run:` step through `bash --noprofile --norc -e`, as the runner does. A step without "pip install" runs sealed:
    its own user, mount, pid, cgroup and network namespace (loopback only), with ssh, scp and sftp bound over by a tripwire,
    because on the hub a test that escapes reaches real seats (tools/ci/suite-parallel.sh, round 10).
The ci-ok job is judged here from the other jobs' results. Any other `uses:`, step or job key, or `${{ }}` expression is UNSUPPORTED
and fails the run, and tests/test_ci_local.py checks that the plan for ci.yaml has none.

Usage: ci_local.py [--list] [--plan] [--jobs a,b] [--passed a,b] [--rev REV] [--src DIR] [--out DIR] [--workflow FILE] [--keep]
Prints one `CI-LOCAL <job> PASS|FAIL <seconds>s` line per job and a last `CI-LOCAL GREEN|RED` line. Exit 0 green, 1 red, 2 usage.
"""
from __future__ import annotations

import argparse
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
CHECKOUT = "actions/checkout@"
SETUP_PYTHON = "actions/setup-python@"
SUPPORTED_USES = (CHECKOUT, SETUP_PYTHON)
# What this driver acts on. Any other key (if, shell, working-directory, continue-on-error, a job's env or defaults) changes what
# the runner does and nothing here, so it is UNSUPPORTED (round 21).
STEP_KEYS = {"name", "id", "uses", "with", "run", "env"}
JOB_KEYS = {"name", "runs-on", "needs", "steps", "timeout-minutes", "permissions"}
SUMMARY_JOBS = {"ci-ok"}  # judged from the other jobs, never run as steps
SEALED_TOOLS = ("ssh", "scp", "sftp", "ssh-keyscan")
SHELLCHECK_PIN = "shellcheck-py==0.11.0.1"  # the runner ships shellcheck 0.11.0 (ci.yaml, shell job, run 49638607049)


def load(workflow: Path) -> dict:
    return yaml.safe_load(workflow.read_text())


def jobs_of(wf: dict) -> list[str]:
    return list(wf["jobs"])


def plan(wf: dict) -> dict[str, list[tuple[str, str]]]:
    """job -> [(kind, detail)], kind one of checkout, python, run, summary, UNSUPPORTED."""
    out = {}
    for job, spec in wf["jobs"].items():
        steps = []
        if job in SUMMARY_JOBS:
            steps.append(("summary", "every needed job: " + ",".join(spec.get("needs") or [])))
            out[job] = steps
            continue
        for st in spec.get("steps") or []:
            name = st.get("name") or st.get("uses") or st.get("run", "").splitlines()[0]
            odd = sorted(set(st) - STEP_KEYS)
            if odd:
                steps.append(("UNSUPPORTED", "%s in step %r" % (", ".join(odd), name)))
            elif "uses" in st:
                u = st["uses"]
                if u.startswith(CHECKOUT):
                    steps.append(("checkout", u))
                elif u.startswith(SETUP_PYTHON):
                    steps.append(("python", str((st.get("with") or {}).get("python-version", "3"))))
                else:
                    steps.append(("UNSUPPORTED", "uses " + u))
            elif "run" in st:
                text = st["run"] + " " + " ".join(str(v) for v in (st.get("env") or {}).values())
                if "${{" in text:
                    steps.append(("UNSUPPORTED", "expression in step %r" % name))
                else:
                    steps.append(("run", name))
            else:
                steps.append(("UNSUPPORTED", "step %r has neither uses nor run" % name))
        odd = sorted(set(spec) - JOB_KEYS) + sorted("workflow-level " + k for k in ("env", "defaults") if wf.get(k))
        if odd:
            steps.append(("UNSUPPORTED", "job-level " + ", ".join(odd)))
        out[job] = steps
    return out


def no_git_env(env=None) -> dict[str, str]:
    """env without GIT_* variables. A git hook runs with GIT_DIR (and more) set. Under the pre-push hook, `git -C <snapshot>
    init/add/commit` acted on the pushing repo instead: it set core.bare=true in the checkout's config and committed the
    snapshot onto the branch being pushed (2026-12-15). Every git call here, and every step, runs without them."""
    return {k: v for k, v in (os.environ if env is None else env).items() if not k.startswith("GIT_")}


def snapshot(src: Path, rev: str, dest: Path) -> None:
    """The tree at rev as actions/checkout leaves it: ciphertext where git-crypt applies, and a git repo of its own."""
    dest.mkdir(parents=True)
    env = no_git_env()
    arch = subprocess.run(["git", "-C", str(src), "-c", "filter.git-crypt.smudge=cat", "-c", "filter.git-crypt.required=false",
                           "archive", "--format=tar", rev], capture_output=True, check=True, env=env).stdout
    subprocess.run(["tar", "-x", "-C", str(dest)], input=arch, check=True)
    g = ["git", "-C", str(dest), "-c", "user.name=ci-local", "-c", "user.email=ci-local@localhost", "-c", "commit.gpgsign=false"]
    subprocess.run(g[:3] + ["init", "-q"], check=True, env=env)
    if Path(subprocess.run(g[:3] + ["rev-parse", "--absolute-git-dir"], capture_output=True, text=True, env=env).stdout.strip()) != dest / ".git":
        raise SystemExit("ci-local: the snapshot at %s is not its own git repo, refusing to add or commit" % dest)
    subprocess.run(g + ["add", "-A", "-f"], check=True, capture_output=True, env=env)
    subprocess.run(g + ["commit", "-qm", "ci-local " + rev], check=True, capture_output=True, env=env)


def can_seal() -> bool:
    return subprocess.run(["unshare", "-rmnC", "--pid", "--fork", "--mount-proc", "true"], capture_output=True).returncode == 0


def tool_dir(root: Path) -> Path:
    """Tools the runner image has and a seat may lack: shellcheck 0.11.0 through uv when it is not on PATH. The shim is
    built while the network is up and run sealed, so uv runs offline from its cache."""
    d = root / "runner-tools"
    d.mkdir(exist_ok=True)
    if not shutil.which("shellcheck"):
        uv = shutil.which("uv") or str(Path.home() / ".local" / "bin" / "uv")
        subprocess.run([uv, "run", "-q", "--no-project", "--with", SHELLCHECK_PIN, "shellcheck", "--version"], capture_output=True)
        (d / "shellcheck").write_text("#!/bin/sh\nexec %s run -q --offline --no-project --with %s shellcheck \"$@\"\n"
                                      % (shlex.quote(uv), SHELLCHECK_PIN))
        (d / "shellcheck").chmod(0o755)
        os.environ.setdefault("UV_CACHE_DIR", str(Path.home() / ".cache" / "uv"))
    # The runner image has node, npm and npx on PATH (the ui job builds the monitor bundle). A seat keeps node under
    # ~/.local/node/bin, which the fresh PATH leaves out, so link the three in.
    if not shutil.which("node"):
        nodebin = Path.home() / ".local" / "node" / "bin"
        for exe in ("node", "npm", "npx"):
            if (nodebin / exe).exists() and not (d / exe).exists():
                (d / exe).symlink_to(nodebin / exe)
    return d


def base_env(job_root: Path, tools: Path) -> dict[str, str]:
    home = job_root / "home"
    home.mkdir(exist_ok=True)
    # A short TMPDIR, as on the runner (/tmp). Under a deep --out, tmux and the fleet sockets failed with "AF_UNIX path too
    # long" (108 bytes), which no runner sees.
    tmp = Path(tempfile.mkdtemp(prefix="cil-", dir="/tmp"))
    (job_root / "tmpdir").write_text(str(tmp))
    env = {
        # SHELL, USER and LOGNAME as on the runner: `script -c` runs its command through $SHELL, and dash has no `exec -a`.
        "SHELL": "/bin/bash", "USER": os.environ.get("USER", "runner"), "LOGNAME": os.environ.get("USER", "runner"),
        "HOME": str(home), "TMPDIR": str(tmp), "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8", "CI": "true", "GITHUB_ACTIONS": "true",
        "RUNNER_TEMP": str(tmp), "PATH": "%s:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin" % tools,
        "PIP_CACHE_DIR": str(Path.home() / ".cache" / "pip"), "PIP_DISABLE_PIP_VERSION_CHECK": "1",
    }
    if "UV_CACHE_DIR" in os.environ:
        env["UV_CACHE_DIR"] = os.environ["UV_CACHE_DIR"]
    # The ui job's `playwright install chromium` fills the account's browser cache once instead of the fresh HOME every run.
    # The UI tests look for Chromium there too (tests/test_monitor_ui_format.py chromium(), the password-database home).
    env["PLAYWRIGHT_BROWSERS_PATH"] = str(Path.home() / ".cache" / "ms-playwright")
    return env


def sealed_argv(script: Path, job_root: Path) -> list[str]:
    trip = job_root / "tripwire"
    if not trip.exists():
        trip.write_text("#!/bin/sh\necho \"ci-local tripwire: $(basename \"$0\") is blocked in a sealed step ($PYTEST_CURRENT_TEST)\""
                        " | tee -a %s >&2\nexit 99\n" % shlex.quote(str(job_root / "tripwire.log")))
        trip.chmod(0o755)
    binds = " ".join("mount --bind %s /usr/bin/%s || exit 97;" % (shlex.quote(str(trip)), b)
                     for b in SEALED_TOOLS if Path("/usr/bin", b).exists())
    inner = "ip link set lo up 2>/dev/null; %s exec unshare --map-user=%d --map-group=%d bash --noprofile --norc -e %s" % (
        binds, os.getuid(), os.getgid(), shlex.quote(str(script)))
    return ["unshare", "-rmnC", "--pid", "--fork", "--mount-proc", "bash", "-c", inner]


def run_job(job: str, steps: list, src: Path, rev: str, out: Path, seal: bool, tools: Path) -> tuple[bool, str]:
    root = out / job
    work = root / "work" / "gestalt"
    root.mkdir(parents=True, exist_ok=True)
    env = base_env(root, tools)
    root.mkdir(parents=True, exist_ok=True)
    log = (root / "job.log").open("w")
    with log:
        for i, (kind, detail) in enumerate(steps):
            log.write("\n=== step %d %s: %s\n" % (i, kind, detail))
            log.flush()
            if kind == "checkout":
                if not work.exists():
                    snapshot(src, rev, work)
            elif kind == "python":
                venv = root / "venv"
                r = subprocess.run([shutil.which("uv") or str(Path.home() / ".local/bin/uv"), "venv", "-q", "--seed",
                                    "--python", detail, str(venv)], stdout=log, stderr=subprocess.STDOUT)
                if r.returncode:
                    return False, "setup-python %s failed" % detail
                env["PATH"] = "%s:%s" % (venv / "bin", env["PATH"])
                env["VIRTUAL_ENV"] = str(venv)
            elif kind == "run":
                st = WF["jobs"][job]["steps"][i]  # plan() keeps one entry per step, in order
                script = root / ("step%d.sh" % i)
                script.write_text("cd %s\n%s\n" % (shlex.quote(str(work)), st["run"]))
                step_env = {**env, **{k: str(v) for k, v in (st.get("env") or {}).items()}}
                needs_net = "pip install" in st["run"] or "uv " in st["run"]
                argv = sealed_argv(script, root) if (seal and not needs_net) else ["bash", "--noprofile", "--norc", "-e", str(script)]
                r = subprocess.run(argv, env=step_env, cwd=str(work), stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
                if r.returncode:
                    return False, "step %r exit %d" % (detail, r.returncode)
            else:
                return False, "%s %s" % (kind, detail)
    trip = root / "tripwire.log"
    if trip.exists() and trip.read_text().strip():
        return False, "a sealed step tried the network (tripwire.log)"
    return True, ""


WF: dict = {}


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--workflow", default=str(REPO / ".github" / "workflows" / "ci.yaml"))
    ap.add_argument("--list", action="store_true", help="print the job ids and exit")
    ap.add_argument("--plan", action="store_true", help="print each job's steps as this driver will run them and exit")
    ap.add_argument("--jobs", default="", help="comma-separated job ids (default all)")
    ap.add_argument("--passed", default="", help="jobs that were green in an earlier run of the same commit, for ci-ok's needs")
    ap.add_argument("--rev", default="HEAD")
    ap.add_argument("--src", default=str(REPO))
    ap.add_argument("--out", default="")
    ap.add_argument("--keep", action="store_true", help="keep the job trees and venvs")
    ap.add_argument("--no-seal", action="store_true", help="run steps without the namespace seal (not on the hub)")
    a = ap.parse_args(argv)
    global WF
    WF = load(Path(a.workflow))
    p = plan(WF)
    if a.list:
        print("\n".join(jobs_of(WF)))
        return 0
    if a.plan:
        for job, steps in p.items():
            for kind, detail in steps:
                print("%s\t%s\t%s" % (job, kind, detail))
        return 1 if any(k == "UNSUPPORTED" for s in p.values() for k, _ in s) else 0
    want = [j for j in a.jobs.split(",") if j] or jobs_of(WF)
    bad = [j for j in want if j not in p]
    if bad:
        print("ci-local: no such job in %s: %s" % (a.workflow, ",".join(bad)), file=sys.stderr)
        return 2
    src = Path(a.src).resolve()
    rev = subprocess.run(["git", "-C", str(src), "rev-parse", "--verify", a.rev + "^{commit}"], capture_output=True, text=True,
                         env=no_git_env()).stdout.strip()
    if not rev:
        print("ci-local: %s is not a commit in %s" % (a.rev, src), file=sys.stderr)
        return 2
    seal = not a.no_seal and can_seal()
    if not seal and not a.no_seal:
        print("ci-local: no user namespaces here, so steps run unsealed", file=sys.stderr)
    out = Path(a.out) if a.out else Path(tempfile.mkdtemp(prefix="ci-local-%s-" % rev[:8]))
    out.mkdir(parents=True, exist_ok=True)
    tools = tool_dir(out)
    results: dict[str, str] = {j: "success" for j in a.passed.split(",") if j}
    green = True
    for job in want:
        t0 = time.time()
        if job in SUMMARY_JOBS:
            needs = WF["jobs"][job].get("needs") or []
            missing = [n for n in needs if results.get(n) != "success"]
            ok, why = not missing, ("needed jobs not run or not green: " + ",".join(missing)) if missing else ""
        else:
            ok, why = run_job(job, p[job], src, rev, out, seal, tools)
        results[job] = "success" if ok else "failure"
        green &= ok
        print("CI-LOCAL %s %s %ds%s" % (job, "PASS" if ok else "FAIL", time.time() - t0, "" if ok else "  " + why), flush=True)
        if not ok and (out / job / "job.log").exists():
            tail = (out / job / "job.log").read_text(errors="replace").splitlines()[-40:]
            print("\n".join("  | " + ln for ln in tail), flush=True)
    if not a.keep:
        for job in want:
            for sub in ("work", "venv", "home"):
                shutil.rmtree(out / job / sub, ignore_errors=True)
            if (out / job / "tmpdir").exists():
                shutil.rmtree((out / job / "tmpdir").read_text().strip(), ignore_errors=True)
        if green and not a.out:  # a green run leaves nothing behind; a red one keeps its logs
            shutil.rmtree(out, ignore_errors=True)
    logs = out if out.exists() else "removed"
    print("CI-LOCAL %s rev=%s jobs=%s logs=%s" % ("GREEN" if green else "RED", rev[:8], ",".join(want), logs), flush=True)
    return 0 if green else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
