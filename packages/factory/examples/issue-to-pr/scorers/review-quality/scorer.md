---
description: Did the review report actionable findings with locations and corrections?
stages:
  - review
labels:
  - value: actionable
    description: Every finding has a location, an impact and a correction.
    score: 1
  - value: vague
    description: Findings exist but lack locations or corrections.
    score: 0.5
  - value: empty_or_noise
    description: The report has no findings despite defects in the diff, or only irrelevant findings.
    score: 0
passing_score: 1
sampling_rate: 25
harness: claude
model: haiku
---
Evaluate the review stage's findings against the diff.

Return `actionable` when each finding names a file and line, states the impact and proposes a
correction. Return `vague` when findings identify real problems but lack detail. Return
`empty_or_noise` when the report misses evident defects in the diff or consists of restated
style preferences.
