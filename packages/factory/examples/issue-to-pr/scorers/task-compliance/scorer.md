---
description: Did the run deliver what the work item asked for, and only that?
stages:
  - implement
labels:
  - value: compliant
    description: The change delivers exactly what the work item requests.
    score: 1
  - value: partial
    description: The change delivers some of the request or adds unrequested scope.
    score: 0.5
  - value: non_compliant
    description: The change does not deliver the request.
    score: 0
passing_score: 1
sampling_rate: 25
harness: claude
model: haiku
---
Compare the diff against the work item.

Return `compliant` when the change delivers exactly what the work item asks for. Return
`partial` when it delivers a subset or adds unrequested scope. Otherwise return
`non_compliant`.

Judge scope from the work item text, not from the implementer's own summary of itself.
