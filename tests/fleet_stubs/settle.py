"""Wait for an effect, never for a length of time (round 21: fixed sleeps made the gates flaky on a loaded host).

- run_settled: run a command and return once every shell it left in the background has ended, so "nothing was sent" is final.
- until: poll a condition. The limit only bounds a hang, so it is long, and a miss is a failure with a name.
- ui_until, ui_drawn, ui_quiet, ui_still: the same for a browser page.
- pane_shows, holds_lock, armed: the conditions that several test files wait for.
"""
from __future__ import annotations

import json
import os
import select
import socket
import subprocess
import time
import types

LIMIT_S = 60  # a bound on a hang, not a measure of anything


def until(cond, what: str = "the condition", limit: float = LIMIT_S, step: float = 0.05):
    """The first truthy value of cond(). Fails after `limit` seconds."""
    end = time.monotonic() + limit
    while True:
        got = cond()
        if got:
            return got
        assert time.monotonic() < end, "%s did not hold within %g s" % (what, limit)
        time.sleep(step)


def started(p: subprocess.Popen) -> subprocess.Popen:
    """p, once the kernel shows its environment. Popen returns when the exec closes the pipe, and the kernel fills
    /proc/<pid>/environ a moment later. A reader in between sees an empty file, so an ssh seat read as local (2026-12-23, under load)."""
    path = "/proc/%d/environ" % p.pid
    if os.path.exists("/proc/self/environ"):
        until(lambda: p.poll() is not None or open(path, "rb").read(1), "the environment of pid %d" % p.pid)
    return p


def own_clock(monkeypatch, module, now) -> None:
    """Give one module its own time.time. `monkeypatch.setattr(module.time, "time", ...)` reaches the shared time module, so every
    thread of the process, a live server's too, reads the changed clock."""
    monkeypatch.setattr(module, "time", types.SimpleNamespace(**{**vars(time), "time": now}))


def run_settled(argv, limit: float = LIMIT_S, **kw) -> subprocess.CompletedProcess:
    """subprocess.run, then wait for the background shells of argv. They inherit the write end of a pipe, and its read end
    closes when the last one has exited. A child that python starts with close_fds (a detached daemon) is not waited for."""
    r, w = os.pipe()
    try:
        try:
            got = subprocess.run([str(a) for a in argv], pass_fds=(w,), **kw)
        finally:
            os.close(w)
        assert select.select([r], [], [], limit)[0], "a background process of %s still runs after %g s" % (argv[:2], limit)
        return got
    finally:
        os.close(r)


def next_tick(pid: int) -> None:
    """Return once a process started now is younger than pid. Start times count in ticks of 10 ms, so on a fast host two processes
    can have the same one, and the hook that keeps the older of two copies then finds no older one (GitHub run 51370182577)."""
    with open("/proc/%d/stat" % pid) as f:
        born = int(f.read().rsplit(")", 1)[1].split()[19])
    until(lambda: int(time.clock_gettime(time.CLOCK_BOOTTIME) * os.sysconf("SC_CLK_TCK")) > born, "a later tick than the start of pid %d" % pid, step=0.005)


def end_group(p: subprocess.Popen) -> None:
    """End a child started with start_new_session=True and everything it started. gpu-lease's job outlives its killed wrapper on
    purpose (round 22), so p.kill() alone leaves the job running."""
    try:
        os.killpg(p.pid, 9)
    except ProcessLookupError:
        pass
    p.wait()


def gone(pid: int, what: str = "") -> None:
    """Return once pid has ended. A zombie counts as ended: it runs nothing, and only its parent can reap it."""
    def look():
        try:
            with open("/proc/%d/stat" % pid) as f:
                return f.read().rsplit(")", 1)[1].split()[0] == "Z"
        except OSError:
            return True
    until(look, "the end of pid %d %s" % (pid, what))


def no_process(*words: str) -> None:
    """Return once no process has every word in its command line, such as a detached helper that must have run its course."""
    def look():
        for d in os.listdir("/proc"):
            if d.isdigit() and int(d) != os.getpid():
                try:
                    with open("/proc/%s/cmdline" % d) as f:
                        line = f.read().replace("\0", " ")
                except OSError:
                    continue
                if all(w in line for w in words):
                    return False
        return True
    until(look, "the end of every process with %s" % " ".join(words))


def pane_shows(target: str, text: str = "", *tmux: str, env=None, limit: float = LIMIT_S) -> str:
    """The pane's screen once it holds text, or anything at all when text is empty. tmux: the server's own arguments, such as -S and a socket."""
    def look():
        out = subprocess.run(["tmux", *tmux, "capture-pane", "-p", "-t", target], capture_output=True, text=True, env=env).stdout
        return out if text in out and out.strip() else ""
    return until(look, "the pane %s showing %r" % (target, text), limit)


def holds_lock(path) -> None:
    """Return once some other process holds the flock on path."""
    until(lambda: os.path.exists(path) and subprocess.run(["flock", "-n", str(path), "true"]).returncode != 0, "a lock on %s" % path)


def bind_unix(path):
    """A bound Unix socket at path, however long the path is. The kernel takes 107 bytes, and a socket below pytest's temp folder
    passes that when TMPDIR is a few letters longer, as in ci-local. Linux only: the folder is named by its open descriptor."""
    folder = os.open(os.path.dirname(str(path)), os.O_RDONLY)
    try:
        s = socket.socket(socket.AF_UNIX)
        s.bind("/proc/self/fd/%d/%s" % (folder, os.path.basename(str(path))))
        return s
    finally:
        os.close(folder)


def waits_for_lock(path) -> None:
    """Return once some process is blocked on the flock on path. Linux only: /proc/locks marks a waiter with "->"."""
    inode = ":%d " % os.stat(path).st_ino
    until(lambda: any("-> FLOCK" in ln and inode in ln for ln in open("/proc/locks")), "a waiter on %s" % path)


def armed(registry, wid: str) -> None:
    """Return once watch-run holds the watcher wid armed in its registry."""
    def look():
        try:
            with open(os.path.join(str(registry), wid + ".json")) as f:
                return json.load(f).get("state") == "armed"
        except (OSError, ValueError):
            return False
    until(look, "watcher %s armed" % wid)


# Browser pages (Playwright). A loaded host draws late, so a page test waits for frames and facts, never for milliseconds.

# for ui_still: the boxes of every element a selector names
BOXES = "(q) => [...document.querySelectorAll(q)].map((e) => { const r = e.getBoundingClientRect(); return [r.x, r.y, r.width, r.height].map(Math.round); })"


def ui_until(page, look, what: str = "the page", limit: float = LIMIT_S):
    """until() for a page: Playwright handles its routes and events between two looks."""
    end = time.monotonic() + limit
    while True:
        got = look()
        if got:
            return got
        assert time.monotonic() < end, "%s did not hold within %g s" % (what, limit)
        page.wait_for_timeout(50)


def ui_drawn(page, frames: int = 2) -> None:
    """Return after the page has drawn this many more frames. An event handler has run and its state is on the screen by the
    second one, so a claim that something is absent is about the drawn result. A simulation that steps once per frame takes more."""
    page.evaluate("(n) => new Promise((done) => { const step = () => (n-- > 0 ? requestAnimationFrame(step) : done()); step(); })", frames)


def ui_live(page) -> None:
    """Return once the page holds the monitor's first snapshot: the node count in the header is not 0/0. A feed or a sheet can be
    drawn before that from a request of its own. A frame sent then is lost, and a store swapped then is no swap to the page (2026-12-23)."""
    page.wait_for_function("/[1-9]$/.test((document.querySelector('.counts b')?.textContent || '').trim())")


def ui_watch(page, selector: str, text: str = "") -> None:
    """Start to note whether the page ever draws `selector` (with `text`). Call it before the act that causes it. ui_saw then waits for
    the note, which stays, and not for the thing itself, which can come and go before a slow test looks."""
    page.evaluate("""([sel, text]) => { const saw = (window.__saw ??= {}), k = sel + '|' + text; saw[k] = 0;
      const look = () => { if ([...document.querySelectorAll(sel)].some((e) => e.textContent.includes(text))) saw[k] += 1; };
      look(); new MutationObserver(look).observe(document.body, { subtree: true, childList: true, characterData: true, attributes: true }); }""", [selector, text])


def ui_saw(page, selector: str, text: str = "") -> None:
    page.wait_for_function("(k) => window.__saw[k] > 0", arg="%s|%s" % (selector, text))


def ui_quiet(page) -> None:
    """ui_drawn, then one request of the page itself: every request the page sent before it has reached the test's routes."""
    ui_drawn(page)
    page.evaluate("() => fetch('/healthz').then((r) => r.text()).catch(() => '')")


def ui_still(page, read: str, arg=None, frames: int = 10):
    """The value of the page function `read` once it has stayed the same for this many frames in a row, such as a box at rest."""
    return page.evaluate("""([arg, want]) => new Promise((done, fail) => { const read = %s; let last, same = 0, n = 0;
      const step = () => { const now = JSON.stringify(read(arg) ?? null); same = now === last ? same + 1 : 0; last = now;
        if (same >= want) return done(JSON.parse(now)); if (++n > 3000) return fail(new Error('never at rest: ' + now)); requestAnimationFrame(step); };
      step(); })""" % read, [arg, frames])
