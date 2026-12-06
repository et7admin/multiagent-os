## Description

Briefly describe the change and its architectural intent.

## Component State

Declare the state of every component touched by this pull request:

| Component Touched | State | Evidence / Notes |
|---|---|---|
| | Real / Partial / Mocked in tests only / Not wired / Planned | |

## Verification Checklist

Per our working agreement in [AGENTS.md](../AGENTS.md), every pull request requires fresh execution evidence.

- [ ] Automated tests pass (`.venv\Scripts\python -m pytest -q`)
- [ ] Linter checks pass clean (`.venv\Scripts\ruff check .`)
- [ ] Documentation integrity checker passes clean (`.venv\Scripts\multiagent-kit docs check`)
- [ ] No test assertions skipped (`skip`, `xfail`) or linter rules suppressed
- [ ] No banned words used as quality claims outside code spans
- [ ] Protected paths respected

## Fresh Verification Evidence

Paste exact commands and raw outputs (including exit codes):

```text
# Command:
# Output:
# EXIT=
```
