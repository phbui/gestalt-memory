#!/bin/sh
# The prompt hook. It ends here, before Python starts, unless the user turned on the option "Add matching notes to each prompt".
case "$CLAUDE_PLUGIN_OPTION_INJECT_NOTES" in
  true|1) ;;
  *) exit 0 ;;
esac
uv run --directory "$CLAUDE_PLUGIN_ROOT" --project "$CLAUDE_PLUGIN_ROOT" --frozen --isolated --no-dev --no-build --no-config "$CLAUDE_PLUGIN_ROOT/hook.py"
# uv ends with code 2 when it cannot start, and Claude Code drops the prompt on code 2. A failed search leaves the prompt as it was.
exit 0
