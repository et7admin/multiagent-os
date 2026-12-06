---
name: spec-driven-implementation
description: Drive a spec-first workflow for substantial features by writing PRODUCT.md before implementation, writing TECH.md when warranted, and keeping both specs updated as implementation evolves. Use when starting a significant feature, planning agent-driven implementation, or when the user wants product and tech specs checked into source control.
---

# spec-driven-implementation

Drive a spec-first workflow for substantial features.

## Overview

Use this skill for significant features where a written spec will improve implementation
quality, reduce ambiguity or make review easier. Be pragmatic: not every change needs specs.

Specs usually live in:

- `specs/<id>/PRODUCT.md`
- `specs/<id>/TECH.md`

where `<id>` is a GitHub issue id prefixed with `gh-` (for example `specs/gh-4567/PRODUCT.md`) or
a short kebab-case feature name. `specs/` should contain only id-named directories as direct
children.

Specs should largely be written by agents, and checked into source control so they can be
reviewed and kept current with the code.

## When specs are required

Strongly prefer specs when the change is substantial:

- product or architectural ambiguity;
- an expected implementation size around 1,000 or more lines;
- deep or cross-cutting changes;
- risky behavior changes where regressions would be expensive;
- work where agent quality improves materially from clearer inputs.

Specs are often unnecessary for small local bug fixes, straightforward refactors and narrow UI
tweaks with little ambiguity. For pure UI changes the product spec is often useful while the tech
spec may be unnecessary.

## Workflow

### 1. Decide whether the feature needs specs

Evaluate size, ambiguity and risk. If specs will not meaningfully improve execution or review,
skip them and focus on verification.

### 2. Write the product spec first

Before implementation, create `PRODUCT.md` describing the desired behavior, using the
`write-product-spec` skill. It should define the problem being solved, the desired experience,
invariants and edge cases. If the feature has a visual design, ask for a mock and say explicitly
when none exists.

### 3. Write the tech spec when warranted

Use the `write-tech-spec` skill for substantial or ambiguous implementation work. Prefer a tech
spec when the implementation spans multiple subsystems, architecture matters, there are
meaningful trade-offs, or reviewers will gain more from reviewing the plan than the raw code. It
is acceptable to write it after a throwaway prototype when that gives a more accurate plan.

### 4. Implement the approved specs

After the specs are approved, build from the approved `PRODUCT.md` and `TECH.md`. In this
factory the approved spec text reaches you in the prior stage outputs; a person approved it at
the spec gate.

Keep `PRODUCT.md`, `TECH.md`, code changes and tests together so review sees the feature that
will actually ship. For large features you may optionally keep a `DECISIONS.md` that records
concrete product and technical decisions made along the way. These are optional aids.

### 5. Keep specs current during implementation

If the implementation departs from the spec, update the spec rather than leaving it stale.

- Update `PRODUCT.md` when user-facing behavior, success criteria or edge cases change.
- Update `TECH.md` when the approach, architectural boundaries, risks or the validation plan
  change.

### 6. Verify behavior against the spec

Before considering the work complete, make verification map back to the specs. Prefer tests that
validate the product behavior directly: unit and regression tests that follow the repository's
conventions, and integration tests for critical flows. Report only checks you actually saw run.

## Best practices

- Be pragmatic above all else.
- Write specs to improve the input quality for agents, not as ceremony.
- Keep product specs behavior-oriented and light on implementation.
- Keep tech specs implementation-oriented and grounded in current codebase patterns.
- Use review time to validate specs and behavior rather than to over-index on style nits.

## Related skills

- `write-product-spec`
- `write-tech-spec`

<!-- Adapted from warpdotdev/common-skills (MIT), skill "spec-driven-implementation". See NOTICE. -->
