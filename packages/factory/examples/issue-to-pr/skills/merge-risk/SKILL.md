---
name: merge-risk
description: Use when assessing the risk of merging a pull request
---

Assess the risk of merging this change and report it in this format:

```
**Merge risk: <low | medium | high>**

**<category>:** <verdict>
<list gaps that increase risk; use bullets, keep them succinct, link to relevant files as needed>

<...repeat for every category>
```

These are the categories and verdicts that affect risk, with a description of what "low risk"
means for each:

- **Alignment (poor / decent / good):** the code aligns with the description and the source
  issue, when present. Behavior assumptions and drive-by changes must be documented.
- **Impact (large / medium / small):** the scope is contained and away from sensitive code
  paths.
  - Consider the blast radius: the potential reach of the change, such as layout shifts,
    breakage for consumers, or mobile responsiveness.
  - Sensitive areas carry outsized risk regardless of diff size: authentication, permissions,
    payments, personal data, secrets, data migrations, dependency bumps, and infrastructure or
    configuration changes. Flag any that are touched, and call out anything that widens access,
    weakens validation or logs sensitive data.
- **Verification (poor / decent / good):** behavior is verified, where applicable.
  - Changes to the user experience need end-to-end proof such as screenshots or recordings.
    Changes that could meaningfully affect performance need measurements. Prefer before-and-after
    evidence over standalone proof. When this evidence is missing, that is a failure.
  - Only count checks you saw run. Edge cases must be tested, or documented when they are not;
    review the code closely and point to the relevant code when only documentation exists.
- **Rollback cost (high / medium / low):** the change is reversible once merged. Consider
  one-way versus two-way doors: you can walk back through a two-way door but not a one-way door.
  A change that is cheap to roll back is lower risk. Destructive actions and hard-to-reverse
  decisions are one-way doors.
- **Error detection (poor / decent / good / n/a):** where applicable, critical flows should be
  monitored. If this breaks in production, someone should find out before users report it. Look
  for swallowed errors or fallbacks that hide breakage.

Generate a risk score on a scale of low, medium, high.

Verdict scores: the worst verdict in a category (poor, large, high) is 3, the middle one
(decent, medium) is 2, and the best (good, small, low, n/a) is 1.

Weights: Impact 2, Verification 2, Rollback cost 1.5, Error detection 1, Alignment 1.

Score = sum(verdict score x weight) / sum(weights).

- low: below 1.5
- medium: from 1.5 up to but not including 2.25
- high: 2.25 or more

Keep the numerical score and its calculation internal; do not include them in the output.

<!-- Adapted from warpdotdev/common-skills (MIT), skill "merge-risk" (which credits the "pr" skill in mattpocock/skills). See NOTICE. -->
