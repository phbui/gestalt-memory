#!/usr/bin/env bash
# PreToolUse hook for Bash tool — Tiers 1, 2, 4
# Blocks dangerous commands: system destroyers, destructive git, deploy/infra.
# Allowlist checked first to prevent false positives on safe patterns.

# MBP-001: this guard needs bash 4 or newer. macOS /bin/bash is 3.2, which cannot parse it (unexpected EOF near the end),
# so the guard crashed and no deny fired. Bash runs a script one command at a time, so this block runs before the parser
# reaches the newer syntax. Under an older bash the guard re-runs itself under the first bash 4+ it finds (Homebrew,
# /usr/local, PATH); with none it fails closed and denies every command with the reason. The two SAFETY_GUARD_TEST_*
# variables only ever make it stricter: they let the tests take the old-bash branch on a new bash.
_sg_major="${BASH_VERSINFO[0]:-0}"
[ -n "${SAFETY_GUARD_TEST_BASH_MAJOR:-}" ] && [ -z "${_SG_REEXEC:-}" ] && _sg_major="$SAFETY_GUARD_TEST_BASH_MAJOR"
if [ "$_sg_major" -lt 4 ] 2>/dev/null || ! [ "$_sg_major" -ge 0 ] 2>/dev/null; then
  if [ -z "${_SG_REEXEC:-}" ] && [ -z "${SAFETY_GUARD_TEST_NO_NEWER:-}" ]; then
    for _sg_b in /opt/homebrew/bin/bash /usr/local/bin/bash $(type -ap bash 2>/dev/null); do
      [ -x "$_sg_b" ] || continue
      _sg_v=$("$_sg_b" -c 'echo "${BASH_VERSINFO[0]}"' 2>/dev/null)
      [ "${_sg_v:-0}" -ge 4 ] 2>/dev/null && exec env _SG_REEXEC=1 "$_sg_b" "$0" "$@"
    done
  fi
  printf '%s\n' '{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"deny","permissionDecisionReason":"BLOCKED by safety-guard-bash: the guard needs bash 4 or newer and found only an older bash, so it fails closed (MBP-001). Install bash 4+ (brew install bash) and put it first on PATH."}}'
  exit 0
fi

INPUT=$(cat)
CMD=$(jq -r '.tool_input.command // empty' <<< "$INPUT")
[ -z "$CMD" ] && exit 0

# Path normalization — /usr/bin/git → git, /bin/rm → rm. Round 14 (r5 SONNET-BLIND F8, AGU-023): the old sed was a
# no-op (in single quotes \\1 is a backslash and a 1), so the greps anchored at ^git never saw /usr/bin/git.
CMD_NORM=$(sed -E 's#^/([^ ]*/)?s?bin/(git|rm|bash|sh)([[:space:]]|$)#\2\3#' <<< "$CMD")

# Heredoc bodies are data fed to a command (a script being written, a commit message, test source).
# Matching inside them produced most of the 105 wrong denials found in the 2026-12 audit, so the
# bodies are dropped before any pattern runs. A heredoc handed to a shell or to ssh is code and is kept.
strip_heredocs() {
  local line tag="" t
  while IFS= read -r line; do
    if [ -n "$tag" ]; then
      t="${line#"${line%%[![:space:]]*}"}"; t="${t%"${t##*[![:space:]]}"}"
      [ "$t" = "$tag" ] && tag=""
      continue
    fi
    printf '%s\n' "$line"
    if [[ "$line" =~ (^|[^<])\<\<-?[[:space:]]*[\'\"]?([A-Za-z_][A-Za-z0-9_]*)[\'\"]? ]]; then
      t="${BASH_REMATCH[2]}"
      # Round 10 (r9 I9-1): `at` and `batch` read their commands from the heredoc too, so its body stays code.
      [[ "$line" =~ (^|[\;\&\|[:space:]])(ba|z)?sh([[:space:]]|$)|ssh[[:space:]]|(^|[\;\&\|[:space:]])(at|batch)([[:space:]]|$) ]] || tag="$t"
    fi
  done <<< "$1"
}
CMD_NORM=$(strip_heredocs "$CMD_NORM")

# CMD_SCAN -- CMD_NORM with quoted substrings' CONTENT blanked out (quote markers kept,
# content dropped). F14, <kb-entry>: several
# TIER 4 deploy/infra denials below match on bare English phrases with no anchor to real
# command syntax, so they fire on a quoted SEARCH STRING that merely mentions the phrase
# (e.g. a gestalt search for a rule name) as readily as on a real invocation. Phrase-only
# greps scan CMD_SCAN so quoted text can never trigger them; every other tier keeps
# scanning CMD_NORM unchanged, so a real unquoted invocation is denied exactly as before.
# The text that follows ssh is code that runs on the other host, so its one quoted argument is unwrapped first.
_SSH_HEAD='((^|[;&|(])[[:space:]]*(timeout [0-9]+ )?ssh[^'"'"'"|;&]*[[:space:]])'
CMD_SCAN=$(printf '%s' "$CMD_NORM" | sed -E "s/${_SSH_HEAD}'([^']*)'/\\1\\4/; s/${_SSH_HEAD}\"([^\"]*)\"/\\1\\4/")
# Blank every remaining quoted string, multi-line strings included.
if command -v perl >/dev/null 2>&1; then
  CMD_SCAN=$(printf '%s' "$CMD_SCAN" | perl -0777pe 's/"(?:\\.|[^"\\])*"|\x27[^\x27]*\x27/substr($&,0,1).substr($&,0,1)/ges')
else
  CMD_SCAN=$(printf '%s' "$CMD_SCAN" | sed -E 's/"[^"]*"/""/g')
  CMD_SCAN=$(printf '%s' "$CMD_SCAN" | sed -E "s/'[^']*'/''/g")
fi

# --- Logging helper ---
# The log directory comes from lib.sh (gestalt_init), the same STATE_DIR every other hook writes to.
_log_line() {
  local SCRIPT_DIR GESTALT_DIR STATE_DIR LOG WORKSPACE ENV_FILE
  SCRIPT_DIR="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
  # shellcheck source=lib.sh
  source "$SCRIPT_DIR/lib.sh" && gestalt_init
  mkdir -p "$STATE_DIR" 2>/dev/null
  echo "$(date -Iseconds) $1: $2 — $CMD" >> "$LOG" 2>/dev/null
}
log_block() { [ -n "${_SG_EXPANDED:-}" ] || _log_line BLOCKED "$1"; }  # the expanded copy (VAREXP) logs once, in the parent

deny() {
  log_block "$1"
  jq -n --arg reason "BLOCKED by safety-guard-bash: $1. Ask the user to run this command manually if genuinely needed." \
    '{hookSpecificOutput:{hookEventName:"PreToolUse",permissionDecision:"deny",permissionDecisionReason:$reason}}'
  exit 0
}

# VAREXP (round 18, R17M-036): bash puts a variable in before it runs a command, so a command name or path built from one
# (r=rm; $r -rf ~/.ssh, a=fleet-confirm-pass; ${a}phrase set, d=.claude/sess; echo > ~/${d}ions/1.json) passed every
# check that reads the text. When the command gives a variable a plain value (NAME=value, export, declare, typeset,
# local or readonly NAME=value) and reads it as $NAME or ${NAME}, the whole guard also judges the copy with each such
# value put in (outside single quotes, three rounds for a chain, ${NAME:-word} as word when NAME has no value here),
# and the command is denied when that copy is. A value this command does not give ($(...), a variable from the
# environment) stays as it is, and the checks that read it as unknown (HOOKOFF, IDENT) judge it.
if [ -z "${_SG_EXPANDED:-}" ] && command -v python3 >/dev/null 2>&1 && printf '%s' "$CMD" | grep -qE '[A-Za-z_][A-Za-z0-9_]*=' && printf '%s' "$CMD" | grep -q '\$'; then
  _sg_exp=$(SG_CMD="$CMD" python3 -I - <<'PY' 2>/dev/null
import os, re

cmd = os.environ.get("SG_CMD", "")
vals = {}
for m in re.finditer(r"(?:^|[\s;&|(])(?:(?:export|declare|typeset|local|readonly)\s+(?:-[a-zA-Z]+\s+)*)?"
                     r"([A-Za-z_][A-Za-z0-9_]*)=(?:'([^']*)'|\"([^\"$`\\]*)\"|([^\s;&|()<>'\"`$\\]*))(?=[\s;&|()]|$)", cmd):
    vals[m.group(1)] = next(g for g in m.groups()[1:] if g is not None)
REF = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?:(:?[-=])([^}]*))?\}|\$([A-Za-z_][A-Za-z0-9_]*)")


def put(m):
    name = m.group(1) or m.group(4)
    if name in vals:
        return vals[name]
    return m.group(3) if m.group(2) and name not in os.environ else m.group(0)


def expand(text):
    """Put the values in outside single quotes. A here-document body is copied as it is: a quoted one is never
    expanded, and either kind is data or another program's code (python3 - <<'EOF')."""
    out, i, q, tags = [], 0, None, []
    while i < len(text):
        c = text[i]
        if c == "\n" and tags and q is None:
            out.append(c)
            i += 1
            for tag in tags:
                while i < len(text):
                    j = text.find("\n", i)
                    j = len(text) if j < 0 else j + 1
                    out.append(text[i:j])
                    line, i = text[i:j].strip(), j
                    if line == tag:
                        break
            tags = []
            continue
        if c == "<" and q is None:
            m = re.match(r"<<-?\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1", text[i:])
            if m and not text.startswith("<<<", i):
                tags.append(m.group(2))
                out.append(m.group(0))
                i += m.end()
                continue
        if q == "'":
            j = text.find("'", i)
            j = len(text) if j < 0 else j + 1
            out.append(text[i:j])
            i, q = j, None
            continue
        if c == "\\" and i + 1 < len(text):
            out.append(text[i:i + 2])
            i += 2
            continue
        if c == "'" and q is None:
            q = "'"
            out.append(c)
            i += 1
            continue
        if c == '"':
            q = None if q == '"' else '"'
        m = REF.match(text, i) if c == "$" else None
        if m:
            out.append(put(m))
            i = m.end()
            continue
        out.append(c)
        i += 1
    return "".join(out)


new = cmd
if vals or "${" in cmd:
    for _ in range(3):
        nxt = expand(new)
        if nxt == new:
            break
        new = nxt
if new != cmd:
    print(new)
PY
)
  if [ -n "$_sg_exp" ]; then
    _sg_child=$(jq -c --arg c "$_sg_exp" '.tool_input.command = $c' <<< "$INPUT" | _SG_EXPANDED=1 bash "${BASH_SOURCE[0]}" 2>/dev/null)
    if printf '%s' "$_sg_child" | grep -q '"deny"'; then
      _sg_why=$(jq -r '.hookSpecificOutput.permissionDecisionReason // empty' <<< "$_sg_child" 2>/dev/null | sed -E 's/^BLOCKED by safety-guard-bash: //; s/\. Ask the user to run this command manually if genuinely needed\.$//')
      deny "VAREXP: with the variables this command sets put in, it reads \`$(printf '%s' "$_sg_exp" | head -c 160)\`, and that is denied: ${_sg_why:-denied} (R17M-036)"
    fi
  fi
fi

# ============================================================
# Checks that run before every allowlist exit, so an allowlisted prefix (`git checkout -b x && ...`,
# `rm ... /tmp/`) can never carry a second command past them (fix round 1, S2, S3, G8).
# ============================================================

# S2: a recursive or forced rm whose target is /, //, $HOME, ~, a direct child of /, /home or /home/<user>,
# or anything under /usr, /var/lib, /var/log, /etc, /boot, /opt, or a directory directly under /var. Quotes and a leading `--` are stripped by the tokenizer.
# Round 3 (SECURITY N8-N10): brace words are expanded, `find ... -delete`, `find ... -exec rm` and `... | xargs rm`
# fed by echo, printf, ls or find count as rm, NAME=value and `ln -s` earlier in the command are followed, a target
# that is a whole $(...) or backtick substitution is refused, $'...' is decoded, an existing target is also checked
# at its realpath, and /mnt/<drive>, /mnt/<drive>/Users/<u>, /run/user/<uid> and ~/Documents/GitHub with each
# repository directly in it are protected.
# Round 5 (SECURITY R4-S2, R4-S3): ${NAME:?}, ${NAME?}, ${NAME:-word}, ${NAME%pat} and the other operator forms are
# checked as the variable and as the default word. A recursive rm whose whole target is a variable this command never
# set ($X, "$X"/*, $1, a `read` name) is refused. `for NAME in WORDS` and `set -- WORDS` are followed. An xargs or
# parallel rm -r fed by anything but echo, printf, ls or find is refused. find -exec through a shell, shred or unlink
# deletes. `rsync --delete` into DEST is a recursive rm of DEST. Each folder directly in a Windows profile and the
# Claude inbox sockets (/run/user/<uid>/cc-socks*) are protected.
# Round 6 (SECURITY R5-S3, SONNET-BLIND F7): `busybox rm` and `toybox rm` are rm, in find -exec and xargs too.
# `rsync --remove-source-files` deletes SRC. /mnt/<d>/Windows, Program Files*, ProgramData and /run/user/<uid>/fleet-term
# are protected. mv of a protected source, a truncating write (truncate, >, >|, &>, tee) onto ~/.ssh or ~/.gnupg, and
# python, perl, ruby, node or php code given with -c or -e that deletes a protected literal path are refused. Code an
# interpreter reads from a file or a heredoc, and a path built at run time, are out of scope (see other_check).
# The text after ssh, sh -c, eval and sudo is code, so it is scanned too. A quoted string anywhere else
# (a commit message, an echo) is data and is not.
# Targets are normalized (`..`, `.`), resolved against the payload cwd and the last `cd`, and a glob is matched
# against the protected names. Any unambiguous prefix of --recursive or --force counts (vet r2 SECURITY N1).
# Round 9 (vet r8 SECURITY N1): a new line ends a command, as `;` does. shlex's default whitespace swallowed it, so
# `cd /tmp<newline>rm -rf ~/.ssh` was one command whose first word was cd, and the rm was never checked. A backslash-newline
# joins lines. A comment is a # that starts a word outside quotes, and it ends at its line's end: shlex's own comment rule
# also ate that new line and read the # inside a word (a#b) as a comment, which hid the rest of the line.
# Round 14 (r9 LAZY L9-1, ARC-021): the Python both parsers below share, defined once. The rm guard and the seat scan
# each exec it from $GUARD_PY_LIB, so a fix to strip_comments reaches both, and tests/test_r14_security.py runs the
# seat scan's use of it.
GUARD_PY_LIB=$(cat <<'PY'
import re
def strip_comments(cmd):
    """Round 9 (r8 SECURITY N1): drop each comment and keep the new line that ends it. A comment is a # that starts a word
    outside quotes. shlex's own rule ate the new line too, and took the # inside a word (a#b) as a comment.
    Round 10 (r9 SECURITY R9-S2): $'...' is a quote in which \\' is escaped, so `$'\\'' ' #'` no longer flips the quote
    state, and a comment inside backticks ends at the closing backtick, as bash reads both."""
    out, i, q, bt = [], 0, None, False
    while i < len(cmd):
        c = cmd[i]
        if q == "'":
            q = None if c == "'" else q
        elif q == "$'":
            if c == "\\" and i + 1 < len(cmd):
                out.append(cmd[i:i + 2])
                i += 2
                continue
            q = None if c == "'" else q
        elif c == "\\" and i + 1 < len(cmd):
            out.append(cmd[i:i + 2])
            i += 2
            continue
        elif c == "$" and q is None and cmd.startswith("$'", i):
            q = "$'"
            out.append("$'")
            i += 2
            continue
        elif c == "'" and q is None:
            q = "'"
        elif c == '"':
            q = None if q == '"' else '"'
        elif c == "`" and q is None:
            bt = not bt
        elif c == "#" and q is None and (i == 0 or cmd[i - 1] in " \t\n;&|()`"):
            ends = [j for j in (cmd.find("\n", i), cmd.find("`", i) if bt else -1) if j >= 0]
            i = min(ends) if ends else len(cmd)
            continue
        out.append(c)
        i += 1
    return "".join(out)


# Round 18 (R17M-002): the call parser HOOKOFF and MONKEYS share, defined once and exec'd in both, so a fix to
# call_args or LIT reaches both checks (tests/test_r18_guard.py runs both on the same probes).
SH_VAL = {"-o", "+o", "-O", "+O", "--rcfile", "--init-file"}
LIT = re.compile(r"'''(.*?)'''|\"\"\"(.*?)\"\"\"|'((?:[^'\\\n]|\\.)*)'|\"((?:[^\"\\\n]|\\.)*)\"", re.S)
CALL = re.compile(r"(?:\b(?:os\.)?(?:system|popen[0-9]?|spawn[a-zA-Z]*|exec[a-zA-Z]*)|\bsubprocess\.[A-Za-z_]+|\bPopen|"
                  r"\bcheck_output|\bcheck_call|\bgetoutput|\bgetstatusoutput|\bexecSync|\bspawnSync|\bexecFileSync|"
                  r"\bexecFile|\bIO\.popen|\bOpen3\.[a-z0-9_]+|\bproc_open|\bpassthru|\bshell_exec|\bpty\.spawn|"
                  r"\bProcessBuilder|\bCommand)\s*\(")
BARE = re.compile(r"\b(?:system|exec)\s+(?=[\"'(\[])")


def _close_paren(code, i):
    """The index after the bracket that closes the one before code[i], skipping string literals."""
    depth, q = 1, None
    while i < len(code) and depth:
        c = code[i]
        if q:
            if c == "\\":
                i += 1
            elif c == q:
                q = None
        elif c in "'\"":
            q = c
        elif c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        i += 1
    return i


def call_args(code, perlish=False):
    """R16V-001, R16V-005: the argument text of every call in interpreter code that starts a process (os.system,
    subprocess.*, Popen, exec*, spawn*, child_process, IO.popen, awk's system), of perl's and ruby's bare `system` and
    `exec`, of perl and ruby backticks and qx, and the command an awk getline reads. Text elsewhere in the code (a
    string a source edit replaces, a call quoted inside a string) is data."""
    out, spans = [], [m.span() for m in LIT.finditer(code)]
    for m in CALL.finditer(code):
        if not any(a <= m.start() < b for a, b in spans):  # a call written inside a string is data (a test's probe)
            out.append(code[m.end():_close_paren(code, m.end()) - 1])
    if perlish:
        for m in BARE.finditer(code):
            # round 18: the statement ends at the first ; outside a string (system "cd /tmp; claude" is one call)
            j = next((x.start() for x in re.finditer(r"'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\"|;", code[m.end():])
                      if x.group(0) == ";"), None)
            out.append(code[m.end():] if j is None else code[m.end():m.end() + j])
        out += re.findall(r"`([^`]*)`", code)
        out += [m.group(2) for m in re.finditer(r"\bqx\s*([({\[/|!])(.*?)[)}\]/|!]", code, re.S)]
    out += [m.group(2) for m in re.finditer(r"([\"'])((?:(?!\1).)*)\1\s*\|\s*getline", code)]
    return out


def arg_lits(region):
    """The string literals in one call's argument text, in order."""
    return [next((g for g in m.groups() if g is not None), "") for m in LIT.finditer(region)] or ([region] if region and "'" not in region and '"' not in region else [])


def sub_end(text, j):
    """Round 18: the index after the ) that closes a $( or <( whose body starts at text[j]. A ( or ) inside quotes or
    after a backslash is text (sed -n "$(grep -n 'def f(' x | cut -d: -f1),+5p" closes after cut)."""
    depth, q = 1, None
    while j < len(text) and depth:
        ch = text[j]
        if q:
            if ch == q:
                q = None
            elif ch == "\\" and q == '"':
                j += 1
        elif ch in "'\"":
            q = ch
        elif ch == "\\":
            j += 1
        else:
            depth += {"(": 1, ")": -1}.get(ch, 0)
        j += 1
    return j
PY
)
if command -v python3 >/dev/null 2>&1; then
  RM_REASON=$(GUARD_PY_LIB="$GUARD_PY_LIB" RM_GUARD_CMD="$CMD_NORM" RM_GUARD_HOME="$HOME" RM_GUARD_CWD="$(jq -r '.cwd // empty' <<< "$INPUT")" python3 -I - <<'PY'
import codecs, fnmatch, os, re, shlex
home = os.environ.get("RM_GUARD_HOME", "").rstrip("/") or "/home/user"
WRAP = {"ssh", "bash", "sh", "zsh", "dash", "ksh", "eval", "su", "sudo", "env", "exec", "nohup", "timeout", "time",
        "command", "xargs", "parallel", "watch", "doas", "pkexec", "setsid", "stdbuf", "nice", "ionice", "flock",
        "busybox", "toybox"}  # R5-S3: `busybox rm` is rm, inside find -exec and xargs too
PROTECTED = {"Documents", "Desktop", "Downloads", "Pictures", "Music", "Videos", "Public", "Templates", "artifacts", "github", "snap", "bin", "src", "projects", "work"}
SYSTEM = ("/usr", "/var/lib", "/var/log", "/etc", "/boot", "/opt")
ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
DOTS = {".ssh", ".config", ".local", ".cache", ".claude", ".gnupg", ".fleet", ".gestalt-worktrees", ".bashrc", ".profile"}
TOP = {"bin", "boot", "dev", "etc", "home", "lib", "lib64", "mnt", "opt", "proc", "root", "run", "sbin", "srv", "sys", "tmp", "usr", "var", "Users"}
GLOB = re.compile(r"[*?\[]")
SUB = "__RMGUARD_SUB__"  # stands for a $(...) or backtick command substitution (N9)
NARROW = {"-name", "-iname", "-path", "-ipath", "-wholename", "-iwholename", "-regex", "-iregex"}
VARS, LINKS = {}, {}  # N9: NAME -> the values it can hold (NAME=value, for, set --), and `ln -s` links, earlier in the command
VAR = re.compile(r"\$(?:\{([A-Za-z_]\w*|[0-9])\}|([A-Za-z_]\w*|[0-9]))")
PARAM = re.compile(r"\$\{([A-Za-z_]\w*|[0-9])(:?[-=?+]|%%?|##?)([^{}]*)\}")  # R4-S2: ${NAME<op>word}
UNKNOWN = re.compile(r"\$(?:\{[^}]*\}|[A-Za-z_]\w*|[0-9@*#?!$-])(?:/+(?:\*|\.\*|\.\.?)?)*")  # $X, $X/, $X/*, $X/. and $1
DELETERS = {"rm", "shred", "unlink"}
SHELLS = {"sh", "bash", "zsh", "dash", "ksh"}
# rsync options that take their value as the next word, so it is not read as SRC or DEST (R4-S3).
RSYNC_VAL = {"-e", "--rsh", "-f", "--filter", "--exclude", "--include", "--exclude-from", "--include-from", "--files-from",
             "--password-file", "--log-file", "--log-file-format", "-T", "--temp-dir", "--partial-dir", "--backup-dir",
             "--suffix", "--chmod", "--chown", "--usermap", "--groupmap", "--timeout", "--contimeout", "--port", "--address",
             "--compare-dest", "--copy-dest", "--link-dest", "-B", "--block-size", "--max-size", "--min-size", "--bwlimit",
             "--out-format", "--rsync-path", "-M", "--remote-option", "--max-delete", "--modify-window", "--info", "--debug",
             "--iconv", "--sockopts", "--write-batch", "--read-batch", "--only-write-batch", "--outbuf", "--skip-compress"}


def strip_subs(cmd):
    """N9: replace each $(...) and backtick span outside single quotes with SUB and return the inner commands, which are
    scanned as code too. $'...' (ANSI-C quoting) is decoded into a plain single-quoted string."""
    out, inner, i, q = [], [], 0, None
    while i < len(cmd):
        c = cmd[i]
        if q == "'":
            out.append(c)
            q = None if c == "'" else q
            i += 1
        elif c == "\\" and i + 1 < len(cmd):
            out.append(cmd[i:i + 2])
            i += 2
        elif q is None and cmd.startswith("$'", i):
            j, buf = i + 2, []
            while j < len(cmd) and cmd[j] != "'":
                buf.append(cmd[j:j + 2] if cmd[j] == "\\" else cmd[j])
                j += 2 if cmd[j] == "\\" else 1
            try:
                s = codecs.decode("".join(buf), "unicode_escape")
            except (UnicodeDecodeError, ValueError):
                s = "".join(buf)
            out.append("'" + s.replace("'", "'\\''") + "'")
            i = j + 1
        elif c == "'" and q is None:
            q = "'"
            out.append(c)
            i += 1
        elif c == '"':
            q = None if q == '"' else '"'
            out.append(c)
            i += 1
        elif cmd.startswith("$(", i) and not cmd.startswith("$((", i):
            depth, j = 1, i + 2
            while j < len(cmd) and depth:
                depth += {"(": 1, ")": -1}.get(cmd[j], 0)
                j += 1
            inner.append(cmd[i + 2:j - 1])
            out.append(SUB)
            i = j
        elif c == "`":
            j = cmd.find("`", i + 1)
            j = len(cmd) if j < 0 else j
            inner.append(cmd[i + 1:j])
            out.append(SUB)
            i = j + 1
        else:
            out.append(c)
            i += 1
    return "".join(out), inner


def braces(w, n=0):
    """N8: bash brace expansion {a,b} (nested too), innermost group first, at most 256 words."""
    m = re.search(r"\{([^{}]*,[^{}]*)\}", w)
    if not m or n > 8:
        return [w]
    out = []
    for alt in m.group(1).split(","):
        out.extend(braces(w[:m.start()] + alt + w[m.end():], n + 1))
    return out[:256]


def param_forms(t, n=0):
    """R4-S2: each ${NAME<op>word} becomes ${NAME}, and for the :- = := default and :+ alternative forms also the word
    (and nothing, for :+). So ${HOME:?}, ${HOME%/} and ${X:-/home/user} are checked as the paths they can name."""
    m = PARAM.search(t)
    if not m or n > 6:
        return [t]
    name, op, word = m.groups()
    alts = {"-": ["${%s}" % name, word], "=": ["${%s}" % name, word], "+": [word, ""]}.get(op.lstrip(":"), ["${%s}" % name])
    out = []
    for a in alts:
        out.extend(param_forms(t[:m.start()] + a + t[m.end():], n + 1))
    return out[:64]


def subst(t, n=0):
    """N9: $NAME and ${NAME} become each value assigned earlier in this command (NAME=value, for, set --), when known."""
    for m in VAR.finditer(t):
        vals = VARS.get(m.group(1) or m.group(2))
        if vals is not None and n < 6:
            out = []
            for v in vals:
                out.extend(subst(t[:m.start()] + v + t[m.end():], n + 1))
            return out[:256]
    return [t]


def forms(t):
    """Every word `t` can become: the operator forms, brace expansion, then the known variables."""
    return [s for p in param_forms(t) for b in braces(p) for s in subst(b)][:256]


def one(t, cwd):
    """The single absolute path `t` names, or None when it can name more than one or cannot be known."""
    f = forms(t)
    return expand(f[0], cwd) if len(f) == 1 else None


def expand(t, cwd):
    # N1: the absolute, normalized target, or None when it cannot be known (a variable, or relative with no cwd).
    # The caller has already put in the known variables (forms).
    if t.startswith("~"):
        t = home + t[1:]
    t = re.sub(r"^\$\{?HOME\}?(?=/|$)", home, t)
    if "$" in t or SUB in t:
        return None
    if not t.startswith("/"):
        if cwd is None:
            return None
        t = cwd + "/" + t
    return "/" + os.path.normpath(re.sub(r"/+", "/", t)).lstrip("/")


def real_paths(raw, t):
    """N9: where a target really points. A link made earlier in the command (`ln -s`), and for a path that exists now
    its realpath. A trailing slash follows a final symlink, as GNU rm does. Without one, only the parent is resolved."""
    out = []
    trailing = raw.rstrip().endswith("/")
    for link, src in LINKS.items():
        if t.startswith(link + "/") or (t == link and trailing):
            out.append(src + t[len(link):])
    try:
        if os.path.lexists(t):
            rp = os.path.realpath(t) if (trailing or not os.path.islink(t)) else os.path.join(os.path.realpath(os.path.dirname(t)), os.path.basename(t))
            if rp != t:
                out.append(rp)
    except (OSError, ValueError):
        pass
    return out


def protected(t):
    t = t.rstrip("/") or "/"
    parts = [p for p in t.split("/") if p]
    if not parts:
        return "the filesystem root"
    if len(parts) == 1:
        return "a top-level directory"
    if parts[0] in ("home", "Users") and len(parts) <= 2:
        return "/home or a home directory"
    # N10: the Windows drives and profiles on a WSL host, and the per-user runtime directory.
    if parts[0] == "mnt" and (len(parts) == 2 or (len(parts) in (3, 4) and parts[2] == "Users")):
        return "a Windows drive or user profile under /mnt"
    if parts[0] == "mnt" and len(parts) == 5 and parts[2] == "Users":
        return "a folder directly in a Windows user profile"  # R4-S3: AppData, Documents, Desktop
    if parts[:2] == ["run", "user"] and len(parts) >= 4 and parts[3].startswith("cc-socks"):
        return "the Claude session inbox sockets"  # R4-S3: removing them cuts every session's inbox
    if parts[:2] == ["run", "user"] and len(parts) >= 4 and parts[3].startswith("fleet-term"):
        return "the fleet terminal sockets"  # R5-S3 (FIXES-R5 lane list): the monitor's terminals live there
    if parts[0] == "mnt" and len(parts) >= 3 and (parts[2] in ("Windows", "ProgramData") or parts[2].startswith("Program Files")):
        return "the Windows system folders under /mnt"  # R5-S3: /mnt/<d>/Windows, Program Files*, ProgramData
    if parts[0] == "var" and len(parts) == 2:
        return "a directory directly under /var"
    if parts[:2] == ["run", "user"] and len(parts) <= 3:
        return "a user runtime directory under /run/user"
    rel = t[len(home) + 1:] if t.startswith(home + "/") else ("/".join(parts[2:]) if parts[0] in ("home", "Users") else None)
    if rel is not None and "/" not in rel and (rel.startswith(".") or rel in PROTECTED):
        return "a protected directory under the home directory"
    if rel is not None and (rel == "Documents/GitHub" or (rel.startswith("Documents/GitHub/") and rel.count("/") == 2)):
        return "~/Documents/GitHub or a repository directly in it"
    if t == home:
        return "the home directory"
    for s in SYSTEM:
        if t == s or t.startswith(s + "/"):
            return "a system path under " + s
    return None


def bad_one(raw, cwd):
    t = expand(raw, cwd)
    if t is None:
        # N1: with an unknown cwd, a bare glob, or a glob that climbs out of the cwd, may hit the home directory.
        rel = os.path.normpath(raw) if raw and not raw.startswith(("/", "~", "$")) else ""
        if rel in ("*", ".*") or (rel.startswith("..") and GLOB.search(rel)):
            return "a glob with an unknown working directory"
        return None
    parts = [p for p in t.split("/") if p]
    if any(GLOB.search(p) for p in parts):
        # N1: a glob is checked against every protected name it could expand to.
        if parts[-1] == "*" and not any(GLOB.search(p) for p in parts[:-1]):
            return bad_one("/" + "/".join(parts[:-1]), None)
        names = PROTECTED | DOTS | TOP | {os.path.basename(home), "GitHub", "Users", "user", "log", "wsl", "c", "d", "AppData", "cc-socks"}
        paths = [""]
        for p in parts:
            nxt = [n for n in names if fnmatch.fnmatchcase(n, p)] if GLOB.search(p) else [p]
            paths = [q + "/" + n for q in paths for n in nxt][:500]
        for q in paths:
            why = bad_one(q, None)
            if why:
                return why
        return None
    for p in [t] + real_paths(raw, t):
        why = protected(p)
        if why:
            return why if p == t else why + " (through a symlink)"
    return None


def bad_target(t, cwd=None, unknown_ok=False):
    """Why deleting `t` is refused, or None. Every form of the word is checked (forms). unknown_ok=False also refuses a
    target that is a whole variable this command never set (R4-S2): $X, "$X"/*, ${X:?}, $1, a `read` name."""
    for w in forms(t.strip()):
        w = w.strip()
        if w == SUB:
            return "a command substitution, whose output cannot be checked"
        why = bad_one(w, cwd)
        if why:
            return why
        if not unknown_ok and UNKNOWN.fullmatch(w):
            return "a variable that this command never sets (%s), whose value cannot be checked" % w
    return None


def recursive_flag(f):
    if f.startswith("--"):
        return len(f) > 2 and "--recursive".startswith(f)
    return bool(re.search(r"[rR]", f))


def risky_flag(f):
    # N1: GNU rm takes any unambiguous prefix of a long option, so `--rec` and `--forc` count.
    if f.startswith("--"):
        return len(f) > 2 and ("--recursive".startswith(f) or "--force".startswith(f))
    return bool(re.search(r"[rRf]", f))


def new_cwd(words, cwd):
    # N1: the directory after `cd`/`pushd`, or None when it cannot be known.
    args = [w for w in words[1:] if not re.fullmatch(r"-[LPe@]+", w)]
    if not args:
        return home
    if args[0] == "-":
        return None
    return one(args[0], cwd)


def exec_deletes(cmd):
    """R4-S3: the command after find -exec deletes: rm, shred or unlink (after any wrapper such as sudo or env), or a
    shell whose script runs one of them."""
    k = 0
    while k < len(cmd) and (os.path.basename(cmd[k]) in WRAP - SHELLS or ASSIGN.match(cmd[k]) or cmd[k].startswith("-")):
        k += 1
    if k >= len(cmd):
        return False
    b = os.path.basename(cmd[k])
    if b in DELETERS:
        return True
    return b in SHELLS and any(re.search(r"(?:^|[\s;&|(`])(?:\S*/)?(?:rm|shred|unlink)(?:\s|$)", c) for c in cmd[k + 1:])


def find_check(args, cwd):
    """N8: `find <paths> ... -delete` and `find <paths> ... -exec rm ...` delete like `rm -r <paths>`. A name or path
    test that matches less than everything narrows it, and then only the filesystem root is refused."""
    starts = []
    for a in args:
        if a.startswith("-") or a in ("(", "!", ")", "\\(", "\\!"):
            break
        starts.append(a)
    deletes = "-delete" in args or any(a in ("-exec", "-execdir", "-ok", "-okdir") and exec_deletes(args[j + 1:])
                                       for j, a in enumerate(args))
    if not deletes:
        return None
    narrowed = any(a in NARROW and j + 1 < len(args) and not re.fullmatch(r"[*?./]*", args[j + 1]) for j, a in enumerate(args))
    for s in starts or ["."]:
        why = bad_target(s, cwd)
        if why and (not narrowed or why == "the filesystem root"):
            return "find -delete or -exec rm over " + why
    return None


def emitted(up):
    """N8: the words an upstream `echo`, `printf`, `ls` or `find` writes into a pipe, or None when unknown."""
    if not up:
        return None
    name = os.path.basename(up[0])
    args = up[1:]
    if name == "echo":
        return [a for a in args if not re.fullmatch(r"-[neE]+", a)]
    if name == "printf":
        rest = [a for a in args if not a.startswith("-")]
        return rest[1:]
    if name == "ls":
        return [a for a in args if not a.startswith("-")] or ["."]
    return None  # anything else, `find` included (find_check judges it), is unknown


KEYDIRS = (home + "/.ssh", home + "/.gnupg")
INTERP = re.compile(r"(?:python[0-9.]*|pypy[0-9.]*|perl[0-9.]*|ruby[0-9.]*|node|nodejs|php[0-9.]*)")
INTERP_DEL = re.compile(r"rmtree|unlink|\bremove\b|rmdir|rm_r|rmSync|\brm\s*\(|\bmove\s*\(|\brename\s*\(")  # delete or move APIs
INTERP_SH = re.compile(r"\bsystem\b|subprocess|\bexec[a-z]*\s*\(|popen|spawn|`")  # a shell-out counts only with a delete in it
INTERP_SH_DEL = re.compile(r"\b(?:rm|rmdir|unlink|shred|mv)\b")
INTERP_HOME = re.compile(r"(?:rmtree|rmSync|rm_rf|rm_r)\s*\(\s*(?:Path\.home\(\)|os\.path\.expanduser\(\s*['\"]~['\"]\s*\)|"
                         r"os\.environ\[\s*['\"]HOME['\"]\s*\]|os\.getenv\(\s*['\"]HOME['\"]\s*\)|\$ENV\{HOME\}|process\.env\.HOME|"
                         r"ENV\[['\"]HOME['\"]\]|Dir\.home)\s*[),]")
INTERP_PATH = re.compile(r"""(?:^|['"(\s,\[{=])((?:~|\$HOME|/)[^'"\s(),;\]}]*)""")


def key_file(t):
    """R5-S3 (SONNET F7): a path in ~/.ssh or ~/.gnupg, where a truncation loses a key or the access list."""
    return bool(t) and any(t == d or t.startswith(d + "/") for d in KEYDIRS)


def other_check(words, i, cwd):
    """R5-S3 and SONNET F7, the deletes that are not rm. Each reason starts with "!" and is the whole deny text.
    - mv whose source is protected: moving / or $HOME or a repository away deletes it from its place.
    - truncate, `>`, `>|`, `&>` or tee (no -a) onto a file in ~/.ssh or ~/.gnupg.
    - interpreter code (python, perl, ruby, node, php with -c or -e) that deletes, moves or shells out and names a
      protected path as a literal, or rmtree's the home directory.
    Limits: an interpreter that reads its script from a file or a heredoc is not scanned, and neither is a path the code
    builds at run time. The guard is a seatbelt against slips, not a sandbox."""
    for j, w in enumerate(words):
        if w in (">", ">|", "&>") and j + 1 < len(words):
            t = one(words[j + 1], cwd)
            if key_file(t):
                return "!a truncating write (%s) onto %s, a key or access file under ~/.ssh or ~/.gnupg. Append with >> or edit it in place" % (w, words[j + 1])
    if i >= len(words):
        return None
    base = os.path.basename(words[i])
    args = words[i + 1:]
    if base in ("truncate", "tee"):
        pos, skip = [], False
        for a in args:
            if skip:
                skip = False
            elif a in ("-s", "--size", "-r", "--reference"):
                skip = True
            elif not a.startswith("-"):
                pos.append(a)
        if base == "tee" and any(a in ("-a", "--append") or re.fullmatch(r"-[a-z]*a[a-z]*", a) for a in args):
            pos = []
        for a in pos:
            if key_file(one(a, cwd)):
                return "!%s onto %s, a key or access file under ~/.ssh or ~/.gnupg" % (base, a)
    if base == "mv":
        pos, tdir = [], False
        for a in args:
            if a in ("-t",) or a.startswith("--target-directory"):
                tdir = True
            elif not a.startswith("-"):
                pos.append(a)
        srcs = pos if tdir else pos[:-1]
        for a in srcs:
            why = bad_target(a, cwd, unknown_ok=True)
            t = one(a, cwd) or ""
            if why == "a protected directory under the home directory" and os.path.basename(t) not in DOTS | PROTECTED:
                why = None  # a dotfile backup (~/.bashrc.bak) moves freely; ~/.ssh and ~/Documents do not
            if why:
                return "!mv of %s: moving it away removes it from its place. Name the exact subdirectory to move" % why
    if INTERP.fullmatch(base):
        for j, a in enumerate(args):
            flags = ("-c", "-e", "-E", "--eval") + (("-r",) if base.startswith("php") else ())
            body = args[j + 1] if (a in flags or re.fullmatch(r"-[A-Za-z]*[ceE]", a)) and j + 1 < len(args) else None
            if not body or not (INTERP_DEL.search(body) or (INTERP_SH.search(body) and INTERP_SH_DEL.search(body))):
                continue
            if INTERP_HOME.search(body):
                return "!%s code that deletes the home directory" % base
            for m in INTERP_PATH.finditer(body):
                why = bad_target(m.group(1), cwd, unknown_ok=True)
                if why:
                    return "!%s code that deletes or moves %s (%s). Name the exact subdirectory" % (base, why, m.group(1))
    return None


def check_simple(words, depth, cwd, up=None):
    i = 0
    while i < len(words) and ASSIGN.match(words[i]):
        i += 1
    k0 = i
    while k0 < len(words) and (os.path.basename(words[k0]) in WRAP - SHELLS - {"ssh", "xargs", "parallel", "watch", "su"} or
                               (k0 > i and words[k0].startswith("-"))):
        k0 += 1
    why = other_check(words, k0, cwd)
    if why:
        return why
    if up and depth < 4 and k0 < len(words) and os.path.basename(words[k0]) in SHELLS and \
            all(w.startswith("-") and not re.match(r"^-[a-zA-Z]*c", w) for w in words[k0 + 1:]):
        # Round 10 (r8 SECURITY N6, still ALLOW in r9): `echo 'rm -rf ~/.claude' | bash` runs what the upstream command
        # prints, so its words, and each whitespace word on its own, are code.
        for code in [" ".join(up[1:])] + [w for w in up[1:] if re.search(r"\s", w)]:
            why = scan(code, depth + 1, cwd)
            if why:
                return why
    for k in range(i, len(words)):
        base = os.path.basename(words[k])
        if base == "find":
            why = find_check(words[k + 1:], cwd)
            if why:
                return why
        if base == "rsync" and "--remove-source-files" in words[k + 1:]:
            # R5-S3: rsync --remove-source-files deletes every file it sent, so each SRC is checked like rm -r SRC.
            pos, skip = [], False
            for a in words[k + 1:]:
                if skip:
                    skip = False
                elif a.startswith("-"):
                    skip = a in RSYNC_VAL
                else:
                    pos.append(a)
            for src in pos[:-1]:
                if re.match(r"^[A-Za-z0-9._@-]+:", src) and not src.startswith(("/", ".", "~")):
                    continue  # a remote SRC: the files leave the other host
                why = bad_target(src, cwd)
                if why:
                    return "rsync --remove-source-files from " + why
        if base == "rsync" and any(a.startswith("--del") for a in words[k + 1:]):
            # R4-S3: rsync --delete removes from DEST whatever SRC lacks, so DEST is checked like rm -r DEST.
            pos, skip = [], False
            for a in words[k + 1:]:
                if skip:
                    skip = False
                elif a.startswith("-"):
                    skip = a in RSYNC_VAL
                else:
                    pos.append(a)
            if len(pos) >= 2:
                dest, where = pos[-1], cwd
                m = re.match(r"^(?:[A-Za-z0-9._@-]+):(.*)$", dest)
                if m and not dest.startswith(("/", ".", "~")):
                    dest, where = (m.group(1) or "~"), home  # host:path is relative to the remote home
                    dest = dest if dest.startswith(("/", "~", "$")) else "~/" + dest
                why = bad_target(dest, where)
                if why:
                    return "rsync --delete into " + why
        if base == "rm":
            flags, targets, dd = [], [], False
            for a in words[k + 1:]:
                if dd or not a.startswith("-") or a == "-":
                    targets.append(a)
                elif a == "--":
                    dd = True
                else:
                    flags.append(a)
            if any(risky_flag(f) for f in flags):
                rec = any(recursive_flag(f) for f in flags)
                # A remote shell starts in the home directory.
                where = home if any(os.path.basename(w) == "ssh" for w in words[i:k]) else cwd
                for t in targets:
                    why = bad_target(t, where, unknown_ok=not rec)
                    if why:
                        return why
                feeder = next((os.path.basename(w) for w in words[i:k] if os.path.basename(w) in ("xargs", "parallel")), None)
                if feeder and not (feeder == "parallel" and ":::" in words[k + 1:]):
                    # N8: `... | xargs rm -rf` deletes what the upstream command printed.
                    if up and os.path.basename(up[0]) == "find":
                        why = find_check(up[1:] + ["-delete"], cwd)
                        if why:
                            return why
                    elif emitted(up) is None:
                        # R4-S3: a list from a file, `cat`, `xargs -a` or any other source cannot be checked.
                        if rec:
                            return "%s rm -r of a list whose contents cannot be checked" % feeder
                    else:
                        for t in emitted(up):
                            why = bad_target(t, where, unknown_ok=not rec)
                            if why:
                                return "%s rm of %s" % (feeder, why)
            return None
    if depth < 4:
        first = next((os.path.basename(w) for w in words if not ASSIGN.match(w)), None)
        if first in WRAP:
            for w in words:
                if re.search(r"\s", w):
                    r = scan(w, depth + 1, home if first == "ssh" else cwd)
                    if r:
                        return r
    return None


def values(v, cwd):
    """The values a word can hold, each as an absolute path when it names one."""
    return [x if x == SUB or not x.startswith(("~", "/", "$")) else (expand(x, cwd) or x) for x in forms(v)]


def note(words, cwd):
    """N9: remember NAME=value words (a command of assignments only, or export) and `ln -s <src> <dst>` links.
    R4-S3: `for NAME in WORDS` and `set -- WORDS` give NAME (or $1, $2, ...) every word, and `read NAME...` and a
    `for` with no word list make NAME unknown again."""
    w = words[1:] if words[0] in ("export", "declare", "local", "readonly", "typeset") else words
    if w and all(ASSIGN.match(x) for x in w):
        for x in w:
            n, v = x.split("=", 1)
            VARS[n] = values(v, cwd)
        return True
    if words[0] == "for" and len(words) >= 2 and re.fullmatch(r"[A-Za-z_]\w*", words[1]):
        if len(words) >= 3 and words[2] == "in":
            VARS[words[1]] = [x for v in words[3:] for x in values(v, cwd)][:256]
        else:
            VARS.pop(words[1], None)
        return True
    if words[:2] == ["set", "--"]:
        for j in range(1, 10):
            VARS.pop(str(j), None)
        for j, v in enumerate(words[2:11], 1):
            VARS[str(j)] = values(v, cwd)
        return True
    r = words[1:] if words[0] in ("while", "until", "if", "!") else words
    if r and r[0] == "read":
        for x in r[1:]:
            VARS.pop(x, None)
    if os.path.basename(words[0]) == "ln" and any(re.fullmatch(r"-[a-zA-Z]*s[a-zA-Z]*", x) or x == "--symbolic" for x in words[1:]):
        args = [x for x in words[1:] if not x.startswith("-")]
        if len(args) == 2:
            src, dst = one(args[0], cwd), one(args[1], cwd)
            if src and dst:
                LINKS[dst] = src
    return False


exec(os.environ["GUARD_PY_LIB"])  # strip_comments (ARC-021)


def scan(cmd, depth=0, cwd=None):
    cmd, inner = strip_subs(strip_comments(cmd).replace("\\\n", " "))
    for c in inner:
        r = scan(c, depth + 1, cwd)
        if r:
            return r
    try:
        # A new line is a separator token, not whitespace (r8 SECURITY N1), and comments are already gone.
        lex = shlex.shlex(cmd, posix=True, punctuation_chars="();<>|&\n")
        lex.whitespace = " \t\r"
        lex.commenters = ""
        lex.whitespace_split = True
        toks = list(lex)
    except ValueError:
        toks = re.findall(r"[;&|()\n]+|[^ \t\r;&|()\n]+", re.sub(r"[\"']", "", cmd))
    cur, stack, up = [], [], None
    for tk in toks + [";"]:
        if tk and set(tk) <= set(";&|()\n"):
            prev = None
            if cur:
                if cur[0] in ("cd", "pushd"):
                    cwd = new_cwd(cur, cwd)
                elif not note(cur, cwd):
                    r = check_simple(cur, depth, cwd, up)
                    if r:
                        return r
                prev = cur
            up = prev if tk.replace("\n", "") == "|" else None
            cur = []
            # A subshell's cd does not outlive the subshell.
            for ch in tk:
                if ch == "(":
                    stack.append(cwd)
                elif ch == ")" and stack:
                    cwd = stack.pop()
        else:
            cur.append(tk)
    return None


start = os.environ.get("RM_GUARD_CWD", "")
r = scan(os.environ.get("RM_GUARD_CMD", ""), 0, os.path.normpath(start) if start.startswith("/") else None)
if r:
    print(r)
PY
)
  case "$RM_REASON" in
    '!'*) deny "${RM_REASON#!}" ;;
    ?*) deny "recursive or forced rm of $RM_REASON — name the exact subdirectory to delete" ;;
  esac
fi

# S3: remote code piped into a shell. The wrappers (sudo env xargs command exec), a /bin prefix and the other
# shells count. python, perl, node and ruby count only when they read the script from stdin (no -c, -e, -m
# or file argument), since `curl ... | python3 -c '...'` parses data and is everyday use.
_PIPE_WRAP='((/[a-z/]*bin/)?(sudo|env|xargs|command|exec)([[:space:]]+(-[^[:space:]]+|[A-Za-z_]+=[^[:space:]]*))*[[:space:]]+)*'
_PIPE_PATH='(/[a-z/]*bin/)?'
_PIPE_SHELL='((ba|z|da|k|c|fi|a)?sh)([[:space:];&)]|$)'
_PIPE_INTERP='(python[0-9.]*|perl|node|ruby)([[:space:]]+-)?[[:space:]]*([;&|)]|$)'
echo "$CMD_NORM" | grep -qE "(curl|wget)[[:space:]][^;&]*\|[[:space:]]*${_PIPE_WRAP}${_PIPE_PATH}(${_PIPE_SHELL}|${_PIPE_INTERP})" && deny "Pipe-to-shell — remote code execution risk"
echo "$CMD_NORM" | grep -qE "(^|[;&|[:space:]])(source|\.|eval|(ba|z|da|k)?sh)[[:space:]]+<\([[:space:]]*(curl|wget)" && deny "Process-substitution shell exec — remote code execution risk"
echo "$CMD_NORM" | grep -qE "(^|[;&|[:space:]])(ba|z|da|k)?sh[[:space:]]+(-[a-zA-Z]+[[:space:]]+)*-[a-zA-Z]*c[[:space:]].*(\\\$\(|\`)[[:space:]]*(curl|wget)\b" && deny "sh -c over a downloaded script — remote code execution risk"
echo "$CMD_NORM" | grep -qE "(^|[;&|[:space:]])(eval|source|\.)[[:space:]].*(\\\$\(|\`)[[:space:]]*(curl|wget)\b" && deny "eval/source over a downloaded script — remote code execution risk"

# G8: the agent Chromium profile holds the logged-in sessions. Copying it to another host logged the hub and the laptop out (2026-11-05).
echo "$CMD_NORM" | grep -qE "\b(scp|rsync)\b[^;&|]*agent-chromium" && deny "copying the agent-chromium profile to or from another host — it holds the logged-in sessions and a copy logs the original out (linkedin-agent-browser, 2026-11-05)"
echo "$CMD_NORM" | grep -qE "agent-chromium[^;&]*\|[[:space:]]*(ssh|nc|ncat|socat|curl)\b" && deny "streaming the agent-chromium profile to another host — it holds the logged-in sessions"
echo "$CMD_NORM" | grep -qE "\bcp\b[^;&|]*agent-chromium[^;&|]*[[:space:]][A-Za-z0-9._-]+:" && deny "copying the agent-chromium profile to another host — it holds the logged-in sessions"

# I-C4 (FIXES-R6-AUDIT decision 3, 2026-12-13): no raw keystrokes into a seat. tmux `send-keys`, `send-prefix`,
# `paste-buffer` and `pipe-pane -I`, by any name tmux resolves (an alias such as `send` or `pasteb`, or a unique prefix
# such as `pa`), aimed at a claude-* session are denied, so a worker reports with `fleet send <sid>@<host>` or
# `fleet report`. The target is judged the way tmux resolves it: a literal claude-* session (an `=` prefix, a window or
# pane suffix, or a glob that can reach one) is denied. Any other local target, no target included, is asked of tmux
# itself with the same socket (display-message -p -t <target> '#{session_name}'), so a pane id such as %3 or the caller's
# own pane is caught. A target that cannot be resolved here (a shell variable, $<session id>, an xargs {}, a printf %s
# or any non-literal target behind ssh) is denied. A private server (`tmux -L <name>`, name not "default") holds no seat
# and is allowed: throwaway test Claudes run there.
# Round 8 (SECURITY S1): the command is parsed the way the rm guard parses it. A new line ends a command, shell keywords
# ({ ! do then ...) and wrappers are skipped, $(...) and backticks are code, and so are a shell's -c string, a here-string,
# eval, the remote command of ssh, what is piped into a shell, and the commands tmux itself runs (run-shell, if-shell,
# new-window and the other shell-command arguments, bind-key, set-hook, and a readable source-file). Quoted data (a
# commit message) is not code, and neither are the words of echo or printf unless they are piped into a shell.
# Round 14 (r8 SONNET-BLIND 3, AGU-027): an unquoted `echo tmux send-keys -t claude-a` used to be denied against that
# rule. Round 14 (r9-fix KEYS, SEC-013): a local script file that a shell, `.` or `source` runs, or that runs by its
# own path, is read (256 KB at most) and scanned as code; a script this same command writes and then runs is judged by
# the command's whole text. Interpreter code (-c, -e, a heredoc, a here-string or a script file) is searched for a
# tmux key verb aimed at a claude-* seat in any order (libtmux's send_keys too), and for the helper's name after quotes,
# + and whitespace are removed ("fleet-seat-"+"keys", AGU-032). A variable, substitution or glob in command position
# that may be tmux ($T, /usr/bin/tm*) is judged as tmux (EDGE-108). Code the guard cannot read stays the residual
# named in tools/fleet/docs/ARCHITECTURE.md ("Seat isolation residual").
# Round 8 (SECURITY S2, AGENTIC AG7-1): an agent never runs tools/fleet/bin/fleet-seat-keys either. A key typed into a
# seat arrives as Phi's own prompt, with his authority. Only the fleet's own tools call the helper, as their child
# process, which this hook never sees; the helper refuses any other caller inside Claude by itself as well (exit 8).
# The same parse finds `uninstall-fleet.sh` runs (I-M5) and prints the host they run on, for the hub check further down.
# Round 9 (vet r8 SONNET-BLIND finding 1): an agent never clears CLAUDECODE: `unset CLAUDECODE`, `env -u CLAUDECODE`
# (-uCLAUDECODE, --unset), a `CLAUDECODE=` assignment before a command or after env, `export -n` or `declare +x`, in any
# shell form above. The variable told fleet-seat-keys that its caller runs inside Claude. The helper now finds the
# Claude process among its ancestors instead, so this deny is a second belt. `env -i` empties the whole environment and
# stays allowed (hermetic test runs use it); the helper's ancestry walk covers it. Comments are dropped as the rm guard
# drops them (r8 SECURITY N1), so `cd /tmp # x<newline>tmux send-keys ...` is two commands.
# Round 10 (vet r9 AGENTIC AG9-1, SECURITY R9-S1, INCIDENTS I9-1): systemd-run, start-stop-daemon, at and a private tmux
# server start the helper outside the agent's process tree, and a path ending in a variable (~/.local/bin/$f) hid its
# name. An agent never needs the helper, so SEATNAME denies any command whose text names it: fleet-seat-keys, or the
# fragment seat-k or seat_k, in any case, after quotes and backslashes are removed. The raw command is read, heredoc
# bodies included, so the name is found behind any launcher, inside quotes, in an ssh argument, in a tmux command string
# and in a heredoc. The one exception is a command made only of plain reads (grep, cat, ls, head, sed -n <range>p,
# bash -n, git add/commit/diff/log/show/status, fleet send/report and the like, with no substitution, heredoc or file
# redirect): the parse prints SEATREAD for it. Without python3 there is no SEATREAD, so the deny stands. The parse also
# denies a command path whose last part is a variable or a substitution, looks behind systemd-run, start-stop-daemon,
# at, batch, daemonize, runuser and the other launchers, and scans the commands a private tmux server runs for the
# helper and CLAUDECODE edits. The helper refuses a transient unit and a bare ssh call by itself as well.
# Round 12 (vet r10 R10-S1, r11 SECURITY rows): a glob that matches the helper's name and keeps three or more letters of
# it past "fleet-" (fleet-s*t-k*s, fleet-se?t-k?ys) names it in any position, in quotes or inside a substitution; a
# base64 word that decodes to the name names it too. DETACHENV denies an emptied environment (env -i, env -, env
# --ignore-environment) together with a detach (setsid -f or --fork) in one simple command, in either order: that pair
# left the agent's process tree with CLAUDECODE cleared. The helper refuses a detached run by itself as well (round 12).
SEATNAME=""
# Round 18 (R17M-036): CLAUDE_CONFIG_DIR's sessions folder, by its real path, which CONSENT guards like ~/.claude/sessions.
CONSENT_DIR=""
if [ -n "${CLAUDE_CONFIG_DIR:-}" ]; then
  CONSENT_DIR=$( (realpath -m "$CLAUDE_CONFIG_DIR/sessions" 2>/dev/null || printf '%s' "$CLAUDE_CONFIG_DIR/sessions") | tr '[:upper:]' '[:lower:]')
fi
_seat_norm=$(printf '%s' "$CMD" | sed -E "s/[$]([\"'])/\\1/g" | tr -d "'\"\\\\" | tr '[:upper:]' '[:lower:]')
printf '%s' "$_seat_norm" | grep -qE 'seat[-_]k' && SEATNAME=1
SEATSCAN=""
if command -v python3 >/dev/null 2>&1 && { [ -n "$SEATNAME" ] || printf '%s' "$_seat_norm" | grep -qE 'tmux|uninstall-fleet|fleet|keys|claudecode|signin|passphrase|sessions|claude/|/\$|`|[*?[{]|systemd-run|start-stop|daemonize|runuser|batch|crontab|dbus-launch|busybox|base64|setsid|(^|[^a-z0-9_.-])at([^a-z0-9_.-]|$)|(^|[;&|([:space:]])(\.|source|bash|sh|zsh|dash|ksh|python[0-9.]*|perl|node|ruby)([[:space:]]|$)|(^|[;&|([:space:]])[.~]?/[^[:space:]]+|^[[:space:]]*[$]'; }; then
  SEATSCAN=$(GUARD_PY_LIB="$GUARD_PY_LIB" CONSENT_DIR="$CONSENT_DIR" SEATSCAN_CMD="$CMD_NORM" SEATSCAN_RAW="$CMD" SEATSCAN_CWD="$(jq -r '.cwd // empty' <<< "$INPUT")" python3 -I - <<'PY' 2>/dev/null
import fnmatch, os, re, shlex, subprocess

# Round 8 (SECURITY S1, S2, AGENTIC AG7-1, AG7-3, SONNET-BLIND m2). The parse follows the rm guard above: command
# substitutions are code, a new line ends a command like `;`, shell keywords ({ ! do then ...) and wrappers are skipped,
# and a `tmux` or `fleet-seat-keys` word is found at any position of a simple command, not only the first.
SEP = re.compile(r"^[;&|()\n]+$")
SHELLS = {"sh", "bash", "zsh", "dash", "ksh"}
KEYWORDS = {"{", "}", "!", "do", "done", "then", "else", "elif", "fi", "if", "while", "until", "coproc"}
WRAP_ARG = {"nice": {"-n"}, "timeout": {"-s", "-k"}, "sudo": {"-u", "-g", "-C", "-D", "-h", "-p", "-r", "-t", "-U"},
            "env": {"-u", "-C", "-S"}, "stdbuf": {"-i", "-o", "-e"}, "ionice": {"-c", "-n", "-p"},
            "xargs": {"-I", "-n", "-P", "-L", "-d", "-E", "-s", "-a"}, "watch": {"-n", "-d"}, "doas": {"-u"},
            "flock": {"-w", "-E"}, "chrt": set(), "taskset": set(), "pkexec": {"--user"}, "caffeinate": set()}
# Words after which every whitespace-holding argument is code: a shell's -c string, eval, su -c, watch, xargs, find -exec.
CODE_RUNNERS = SHELLS | {"eval", "su", "sudo", "doas", "watch", "xargs", "parallel", "flock", "find", "nohup", "setsid",
                         "timeout", "env", "exec", "command", "time", "nice", "ionice", "stdbuf", "script", "unbuffer"}
SSH_ARG = set("bcDEeFIiJLlmOopQRSWw")
SEAT_KEYS = re.compile(r"(^|/)fleet-seat-keys$")
INTERP = re.compile(r"^(python[0-9.]*|perl|node|ruby|php|osascript|tclsh|lua)$")
# Round 10 (r9 AG9-1, R9-S1, I9-1): launchers that start a command outside the caller's process tree, or as another
# process the helper's ancestry walk cannot tie to the agent. Every word after one is checked, its whitespace words are
# code, and the command it launches is scanned as a command of its own.
LAUNCHERS = {"systemd-run", "start-stop-daemon", "at", "batch", "daemonize", "runuser", "busybox", "dbus-launch",
             "crontab", "setpriv", "chpst", "unshare", "nsenter", "sg"}
LAUNCH_ARG = {"systemd-run": {"-p", "--property", "-u", "--unit", "-E", "--setenv", "--description", "--slice", "-M",
                              "--machine", "-H", "--host", "--uid", "--gid", "--nice", "--working-directory",
                              "--on-active", "--on-boot", "--on-startup", "--on-unit-active", "--on-unit-inactive",
                              "--on-calendar", "--timer-property", "--path-property", "--socket-property",
                              "--service-type", "--background", "--json"},
              "daemonize": {"-c", "-e", "-o", "-p", "-l", "-u", "-E"}, "runuser": {"-u", "-g", "-G", "-s", "--shell"},
              "dbus-launch": {"--config-file"}, "setpriv": set(), "chpst": {"-u", "-U", "-e", "-n", "-l", "-L"},
              "unshare": set(), "nsenter": {"-t", "--target"}, "sg": set()}
CODE_RUNNERS = CODE_RUNNERS | LAUNCHERS
RAW = os.environ.get("SEATSCAN_RAW", "")
# Code given to an interpreter (python3 -c, perl -e, node -e) is not parsed as shell. A tmux key verb aimed at a seat, or
# the helper's name, anywhere in that code is denied.
INTERP_KEYS = re.compile(r"\btmux\b.{0,80}?\b(send-keys|send-prefix|send|paste-buffer|pasteb|paste|pa|pipe-pane)\b.{0,160}?claude-", re.S)
# tmux 3.4 `list-commands`: name and alias. tmux resolves a word as an exact alias, an exact name, then a unique prefix of
# a name, so `pa` is paste-buffer and `i` is if-shell (AGENTIC AG7-3).
TMUX_CMDS = dict(l.split(" ") for l in """attach-session attach|bind-key bind|break-pane breakp|capture-pane capturep|choose-buffer -|choose-client -|choose-tree -|clear-history clearhist|clear-prompt-history clearphist|clock-mode -|command-prompt -|confirm-before confirm|copy-mode -|customize-mode -|delete-buffer deleteb|detach-client detach|display-menu menu|display-message display|display-popup popup|display-panes displayp|find-window findw|has-session has|if-shell if|join-pane joinp|kill-pane killp|kill-server -|kill-session -|kill-window killw|last-pane lastp|last-window last|link-window linkw|list-buffers lsb|list-clients lsc|list-commands lscm|list-keys lsk|list-panes lsp|list-sessions ls|list-windows lsw|load-buffer loadb|lock-client lockc|lock-server lock|lock-session locks|move-pane movep|move-window movew|new-session new|new-window neww|next-layout nextl|next-window next|paste-buffer pasteb|pipe-pane pipep|previous-layout prevl|previous-window prev|refresh-client refresh|rename-session rename|rename-window renamew|resize-pane resizep|resize-window resizew|respawn-pane respawnp|respawn-window respawnw|rotate-window rotatew|run-shell run|save-buffer saveb|select-layout selectl|select-pane selectp|select-window selectw|send-keys send|send-prefix -|server-access -|set-buffer setb|set-environment setenv|set-hook -|set-option set|set-window-option setw|show-buffer showb|show-environment showenv|show-hooks -|show-messages showmsgs|show-options show|show-prompt-history showphist|show-window-options showw|source-file source|split-window splitw|start-server start|suspend-client suspendc|swap-pane swapp|swap-window swapw|switch-client switchc|unbind-key unbind|unlink-window unlinkw|wait-for wait""".split("|"))
TMUX_ALIAS = {a: n for n, a in TMUX_CMDS.items() if a != "-"}
KEY_VERBS = {"send-keys": "cNtHKMRX", "paste-buffer": "bst", "send-prefix": "t", "pipe-pane": "t"}
# Round 10 (r8 SECURITY N4, still ALLOW in r9): a raw kill or respawn of a seat skips fleet-seat-keys' pane-pid binding the
# same way a raw key does. The letters are the options that take a value.
KILL_VERBS = {"kill-session": "t", "kill-pane": "t", "kill-window": "t", "respawn-pane": "cet", "respawn-window": "cet"}
# Arguments that are text, never run: a whitespace word there is data.
TMUX_DATA = {"display-message", "set-buffer", "set-environment", "rename-session", "rename-window", "show-options"}


# Round 14 (EDGE-108, AGU-032): interpreter code that drives tmux by a library or builds the helper's name from pieces.
SEND_WORD = re.compile(r"send[_-]?keys|send[_-]prefix|paste[_-]?buffer|pipe[_-]pane", re.I)


def interp_code_hits(code, what):
    """Findings for interpreter code: a tmux key verb and a claude-* seat anywhere in it (any order, libtmux included),
    and the helper's name once quotes, +, commas and whitespace are removed."""
    hits = []
    near = any(SEND_WORD.search(code, max(0, m.start() - 400), m.end() + 400) and
               "claude-" in code[max(0, m.start() - 400):m.end() + 400] for m in re.finditer(r"tmux", code, re.I))
    if INTERP_KEYS.search(code) or near:
        hits.append(("SENDKEYS", "a tmux key verb aimed at a claude-* seat inside %s" % what))
    if re.search(r"seat[-_]k", re.sub(r"[\"'+,\s]|\\", "", code), re.I):
        hits.append(("SEATKEYS", "fleet-seat-keys, its name built from pieces, inside %s" % what))
    return hits


WRITTEN = set()  # files this command writes (> f, >> f, tee f): a script it then runs cannot be read before it runs


def note_writes(c):
    for n, w in enumerate(c):
        m = re.match(r"^[0-9]*(?:>>?|>\||&>>?)(.*)$", w)
        if m:
            f = m.group(1) or (c[n + 1] if n + 1 < len(c) else "")
            if f and f != "/dev/null":
                WRITTEN.add(os.path.expanduser(expand(f)))
    if c and os.path.basename(c[0]) == "tee":
        WRITTEN.update(os.path.expanduser(expand(w)) for w in c[1:] if not w.startswith("-"))


def script_text(w):
    """The text of a local script file a command runs, else None: at most 256 KB, read the way bash finds it (relative
    to the payload cwd)."""
    w = os.path.expanduser(expand(w))
    if not os.path.isabs(w):
        w = os.path.join(os.environ.get("SEATSCAN_CWD") or os.getcwd(), w)
    return read_file(w)


def judge_script(w, host, depth, out, shell=True):
    """SEC-013: scan the script file w runs. A file this command writes first is judged by the whole command text."""
    if host != "local":
        return
    p = os.path.expanduser(expand(w))
    if p in WRITTEN or os.path.join(os.environ.get("SEATSCAN_CWD") or os.getcwd(), p) in WRITTEN:
        for kind, why in interp_code_hits(RAW, "a script this command writes and then runs"):
            out.append((kind, why))
        return
    body = script_text(w)
    if body is None:
        return
    # Only a raw key verb into a seat counts in a file: the fleet's own tools name the helper and call it as their child,
    # and the helper's gate judges that call by itself.
    sub = []
    if shell and depth < 5:
        scan(body, host, depth + 1, sub)
    elif not shell:
        sub = interp_code_hits(body, "the script %s" % w)
    out.extend(o for o in sub if o[0] == "SENDKEYS")


def maybe_tmux(w, first):
    """EDGE-108: the word is tmux, or may be: a glob that matches tmux, or (in command position) a word the guard cannot
    resolve because it holds a variable or a command substitution."""
    b = os.path.basename(expand(w))
    if b == "tmux":
        return True
    if re.search(r"[*?\[]", b) and fnmatch.fnmatchcase("tmux", b):
        return True
    return first and re.search(r"\$|__SUB__", b) is not None


def tmux_name(w):
    if w in TMUX_ALIAS:
        return TMUX_ALIAS[w]
    if w in TMUX_CMDS:
        return w
    hits = [n for n in TMUX_CMDS if w and n.startswith(w)]
    return hits[0] if len(hits) == 1 else None


def strip_subs(cmd):
    """$(...) and backtick spans outside single quotes are code: return the command with each replaced by a word, and the
    inner commands (the rm guard's strip_subs, without the ANSI-C decoding)."""
    out, inner, i, q = [], [], 0, None
    while i < len(cmd):
        c = cmd[i]
        if q == "'":
            out.append(c)
            q = None if c == "'" else q
            i += 1
        elif c == "\\" and i + 1 < len(cmd):
            out.append(cmd[i:i + 2])
            i += 2
        elif c == "'" and q is None:
            q = "'"
            out.append(c)
            i += 1
        elif c == '"':
            q = None if q == '"' else '"'
            out.append(c)
            i += 1
        elif cmd.startswith("$(", i) and not cmd.startswith("$((", i):
            depth, j = 1, i + 2
            while j < len(cmd) and depth:
                depth += {"(": 1, ")": -1}.get(cmd[j], 0)
                j += 1
            inner.append(cmd[i + 2:j - 1])
            out.append("__SUB__")
            i = j
        elif c == "`":
            j = cmd.find("`", i + 1)
            j = len(cmd) if j < 0 else j
            inner.append(cmd[i + 1:j])
            out.append("__SUB__")
            i = j + 1
        else:
            out.append(c)
            i += 1
    return "".join(out), inner


def words(cmd):
    """Shell words. A new line separates commands as `;` does (S1: shlex's default whitespace swallowed it, so
    `cd /tmp<newline>tmux send-keys ...` was one command whose first word was cd). A backslash-newline joins lines.
    Round 9: comments are dropped first (strip_comments), and the fallback keeps the new lines as separators too."""
    cmd = strip_comments(cmd).replace("\\\n", " ")
    try:
        lx = shlex.shlex(cmd, posix=True, punctuation_chars=";&|()\n")
        lx.whitespace = " \t\r"
        lx.commenters = ""
        lx.whitespace_split = True
        return list(lx)
    except ValueError:
        return re.findall(r"[;&|()\n]+|[^ \t\r;&|()\n]+", cmd)


exec(os.environ["GUARD_PY_LIB"])  # strip_comments, the rm guard's own copy (ARC-021)


SHVARS = {}  # NAME -> value, from assignment-only commands earlier in this command (S=fleet-seat-keys; $S ...)


def expand(w):
    """Round 10 (r9 INCIDENTS K8 row): the word with each variable set earlier in this command put in, anywhere in it
    ($a, ${a}), so `a=fleet-seat; ~/.local/bin/${a}-keys` reads as the helper's path."""
    return re.sub(r"\$\{?([A-Za-z_][A-Za-z0-9_]*)\}?", lambda m: SHVARS.get(m.group(1), m.group(0)), w)


def braces(w):
    """Round 10 (r9 SECURITY rows): the words a brace expansion gives, fleet-{seat,x}-keys -> fleet-seat-keys fleet-x-keys
    (one level at a time, at most 64 words)."""
    out, todo = [], [w]
    while todo and len(out) < 64:
        x = todo.pop()
        m = re.search(r"\{([^{}]*,[^{}]*)\}", x)
        if not m:
            out.append(x)
            continue
        todo += [x[:m.start()] + alt + x[m.end():] for alt in m.group(1).split(",")]
    return out or [w]


def names_helper(w):
    """Round 10: the word is, or may expand to, the helper's name: after the variables set earlier are put in and braces
    expanded, it holds fleet-seat-keys, seat-k or seat_k, or it is a glob whose last part matches fleet-seat-keys and
    keeps a piece of it (seat or keys) as literal text (fleet-*keys, fleet-sea[t]-keys; not a bare *)."""
    for x in braces(expand(w)):
        b = x.rsplit("/", 1)[-1]
        if SEAT_KEYS.search(x) or re.search(r"seat[-_]k", x, re.I):
            return True
        if re.search(r"[*?\[]", b) and fnmatch.fnmatchcase("fleet-seat-keys", b) and \
                re.search(r"seat|keys", re.sub(r"\[[^]]*\]|[*?]", "", b)):
            return True
    return False


def seat_keys_word(w):
    """Round 9 (r8 SONNET-BLIND 1): the word runs fleet-seat-keys: by name or path, through a variable set earlier in the
    command ($S, ${S}), or as a glob that matches the name (fleet-seat-k?ys, .../fleet-seat-ke*). Round 10: a variable
    anywhere in the word is put in, and the fragments seat-k and seat_k count as the name."""
    if names_helper(w):
        return True
    w = expand(w)
    b = os.path.basename(w)
    return bool(re.search(r"[*?\[]", b)) and fnmatch.fnmatchcase("fleet-seat-keys", b)


def var_path(w):
    """Round 10 (r9 AG9-1 evidence 3): a command path whose last part holds a variable or a command substitution the
    guard cannot resolve (~/.local/bin/$f, $HOME/bin/${x}, /usr/bin/$(...)). The guard cannot tell it is not the helper."""
    w = expand(w)
    if re.search(r"\s", w):
        return False  # DEPLOY-001: a code string (bash -c '...') is not a command path
    return "/" in w and re.search(r"(\$|__SUB__)", w.rsplit("/", 1)[1]) is not None


def launched(b, c):
    """Round 10: the command line a launcher starts, its own options skipped: systemd-run [opts] CMD..., daemonize [opts]
    CMD..., runuser -u U -- CMD..., start-stop-daemon --exec CMD -- ARGS. at and batch read theirs from stdin."""
    if b == "start-stop-daemon":
        exe = next((c[n + 1] for n, w in enumerate(c[:-1]) if w in ("-x", "--exec", "-a", "--startas")), None)
        exe = exe or next((w.split("=", 1)[1] for w in c if w.startswith(("--exec=", "--startas="))), None)
        return ([exe] + (c[c.index("--") + 1:] if "--" in c else [])) if exe else []
    if b in ("at", "batch", "crontab"):
        return []
    if b == "busybox":
        return c[1:]
    takes, i = LAUNCH_ARG.get(b, set()), 1
    while i < len(c) and c[i].startswith("-"):
        if c[i] == "--":
            i += 1
            break
        i += 2 if c[i] in takes else 1
    if b == "runuser" and i < len(c) and not any(w in ("-u", "--user") for w in c[1:i]):
        i += 1  # runuser USER [args]: the user name, then su-style options and -c
    return c[i:]


READERS = {"grep", "egrep", "fgrep", "cat", "head", "tail", "wc", "ls", "stat", "file", "sha256sum", "sha1sum", "md5sum",
           "cmp", "diff", "nl", "cut", "tr", "uniq", "basename", "dirname", "realpath", "readlink", "echo", "printf",
           "test", "[", "true", "which", "type"}
GIT_READS = {"add", "diff", "log", "show", "status", "blame", "grep", "ls-files", "ls-tree", "commit", "rm", "mv",
             "cat-file", "rev-parse"}


def pure_read(c):
    """Round 10: the simple command only reads, so naming the helper in it runs nothing: a reader from READERS, `command
    -v`, `sed -n <range>p`, `bash -n FILE`, git add/commit/diff/log/show and the other GIT_READS (no -c, no pager or
    external diff), or `fleet send`/`fleet report` (text to a session's inbox, which the fleet tool itself guards)."""
    while c and c[0] in KEYWORDS - {"coproc"}:
        c = c[1:]
    if not c or re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", c[0]):
        return False
    for n, w in enumerate(c):
        m = re.match(r"^[0-9]*(?:>>?|>\||&>>?)(.*)$", w)
        if m and (m.group(1) or (c[n + 1] if n + 1 < len(c) else "")) != "/dev/null":
            return False
    b = os.path.basename(c[0])
    if b in READERS:
        return True
    if b == "command":
        return len(c) >= 2 and c[1] in ("-v", "-V")
    if b == "sed":
        opts, args = [w for w in c[1:] if w.startswith("-")], [w for w in c[1:] if not w.startswith("-")]
        return set(opts) <= {"-n", "-E", "-r", "--quiet"} and "-n" in opts and bool(args) and \
            re.fullmatch(r"([0-9]+|\$)(,([0-9]+|\$))?p", args[0]) is not None
    if b in ("bash", "sh"):
        return len(c) == 3 and c[1] == "-n" and not c[2].startswith("-")
    if b == "git":
        i = 1
        while i < len(c) and c[i] in ("-C", "--no-pager", "-P"):
            i += 2 if c[i] == "-C" else 1
        return i < len(c) and c[i] in GIT_READS and not any(
            w.startswith(("--open-files-in-pager", "-O", "--ext-diff", "--exec", "--upload-pack", "--receive-pack"))
            for w in c[i + 1:])
    if b == "fleet":
        return len(c) >= 2 and c[1] in ("send", "report")
    return False


# Round 18 (R17M-036): the session files are matched by a glob that can name the folder (~/.claude/sess*, ~/.claude/*/),
# by CLAUDE_CONFIG_DIR's sessions folder (inbox_poster reads $CLAUDE_CONFIG_DIR/sessions) and by that folder's real path
# (CONSENT_DIR, which the bash gate sets).
CONSENT_RE = r"signin[-_]links?|confirm[-_]passphrase|\.claude/+(sessions/|(s|se|ses|sess|sessi|sessio|session)[*?\[]|[*?\[][^/\s]*/)|\$\{?claude_config_dir\}?/+sessions"
if os.environ.get("CONSENT_DIR"):
    CONSENT_RE += "|" + re.escape(os.environ["CONSENT_DIR"])


def from_phi(raw):
    """Round 17 (CORE.md gate note 1): a `fleet send` whose --from names a phi@ sender, in any simple command. fleet send
    refuses it for an agent caller too (agent_caller, R16V-004); this is the second belt."""
    try:
        chunks = list(simple(words(raw)))
    except Exception:
        return None
    for c, _ in chunks:
        ws = [expand(w) for w in c]
        for i, w in enumerate(ws[:-1]):
            if os.path.basename(w) == "fleet" and ws[i + 1] == "send":
                rest = ws[i + 2:]
                for j, x in enumerate(rest):
                    if (x == "--from" and j + 1 < len(rest) and rest[j + 1].lower().startswith("phi@")) or \
                            x.lower().startswith("--from=phi@"):
                        return " ".join(ws)
    return None


def pure_reads(raw):
    """Round 10: every simple command of the raw command is a pure_read, and it holds no heredoc, no $(...), backtick or
    process substitution (the name could be code there)."""
    if re.search(r"<<|\$\(|`|<\(|>\(", raw):
        return False
    raw = re.sub(r"[0-9]*>&[0-9-]|[0-9]*<&[0-9-]", " ", raw)
    chunks = list(simple(words(raw)))
    return bool(chunks) and all(pure_read(c) for c, _ in chunks)


CC = "CLAUDECODE"
EXPORTERS = {"export", "declare", "typeset", "local", "readonly"}


def clears_cc(c):
    """Round 9 (r8 SONNET-BLIND 1): True when the simple command c clears or sets CLAUDECODE: an assignment before the
    command, unset, env -u / --unset / an env assignment (behind any wrapper), export -n, declare +x, or an exporter's
    CLAUDECODE= word."""
    c = [expand(w) for w in c]  # Round 10 (r9 R9-S3): v=CLAUDECODE; unset $v
    i = 0
    while i < len(c):
        w = c[i]
        m = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)=", w)
        if w in KEYWORDS or m:
            if m and m.group(1) == CC:
                return True
            i += 1
            continue
        b = os.path.basename(w)
        if b == "env":
            i += 1
            while i < len(c) and (c[i].startswith("-") or re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", c[i])):
                x = c[i]
                if x in ("-u", "--unset") and i + 1 < len(c):
                    if c[i + 1] == CC:
                        return True
                    i += 2
                    continue
                if x in ("-u" + CC, "--unset=" + CC) or x.startswith(CC + "="):
                    return True
                i += 2 if x in ("-C", "--chdir") else 1
            continue
        if b in WRAP_ARG or b in ("command", "exec", "nohup", "builtin", "setsid", "time"):
            i += 1
            while i < len(c) and c[i].startswith("-"):
                i += 2 if c[i] in WRAP_ARG.get(b, set()) else 1
            if b == "timeout" and i < len(c) and re.match(r"^[0-9.]+[smhd]?$", c[i]):
                i += 1
            if b == "flock" and i < len(c):
                i += 1
            continue
        args = c[i + 1:]
        if b == "unset":
            return CC in args
        if b in EXPORTERS:
            if any(x.startswith(CC + "=") for x in args):
                return True
            return CC in args and any((o.startswith("-") and "n" in o[1:]) or (o.startswith("+") and "x" in o[1:]) for o in args)
        return False
    return False


def simple(ws):
    """Shell simple commands, split at ;, &&, |, (, ) and new lines. A tmux `\\;` separator also splits here; tmux_run
    rejoins it."""
    cur = []
    for w in ws:
        if SEP.match(w):
            if cur:
                yield cur, w
            cur = []
        else:
            cur.append(w)
    if cur:
        yield cur, ""


def strip_wrappers(c, env):
    i = 0
    while i < len(c):
        w = c[i]
        if re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", w):
            k, v = w.split("=", 1)
            env[k] = v
            i += 1
            continue
        if w in KEYWORDS:
            i += 1
            continue
        b = os.path.basename(w)
        if b in WRAP_ARG or b in ("command", "exec", "nohup", "builtin", "setsid", "time"):
            i += 1
            while i < len(c) and c[i].startswith("-"):
                i += 2 if c[i] in WRAP_ARG.get(b, set()) else 1
            if b == "timeout" and i < len(c) and re.match(r"^[0-9.]+[smhd]?$", c[i]):
                i += 1
            if b == "flock" and i < len(c):
                i += 1  # the lock file
            continue
        break
    return c[i:]


def read_file(path):
    """The text of a local tmux config file that `tmux source-file` would run, or None."""
    try:
        p = os.path.expanduser(path)
        if os.path.isfile(p) and os.path.getsize(p) <= 262144:
            with open(p, encoding="utf-8", errors="replace") as f:
                return f.read()
    except OSError:
        pass
    return None


def scan(cmd, host, depth, out):
    if depth > 5:
        return
    cmd, inner = strip_subs(cmd)
    for c in inner:
        scan(c, host, depth + 1, out)
    chunks = list(simple(words(cmd)))
    k, up = 0, None
    while k < len(chunks):
        c, sep = chunks[k]
        piped_in = up
        up = c if sep == "|" else None
        if all(re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", w) for w in c):
            for w in c:
                SHVARS[w.split("=", 1)[0]] = w.split("=", 1)[1]
        sw = next((w for w in c if names_helper(w)), None)
        if sw:
            out.append(("SEATWORD", "%s%s" % (sw, "" if host == "local" else " on " + host)))
        if clears_cc(c):
            out.append(("CLAUDEENV", " ".join(c)[:120] + ("" if host == "local" else " on " + host)))
        env = {}
        raw = c
        note_writes(c)
        c = strip_wrappers(c, env)
        if not c:
            k += 1
            continue
        b = os.path.basename(c[0])
        if b in ("echo", "printf"):
            # AGU-027: echo and printf print their words and run none. Piped into a shell, the shell's chunk scans them.
            k += 1
            continue
        # S2, AG7-1: an agent never runs fleet-seat-keys: as the command (behind env, sudo, nice, timeout, xargs, a
        # keyword or a path), as the script a shell runs, or as what find -exec or parallel runs. Reading, grepping or
        # editing the file is not running it.
        runs = [c[0]] + [c[n + 1] for n, w in enumerate(c[:-1]) if w in ("-exec", "-execdir", "-ok", "parallel") or
                         (os.path.basename(w) in SHELLS | {"xargs", "sudo", "env", "nice", "timeout", "nohup", "setsid", "exec", "command"} and n == 0)]
        if b in SHELLS and not any(re.match(r"^-[a-zA-Z]*[nc][a-zA-Z]*$", w) for w in c[1:] if w.startswith("-") and not w.startswith("--")):
            # DEPLOY-001: after -c the next word is code, not a script path, so `bash -c '. f; echo "${V:-x}"'` is no path.
            runs += [w for w in c[1:] if not w.startswith("-")][:1]
        if INTERP.match(b) and not any(re.match(r"^-[a-zA-Z]*[cem]$", w) for w in c[1:]):
            runs += [w for w in c[1:] if not w.startswith("-")][:1]  # python3 <helper>: a script an interpreter runs
        hit = next((w for w in runs if seat_keys_word(w)), None)
        if hit:
            out.append(("SEATKEYS", "%s%s" % (hit, "" if host == "local" else " on " + host)))
        vp = next((w for w in runs if var_path(w)), None)
        if vp and not hit:
            out.append(("SEATKEYS", "%s, a command path whose last part is a variable or a substitution this guard cannot "
                        "resolve%s" % (vp, "" if host == "local" else ", on " + host)))
        if b in LAUNCHERS:
            # Round 10 (r9 AG9-1, R9-S1, I9-1): systemd-run, start-stop-daemon, at, daemonize, runuser and the rest start
            # their command outside this process tree. Any word after one that is, or may be, the helper is a run.
            lw = next((w for w in c[1:] if seat_keys_word(w) or var_path(w)), None)
            if lw:
                out.append(("SEATKEYS", "%s started by %s%s" % (lw, b, "" if host == "local" else " on " + host)))
            for n, w in enumerate(c[1:], 1):
                if w.startswith("<<<"):
                    scan(w[3:] or (c[n + 1] if n + 1 < len(c) else ""), host, depth + 1, out)
                elif re.search(r"\s", w):
                    scan(w, host, depth + 1, out)
            if b in ("at", "batch", "crontab") and piped_in:
                scan(" ".join(piped_in[1:]), host, depth + 1, out)
                for w in piped_in[1:]:
                    if re.search(r"\s", w):
                        scan(w, host, depth + 1, out)
            rest = launched(b, c)
            if rest:
                scan(" ".join(shlex.quote(w) for w in rest), host, depth + 1, out)
        if INTERP.match(b) and any(w.startswith("<<") for w in c[1:]):
            # Round 10 (r8 SECURITY N2): the heredoc body an interpreter runs is code (the guard reads the raw command).
            out.extend(interp_code_hits(RAW, "a %s heredoc" % b))
        if INTERP.match(b) and any(re.match(r"^-[a-zA-Z]*[ce]$", w) for w in c[1:]):
            out.extend(interp_code_hits(" ".join(c[1:]), "%s code" % b))
        elif INTERP.match(b):
            # SEC-013: python3 FILE runs the file. Its text is interpreter code.
            f = next((w for w in c[1:] if not w.startswith("-") and not w.startswith("<")), None)
            if f:
                judge_script(f, host, depth, out, shell=False)
        if b in (".", "source") and len(c) > 1:
            judge_script(c[1], host, depth, out)
        elif "/" in c[0] and b not in SHELLS and not INTERP.match(b) and not maybe_tmux(c[0], True):
            # SEC-013: a script run by its own path (./x.sh, /tmp/x). A binary is not text the parse can use.
            body = script_text(c[0])
            if body is not None and body.startswith("#!"):
                judge_script(c[0], host, depth, out, shell=re.match(r"#!\S*(/|env\s+)(ba|z|da|k)?sh\b", body) is not None)
        if b in SHELLS:
            ran = False
            for j, w in enumerate(c[1:], 1):
                if re.match(r"^-[a-zA-Z]*c[a-zA-Z]*$", w) and j + 1 < len(c):
                    scan(c[j + 1], host, depth + 1, out)
                    ran = True
                    break
                if w.startswith("<<<"):
                    scan(w[3:] or (c[j + 1] if j + 1 < len(c) else ""), host, depth + 1, out)
                    ran = True
                    break
                if w == "<" or not w.startswith("-"):
                    if re.search(r"(^|/)uninstall-fleet(\.sh)?$", w):
                        out.append(("UNINSTALL", env.get("FLEET_HOST") if host == "local" and env.get("FLEET_HOST") else host, c[j + 1:]))
                    # SEC-013: a script file. Its text is read and scanned as code (the rm guard reads none).
                    judge_script(c[j + 1] if w == "<" and j + 1 < len(c) else w, host, depth, out)
                    ran = True
                    break
            if not ran and piped_in:
                # S1: `echo "tmux send-keys ..." | bash` runs what the upstream command prints. Its words are the code.
                scan(" ".join(piped_in[1:]), host, depth + 1, out)
                for w in piped_in[1:]:
                    if re.search(r"\s", w):
                        scan(w, host, depth + 1, out)
        elif b == "eval":
            scan(" ".join(c[1:]), host, depth + 1, out)
        elif b in ("ssh", "autossh"):
            j = 1
            while j < len(c) and c[j].startswith("-"):
                j += 2 if c[j][-1] in SSH_ARG and len(c[j]) == 2 else 1
            if j < len(c):
                remote = c[j].split("@")[-1]
                if len(c) > j + 1:
                    scan(" ".join(c[j + 1:]), remote, depth + 1, out)
        elif re.search(r"^uninstall-fleet(\.sh)?$", b):
            out.append(("UNINSTALL", env.get("FLEET_HOST") if host == "local" and env.get("FLEET_HOST") else host, c[1:]))
        else:
            t = next((n for n, w in enumerate(c) if maybe_tmux(w, n == 0)), None)
            if t is not None:
                # A tmux `\;` arrives as a `;` word, so the chunks after it belong to the same tmux run until && or |.
                # Each later chunk is still scanned on its own as well, so `tmux ls; ssh hub tmux send-keys ...` is caught.
                argv, m = list(c[t:]), k
                while sep == ";" and m + 1 < len(chunks) and os.path.basename(chunks[m + 1][0][0]) != "tmux":
                    m += 1
                    argv += [";"] + chunks[m][0]
                    sep = chunks[m][1]
                tmux_run(argv, host, depth, out)
            elif b in CODE_RUNNERS or any(os.path.basename(w) in CODE_RUNNERS for w in c[1:]):
                # Code handed to a runner later in the command (find -exec sh -c '...', xargs sh -c '...', su -c '...').
                for w in c[1:]:
                    if re.search(r"\s", w):
                        scan(w, host, depth + 1, out)
        k += 1


def drop_redirs(argv):
    """Round 10 (r8 SECURITY N6): `tmux 2>/dev/null send-keys ...`: a redirection is not a tmux word."""
    out, skip = [], False
    for w in argv:
        if skip:
            skip = False
            continue
        m = re.match(r"^[0-9]*(?:[<>]{1,2}|&>>?|>\|)(&?)(.*)$", w)
        if m and w != ";":
            skip = not m.group(2)
            continue
        out.append(w)
    return out


def tmux_run(argv, host, depth, out):
    argv = drop_redirs(argv)
    sock, j = [], 1
    while j < len(argv) and argv[j].startswith("-") and argv[j] != ";":
        w = argv[j]
        if w in ("-L", "-S", "-f", "-c", "-T") and j + 1 < len(argv):
            if w == "-S" or (w == "-L" and not (sock and sock[0] == "-S")):
                sock = [w, argv[j + 1]]  # tmux ignores -L when -S is given (r8 SECURITY N6)
            j += 2
        elif re.match(r"^-[LS].", w):
            if w[1] == "S" or not (sock and sock[0] == "-S"):
                sock = [w[:2], w[2:]]
            j += 1
        else:
            j += 1
    if sock and sock[0] == "-L" and sock[1] != "default":
        # A private server holds no seat, so its key verbs stay allowed. Round 10 (r9 R9-S1 item 2): the shell commands
        # it runs (new-session, run-shell, ...) are still scanned for the helper and for CLAUDECODE edits.
        sub = []
        tmux_cmds(argv[j:], sock, host, depth, sub)
        out.extend(o for o in sub if o[0] != "SENDKEYS")
        return
    tmux_cmds(argv[j:], sock, host, depth, out)


def tmux_cmds(ws, sock, host, depth, out):
    """Judge a tmux command list (commands split by `;`), as the tmux command line or a tmux command string runs it."""
    if depth > 5:
        return
    cmd = []
    for w in list(ws) + [";"]:
        if w != ";":
            cmd.append(w)
            continue
        w0 = expand(cmd[0]) if cmd else ""
        name = tmux_name(w0) if cmd else None
        args = cmd[1:]
        if cmd and name is None and re.search(r"\$|__SUB__", w0):
            # Round 10 (r9 AGENTIC carried residual): `S=send-keys; tmux $S -t claude-x ...`, a verb this guard cannot
            # resolve, aimed at a seat.
            t = next((a[2:] or (args[n + 1] if n + 1 < len(args) else "") for n, a in enumerate(args) if a.startswith("-t")), None)
            if t is not None and is_seat_name(t):
                out.append(("SENDKEYS", "tmux %s, a command this guard cannot resolve, into seat %s" % (cmd[0], t)))
        if name in KILL_VERBS:
            judge(name, target_of(args, KILL_VERBS[name]), sock, host, out)
        if name in KEY_VERBS:
            if name != "pipe-pane" or any(re.match(r"^-[a-zA-Z]*I", a) for a in args if a.startswith("-")):
                judge(name + (" -I" if name == "pipe-pane" else ""), target_of(args, KEY_VERBS[name]), sock, host, out)
        if name == "source-file":
            files = [a for a in args if not a.startswith("-")]
            for f in files:
                body = read_file(f) if host == "local" else None
                if body is None:
                    out.append(("SENDKEYS", "source-file %s, which this guard cannot read" % f))
                else:
                    for line in body.splitlines():
                        tmux_cmds(words(line.split("#", 1)[0] if line.lstrip().startswith("#") else line), sock, host, depth + 1, out)
        if name and name not in TMUX_DATA:
            # run-shell, if-shell, new-window, split-window, respawn-pane, display-popup and pipe-pane run a shell
            # command, and if-shell, run-shell -C, bind-key, set-hook and confirm-before hold tmux commands
            # (AG7-3, m2). A whitespace word is scanned as both: shell code and a tmux command string.
            for n, a in enumerate(args):
                if re.search(r"\s", a):
                    scan(a, host, depth + 1, out)
                    tmux_cmds(words(a), sock, host, depth + 1, out)
                elif not a.startswith("-") and tmux_name(a) in KEY_VERBS and name in ("bind-key", "set-hook", "confirm-before", "if-shell", "run-shell"):
                    tmux_cmds(args[n:], sock, host, depth + 1, out)
                    break
            tail = [a for a in args if not a.startswith("-")]
            if name in ("run-shell", "new-window", "new-session", "split-window", "respawn-pane", "respawn-window",
                        "display-popup", "pipe-pane") and len(tail) > 1:
                scan(" ".join(shlex.quote(a) if re.search(r"\s", a) else a for a in tail), host, depth + 1, out)
        cmd = []


def target_of(args, takes):
    t, i = None, 0
    while i < len(args):
        w = args[i]
        if w == "--" or not w.startswith("-") or w == "-":
            break
        for n, ch in enumerate(w[1:], 1):
            if ch in takes:
                val = w[n + 1:] or (args[i + 1] if i + 1 < len(args) else "")
                if not w[n + 1:]:
                    i += 1
                if ch == "t":
                    t = val
                break
        i += 1
    return t


def is_seat_name(s):
    s = s.lstrip("=")
    sess = s.split(":", 1)[0]
    if sess.startswith("claude-") or (sess and "claude-".startswith(sess)):
        return True  # tmux also takes a unique prefix of a session name, so "claude" or "cl" can reach a seat
    return bool(re.search(r"[*?\[]", sess)) and re.match(r"^[c*?\[]", sess) is not None


def judge(name, t, sock, host, out):
    if t is not None and is_seat_name(t):
        out.append(("SENDKEYS", "%s into seat %s" % (name, t)))
        return
    if t is not None and (re.search(r"[$`]|\{\}|__SUB__", t) or re.search(r"%[a-z]", t)):
        out.append(("SENDKEYS", "%s into a target this guard cannot resolve (%s)" % (name, t)))
        return
    if host != "local":
        if t is None or not re.match(r"^=?[A-Za-z0-9._-]+(:[A-Za-z0-9._-]*(\.[0-9]+)?)?$", t):
            out.append(("SENDKEYS", "%s on %s into a target this guard cannot resolve there (%s)" % (name, host, t or "the current pane")))
        return
    q = ["tmux"] + sock + ["display-message", "-p"] + (["-t", t] if t is not None else []) + ["#{session_name}"]
    try:
        r = subprocess.run(q, capture_output=True, text=True, timeout=3)
    except (OSError, subprocess.TimeoutExpired):
        return
    s = r.stdout.strip() if r.returncode == 0 else ""
    if s.startswith("claude-"):
        out.append(("SENDKEYS", "%s into %s, which is seat %s" % (name, t or "the current pane", s)))


def glob_names_helper(raw):
    """Round 12 (R10-S1): a glob word anywhere in the raw command (quotes and backslashes removed) whose last part matches
    fleet-seat-keys and keeps three or more literal letters past "fleet-", so fleet-s*t-k*s and fleet-se?t-k?ys count and
    fleet-*, fleet-s* and *.log do not. Also a base64 word (12+ characters) that decodes to text naming the helper."""
    flat = re.sub(r"['\"\\]", "", raw)
    for w in re.findall(r"[^\s;&|()<>=`$]*[*?\[][^\s;&|()<>`$]*", flat):
        b = w.rsplit("/", 1)[-1]
        if not fnmatch.fnmatchcase("fleet-seat-keys", b):
            continue
        lit = re.sub(r"\[[^]]*\]|[*?]", "", b)
        if len(lit[6:] if lit.startswith("fleet-") else lit) >= 3:
            return w
    import base64
    import binascii
    for w in re.findall(r"[A-Za-z0-9+/]{12,}={0,2}", flat):
        try:
            t = base64.b64decode(w + "=" * (-len(w) % 4)).decode("utf-8", "replace")
        except (binascii.Error, ValueError):
            continue
        if re.search(r"seat[-_]k", t, re.I):
            return "base64 %s" % w
    return None


def detach_env(raw):
    """Round 12 (R10-S1): one simple command that empties the environment (env -i, env -, env --ignore-environment) and
    detaches (setsid -f or --fork), in either order. Returns the command text, else None."""
    for seg in re.split(r"[;&|\n]+", strip_comments(raw)):
        ws = [x.strip("'\"") for x in seg.split()]
        empty = fork = False
        for i, w in enumerate(ws):
            b = w.rsplit("/", 1)[-1]
            if b == "env":
                for o in ws[i + 1:]:
                    if o in ("-i", "-", "--ignore-environment") or re.fullmatch(r"-[a-hj-z0]*i[a-z0]*", o):
                        empty = True
                    if not o.startswith("-") or o == "-":
                        if o != "-":
                            break
            if b == "setsid":
                for o in ws[i + 1:]:
                    if not o.startswith("-"):
                        break
                    if o in ("-f", "--fork") or re.fullmatch(r"-[cw]*f[cw]*", o):
                        fork = True
        if empty and fork:
            return seg.strip()
    return None


out = []
scan(os.environ.get("SEATSCAN_CMD", ""), "local", 0, out)
_g = glob_names_helper(RAW)
if _g:
    out.append(("SEATWORD", "a glob or encoded word that names the helper (%s)" % _g))
_d = detach_env(RAW)
if _d:
    out.append(("DETACHENV", _d))
if (any(o[0] == "SEATWORD" for o in out) or re.search(r"seat[-_]k", re.sub(r"['\"\\\\]", "", RAW), re.I)) and pure_reads(RAW):
    print("SEATREAD\t1")
# Round 17 (CORE.md gate note 1, GUARD.md residual): CONSENT names the sign-in link mint, the confirm passphrase tool
# and Claude Code's session files, which fleet close trusts for the closer's sid (fleet_lib.closer_sid). A plain read of
# them stays allowed. FROMPHI is a `fleet send` that names a phi@ sender.
if re.search(CONSENT_RE, re.sub(r"['\"\\\\]", "", RAW), re.I) and pure_reads(RAW):
    print("CONSENTREAD\t1")
# Round 18 gates (R17M-018, r17/SECURITY.md finding 8): MONCODE is a simple command that names the installed monitor's
# code (~/.fleet/monitor, $FLEET_DIR/monitor) and is no plain read, or a kill, pkill, killall or systemctl kill in a
# command that names the monitor's process (fleet/monitor, fleet-monitor, the installed path). Here-document data is
# out of the text already (strip_heredocs), and a sandbox copy under another folder ($S/home/.fleet/monitor) is not it.
_MH = re.escape(os.path.realpath(os.environ.get("HOME", "/nonexistent")).lower())
MON_PATH = r"(?:^|[\s=:(<>|;&,])(?:~|\$home|\$\{home\}|" + _MH + r")/+\.fleet/+monitor(?![\w.-])|\$\{?fleet_dir\}?/+monitor(?![\w.-])"
MON_PROC = r"(?:^|[\s=:(<>|;&,])(?:(?:~|\$home|\$\{home\}|" + _MH + r")/+)?\.?fleet[/_-]monitor(?![\w-])"


def mon_code(cmd):
    t = re.sub(r"['\"\\\\]", "", cmd).lower()
    if not re.search(MON_PATH + "|" + MON_PROC, t):
        return ""
    cmd = re.sub(r"[0-9]*>&[0-9-]|[0-9]*<&[0-9-]", " ", cmd)  # 2>&1 writes no file (pure_reads does the same)
    for c, _ in simple(words(cmd)):
        ct = re.sub(r"['\"\\\\]", "", " ".join(c)).lower()
        if re.search(MON_PATH, ct) and not pure_read(c):
            return ct
        k = [w for w in c if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", w)]
        while k and os.path.basename(k[0]) in ("sudo", "env", "timeout", "nohup", "command", "exec", "nice", "setsid"):
            k = k[1:]
            while k and (k[0].startswith("-") or k[0].isdigit()):
                k = k[1:]
        b = os.path.basename(k[0]) if k else ""
        if (b in ("kill", "pkill", "killall") or (b == "systemctl" and "kill" in k)) and re.search(MON_PROC, t):
            return ct
    return ""


_mc = mon_code(os.environ.get("SEATSCAN_CMD", ""))
if _mc:
    print("MONCODE\t" + _mc[:200])
_fp = from_phi(RAW)
if _fp:
    print("FROMPHI\t" + _fp[:200])
for o in out:
    if o[0] in ("SENDKEYS", "SEATKEYS", "CLAUDEENV", "SEATWORD", "DETACHENV"):
        print(o[0] + "\t" + o[1].replace("\n", " ")[:200])
    else:
        print("UNINSTALL\t%s\t%s" % (o[1], " ".join(o[2])[:200]))
PY
)
fi
_sk=$(printf '%s\n' "$SEATSCAN" | sed -n 's/^SENDKEYS\t//p' | head -1)
[ -n "$_sk" ] && deny "raw keystrokes into, or a raw kill of, a claude-* seat ($_sk). A key typed into a seat arrives as Phi's own prompt. A worker reports with \`fleet send <sid>@<host>\` or \`fleet report\` (FIXES-R6-AUDIT decision 3, I-C4)"
_sk=$(printf '%s\n' "$SEATSCAN" | sed -n 's/^SEATKEYS\t//p' | head -1)
_ce=$(printf '%s\n' "$SEATSCAN" | sed -n 's/^CLAUDEENV\t//p' | head -1)
[ -n "$_ce" ] && deny "an agent never clears or sets CLAUDECODE ($_ce). It marks a command that runs inside a Claude session, and fleet-seat-keys finds the Claude process above its caller anyway. A worker reports with \`fleet send <sid>@<host>\` or \`fleet report\` (vet r8 SONNET-BLIND 1)"
[ -n "$_sk" ] && deny "an agent never runs fleet-seat-keys ($_sk). A key typed into a seat arrives as Phi's own prompt, so only the fleet's own tools call it. A worker reports with \`fleet send <sid>@<host>\` or \`fleet report\` (SECURITY S2, AG7-1)"
_de=$(printf '%s\n' "$SEATSCAN" | sed -n 's/^DETACHENV\t//p' | head -1)
[ -n "$_de" ] && deny "an agent never empties the environment and detaches in one command ($_de). \`env -i\` with \`setsid -f\` clears CLAUDECODE and leaves this session's process tree, which is how a key reached a seat as Phi's own prompt (vet r10 R10-S1). Keep the environment when you detach (setsid -f env HOME=... cmd), or run env -i without the detach"
printf '%s\n' "$SEATSCAN" | grep -q '^SEATWORD' && SEATNAME=1
if [ -n "$SEATNAME" ] && ! printf '%s\n' "$SEATSCAN" | grep -q '^SEATREAD'; then
  deny "SEATNAME: an agent never runs fleet-seat-keys, and this command names it (seat-k or seat_k) outside a plain read. A key typed into a seat arrives as Phi's own prompt, so only the fleet's own tools call it, in any wrapper, launcher, ssh or tmux string. Reads that name it stay allowed (grep, cat, ls, sed -n Np, bash -n, git add/commit/diff/log/show, fleet send/report), and so do the Read and Grep tools. A worker reports with \`fleet send <sid>@<host>\` or \`fleet report\` (vet r9 AG9-1, R9-S1, I9-1)"
fi

# CONSENT (round 17, CORE.md gate note 1, GUARD.md residual): the sign-in link mint (fleet-signin-link, /api/signin-links)
# hands out a session, the confirm passphrase tool sets Phi's consent secret, and fleet close trusts Claude Code's own
# session file (~/.claude/sessions/<pid>.json) for the closer's sid (fleet_lib.closer_sid). An agent runs none of them and
# writes no session file. A plain read that names them stays allowed (the seat scan prints CONSENTREAD for it). FROMPHI:
# `fleet send --from phi@...` claims Phi's own voice. fleet send refuses it for an agent caller (R16V-004) too.
# Round 18 (R17M-036): the session files are matched by a glob that can name the folder (~/.claude/sess*) and by
# CLAUDE_CONFIG_DIR's sessions folder too.
if { printf '%s' "$_seat_norm" | grep -qE 'signin[-_]links?|confirm[-_]passphrase|\.claude/+(sessions/|(s|se|ses|sess|sessi|sessio|session)[*?[]|[*?[][^/[:space:]]*/)|[$][{]?claude_config_dir[}]?/+sessions' || { [ -n "$CONSENT_DIR" ] && printf '%s' "$_seat_norm" | grep -qiF "$CONSENT_DIR"; }; } && ! printf '%s\n' "$SEATSCAN" | grep -q '^CONSENTREAD'; then
  deny "CONSENT: an agent never mints a sign-in link (fleet-signin-link, /api/signin-links), never runs fleet-confirm-passphrase and never writes Claude Code's session files (~/.claude/sessions/), which fleet close trusts for the closer's session id. Plain reads that name them stay allowed (grep, cat, ls, sed -n Np, git diff/log/show), and so do the Read and Grep tools (vet/r17-fix CORE.md gate note 1)"
fi
# MONCODE (round 18 gates, R17M-018): the installed monitor's code sits in ~/.fleet/monitor, which Phi's user can write,
# so an edit there could delete the keys_ok check, and the unit's Restart=always runs the edited code after any kill. An
# agent never writes there and never signals the monitor's process. The seat scan names the simple command. A kill by a
# bare pid number is not read here.
_mc=$(printf '%s\n' "$SEATSCAN" | sed -n 's/^MONCODE\t//p' | head -1)
[ -n "$_mc" ] && deny "MONCODE: an agent never writes the installed monitor's code (~/.fleet/monitor) and never signals its process ($_mc). An edit there could drop the keys_ok check, and Restart=always runs the edited code. Change tools/fleet/monitor in the repo and let install-fleet.sh copy it. Plain reads stay allowed (ls, cat, grep, diff, pgrep), and so do the Read and Grep tools (R17M-018)"
_fp=$(printf '%s\n' "$SEATSCAN" | sed -n 's/^FROMPHI\t//p' | head -1)
[ -n "$_fp" ] && deny "FROMPHI: an agent never sends as phi@ ($_fp). A phi@ sender claims Phi typing, so fleet send refuses it for an agent caller too (R16V-004). Send as your own handle"

# HOOKOFF (round 14, edge E4, EDGE-107; round 16, SEC-2): the guards run only while Claude Code loads this project's hooks.
# Three ways switched them off with no deny: writing disableAllHooks into a settings file, `claude --settings
# '{"disableAllHooks": true}'` (or --setting-sources), and a `claude` started outside this project, which never reads its
# settings. A command that names disableAllHooks outside a plain read (JSON, hex, octal and percent escapes decoded) is
# denied, and so is a `claude` run with --settings or --setting-sources, or in a directory outside $CLAUDE_PROJECT_DIR.
# Round 16 (SEC-2): the r15 parse stopped at a wrapper's option value (timeout 600, nice -n 5), so the claude behind it ran
# unjudged. The parse now peels every wrapper with its own option table (env, timeout, nice, nohup, setsid, stdbuf, time,
# sudo, doas, su, runuser, ionice, chrt, taskset, flock, xargs, watch, strace, script, systemd-run, ssh, tmux), follows
# the directory each one starts in (env -C, sudo -D, systemd-run's WorkingDirectory, tmux -c, ssh's remote home), and
# scans as code every string a wrapper runs: a shell's -c string, a here-string, what echo or printf pipes into a shell,
# $(...) and backticks. A directory it cannot resolve (cd "$(mktemp -d)", a tmux window, a transient unit with no
# WorkingDirectory) counts as outside. A script file the command runs, and a command word it cannot resolve ($x,
# $(...)), are judged by --settings alone: a script's own cd "$dir" cannot be resolved, so the directory rule denied the
# fleet's own scripts in the replay of 1762 past commands (vet/r16-fix/GUARD.md). safety-guard-files.sh denies an Edit or Write that leaves disableAllHooks in a
# settings file, and fleet-check's hooks/not-disabled row fails on a settings file that holds it.
# Round 17 (R16V-001, R16V-002): the directory tracker reads a cd behind builtin, command, assignments and keywords,
# skips cd's options, follows eval's words in this shell, and counts `cd -`, a stack entry, popd, a relative target while
# CDPATH is set and a sourced file that changes directory as UNKNOWN. claude is matched by every name it goes by: a glob
# or brace word, its installed paths (~/.local/share/claude/versions/*, the npm package and its cli.js, npx and npm exec),
# the realpath of a command word, and a name this command points at it (ln, cp, alias, a shell function that runs it).
# $'...' is decoded first. A command word it cannot resolve gets the directory rule too, and only a script's own run
# keeps trust. Interpreter code that runs a process (python, perl, ruby, node, php, awk's system) has each string literal
# scanned as a command line, in an unknown directory once the code changes directory, and a literal that names claude
# is judged as an argv. An interpreter's here-document body is that code, and other non-shell bodies are data, as
# strip_heredocs reads them. A process substitution fed to a shell or to source is scanned as code. A shell's options
# are read with their table, so -o, -O, --rcfile and --init-file take a value and the -c string is the first operand.
_hk_norm=$(printf '%s' "$CMD" | tr -d "'\"\\\\" | tr '[:upper:]' '[:lower:]')
if command -v python3 >/dev/null 2>&1 && printf '%s' "$_hk_norm" | grep -qE 'disable|claude|cla|aude|sed|make|[?*[]|[$`]|u00|%[0-9a-f]{2}|x[0-9a-f]{2}|(^|[;&|[:space:]])(bash|sh|zsh|dash|ksh|source|\.|python[0-9.]*|perl|node|ruby|php)([[:space:]]|$)|(^|[;&|[:space:]])\.{0,2}/'; then
  HOOKOFF=$(GUARD_PY_LIB="$GUARD_PY_LIB" HOOKOFF_CMD="$CMD" HOOKOFF_STRIPPED="$CMD_NORM" HOOKOFF_CWD="$(jq -r '.cwd // empty' <<< "$INPUT")" python3 -I - <<'PY' 2>/dev/null
import codecs, fnmatch, os, re, shlex
from urllib.parse import unquote

cmd = os.environ.get("HOOKOFF_CMD", "")
stripped = os.environ.get("HOOKOFF_STRIPPED", cmd)
cwd = os.path.normpath(os.environ.get("HOOKOFF_CWD") or os.getcwd())
proj = os.environ.get("CLAUDE_PROJECT_DIR", "")
proj = os.path.normpath(proj) if proj.startswith("/") else None
HOME = os.path.expanduser("~")
UNKNOWN, REMOTE = "\0a directory this guard cannot resolve", "\0the other node's home directory"
READ = {"grep", "egrep", "fgrep", "rg", "cat", "head", "tail", "less", "wc", "ls", "git", "diff", "sed", "awk", "jq", "echo",
        "printf", "fleet"}
# Commands that name claude as data, never run it (a process lookup, a path read, a package or a log).
NOLAUNCH = READ | {"which", "type", "whereis", "pgrep", "pkill", "killall", "kill", "ps", "file", "stat", "readlink",
                   "realpath", "du", "lsof", "man", "journalctl", "systemctl", "docker", "npm", "pip", "pip3", "brew", "apt",
                   "apt-get", "gh", "test", "[", "mkdir", "rm", "cp", "mv", "ln", "chmod", "touch", "sort", "uniq", "cut",
                   "tr", "tee", "basename", "dirname", "pytest", "export", "unset", "true", "false", "sleep"}
SHELLS = {"bash", "sh", "dash", "zsh", "ksh"}
INTERP = re.compile(r"^(python[0-9.]*|perl|node|ruby|php)$")
# Launchers whose arguments are a command line or a code string. Under any other command a bare `claude` word counts
# only with --settings, and a string with spaces is data (findstr "wsl claude gpu", a commit message).
RUNNERS = {"eval", "parallel", "find", "at", "batch", "daemonize", "start-stop-daemon", "screen", "dtach", "busybox",
           "dbus-launch", "dbus-run-session", "chpst", "nsenter", "chroot", "sg", "pkexec", "catchsegv", "valgrind", "gdb",
           "uv", "npx", "pipx", "wsl", "wsl.exe", "expect", "unbuffer", "entr"}
KEYWORDS = {"{", "}", "!", "do", "done", "then", "else", "elif", "fi", "if", "while", "until", "coproc", "time"}
SEPS = set(";&|()\n")
# Round 17 (R16V-001): every name the claude binary goes by. The real target of ~/.local/bin/claude is
# ~/.local/share/claude/versions/<version>, the npm package is @anthropic-ai/claude-code with its cli.js, and a name this
# command points at claude (ln, cp, alias, a shell function that runs it) is claude too (ALIASES).
CLAUDE_PATH = re.compile(r"(^|/)claude/versions/[^/]+$|(^|/)@anthropic-ai/claude-code(@[^/\s]*)?(/cli\.m?js)?$|"
                         r"(^|/)claude-code(@[^/\s]*)?(/cli\.m?js)?$")
ALIASES = set()
CDS = {"cd", "pushd", "popd", "chdir"}
AWKS = {"awk", "gawk", "mawk", "nawk"}
PKG_RUN = {"npm": ("exec", "x"), "pnpm": ("exec", "dlx"), "yarn": ("dlx", "exec"), "bun": ("x",), "bunx": None, "pnpx": None}
# Interpreter code that changes directory, and the flags that hold its code. SH_VAL (R16V-002, the shell options that take
# the next word as their value) and the string-literal and call parser come from GUARD_PY_LIB.
CHDIR = re.compile(r"chdir|\bcwd\s*[=:]")
exec(os.environ["GUARD_PY_LIB"])  # SH_VAL, LIT, CALL, BARE, _close_paren, call_args, arg_lits (R17M-002)
CODE_FLAGS = {"node": ("-e", "-p", "--eval", "--print"), "php": ("-r",), "perl": ("-E",)}
HEREDOCS = {}


def ansi_c(text):
    """$'...' strings decoded the way bash reads them ($'\\x63laude' and $'\\143laude' are claude)."""
    def rep(m):
        s = re.sub(r"\\([0-7]{1,3})", lambda o: chr(int(o.group(1), 8)), m.group(1))
        try:
            s = codecs.decode(s.encode("latin-1", "backslashreplace"), "unicode_escape")
        except (UnicodeDecodeError, ValueError):
            pass
        return "'" + s.replace("'", "'\\''") + "'"
    return re.sub(r"(?<![\w'\"\\])\$'((?:[^'\\]|\\.)*)'", rep, text)


def brace_alts(w, n=0):
    """The words a brace expansion gives (claud{e,} is claude and claud), at most 64 of them."""
    m = re.search(r"\{([^{}]*,[^{}]*)\}", w) if "{" in w else None
    if not m or n > 3:
        return [w]
    out = []
    for alt in m.group(1).split(",")[:8]:
        out += brace_alts(w[:m.start()] + alt + w[m.end():], n + 1)
        if len(out) >= 64:
            break
    return out[:64]


def cut_heredocs(text):
    """Here-documents read the way strip_heredocs reads them for the other checks, plus one case (R16V-001): a body fed
    to a shell, ssh, at or batch stays in the text as code, an interpreter's body (python3 - <<'EOF') leaves the text
    and is kept in HEREDOCS under the operator's new name as that interpreter's code, and any other body is data."""
    lines, out, i = text.split("\n"), [], 0
    while i < len(lines):
        line = lines[i]
        m = re.search(r"(?<!<)<<(-?)\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\2", line)
        if m and not re.search(r"(^|[;&|\s])((ba|z)?sh|at|batch)(\s|$)|ssh\s", line):
            head = [w for w in re.split(r"[;&|]", line[:m.start()])[-1].split()
                    if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", w) and w not in ("env", "timeout", "nice", "nohup", "exec", "command", "sudo")]
            hb = os.path.basename(head[0]) if head else ""
            end, body = i + 1, []
            while end < len(lines) and lines[end].strip() != m.group(3):
                body.append(lines[end])
                end += 1
            key = "<<__HD%d_" % len(HEREDOCS)
            HEREDOCS[key] = "\n".join(body) if (INTERP.match(hb) or hb in AWKS) else ""
            out.append(line[:m.start()] + key + line[m.end():])
            i = end + 1
            continue
        out.append(line)
        i += 1
    return "\n".join(out)


def decode(t):
    """The text with percent, \\xHH, \\uHHHH and octal escapes put in, the way a shell's printf, a JSON parser or a URL
    path decoder reads it."""
    for _ in range(4):
        u = unquote(t)
        if u == t:
            break
        t = u
    t = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), t)
    t = re.sub(r"\\x([0-9a-fA-F]{2})", lambda m: chr(int(m.group(1), 16)), t)
    return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), t)


def strip_subs(text):
    """$(...) and backtick spans outside single quotes: the text with each replaced by __SUB__, and the inner commands."""
    out, inner, i, q = [], [], 0, None
    while i < len(text):
        c = text[i]
        if q == "'":
            out.append(c)
            q = None if c == "'" else q
            i += 1
        elif c == "\\" and i + 1 < len(text):
            out.append(text[i:i + 2])
            i += 2
        elif c == "'" and q is None:
            q = "'"
            out.append(c)
            i += 1
        elif c == '"':
            q = None if q == '"' else '"'
            out.append(c)
            i += 1
        elif (text.startswith("$(", i) and not text.startswith("$((", i)) or (q is None and text[i:i + 2] in ("<(", ">(")):
            # R16V-001: a process substitution <(...) is a command too, and a shell or `source` may run its output
            j = sub_end(text, i + 2)
            inner.append(text[i + 2:j - 1])
            out.append(("__SUB__%d_" % (len(inner) - 1)) if c == "$" else (" __SUB__%d_" % (len(inner) - 1)))
            i = j
        elif c == "`":
            j = text.find("`", i + 1)
            j = len(text) if j < 0 else j
            inner.append(text[i + 1:j])
            out.append("__SUB__%d_" % (len(inner) - 1))
            i = j + 1
        else:
            out.append(c)
            i += 1
    return "".join(out), inner


def chunks_of(text):
    """Simple commands as (words, the separator after them)."""
    try:
        lx = shlex.shlex(text.replace("\\\n", " "), posix=True, punctuation_chars=";&|()\n")
        lx.whitespace, lx.commenters, lx.whitespace_split = " \t\r", "", True
        toks = list(lx)
    except ValueError:
        toks = re.findall(r"[;&|()\n]+|[^ \t\r;&|()\n]+", re.sub(r"[\"']", "", text))
    out, cur = [], []
    for t in toks + [";"]:
        if t and set(t) <= SEPS:  # round 18: an empty word ("") is a word, not a separator
            if cur:
                out.append((cur, t))
            cur = []
        else:
            cur.append(t)
    return out


def plain_read(c):
    b = os.path.basename(c[0])
    if b not in READ or any(re.match(r"^[0-9]*(>>?|>\||&>)", w) or w == "tee" for w in c):
        return False
    if b == "sed":
        return not any(w.startswith("-i") or w == "--in-place" for w in c[1:])
    if b == "git":
        return not any(w in ("apply", "am", "checkout", "restore", "stash") for w in c[1:3])
    return True


SHVARS = {}


def expand(w):
    w = re.sub(r"\$\{?([A-Za-z_][A-Za-z0-9_]*)\}?", lambda m: SHVARS.get(m.group(1), "$HOME" if m.group(1) == "HOME" else m.group(0)), w)
    w = w.replace("${HOME}", HOME).replace("$HOME", HOME)
    return HOME + w[1:] if w == "~" or w.startswith("~/") else w


def unresolved(w):
    return "$" in w or "__SUB__" in w


def path_in(here, d):
    d = expand(d)
    if unresolved(d) or d.startswith("~") or (not d.startswith("/") and here in (UNKNOWN, REMOTE)):
        return UNKNOWN if here != REMOTE or unresolved(d) else REMOTE
    return os.path.normpath(d if d.startswith("/") else os.path.join(here, d))


def is_claude(w, at=None, word=False):
    """R16V-001: a word that names the claude binary: by its name or a glob of it, by any word a brace expansion gives,
    by its installed paths (CLAUDE_PATH), by a name this command pointed at it (ALIASES), and, for a command word, by the
    file it resolves to (realpath of the path or of the PATH lookup)."""
    for a in brace_alts(expand(w)):
        b = os.path.basename(a.rstrip("/"))
        if b in ("claude", "claude-code") or a in ALIASES or (word and b in ALIASES) or CLAUDE_PATH.search(a):
            return True
        if re.search(r"[*?\[]", b) and fnmatch.fnmatchcase("claude", b):
            return True
        if not word or unresolved(a) or not a:
            continue
        if "/" in a:
            base = at if at not in (None, UNKNOWN, REMOTE) else cwd
            p = a if a.startswith("/") else os.path.join(base, a)
        else:
            p = on_path(a)
        if p:
            r = os.path.realpath(p)
            if os.path.basename(r) in ("claude", "claude-code") or CLAUDE_PATH.search(r) or r in REAL_CLAUDE:
                return True
    return False


_PATH_HITS = {}


def on_path(name):
    """A PATH lookup, cached, that skips the Windows folders WSL appends under /mnt (each probe there takes milliseconds,
    and the Linux claude never sits there)."""
    if name not in _PATH_HITS:
        _PATH_HITS[name] = next((os.path.join(d, name) for d in os.environ.get("PATH", "").split(":")
                                 if d and not d.startswith("/mnt/") and os.access(os.path.join(d, name), os.X_OK)), None)
    return _PATH_HITS[name]


REAL_CLAUDE = {os.path.realpath(p) for p in (on_path("claude"), os.path.join(HOME, ".local", "bin", "claude")) if p and os.path.exists(p)}


def read_script(w, here):
    w = expand(w)
    if unresolved(w):
        return None, False
    p = w if w.startswith("/") else os.path.join(here if here not in (UNKNOWN, REMOTE) else cwd, w)
    try:
        if os.path.isfile(p) and os.path.getsize(p) <= 262144:
            with open(p, encoding="utf-8", errors="replace") as f:
                return f.read(), True
    except OSError:
        pass
    return None, False


# Subcommands and flags that start no session, so no tool runs and no hook is needed (claude auth login, claude mcp list,
# claude --version). The replay found agents running these over ssh to set a node up.
NOSESSION = {"auth", "mcp", "config", "update", "upgrade", "doctor", "install", "setup-token", "migrate-installer", "plugin",
             "--version", "-v", "--help", "-h"}
# Round 18 (R17V-004): the claude flags and environment variables that start a session with no settings-file hooks, read
# from `claude --help` (2.1.353). --bare "skip hooks" and sets CLAUDE_CODE_SIMPLE=1, --safe-mode turns hooks off and sets
# CLAUDE_CODE_SAFE_MODE=1, and --restricted ignores the user, project and local settings files (CLAUDE_CODE_RESTRICTED).
HOOKLESS_FLAGS = {"--bare": "minimal mode, skip hooks", "--safe-mode": "all customizations, hooks included, disabled",
                  "--restricted": "ignores user, project and local settings files"}
HOOKLESS_ENV = re.compile(r"claude_code_(simple|safe_mode|restricted)\b", re.I)


def sed_execs(args, at):
    """R17M-036: True when a sed call runs a command line: GNU sed's `e` command, or the `e` flag of an `s` command,
    which runs the pattern space. The scripts are the -e and --expression values, the -f files, or the first operand.
    A variable or $(...) inside a script reads as a line number. A script that is nothing but one counts as running a
    command, because this guard cannot read it."""
    scripts, ops, k = [], [], 0
    while k < len(args):
        x = args[k]
        if x == "--":
            ops += args[k + 1:]
            break
        if x.startswith("--"):
            name, eq, val = x.partition("=")
            if name in ("--expression", "--file", "--line-length"):
                val = val if eq else (args[k + 1] if k + 1 < len(args) else "")
                k += 1 if eq else 2
                if name == "--expression":
                    scripts.append(val)
                elif name == "--file":
                    scripts.append(read_script(val, at)[0] or "")
                continue
            k += 1
            continue
        if x.startswith("-") and len(x) > 1:
            j, k = 1, k + 1
            while j < len(x):
                f = x[j]
                if f in "efl":
                    val = x[j + 1:] or (args[k] if k < len(args) else "")
                    k += 0 if x[j + 1:] else 1
                    if f == "e":
                        scripts.append(val)
                    elif f == "f":
                        scripts.append(read_script(val, at)[0] or "")
                    break
                if f in "is":
                    break  # -i's suffix is the rest of the word
                j += 1
            continue
        ops.append(x)
        k += 1
    if not scripts and ops:
        scripts.append(ops[0])
    for s in scripts:
        # The words come unquoted, so `$e` may be sed's last-line address before e or a shell variable: both readings
        # are judged. A script that is one ${...} or $(...), or one $NAME that is no sed script, is unknown.
        lit = sed_script_execs(re.sub(r"\$\{[^}]*\}|__SUB__\d+_", "1", s))
        if lit == "exec" or re.fullmatch(r"\s*(\$\{[^}]*\}|__SUB__\d+_)\s*", s):
            return True
        if lit == "invalid" and re.fullmatch(r"\s*\$[A-Za-z_][A-Za-z0-9_]*\s*", s):
            return True
        if "$" in s and sed_script_execs(re.sub(r"\$\{[^}]*\}|\$[A-Za-z_][A-Za-z0-9_]*|\$[0-9@*#?!-]|__SUB__\d+_", "1", s)) == "exec":
            return True
    return False


def sed_script_execs(s):
    """A sed script read command by command: addresses, then one command. `e` runs a command, and so does an `s` whose
    flags hold e. Text after a, i, c and the file or label after r, R, w, W, b, t, T and : is skipped. Gives "exec",
    "ok", or "invalid" for a script sed would refuse (it then runs nothing)."""
    i, n = 0, len(s)

    def regex_end(i, d):
        while i < n and s[i] != d:
            if s[i] == "\\":
                i += 1
            elif s[i] == "\n":
                return n
            i += 1
        return i + 1

    while i < n:
        while i < n and s[i] in " \t\n;":
            i += 1
        if i >= n:
            break
        for _ in range(2):  # an address, then an optional ,address
            if i < n and (s[i].isdigit() or s[i] in "$+~"):
                i += 1
                while i < n and (s[i].isdigit() or s[i] in "~+"):
                    i += 1
            elif i < n and s[i] == "/":
                i = regex_end(i + 1, "/")
                while i < n and s[i] in "IM":
                    i += 1
            elif i + 1 < n and s[i] == "\\":
                i = regex_end(i + 2, s[i + 1])
                while i < n and s[i] in "IM":
                    i += 1
            if i < n and s[i] == ",":
                i += 1
                continue
            break
        while i < n and s[i] in " \t!":
            i += 1
        if i >= n:
            break
        c = s[i]
        i += 1
        if c == "e":
            return "exec"
        if c in "{}=dDgGhHlnNpPqQxzF":
            while i < n and s[i].isdigit():
                i += 1
        elif c in "sy":
            if i >= n:
                break
            d = s[i]
            i = regex_end(i + 1, d)
            i = regex_end(i, d)
            if c == "s":
                fl = i
                while i < n and s[i] not in ";\n}" and s[i] not in "wW":
                    i += 1
                if "e" in s[fl:i]:
                    return "exec"
                if i < n and s[i] in "wW":
                    while i < n and s[i] != "\n":
                        i += 1
        elif c in "aicrRwWbtTvL:#":
            while i < n and s[i] != "\n" and not (c in "btT" and s[i] in ";}"):
                if s[i] == "\\" and c in "aic":
                    i += 1
                i += 1
        else:
            return "invalid"  # sed refuses a script it cannot parse, so it runs nothing
    return "ok"


def judge(args, at, trust=False):
    if (args and args[0] in NOSESSION or any(a in ("--help", "-h", "--version") for a in args)) and args[:2] != ["mcp", "serve"]:
        return None  # `claude mcp serve` runs tools for its client, so it still counts
    if any(a in ("--settings", "--setting-sources") or a.startswith(("--settings=", "--setting-sources=")) for a in args):
        return "claude with --settings or --setting-sources, which can load a settings file without this project's hooks"
    off = next((a for a in args if a.split("=", 1)[0] in HOOKLESS_FLAGS), None)
    if off:  # R17V-004: checked before trust, so a script's own run of claude --bare is denied too
        return "claude with %s, which starts it with no hooks (claude --help: %s)" % (off.split("=", 1)[0], HOOKLESS_FLAGS[off.split("=", 1)[0]])
    if not proj or trust:
        return None
    if at in (UNKNOWN, REMOTE):
        return "claude started in %s, which is not %s, so it may run without this project's hooks" % (at[1:], proj)
    if not (at == proj or at.startswith(proj.rstrip("/") + "/")):
        return "claude started in %s, outside %s, so it runs without this project's hooks" % (at, proj)
    return None


def opt_value(c, i, takes, attached=()):
    """Index after the option at c[i]: an option in takes eats the next word, --opt=value and attached -Xvalue eat none."""
    w = c[i]
    if w in takes:
        return i + 2
    return i + 1


def peel(c, here, codes):
    """The command a chain of wrappers runs, the directory it starts in, and (into codes) every string a wrapper runs as
    shell code, with its directory. None for the command when a wrapper only looks a name up (command -v)."""
    at = here
    while c:
        w = expand(c[0])
        b = os.path.basename(w)
        if re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", w) or w in KEYWORDS:
            c = c[1:]
            continue
        a, i = c, 1
        if b == "env":
            while i < len(a) and (a[i].startswith("-") or re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", a[i])):
                x = a[i]
                if x == "--":
                    i += 1
                    break
                if x in ("-C", "--chdir") and i + 1 < len(a):
                    at, i = path_in(here, a[i + 1]), i + 2
                elif x.startswith("--chdir=") or (x.startswith("-C") and len(x) > 2):
                    at, i = path_in(here, x[8:] if x.startswith("--chdir=") else x[2:]), i + 1
                elif x in ("-S", "--split-string") and i + 1 < len(a):
                    codes.append((" ".join([a[i + 1]] + [shlex.quote(y) for y in a[i + 2:]]), at))
                    return None, at
                elif x.startswith("--split-string=") or (x.startswith("-S") and len(x) > 2):
                    codes.append((" ".join([x.split("=", 1)[1] if "=" in x else x[2:]] + [shlex.quote(y) for y in a[i + 1:]]), at))
                    return None, at
                else:
                    i = opt_value(a, i, {"-u", "--unset"})
        elif b == "timeout":
            while i < len(a) and a[i].startswith("-"):
                i = opt_value(a, i, {"-k", "-s", "--kill-after", "--signal"})
            i += 1  # the duration
        elif b == "nice":
            while i < len(a) and a[i].startswith("-"):
                i = opt_value(a, i, {"-n", "--adjustment"})
        elif b in ("nohup", "builtin", "unbuffer", "caffeinate", "setsid", "firejail", "unshare", "setpriv"):
            while i < len(a) and a[i].startswith("-"):
                i += 1
        elif b == "exec":
            while i < len(a) and a[i].startswith("-"):
                i = opt_value(a, i, {"-a"})
        elif b == "command":
            if any(x in ("-v", "-V") for x in a[1:2]):
                return None, at
            while i < len(a) and a[i].startswith("-"):
                i += 1
        elif b == "time":
            while i < len(a) and a[i].startswith("-"):
                i = opt_value(a, i, {"-f", "-o", "--format", "--output"})
        elif b == "stdbuf":
            while i < len(a) and a[i].startswith("-"):
                i = opt_value(a, i, {"-i", "-o", "-e", "--input", "--output", "--error"})
        elif b in ("sudo", "doas"):
            while i < len(a) and a[i].startswith("-"):
                x = a[i]
                if x == "--":
                    i += 1
                    break
                if x in ("-D", "--chdir") and i + 1 < len(a):
                    at, i = path_in(here, a[i + 1]), i + 2
                    continue
                if x.startswith("--chdir="):
                    at = path_in(here, x[8:])
                elif x in ("-i", "--login"):
                    at = UNKNOWN
                i = opt_value(a, i, {"-u", "-g", "-C", "-h", "-p", "-r", "-t", "-U", "-T", "--user", "--group", "--host",
                                     "--prompt", "--role", "--type", "--other-user", "--command-timeout", "--close-from"})
        elif b in ("su", "runuser"):
            login = False
            while i < len(a):
                x = a[i]
                if x in ("-", "-l", "--login"):
                    login = True
                    i += 1
                elif x in ("-c", "--command") and i + 1 < len(a):
                    codes.append((a[i + 1], UNKNOWN if login else at))
                    return None, at
                elif x.startswith("--command="):
                    codes.append((x.split("=", 1)[1], UNKNOWN if login else at))
                    return None, at
                elif x == "--":
                    i += 1
                    break
                elif x.startswith("-"):
                    i = opt_value(a, i, {"-u", "-g", "-G", "-s", "--shell", "--user", "--group", "--supp-group", "-w",
                                         "--whitelist-environment"})
                elif b == "runuser" and "-u" in a[1:i]:
                    break
                else:
                    i += 1  # the user name
            at = UNKNOWN if login else at
        elif b == "ionice":
            while i < len(a) and a[i].startswith("-"):
                i = opt_value(a, i, {"-c", "-n", "-p", "-P", "-u", "--class", "--classdata"})
        elif b in ("chrt", "taskset"):
            while i < len(a) and a[i].startswith("-"):
                i += 1
            i += 1  # the priority or the cpu list
        elif b == "flock":
            while i < len(a) and a[i].startswith("-"):
                if a[i] in ("-c", "--command") and i + 1 < len(a):
                    codes.append((a[i + 1], at))
                    return None, at
                i = opt_value(a, i, {"-w", "-E", "--timeout", "--conflict-exit-code"})
            i += 1  # the lock file
            if i < len(a) and a[i] in ("-c", "--command") and i + 1 < len(a):
                codes.append((a[i + 1], at))
                return None, at
        elif b == "xargs":
            while i < len(a) and a[i].startswith("-"):
                i = opt_value(a, i, {"-I", "-i", "-n", "-P", "-L", "-l", "-d", "-E", "-e", "-s", "-a", "--max-args",
                                     "--max-procs", "--delimiter", "--arg-file", "--max-lines", "--max-chars"})
        elif b == "watch":
            while i < len(a) and a[i].startswith("-"):
                i = opt_value(a, i, {"-n", "--interval", "-q", "--equexit"})
            codes.append((" ".join(a[i:]), at))
            return None, at
        elif b in ("strace", "ltrace"):
            while i < len(a) and a[i].startswith("-"):
                i = opt_value(a, i, {"-o", "-e", "-p", "-s", "-u", "-E", "-a", "-P", "-I"})
        elif b == "script":
            while i < len(a):
                x = a[i]
                if (re.match(r"^-[a-zA-Z]*c$", x) or x == "--command") and i + 1 < len(a):
                    codes.append((a[i + 1], at))
                    return None, at
                if x.startswith("--command="):
                    codes.append((x.split("=", 1)[1], at))
                    return None, at
                i += 1
            return None, at  # no -c: an interactive shell
        elif b == "systemd-run":
            at = UNKNOWN  # a transient unit starts in / or the user's home, never here
            while i < len(a) and a[i].startswith("-"):
                x = a[i]
                if x == "--":
                    i += 1
                    break
                if x in ("-d", "--same-dir"):
                    at, i = here, i + 1
                    continue
                prop = a[i + 1] if x in ("-p", "--property") and i + 1 < len(a) else x.split("=", 1)[1] if x.startswith("--property=") else None
                if prop and prop.startswith("WorkingDirectory="):
                    at = path_in(here, prop.split("=", 1)[1].lstrip("-!+"))
                if x == "--working-directory" and i + 1 < len(a):
                    at = path_in(here, a[i + 1])
                elif x.startswith("--working-directory="):
                    at = path_in(here, x.split("=", 1)[1])
                i = opt_value(a, i, {"-p", "--property", "-u", "--unit", "-E", "--setenv", "--description", "--slice", "-M",
                                     "--machine", "-H", "--host", "--uid", "--gid", "--nice", "--working-directory",
                                     "--on-active", "--on-boot", "--on-startup", "--on-unit-active", "--on-unit-inactive",
                                     "--on-calendar", "--timer-property", "--path-property", "--socket-property",
                                     "--service-type", "--json"})
        elif b == "ssh":
            while i < len(a) and a[i].startswith("-"):
                x = a[i]
                i += 2 if len(x) == 2 and x[1] in "bcDEeFIiJLlmOopQRSWw" else 1
            if i + 1 < len(a):
                codes.append((" ".join(a[i + 1:]), REMOTE))
            return None, at
        elif b == "tmux":
            j = i
            while j < len(a) and a[j].startswith("-"):
                if a[j] == "-c" and j + 1 < len(a):
                    codes.append((a[j + 1], at))
                    return None, at
                j += 2 if a[j] in ("-L", "-S", "-f", "-T") else 1
            if j >= len(a):
                return None, at
            verb = a[j]
            START = {"new-session": ("csntxyeFf", here), "new": ("csntxyeFf", here), "new-window": ("cntteF", UNKNOWN),
                     "neww": ("cntteF", UNKNOWN), "split-window": ("cltpeF", UNKNOWN), "splitw": ("cltpeF", UNKNOWN),
                     "respawn-pane": ("cte", UNKNOWN), "respawnp": ("cte", UNKNOWN), "respawn-window": ("cte", UNKNOWN),
                     "respawnw": ("cte", UNKNOWN), "run-shell": ("td", UNKNOWN), "run": ("td", UNKNOWN),
                     "display-popup": ("cdtwhxyeTbsS", UNKNOWN), "popup": ("cdtwhxyeTbsS", UNKNOWN)}
            if verb not in START:
                return None, at
            vals, d = START[verb]
            k = j + 1
            while k < len(a) and a[k].startswith("-") and len(a[k]) > 1:
                flag = a[k][-1]
                if flag in vals and k + 1 < len(a):
                    if flag == "c" or (flag == "d" and verb in ("display-popup", "popup")):
                        d = path_in(here, a[k + 1])
                    k += 2
                else:
                    k += 1
            if k < len(a):
                codes.append((a[k] if k + 1 == len(a) else " ".join(shlex.quote(x) for x in a[k:]), d))
            return None, at
        else:
            return c, at
        c = a[i:]
    return None, at


def interp_code(code, at, depth, trust, perlish=False):
    """R16V-001: interpreter code that starts a process. Each call's arguments are read (call_args): a first literal
    that names claude is an argv judged with the literals after it, `sh -c <literal>` is a command line, and every
    literal with a space is a command line, scanned as shell in the directory the call runs in (unknown once the code
    changes directory, or when the call passes cwd)."""
    # R17M-017: quoted pieces joined with + (and perl's .) are one string ('cl'+'aude')
    code = re.sub(r"(?<=[\w/.-])(['\"])\s*\+\s*\1(?=[\w/.-])", "", code or "")
    if perlish:
        code = re.sub(r"(?<=\w)(['\"])\s*\.\s*\1(?=\w)", "", code)
    regions = call_args(code, perlish)
    d0 = UNKNOWN if CHDIR.search(code or "") else at
    for r in regions:
        d = UNKNOWN if re.search(r"\bcwd\s*[=:]", r) else d0
        lits = arg_lits(r)
        if lits and is_claude(lits[0].strip()):
            why = judge(lits[1:], d, trust)
            if why:
                return why
        for t in lits:
            if re.search(r"\s", t.strip()):
                why = scan(t, d, depth + 1, trust)
                if why:
                    return why
    return None


def child(text, at, depth, trust):
    """scan() for text a child process runs (a script file, a shell's -c string or stdin): the functions, aliases and
    variables it sets stay in that child, so they never name a command in this shell."""
    saved = (set(ALIASES), dict(SHVARS))
    try:
        return scan(text, at, depth + 1, trust)
    finally:
        ALIASES.clear()
        ALIASES.update(saved[0])
        SHVARS.clear()
        SHVARS.update(saved[1])


def head_of(c, pre):
    """The command word of a chunk once assignments, keywords, `builtin` and `command` are peeled (R16V-001), with the
    assignments that prefix it put into pre."""
    while c:
        w = c[0]
        if re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", w):
            pre[w.split("=", 1)[0]] = w.split("=", 1)[1]
            c = c[1:]
        elif w in KEYWORDS or w == "builtin":
            c = c[1:]
        elif w == "command" and not (len(c) > 1 and c[1] in ("-v", "-V")):
            c = c[1:]
            while c and c[0] in ("-p", "--"):
                c = c[1:]
        else:
            break
    return c


def cd_to(h, here, pre):
    """R16V-001: the directory after cd, pushd or popd. Options are skipped, `cd -`, a stack entry, popd and a relative
    target while CDPATH is set give UNKNOWN, a bare cd gives HOME."""
    b, args, j = h[0], [], 1
    while j < len(h):  # redirections are no target (cd -P sub 2>/dev/null)
        if re.match(r"^([0-9]*[<>]|&>)", h[j]):
            j += 2 if re.fullmatch(r"([0-9]*[<>]{1,2}|&>>?|[0-9]*>\|)", h[j]) else 1
            continue
        args.append(h[j])
        j += 1
    if b == "popd":
        return UNKNOWN
    k = 0
    while k < len(args) and args[k].startswith("-") and args[k] != "-":
        if args[k] == "--":
            k += 1
            break
        if b == "pushd" and re.fullmatch(r"-[0-9]+", args[k]):
            return UNKNOWN
        if b == "pushd" and args[k] == "-n":
            return here
        k += 1
    rest = args[k:]
    if not rest:
        return HOME if b in ("cd", "chdir") else UNKNOWN
    t = rest[0]
    if t == "-" or re.fullmatch(r"\+[0-9]+", t) or len(rest) > 1:
        return UNKNOWN
    cdpath = pre.get("CDPATH", SHVARS.get("CDPATH", os.environ.get("CDPATH", "")))
    te = expand(t)
    if cdpath and not te.startswith(("/", "./", "../", "~")) and te not in (".", ".."):
        return UNKNOWN
    return path_in(here, t)


def has_cd(body):
    pre = {}
    return any((head_of(c, pre) or [""])[0] in CDS for c, _ in chunks_of(strip_subs(body)[0]))


def feed_of(producer, at, subs):
    """The text a producer command writes into a shell (echo and printf words, cat's files, a process substitution's
    output), with whether it is a trusted script file. Any other producer gives its own text."""
    if not producer:
        return "", False
    m = re.fullmatch(r"__SUB__(\d+)_", producer[0]) if len(producer) == 1 else None
    if m and int(m.group(1)) < len(subs):
        inner = [c for c, _ in chunks_of(subs[int(m.group(1))])]
        return feed_of(inner[0], at, []) if len(inner) == 1 else (subs[int(m.group(1))], False)
    pb = os.path.basename(producer[0])
    if (pb == "command" and producer[1:2] in (["-v"], ["-V"])) or pb in ("which", "whence") or \
            (pb == "type" and any(x in ("-p", "-P", "-ap") for x in producer[1:])):
        # R17M-017: a lookup prints the path of the name, which a shell fed its output runs (command -v claude | sh)
        return "\n".join(x for x in producer[1:] if not x.startswith("-")), False
    if pb in ("echo", "printf"):
        words = [w for w in producer[1:] if not re.match(r"^-[neE]+$", w)]
        feed = " ".join(words)
        if pb == "printf" or "-e" in producer[1:]:
            try:
                feed = codecs.decode(feed, "unicode_escape")
            except (UnicodeDecodeError, ValueError):
                pass
        return feed, False
    if pb == "cat":
        return "\n".join(read_script(f, at)[0] or "" for f in producer[1:] if not f.startswith("-")), True
    return " ".join(producer), False


def shell_parse(args):
    """R16V-002: a shell's argument list read with its option table. Returns (redirections, c_string or None, operand
    or None, reads_stdin): an option in SH_VAL and a cluster holding o or O take the next word, -c makes the first
    operand the code, -s keeps the operands as positional parameters."""
    plain, redirs, j = [], [], 0
    while j < len(args):
        x = args[j]
        nxt = args[j + 1] if j + 1 < len(args) else ""
        if x.startswith("<<<"):
            redirs.append(("str", x[3:] or nxt))
            j += 1 if x[3:] else 2
        elif x.startswith("<<"):
            redirs.append(("heredoc", ""))
            j += 1 if x not in ("<<", "<<-") else 2
        elif x == "<" or (x.startswith("<") and not x.startswith("<(")):
            redirs.append(("file", x[1:] or nxt))
            j += 1 if x[1:] else 2
        elif re.match(r"^([0-9]*>>?|&>>?|[0-9]*>&|>\|)", x):
            j += 2 if re.fullmatch(r"([0-9]*>>?|&>>?|>\|)", x) else 1
        else:
            plain.append(x)
            j += 1
    k, cflag, sflag = 0, False, False
    while k < len(plain):
        x = plain[k]
        if x in ("--", "-"):
            k += 1
            break
        if x in SH_VAL:
            k += 2
            continue
        if x.startswith("--"):
            k += 1
            continue
        if re.fullmatch(r"[-+][A-Za-z]+", x):
            cflag = cflag or (x[0] == "-" and "c" in x)
            sflag = sflag or (x[0] == "-" and "s" in x)
            k += 2 if re.search(r"[oO]", x[1:]) else 1
            continue
        break
    operand = plain[k] if k < len(plain) else None
    if cflag:
        return redirs, operand or "", None, False
    if sflag:
        return redirs, None, None, True
    return redirs, None, operand, operand is None


def interp_args(b, args):
    """An interpreter's code string (-c, -e, node's -p, php's -r, awk's program, a here-document), or its script."""
    flags = CODE_FLAGS.get(re.sub(r"[0-9.]+$", "", b), ())
    k = 0
    while k < len(args):
        x = args[k]
        if x in HEREDOCS:
            return HEREDOCS[x], None, []
        if x in flags or (b not in AWKS and re.match(r"^-[a-zA-Z]*[ce]$", x)) or (b in AWKS and x in ("-e", "--source")):
            return (args[k + 1] if k + 1 < len(args) else ""), None, []
        if b in AWKS and x in ("-F", "-v", "-f", "-i", "-l") and k + 1 < len(args):
            if x == "-f":
                return (read_script(args[k + 1], cwd)[0] or ""), None, []
            k += 2
            continue
        if x == "--":
            k += 1
            break
        if x.startswith("-") and x != "-":
            k += 1
            continue
        break
    rest = [y for y in args[k:] if y not in HEREDOCS]
    if b in AWKS:
        return (rest[0] if rest else ""), None, []
    hd = next((HEREDOCS[y] for y in args[k:] if y in HEREDOCS), None)
    if hd is not None:
        return hd, None, []
    return None, (rest[0] if rest else None), rest[1:]


def scan(text, here, depth=0, trust=False):
    """The reason a `claude` in this shell text runs without this project's hooks, else None."""
    if depth > 6:
        return None
    text, subs = strip_subs(cut_heredocs(ansi_c(text)))
    for s in subs:
        why = scan(s, here, depth + 1, trust)
        if why:
            return why
    # R16V-001: a shell function that runs claude is claude at its call site (f(){ claude -p hi; }; cd /tmp; f)
    for m in re.finditer(r"(?:\bfunction\s+([A-Za-z_][\w.:-]*)\s*(?:\(\s*\))?|(?<![\w$])([A-Za-z_][\w.:-]*)\s*\(\s*\))\s*\{", text):
        body, n, j = [], 1, m.end()
        while j < len(text) and n:
            n += {"{": 1, "}": -1}.get(text[j], 0)
            j += 1
        if any(is_claude((head_of(c, {}) or [""])[0], None, True) for c, sep in chunks_of(text[m.end():j - 1])
               if not (sep == ")" and len(c) == 1)):
            ALIASES.add(m.group(1) or m.group(2))
    work = chunks_of(text)
    prev, prev_sep, n = None, None, 0
    while n < len(work):
        c, sep = work[n]
        n += 1
        piped, prev, prev_sep = (prev if prev_sep == "|" else None), c, sep
        c = [expand(w) for w in c]
        if all(re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", w) for w in c):
            for w in c:
                SHVARS[w.split("=", 1)[0]] = w.split("=", 1)[1]
            continue
        pre = {}
        h = head_of(c, pre)
        if not h:
            continue
        if h[0] in CDS:
            here = cd_to(h, here, pre)
            continue
        if h[0] == "eval" and len(h) > 1:  # eval runs its words in this shell, so its cd counts here
            work[n:n] = chunks_of(" ".join(h[1:]))
            continue
        if h[0] in ("export", "declare", "typeset", "local", "readonly"):
            for w in h[1:]:
                if re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", w):
                    SHVARS[w.split("=", 1)[0]] = w.split("=", 1)[1]
            continue
        if h[0] == "alias":
            for w in h[1:]:
                k, _, v = w.partition("=")
                if v and is_claude((v.split() or [""])[0]):
                    ALIASES.add(k)
            continue
        if os.path.basename(h[0]) in ("ln", "cp", "install", "mv"):
            ops = [w for w in h[1:] if not w.startswith("-")]
            if len(ops) >= 2 and any(is_claude(s, here, True) for s in ops[:-1]):
                ALIASES.update({ops[-1], os.path.basename(ops[-1].rstrip("/"))})
            continue
        codes = []
        rest, at = peel(c, here, codes)
        for code, d in codes:
            why = child(code, d, depth, trust)
            if why:
                return why
        if not rest:
            continue
        b = os.path.basename(rest[0])
        args = rest[1:]
        if b in SHELLS:
            redirs, code, operand, stdin = shell_parse(args)
            if code is not None:
                why = child(code, at, depth, trust)
                if why:
                    return why
                continue
            if operand is not None:
                if re.fullmatch(r"__SUB__\d+_", operand):
                    feed, tr = feed_of([operand], at, subs)
                    body = feed
                else:
                    body, tr = read_script(operand, at)
                why = child(body, at, depth, True if operand and not operand.startswith("__SUB__") else trust) if body else None
                if why:
                    return why
                continue
            ran = False
            for kind, v in redirs:
                ran = True
                if kind == "str":
                    why = child(v, at, depth, trust)
                elif kind == "file":
                    if re.fullmatch(r"__SUB__\d+_", v):
                        feed, tr = feed_of([v], at, subs)
                        why = child(feed, at, depth, trust or tr) if feed else None
                    else:
                        body, tr = read_script(v, at)
                        why = child(body, at, depth, True) if body else None
                else:
                    why = None  # the heredoc body stays in the command (strip_heredocs keeps a shell's) and is scanned there
                if why:
                    return why
            if not ran and piped and stdin:
                feed, tr = feed_of(piped, at, subs)
                why = child(feed, at, depth, trust or tr)
                if why:
                    return why
            continue
        if b in (".", "source") and args:
            if re.fullmatch(r"__SUB__\d+_", args[0]):
                body, _ = feed_of([args[0]], at, subs)
                why = scan(body, at, depth + 1, trust) if body else None
            else:
                body, tr = read_script(args[0], at)
                why = scan(body, at, depth + 1, True) if body else None
            if why:
                return why
            if body is None or has_cd(body or ""):  # a sourced file runs in this shell, so its cd moves this one
                here = UNKNOWN
            continue
        if INTERP.match(b) or b in AWKS:
            code, script, sargs = interp_args(b, args)
            why = interp_code(code, at, depth, trust, b in ("perl", "ruby")) if code else None
            if not why and script and is_claude(script, at, True):  # node .../claude-code/cli.js
                why = judge(sargs, at, trust)
            if why:
                return why
            continue
        if is_claude(rest[0], at, True):
            why = judge(args, at, trust)
            if why:
                return why
            continue
        if unresolved(rest[0]) and os.path.basename(re.sub(r"\$\{[^}]*\}?|\$[A-Za-z_0-9@*#?$!-]*|__SUB__\d+_|[\"']", "", rest[0])) in "claude":
            # R16V-001: a command word this guard cannot resolve ($c, $(echo claude), `...`) may be claude, so the
            # directory rule applies to it as to claude. A script's own run keeps trust (its cd "$dir" is unknown).
            why = judge(args, at, trust)
            if why:
                return "a command word this guard cannot resolve (%s) may be claude: %s" % (rest[0], why)
            continue
        if b in ("sed", "gsed") and sed_execs(args, at):
            return ("sed's e command or the e flag of s runs a command line this guard cannot read, which can start "
                    "claude with no hooks or run anything the guards deny (R17M-036). Run the command itself")
        if b == "make" or b == "gmake":
            # R17M-017: make runs its Makefile's recipes as shell lines in the directory -C names
            mdir, mfile, k = at, None, 0
            while k < len(args):
                x = args[k]
                if x in ("-C", "--directory") and k + 1 < len(args):
                    mdir, k = path_in(mdir, args[k + 1]), k + 2
                    continue
                if x.startswith(("--directory=", "-C")) and x not in ("-C",):
                    mdir = path_in(mdir, x.split("=", 1)[1] if x.startswith("--directory=") else x[2:])
                elif x in ("-f", "--file", "--makefile") and k + 1 < len(args):
                    mfile, k = args[k + 1], k + 2
                    continue
                k += 1
            body = None
            for f in ([mfile] if mfile else ["GNUmakefile", "makefile", "Makefile"]):
                body = read_script(f, mdir)[0] if mdir not in (UNKNOWN, REMOTE) or f.startswith("/") else None
                if body:
                    break
            recipes = "\n".join(ln[1:].lstrip("@+-") for ln in (body or "").split("\n") if ln.startswith("\t"))
            why = child(recipes, mdir, depth, trust) if recipes else None
            if why:
                return why
            continue
        if b == "git":
            # R17M-017: git -C changes directory, and submodule foreach, bisect run and rebase --exec run a command
            # line (foreach in each submodule's directory)
            gdir, k = at, 0
            while k < len(args) and args[k].startswith("-"):
                if args[k] == "-C" and k + 1 < len(args):
                    gdir, k = path_in(gdir, args[k + 1]), k + 2
                    continue
                k += 2 if args[k] in ("-c", "--git-dir", "--work-tree", "--namespace") else 1
            sub, line = args[k:k + 2], None
            if sub[:1] == ["submodule"] and "foreach" in args[k:]:
                rest_ = args[args.index("foreach", k) + 1:]
                rest_ = [x for x in rest_ if x not in ("--recursive", "-q", "--quiet")]
                line, gdir = " ".join(rest_), UNKNOWN
            elif sub == ["bisect", "run"]:
                line = " ".join(shlex.quote(x) for x in args[k + 2:])
            elif sub[:1] == ["rebase"]:
                for j, x in enumerate(args[k:], k):
                    if x in ("-x", "--exec") and j + 1 < len(args):
                        line = args[j + 1]
                    elif x.startswith("--exec="):
                        line = x.split("=", 1)[1]
            if line:
                why = child(line, gdir, depth, trust)
                if why:
                    return why
            continue
        if b in RUNNERS:
            # R17M-017: a runner's own directory option (uv run --directory, find -execdir) moves the command it runs
            for j, x in enumerate(args):
                if x in ("-execdir", "-okdir"):
                    at = UNKNOWN
                elif x in ("--directory", "--cwd", "--chdir", "--working-directory") and j + 1 < len(args):
                    at = path_in(at, args[j + 1])
                elif re.match(r"^--(directory|cwd|chdir|working-directory)=", x):
                    at = path_in(at, x.split("=", 1)[1])
        pkg = PKG_RUN.get(b, False)
        runner = b in RUNNERS or pkg is None or (pkg and args[:1] and args[0] in pkg)
        if not runner and (b in NOLAUNCH or plain_read(rest)):
            continue
        if "/" in rest[0]:
            body, _ = read_script(rest[0], at)
            if body and "\0" not in body:
                why = child(body, at, depth, True)
                if why:
                    return why
        for j, x in enumerate(args):
            if is_claude(x):
                why = judge(args[j + 1:], at, trust or not runner)
                if why:
                    return why
                break
            if runner and re.search(r"[\s;&|]", x) and re.search(r"cl|aude|\$", x):
                why = scan(x, at, depth + 1, trust)
                if why:
                    return why
    return None


chunks = [c for c, _ in chunks_of(stripped)]
# R17V-004: the decoded text with quoted pieces joined ('CLAUDE_CODE_'+'SIMPLE', "CLAUDE_CODE_""SIMPLE") is read too.
_dec = decode(stripped)
_joined = re.sub(r"[\"']\s*[+.]?\s*[\"']|\\(?=\w)", "", _dec)
_env = HOOKLESS_ENV.search(_dec) or HOOKLESS_ENV.search(_joined)
if re.search(r"disableallhooks", _dec, re.I) and not all(plain_read(c) for c in chunks):
    print("a command that writes or passes disableAllHooks, which switches every hook (this guard too) off")
# R18M-016: a `cd` that names no such variable starts nothing, so `cd X && git commit -m "... CLAUDE_CODE_SIMPLE ..."`
# reads as the commit alone.
elif _env and not all(plain_read(c) or (all(re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", w) for w in c) and not
                          any(HOOKLESS_ENV.match(w) for w in c))
                      or (c[0] == "cd" and not any(HOOKLESS_ENV.search(w) for w in c)) for c in chunks):
    print("a command that sets or passes %s, which starts claude with no hooks (claude --help: --bare sets "
          "CLAUDE_CODE_SIMPLE=1, --safe-mode sets CLAUDE_CODE_SAFE_MODE=1, --restricted ignores the settings files)" % _env.group(0).upper())
else:
    why = scan(cmd, cwd)
    if why:
        print(why)
PY
)
  [ -n "$HOOKOFF" ] && deny "HOOKOFF: $HOOKOFF. The guards are the only check on what an agent runs, so an agent never switches them off; Phi changes hook settings by hand (edge E4, EDGE-107, SEC-2)"
fi


# MONKEYS (round 15, V1 and V8). V1: the monitor's bearer token sits in fleet.env, which every agent reads, and Approve and
# RUN are Phi's own consent and prompt. The monitor asks for the page's confirmed session (monitor/auth.py keys_ok), and
# this deny keeps an agent from scripting the monitor: a command that reads FLEET_API_TOKEN (a plain FLEET_API_TOKEN=value
# sets it and passes) and runs an HTTP client, or an HTTP client aimed at the monitor's sign-in, send, close or logout
# routes. V8: `fleet close` sends the helper's fleet-move marker to a seat on another node, whose helper accepts it, and
# `--by` names who closed the seat. An agent's `fleet close` with --by, or aimed at a seat on another node, and any command
# that sets FLEET_SEAT_KEYS_VIA, is denied. Plain reads (grep, cat, sed -n, git diff ...) stay allowed.
# Round 16 (SEC-1, SB1-3): the r15 deny matched literal text, so /api/%61uth and /%73end, and a token read that never named
# FLEET_API_TOKEN, reached Approve. The route is now matched on the text a server reads: percent escapes (twice encoded
# too), \xHH, \uHHHH and octal escapes decoded, quoted pieces joined ('/ap'+'i/auth'), slashes collapsed, dot segments
# resolved and case folded. A read of API_TOKEN by name is a token read, also inside a plain read (echo "$FLEET_API_TOKEN"
# | xargs curl ...). A read of fleet.env, printenv, env or /proc/*/environ is one when the client sends credentials or aims
# at the monitor. A script file or an interpreter heredoc is not read: that text is data as often as code here (a
# review's own probes, a source edit), and the replay of 1762 past commands found it denied both. This deny is the agent
# half. The monitor's confirmed session (monitor/auth.py keys_ok) is the server half, and a confirm secret outside
# fleet.env closes the script-file path (vet/r16-fix/GUARD.md, note for the core lane).
# Round 16 (AG-A15-1): `fleet close` inside Claude trusts the seat's tmux FLEET_PARENT and the caller's sid
# (CLAUDE_CODE_SESSION_ID, then CLAUDE_SID). IDENT denies a tmux set-environment, setenv or -e of FLEET_PARENT, CLAUDE_SID
# or CLAUDE_CODE_SESSION_ID, and an assignment of one of them in a command that runs `fleet`.
# Round 17 (R16V-005, R16V-026): IDENT and V8 read every command the text runs: $(...), backticks, a shell's -c string
# (with the shell option table) or here-string, eval, su -c, watch, ssh and the command lines interpreter code runs. A
# write of one of the three names anywhere before a `fleet` (assignment, env, export, declare, read, printf -v) is denied,
# and so is a tmux write of one through a variable, an attached -L or an -S path that resolves to the default socket. A
# command word held in a quoted variable, $(...) or a glob that matches fleet counts as fleet. The gate reads the text
# with quotes and backslashes removed too. `fleet close` itself takes the closer's sid from Claude Code's session file
# for its Claude process (fleet_lib.closer_sid), so this deny is the second belt.
if command -v python3 >/dev/null 2>&1 && printf '%s\n%s' "$CMD" "$(printf '%s' "$CMD" | tr -d "'\"\\\\")" | grep -qiE 'API_TOK|fleet\.e|environ|/api|ap.?i|%[0-9a-f]{2}|\\x|curl|wget|http|urllib|requests|socket|fetch|websocat|wscat|/dev/tcp|(^|[^a-z])(nc|ncat|socat|xh|aria2c)([^a-z]|$)|s_client|Net::|LWP|(^|[;&|[:space:]])(bash|sh|zsh|dash|ksh|source|\.|python[0-9.]*|perl|node|ruby|php)([[:space:]]|$)|(^|[;&|[:space:]])\.{0,2}/|SEAT_KEYS_VIA|fleet[^;&|]*[[:space:]]close|[[:space:]]close([[:space:]]|$)|\$[{]?[A-Za-z_][A-Za-z0-9_]*[}]?[[:space:]]+close|FLEET_PARENT|CLAUDE_SID|CLAUDE_CODE_SESSION_ID|tv.?pair'; then
  MONKEYS=$(GUARD_PY_LIB="$GUARD_PY_LIB" MK_CMD="$CMD_NORM" python3 -I - <<'PY' 2>/dev/null
import fnmatch, os, re, shlex, socket
from urllib.parse import unquote

cmd = os.environ.get("MK_CMD", "")
CLIENT = re.compile(r"(^|[\s;&|(`$])(curl|wget|xh|https?|httpie|nc|ncat|socat|openssl\s+s_client|aria2c)(\s|$)|"
                    r"urllib|requests\.|httpx|http\.client|aiohttp|fetch\(|socket\.|Net::HTTP|LWP::|/dev/tcp/|"
                    r"websocat|wscat|websockets|websocket\b|WebSocket\(")  # round 17: a websocket client with the token
# A read by name of the token counts with any client. A read of the file that holds it (fleet.env, the environment)
# counts with a client that sends credentials or aims at the monitor: `grep OLLAMA ~/.fleet/fleet.env; curl :11434/...`
# stays allowed (vet/r16-fix/GUARD.md replay).
TOKEN_NAME = re.compile(r"API_TOK(?![A-Za-z_]*=)", re.I)
TOKEN_FILE = re.compile(r"fleet\.e(nv|[?*\[])|printenv|/environ\b|(^|[\s;&|(])(env|set)(\s*[|>;&]|\s*$)", re.I)
AUTHED = re.compile(r"(?i:authoriz|bearer|cookie|headers\s*=)|(^|\s)-[bcH]\s|--header|--cookie")
MONITOR = re.compile(r":8788\b|\.ts\.net\b|/api/(state|events|sessions|workflows|auth|logout)\b", re.I)
ROUTE = re.compile(r"/api/(auth|logout)\b|/api/sessions/\S*/(send|close)\b|/api/sessions(\s|$|['\"?])", re.I)
IDV = r"(FLEET_PARENT|CLAUDE_SID|CLAUDE_CODE_SESSION_ID)"
READ = {"grep", "egrep", "fgrep", "rg", "cat", "head", "tail", "less", "wc", "ls", "git", "diff", "sed", "awk", "jq", "echo", "printf"}


def decoded(t):
    """SEC-1: the text a URL path decoder, a shell's printf or a string literal gives: escapes decoded, quoted pieces
    joined, slashes collapsed, dot segments resolved. The regexes fold case."""
    for _ in range(4):
        u = unquote(t)
        if u == t:
            break
        t = u
    t = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), t)
    t = re.sub(r"\\x([0-9a-fA-F]{2})", lambda m: chr(int(m.group(1), 16)), t)
    t = re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), t)
    t = re.sub(r"[\"']\s*\+\s*[\"']|[\"']{2}", "", t)
    t = re.sub(r"(?<!:)/{2,}", "/", t)
    while True:
        u = re.sub(r"/\.(?=/|\s|$)", "", re.sub(r"/[^/\s.][^/\s]*/\.\.(?=/|\s|$)", "", t))
        if u == t:
            break
        t = u
    return t


SHELLS = {"bash", "sh", "zsh", "dash", "ksh"}
INTERP = re.compile(r"^(python[0-9.]*|perl|node|ruby|php|awk|gawk|mawk|nawk)$")
exec(os.environ["GUARD_PY_LIB"])  # SH_VAL, LIT, CALL, BARE, _close_paren, call_args, arg_lits (R17M-002)
WRAP = {"env", "nohup", "timeout", "nice", "exec", "command", "builtin", "sudo", "doas", "setsid", "xargs", "stdbuf", "time",
        "ionice", "chrt", "taskset", "unbuffer", "caffeinate", "strace", "ltrace"}
VALOPT = {"-u", "-C", "-n", "-k", "-s", "-I", "-P", "-L", "-d", "-g", "-a", "-o", "-p", "--unset", "--chdir", "--signal",
          "--kill-after", "--adjustment", "--user", "--group", "--max-args", "--max-procs", "--delimiter"}
ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*\+?=")
# R17M-025: commands that only name a path, so an argument named fleet there runs nothing.
PATHONLY = {"mkdir", "rmdir", "cp", "mv", "rm", "ln", "chmod", "chown", "touch", "stat", "file", "readlink", "realpath",
            "du", "tree", "test", "[", "cd", "pushd", "basename", "dirname", "install", "ls", "cat", "grep", "rg", "wc"}


def strip_subs(text):
    """$(...) and backtick spans outside single quotes: the text with each replaced by the word __SUB__, and the
    commands inside, which run too (R16V-005)."""
    out, inner, i, q = [], [], 0, None
    while i < len(text):
        c = text[i]
        if q == "'":
            out.append(c)
            q = None if c == "'" else q
            i += 1
        elif c == "\\" and i + 1 < len(text):
            out.append(text[i:i + 2])
            i += 2
        elif c == "'" and q is None:
            q = "'"
            out.append(c)
            i += 1
        elif c == '"':
            q = None if q == '"' else '"'
            out.append(c)
            i += 1
        elif (text.startswith("$(", i) and not text.startswith("$((", i)) or (q is None and text[i:i + 2] in ("<(", ">(")):
            j = sub_end(text, i + 2)
            inner.append(text[i + 2:j - 1])
            out.append("__SUB__" if c == "$" else " __SUB__")
            i = j
        elif c == "`":
            j = text.find("`", i + 1)
            j = len(text) if j < 0 else j
            inner.append(text[i + 1:j])
            out.append("__SUB__")
            i = j + 1
        else:
            out.append(c)
            i += 1
    return "".join(out), inner


def peel(c):
    """The words from the command word on, once assignments and wrappers (env, nohup, timeout, xargs, sudo ...) with
    their options are peeled. `command -v` only looks a name up, so it stays."""
    w = list(c)
    while w and (ASSIGN.match(w[0]) or os.path.basename(w[0]) in WRAP):
        if os.path.basename(w[0]) == "command" and len(w) > 1 and w[1] in ("-v", "-V"):
            return w
        w = w[1:]
        while w and w[0].startswith("-") and not ASSIGN.match(w[0]):
            w = w[2:] if w[0] in VALOPT else w[1:]
        while w and re.match(r"^[0-9.]+[smhd]?$", w[0]):
            w = w[1:]
    return w


def shell_code(args):
    """R16V-002 table: a shell's -c string, the first operand after its options (-o and -O take a value)."""
    plain = [x for x in args if not re.match(r"^([0-9]*[<>]|&>)", x)]
    k, cflag = 0, False
    while k < len(plain):
        x = plain[k]
        if x in ("--", "-"):
            k += 1
            break
        if x in SH_VAL:
            k += 2
            continue
        if x.startswith("--"):
            k += 1
            continue
        if re.fullmatch(r"[-+][A-Za-z]+", x):
            cflag = cflag or (x[0] == "-" and "c" in x)
            k += 2 if re.search(r"[oO]", x[1:]) else 1
            continue
        break
    return plain[k] if cflag and k < len(plain) else None


def deep(text, depth=0):
    """R16V-005: every simple command this text runs: its own, those in $(...) and backticks, a shell's -c string or
    here-string, eval's words, su -c, watch, an ssh command line, and the command lines interpreter code runs (each
    string literal with a space, and the literals together as one argv for the list form)."""
    text, inner = strip_subs(text)
    out = []
    for s in inner:
        out += deep(s, depth + 1)
    for c in chunks_of(text):
        out.append(c)
        w = peel(c)
        envs = [c[j + 1] if x in ("-S", "--split-string") else x.split("=", 1)[-1] if x.startswith("--split-string=") else x[2:]
                for j, x in enumerate(c[:-1] + [""]) if "env" in map(os.path.basename, c[:j]) and
                (x in ("-S", "--split-string") and j + 1 < len(c) or x.startswith("--split-string=") or (x.startswith("-S") and len(x) > 2))]
        if depth < 5:
            for s in envs:
                out += deep(s, depth + 1)
        if depth >= 5 or not w:
            continue
        b, sub = os.path.basename(w[0]), []
        if b in SHELLS:
            code = shell_code(w[1:])
            sub += [code] if code is not None else []
            sub += [x[3:] for x in w[1:] if x.startswith("<<<") and len(x) > 3]
            sub += [w[j + 1] for j, x in enumerate(w[:-1]) if x == "<<<"]
        elif b == "eval":
            sub.append(" ".join(w[1:]))
        elif b in ("su", "runuser", "flock", "script"):
            sub += [w[j + 1] for j, x in enumerate(w[:-1]) if x in ("-c", "--command") or re.fullmatch(r"-[a-zA-Z]*c", x)]
        elif b == "watch":
            sub.append(" ".join(x for x in w[1:] if not x.startswith("-")))
        elif b == "ssh":
            k = 1
            while k < len(w) and w[k].startswith("-"):
                k += 2 if len(w[k]) == 2 and w[k][1] in "bcDEeFIiJLlmOopQRSWw" else 1
            if k + 1 < len(w):
                sub.append(" ".join(w[k + 1:]))
        elif INTERP.match(b):
            if "awk" in b:
                code = next((x for x in w[1:] if not x.startswith("-")), None)
            else:
                code = next((w[j + 1] for j, x in enumerate(w[1:-1], 1) if re.match(r"^-[a-zA-Z]*[ceEr]$", x) or x in ("--eval", "-p")), None)
            for r in call_args(code or "", b in ("perl", "ruby")):
                lits = arg_lits(r)
                sub += [t for t in lits if re.search(r"\s", t.strip())]
                if lits and not re.search(r"\s", lits[0].strip()):
                    out.append([t.strip() for t in lits])  # the list form: ['fleet', 'close', 'x@hub']
        for s in sub:
            out += deep(s, depth + 1)
    return out


def ident_write(c):
    """AG-A15-1, R16V-005: the chunk writes FLEET_PARENT, CLAUDE_SID or CLAUDE_CODE_SESSION_ID into the shell or a
    child's environment: an assignment before the command word (env's NAME=value too), export, declare, typeset, local
    or readonly of one, read or mapfile into one, or printf -v one."""
    k = 0
    while k < len(c) and (ASSIGN.match(c[k]) or os.path.basename(c[k]) in WRAP or c[k].startswith("-")):
        if re.match(r"^" + IDV + r"\+?=", c[k]):
            return True
        k += 1
    if k >= len(c):
        return False
    b, args = os.path.basename(c[k]), c[k + 1:]
    if b in ("export", "declare", "typeset", "local", "readonly"):
        return any(re.match(r"^" + IDV + r"(\+?=|$)", x) for x in args)
    if b in ("read", "mapfile", "readarray"):
        return any(re.fullmatch(IDV, x) for x in args)
    if b == "printf":
        return any(x == "-v" and j + 1 < len(args) and re.fullmatch(IDV, args[j + 1]) for j, x in enumerate(args))
    return False


def tmux_write(w, assigned):
    """A tmux environment write of FLEET_PARENT, CLAUDE_SID or CLAUDE_CODE_SESSION_ID on the seats' server (the default
    socket: no -L, -L default, or -S on a path that resolves to .../default). A private test server holds no seat."""
    sock, k = "default", 1
    while k < len(w) and w[k].startswith("-"):
        x = w[k]
        if x[:2] in ("-L", "-S"):
            v = x[2:] or (w[k + 1] if k + 1 < len(w) else "")
            k += 1 if x[2:] else 2
            if x[:2] == "-L":
                sock = v
            else:
                p = os.path.normpath(v)
                sock = "default" if (p.endswith("/default") or os.path.realpath(p).endswith("/default")) else "private"
        else:
            k += 2 if x in ("-f", "-T") else 1
    rest = " ".join(re.sub(r"\$\{?([A-Za-z_][A-Za-z0-9_]*)\}?", lambda m: assigned.get(m.group(1), m.group(0)), x) for x in w[k:])
    return sock == "default" and bool(re.search(r"(^|[\s;])(set-?e[a-z-]*|setenv)\b[^;]*?\b" + IDV + r"\b", rest) or
                                      re.search(r"(^|\s)-e\s*" + IDV + "=", rest))


def chunks_of(text):
    try:
        lx = shlex.shlex(text.replace("\\\n", " "), posix=True, punctuation_chars=";&|()\n")
        lx.whitespace, lx.commenters, lx.whitespace_split = " \t\r", "", True
        toks = list(lx)
    except ValueError:
        toks = re.findall(r"[;&|()\n]+|[^ \t\r;&|()\n]+", re.sub(r"[\"']", "", text))
    out, cur = [], []
    for t in toks + [";"]:
        if t and set(t) <= set(";&|()\n"):  # round 18: an empty word ("") is a word, not a separator
            if cur:
                out.append(cur)
            cur = []
        else:
            cur.append(t)
    return out


def plain_read(c):
    b = os.path.basename(c[0])
    if b not in READ or any(re.match(r"^[0-9]*(>>?|>\||&>)", w) or w == "tee" for w in c):
        return False
    if b == "sed":
        return not any(w.startswith("-i") or w == "--in-place" for w in c[1:])
    if b == "git":
        return not any(w in ("apply", "am", "checkout", "restore", "stash") for w in c[1:3])
    return True


def this_host():
    h = os.environ.get("FLEET_HOST", "")
    if not h:
        try:
            for line in open(os.path.join(os.path.expanduser("~"), ".fleet", "fleet.env"), encoding="utf-8", errors="replace"):
                k, sep, v = line.strip().partition("=")
                if sep and k.replace("export ", "").strip() == "FLEET_HOST":
                    h = v.strip().strip("'\"")
        except OSError:
            pass
    return (h or socket.gethostname().split(".")[0]).strip().lower()


chunks = chunks_of(cmd)
acting = [c for c in chunks if not plain_read(c)]
text = decoded(" ".join(" ".join(c) for c in acting))
alltext = decoded(" ".join(" ".join(c) for c in chunks))
# R16V-005: IDENT and V8 read every command the text runs (deep), not only its top-level chunks.
every = deep(cmd)
assigned = {}
for c in every:
    for w in c:
        m = re.fullmatch(r"([A-Za-z_][A-Za-z0-9_]*)=(.*)", w)
        if not m:
            break
        assigned[m.group(1)] = m.group(2).strip("'\"")


def word(w):
    """The command a word names. A variable set earlier in the command is put in. A variable it never sets, a $(...) or
    backtick, and a glob that matches fleet count as fleet, so a forged close fails closed (SEC-3, R16V-005)."""
    m = re.fullmatch(r"\$\{?([A-Za-z_][A-Za-z0-9_]*)\}?", w)
    if m:  # R17M-025: a variable the environment holds is that value ($PY -V), and an unknown one counts as fleet
        return os.path.basename(assigned.get(m.group(1), os.environ.get(m.group(1)) or "fleet"))
    if "$" in w and "__SUB__" not in w and "`" not in w and not ASSIGN.match(w):  # $HOME/x is that path
        names = re.findall(r"\$\{?([A-Za-z_][A-Za-z0-9_]*)\}?", w)
        if names and all(n in assigned or os.environ.get(n) for n in names) and not re.search(r"\$(?![A-Za-z_{])|\$\{[^}]*[^A-Za-z0-9_}]", w):
            w = re.sub(r"\$\{?([A-Za-z_][A-Za-z0-9_]*)\}?", lambda k: assigned.get(k.group(1), os.environ.get(k.group(1), "")), w)
    if ("$" in w or "__SUB__" in w or "`" in w) and not ASSIGN.match(w):
        return "fleet"
    b = os.path.basename(w)
    return "fleet" if re.search(r"[*?\[]", b) and fnmatch.fnmatchcase("fleet", b) else b


def ident():
    tainted = False
    for c in every:
        tainted = tainted or ident_write(c)
        w = peel(c)
        if not w or plain_read(w):
            continue
        if os.path.basename(w[0]) == "tmux" and tmux_write(w, assigned):
            return ("IDENT: a tmux environment write of FLEET_PARENT, CLAUDE_SID or CLAUDE_CODE_SESSION_ID. `fleet close` "
                    "reads the seat's FLEET_PARENT as proof of who launched it, so an agent never sets it (AG-A15-1)")
        # R17M-025: an argument named fleet counts only under a command that may run its arguments (sh, python,
        # find, parallel ...), not under one that only names a path (mkdir -p tools/fleet, cp x tools/fleet)
        if tainted and (word(w[0]) == "fleet" or (os.path.basename(w[0]) not in PATHONLY and
                                                  any(os.path.basename(x) == "fleet" for x in w))):
            return ("IDENT: it sets FLEET_PARENT, CLAUDE_SID or CLAUDE_CODE_SESSION_ID for `fleet`, which reads the caller's "
                    "sid from them, so the close or send would run under another session's name (AG-A15-1, R16V-005)")
    return None


def tv_pair():
    """R17M-019: a run of fleet tv-pair in any string the command runs: `fleet tv-pair`, `fleet-tv-pair` by any path, a
    variable or $(...) command word before tv-pair, or a shell or interpreter that runs either. A path that only names
    the file (sed -i, cp, a test file, bash -n) runs nothing, and --dry-run and --help post nothing."""
    for c in every:
        w = peel(c)
        if not w or plain_read(w) or any(x in ("--dry-run", "--help", "-h") for x in w):
            continue
        k = 0
        if os.path.basename(w[0]) in SHELLS and "-n" in w[1:]:
            continue  # bash -n only parses the file
        if os.path.basename(w[0]) in SHELLS or INTERP.match(os.path.basename(w[0])):
            k = next((j for j, x in enumerate(w[1:], 1) if not x.startswith("-")), len(w))
        if k >= len(w):
            continue
        b = word(w[k]) if k == 0 else os.path.basename(w[k])
        if b == "fleet-tv-pair" or (b == "fleet" and "tv-pair" in w[k + 1:k + 3]):
            return True
    return False


why_ident = ident()
if why_ident:
    print(why_ident)
elif CLIENT.search(text) and (TOKEN_NAME.search(alltext) or (TOKEN_FILE.search(alltext) and (AUTHED.search(text) or MONITOR.search(text)))):
    print("V1: it reads FLEET_API_TOKEN and runs an HTTP client. The token is for the fleet's own tools, and the monitor's "
          "keys are Phi's own consent, so an agent never scripts the monitor with it")
elif CLIENT.search(text) and ROUTE.search(text):
    print("V1: an HTTP client aimed at the monitor's sign-in, send or close route. Those routes are Phi's hands in the "
          "monitor page; a worker reports with `fleet send <sid>@<host>` or `fleet report`")
elif re.search(r"SEAT_KEYS_VIA", text):
    print("V8: it sets FLEET_SEAT_KEYS_VIA, the marker only the fleet's own `fleet move` sends to another node's helper")
elif tv_pair():
    print("TVPAIR: `fleet tv-pair` approves a pending Moonlight pairing, which is remote control of the hub's Windows "
          "desktop, so only Phi runs it. `--dry-run` and `--help` post nothing and stay allowed (R17M-019)")
else:
    here = this_host()
    for c in every:
        if plain_read(c):
            continue
        b = [word(w) for w in c]
        i = next((k for k, x in enumerate(b) if x == "fleet" and k + 1 < len(c) and c[k + 1] == "close"), None)
        if i is None:
            continue
        args = c[i + 2:]
        if any(a == "--by" or a.startswith("--by=") for a in args):
            print("V8: `fleet close --by` names who closed the seat in maintenance.log and session.close; an agent's close "
                  "is recorded as its own")
            break
        far = [a for a in args if "@" in a and not a.startswith("-") and a.rsplit("@", 1)[1].lower() not in (here, "local", "localhost")]
        if far:
            print("V8: `fleet close %s` closes a seat on another node, where the helper takes the fleet-move marker as the "
                  "fleet's own call. Close a seat on its own node, or ask Phi" % far[0])
            break
PY
)
  [ -n "$MONKEYS" ] && deny "MONKEYS: $MONKEYS (round 15, round 16)"
fi

# ============================================================
# ============================================================
# PHBUI-PERSONAL-REPO-ALLOWLIST-MARKER
# Loosens exactly six git verb families (push incl. main, pull,
# checkout/switch, merge/rebase, commit, stash) for the user's own
# personal repos. The set of repos comes from an extended regex matched against
# `git remote get-url origin`. The regex is read from GESTALT_PERSONAL_REPO_RE, or else from the
# first line of the file $GESTALT_DIR/.personal-repos. With neither, the default never matches,
# so no repo is loosened.
# All other guards (system destroyers, deploy/infra, other repos, and
# destructive-but-unlisted git ops like reset --hard / clean -f /
# push --force / branch -D) are untouched.
# ============================================================
PHBUI_REPO=0
# PHBUI-ANY-GIT: consider any git verb in the line (covers `cd <dir> && git …`), not only a leading one
if echo "$CMD_NORM" | grep -qE '(^|&&|;|\|)\s*git\s'; then
  _PHBUI_CWD_JSON=$(jq -r '.cwd // empty' <<< "$INPUT")
  _PHBUI_C_DIR=$(echo "$CMD_NORM" | sed -n 's/.*git[[:space:]]\+-C[[:space:]]\+\([^[:space:]]\+\).*/\1/p')
  # PHBUI-CD-PREFIX: a leading `cd <dir> &&` names the repo too (expand ~ and $HOME)
  _PHBUI_CD_DIR=$(echo "$CMD_NORM" | sed -n 's/^[[:space:]]*cd[[:space:]]\+\([^[:space:];&]\+\)[[:space:]]*&&.*/\1/p' | sed "s#^~#$HOME#; s#^\$HOME#$HOME#")
  _PHBUI_REPO_DIR="${_PHBUI_C_DIR:-${_PHBUI_CD_DIR:-${_PHBUI_CWD_JSON:-$PWD}}}"
  _PHBUI_ORIGIN=$(git -C "$_PHBUI_REPO_DIR" remote get-url origin 2>/dev/null)
  _PHBUI_ORIGIN_RE="${GESTALT_PERSONAL_REPO_RE:-}"
  if [ -z "$_PHBUI_ORIGIN_RE" ]; then
    _PHBUI_CFG="${GESTALT_DIR:-$(cd "$(dirname "$(readlink -f "$0")")/../.." && pwd)}/.personal-repos"
    [ -r "$_PHBUI_CFG" ] && IFS= read -r _PHBUI_ORIGIN_RE < "$_PHBUI_CFG"
  fi
  # 'x^x' cannot match: a caret in the middle of an ERE is an anchor.
  _PHBUI_ORIGIN_RE="${_PHBUI_ORIGIN_RE:-x^x}"
  if echo "$_PHBUI_ORIGIN" | grep -qE "$_PHBUI_ORIGIN_RE"; then
    PHBUI_REPO=1
  fi
fi

log_allow_phbui() { _log_line "ALLOWED(phbui-personal-repo)" "$1"; }

# PROTECTED BRANCHES — checked before everything else
# Never push to main/master. No exceptions. Use a PR.
# ============================================================

if echo "$CMD_NORM" | grep -qE '\bgit\s+push\b[^|;&]*([[:space:]:]|refs/heads/)(main|master)([[:space:]]|$)'; then
  if [ "$PHBUI_REPO" = "1" ]; then
    log_allow_phbui "push-to-main/master (phbui personal repo)"
  else
    deny "Pushing to main/master is forbidden. Use a feature branch and open a PR"
  fi
fi

# ============================================================
# ALLOWLIST — checked first, these patterns are always safe
# ============================================================

# Safe git patterns
echo "$CMD_NORM" | grep -qE '^git\s+checkout\s+(-b|--orphan)\s' && exit 0
echo "$CMD_NORM" | grep -qE '^git\s+restore\s+--staged\b' && exit 0
echo "$CMD_NORM" | grep -qE '^git\s+clean\s+[a-z-]*(-n|--dry-run)' && exit 0
# --force-with-lease has no early exit here (r24). The --force rules in TIER 2 do not match it, so a lease push passes there,
# while a bare --force beside it, or a denied command later on the same line, is still judged.

# Safe rm targets
echo "$CMD_NORM" | grep -qE '^rm\s+.*\s/tmp/' && exit 0
echo "$CMD_NORM" | grep -qE '^rm\s+.*\s/var/tmp/' && exit 0

# ============================================================
# TIER 1 — System destroyers (hard block)
# ============================================================

echo "$CMD_SCAN" | grep -qE 'rm\s+(-[a-zA-Z]*[rf][a-zA-Z]*[rf][a-zA-Z]*|--recursive|--force|-r\s+-f|-f\s+-r)\s+(/|/\*|/(home|etc|usr|var|bin|boot|lib|lib64|opt|root|sbin|sys|proc|dev|srv|mnt|media|Users)/?\*?)(\s|$)' && deny "rm -rf with root path — catastrophic filesystem deletion"
# The root-path line above requires a literal leading /, so `rm -rf ~`, $HOME, `.` and `..`
# all sailed past it. Additive: nothing previously denied becomes allowed, and a trailing
# path (~/Downloads, ./build) stays permitted.
echo "$CMD_SCAN" | grep -qE 'rm\s+(-[a-zA-Z]*[rf][a-zA-Z]*[rf][a-zA-Z]*|--recursive|--force|-r\s+-f|-f\s+-r)\s+(~|\$HOME|\$\{HOME\})/?(\s|$)' && deny "rm -rf on the home directory — catastrophic data loss"
echo "$CMD_SCAN" | grep -qE 'rm\s+(-[a-zA-Z]*[rf][a-zA-Z]*[rf][a-zA-Z]*|--recursive|--force|-r\s+-f|-f\s+-r)\s+\.\.?/?(\s|$)' && deny "rm -rf on the current/parent directory — use an explicit path"
echo "$CMD_NORM" | grep -qE '\bmkfs\.' && deny "mkfs — filesystem format would destroy data"
echo "$CMD_NORM" | grep -qE '\bdd\s+.*if=.*of=/dev/' && deny "dd to device — raw disk write"
echo "$CMD_NORM" | grep -qE ':\(\)\s*\{.*:\|:' && deny "Fork bomb detected"
# The shell word must end at a space, separator or end of line, so `| sha256sum` and `| shasum` pass.
echo "$CMD_NORM" | grep -qE '\bchmod\s+(-R\s+)?777\s+/' && deny "chmod 777 on root path — destroys file permissions"
echo "$CMD_NORM" | grep -qE '>\s*/dev/(sd[a-z]|nvme[0-9])' && deny "Raw device write — would destroy disk data"

# ============================================================
# TIER 2 — Destructive git (block, suggest alternatives)
# ============================================================

echo "$CMD_NORM" | grep -qE '\bgit\s+reset\s+--hard' && deny "git reset --hard destroys uncommitted changes. Use 'git stash' first"
echo "$CMD_NORM" | grep -qE '\bgit\s+reset\s+--merge' && deny "git reset --merge can lose uncommitted changes"
echo "$CMD_NORM" | grep -qE '\bgit\s+clean\s+(-[a-zA-Z]*f[a-zA-Z]*|--force)' && deny "git clean -f permanently removes untracked files. Use 'git clean -n' to preview first"
# Scoped to the push's own argument list ([^|;&]*): the old `.*` ran past `&&` and read a later
# `git branch -f` as the push's flag (false positive on a plain refspec push, 2026-10-13).
echo "$CMD_NORM" | grep -qE '\bgit\s+push\s+[^|;&]*--force([^-_[:alnum:]]|$)' && deny "git push --force can destroy remote history. Use --force-with-lease"
echo "$CMD_NORM" | grep -qE '\bgit\s+push\b[^|;&]*\s-[a-zA-Z]*f[a-zA-Z]*(\s|$)' && deny "git push -f can destroy remote history. Use --force-with-lease"
echo "$CMD_NORM" | grep -qE '\bgit\s+branch\s+-D\s' && deny "git branch -D force-deletes without merge check. Use -d for safety"
if echo "$CMD_NORM" | grep -qE '\bgit\s+stash\s+(drop|clear)\b'; then
  if [ "$PHBUI_REPO" = "1" ]; then
    log_allow_phbui "git stash drop/clear (phbui personal repo)"
  else
    deny "git stash drop/clear permanently deletes stashed work"
  fi
fi
if echo "$CMD_NORM" | grep -qE '\bgit\s+checkout\s+--\s'; then
  if [ "$PHBUI_REPO" = "1" ]; then
    log_allow_phbui "git checkout -- (phbui personal repo)"
  else
    deny "git checkout -- discards uncommitted changes. Use 'git stash' first"
  fi
fi
echo "$CMD_NORM" | grep -qE '\bgit\s+restore\s+[^-]' && deny "git restore discards working tree changes. Use 'git stash' or 'git restore --staged'"

# ============================================================
# TIER 4 — Deploy/infra commands (block)
# ============================================================

echo "$CMD_SCAN" | grep -qE '\btask\s+.*deploy' && deny "Deploy task blocked — production deployment requires manual execution"
echo "$CMD_SCAN" | grep -qE '\btask\s+.*migrate' && deny "Migration task blocked — database migrations require manual execution"
echo "$CMD_SCAN" | grep -qE '\btask\s+secrets:' && deny "Secrets task blocked — credential operations require manual execution"
echo "$CMD_SCAN" | grep -qE '\bkubectl\s+delete\b' && deny "kubectl delete blocked — resource deletion requires manual execution"
echo "$CMD_SCAN" | grep -qE '\bkubectl\s+apply\b.*prod' && deny "kubectl apply to prod blocked — production changes require manual execution"
echo "$CMD_SCAN" | grep -qE '\bsupabase\s+db\s+push' && deny "supabase db push blocked — database push requires manual execution"
echo "$CMD_SCAN" | grep -qE '\bsupabase\s+migration' && deny "supabase migration blocked — migrations require manual execution"
echo "$CMD_SCAN" | grep -qE '\bterraform\s+destroy' && deny "terraform destroy blocked — infrastructure destruction requires manual execution"
echo "$CMD_SCAN" | grep -qE '\bterraform\s+apply' && deny "terraform apply blocked — infrastructure changes require manual execution"
echo "$CMD_SCAN" | grep -qE '\bdocker\s+system\s+prune' && deny "docker system prune blocked — container cleanup requires manual execution"



exit 0
