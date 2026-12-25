#!/usr/bin/env bash
# One JSONL line per Skill tool call (PostToolUse, matcher Skill) and per typed slash command
# (UserPromptSubmit with a leading "/"), appended to ~/.fleet/usage/skills.jsonl.
# Records the skill name only. The prompt text and the skill arguments are never written.
# Dry run: echo '{"hook_event_name":"UserPromptSubmit","prompt":"/fix x","session_id":"s"}' | FLEET_USAGE_DIR=/tmp/u skill-usage-log.sh
INPUT=$(cat)
DIR="${FLEET_USAGE_DIR:-$HOME/.fleet/usage}"
LINE=$(jq -c --arg host "$(hostname -s 2>/dev/null)" '
  (.hook_event_name // "") as $ev
  | if $ev == "PostToolUse" and (.tool_name // "") == "Skill" then
      {kind: "skill_tool", skill: (.tool_input.skill // .tool_input.name // "")}
    elif $ev == "UserPromptSubmit" and ((.prompt // "") | test("^\\s*/[A-Za-z]")) then
      {kind: "slash", skill: ((.prompt | sub("^\\s*/"; "") | split(" ")[0] | split("\n")[0]))}
    else empty end
  | select(.skill != "")
  | . + {ts: (now | todate), session: (.session // ""), host: $host}' <<< "$INPUT" 2>/dev/null) || exit 0
[ -n "$LINE" ] || exit 0
SID=$(jq -r '.session_id // ""' <<< "$INPUT" 2>/dev/null)
LINE=$(jq -c --arg s "$SID" '.session = $s' <<< "$LINE")
mkdir -p "$DIR" 2>/dev/null && printf '%s\n' "$LINE" >> "$DIR/skills.jsonl" 2>/dev/null
exit 0
