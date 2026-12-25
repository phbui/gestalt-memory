"""The optional prompt hook: matching notes for Claude Code's UserPromptSubmit event. `gestalt-memory hook` runs it, and only when a user registers it."""
import json
from pathlib import Path

SECTIONS = 3
MAX_CHARS = 1500  # of notes, headings included
MAX_PROMPT = 2000  # characters of the prompt that are searched, so a pasted file does not become a query of thousands of words


def answer(event: str, search, root: Path) -> str:
    """The hook's JSON answer to one event, or "" when there is nothing to add. `search` is the server's keyword search."""
    data = json.loads(event)
    prompt = data.get("prompt") if isinstance(data, dict) else None
    if not isinstance(prompt, str) or not prompt.strip():
        return ""
    rows = [r for r in search(prompt[:MAX_PROMPT], SECTIONS) if not r.get("withheld") and (root / r["file_path"]).is_file()]
    if not rows:
        return ""
    head, share = "Sections of the user's notes that match this prompt:\n", (MAX_CHARS - 60) // len(rows)
    blocks = [f"{i}. {r['file_path']} > {r['heading']}\n{' '.join(r['content'].split())}"[:share] for i, r in enumerate(rows, 1)]
    text = head + "\n".join(blocks)
    return json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": text}}, ensure_ascii=False)
