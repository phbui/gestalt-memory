#!/usr/bin/env python3
"""Run a capture-inbox commitment's verification command and print timestamped output to paste back.

Phi copy-pastes a bash command already written inside a knowledge/capture-inbox.md commitment
and pastes the output back into the file by hand. This tool runs that command for him and formats
the result for a clean paste. It NEVER decides an item is closed and NEVER touches
capture-inbox.md (or any other file) — closure is a human/agent judgment call made after reading
the output this prints, not something this script performs.

The command runs as an argv list (shlex.split), never through a shell, so a pasted or injected string cannot chain a second command with `;`, `&&`, a pipe
or a substitution. A commitment whose probe needs shell syntax passes `--shell`, which is the explicit opt-in to run it through `sh -c`.

Usage:
  tools/closure-verify.py --command 'ssh hub systemctl --user is-active fleet-heartbeat.timer'
  tools/closure-verify.py --shell --command 'systemctl --user is-active fleet-heartbeat.timer | head -1'
  tools/closure-verify.py --command 'curl -s https://node.example.ts.net/healthz' --label 'monitor-health'
  tools/closure-verify.py --command 'false' --timeout 5
"""
import argparse
import datetime
import shlex
import subprocess
import sys


def run(command: str, timeout: float, shell: bool = False):
    """Run command, capturing stdout+stderr combined and the exit code.

    The default splits the string into an argv list and runs it without a shell. shell=True runs it through `sh -c`.
    Returns (combined_output, returncode, timed_out). A program that does not exist, or a string that does not split, gives exit code 127.
    """
    try:
        argv = command if shell else shlex.split(command)
        proc = subprocess.run(
            argv,
            shell=shell,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=timeout,
        )
        return proc.stdout.decode("utf-8", errors="replace"), proc.returncode, False
    except (OSError, ValueError) as e:
        return f"{type(e).__name__}: {e}\n", 127, False
    except subprocess.TimeoutExpired as e:
        out = (e.stdout or b"").decode("utf-8", errors="replace") if isinstance(e.stdout, (bytes, bytearray)) else (e.stdout or "")
        return out, None, True


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--command", required=True, help="command to run, split into argv without a shell")
    ap.add_argument("--shell", action="store_true", help="run the command through sh -c, for a probe that needs pipes or redirects")
    ap.add_argument("--label", default="", help="tag printed alongside the timestamp")
    ap.add_argument("--timeout", type=float, default=120, help="seconds before the command is killed (default 120)")
    a = ap.parse_args()

    ts = datetime.datetime.now(datetime.timezone.utc).astimezone().isoformat(timespec="seconds")
    header = f"[{ts}]" + (f" {a.label}" if a.label else "")
    print(header)
    print(f"$ {a.command}")

    output, rc, timed_out = run(a.command, a.timeout, shell=a.shell)
    if output:
        print(output, end="" if output.endswith("\n") else "\n")
    if timed_out:
        print(f"(timed out after {a.timeout}s)")
        print("exit: TIMEOUT")
        sys.exit(1)
    print(f"exit: {rc}")
    sys.exit(0)


if __name__ == "__main__":
    main()
