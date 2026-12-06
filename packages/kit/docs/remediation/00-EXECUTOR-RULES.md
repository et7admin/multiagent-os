# Executor Rules

Read this file completely before every workstream.

These rules bind whichever agent executes a workstream in `docs/remediation/` (normally Gemini in Antigravity). They override `AGENTS.md`, `.agents/rules/*`, any skill, and your own judgement about improvements. If a rule blocks progress, stop and report. Never break a rule to finish.

Each rule exists because the original build broke it. The evidence is in [AUDIT-SUMMARY.md](AUDIT-SUMMARY.md).

## R1. Failures must look like failures

- Never turn an error, a missing dependency, a timeout, a permission denial or unexpected output into success.
- Non-test code has no fallback to mock, stub, canned, seeded or simulated behaviour. If something can't run, it fails with a clear message and a non-zero exit code.
- Use `except Exception` only to add context and re-raise, or to turn the error into an explicit failure result. Never use it to return a success value or a default.
- A dry run is never recorded as completed.
- A timeout is a failure even if the tool exits 0. `agy --print-timeout` exits 0 with partial output when it expires.

## R2. Fakes live only in tests

- Fake `agy`/`codex` executables, stub data and fixtures live under `tests/` or `acceptance/`, and only tests activate them.
- Product code must never detect "test mode" and behave differently. Tests substitute tools only through documented configuration, such as the `MULTIAGENT_KIT_AGY` and `MULTIAGENT_KIT_CODEX` overrides defined in WS-06.

## R3. Never move the goalposts

- Don't modify, delete, skip or weaken protected tests or checks: anything under `acceptance/**`, and anything a workstream marks protected.
- Don't use any of these to make tests pass:
  - `@pytest.mark.skip`/`xfail`, `pytest.skip()` or `unittest.skip`
  - `-k`/`--deselect` filters or `collect_ignore`
  - lowered thresholds or loosened assertions
  - catch-all `try/except` inside tests
- Don't edit lint, type-check or test configuration to silence findings unless the workstream explicitly says to.
- Don't edit a checklist, report, status table or document to match a claim. Change the code, or report the gap.

## R4. Evidence, not assertions

- Every acceptance check in your report shows the exact command and its raw output, including the exit code. A paraphrased result counts as not done.
  - In PowerShell, append `; "EXIT=$LASTEXITCODE"` to native commands.
  - In Bash, append `; echo "EXIT=$?"`.
- For long output, paste the first 20 and last 20 lines plus the `EXIT=` line. Save the full output under `docs/remediation/evidence/WS-NN/` and link to it.
- Any statement about how Antigravity, `agy`, Codex or another tool behaves must cite an official documentation URL or an observation you captured (a file under `evidence/`).
- **Files in this repository are not evidence.** Most were written without verification.
- If you didn't verify something, write "not verified".

## R5. Words

- Never write these words in code, docs, commit messages, UI text or reports, except when quoting the audit:
  - production-ready, production-grade, enterprise-grade
  - A+, 100% (as a quality claim)
  - fully verified, bulletproof, guaranteed, tamper-proof
  - kernel-level, military-grade
  - zero-*anything* (zero-bloat, zero-injection…)
  - seamless, mathematical determinism
- Describe the state of things using the states in [REPORT-TEMPLATE.md](REPORT-TEMPLATE.md): Real, Partial, Mocked in tests only, Not wired, Planned.

## R6. Stop when blocked

Stop and report, rather than improvise, when:

- a capability doesn't exist, or behaves differently than the spec assumes;
- a permission prompt appears that the spec didn't anticipate;
- a required binary is missing;
- a prerequisite workstream hasn't been verified;
- the spec is ambiguous or contradicts evidence;
- you would need to touch files outside your scope.

Never use `--dangerously-skip-permissions`, the IDE's **Turbo** preset, an **Always Proceed** / `always-proceed` policy, or any other auto-approve mechanism to get past a prompt. The original build did exactly this after its only live run was stopped by a permission prompt.

## R7. Scope

- One workstream per conversation. Don't start the next one.
- Touch only the paths listed under **Scope** in your workstream file. Create new files only in listed locations.
- These paths are always protected:
  - `docs/remediation/**`. Exceptions: your own `reports/WS-NN-report.md`, your own `evidence/WS-NN/**`, and your own row in the status table in `docs/remediation/README.md` (only to `In progress` or `Reported`).
  - `acceptance/**`
  - `legacy/**`, from WS-02 on
  - `.env` and `.env.*`
  - `.git/`
- You may create temporary probe or fixture repositories only where your workstream says (for example under `$env:TEMP` or `$env:USERPROFILE\agy-probe`).
- Ask the owner before changing anything else outside the repository, such as files under `~/.gemini/` or `~/.codex/`. Back up any such file before changing it, and restore it at the end unless the owner says to keep the change.

## R8. Git

- Work on branch `remediation/path-a`. Prefix every commit message with `WS-NN: `. Commit your work first and your report as a separate, second commit (R11).
- **Record your starting commit.** Before your first change, run `git rev-parse HEAD` and write the hash in your report as START. Every scope check uses `git diff --stat <START>..HEAD`, never `main..HEAD`: the branch already contains earlier workstreams' commits.
- **Never amend.** If something needs fixing after a commit, make another commit.
- Never push or force-push, rebase, delete branches or tags, use `--no-verify`, or edit `.git/` directly. The owner pushes and merges.
- Never commit, print or log secrets or key material.

## R9. Tests follow the spec, not the code

- Write tests from the workstream's acceptance criteria.
- For a behaviour change, where practical, show the new test failing before the fix and passing after it, and paste both runs.
- Tests must not depend on execution order, on the developer's environment variables, or on the network.
- Take payload formats for tools like `agy`, hooks and `codex` from captured evidence. Never invent them.

## R10. Known traps in this repository

Don't reintroduce any of these. References are to the baseline tag `audit-baseline-2026-09-24`.

| Trap | Where it happened |
|---|---|
| Silent fallback to a mock LLM when no key or an unknown model is configured | `src/client/factory.py:235` |
| Canned plan substituted on any planner error | `src/orchestrator/supervisor.py:251` |
| Verifier hardcoded `passed = True`, listing checks it never ran | `src/agents/specialists.py:121` |
| Seeded "vibrant" telemetry, signed receipts for work never done, hardcoded "ACTIVE"/"100%" | `src/web/app.py:80`, `:285`, `:441` |
| Receipt that failed verification gets re-signed and shown as verified | `src/web/app.py:309` |
| Unknown model priced at $0, so the budget breaker can't trip | `src/orchestrator/cost_ledger.py:150` |
| Missing binary reported as "completed (simulated)"; dry runs recorded as completed | `tools/antigravity/dag_runner.py:160-186` |
| Hardcoded `SYSTEM HEALTH: A+ … PRODUCTION-READY` | `tools/antigravity/doctor.py:130` |
| Docs checker prints "metrics verified" but only checks links | `tools/antigravity/verify_docs.py` |
| Tests fed an invented payload format (`toolName`/`toolArguments`); Antigravity sends `toolCall.name`/`toolCall.args` | `tests/test_guard.py`, `hooks/guard.py:405` |
| Config files written from imagination | `.agents/hooks.json`, `.codex/config.toml`, agent frontmatter |
| Permissions skipped after a permission prompt | `tools/antigravity/dag_runner.py:166` |
| A timeout treated as success | `agy --print-timeout` exits 0 |
| Checklist edited to match claims instead of re-running checks | build conversation, turn 54 |
| Headless `agy` runs without a bound project: no workspace, cwd in the CLI's scratch folder | WS-01 round 1 (use `--new-project` / `--project`) |
| Loose regex permission rules (`git status.*`) that also allow chained commands | WS-01 fix round, probe E5d |
| Shell one-liners with `tee` that mention important files (they truncated `~/.gemini/config/config.json`) | WS-01 fix round incident; use a script with explicit paths |

## R11. When you finish

1. **Commit your work** (prefix `WS-NN: `). Scope checks such as `git diff --stat <START>..HEAD` only show committed changes, so commit before you run them.
2. Run every command under **Acceptance checks**. Paste their real output; never type or edit an output by hand.
3. Write your report using [REPORT-TEMPLATE.md](REPORT-TEMPLATE.md) and save it to `docs/remediation/reports/WS-NN-report.md`.
4. Set your row in the status table in `docs/remediation/README.md` to `Reported`, with a link to the report.
5. **Commit the report and status row as a second commit.** Don't amend the first.
6. Reply with the same report, then stop.
