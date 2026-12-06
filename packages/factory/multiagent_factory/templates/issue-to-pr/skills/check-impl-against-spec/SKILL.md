---
name: check-impl-against-spec
description: Compare a change's implementation against the approved spec and feed any material mismatches into the review findings. Use during review when an approved or repository spec is available in the prompt.
---

# Check implementation against spec

Use this skill only when spec text is available to you, for example an approved spec in the
prior stage outputs, a `specs/` folder in the repository, or spec content quoted in the work
item.

## Goal

Determine whether the implementation materially matches the approved spec. This supplements the
normal code review; it is not a separate output.

## Inputs

- The spec text. It may include product spec content (intended behavior, acceptance criteria) and
  tech spec content (implementation details, file changes).
- The diff under review.
- The work item, which may add scope or rationale.
- The repository contents, which you may read for context.

## Process

1. Read the spec and extract the concrete commitments it makes:
   - required behaviors (from the product spec);
   - required files or subsystems to change (from the tech spec);
   - stated constraints;
   - required follow-up steps, validation or migrations.
2. Compare those commitments against the actual implementation in the diff and the repository.
3. Treat small implementation-level adjustments as acceptable when they preserve the spec's
   intent. Do not flag harmless differences in naming, structure or low-level technique.
4. Flag a mismatch only when it is material, such as:
   - required behavior in the product spec is missing;
   - the implementation contradicts a spec decision;
   - the change introduces significant unplanned scope;
   - a required validation, migration or compatibility step from the tech spec is absent.

## Outputs

- Do not create a separate report.
- Fold spec-alignment findings into your normal review findings.
- Put broad spec-drift concerns in your summary.
- Attach a finding to specific lines only when the mismatch can be tied to changed lines in the
  diff.
- Treat material spec drift as at least a major finding.
- If the implementation matches the spec closely enough, do not add findings just to mention
  alignment.

## Boundaries

- Do not require a literal one-to-one implementation of the spec when the change achieves the
  same outcome safely.
- Do not speculate about spec details that are not actually present in the spec text you were
  given.
- Do not post to GitHub or any other service. Report only through your output.

<!-- Adapted from warpdotdev/common-skills (MIT), skill "check-impl-against-spec". See NOTICE. -->
