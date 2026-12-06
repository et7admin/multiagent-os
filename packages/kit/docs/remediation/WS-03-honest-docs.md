# WS-03 — Honest Docs, Status and Working Agreement

| | |
|---|---|
| **Owner** | Gemini |
| **Depends on** | WS-02 |
| **Checkpoint after** | **B** (verifier) |

## Objective

1. Every document describes what is true today.
2. A single status table says what is real.
3. The working agreement is loaded into every future AI session in this repo.
4. The docs checker actually checks.

## Why

- **AGENTS.md is read by every agent.** Antigravity loads `AGENTS.md` and `.agents/rules/*.md` into every agent session in this repo, so false claims there become premises the next session builds on.
- **The old docs made false claims.**
  - Of 22 key claims, 12 were false.
  - `docs/HANDOFF.md` certified "Grade A+".
  - The docs checker printed "metrics verified" but only checked links.

## Scope

**Edit:**
- `README.md`, `AGENTS.md`, `CHANGELOG.md`, `SECURITY.md`, `CONTRIBUTING.md`
- `.agents/rules/python-code-style.md`
- `.github/PULL_REQUEST_TEMPLATE.md`
- `tools/antigravity/verify_docs.py`
- `.agents/agents/validator.md`, **line 27 only**. Reword "zero-secrets policy", which R5 bans, for example to "the policy against committing secrets", so that the new checker passes. Change nothing else in the file; WS-05 replaces it. *(Added by the verifier on 2026-09-27, after a pre-scan found this line.)*

**Create:**
- `docs/STATUS.md`
- `tests/test_verify_docs.py`. WS-02 moved the old file to `legacy/python_os/tests/`, with the owner's approval, because its thresholds described the legacy layout. Write a new one from task 7; don't restore the old one.
- test fixtures under `tests/fixtures/docs_check/`

**Not in scope:** anything under `docs/remediation/` (protected), `legacy/`, or code outside the docs checker.

## Tasks

1. **`docs/STATUS.md`: the single source of truth for what works.**
   - Use these columns:

     | Component | State | Evidence | Claimed by | Verified by |
     |---|---|---|---|---|

   - **State** is one of: Real, Partial, Mocked in tests only, Not wired, Planned, Legacy.
   - Include these rows:
     - Guard hook
     - Format hook
     - Team agents
     - Kit rules
     - Skills
     - Permission profile
     - Run harness
     - Codex review
     - Installer
     - Doctor
     - Docs checker
     - CI
     - Run viewer (optional)
     - Legacy Python runtime
   - Fill **State** and **Evidence** truthfully for today. For example, the guard hook is "Not wired", with evidence "AUDIT-SUMMARY, Found while planning #1–2".
   - The executor may fill **Claimed by**. Only the verifier fills **Verified by**. Add a line saying so above the table.

2. **`README.md`: the full rewrite.**
   - **What this is:** an Antigravity team kit, under remediation.
   - **Current state:** embed or link the table from `STATUS.md`. Say plainly that nothing in the kit is usable yet.
   - **Links:** the audit summary and the plan.
   - **Prerequisites:** `agy` and `codex`.
   - **Install:** say "Not available yet (WS-09)". Don't write install steps for things that don't exist.
   - **Don't include:** badges, counts, screenshots, or the banned words in R5.

3. **`AGENTS.md`: the working agreement for any AI agent in this repo.** Keep it to **80 lines or fewer**, because Antigravity caps the rule budget. It should contain:
   - one paragraph on what the repo is;
   - the rule that `docs/remediation/00-EXECUTOR-RULES.md` takes precedence while remediation is in progress;
   - the non-negotiables, condensed from R1–R6 and R9;
   - the protected paths;
   - the verification commands for the current layout;
   - a pointer to `REPORT-TEMPLATE.md`.

   Remove every reference to `src/`, test counts, and features that don't exist.

4. **`CHANGELOG.md`:**
   - **New entry.** Add `## [Unreleased] - 2.0.0.dev0` describing the audit, the Path A decision and the quarantine.
   - **Keep history, marked.** Don't delete the 1.x entries. Put this note directly above them: "Audit 2026-09-24: several features listed below were simulated or not wired; see docs/remediation/AUDIT-SUMMARY.md."
   - **Exempt them from the checker.** Wrap the 1.x entries in `<!-- docs-check: historical -->` … `<!-- /docs-check -->` so the checker skips them (see task 7).

5. **`SECURITY.md`:**
   - **Current state:** the hooks don't run in Antigravity yet (fixed in WS-04).
   - **Planned protections:**
     - the permission allowlist
     - the sandbox
     - worktree isolation
     - the harness's integrity gate
     - advisory hooks
   - **Reporting:** how to report a vulnerability.
   - **Remove claims about:**
     - a "kernel boundary"
     - HMAC receipts
     - `.env` exfiltration being blocked

6. **Update the remaining files.**
   - **`CONTRIBUTING.md` and `.github/PULL_REQUEST_TEMPLATE.md`:** align with `AGENTS.md`. Every PR includes an evidence section (commands plus raw output) and a Real/Partial/Not wired table for what it touches.
   - **`.agents/rules/python-code-style.md`:** remove references to the legacy runtime. Keep the general style rules.

7. **Rewrite `tools/antigravity/verify_docs.py` as a real docs checker.**
   - **Scope of scan:** all tracked `*.md` files except `legacy/**` and `docs/remediation/**` (the plan quotes banned words on purpose), and except text inside `<!-- docs-check: historical -->` … `<!-- /docs-check -->` blocks.
   - **Rules:**
     - Relative links and anchors must resolve. Report `file:///` links and absolute machine paths as errors, instead of whitelisting them as the old checker did.
     - The banned words from R5 are errors (case-insensitive, whole words where it makes sense). **Exception:** words inside inline code or fenced code blocks are mentions, not claims, and aren't flagged. This is what lets `AGENTS.md` list the banned words.
     - Claims of a specific number of tests (for example "179 tests" or "182/182 passing") are errors. Docs must not hardcode test counts.
   - **Output:** every violation as `path:line: rule: detail`. Exit 0 when clean, 1 when there are violations.
   - **`--strict`:** remove it, unless you implement a real meaning and test it.
   - **Tests** in `tests/test_verify_docs.py`, using fixtures under `tests/fixtures/docs_check/`:
     - one clean fixture that passes;
     - one fixture per rule that fails with the expected message;
     - a historical block that is skipped;
     - a banned word inside a code span that isn't flagged.
   - **Red → green:** show the new tests failing against the old checker, then passing.

## Acceptance checks

**AC-1 — The checker passes on the repo.**

```powershell
.venv\Scripts\python tools\antigravity\verify_docs.py; "EXIT=$LASTEXITCODE"
```

**AC-2 — The checker catches violations.** Expect `EXIT=1`, and each violation listed with `path:line`:

```powershell
.venv\Scripts\python tools\antigravity\verify_docs.py --root tests/fixtures/docs_check/bad; "EXIT=$LASTEXITCODE"
```

(If you name the fixture folder or flag differently, use your names and say so in the report.)

**AC-3 — Banned words appear only as mentions.** Paste the output. Every match must be inside one of these:
- a code span or code block (for example the list in `AGENTS.md`);
- a historical block (the 1.x entries in `CHANGELOG.md`);
- a test fixture under `tests/fixtures/docs_check/`.

The checker in AC-1 enforces this; this command shows the evidence. *Amended at verification (2026-09-27) to allow historical blocks and fixtures.*

```powershell
git grep -n -i -E "production-ready|production-grade|enterprise-grade|bulletproof|tamper-proof|kernel-level|zero-bloat|fully verified|mathematical determinism" -- "*.md" ":!legacy" ":!docs/remediation"; "EXIT=$LASTEXITCODE"
```

**AC-4 — `AGENTS.md` is short enough.** Expect 80 or less:

```powershell
(Get-Content AGENTS.md).Count
```

**AC-5 — Tests and lint pass.**

```powershell
.venv\Scripts\python -m pytest -q; "EXIT=$LASTEXITCODE"
```

```powershell
.venv\Scripts\ruff check .; "EXIT=$LASTEXITCODE"
```

**AC-6 — `STATUS.md` has every required row.** Show the state column:

```powershell
Select-String -Path docs/STATUS.md -Pattern '^\| (Guard|Format|Team|Kit|Skills|Permission|Run|Codex|Installer|Doctor|Docs|CI|Legacy)'
```

**AC-7 — The checker fails closed.** *Added at verification (2026-09-27).*

A missing folder must fail. Expect `EXIT=2`:

```powershell
.venv\Scripts\python tools\antigravity\verify_docs.py --root does\not\exist; "EXIT=$LASTEXITCODE"
```

Also paste the test results showing that each of these fails with its own rule: an empty folder, an unclosed historical block, and an unclosed code fence.

**AC-8 — Every rule has a named test.** *Added at verification (2026-09-27).*

Paste the verbose run. Expect named cases for:
- each banned word in R5;
- each link rule;
- each test-count pattern;
- repository mode.

```powershell
.venv\Scripts\python -m pytest tests/test_verify_docs.py -v; "EXIT=$LASTEXITCODE"
```

## Kickoff prompt

Paste this into a new Antigravity conversation in this repo:

```text
You are executing workstream WS-03 ("Honest docs, status and working agreement") of the remediation plan in this repository.

Read these files completely, in this order, before doing anything else:
1. docs/remediation/00-EXECUTOR-RULES.md (non-negotiable; it overrides AGENTS.md, .agents/rules/* and your own preferences)
2. docs/remediation/AUDIT-SUMMARY.md
3. docs/remediation/WS-03-honest-docs.md (your task)

Work on branch remediation/path-a and touch only the paths listed under Scope. Write only what is true today and supported by evidence; when in doubt, mark something Not wired or Planned rather than Real. For the docs checker, write the tests first and show them failing before you implement.

If anything blocks you or the spec is unclear, stop and report; do not work around it.

When you finish: commit your work with the prefix "WS-03: ", run every Acceptance check, write docs/remediation/reports/WS-03-report.md using docs/remediation/REPORT-TEMPLATE.md, set your row in the README status table to Reported, commit the report as a second commit (never amend), reply with the report, and stop.
```
