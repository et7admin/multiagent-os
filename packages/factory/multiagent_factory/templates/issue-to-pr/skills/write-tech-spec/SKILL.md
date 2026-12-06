---
name: write-tech-spec
description: Write a TECH.md spec for a significant feature after researching the current codebase and implementation constraints. Use when the user asks for a technical spec, implementation plan, or architecture doc tied to a product spec.
---

# write-tech-spec

Write a `TECH.md` spec for a significant feature.

## Overview

The tech spec translates product intent into an implementation plan that fits the existing
codebase, documents architectural choices, and makes the work easier for agents to execute and
for reviewers to evaluate.

If you can write files, write it to `specs/<id>/TECH.md`, where `<id>` is one of:

- a GitHub issue id prefixed with `gh-` (for example `specs/gh-4567/TECH.md`);
- a short kebab-case feature name (for example `specs/export-csv/TECH.md`).

Match the id used by the sibling `PRODUCT.md` when one exists. `specs/` should contain only
id-named directories as direct children. If you cannot write files, return the full spec text in
your output and say which path it belongs at. Never claim a file was written when it was not.

## When to use

Use this skill when the implementation spans multiple modules, has meaningful architectural
trade-offs, or when reviewers will benefit from seeing the plan before or alongside the code. For
pure UI changes or straightforward fixes, a tech spec is often unnecessary.

Prefer to have a `PRODUCT.md` first so the technical plan is anchored to agreed behavior. If the
implementation is still too uncertain, build a throwaway prototype first and write the tech spec
from what you learned.

## Research before writing

Before drafting, read the product spec (if any), inspect the relevant code, and identify the
main files, types, data flow and ownership boundaries. Do not guess about the current
architecture when the code can be inspected.

When referencing code, prefer commit-pinned references so future readers can inspect exactly
what you researched. Record the commit you inspected (for example the output of
`git rev-parse HEAD`) and, when the repository has an accessible remote, make file references
links to the matching `blob/<commit>/path#Lx-Ly` URL. If you cannot run git or the repository
has no remote, give plain `path:line` references and say which commit or branch you read.

## Structure

Required sections:

1. **Context**: what is being built, how the current system works in the area being changed, and
   the most relevant files with line references. Combine the problem, current state and relevant
   code into one grounded section. Reference `PRODUCT.md` for user-visible behavior rather than
   restating it.
2. **Proposed changes**: the implementation plan. Which modules change, new types, APIs and
   state, data flow, ownership boundaries, and how the design follows existing patterns. Call out
   trade-offs when more than one reasonable path exists.
3. **Testing and validation**: how the implementation will be verified against the product
   behavior. This section owns all verification: unit tests, integration tests, manual steps and
   any other evidence. Reference the numbered Behavior invariants from `PRODUCT.md` directly
   rather than restating them; each important invariant should map to a concrete test or
   verification step.
4. **Parallelization** (only if your harness can run parallel sub-agents; otherwise skip this
   section): say whether parallel work would meaningfully reduce time or isolate work. For each
   proposed agent give its role and subtask, the working directory or git worktree it uses so
   agents do not collide, its branch and how its work lands, and which files it owns. Say which
   steps can run in parallel and which must be sequential. When you propose no parallelization,
   briefly say why (for example the task is small or tightly coupled) so reviewers can challenge
   it.

Optional sections, included only when they add signal. Omit the heading entirely if empty.

- **End-to-end flow**: only when tracing the path through the system tells you something the
  Proposed changes do not.
- **Diagram**: a Mermaid diagram only when a visual explains the design faster than prose.
- **Risks and mitigations**: when there are real failure modes, regressions, migration concerns
  or rollout hazards.
- **Follow-ups**: deferred cleanup or future work worth naming.

## Length heuristic

- Single-file change with a clear approach: skip the tech spec or keep it under about 40 lines.
- Multi-module change with some ambiguity: about 80-150 lines.
- Large cross-cutting or novel change: longer is fine when every section earns its place.

If Context and Proposed changes describe the same files from different angles, collapse them.

## Writing guidance

- Ground the plan in the actual codebase structure and patterns.
- Prefer concrete implementation guidance over generic architecture language.
- Explain why the proposed design fits this repository.
- Reference `PRODUCT.md` for behavior instead of restating it.
- Each section must earn its place.

## Keep the spec current

Approved specs may ship in the same pull request as the implementation. Update `TECH.md` there
when module boundaries, sequencing, risks or the validation strategy change. The checked-in spec
should describe the implementation that actually ships.

## Related skills

- `write-product-spec`
- `spec-driven-implementation`

<!-- Adapted from warpdotdev/common-skills (MIT), skill "write-tech-spec". See NOTICE. -->
