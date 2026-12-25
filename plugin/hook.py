"""The plugin's prompt hook: the `hook` command of the copy of gestalt-memory in lib/. scripts/inject-notes.sh starts it when the option is on."""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
from gestalt_core.cli import main  # noqa: E402

sys.exit(main(["hook", "--notes", os.environ.get("CLAUDE_PLUGIN_OPTION_NOTES_DIR", "")]))
