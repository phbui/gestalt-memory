---
name: check-in
description: "Reports the status of running work in few words: done, running, blocked and the decision needed. Use when the user asks 'status?', 'where are we', 'any update' or 'what's running', or sends a bare check-in during a long task."
user-invocable: true
argument-hint: "[topic]"
---

# Check In

Answer a status question from observed state. Lead with the answer. The probes and the report layout live in `gestalt/.claude/references/check-in.md`.

## Process

1. Name what is in flight: this session's tasks, background agents, watchers it armed and dispatches it sent.
2. Observe each one. Read the task list, run `watch-run list` for this session's watchers and read the files or logs that prove progress. Run the probes in parallel.
3. Report in this order: one sentence on the overall state, then done, running, blocked, and the decision the user must make.
4. Mark each item VERIFIED (observed now), DISPATCHED (sent, not confirmed) or BLOCKED (named blocker). Never report an intention as an outcome.
5. Stay under 120 words unless the user asks for depth.

## Limits

- Do not start new work to answer a check-in. If something is stalled, say so and propose the next step.
- Acknowledge only watchers this session armed. Name the owner of the rest.
