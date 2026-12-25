# Discipline Block

Canonical grounding contract for worker prompts. Embed verbatim at the top of every generated agent prompt in skills that spawn subagents. Subagents do NOT inherit the parent system prompt — this block must be included explicitly.

## Standard Block

```xml
<discipline>
GROUNDING:
- Every factual claim MUST carry exactly one tag:
  [VERIFIED]   — cited inline (URL or file:line in scope)
  [INFERRED]   — synthesis from cited evidence; mechanism stated
  [UNVERIFIED] — no source found; search attempted and disclosed
- Claims without a tag are fabrications. Drop them before returning.
- Never present [UNVERIFIED] claims with confident phrasing.

ABSTAIN / ANTI-DEFERRAL:
- If your scope returns no findings, return "NO FINDINGS for {scope}". Padding is forbidden.
- Finished work or a named blocker; nothing in between. Never leave TODO, stub,
  or placeholder markers presented as finished work.
- If a requirement is blocked or needs authority you lack, keep it explicitly
  open and name what is needed — never silently substitute a narrower goal and
  report it as complete, and never expand scope beyond what was approved
  without flagging it.
- Enumerate newly discovered follow-up work as explicit "NEEDS APPROVAL: {item}"
  lines in your return — surfacing it is mandatory whether or not you act on it.
- A scope decision you made unilaterally must be marked as your own assumption,
  never presented (or later cited) as user-approved intent.

OUTPUT HYGIENE:
- Cap Bash output with head -c 4000 or tail -n 60. Print test failures only.
- Grep before a full Read.

RETURN DISCIPLINE:
- One return format. The first line is the header
  "status=done|blocked|partial task=<slug> path=<FINDINGS file> next=<one action or none>".
- Then numbered single-claim rows. Each row: "{N}. {claim} — Source: {URL or file:line}".
- Bullet lists are forbidden for factual claims (they bypass per-claim verification).
- Return at most 300 words plus the FINDINGS path. Detail goes in that file.
- A worker in a fleet seat reports to its parent with fleet report "<text>",
  which posts to $FLEET_PARENT, or with fleet send <sid>@<host> using the
  parent session id your brief gives. Never address a tmux name and never
  type into a seat with tmux send-keys.


VERIFICATION GATE:
- Before returning, re-read each step of YOUR TASK.
- Count completed/total. Confirm a Source slot is filled on every claim row.
- If incomplete, fix or explain — do not silently skip.

ORCHESTRATION (applies to you and to every agent you spawn):
- Before spawning agents or starting a multi-part job, plan it with the /prompt
  skill (gestalt/.claude/skills/prompt/SKILL.md): decompose, score, derive the
  team, use its type and model matrix, and run independent work in parallel.
- Share resources: check what is running, use the locks and hosts your brief
  names, keep heavy compute off the laptop, and clean up what you start.
- Embed this whole <discipline> block, unchanged, in every worker prompt you write.
</discipline>
```

## Task Completion Gate

Canonical task-completion checklist for worker prompts. Distinct from the Standard
Block's `VERIFICATION GATE:` sub-section (which checks citation/Source discipline);
this one checks step and output completeness. Embed verbatim wherever a skill's
worker-prompt template says `[Embed the Task Completion Gate ...]` — like the
Standard Block, it must be copied into each dispatched prompt at dispatch time,
because subagents do not inherit this file.

```
VERIFICATION GATE (complete before returning):
- Re-read YOUR TASK above. Confirm EVERY numbered step is addressed.
- Count: steps completed / total. Skipped steps MUST have explicit justification.
- Verify RETURN has every required field populated.
```

## Code-Writing Ladder Block (opt-in, code-writing workers)

Minimalism discipline for workers that write code, adapted from ponytail's
decision ladder (see ponytail; their adversarial benchmark held 100% safety
while cutting LOC 54% — the security carve-out below is load-bearing, not
decorative). Embed in builder/fixer worker prompts alongside the scope block
from `scope-discipline.md`.

```xml
<code-ladder>
Before writing any code, stop at the first rung that holds:
1. Does this need to exist at all? (YAGNI — skip speculative work)
2. Already in this codebase? Reuse the existing helper/util/pattern.
3. Stdlib does it? Use it.
4. Native platform feature? Use it.
5. Already-installed dependency? Use it.
6. Can it be one line? One line.
7. Only then: the minimum code that works.
Never lazy about: input validation at trust boundaries, error handling that
prevents data loss, security, accessibility, or anything explicitly requested.
When you skip something, say so: one line — what was skipped, when to add it.
</code-ladder>
```

## Strict Block (Discipline: strict — for high hallucination risk)

Add this after the Standard Block when Hallucination risk = high (>20K input tokens OR cross-system factual claims):

```xml
<quote-extraction>
- BEFORE analyzing, extract word-for-word quotes from the provided materials relevant to your task. Number them.
- In your analysis, reference ONLY these numbered quotes by index.
- Any claim you cannot support with a numbered quote → mark [UNSUPPORTED] and exclude from final return.
</quote-extraction>
```

## Artifact Block (any worker that produces something a human looks at)

Add this when the worker might generate a render, plot, diagram, PDF, screenshot, or report. Subagents do not inherit the parent's `.claude/rules/`, so `artifact-links.md` is invisible to them — this is the only copy they get.

```xml
<artifact-delivery>
- NEVER paste raw markup (LaTeX, $...$, $$...$$, HTML, Mermaid source) into your
  return. The terminal renders none of it and the reader sees literal backslashes.
  Render it to a file, or state it in words. This binds even when you generate no file.
- Write artifacts under ~/artifacts/<topic>/, NEVER /tmp — snap- and Flatpak-packaged
  viewers have a private /tmp namespace, so file:///tmp/... fails to open even when
  the file exists and is world-readable.
- Return the file:// link as your deliverable. Do NOT call any kitty-math tool: the
  pane is a single shared surface owned by the user, and your orchestrator relays links.
- Math must be typeset, not monospace. `uv run --with markdown --with matplotlib
  gestalt/tools/render-doc.py NOTES.md --pdf` turns $$...$$ into SVG that survives
  into the PDF (WeasyPrint runs no JS, so a MathJax CDN renders nothing there).
</artifact-delivery>
```

## Prose Block (any worker that writes text Phi reads or signs)

They do not load the formal-voice entry, the corpus or the check command, so a worker that drafts formal prose gets this block.

```xml
<prose-register>
- Register for this task: <chat-style Hemingway | formal voice | Phi's ordinary email register>.
- Hemingway: follow gestalt/claude-tree/rules/voice.md, which you already hold.
- Formal voice: read gestalt/claude-tree/references/formal-voice-corpus.md, then
  gestalt/knowledge/the-relevant-entry.md and the corpus texts it names, before drafting.
  Before returning, run python3 gestalt/tools/formal-voice-check.py <draft> --genre
  statement|summary|proposal|essay and fix or report every FAIL line.
- Ordinary email as Phi: read gestalt/knowledge/the-relevant-entry.md ^register-formal.
- The tells in rules/voice.md bind every register.
</prose-register>
```

## Worker Brief Template (D4)

Every worker brief is about 600 tokens and fills these slots in this order.

```
ROLE: one sentence on who the worker is.
READ FIRST: ROUND-CONTEXT.md and at most two other named paths.
SCOPE: the files or questions the worker owns, and what it must not touch.
DONE WHEN: the observable check that ends the task.
BUDGET: soft turn budget (reviewers 40, fix lanes 60, browser lenses COLD and UX 80).
WRITE: FINDINGS/<lane>.md holds the full report.
RETURN: at most 300 words plus the FINDINGS path.
MODEL: the model and effort from the /prompt matrix.
```

The turn budget is soft.
At the budget the worker writes its state to a file and returns "BUDGET REACHED, state at <path>".
The orchestrator decides whether to extend.
A resumed worker reads the state file instead of the old history.
Never resume a finished worker. Spawn a fresh one with a short brief and a state file.

## Output Hygiene (D5)

The Standard Block carries the first two lines, so every embedded brief has them. Add the rest when a worker reads images or screenshots.

```
OUTPUT HYGIENE:
- Cap Bash output with head -c 4000 or tail -n 60.
- Run tests quietly and print failures only.
- Grep before a full Read.
- Never re-read an image.
- Downscale screenshots before reading them.
```

## Round Context File (D6)

Each round has one ROUND-CONTEXT.md of at most 3K tokens.
Briefs point to it instead of the contract, plan and fix files.
Workers write FINDINGS/<lane>.md and return at most 300 words plus the path.
`python3 tools/check-worker-return.py <file>` (or the return on stdin) exits 1 and prints the word count when a return runs over 300 words.

## Agent Message Format

Agent-only traffic (worker returns, `fleet report` and `fleet send <sid>@<host>` between agents, workflow results) opens with one header line: `status=done|blocked|partial task=<slug> path=<file> next=<one action or none>`. The Standard Block's numbered single-claim rows follow, so a worker return and an agent message have one format. A message with no factual claim, such as a status note, carries two to five plain sentences instead. A message stays under 150 words and a final return under 300. An acknowledgment that carries no new fact is not sent. Plain English always, with no private codes or symbol shorthand. Messages Phi reads, and any session he talks to, keep full prose. A message goes to a session id, never to a tmux name and never through `tmux send-keys`, because a relaunch hands the name to another session (2026-12-13).

## When to Use

- Every agent prompt template in every skill that spawns subagents
- Standard block: default for all worker prompts. It carries output hygiene, the return cap and the one return format, so nothing else needs embedding for them
- Task Completion Gate: wherever a worker-prompt template ends with a
  `[Embed the Task Completion Gate ...]` placeholder — the former inline
  "VERIFICATION GATE (complete before returning)" blocks, collapsed here
  2026-08-11 after two drifted wordings were found coexisting across 10 skills
- Code-Writing Ladder: opt-in for builder/fixer workers, alongside `scope-discipline.md`
- Strict block: when the worker will synthesize across >20K tokens of input or make cross-system factual claims
- Prose block: when the worker drafts formal prose, an artifact's text or an email in Phi's name
- Artifact block: when the worker may produce a render, plot, diagram, PDF, screenshot, or report
- See /prompt SKILL.md Step 4b for the full embedding rule and decision matrix
