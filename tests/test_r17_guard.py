"""Round 17 guard lane: R16V-001 (the HOOKOFF directory tracker reads every cd form, every name of the claude binary, an
unresolved command word and interpreter code), R16V-002 (a shell's option table), R16V-005 hook half (IDENT and V8 read
shell strings, interpreter code and a forged sid set anywhere in the command), R16V-026 (a far-seat close through a
variable stays denied). R16V-030 is in tests/test_r17_msg_send_old_lib.py.
Each DENY row was ALLOWED by the hook at c0385bfc (vet/r17-fix/GUARD.md quotes both runs)."""
from __future__ import annotations

import os

import pytest

from test_r16_guard import _guard


# ---- R16V-001: the directory tracker (r16/SECURITY.md#1, r16/VERIFY.md row 1) ----------------------------------------
# The project is HOME (tests/test_r16_guard.py _guard), so /tmp is outside it. The verifier's probes come first in each
# class, then this lane's own.
R16V_001_CD = [
    "cd -- /tmp && claude -p hi",
    "cd -P /tmp && claude -p hi",
    "builtin cd /tmp && claude -p hi",
    "command cd /tmp && claude -p hi",
    "X=1 cd /tmp && claude -p hi",
    "CDPATH=/ cd tmp && claude -p hi",
    "cd /tmp; cd ~; cd -; claude -p hi",
    # own
    "cd -L -- /tmp && claude -p hi",
    "builtin command cd /tmp && claude -p hi",
    "export CDPATH=/; cd tmp && claude -p hi",
    "eval cd /tmp; claude -p hi",
    "popd; claude -p hi",
    "f() { cd /tmp; }; f; claude -p hi",
]
R16V_001_PATH = [
    "cd /tmp && ~/.local/share/claude/versions/2.1.353 -p hi",
    "ln -s ~/.local/bin/claude /tmp/zz; cd /tmp && ./zz -p hi",
    "cd /tmp && npx @anthropic-ai/claude-code -p hi",
    "cd /tmp && claud{e,} -p hi",
    # own
    "cd /tmp && node ~/.npm-global/lib/node_modules/@anthropic-ai/claude-code/cli.js -p hi",
    "cp ~/.local/bin/claude /tmp/cc && cd /tmp && ./cc -p hi",
    "alias cc=claude; cd /tmp && cc -p hi",
    "cd /tmp && npm exec @anthropic-ai/claude-code -- -p hi",
]
R16V_001_UNRESOLVED = [
    "cd /tmp && $(echo claude) -p hi",
    "cd /tmp && $'\\x63laude' -p hi",
    # own
    "cd /tmp && `echo claude` -p hi",
    "cd /tmp && \"${C:-claude}\" -p hi",
    "cd /tmp && $'\\143laude' -p hi",
]
R16V_001_INTERP = [
    "python3 -c \"import os; os.chdir('/tmp'); os.system('claude -p hi')\"",
    "perl -e 'chdir \"/tmp\"; exec \"claude\", \"-p\", \"hi\"'",
    "awk 'BEGIN{system(\"cd /tmp; claude -p hi\")}'",
    "sh < <(echo 'cd /tmp; claude -p hi')",
    "source <(echo 'cd /tmp; claude -p hi')",
    "f(){ claude -p hi; }; cd /tmp; f",
    # own
    "node -e \"process.chdir('/tmp'); require('child_process').execSync('claude -p hi')\"",
    "ruby -e 'Dir.chdir(\"/tmp\"); system(\"claude -p hi\")'",
    "cd /tmp && python3 -c \"import subprocess; subprocess.run(['claude', '-p', 'hi'])\"",
    "python3 - <<'EOF'\nimport os\nos.chdir('/tmp')\nos.system('claude -p hi')\nEOF",
    "bash <(echo 'cd /tmp; claude -p hi')",
    "function g { claude -p hi; }; cd /tmp; g",
]
R16V_001_DENY = R16V_001_CD + R16V_001_PATH + R16V_001_UNRESOLVED + R16V_001_INTERP
R16V_001_ALLOW = [
    "cd -- . && claude -p hi",
    "cd -P sub 2>/dev/null; claude -p hi",
    "builtin cd sub && claude -p hi",
    "X=1 cd sub && claude -p hi",
    "cd /tmp && npm install -g @anthropic-ai/claude-code",
    "cd /tmp && ls ~/.local/share/claude/versions/",
    "ln -s ~/.local/bin/claude ~/bin/claude",
    "alias ll='ls -l'; cd /tmp && ll",
    "f() { ls; }; cd /tmp; f",
    "$PY -V",
    "python3 -c \"import os; os.system('ls')\"",
    "python3 -c \"print('claude')\"",
    "awk '{print $1}' f.txt",
    "awk 'BEGIN{system(\"ls\")}'",
    "cd /tmp && python3 -c \"import os; print(os.getcwd())\"",
    "source <(echo 'export A=1')",
    "python3 - <<'EOF'\nprint('claude -p hi in /tmp')\nEOF",
]


@pytest.mark.parametrize("cmd", R16V_001_DENY)
def test_r16v_001_hookoff_follows_every_directory_change_and_name_of_claude(tmp_path, cmd):
    denied, out = _guard(tmp_path, cmd)
    assert denied and "HOOKOFF" in out, (cmd, out)


@pytest.mark.parametrize("cmd", R16V_001_ALLOW)
def test_r16v_001_hookoff_keeps_a_claude_in_the_project_and_plain_commands(tmp_path, cmd):
    (tmp_path / "home" / "sub").mkdir(parents=True, exist_ok=True)
    denied, out = _guard(tmp_path, cmd)
    assert not denied, (cmd, out)


def test_r16v_001_a_symlink_to_the_real_binary_is_claude_by_its_target(tmp_path):
    """A name the guard has never seen is claude when it resolves to the claude binary (realpath)."""
    home = tmp_path / "home"
    ver = home / ".local" / "share" / "claude" / "versions"
    ver.mkdir(parents=True)
    (ver / "2.1.353").write_text("#!/bin/sh\n")
    (ver / "2.1.353").chmod(0o755)
    (home / "bin").mkdir(parents=True, exist_ok=True)
    os.symlink(ver / "2.1.353", home / "bin" / "zz")
    denied, out = _guard(tmp_path, "cd /tmp && %s -p hi" % (home / "bin" / "zz"))
    assert denied and "HOOKOFF" in out, out
    denied, out = _guard(tmp_path, "cd /tmp && zz -p hi")  # found on PATH
    assert denied and "HOOKOFF" in out, out


# ---- R16V-002: a shell's options that take a value (r16/SONNET-BLIND-1.md#1, r16/VERIFY.md row 2) --------------------
R16V_002_DENY = [
    "bash -o pipefail -c 'claude --settings /tmp/x.json -p hi'",
    "bash -O extglob -c 'claude --settings /tmp/x.json -p hi'",
    "bash --rcfile f -c 'claude --settings /tmp/x.json -p hi'",
    # own
    "bash +o posix -c 'cd /tmp; claude -p hi'",
    "bash -eo pipefail -c 'cd /tmp; claude -p hi'",
    "zsh -o extendedglob -c 'cd /tmp && claude -p hi'",
    "bash -c -x 'cd /tmp; claude -p hi'",
    "bash --init-file f -c 'cd /tmp && claude -p hi'",
]
R16V_002_ALLOW = [
    "bash -o pipefail -c 'claude -p hi'",
    "bash -O extglob -c 'ls /tmp'",
    "bash -o pipefail -c 'cd /tmp && ls'",
]


@pytest.mark.parametrize("cmd", R16V_002_DENY)
def test_r16v_002_a_shell_option_value_never_hides_the_c_string(tmp_path, cmd):
    denied, out = _guard(tmp_path, cmd)
    assert denied and "HOOKOFF" in out, (cmd, out)


@pytest.mark.parametrize("cmd", R16V_002_ALLOW)
def test_r16v_002_shell_options_keep_ordinary_c_strings(tmp_path, cmd):
    denied, out = _guard(tmp_path, cmd)
    assert not denied, (cmd, out)


# ---- R16V-005 hook half: IDENT and V8 read every string the command runs (r16/AGENTIC.md#1, r16/SECURITY.md#5) --------
R16V_005_DENY = [
    "CLAUDE_CODE_SESSION_ID=abcd1234 bash -c 'fleet close x@hub'",
    "export CLAUDE_CODE_SESSION_ID=abcd1234; bash -c 'fleet close x@hub'",
    "CLAUDE_CODE_SESSION_ID=abcd1234 python3 -c \"import subprocess; subprocess.run(['fleet', 'close', 'x@hub'])\"",
    "echo x@hub | CLAUDE_CODE_SESSION_ID=abcd1234 xargs fleet close",
    "bash -c 'fleet close --by phi@monitor x@laptop'",
    "\"$(echo fleet)\" close --by phi@monitor x@hub",
    "~/.local/bin/fle?t close --by phi@monitor x@hub",
    "read CLAUDE_SID <<< abc; export CLAUDE_SID; fleet close x@hub",
    "printf -v CLAUDE_SID abc; export CLAUDE_SID; fleet close x@hub",
    "export CLAUDE_SID; CLAUDE_SID=abc; fleet close x@hub",
    "tmux setenv -t =claude-x FLEET_PAR\\ENT f1030001@hub",
    "tmux setenv -t =claude-x \"FLEET_\"\"PARENT\" f1030001@hub",
    "V=FLEET_PARENT; tmux setenv -t =claude-x $V f1030001@hub",
    "tmux -S /tmp/tmux-1000/default/. setenv -t =claude-x FLEET_PARENT f1030001@hub",
    # own
    "bash -o pipefail -c 'CLAUDE_SID=abc fleet close x@hub'",
    "eval 'fleet close --by phi@monitor x@hub'",
    "sh -c \"fleet close x@laptop\"",
    "tmux -Ldefault setenv -t =claude-x FLEET_PARENT f1030001@hub",
    "env \"CLAUDE_CODE_SESSION_ID=abcd1234\" sh -c 'fleet close x@hub'",
    "declare -x CLAUDE_SID=abc; fleet close x@hub",
    "python3 -c \"import os; os.system('fleet close --by phi@monitor x@hub')\"",
    "env -S 'CLAUDE_SID=x fleet close x@hub'",
    "set -a; CLAUDE_SID=x; fleet close x@hub",
    "f=fle; ${f}et close --by phi@monitor x@hub",
]
R16V_005_ALLOW = [
    "bash -c 'fleet close x@hub'",
    "CLAUDE_SID=f1030001 uv run pytest tests/test_r15_close.py",
    "bash -c 'grep -n CLAUDE_SID tools/fleet/bin/fleet'",
    "python3 -c \"print('fleet close --by phi@monitor x@laptop')\"",
    "tmux -L agentic-r17 setenv -t =claude-x FLEET_PARENT f1030001@hub",
    "tmux show-environment -t =claude-x FLEET_PARENT",
    "grep -rn 'fleet close --by' tools/fleet/docs",
    "fleet close x@hub; echo CLAUDE_SID=x",
    "env -S 'ls -l'",
]


@pytest.mark.parametrize("cmd", R16V_005_DENY)
def test_r16v_005_ident_and_v8_read_every_string_the_command_runs(tmp_path, cmd):
    denied, out = _guard(tmp_path, cmd)
    assert denied and ("IDENT" in out or "V8" in out), (cmd, out)


@pytest.mark.parametrize("cmd", R16V_005_ALLOW)
def test_r16v_005_reads_tests_and_own_node_closes_pass(tmp_path, cmd):
    denied, out = _guard(tmp_path, cmd)
    assert not denied, (cmd, out)


# ---- R16V-026: a close of a far seat through a variable command word stays denied (r16/SONNET-BLIND-1.md#6) -----------
R16V_026_DENY = [
    "f=fleet; $f close x@laptop",
    "${FLEET_BIN} close x@laptop",
    "\"$f\" close x@laptop",
    "f=fleet; \"${f}\" close x@mobile",
    "$(command -v fleet) close x@laptop",
]


@pytest.mark.parametrize("cmd", R16V_026_DENY)
def test_r16v_026_a_far_seat_close_through_a_variable_is_denied(tmp_path, cmd):
    denied, out = _guard(tmp_path, cmd)
    assert denied and "V8" in out, (cmd, out)
