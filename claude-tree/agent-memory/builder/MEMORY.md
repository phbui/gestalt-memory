# Builder memory

Verified conventions only. The orchestrator adds a line after checking its source.

- memory-check: builder-seed-2026-12-23
- The workspace root is not a git repo. Use `git -C <repo>`. (`git rev-parse` there fails, 2026-12-23)
- After a `claude-tree/` edit, run `tools/sync-cursor-tree.py --write`. (`rules/dual-agent-sync.md`)
- Gestalt tests run with `python -m pytest tests/ -q`. (`.github/workflows/ci.yaml:83`)
- Tests load dashed script names through `importlib.util`. (`tests/test_dual_agent_parity.py:47`)
- Gestalt tools write files with `gestalt_core.fsutil.atomic_write`. (`tools/sync-cursor-tree.py:22`)
- The Write and Edit tools refuse hook scripts and `settings.json`. Report the needed change. (`hooks/safety-guard-self.sh:20-34`)
- Hook shells lack nvm's Node on PATH. (`hooks/builder-quality-gate.sh:30-39`)
