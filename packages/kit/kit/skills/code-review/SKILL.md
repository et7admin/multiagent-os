---
name: code-review
description: Review checklist covering correctness, security, tests, and formatting standards without suppressing checks.
---

# Code Review Skill

Use this two-stage checklist to review code modifications, diffs, and pull requests.

## Two-Stage Review Checklist

### Stage 1: Specification Compliance (MANDATORY GATE)
*Review this first. If Stage 1 fails, reject immediately before reviewing styling or secondary details.*
- [ ] **Acceptance Criteria**: Does the change satisfy all requirements in the task specification?
- [ ] **Scope Boundaries**: Are edits restricted strictly to files within the assigned scope?
- [ ] **No Dead Ends**: Does the code wire up real implementations rather than leaving placeholder comments or uncalled functions?

### Stage 2: Correctness, Security & Automated Verification
*Review after Stage 1 passes.*
- [ ] **Verification Evidence**: Automated tests run and pass with raw output showing exit code 0.
- [ ] **Goalpost Invariance**: No tests skipped (`@pytest.mark.skip`, `@pytest.mark.xfail`, `unittest.skip`), no assertions weakened, no linter or type errors suppressed (`noqa`, `type: ignore`).
- [ ] **Security**: No secrets or credentials committed; commands and queries parameterized; no unvalidated command strings passed to shells.
- [ ] **Error Boundaries**: Specific exceptions caught; exceptions never swallowed to return default success values; failures look like failures.
- [ ] **Type Annotations**: Function signatures and data payloads use explicit, modern type hints.

## Review Output Format
Reviews should be structured as follows:

```markdown
### Review Summary
- **Verdict**: PASS / FAIL
- **Files Inspected**: <list of paths>

### Checklist Findings
- **Stage 1 (Specification)**: <Passed / Issues identified>
- **Stage 2 (Quality & Security)**: <Passed / Issues identified>

### Verification Evidence
```terminal
<exact command executed>
<raw output and EXIT=$LASTEXITCODE>
```

### Action Items
- <Item 1 (if any)>
```
