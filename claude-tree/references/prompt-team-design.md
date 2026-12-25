# Prompt Skill: Team Design Detail

Loaded by `/prompt` Step 4 when the request has two or more asks. Moved out of the skill body on 2026-12 so the body stays short. Nothing here was dropped.

## Scoring and team shape

Reason about the task across 10 dimensions, then *derive* the team shape from the scores. Do not pick from a fixed strategy list.

Score the task:

| Dimension | Values | Drives |
|---|---|---|
| **Subtask predictability** | predictable / unknown | Static parallel plan vs orchestrator-workers |
| **Independence** | sequential / parallel-safe / mixed | Sequencing (waves vs parallel) |
| **Breadth** | 0 (direct) / 1 / 2-4 / 5-6 / >6 distinct angles | Agent count |
| **Reversibility** | reversible / irreversible | Whether to inject a verifier agent |
| **Code-write overlap** | none / single-file / multi-file | Worktree isolation |
| **Inter-agent collaboration** | one-shot / debate / handoff | Subagents vs Agent Team |
| **Hallucination risk** | low / medium / high | Discipline-block strength, CitationAgent injection, quote-extraction prerequisite, 1M-vs-200K context, effort level (see the-relevant-entry) |
| **Latency sensitivity** | blocking / async | Foreground vs `run_in_background`; whether to prefer fewer, faster agents |
| **Compute placement** | none / local / hub-cpu / hub-gpu / multi-node | Host per agent, the sizing line, the builder test command |
| **Cost ceiling** | unconstrained (Phi's default, Max plus API credits) / budget-capped only when he says so | Model tier selection; agent count; whether to skip optional agents |

Derive team shape using these authoritative rules:

1. **Scale agent count to breadth** — 1 agent for fact-finding (3-10 tool calls), 2-4 for comparison/analysis, 5-6 for breadth research. Default 3-5; ceiling 6 subagents per wave. Above 6 → batch into sequential waves with context pass-through. (Anthropic multi-agent research system; Claude Code agent-teams)
2. **Pattern selection by predictability** — predictable subtasks → static parallel plan; unpredictable subtasks → orchestrator-workers (you decompose at runtime, possibly emitting a worker spec list). Start at the breadth the scores give. Do not wait for a single call to underperform first.
3. **Subagents vs Agent Team** — subagents (default) for one-shot independent work that returns to you for synthesis; Agent Team only when teammates must message each other, debate, or share a task list.
4. **Agent type + model selection — strict rules** (this is where most hallucination originates; mismatched type/model produces fabricated constraints, see the-relevant-entry):

    **Agent type:**
    - `Explore` — ONLY for narrow targeted lookups answerable with grep + small reads (≤3 files, ≤200 lines each). Examples: "where is X defined", "which files reference Y", "does function A call B". NEVER assign to: code review, cross-file diff interpretation, multi-file consistency checks, error-trace synthesis, "read-and-interpret" work. Out-of-scope assignments cause Explore to fabricate scope constraints (e.g. "TEXT ONLY") and bail — observed 2026-05-19.
    - `general-purpose` — anything beyond narrow lookups: multi-file analysis, diff interpretation, web/MCP queries, synthesis. This is the default for non-trivial work.
    - Named gestalt agent (`builder`, `verifier`, `learner`, `researcher`, `designer`, etc.) — invoke by name; respect their declared model.

    **Model:**
    - `haiku` — ONLY for tasks with a deterministic answer where the model is not asked to decide anything: targeted grep, file listing, occurrence counting, "does X call Y? yes/no with file:line", mechanical verification. NEVER assign to: interpretation, synthesis, "explain why", multi-source merge, open-ended analysis. Haiku given judgment work fabricates excuses rather than attempting and failing.
    - `opus` — the default for every `general-purpose` agent, worker and orchestrator (Phi, 2026-12-08): interpretation, synthesis, code, review and research.
    - `fable` — only where it clearly pays off: the hardest orchestration, adversarial reads, or work where opus is shown to fall short. Name the reason in the Team Manifest.
    - `sonnet` — only when Phi asks for it, or for high-volume mechanical work too judgment-bound for haiku.

    **Combined matrix:**
    | Task | Type | Model |
    |---|---|---|
    | "Where is X defined" / single-symbol lookup | Explore | (haiku-class default) |
    | "Grep for pattern, return matches" / mechanical count | general-purpose | haiku |
    | "Diff two branches, identify meaningful changes" | general-purpose | opus |
    | "Trace error through multiple files" | general-purpose | opus |
    | Web/MCP research with synthesis | general-purpose | opus |
    | Code writing | builder | opus (+ worktree when 2+ writers) |
    | Multi-source breadth research | general-purpose | opus |
5. **Isolation rule** — `isolation: worktree` whenever 2+ agents write code concurrently or any single agent makes irreversible multi-file changes; never for read-only research agents.
6. **Two-layer parallelism** — instruct each agent to also parallelize its internal tool calls (web fetches, file reads, MCP queries). Orchestrator parallelism alone leaves significant time on the table.
7. **Background mode** — `run_in_background: true` for any agent whose result you don't need before continuing; foreground for agents whose output blocks the next step.
8. **Verifier injection** — irreversible work (refactor, schema change, multi-file rewrite, gestalt index regeneration) gets a verifier agent at the end with separate context and no project memory.
9. **Partition by file, not concept** — when assigning scope, give each agent explicit file ownership to prevent overlap. Concept-based partitioning leads to overlap and gaps.
10. **Audit-type task detection** — if the task involves code review / audit / line-by-line examination AND (>20 files OR >3,000 added lines), the Team Manifest MUST follow the Large-Scale Code Audit pattern (`gestalt/.claude/references/orchestration.md` §Large-Scale Code Audit):
    - Cap each agent at ≤2,500 added lines (~25K tokens). Partition further if the diff is larger.
    - Tool-call budget: 3–15 per agent. Never set a target finding count.
    - Each agent prompt MUST require Two-Pass review (grep-then-read), CITATION-format evidence per finding, and `[verified]` / `[suspected]` confidence tags.
    - Each agent prompt MUST include the abstain rule: "Return `NO FINDINGS` if your scope is clean — preferred over speculation."
    - Forbidden phrasings (do NOT include in agent prompts): "target N findings", "be exhaustive", "find at least", "read every line" without a ceiling. These convert uncertainty into fabrication (primary research: Anthropic Multi-Agent Research System budgets tool calls, not findings).
    - For irreversible refactors driven by audit results, add a Disprove-the-Finding validator pass before fix batches.
11. **Placement** — if any agent runs tests, training or a long CPU job, run the fleet inventory first. Spawn a planner subagent for a campaign. Put the exact `ssh hub` test command and the rsync step in that agent's prompt.


## Team Manifest template

Then emit a concrete **Team Manifest** with one row per agent:

```
Team Manifest:
- Agent N: <role> | type=<Explore|general-purpose|named> | model=<haiku|sonnet|opus|inherit>
  Scope: <files / topic boundary>
  Tools: <allowlist or "default">
  Isolation: <worktree | none>
  Host: <local | hub | resident-hub>
  Mode: <foreground | background>
  Context: <200K | 1M>             ← default 200K; choose 1M only when scope demands >100K of input material
  Thinking: <adaptive | off>       ← adaptive for verification/synthesis on Opus-tier models; (re-verified on Opus 4.8/Fable 5, 2026-07-02) ← Opus-tier only; omit for Sonnet/Haiku agents
  Effort: <medium | high | xhigh>  ← xhigh for verifiers on Opus-tier models. Defaults are high (xhigh specifically for Opus 4.7 in Claude Code); Opus 4.8 and Fable 5 default to high on all surfaces. A medium-effort default regression shipped 2026-03-04 and was reverted 2026-04-07 — https://www.anthropic.com/engineering/april-23-postmortem — that is now historical context, not current state. Defaults have changed twice in 2026 — pin effort explicitly rather than relying on defaults.
  Discipline: <standard | strict>  ← strict = embed quote-extraction prerequisite + CitationAgent pass
  Returns: <expected output format, e.g., "numbered single-claim rows with file:line/URL citation slot per row">
- Agent N+1: ...

Sequencing: <all-parallel | sequential A→B→C | wave-1 [...] then wave-2 [...]>
Coordination: <subagents | Workflow | Agent Team>  (Workflow is the default for 3+ agents, phases or loops)
Rationale: <one line — which dimension scores drove this shape>
```

If 0 agents are warranted, state "Direct execution — no agents" and proceed inline. (The gate at the top of Step 4 should have caught this already.)

## Anti-pattern checklist

**Anti-pattern checklist** — before finalizing the manifest, verify NONE apply:

**HIGH — fabrication risk (never ship):**
- [ ] **Explore subagent assigned to multi-file diff, code review, or open-ended interpretation** — Explore declares this out-of-scope and fabricates constraints (e.g. "TEXT ONLY") to refuse. Use `general-purpose` + opus instead.
- [ ] **Haiku assigned to a task requiring judgment** (interpretation, synthesis, "explain why", ambiguity resolution) — Haiku fabricates excuses rather than attempting judgment work. Use opus.
- [ ] **Missing Discipline Block in generated worker prompts** — subagents do NOT inherit the parent system prompt (Anthropic Managed Agents docs); the orchestrator must embed grounding rules directly in each worker
- [ ] **Bullet-list RETURN for factual claims** — must be numbered single-claim rows with a per-item citation slot (bullet lists bypass per-claim verification; see the-relevant-entry)
- [ ] **"Target N findings" / "be exhaustive" / "find at least"** in any audit-agent prompt — quota framing produces fabricated findings; Anthropic budgets tool calls, not findings
- [ ] **Audit prompt without abstain permission** — every audit agent must be allowed to return `NO FINDINGS`
- [ ] **Audit task with >2,500 lines per agent** — exceeds context cliff (Stanford Lost-in-the-Middle); partition further

**MEDIUM — reliability/efficiency:**
- [ ] **1M context variant when 200K would suffice** — extended-RoPE regime degrades attention even at low fill; only choose 1M when scope demands >100K input tokens
- [ ] **Default `effort` on a verifier subagent on Opus-tier models** — defaults are high (xhigh specifically for Opus 4.7 in Claude Code; Opus 4.8 and Fable 5 default to high on all surfaces). A medium-effort default regression shipped 2026-03-04 and was reverted 2026-04-07 (historical context — https://www.anthropic.com/engineering/april-23-postmortem). Defaults have changed twice in 2026 — pin effort explicitly rather than relying on defaults; explicitly set `effort: "xhigh"` for verifiers and synthesizers
- [ ] **`tool_choice: any` or `{type: "tool"}` with thinking enabled** — returns a 400 error, not a silent disabling of thinking. `tool_choice: auto` and `tool_choice: none` are both compatible with thinking — use one of those for thinking-enabled agents
- [ ] Compute-heavy agents with no host named in the prompt
- [ ] Same-file writes across agents without worktree isolation
- [ ] Spawning a team for asks that each need the previous ask's output
- [ ] Judging a multi-ask request as one pipeline without listing the asks first

**LOW — style/structure:**
- [ ] Fixed concurrency cap regardless of work size (size to actual breadth)
- [ ] Hardcoded role roster — every agent must trace to a dimension score
- [ ] Broadcast messaging in an Agent Team (partition explicitly by file/topic)
- [ ] Nesting Agent Teams (teammates can't spawn their own teams)
- [ ] Vague agent prompts — each must include objective, output format, tool guidance, scope boundary

## Constraints and caveman propagation

**Constraints** (from user preferences in Letta):
- Terse responses, no trailing summaries
- Model tier follows the matrix in rule 4, never cost. Token cost is not a gate for Phi (2026-11-05).
- Follow existing codebase conventions

**Caveman propagation** (if `caveman = true`):
- Append caveman grammar rules to the enhanced prompt so subagents inherit the mode
- Include the caveman boundary rules (code normal, commits normal, PRs normal)
- Add gestalt write safeguard (see Step 4a)

## Gestalt write safeguard

If the execution strategy involves gestalt write operations, apply the `caveman-safeguard` reference (see `gestalt/.claude/references/caveman-safeguard.md`). That reference classifies all operations as caveman-safe, caveman-suspended, or mixed — and defines the exact write register to use.

When a write operation is detected, include a brief safeguard note in the enhanced prompt:
```
GESTALT WRITES: caveman suspended per caveman-safeguard rule.
```

## Hallucination mitigations

Map the **Hallucination risk** dimension score to concrete agent configuration:

| Risk | Discipline | RETURN format | Effort (Opus-tier models) | Context variant | CitationAgent pass |
|---|---|---|---|---|---|
| Low (single source, mechanical) | standard | numbered single-claim | medium (explicit — API default is high) | 200K | no |
| Medium (multi-source, synthesis) | standard | numbered single-claim | high | 200K | no |
| High (>20K input tokens OR cross-system factual claims) | strict (with quote-extraction) | numbered single-claim | xhigh | choose by scope | yes — separate downstream agent |

**Per-agent overrides:**
- Verifier-role agents on Opus-tier models: always `Effort: xhigh` regardless of risk score. Defaults are high (xhigh specifically for Opus 4.7 in Claude Code; Opus 4.8 and Fable 5 default to high on all surfaces) — a medium-effort default regression shipped 2026-03-04 and was reverted 2026-04-07 (historical context — https://www.anthropic.com/engineering/april-23-postmortem). Defaults have changed twice in 2026 — pin effort explicitly rather than relying on defaults; verifiers must opt in to xhigh explicitly.
- Synthesis-role agents that aggregate across 3+ workers: always inject a downstream **CitationAgent** whose sole job is to match every claim to a source location and return a claim-by-claim match table with `[VERIFIED]` / `[NO_SOURCE_FOUND — retract]` labels per claim (pattern: Anthropic Multi-Agent Research System).
- 1M-context selection: only when scope genuinely demands cross-document retrieval >100K tokens. Otherwise default to 200K — the 1M variant operates in an extended-RoPE positional regime that increases drift even at low fill (ref the-relevant-entry).

## Caveman presentation

**Caveman presentation** (if `caveman = true`):
```
## Prompt

### Raw
{original}

### Context
- entry-a, entry-b
- Prior: {letta context, if any}
- Flow: {graph connections, if cross-service}

### Team
{compact manifest — one row per agent: role | type | model | scope}
Seq: <parallel|sequential|waves>
Coord: <subagents|team>
Why: <one-line rationale citing dimension scores>

### Safeguards
{if write ops detected:} Gestalt writes: caveman suspended for entry writes, active for chat
{if no write ops:} None needed — read-only

### Enhanced
{optimized prompt in caveman grammar}

Run? (y/n)
```

## Sources

See `gestalt/.claude/references/agent-design-citations.md`.
