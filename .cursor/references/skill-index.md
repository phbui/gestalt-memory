# Gestalt Skill Index

Every gestalt command, what it does and when to use it. `/help-gestalt` shows this page, and `/help-gestalt <command>` shows one section.

A command is a skill, a folder `claude-tree/skills/<name>/` with a `SKILL.md`. Type `/<name>` to run it. Cursor reads the same skills from `.cursor/skills/`.

**Not sure which?** Use `/prompt <request>`. It picks the skill, adds what gestalt knows and runs it.

## Contents

- [Quick Reference](#quick-reference)
- [Detailed Guide](#detailed-guide)
- [Command Chains](#command-chains)
- [Shared References](#shared-references)

---

## Quick Reference

| Command | Purpose | Type |
|---------|---------|------|
| `/prompt <request>` | Turn a rough request into a grounded plan with an agent team, and run it | Start here |
| `/help-gestalt` | Show this index | Start here |
| `/check-in [topic]` | Status of running work in the fewest words | Start here |
| `/investigate <question>` | Trace a bug, a concept or a decision through code, notes and the web | Understand |
| `/discuss <idea>` | A skeptical partner that tests a plan with evidence | Understand |
| `/research <topic>` | Web research with a source for every claim | Understand |
| `/swarm-check <change>` | Find what a change in one repo breaks in others | Understand |
| `/build <request or spec>` | Build from a description, a spec or a design document | Build |
| `/fix <issues>` | Fix three or more independent issues in parallel | Build |
| `/requirements <mode>` | Pitch, requirements, decisions and design documents, up to working code | Build |
| `/audit <path>` | Review code, a repo or a system, then fix in ordered batches | Review |
| `/pr [number or branch]` | Review a pull request and offer fixes to select | Review |
| `/vet <document>` | Review a paper or an application in rounds until it is clean | Review |
| `/review` | Check the gestalt notes against the code | Review |
| `/save [capture <text>]` | Write what this session learned into the notes, or append one line to the inbox | Knowledge |
| `/learn <repo>` | Scan a repo and write its notes | Knowledge |
| `/sync` | Pull context from Notion, Linear and Slack into the notes | Knowledge |
| `/consolidate [run\|status\|recall\|publish]` | Merge the memory layers, show their health, ask the temporal graph, or make a briefing | Knowledge |
| `/compact-resume` | Secure the work and write one resume note before a compaction or handoff | Knowledge |
| `/weekly-review` | Weekly triage of the inbox, commitments and stale notes, with the next three actions | Routine |
| `/mutate <action> <type> <name>` | Create, edit, rename or delete a skill, rule, agent or reference | Maintain |
| `/caveman` | Very short replies, with files and commits in normal prose | Maintain |

> **Which review skill.** `/audit` takes code and systems. `/pr` takes a pull request. `/vet` takes a research document. `/review` takes the gestalt notes.

---

## Detailed Guide

### Start here

#### `/prompt <request>`
Finds the skill that fits, reads the notes on the topic, plans the agents for work with several parts, and runs it. It asks first only when the request does not already say to proceed.
**Use it for** a vague or a large request.
**Example:** `/prompt "add retries to the upload service and test them"`

#### `/help-gestalt`
Shows this index.
**Example:** `/help-gestalt audit`

#### `/check-in [topic]`
Reports done, running, blocked and the decision needed.
**Example:** `/check-in`

### Understand

#### `/investigate <question>`
Sends parallel agents through the code, the notes, the docs and the web, and returns findings with citations.
**Use it for** "why does X break", "how does X work" and "how would I add X".
**Example:** `/investigate why messages drop during a reconnect`

#### `/discuss <idea>`
Gathers evidence, then challenges the assumptions and argues the alternatives.
**Use it for** a design choice, before you commit to it.
**Example:** `/discuss should the session store use Redis or an in-memory cache?`

#### `/research <topic>`
Web research only. Every claim has a citation.
**Example:** `/research tradeoffs between Qdrant and pgvector`

#### `/swarm-check <change>`
Follows a change in a shared API, schema or data contract into the repos that use it.
**Example:** `/swarm-check "renamed a field in the export schema"`

### Build

#### `/build <request or spec>`
Builds from a plain request, a spec, an SDD or an ADR, with parallel agents for independent parts.
**Example:** `/build "Add a retry wrapper with exponential backoff to src/api/"`

#### `/fix <issues>`
Sorts the issues, gives each file one owner, fixes in parallel and verifies the result.
**Use it for** lint errors, type errors, review comments and TODOs.
**Example:** `/fix "Fix all type errors in src/api/"`

#### `/requirements <mode>`
The requirements lifecycle in one skill. A mode stops with directions when the document it needs is missing.

| Mode | What it makes |
|---|---|
| `explain` | An answer about the method, or a look at one pitch or system |
| `pitch`, `system` | A pitch folder, or a system folder with its registry entry |
| `srs`, `adr`, `sdd` | A requirements specification, a decision record, a design description |
| `promote` | Pitch documents moved into the system's documents |
| `implement` | Working code from an `srs.md`, through design, build and checks |

**Example:** `/requirements srs @docs/pitches/<name>/index.md`

### Review

#### `/audit <path>`
Four parallel reviewers look at architecture, code quality, performance and requirements. The fixes then go in as ordered batches. A pitch folder with `srs.md` and `sdd.md` gets the final gate, and any other path gets a generic review.
**Example:** `/audit src/api`

#### `/pr [number or branch]`
Parallel reviewers read the diff, and you select which fixes to apply. With no argument it reviews the current branch against main.
**Example:** `/pr 42`

#### `/vet <document>`
Checks claims, citations, math, consistency, voice and format, with a reader panel for the venue. It fixes and repeats until two rounds find nothing major. Then a fresh referee reads the built document.
**Options:** `--venue "<name>"` and `--corpus <folder>`. Both are found by themselves when left out.
**Example:** `/vet <paper>.md --venue "TMLR"`

#### `/review`
Checks every claim and link in the notes against the code, and lists the gaps.
**Use it for** a weekly check, or after the staleness check flags entries.
**Example:** `/review`

### Knowledge

Four layers hold the memory: the notes in `knowledge/`, Letta for recent sessions, Graphiti for facts over time, and the search index. The hooks load and save them by themselves.

#### `/save [capture <text>]`
Writes what the session learned into the right note. `/save capture [idea|pref|commit] <text>` appends one line to `knowledge/capture-inbox.md` and decides nothing.
**Use it after** a fix that taught something, or when a mistake was corrected.
**Example:** `/save`

#### `/learn <repo>`
Scans a repo with parallel agents and creates or updates its notes.
**Use it for** a repo with no note, or after a large refactor.
**Example:** `/learn my-repo "the deploy pipeline only"`

#### `/sync`
Pulls Notion, Linear and Slack context and reconciles it with the notes.
**Example:** `/sync`

#### `/consolidate [run|status|recall|publish]`
- `run`, the default, moves lasting facts from Letta into the notes, links related notes and flags stale ones.
- `status` shows the health of the four layers.
- `recall <query>` asks Graphiti what was true and when.
- `publish` writes a short briefing for a Claude Project.

**Example:** `/consolidate recall "why did we change the broker"`

#### `/compact-resume`
Secures uncommitted work and running jobs, then writes one note that a fresh session can resume from.
**Example:** `/compact-resume`

### Routine

#### `/weekly-review`
Checks memory health, then goes through the inbox, commitments and stuck items, and ends with three next actions.
**Example:** `/weekly-review`

### Fleet

### Maintain

#### `/mutate <action> <type> <name>`
Changes a skill, rule, agent or reference, and updates this index and the Cursor copy with it.
**Example:** `/mutate create skill release-notes "Draft release notes from the git log"`

#### `/caveman`
Cuts chat replies to the bone. Code, commits, pull requests and notes keep normal prose.
**Example:** `/caveman`

---

## Command Chains

| Goal | Chain |
|---|---|
| New feature, full process | `/requirements pitch` → `srs` → `adr` → `sdd` → `implement` → `/audit` |
| New feature, quick | `/build` → `/audit` |
| Understand, then build | `/investigate` → `/discuss` → `/build` |
| Research, then decide | `/research` → `/discuss` → `/requirements adr` |
| Change across repos | `/swarm-check` → `/fix` in each repo → `/review` |
| Refresh the notes | `/sync` → `/review` → `/learn` on the flagged repos |
| Check the memory | `/consolidate status` → `/consolidate` |
| Submit a paper | `/vet <document>` → settle the open questions → submit |

---

## Shared References

Skills share these files, under `claude-tree/references/`.

| Reference | What it holds |
|-----------|------|
| `orchestration.md` | How to split work over agents, and the limits |
| `discipline-block.md` | The grounding block that goes at the top of every worker prompt |
| `scope-discipline.md` | The scope block for every worker that writes code |
| `verification.md` | How a result is checked |
| `gestalt-grounding.md` | How to read the notes before a task |
| `knowledge-write.md` | How to write a note, with the Post-Write Sequence |
| `collaborative-work.md` | How the requirements documents are written with a person |
