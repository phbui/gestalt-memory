"""One subprocess wrapper. Every call has a timeout, and a timeout kills the child's process group and returns within DRAIN_S of it."""
import os
import signal
import subprocess
from dataclasses import dataclass


DRAIN_S = 2.0  # after the kill, how long to read what the pipes still hold


@dataclass
class Result:
    returncode: int | None  # None when the call timed out
    stdout: str
    stderr: str
    timed_out: bool = False

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and not self.timed_out


def run(cmd, *, timeout: float, cwd=None, env=None, input: str | None = None, check: bool = False) -> Result:
    """Run argv `cmd` (a list, never a shell string) and return a Result. `timeout` is required.

    The child starts in its own session, so on a timeout the child and its process group are killed. A
    grandchild that made its own session (setsid) survives that kill and may hold the pipes open, so the last read ends after DRAIN_S
    and the result holds the output read so far. check=True raises
    subprocess.CalledProcessError for a non-zero exit and subprocess.TimeoutExpired for a timeout. A missing program is reported as returncode 127."""
    if isinstance(cmd, (str, bytes)):
        raise TypeError("proc.run takes an argv list, not a shell string")
    try:
        p = subprocess.Popen(cmd, cwd=cwd, env=env, stdin=subprocess.PIPE if input is not None else subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, errors="replace",
                             start_new_session=True)
    except FileNotFoundError as e:
        if check:
            raise
        return Result(127, "", str(e))
    try:
        out, err = p.communicate(input=input, timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_group(p)
        out, err = _drain(p)
        if check:
            raise subprocess.TimeoutExpired(cmd, timeout, output=out, stderr=err)
        return Result(None, out or "", err or "", timed_out=True)
    if check and p.returncode != 0:
        raise subprocess.CalledProcessError(p.returncode, cmd, out, err)
    return Result(p.returncode, out, err)


def _drain(p: subprocess.Popen) -> tuple[str, str]:
    """What the killed child wrote, read for at most DRAIN_S. The pipes are closed after it, whoever still holds the other end."""
    try:
        return p.communicate(timeout=DRAIN_S)
    except subprocess.TimeoutExpired as e:
        for f in (p.stdin, p.stdout, p.stderr):
            try:
                if f:
                    f.close()
            except OSError:  # unsent input to a reader that is gone
                pass
        return tuple(x.decode("utf-8", "replace") if isinstance(x, bytes) else x or "" for x in (e.output, e.stderr))


def _kill_group(p: subprocess.Popen) -> None:
    try:
        os.killpg(p.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        p.kill()


def git(*args: str, cwd=None, timeout: float = 30, check: bool = False) -> Result:
    return run(["git", *args], cwd=cwd, timeout=timeout, check=check)
