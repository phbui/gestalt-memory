#!/usr/bin/env python3
"""A stand-in for an interactive Claude Code session in a tmux pane, for `fleet move` and reaper tests.

It writes ~/.claude/sessions/<pid>.json the way Claude Code does (pid, sessionId, cwd, tmux, procStart), listens on
<FLEET_INBOX_DIRS>/<pid>.sock, and reads keys from its tty in raw mode, like the TUI's input box:
  - default editor mode: printable keys go into the draft, Escape does nothing, Ctrl+C clears the draft.
  - --vim (Claude Code's "editorMode": "vim"): the box starts in INSERT. Escape switches to NORMAL, where `i` or `a`
    switch back to INSERT and every other key is a vim command that types nothing. Ctrl+C clears the draft.
It draws its input box as a line starting with the prompt glyph, then a rule, so fleet-seat-keys can read the draft.
Enter submits the draft. `/exit` removes the session file and ends the process. Any other submitted text is a prompt:
it is appended to --prompts, and the process keeps running (a real session would start a model turn on it).
"""
import argparse
import json
import os
import socket
import sys
import termios
import time
import tty


def proc_start(pid):
    with open("/proc/%d/stat" % pid) as f:
        return f.read().rsplit(")", 1)[1].split()[19]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sid", required=True)
    ap.add_argument("--seat", required=True)
    ap.add_argument("--cwd", default=os.getcwd())
    ap.add_argument("--vim", action="store_true")
    ap.add_argument("--prompts", default=os.devnull)
    a = ap.parse_args()
    pid = os.getpid()
    sess = os.path.join(os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude"), "sessions")
    os.makedirs(sess, exist_ok=True)
    sock_dir = os.environ["FLEET_INBOX_DIRS"].split(":")[0]
    os.makedirs(sock_dir, exist_ok=True)
    os.chmod(sock_dir, 0o700)
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock_path = os.path.join(sock_dir, "%d.sock" % pid)
    srv.bind(sock_path)
    srv.listen(4)
    rec = {"pid": pid, "sessionId": a.sid, "cwd": a.cwd, "kind": "interactive", "procStart": proc_start(pid),
           "startedAt": 0, "tmux": a.seat + ":@1.%1", "messagingSocketPath": sock_path}
    path = os.path.join(sess, "%d.json" % pid)
    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    tty.setraw(fd)
    draft, insert = "", True
    # The slow host of a race test: seconds before the first drawn box, and before a Ctrl+C is handled.
    time.sleep(float(os.environ.get("FAKE_CLAUDE_DRAW_S") or 0))

    def render():  # the input box the way fleet-seat-keys reads it: a prompt line at column 0, then a rule
        os.write(1, ("\x1b[2J\x1b[H\u276f " + draft + "\r\n" + "\u2500" * 40 + "\r\n").encode("utf-8"))
    try:
        render()
        with open(path, "w") as f:  # after the first drawn box, so a test that waits for this file has a seat it can type into
            json.dump(rec, f)
        while True:
            render()
            ch = os.read(fd, 1).decode("latin-1")
            if ch == "\x1b":
                if a.vim:
                    insert = False
            elif ch == "\x03":
                time.sleep(float(os.environ.get("FAKE_CLAUDE_CLEAR_S") or 0))
                draft = ""
            elif ch in "\r\n":
                if draft == "/exit":
                    break
                if draft:
                    with open(a.prompts, "a") as f:
                        f.write(draft + "\n")
                draft = ""
            elif a.vim and not insert:
                if ch in "ia":
                    insert = True
            else:
                draft += ch
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)
        for p in (path, sock_path):
            try:
                os.unlink(p)
            except OSError:
                pass


if __name__ == "__main__":
    main()
