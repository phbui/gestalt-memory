"""The plugin's MCP server: the `serve` command of the copy of gestalt-memory in lib/. .mcp.json names the notes folder in GESTALT_NOTES."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
from gestalt_core.cli import main  # noqa: E402

sys.exit(main(["serve"]))
