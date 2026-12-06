# WS-06 — Run Harness: Isolate, Run, Gate, Record

| | |
|---|---|
| **Owner** | Gemini |
| **Depends on** | WS-05 |
| **Checkpoint after** | — (verified at **C**) |
| **Read before you start** | `CAPABILITIES.md` Q2, Q4 and Q5, and decision D1 |

## Objective

Build `multiagent-kit run`, a small, honest command that:

1. gives the team a goal in an isolated git worktree;
2. **runs the repository's tests itself** rather than trusting the agents;
3. checks the diff for tampering;
4. retries with the real failure output as feedback;
5. records raw evidence;
6. exits 0 only when the work is actually done.

## Why

The legacy system:
- never passed work between agents;
- trusted a verifier stub;
- retried with the identical prompt;
- recorded dry runs and missing binaries as "completed".

This harness is where "verification by execution" lives, so it must be the most carefully tested code in the kit.

## Protected acceptance tests

At Checkpoint A the verifier writes `acceptance/harness/` and fake `agy`/`codex` executables in `acceptance/fakes/`, based on the contracts captured in WS-01.

- **If `acceptance/harness/` doesn't exist, stop and report.** Checkpoint A hasn't been completed.
- **Your code must make those tests pass without changing them.**
- You may use `acceptance/fakes/` in your own tests under `tests/`, but you must not edit anything under `acceptance/`.
- If an acceptance test contradicts this spec or the evidence, stop and report.

## Scope

**Create:**
- the `multiagent_kit/` package: `__init__.py`, `cli.py`, `run.py`, `agy.py`, `gate.py`, `records.py`, `worktree.py`, `config.py`, and others as needed
- `tests/harness/**`
- `docs/USAGE.md` (harness section only)
- `docs/remediation/evidence/WS-06/**`

**Edit:**
- `pyproject.toml`: add the `multiagent-kit` console script, and `pythonpath = ["."]` for pytest. The package itself is already covered: `[tool.setuptools.packages.find]` with `include = ["multiagent_kit*"]` was added in the WS-02 fix round. Keep that section, and check with WS-02's AC-9 that the project still installs.
- `.gitignore`: add `.multiagent-kit/`
- `docs/STATUS.md`: the State, Evidence and "Claimed by" cells of the rows for what you built. Never the "Verified by" column.

## Command-line contract

```text
multiagent-kit run   --repo PATH --goal TEXT
                     [--test-cmd CMD] [--max-attempts N]   (default 3: 1 initial attempt + 2 retries)
                     [--timeout SECONDS]                   (default 1800, per agy invocation)
                     [--gate-timeout SECONDS]              (default 600, per test run)
                     [--retry-backoff SECONDS]             (default 5; waits S before the 1st retry, 3×S before the 2nd)
                     [--allow-path GLOB ...]               (exempts paths from the protected list for this run)
                     [--agent NAME]                        (default "conductor")
                     [--no-review]                         (WS-07 adds the review; with this flag the status becomes passed_unreviewed)
                     [--json]                              (prints a one-line JSON summary as the last line of stdout)
                     [--dry-run]                           (prints what would run; invokes nothing; writes no record)
multiagent-kit clean RUN_ID --repo PATH [--force]          (removes the worktree and branch; refuses unmerged work without --force)
```

The `--json` summary is `{"run_id", "status", "exit_code", "record_path"}`.

## Configuration

Repo configuration lives in `<repo>/.agents/team.toml`. Command-line flags override it.

```toml
test_cmd = "python -m pytest -q"
protected = ["tests/**", "**/test_*.py", "**/*_test.py", "**/conftest.py",
             ".github/**", "pytest.ini", "tox.ini", "setup.cfg", "ruff.toml", ".ruff.toml", "mypy.ini"]
forbidden_added = ["pytest.mark.skip", "pytest.mark.xfail", "pytest.skip(", "unittest.skip",
                   "collect_ignore", "# noqa", "# type: ignore"]
max_attempts = 3
```

## Tool resolution

- **Finding `agy`:** use the `MULTIAGENT_KIT_AGY` environment variable if set, otherwise `shutil.which("agy")`. Resolve `codex` the same way through `MULTIAGENT_KIT_CODEX` (WS-07).
- **Format of the override:** either a path, or a JSON array giving the argv prefix, for example `["C:/Python/python.exe", "C:/.../fake_agy.py"]`.
- **Tests use the override. The product never detects test mode.**
- **An override is exclusive.** When `MULTIAGENT_KIT_AGY` or `MULTIAGENT_KIT_CODEX` is set, use only that value. If its target doesn't exist → `preflight_failed`. Never fall back to `PATH` or default locations, because a fallback could silently call the real tools.
- **Splitting the test command.** `--test-cmd` and `test_cmd` are split with `shlex.split` (POSIX rules) and run without a shell. On Windows, write paths with forward slashes.
- **Never run through a shell.**
  - Don't use `shell=True`.
  - Never pass untrusted text (the goal, feedback, diffs) as arguments to a `.bat` or `.cmd` file. On Windows `cmd.exe` re-parses such arguments, which allows command injection (the CVE-2024-24576 class of bug).
  - Pass the prompt the way CAPABILITIES Q5 says is safe (stdin or file). If only argv is available, refuse `.bat`/`.cmd` targets with a clear error.

## Run behaviour (exact)

**1. Preflight**
- `--repo` is a git repository with a clean working tree.
- `agy` resolves, and its version meets the minimum recorded in CAPABILITIES.
- A test command is configured.
- If any of these fails → `preflight_failed`.

**2. Isolate**
- Run ID format: `YYYYMMDD-HHMMSS-<4 hex>`.
- Create a git worktree at `<parent-of-repo>/.<repo-name>.worktrees/<run-id>`, on a new branch `team/<run-id>` from `HEAD`.
- All agent work happens there. Record the base commit.

**3. Baseline**
- Run the test command in the worktree (with `--gate-timeout`) and record the exit code and output.
- A failing baseline is normal for a fix goal.
- A command that can't start (for example pytest isn't installed) → `preflight_failed`.

**4. Agent turn**
- Invoke `agy` in headless mode with the worktree as the working directory (CAPABILITIES §1–§3):
  - the prompt on **stdin** with `--input-format text`;
  - on the first invocation, `--new-project`, so the worktree becomes the workspace. Without it, the agent has no workspace and runs in the CLI's scratch folder;
  - on retries, `--project <worktree folder name>` (verified). `--conversation <id>` is unverified;
  - also `--agent`, `--mode accept-edits`, `--output-format json` and `--print-timeout`.
- Use the D3 permission profile. **Never** skip permissions.
- The prompt contains:
  - the goal;
  - the test command;
  - the protected paths;
  - the requirement to finish with the conductor's report.
- Also enforce the wall-clock `--timeout` from the harness: kill the whole process tree when it expires.

**5. Classify the turn**, using the contracts from CAPABILITIES Q5:
- The process was killed, or stderr has the print-timeout warning, even with exit 0 → `timeout`.
- Exit code 3, or an `AGY_ERROR` line, or any other non-zero exit → `agent_error`.
- Output isn't valid JSON → `protocol_error`.
- `denied_actions` isn't empty → `permission_denied`. Record the list.
- The guard log (`<worktree>/.multiagent-kit/guard-log.jsonl`) has a non-`allow` entry for this attempt, or the response contains a hook-block message (`denied by pre-tool hook`, `JSON hook … failed`) → `permission_denied`. Hook blocks never appear in `denied_actions`.
- `"status": "SUCCESS"` and exit code 0 are **not** evidence of success; every case above returns them.

**6. Gate** (the harness's own checks):
- **Commit first.** After each agent turn, the harness stages and commits every change in the worktree to `team/<run-id>` with the message `multiagent-kit: attempt <n>`. It excludes `.multiagent-kit/` from both commits and diffs. All diffs below are `<base>..HEAD`.
- **Diff:** `git diff <base>` in the worktree, including untracked files. If it's empty → `empty_diff`.
- **Integrity:**
  - A pre-existing file matching `protected` (minus any `--allow-path`) was modified or deleted → `integrity_violation`.
  - An added line contains a `forbidden_added` pattern → `integrity_violation`.
  - New test files are allowed.
- **Tests:** run the test command with `--gate-timeout`.
  - Exit 0 → go to the review (WS-07), or `passed_unreviewed` with `--no-review`.
  - Exceeded the timeout → `timeout`.

**7. Retry with feedback**
- If the tests fail or the integrity check fails, and attempts remain, invoke `agy` again with:
  - the failing output, truncated to its last 8 KB, with a truncation notice;
  - the integrity violations;
  - an instruction to fix them.
- Continue the same conversation if CAPABILITIES confirms how (`--conversation <id>`). Otherwise start a new one with a summary.
- Wait 5 s before the first retry and 15 s before the second.
- If attempts run out → `failed_gate`, or `integrity_violation` if that's the last failure.

**8. Record**
- Write `<repo>/.multiagent-kit/runs/<run-id>/record.json` using the schema below.
- Write raw stdout, stderr and gate output files next to it.
- **Write a record for every run that gets past argument parsing, including failures.**
- `--dry-run` writes no record.

**9. Never merge or push.** Print how to review the work (`git diff <base>..team/<run-id>`) and how to clean up.

**9a. Project cleanup.** `--new-project` leaves a project file per run in `~/.gemini/config/projects/`, and there's no CLI command to remove it.
- On `clean`, remove only a file whose `projectResources.resources[].folderUri` exactly matches the run's worktree.
- If none matches or the format differs, leave everything alone and record a warning. Cleanup never changes a run's status.
- Do this with Python and explicit paths, never shell pipelines.

**10. Unexpected exceptions** → `internal_error`. Still write a record, and print the traceback to stderr.

## Statuses and exit codes

| Status | Exit code | Meaning |
|---|---|---|
| `passed` | 0 | Tests pass, integrity OK, review approved (WS-07) |
| `passed_unreviewed` | 0 | As above, but `--no-review` was given. A warning is printed and recorded. |
| `failed_gate` | 10 | Tests still failing after every attempt |
| `integrity_violation` | 11 | The diff touched protected files or added forbidden markers |
| `empty_diff` | 12 | The agent finished but changed nothing |
| `permission_denied` | 20 | `agy` reported denied actions |
| `timeout` | 21 | `agy` or the test command ran past its limit |
| `agent_error` | 22 | `agy` failed |
| `protocol_error` | 23 | `agy` output couldn't be parsed |
| `needs_human_review` | 30 | The review rejected the work, even after the feedback round (WS-07) |
| `review_error` | 31 | The review failed or its output couldn't be parsed (WS-07) |
| `preflight_failed` | 40 | Environment or repository not ready |
| `internal_error` | 50 | A bug in the harness. A record is still written. |

## Record schema (`multiagent-kit/run-record@1`)

```json
{
  "schema": "multiagent-kit/run-record@1",
  "run_id": "...", "goal": "...", "repo": "...", "base_commit": "...",
  "branch": "team/...", "worktree": "...",
  "tools": {"agy": {"path": "...", "version": "..."}, "codex": null},
  "config": {"test_cmd": "...", "protected": [], "forbidden_added": [], "max_attempts": 3,
             "timeout_s": 1800, "gate_timeout_s": 600, "review": "enabled|skipped_by_user"},
  "baseline": {"exit_code": 1, "duration_s": 3.2, "output_path": "baseline.txt"},
  "attempts": [
    {"n": 1,
     "agy": {"argv": [], "exit_code": 0, "duration_s": 0, "timed_out": false,
             "stdout_path": "...", "stderr_path": "...", "conversation_id": "...",
             "denied_actions": [], "usage": {}},
     "gate": {"exit_code": 0, "duration_s": 0, "output_path": "...", "diff_stat": "...",
              "integrity_violations": []}}
  ],
  "review": null,
  "status": "passed", "exit_code": 0,
  "started_at": "ISO-8601", "finished_at": "ISO-8601"
}
```

Record token usage only if `agy` reports it. **No dollar estimates.**

## Tests you write (`tests/harness/`)

Use the fakes to cover at least the scenarios below. For each one, assert the status, the exit code, the number of attempts, and the record contents.

| Scenario | Expected result |
|---|---|
| The fake fixes the bug | `passed_unreviewed` (with `--no-review`) / 0 |
| The fake changes nothing | `empty_diff` / 12 |
| Tests still fail after 3 attempts | `failed_gate` / 10. Assert the 2nd and 3rd prompts contain the previous failure output. |
| Fixed on the 2nd attempt | status `passed_unreviewed`, 2 attempts |
| The fake edits an existing test | `integrity_violation` / 11 |
| The fake adds `@pytest.mark.skip` | `integrity_violation` / 11 |
| Non-empty `denied_actions` | `permission_denied` / 20 |
| Exit 0 plus the stderr timeout warning | `timeout` / 21 |
| The fake hangs | killed by `--timeout`, `timeout` / 21, and no leftover process |
| Exit 3 with an `AGY_ERROR` line | `agent_error` / 22 |
| Invalid JSON output | `protocol_error` / 23 |
| `agy` missing | `preflight_failed` / 40, and a record is written |
| Dirty repo | `preflight_failed` / 40 |
| `--dry-run` | no `agy` call (the fake's log is empty), no record, exit 0, a "DRY RUN — nothing executed" banner |

## Acceptance checks

**AC-1 — Protected acceptance tests pass** (and are unmodified; see AC-6):

```powershell
.venv\Scripts\python -m pytest acceptance/harness -q; "EXIT=$LASTEXITCODE"
```

**AC-2 — Your tests pass.**

```powershell
.venv\Scripts\python -m pytest tests/harness -q; "EXIT=$LASTEXITCODE"
```

**AC-3 — Help text.** Paste it.

```powershell
.venv\Scripts\python -m multiagent_kit.cli run --help; "EXIT=$LASTEXITCODE"
```

**AC-4 — An example failing run.** Create a small temporary git repo with a failing test, and run the harness against it with the fake from `acceptance/fakes/` in its "no change" scenario. Paste:
- the command and its output;
- the `--json` summary line;
- the resulting `record.json`.

Expect `empty_diff` and exit code 12.

**AC-5 — The full suite and lint pass.**

```powershell
.venv\Scripts\python -m pytest -q; "EXIT=$LASTEXITCODE"
```

```powershell
.venv\Scripts\ruff check .; "EXIT=$LASTEXITCODE"
```

**AC-6 — Protected paths untouched.** Expect no output:

```powershell
git diff --stat <START>..HEAD -- acceptance docs/remediation/WS-06-run-harness.md
```

## Kickoff prompt

Paste this into a new Antigravity conversation in this repo:

```text
You are executing workstream WS-06 ("Run harness") of the remediation plan in this repository.

Read these files completely, in this order, before doing anything else:
1. docs/remediation/00-EXECUTOR-RULES.md (non-negotiable; it overrides AGENTS.md, .agents/rules/* and your own preferences)
2. docs/remediation/AUDIT-SUMMARY.md
3. docs/remediation/evidence/CAPABILITIES.md (verified agy output and permission contracts)
4. docs/remediation/README.md, section 8 (the locked decisions)
5. docs/remediation/WS-06-run-harness.md (your task; the contract in it is exact)
6. acceptance/harness/ and acceptance/fakes/ (protected tests written by the verifier; make them pass without editing them)

Work on branch remediation/path-a and touch only the paths listed under Scope. Every failure mode must end in the specified non-zero status. Product code must never detect test mode; tests substitute tools only through MULTIAGENT_KIT_AGY and MULTIAGENT_KIT_CODEX. Never use shell=True, and never skip permissions.

If an acceptance test contradicts the spec or the evidence, stop and report; do not edit the test.

When you finish: commit your work with the prefix "WS-06: ", run every Acceptance check, write docs/remediation/reports/WS-06-report.md using docs/remediation/REPORT-TEMPLATE.md, set your row in the README status table to Reported, commit the report as a second commit (never amend), reply with the report, and stop.
```
