---
name: prompt
description: "Routes a raw or multi-part request to the fitting skill or direct action, grounds it in gestalt, derives an agent team for independent asks, and executes at once when told to proceed. Use for /prompt or when a spawned session plans multi-part work."
user-invocable: true
argument-hint: "raw request to optimize"
---

# Prompt

> **Workflow tool.** When this skill fans out to three or more agents, runs phases, or loops rounds, run it as a Workflow (Phi's standing opt-in, 2026-12-07).

Optimize a raw request into a routed, grounded plan and execute it. The scoring tables, the Team Manifest template, the anti-pattern checklist and the caveman presentation are in `gestalt/.claude/references/prompt-team-design.md`. Read that file in Step 4 when there are two or more asks.

## Input

`/prompt <raw request>`. A leaf worker with a narrow brief and a "do the work directly" instruction skips this skill. A session or orchestrator that spawns agents uses it.

## Process

### Step 1: Analyze

Identify the intent (build, investigate, fix, learn, discuss), the scope (repos, services, hosts) and whether the request splits into independent asks.

### Step 2: Route, then ground (silent)

1. Shortlist with `gestalt_route(request, semantic=true)`. It is a weak advisory signal (about one top-1 answer in three is wrong, see `tests/test_routing.py`), so read the candidates' descriptions and decide yourself. Never threshold on `rrf`. If it returns `[]`, read `gestalt/.claude/references/skill-index.md`. Prefer direct execution when no skill earns its cost.
2. Ground with `gestalt_search(request, semantic=true)` and read the `<gestalt-memory>` block for preferences, pending items and prior work.
3. `research` and `investigate` are standing tools. Fold them into the plan whenever a part of the request needs root-cause tracing or external research, without being asked.
4. Slash tokens in the args (`/investigate`, `/research`, `/discuss`, `/fix`, `/build`) are invocations. List each under "Skills to invoke" and call the Skill tool for each one in Step 6. Never fold a named skill into prose.

### Step 3: Caveman mode

Caveman is active when the user invoked `/caveman` this session, said "caveman mode", "less tokens" or "be brief", or the memory block says so. If active, apply the propagation and presentation rules in the reference.

### Step 4: Build the plan

1. Add context: the gestalt entry slugs to read first, GRAPH.md data flows for cross-service work, and prior decisions from memory.
2. Decompose into asks, one verb and one object each. Score independence per ask.
3. Gate. With one ask, or when every ask needs the previous ask's output, write "Direct execution, no agents" and stop here. The verdict binds only this request. Token cost is not a gate for Phi (2026-11-05).
4. Otherwise score the task on the ten dimensions in the reference, derive the team from the scores, and emit the Team Manifest in the reference's template (one row per agent: role, type, model, scope, tools, isolation, host, mode, context, effort, discipline, returns). Check it against the anti-pattern checklist.
5. Every worker prompt starts with the Standard Block from `gestalt/.claude/references/discipline-block.md`, copied verbatim. Most subagents load project rules, but none loads this block. Explore, Plan and web-fetch load neither. For high hallucination risk use the strict block with quote extraction (reference, Hallucination mitigations).
6. Gestalt writes in caveman mode follow the `caveman-safeguard` reference.

### Step 5: Present, then confirm only when needed

Show the plan in under ten lines: your request, context added, the Team Manifest or "Direct execution", and the enhanced request.

Skip the confirmation question and execute when any of these holds:
- The request says to proceed ("go", "just do it", "run it", "no need to confirm", "yes").
- The user approved this work earlier in the thread.
- A spawned-work brief says the work is approved (`spawned-work-uses-prompt-skill`).
- The plan is direct execution of a reversible, read-only or already approved action.

Otherwise end with one question: "Execute this? (y/n)". An irreversible change always waits for a yes.

### Step 6: Execute or revise

- Direct execution runs inline.
- One fitting skill is invoked with the enhanced request.
- Named skills from Step 2.4 are called through the Skill tool before any inline work.
- A Team Manifest is spawned row by row. Subagents run as parallel `Agent` calls in one message. Respect type, model, scope, isolation, mode and sequencing.
- If the user wants changes, re-score, rebuild the manifest and present again.

## Key rules

- Compose the team from the scores. Every agent traces to a dimension.
- Keep the plan short. Preserve the user's intent. Do not add complexity to a clear, simple request.
- Gestalt lookups stay silent. The user sees only the result.

## Verification gate

Before finishing: every step above was addressed or its skip is stated, the manifest passes the checklist, every `/skill` token maps to a Skill call, and every worker prompt carries the discipline block.

## Evals

See EVALS.md (dev-time only).
