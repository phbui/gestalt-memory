#!/usr/bin/env bash
# PreToolUse hook for Write|Edit tools — Tier 3
# Blocks access to sensitive files: credentials, keys, secrets, env files.

INPUT=$(cat)
FILE_PATH=$(jq -r '.tool_input.file_path // empty' <<< "$INPUT")
[ -z "$FILE_PATH" ] && exit 0

deny() {
  jq -n --arg reason "BLOCKED by safety-guard-files: $1. Ask the user to modify this file manually." \
    '{hookSpecificOutput:{hookEventName:"PreToolUse",permissionDecision:"deny",permissionDecisionReason:$reason}}'
  exit 0
}

# HOOKOFF (round 14, edge E4, EDGE-107): disableAllHooks in a Claude Code settings file switches every hook off, this
# guard and the Bash guard included. An Edit or Write that puts it into settings.json, settings.local.json or
# managed-settings.json is denied; Phi changes hook settings by hand.
# Round 16 (SB2-5): the r15 check grepped the added text for the literal word, so a JSON escape (disableAllHooks)
# or two edits that each held half the word passed. The check now builds the file the edit leaves (Write content, or the
# current file with each Edit or MultiEdit replacement applied). It denies when the added text names the word (\uXXXX
# escapes decoded, any case), or the file left sets it true, or that file is no JSON and names it. A file name in another
# case (Settings.JSON) counts too. A python3 crash prints nothing, which denies (fail closed).
if echo "$FILE_PATH" | grep -qiE '(^|/)(managed-)?settings(\.local)?\.json$'; then
  if command -v python3 >/dev/null 2>&1; then
    _hk_left=$(HK_INPUT="$INPUT" python3 -I - <<'PY' 2>/dev/null
import json, os, re

d = json.loads(os.environ.get("HK_INPUT") or "{}")
ti = d.get("tool_input") or {}
path = ti.get("file_path") or ""
try:
    with open(path, encoding="utf-8", errors="replace") as f:
        text = f.read()
except OSError:
    text = ""
added = []
if ti.get("content") is not None:
    text = str(ti["content"])
    added.append(text)
edits = list(ti.get("edits") or [])
if ti.get("new_string") is not None:
    edits.insert(0, ti)
for e in edits:
    old, new = str(e.get("old_string") or ""), str(e.get("new_string") or "")
    added.append(new)
    if old and old in text:
        text = text.replace(old, new) if e.get("replace_all") else text.replace(old, new, 1)
    else:
        text = text + "\n" + new
def dec(t):
    return re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), t)


def env_set(v):
    """R18M-016: a hookless-mode variable counts as set unless its value is one of the unset spellings, as a false
    disableAllHooks does not count. An added line that names it still denies (the `added` check below)."""
    return not (v is None or v is False or v == 0 or (isinstance(v, str) and v.strip().lower() in ("", "0", "false", "no", "off")))


def truthy_key(o):
    if isinstance(o, dict):
        return any((k.lower() == "disableallhooks" and bool(v)) or re.fullmatch(OFF, k, re.I) is not None and k.lower() != "disableallhooks"
                   and env_set(v) or truthy_key(v) for k, v in o.items())
    return isinstance(o, list) and any(truthy_key(v) for v in o)


# Round 18 (R17V-004): an env block that sets CLAUDE_CODE_SIMPLE, CLAUDE_CODE_SAFE_MODE or CLAUDE_CODE_RESTRICTED, the
# variables --bare, --safe-mode and --restricted set, counts as switching the hooks off too.
OFF = r"disableallhooks|claude_code_(simple|safe_mode|restricted)\b"
hit = any(re.search(OFF, dec(a), re.I) for a in added)
try:
    hit = hit or truthy_key(json.loads(text))
except ValueError:
    hit = hit or re.search(OFF, dec(text), re.I) is not None
print("HIT" if hit else "OK")
PY
)
  else
    _hk_left=$(jq -r '[.tool_input.content, .tool_input.new_string, (.tool_input.edits // [] | .[].new_string)] | map(select(. != null)) | join("\n")' <<< "$INPUT" | grep -qiE 'disable.{0,6}llHooks|CLAUDE_CODE_(SIMPLE|SAFE_MODE|RESTRICTED)' && echo HIT || echo OK)
  fi
  [ "$_hk_left" != "OK" ] && deny "HOOKOFF: the settings file this edit leaves holds disableAllHooks or a hookless-mode variable (CLAUDE_CODE_SIMPLE, CLAUDE_CODE_SAFE_MODE, CLAUDE_CODE_RESTRICTED), which switches every hook off (edge E4, EDGE-107, SB2-5, R17V-004)"
fi

# SESSIONFILE (round 17 GUARD.md residual; round 18, R17M-036): fleet close takes the closer's session id from Claude
# Code's own session file for its Claude process (fleet_lib.closer_sid reads the fixed path <config dir>/sessions/<pid>.json
# with read_session_file), so an agent never writes one. The folder is ~/.claude/sessions and CLAUDE_CONFIG_DIR's sessions folder. The path is read
# with . and .. resolved and links followed (realpath -m), and this runs before the /tmp allowlist, because
# CLAUDE_CONFIG_DIR may sit under /tmp.
_sf_real=$(realpath -m -- "$FILE_PATH" 2>/dev/null || printf '%s' "$FILE_PATH")
for _sf_dir in "$HOME/.claude/sessions" ${CLAUDE_CONFIG_DIR:+"$CLAUDE_CONFIG_DIR/sessions"}; do
  _sf_dir=$(realpath -m -- "$_sf_dir" 2>/dev/null || printf '%s' "$_sf_dir")
  case "$_sf_real/" in
    "$_sf_dir"/*) deny "SESSIONFILE: Claude Code's own session file ($_sf_dir), which fleet close trusts for the closer's session id" ;;
  esac
done
# MONCODE (round 18 gates, R17M-018): the installed monitor's code, ~/.fleet/monitor or $FLEET_DIR/monitor, by its real
# path. An edit there could drop the keys_ok check, and the unit's Restart=always runs the edited code. Phi's installer
# copies tools/fleet/monitor there.
for _mc_dir in "$HOME/.fleet/monitor" ${FLEET_DIR:+"$FLEET_DIR/monitor"}; do
  _mc_dir=$(realpath -m -- "$_mc_dir" 2>/dev/null || printf '%s' "$_mc_dir")
  case "$_sf_real/" in
    "$_mc_dir"/*) deny "MONCODE: the installed monitor's code ($_mc_dir). An edit there could drop the keys_ok check, and Restart=always runs it. Change tools/fleet/monitor in the repo and let install-fleet.sh copy it (R17M-018)" ;;
  esac
done

# ============================================================
# ALLOWLIST — safe patterns that look sensitive but aren't
# ============================================================

echo "$FILE_PATH" | grep -qE '\.env\.(example|sample|template|test)$' && exit 0
echo "$FILE_PATH" | grep -qE '^/tmp/' && exit 0
echo "$FILE_PATH" | grep -qE '^/var/tmp/' && exit 0

# ============================================================
# DENYLIST — sensitive file patterns
# ============================================================

# SESSIONFILE by name too, for a ~/.claude/sessions spelling under another home (the realpath check above).
echo "$FILE_PATH" | grep -qE '(^|/)\.claude/+sessions/' && deny "SESSIONFILE: Claude Code's own session file, which fleet close trusts for the closer's session id"

# Cryptographic keys and certificates
echo "$FILE_PATH" | grep -qE '\.(pem|key|p12|pfx|ppk)$' && deny "Cryptographic key/certificate file"

# Encrypted secrets (workspace pattern: *.secret.enc.*)
echo "$FILE_PATH" | grep -qE '\.secret\.enc\.' && deny "Encrypted secrets file"

# Environment files with credentials
echo "$FILE_PATH" | grep -qE '\.envrc$' && deny ".envrc file (may contain AWS vault credentials)"
echo "$FILE_PATH" | grep -qE '(^|/)\.env$' && deny ".env file (likely contains API keys, DB URLs, or secrets)"

# Named credential files
echo "$FILE_PATH" | grep -qE '(^|/)(credentials|secrets)\.(json|yaml|yml|toml)$' && deny "Credentials/secrets file"

# AWS
echo "$FILE_PATH" | grep -qE '\.aws/(credentials|config)$' && deny "AWS credentials file"

# Kubernetes
echo "$FILE_PATH" | grep -qE '\.kube/config$' && deny "Kubernetes config file"

# SSH
echo "$FILE_PATH" | grep -qE '\.ssh/(id_rsa|id_ed25519|id_ecdsa|id_dsa|authorized_keys)$' && deny "SSH key/config file"

# Package manager auth
echo "$FILE_PATH" | grep -qE '\.(netrc|npmrc|pypirc|pgpass)$' && deny "Package manager auth file"

# GPG
echo "$FILE_PATH" | grep -qE '\.gnupg/' && deny "GPG keyring directory"

exit 0
