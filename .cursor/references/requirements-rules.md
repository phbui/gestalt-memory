# Requirements Engineering Guidance

This rule provides guidance for requirements engineering activities based on IEEE 29148 methodology adapted for Shape Up.

## Core Principle

**Requirements describe WHAT must remain true. Designs describe HOW that truth is achieved.**

This separation allows:
- Multiple valid implementations of the same requirements
- Iterative delivery without losing the thread
- Safe refactoring (agents can change design freely as long as requirements remain satisfied)
- Clear verification criteria

## The Litmus Test

When writing any statement, ask:
> "Does this answer 'how would an engineer implement this?' or 'what must always be true, regardless of implementation?'"

If it answers "how" → it belongs in SDD. If it answers "what must be true" → it belongs in SRS.

## The Three Artifacts

| Artifact | Purpose | Contains |
|----------|---------|----------|
| **SRS** | Defines WHAT the system must do | Verifiable requirements, quality attributes, constraints, acceptance criteria |
| **SDD** | Defines HOW the system is built | Architecture, components, data flows, technology choices |
| **ADR** | Records WHY significant decisions were made | Context, options considered, chosen option, consequences |

## Requirement Categorization Heuristic

| Question | If Yes → |
|----------|----------|
| Does this describe a guarantee we are willing to defend? | **SRS** |
| Does this describe how we currently meet that guarantee? | **SDD** |
| Does this explain why we chose this over alternatives? | **ADR** |
| Does this explain what we're betting on right now? | **Pitch** |

## Requirement ID Schema

- **Format:** `[SYSTEM/PITCH]-[TYPE]-[NNN]`
- **Types:** FR (Functional), NFR (Non-Functional), CONST (Constraint), INT (Interface)
- **Examples:** `AUTH-FR-001`, `C6-360-NFR-003`, `SAAS-INT-015`

## Shape Up Phase Mapping

| Phase | Create/Update |
|-------|--------------|
| Shaping | Pitch SRS (draft) |
| Betting | Pitch SRS (final), Pitch SDD (skeleton) |
| Building | Pitch SDD (living), ADRs (as needed) |
| Cooldown | System SRS, System SDD, promote ADRs |

## Directory Structure

```
docs/
├── systems/           # System-level documentation
│   └── {system}/
│       ├── index.md   # System overview, ownership, boundaries
│       ├── srs.md     # Living requirements (authoritative)
│       ├── sdd.md     # Current design (descriptive)
│       └── adr-*.md   # Architectural decisions
│
└── pitches/           # Pitch-scoped documentation
    └── {pitch-slug}/
        ├── srs.md     # Pitch requirements + promotion plan
        ├── sdd.md     # Pitch design
        └── adr-*.md   # Pitch-scoped decisions
```

## Templates

No template files exist in this workspace (verified 2026-08-31 and again 2026-11-02). Author SRS, SDD and ADR documents with the `/requirements` skill's subcommands (`requirements srs|sdd|adr`), which structure the document without a template file.

## Writing Requirements

Good requirements are:
- **Verifiable:** Can be tested or measured objectively
- **Unambiguous:** Single interpretation possible
- **Traceable:** Links to stakeholder need and design elements
- **Independent:** Can be verified without other requirements

### Requirement Statement Format

```markdown
##### [ID]: Short title, representative of the requirement...

- _Statement_: The system shall [action] [object] [constraint/condition].
- _Rationale:_ [why this requirement exists]
- _Acceptance:_ [how to verify this requirement is met]
- _Source:_ [pitch, ADR, or backfill provenance]
```

## Traceability

Every requirement should answer:
1. **Why does this requirement exist?** → Follow provenance to pitch, ADR, or business need
2. **What happens if we change this?** → Follow forward traces to dependent designs
3. **Is this requirement still valid?** → Check if the originating pitch/need is still relevant

### Provenance Annotations

For pitch-originated requirements:
```markdown
- _Source: [2026-01 Mobile Auth](../pitches/2026-01-mobile-auth/srs.md), MOBILE-AUTH-FR-003_
```

For backfilled requirements:
```markdown
- _Source: Backfill — observed behavior, no originating pitch_
- _Source: Backfill — customer contract requirement (Acme Corp SLA)_
```

## ADR Integration

ADRs must include an **"Impact on Requirements"** section:

```markdown
### Impact on Requirements

- **Adds:** PITCH-FR-012 — System must handle out-of-order messages
- **Modifies:** PITCH-NFR-003 — Latency target changed from 10s to 25s p95
- **Constrains:** PITCH-CONST-001 — Streaming architecture required
- **Removes:** PITCH-FR-005 — Batch retry logic no longer needed
```

## Promotion Workflow

During Cooldown, pitch requirements are promoted to system-level:

1. Review the Promotion Plan in the pitch SRS
2. Add new requirements to system SRS with proper IDs
3. Add provenance annotations pointing back to the pitch
4. Update system SDD if architecture changed
5. Promote ADRs with lasting impact to system `adr/` folder
6. Mark pitch SRS as "Completed" or "Superseded"

## SRS Flow Requirements

When writing an SRS, requirements must cover both individual components AND the flows that connect them.

## The Problem

Component requirements like "the system shall display a CTA" and "the system shall display a library" can individually pass verification while the user experience is broken — because nothing specifies what happens when the user clicks the CTA or how the library connects to the next step.

## Rule: Every User Journey Needs a Flow Requirement

For every user-facing feature, include at least one flow requirement that traces the end-to-end journey:

```markdown
##### PREFIX-FR-XXX: [Feature] user journey

- _Statement:_ When the user [trigger], the system shall [step 1], then [step 2],
  then [step 3]. Specifically: [trigger] opens [view A] containing [component B]
  and [component C]. Selecting an item in [component B] calls [action] which
  [result]. Selecting an item in [component C] navigates to [destination] and
  [side effect].
- _Rationale:_ Individual component requirements (INT-001, INT-002, INT-003)
  specify what each element does but not how they connect. This requirement
  specifies the navigation flow.
- _Acceptance:_ The complete user journey from [trigger] to [final state] works
  end-to-end without dead navigation or disconnected components.
```

## Rule: Specify Transitions, Not Just States

Bad: "The system shall display a CTA" (what happens when clicked?)
Good: "The system shall display a CTA that, when clicked, opens the snapshot library view containing both template selection and previous snapshots."

Bad: "The system shall present a template selection view" (how does the user get there? what happens on select?)
Good: "Within the library view opened by the CTA, the system shall present templates. Selecting a template creates a chat session with the canned prompt and closes the library."

## Rule: Specify Data Contract Field Names

Interface requirements between frontend and backend must include exact field names:

```markdown
- _Statement:_ The GET /api/v1/items endpoint shall return JSON with shape:
  `{ items: ItemResponse[], total: number }` where ItemResponse contains
  `{ id: string, title: string, html_content: string }`. The frontend
  TypeScript interface must use these exact field names.
```

This prevents mismatches where the backend returns `html_content` but the frontend expects `html`.
