# Audit: Generic Code and System Review

Use this path when `/audit` gets a repository path, a directory or a system name instead of a pitch folder (AUD-2 found that the recorded invocations were system audits of this kind).

1. Scope. Name the target and what is out of bounds. A system means its code, units, config and logs on the hosts named in the request. Read only until the scope is clear.
2. Scout. One `Explore` agent lists the files, entry points, owners and recent changes. No git diff is required.
3. Review. Run up to four parallel reviewers from `gestalt/.cursor/references/audit-worker-prompts.md`: architecture, code quality, performance, and correctness of what the system claims to do. Skip the Requirements reviewer when there is no SRS.
4. Triage. You alone dedupe, rank by evidence and group by fix batch. Findings without a file, line and reason are dropped.
5. Report. Present the report with fix options. Make no change until the user picks. Then run the ordered fix batches and the verification phase of the main skill.

The grounding rules, the Reviewer Evidence Protocol and the one confirmation gate of `/audit` apply unchanged.
