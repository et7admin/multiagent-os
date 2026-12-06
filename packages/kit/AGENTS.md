# Agent Working Agreement

This repository houses the MultiAgent Kit, currently undergoing remediation following the 2026-09-24 audit. All code and documentation must reflect ground-truth reality backed by verifiable evidence.

## Remediation Precedence
While remediation is active, [docs/remediation/00-EXECUTOR-RULES.md](docs/remediation/00-EXECUTOR-RULES.md) strictly binds every agent and takes precedence over this file, any `.agents/rules/*` file, any skill, and agent preferences.

## Non-Negotiable Rules
1. **Failures look like failures**: Never convert errors, missing dependencies, timeouts, or denials into success. Non-test code must never fall back to mocks, stubs, or simulated behavior.
2. **Fakes live only in tests**: Mock tools, stubs, and fixtures exist only under `tests/` or `acceptance/`.
3. **Never move the goalposts**: Do not skip, loosen, or suppress tests, assertions, or linter checks.
4. **Evidence, not assertions**: Every claim requires exact terminal commands, raw output, and exit codes.
5. **No banned words**: Avoid marketing claims (`production-ready`, `production-grade`, `enterprise-grade`, `A+`, `100%`, `fully verified`, `bulletproof`, `guaranteed`, `tamper-proof`, `kernel-level`, `military-grade`, `zero-bloat`, `seamless`, `mathematical determinism`). Use states: Real, Partial, Mocked in tests only, Not wired, Planned, Legacy.
6. **Stop when blocked**: Never improvise or use auto-approve mechanisms to bypass permissions.
7. **Test first**: Write tests from the acceptance criteria and show them failing before implementing fixes.

## Protected Paths
Never edit without explicit instruction:
- `docs/remediation/**` (except own report, evidence, and status row)
- `acceptance/**`
- `legacy/**`
- `.env` and `.env.*`
- `.git/`

## Verification Commands
Before completing any task, run:
```powershell
.venv\Scripts\python -m pytest -q
.venv\Scripts\ruff check .
.venv\Scripts\multiagent-kit docs check
```

## Reporting
Document all work using [docs/remediation/REPORT-TEMPLATE.md](docs/remediation/REPORT-TEMPLATE.md).
