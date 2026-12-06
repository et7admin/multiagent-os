---
name: write-product-spec
description: Write a PRODUCT.md spec for a significant feature, focused on detailed behavior and validation. Use when the user asks for a product spec, desired behavior doc, or PRD, wants to define feature behavior before implementation, or when the feature is substantial or behaviorally ambiguous enough that a written spec would improve implementation or review.
---

# write-product-spec

Write a `PRODUCT.md` spec for a significant feature.

## Overview

The product spec makes the desired behavior unambiguous enough that an agent can implement it
correctly and avoid regressions. Describe the feature purely from the consumer's perspective:
what they see, do and experience, and the invariants that must hold for them. Do not include
implementation details (internal types, state layout, module boundaries, data flow,
algorithms).

"User" means whoever consumes the surface being designed:

- For UI features: the person using the application.
- For a data model: the code that reads and writes that model.
- For an API, protocol or library: the callers of that API, such as other services, client code,
  plugins or agents.
- For a CLI tool or developer-facing surface: the developer invoking it.

Describe the shape of the surface, the operations available, what comes back, the invariants a
consumer can rely on, and the edge cases they must handle, without prescribing how the surface
is built underneath.

Implementation details, validation and test planning live in a companion `TECH.md`, produced by
the `write-tech-spec` skill. Writing the product spec is usually the first step of two: once
`PRODUCT.md` is agreed, write `TECH.md` for the same feature (or tell the requester that is the
expected next step). Write the product spec so the tech spec can be written directly from it.

## Where the spec goes

If you can write files, write it to `specs/<id>/PRODUCT.md`, where `<id>` is one of:

- a GitHub issue id prefixed with `gh-` (for example `specs/gh-4567/PRODUCT.md`);
- a short kebab-case feature name (for example `specs/export-csv/PRODUCT.md`).

`specs/` should contain only id-named directories as direct children.

If you cannot write files (for example you run with read-only tools), return the full spec text
in your output instead and say which path it belongs at. Never claim a file was written when it
was not.

## Before writing

Gather only the context you need: the id, a feature summary, the target users, key behaviors,
edge cases and how the feature will be validated. If something is missing and you can ask the
requester, ask. If you cannot ask interactively, list the missing context as explicit open
questions in your output rather than guessing.

If the feature has a visual or interaction design, ask whether a design mock exists and link it
under a short `## Design` heading, or write `Design: none provided` so the absence is explicit.
Skip this for purely backend work.

## Structure

Required sections:

1. **Summary**: 1-3 sentences describing the feature and the desired outcome.
2. **Behavior**: the meat of the spec. An exhaustive English description of how the feature
   works, written as numbered, testable invariants. Everything else stays thin so Behavior can
   be as long as the feature needs.

Optional sections, included only when they add signal. Omit the heading entirely if empty; do
not write "None" as a placeholder.

- **Problem**: only when the motivation is not obvious from the Summary.
- **Goals / Non-goals**: when scope is ambiguous or contested.
- **Design**: a link to a mock, or `Design: none provided`.
- **Open questions**: prefer inline `**Open question:** ...` next to the relevant behavior.
  Use a dedicated section only when several unresolved questions are worth collecting.

Do not include Validation, Success criteria or Testing sections. Validation and test planning
live in `TECH.md`. Write Behavior as numbered invariants that are testable on their own so the
tech spec can reference them directly.

## The Behavior section

Behavior is the spec. Describe, at minimum:

- default behavior and the happy-path flow;
- every visible state and the transitions between them;
- all inputs the consumer can provide and how the feature responds;
- empty states, error states, loading or pending states, and cancellation;
- edge cases a reasonable implementer would not think to ask about: permission denied, offline,
  timeouts, races between state changes, concurrent instances, stale or missing data,
  interactions with adjacent features;
- keyboard, accessibility and focus expectations where relevant;
- invariants that must always hold and behaviors that must not regress.

Length should match the feature. A trivial feature needs a handful of invariants; a complex one
needs many, with sub-sections per flow or state. Err toward enumerating one more edge case
rather than one fewer.

## Length heuristic

- Trivial fix or narrow tweak: no spec.
- Small feature (single module, few edge cases): about 30-60 lines in total.
- Medium feature (cross-module, several states): about 80-150 lines.
- Large or behaviorally rich feature: longer is fine, and most of the length belongs in
  Behavior.

If you write the same idea in Summary, Problem, Goals and Behavior, collapse the framing, not
the Behavior content.

## Writing guidance

- Prefer concrete, observable behavior over aspirational wording.
- Write Behavior as a list of invariants rather than prose where possible.
- Capture invariants that must not regress and edge cases that are easy to miss.
- Avoid implementation details unless unavoidable for the user experience.
- Each section must earn its place.

## Keep the spec current

Approved specs may ship in the same pull request as the implementation. As the implementation
evolves, update `PRODUCT.md` in that pull request when user-facing behavior changes. The
checked-in spec should describe the feature that actually ships.

## Related skills

- `write-tech-spec`
- `spec-driven-implementation`

## Example Behavior section

A sample for a hypothetical feature: exporting a table as CSV. It shows the expected shape:
numbered, testable, consumer-perspective invariants covering defaults, edge cases, malformed
input and cross-surface consistency, with one inline open question.

````markdown
## Behavior

1. A table view offers an "Export CSV" action. Choosing it downloads one file containing the
   rows currently matching the active filter, not the whole table.

2. The first line is a header row with the visible column titles, in their on-screen order.
   Hidden columns are not exported.

3. Values are comma-separated. A value containing a comma, a double quote or a line break is
   wrapped in double quotes, and embedded double quotes are doubled.

4. Empty cells export as empty values (two adjacent commas), never as the word "null".

5. Dates export in ISO-8601 (`2026-03-04`), independent of the viewer's locale.

6. When the filter matches no rows, the file contains only the header row and the action still
   succeeds.

7. While the export is being prepared, the action is disabled and shows a progress state. A
   second click cannot start a second export.
   - **Open question:** is there a row limit above which the export runs in the background and
     notifies the user, or does it always block?

8. If preparing the export fails, the user sees an error that says the export failed and can
   retry. No partial file is downloaded.

9. Changing the filter or sort while an export is preparing does not change the file that is
   already being prepared.

10. The file name is `<table-name>-<YYYY-MM-DD>.csv`, with characters that are invalid in file
    names replaced by `-`.
````

<!-- Adapted from warpdotdev/common-skills (MIT), skill "write-product-spec". See NOTICE. -->
