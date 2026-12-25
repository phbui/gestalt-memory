# gestalt-memory for Claude Code

This plugin lets Claude Code search a folder of Markdown notes. The search runs on your machine and uses keywords. It never writes to your notes folder.

## Install

The plugin needs [uv](https://docs.astral.sh/uv/getting-started/installation/) on your path. Run this line in a terminal, with your own folder:

```
claude plugin install gestalt-memory --marketplace phbui/gestalt-memory --config notes_dir="$HOME/notes"
```

A version of Claude Code before 2.1.292 needs two lines:

```
claude plugin marketplace add phbui/gestalt-memory
claude plugin install gestalt-memory@phbui --config notes_dir="$HOME/notes"
```

The first start downloads one Python library, `mcp`, with the libraries it needs, from PyPI. It also downloads Python when your machine has no version from 3.11 on.

## What it adds

- **Two tools for Claude.** `gestalt_search` finds the matching sections, and `gestalt_read` opens one note.
- **An optional prompt hook, which is off by default.** When it is on, it reads each prompt, searches your notes on your machine and adds up to three matching sections, 1,500 characters at most. Claude Code sends these sections to the model with your prompt. A failed search leaves the prompt unchanged.

To turn the hook on, run `/plugin configure gestalt-memory` in Claude Code, or add `--config inject_notes=true` to the install line.

The index is one file in your cache folder. It is built when the server starts and refreshed when your notes change.

## Files

`lib/` is a copy of the gestalt-memory package at the same commit, and `uv.lock` pins every library. The project is at <https://github.com/phbui/gestalt-memory>, under the Apache-2.0 licence.
