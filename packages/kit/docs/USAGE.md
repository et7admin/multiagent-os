# MultiAgent Kit Usage Guide

This guide covers interactive IDE workflows and headless CLI commands for `multiagent-kit`. For initial setup, see [INSTALL.md](INSTALL.md); for failure diagnosis, see [TROUBLESHOOTING.md](TROUBLESHOOTING.md).

## Using the Team in the Antigravity IDE

Once installed into a repository (`multiagent-kit install --target <repo>` or `agy plugin install .\kit`), open the repository in the Antigravity IDE with **Security Preset** set to **Default** (never `Turbo` or `Always Proceed`):

1. Select the **`conductor`** agent in the chat pane and state your goal.
2. **`conductor`** decomposes the task, delegates read-only discovery to **`researcher`** when needed, assigns single-writer file ownership to **`builder`**, and invokes **`validator`** to run the repository's configured test command.
3. Every file read, edit, and terminal command passes through `hooks/guard.py` (`PreToolUse`), which blocks secret reads (`.env` / `.pem` / `.key`), destructive deletions, remote pushes, and test-config tampering.
4. The `conductor`'s final report lists all changed files, pastes raw output and exit codes from `validator`, notes open issues, and includes a `"Not verified"` section for anything not confirmed by exit code `0` evidence.

> **Note:** Interactive IDE team orchestration is currently marked `Partial` in [STATUS.md](STATUS.md) pending completion of the owner's IDE smoke checklist.

## Installation, Diagnostics, and Fixtures

```bash
multiagent-kit install --target PATH [--mode {workspace,plugin}] [--test-cmd CMD] [--apply-permissions] [--force] [--no-commit] [--dry-run]
multiagent-kit uninstall --target PATH [--all]
multiagent-kit doctor [--repo PATH] [--json]
multiagent-kit fixture create PATH [--variant {fix,green}]
```

- `install`: Installs `agents/`, `rules/`, `skills/`, `hooks.json`, and `hooks/guard.py` (into `<repo>/.agents/` in `workspace` mode or globally via `agy plugin install` in `plugin` mode), writes SHA-256 hashes to `.agents/.multiagent-kit-manifest.json`, configures `.agents/team.toml`, adds `.multiagent-kit/` to `.gitignore`, and prints the D3 permission rules from [PERMISSIONS.md](PERMISSIONS.md).
- `uninstall`: Deletes the exact files recorded in `.agents/.multiagent-kit-manifest.json`; preserves `.agents/team.toml` and `.multiagent-kit/` run records unless `--all` is given.
- `doctor`: Evaluates 10 environment, manifest, schema, and permission-safety checks (`PASS`, `WARN`, `FAIL`) and exits `1` on any `FAIL`.
- `fixture create`: Initializes a standalone Git repository containing the `textkit.slugify` demonstration package (`fix` has one failing test; `green` has the bug fixed).

## Run Harness (`multiagent-kit run`)

The `multiagent-kit run` command executes an agent team in an isolated git worktree, runs the repository tests directly, verifies diff integrity, retries with failure feedback when needed, and produces raw evidence records.

### Command-line Syntax

```bash
multiagent-kit run   --repo PATH --goal TEXT
                     [--engine {agy,claude}]               (default "agy", or team.toml 'engine')
                     [--reviewer {codex,claude,both}]      (default "codex", or team.toml 'reviewer')
                     [--test-cmd CMD] [--max-attempts N]   (default 3: 1 initial attempt + 2 retries)
                     [--timeout SECONDS]                   (default 1800, per engine invocation)
                     [--gate-timeout SECONDS]              (default 600, per test run)
                     [--retry-backoff SECONDS]             (default 5; waits S before the 1st retry, 3xS before the 2nd)
                     [--allow-path GLOB ...]               (exempts paths from the protected list for this run)
                     [--agent NAME]                        (default "conductor")
                     [--review-timeout SECONDS]            (default 600, per review round)
                     [--no-review]                         (skips review; status becomes passed_unreviewed)
                     [--json]                              (prints a one-line JSON summary as the last line of stdout)
                     [--dry-run]                           (prints what would run; invokes nothing; writes no record)
```

### Options

| Flag | Default | Description |
|---|---|---|
| `--repo PATH` | *(required)* | Path to the target git repository. Must have a clean working tree. |
| `--goal TEXT` | *(required)* | Objective description given to the agent team. |
| `--engine {agy,claude}` | `"agy"` | Implementation engine run inside the isolated worktree (`agy` or `claude`). |
| `--reviewer {codex,claude,both}` | `"codex"` | Independent reviewer family (`codex`, `claude`, or unanimous `both`). Cross-family rule blocks `--engine claude --reviewer claude`. |
| `--test-cmd CMD` | From `team.toml` | Command used to run tests. Split without shell invocation while preserving Windows backslash paths. |
| `--max-attempts N` | `3` | Maximum attempts (1 initial attempt + retries). |
| `--timeout SEC` | `1800` | Wall-clock timeout in seconds for each engine invocation. Process tree is killed on expiry. |
| `--gate-timeout SEC`| `600` | Timeout in seconds for baseline and gate test command executions. |
| `--retry-backoff SEC`| `5` | Backoff wait before retrying (waits S before 1st retry, 3xS before 2nd). |
| `--allow-path GLOB` | `[]` | Exempts specified file patterns from the protected paths list. |
| `--agent NAME` | `conductor` | Main orchestrating agent invoked in the engine. |
| `--review-timeout SEC` | `600` | Timeout in seconds for independent review execution. |
| `--no-review` | `False` | Skips independent review step. Successful runs finish as `passed_unreviewed`. Do not pass `--no-review` for goals that `test_cmd` does not directly assert on (such as prose, documentation, or mathematical claims): when existing tests pass trivially, independent review is the only automated check preventing unproved work from exiting `0`. |
| `--json` | `False` | Prints a single JSON summary line as the final line of stdout: `{"run_id", "status", "exit_code", "record_path"}`. |
| `--dry-run` | `False` | Displays run configuration without executing tools or writing records. |

### Configuration (`<repo>/.agents/team.toml`)

Repository-level configuration can be defined in `<repo>/.agents/team.toml`. Command-line flags override these settings:

```toml
engine = "agy"        # "agy" or "claude"
reviewer = "codex"    # "codex", "claude", or "both"
test_cmd = "python -m pytest -q"
protected = [
    "tests/**",
    "**/test_*.py",
    "**/*_test.py",
    "**/conftest.py",
    ".github/**",
    "pytest.ini",
    "tox.ini",
    "setup.cfg",
    "ruff.toml",
    ".ruff.toml",
    "mypy.ini"
]
forbidden_added = [
    "pytest.mark.skip",
    "pytest.mark.xfail",
    "pytest.skip(",
    "unittest.skip",
    "collect_ignore",
    "# noqa",
    "# type: ignore"
]
max_attempts = 3
```

### Execution Flow

1. **Preflight**:
   - Confirms `--repo` is a git repository with a clean working tree (ignoring `.multiagent-kit/` run records).
   - Enforces cross-family review: `--engine claude` cannot pair with `--reviewer claude` alone (requires `codex`, `both`, or `--no-review`).
   - Verifies the selected engine executable resolves (`agy >= 1.2.9`, or `claude >= 2.0.0` with `claude auth status` signed in).
   - Confirms a valid test command is configured.
   - Unless `--no-review` is specified, verifies that the selected reviewer tool(s) (`codex`, `claude`, or both) resolve and are signed in.
   - Any failure halts with status `preflight_failed` (exit code 40).
2. **Isolate**:
   - Generates a unique run ID (`YYYYMMDD-HHMMSS-<4 hex>`).
   - Creates an isolated git worktree at `<parent-of-repo>/.<repo-name>.worktrees/<run-id>` on a new branch `team/<run-id>`.
3. **Baseline**:
   - Executes the test command in the isolated worktree to capture initial state in `baseline.txt`.
   - If the test command cannot be started (e.g. missing binary), fails preflight.
4. **Agent Turn**:
   - When `--engine agy`: invokes `agy` in headless mode (`--new-project` on attempt 1, `--project <run-id>` on retries, `--mode accept-edits`, prompt on stdin).
   - When `--engine claude`: invokes `claude -p` in headless restricted mode (`--restricted --disable-slash-commands --tools "Read,Glob,Grep,Edit,Write,Agent,Bash"`, `--permission-mode acceptEdits`, `--strict-mcp-config`, scoped `--allowedTools` and `--disallowedTools`, `--permission-prompts none`, `--no-session-persistence`, `--agents` defining `researcher`/`builder`/`validator` from `kit/agents/`, prompt on stdin).
   - Enforces wall-clock timeout boundaries.
5. **Turn Classification**:
   - Checks for timeouts (process kill or stderr timeout notice).
   - Checks for agent errors (non-zero exit, `AGY_ERROR`, or Claude `is_error: true`).
   - Verifies output is valid JSON (protocol errors).
   - Evaluates `denied_actions` / `permission_denials`, hook block messages, and guard log decisions for permission denials.
6. **Gate Checks**:
   - Stages and commits all worktree changes to `team/<run-id>` with `multiagent-kit: attempt <n>` (excluding `.multiagent-kit/`).
   - Verifies that diff against base commit is not empty (`empty_diff`).
   - Checks diff integrity: pre-existing protected files must not be modified or deleted, and added lines must not contain forbidden markers.
   - Runs repository tests with gate timeout.
7. **Feedback & Retry**:
   - If tests or integrity checks fail and attempts remain, invokes agent again with failure output (truncated to last 8 KB) and integrity violations.
8. **Independent Review**:
   - Once gate checks pass, executes independent review validated against `kit/review/verdict.schema.json`:
     - `codex`: `codex exec - --sandbox read-only --ephemeral` (note: user-level Codex hooks such as `SessionStart` may still execute in the user's Codex environment)
     - `claude`: `claude -p --restricted --strict-mcp-config --tools "" --json-schema ... --permission-prompts none --no-session-persistence` (stdin-only review with file/shell tools disabled)
     - `both`: executes both `codex` and `claude` concurrently; unanimous approval (`approved: true` and no `blocker` findings from both) is required to pass.
   - All review inputs (prompt, goal, gate evidence, diff, and changed files) are delivered strictly via stdin wrapped in nonce-matched untrusted data tags (`<untrusted_diff id="<nonce>">...</untrusted_diff>` and `<untrusted_files id="<nonce>">...</untrusted_files>`).
   - If rejected, findings are fed back to the engine for exactly one remediation turn, followed by re-gating and a second review round.
   - If rejected twice, finishes as `needs_human_review` (exit 30).
   - Any execution error, schema invalidity, or timeout terminates as `review_error` (exit 31).
9. **Records**:
   - Persists `<repo>/.multiagent-kit/runs/<run-id>/record.json` (token counts only; never estimated USD figures) and raw outputs (`baseline.txt`, `attempt-*-{agy,claude}-stdout.txt`, `attempt-*-gate.txt`, `review-*.json`).

## Independent Review (`multiagent-kit review`)

Re-runs only the independent review step for an existing unreviewed or errored run record whose final attempt passed gate checks and whose worktree still matches the gated commit:

```bash
multiagent-kit review RUN_ID --repo PATH [--reviewer {codex,claude,both}] [--review-timeout SECONDS] [--json]
```

- Loads previous execution record from `<repo>/.multiagent-kit/runs/<run-id>/record.json`.
- Verifies preconditions (validated `run_id`, recorded `base_commit` and gated `head_commit`, existing clean worktree at `head_commit`, `gate.exit_code == 0`, no integrity violations, prior status not already `needs_human_review`, and cross-family review rule).
- Runs read-only `codex`, `claude`, or `both` review against the gated diff.
- Validates the verdict against `kit/review/verdict.schema.json`.
- Updates `record.json` with the new review round, final status (`passed`, `needs_human_review`, or `review_error`), and exit code.

## Reviewing a `team/<run-id>` Branch and Merging

Every `multiagent-kit run` works inside `<parent-of-repo>/.<repo-name>.worktrees/<run-id>` on branch `team/<run-id>`, leaving your main checkout untouched. When a run finishes with `passed` (exit `0`), inspect and integrate the branch from your repository checkout:

```powershell
# Inspect the commit log and full diff against the base commit recorded in record.json
git -C <repo> log --oneline main..team/<run-id>
git -C <repo> diff <base-commit>..team/<run-id>

# Merge or cherry-pick after human review, then clean up the worktree and branch
git -C <repo> merge --ff-only team/<run-id>
multiagent-kit clean <run-id> --repo <repo>
```

If a run failed or was rejected and you want to discard the unmerged `team/<run-id>` branch and worktree, pass `--force` to `multiagent-kit clean`.

## Clean Worktree (`multiagent-kit clean`)

Cleans up the isolated worktree and branch created for a run:

```bash
multiagent-kit clean RUN_ID --repo PATH [--force]
```

- Verifies whether `team/<run-id>` contains unmerged commits.
- Refuses deletion without `--force` if the branch is not merged into HEAD.
- Removes the worktree directory and prunes git worktree metadata.
- Deletes the branch `team/<run-id>`.
- Cleans up corresponding project configuration from `~/.gemini/config/projects/`.

## Reading Run Records (`<repo>/.multiagent-kit/runs/<run-id>/`)

Each non-dry-run invocation writes a self-contained directory at `<repo>/.multiagent-kit/runs/<run-id>/`:

- `record.json` (schema `multiagent-kit/run-record@1`):
  - `run_id`, `goal`, `repo`, `base_commit`, `branch` (`team/<run-id>`), `worktree`, `started_at`, `finished_at`, `status`, and `exit_code`.
  - `tools`: resolved `agy`, `codex`, and `claude` executable paths and version strings.
  - `config`: effective `engine`, `reviewer`, `test_cmd`, `protected`, `forbidden_added`, `max_attempts`, and timeouts.
  - `baseline`: `exit_code`, `duration_s`, and `output_path` (`baseline.txt`).
  - `attempts[]`: per-attempt `argv`, `exit_code`, `duration_s`, `timed_out`, `conversation_id`, `denied_actions`, token `usage` (`input_tokens`, `output_tokens`, `thinking_tokens`, `cache_read_tokens`, `total_tokens`), and `gate` (`exit_code`, `diff_stat`, `head_commit`, `integrity_violations`).
  - `review`: `rounds[]` containing reviewer `argv`, `exit_code`, `timed_out`, `approved`, `inconsistent`, and the schema-validated `verdict` (`approved`, `summary`, `findings[]`).
- Raw log artifacts alongside `record.json`:
  - `baseline.txt`: raw test output before agent execution.
  - `attempt-<n>-{agy,claude}-stdout.txt` and `attempt-<n>-{agy,claude}-stderr.txt`: raw CLI streams.
  - `attempt-<n>-gate.txt`: raw test runner output from the harness gate.
  - `review-<round>.json`, `review-<round>-stdout.txt`, and `review-<round>-stderr.txt` (plus `review-<round>-claude.json`, `review-<round>-claude-stdout.txt`, and `review-<round>-claude-stderr.txt` when Claude reviews): raw reviewer verdicts and streams.

## Statuses and Exit Codes

| Status | Exit Code | Description |
|---|---|---|
| `passed` | 0 | Tests pass, integrity checks pass, review approved. |
| `passed_unreviewed` | 0 | Tests and integrity pass, but `--no-review` was specified. |
| `dry_run` | 0 | `--dry-run` printed configuration without invoking tools or writing a record. |
| `failed_gate` | 10 | Tests still failing after exhausting all attempts. |
| `integrity_violation` | 11 | Diff modified protected files or added forbidden markers. |
| `empty_diff` | 12 | Agent completed turn without modifying any files. |
| `permission_denied` | 20 | Tool call denied by permissions or pre-tool hook. |
| `timeout` | 21 | Agent turn or test command exceeded allotted timeout. |
| `agent_error` | 22 | Agent executable failed or encountered fatal error. |
| `protocol_error` | 23 | Agent output was not valid JSON. |
| `needs_human_review` | 30 | Independent review rejected changes after retry. |
| `review_error` | 31 | Review execution failed or produced invalid verdict. |
| `preflight_failed` | 40 | Repository not clean, missing binary, or unconfigured test command. |
| `internal_error` | 50 | Harness encountered unexpected internal exception. |

