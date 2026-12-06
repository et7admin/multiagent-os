---
name: team-run
description: Guide for running headless multiagent-kit run instead of the IDE conductor, reading record.json, and interpreting statuses.
---

# Team Run Skill

> **Note**: The `multiagent-kit run` command is available after WS-06.

This skill guides running headless team tasks using the CLI test harness rather than the interactive in-IDE conductor.

## 1. When to Use `multiagent-kit run` vs. IDE Conductor
- **IDE Conductor**: Use during active development when interactive feedback, step-by-step supervision, or exploratory problem-solving in the IDE is preferred.
- **Headless `multiagent-kit run`**: Use for automated batch runs, background task execution, or CI workflows where:
  - Isolation in a temporary git worktree is required.
  - Choice of implementation engine (`--engine agy` default, or `--engine claude`) is needed.
  - The execution harness independently runs test suites and checks diff integrity.
  - An independent cross-family review (`--reviewer codex`, `--reviewer claude`, or `--reviewer both`) is requested.
  - A structured run record (`record.json`) and raw logs are required for audit trails.

## 2. Reading `record.json`
Every headless execution writes `<repo>/.multiagent-kit/runs/<run-id>/record.json` conforming to `multiagent-kit/run-record@1`:
- `schema`: Schema identifier (`multiagent-kit/run-record@1`).
- `run_id`: Unique identifier for the run session (`YYYYMMDD-HHMMSS-<hex>`).
- `goal`: Objective passed to the agent team.
- `repo`, `base_commit`, `branch`, `worktree`: Git repository root, starting commit hash, `team/<run-id>` branch, and isolated worktree path.
- `tools`: Resolved `agy`, `codex`, and `claude` binary paths and versions (`null` for unused tools).
- `config`: Active `engine`, `reviewer`, `test_cmd`, `protected` globs, `forbidden_added` markers, `max_attempts`, `timeout_s`, `gate_timeout_s`, `review_timeout_s`, and `review` mode.
- `baseline`: Initial test run `exit_code`, `duration_s`, and `output_path` (`baseline.txt`).
- `attempts`: Per-attempt engine metadata (`agy` or `claude`: `argv`, `exit_code`, `timed_out`, `denied_actions`, `usage`, raw log filenames) and `gate` metadata (`exit_code`, `duration_s`, `output_path`, `diff_stat`, `integrity_violations`).
- `review`: Independent review `rounds` (`verdict`, `approved`, `inconsistent`, plus `providers` when `reviewer` is `both`), or `null` when skipped.
- `status` and `exit_code`: Final outcome status and process exit code.
- `started_at` and `finished_at`: ISO-8601 UTC timestamps.

## 3. Status Definitions and Exit Codes
The harness records one of the following statuses upon completion:
- `passed` (`0`): Gate tests pass, diff integrity checks pass, and independent review (`codex`, `claude`, or `both`) approved.
- `passed_unreviewed` (`0`): Gate tests and integrity checks pass with `--no-review` specified.
- `failed_gate` (`10`): Repository test command still exited non-zero after exhausting configured attempts.
- `integrity_violation` (`11`): Diff modified pre-existing protected paths or added forbidden suppression markers.
- `empty_diff` (`12`): Agent completed turn without modifying any tracked or untracked files.
- `permission_denied` (`20`): Tool call was denied by platform permissions or the pre-tool guard hook.
- `timeout` (`21`): Agent invocation or gate test command exceeded its timeout boundary.
- `agent_error` (`22`): Engine (`agy` or `claude`) exited non-zero, emitted `AGY_ERROR`, or returned an error envelope.
- `protocol_error` (`23`): Engine stdout was not valid JSON matching the headless output contract.
- `needs_human_review` (`30`): Independent review rejected the diff after the remediation feedback round.
- `review_error` (`31`): Independent review failed, timed out, or returned schema-invalid output.
- `preflight_failed` (`40`): Dirty working tree, invalid `team.toml`, missing `test_cmd`, or missing/unauthenticated CLI binary.
- `internal_error` (`50`): Unexpected unhandled exception in the harness.
