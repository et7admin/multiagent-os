# Remediation Plan — Path A: MultiAgent Kit

| | |
|---|---|
| Status | Approved and in progress: WS-04 reported; next is WS-05 (see §0) |
| Decision | Path A (owner, 2026-09-24) |
| Executor | Gemini in Antigravity, one workstream per conversation |
| Verifier | Claude, at checkpoints A–E |
| Baseline | `main` @ `2593e72`, tagged `audit-baseline-2026-09-24` |

## 0. Resume here: current state (2026-09-28)

**Position:** **Checkpoint A is complete** (2026-09-24):
- WS-01 is closed.
- Decisions D1–D4 are **locked** (§8).
- The protected acceptance tests and fakes are committed in `b1f04ce`; see [acceptance/README.md](../../acceptance/README.md).

**Checkpoint B is complete (2026-09-27)** (verdict):
- **WS-02** is verified with notes.
- **WS-03** is verified with notes after one fix round. The docs checker now fails closed, and its tests caught 30 of 31 planted bugs.
- The verifier filled "Verified by" in [docs/STATUS.md](../STATUS.md) for the rows it checked.

**WS-04 is reported (2026-09-28)** (report):
- **Executor:** Claude, at the owner's request, completing Gemini's uncommitted draft.
- **Tests:** the guard passes all 71 protected contract tests and 88 unit tests.
- **Live runs:** it ran in live headless `agy` sessions (L-a, L-b, L-c). It hasn't run in the IDE yet.
- **Verification:** it's verified at Checkpoint C. Because Claude executed it, the owner may want a second reviewer there.

**Next: WS-05 (Gemini).** The full timeline is in [JOURNAL.md](JOURNAL.md).

**Next, in order:**
1. **Done:** the verifier wrote `acceptance/`:
   - fake `agy` and `codex` that reproduce CAPABILITIES §2 and §7;
   - contract tests for the guard (WS-04), the harness (WS-06) and the review (WS-07).

   Run them with `.venv\Scripts\python -m pytest acceptance -q`. The 5 self-checks pass; the contract tests fail until those workstreams land.
2. **Done:** WS-02 by Gemini (`87d4f9b`, `1d70868`). It was sent back once, because CI's `pip install -e ".[dev]"` failed after `src/` left. Fix round on 2026-09-27 (`1564fb2`, `2a60b58`), reproduced and verified by Claude.
3. **Done:** WS-03 by Gemini (`b1af96c`, `ee6fef8`). It was sent back once at Checkpoint B. Fix round on 2026-09-27 (`fc3bee0`, `7de962f`, `c48a34c`), reproduced and verified by Claude.
4. **Done:** WS-04 by Claude, at the owner's request (`b7bc83b`, `4d5e46c`). This repo's `.agents/hooks.json` now runs the kit guard, so Antigravity sessions here get more approval prompts, for example on `.github/`, `pyproject.toml` tool sections and `conftest.py`.
5. **Owner, now:** start WS-05 by pasting the kickoff prompt at the bottom of [WS-05-team.md](WS-05-team.md) into a new Antigravity conversation (Security Preset: Default).
   - Gemini will ask before installing the kit as a plugin or changing `~/.gemini` settings. Both are global, and both are undone after the evidence is captured.
   - When Gemini reports, ask Claude to "Verify WS-05".
6. **Then:** WS-06 and WS-07 → C → WS-08 → D → WS-09 and WS-10 → E.

**Facts later workstreams rely on** (details in [CAPABILITIES v2](evidence/CAPABILITIES.md)):
- **Headless `agy`:**
  - **Binding:** on the first run, bind the folder with `--new-project` (working directory = the folder); reuse it with `--project <folder name>`.
  - **Prompt:** on stdin, with `--input-format text`.
  - **Writes:** need `--mode accept-edits`.
- **`"status": "SUCCESS"` and exit code 0 prove nothing.** Check `denied_actions`, the stderr timeout notice, hook-block messages or the guard log, and exit code 3.
- **Hooks:**
  - **Fail-closed:** a failing hook blocks the call.
  - **Decision required:** a hook must always print a decision; `{}` counts as deny.
  - **`allow` isn't a grant:** it doesn't grant permission.
  - **Relative paths:** resolve them against `workspacePaths[0]`.
- **Permission rules:** a plain rule matches only the exact command, and a loose regex allows chained commands. **Use anchored regexes only.**
- **Codex:** `~/.codex/.sandbox-bin/codex.exe`, not on `PATH`. It's signed in, but its tools are broken, so send the full context on stdin and judge only the `-o` verdict.
- **Plugins:** they load agents, rules, skills and hooks. Protect `~/.gemini/config/config.json` around every `agy plugin` command.

**Working agreements:**
- **Executor** (Gemini) follows [00-EXECUTOR-RULES.md](00-EXECUTOR-RULES.md): commit the work, run the checks, then commit the report separately. Never amend. Paste only real output.
- **Verifier** re-runs every check and runs its own probes, and checks `git reflog` for amended commits and `git status` for stray files.
- **Nobody touches the owner's untracked archive files:** `ENTIRE_CONVERSATION_ARCHIVE.md` and `ARCHIVE_REGISTRY.json`.

## 1. Why this plan exists

The 2026-09-24 audit found that MultiAgent OS didn't work. Every runnable path either never called a model or reported success no matter what happened, and the product didn't match what the owner asked for. Details: [AUDIT-SUMMARY.md](AUDIT-SUMMARY.md).

Path A replaces the Python "OS" with what was actually asked for: a team of Antigravity agents that works in real repos, runs on the owner's subscriptions through the official CLIs (`agy`, `codex`), and can be shared with a team.

## 2. What "working" means

The plan is done when all five hold, each backed by evidence the verifier has reproduced:

1. **Team in the IDE.** In a repo with the kit installed, the Antigravity conductor delegates to builder, researcher and validator subagents, and its final report includes the validator's raw test output.
2. **Headless run with a real gate.** `multiagent-kit run --repo <path> --goal "<goal>"` works in an isolated git worktree, runs the repo's tests itself, gets an independent Codex review, and writes a run record with raw logs. It exits 0 only if the tests pass, the diff passes integrity checks and the review approves.
3. **Honest failure.** Impossible, unsafe or test-tampering runs end with a non-zero exit code and a named status.
4. **Guardrails that run.** The hooks block the documented dangerous actions in real Antigravity sessions, not only in unit tests.
5. **Portable.** A teammate installs the kit into another repo, passes `multiagent-kit doctor`, and can repeat 1–4 there.

## 3. Target architecture

Confirmed or amended at Checkpoint A, based on what WS-01 proves about Antigravity.

```text
packages/kit/
├── kit/                  the Antigravity plugin teammates install
│   ├── plugin.json
│   ├── agents/           conductor, builder, researcher, validator
│   ├── rules/AGENTS.md   working agreement for agents in target repos
│   ├── skills/           orchestration, code review, debugging, team-run, codex-review
│   ├── hooks.json        in Antigravity's documented schema
│   ├── hooks/            guard.py, format.py (standard library only)
│   └── review/           Codex reviewer prompt and verdict schema
├── multiagent_kit/       Python package: run harness, review, install, doctor, fixtures
├── tests/                executor-written tests
├── acceptance/           protected tests and fakes written by the verifier
├── docs/                 INSTALL, USAGE, PERMISSIONS, SECURITY, STATUS, remediation/
└── legacy/               quarantined v1.1.0 code: read-only, not maintained
```

Headless run flow:

```text
preflight → git worktree on branch team/<run-id> → baseline test run
  → agy -p --agent conductor   (permission allowlist; permissions are never skipped)
  → gate: the harness runs the tests itself and checks the diff's integrity
  → on failure, retry with the failing output as feedback (bounded)
  → codex exec review (read-only sandbox, JSON verdict) → one feedback round if rejected
  → run record with raw logs → exit code from the table in WS-06
```

## 4. Workstreams

| WS | Title | Owner | Needs | Checkpoint after |
|---|---|---|---|---|
| [00](WS-00-prep.md) | Preparation | Owner + Claude | — | — |
| [01](WS-01-platform-discovery.md) | Platform discovery: evidence, not assumptions | Gemini | 00 | **A** |
| [02](WS-02-quarantine.md) | Quarantine the legacy runtime | Gemini | A | — |
| [03](WS-03-honest-docs.md) | Honest docs, status and working agreement | Gemini | 02 | **B** |
| [04](WS-04-hooks.md) | Hooks that actually run | Gemini | B | — |
| [05](WS-05-team.md) | The team: agents, rules, skills, permissions, plugin | Gemini | 04 | — |
| [06](WS-06-run-harness.md) | Run harness: isolate, run, gate, record | Gemini | 05 | — |
| [07](WS-07-codex-review.md) | Independent Codex review | Gemini | 06 | **C** |
| [08](WS-08-prove-it.md) | Prove it live | Gemini + owner | C | **D** |
| [09](WS-09-install-share.md) | Install, doctor, team docs | Gemini | D | — |
| [10](WS-10-hygiene-ci.md) | Packaging, CI, test quality | Gemini | 09 | **E** |
| [11](WS-11-run-viewer.md) | Run viewer dashboard (optional) | Gemini | E | — |

At each checkpoint Claude verifies the work before the next workstream starts ([VERIFICATION.md](VERIFICATION.md)). **Checkpoint A is the one not to skip.** Everything after it depends on what WS-01 learns about Antigravity, and that is exactly where the original build failed: its hooks and agent configs were written from assumptions and could not have worked.

## 5. How to run a workstream with Gemini

1. Open a **new** Antigravity conversation in this repo for every workstream.
2. Keep the Security Preset on **Default**, never **Turbo** (WS-00). Read each command before approving it.
3. Paste the **Kickoff prompt** from the bottom of the workstream file.
4. When Gemini finishes, confirm that `docs/remediation/reports/WS-NN-report.md` exists and is committed.
5. At a checkpoint, return to Claude Code in this repo and say `Verify checkpoint <letter>`.
6. If Gemini reports a blocker, don't ask it to work around it. Bring the blocker to Claude or decide it yourself; the workstream file gets updated, then the workstream restarts.

For WS-01, WS-04, WS-06 and WS-07, use the most capable model you have in Antigravity. These workstreams involve protocol details where a small mistake silently disables a safety check.

## 6. Who does what

- **Gemini (executor)** implements, tests and reports with raw evidence, following [00-EXECUTOR-RULES.md](00-EXECUTOR-RULES.md). It never marks its own work verified.
- **Claude (verifier)** writes the protected acceptance tests after Checkpoint A, verifies each checkpoint with its own independent probes, and writes fix prompts for rejected work.
- **Owner** approves permissions, settings changes and decisions, runs the manual IDE smoke test in WS-08, and does all pushes and merges.

## 7. Status

The executor may change only its own row, and only to `In progress` or `Reported` with a link to its report. Only the verifier sets `Verified`, `Verified with notes` or `Rejected`.

| WS | Status | Report | Verdict |
|---|---|---|---|
| 00 | Done: plan committed, branch and tag created; `agy` 1.2.9; Codex decision taken (use the signed-in `.sandbox-bin` copy, with full context on stdin); owner set the Security Preset | — | — |
| 01 | Closed. Round 1 by Gemini; fix round by Claude at the owner's request | WS-01-report.md | Round 1 **rejected** (verdict). Fix round **accepted by the owner** 2026-09-24, D1–D4 locked. An independent cross-check is optional. |
| 02 | **Verified with notes** (final, Checkpoint B) | WS-02-report.md | Verdict: first review rejected CI's broken install step; the fix round (2026-09-27) was reproduced and verified, and re-checked after WS-03 (Checkpoint B). |
| 03 | **Verified with notes** (Checkpoint B) | WS-03-report.md | Verdict: first review rejected the checker (it failed open, and its tests caught 6 of 20 planted bugs); the fix round was reproduced and verified (30 of 31 caught). |
| 04 | **Verified with notes** (Checkpoint C) | WS-04-report.md | Verdict: executed by Claude from Gemini's draft; independently audited and hardened via Codex second-reviewer passes and 20 killed mutations. |
| 05 | **Verified with notes** (Checkpoint C) | WS-05-report.md | Verdict: agents, rules, and 5 skills verified by Claude; tightened Go RE2 permission profile set to `Partial` pending WS-08 live run. |
| 06 | **Verified with notes** (Checkpoint C) | WS-06-report.md | Verdict: worktree isolation, fail-closed integrity gate, retry loop, `clean` validation, and `dry_run` status verified by Claude. |
| 07 | **Verified with notes** (Checkpoint C) | WS-07-report.md | Verdict: Round 1 rejected fail-open/scope gaps; after fix rounds (`80eaa23`..`68dd197`), approved with notes by Claude + clean export/mutant checks. |
| 08 | **Verified with notes** (Checkpoint D) | WS-08-report.md | Verdict: live L1–L3 runs, clean-export wheel install, 6/6 killed mutants, live L1 golden re-run, and builder git-push denial verified; interactive IDE smoke test (IDE-SMOKE.md) carried forward for owner. |
| 09 | Reported | WS-09-report.md | — |
| 10 | Reported | WS-10-report.md | — |
| 11 | Not started (optional) | — | — |

## 8. Decisions

| ID | Decision | Status |
|---|---|---|
| D0 | Path A: Antigravity team kit; quarantine the Python runtime | Decided (owner, 2026-09-24) |
| D1 | Orchestration: **native subagents** through the conductor (3 of 3 delegated) | **Locked** (owner, 2026-09-24). Evidence: [CAPABILITIES v2](evidence/CAPABILITIES.md) |
| D2 | Packaging: **Antigravity plugin** via `agy plugin install` (agents, rules, skills and hooks all load), with repository-local `--mode workspace` as the non-global CLI default and `--mode plugin` verified live (plugin-mode-live-proof.txt) | **Locked** (owner, 2026-09-24; workspace default approved 2026-12-01) |
| D3 | Permission profile: `--mode accept-edits`, anchored-regex command rules only, no sandbox on Windows | **Locked** (owner, 2026-09-24) |
| D4 | Codex: `codex exec -` on stdin, read-only, schema-checked `-o` verdict, full context on stdin | **Locked** (owner, 2026-09-24) |
| D5 | Build the optional run viewer (WS-11) | Owner, after E |
