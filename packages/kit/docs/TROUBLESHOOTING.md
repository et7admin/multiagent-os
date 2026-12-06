# MultiAgent Kit Troubleshooting Guide

This guide covers diagnosing and resolving common issues across `multiagent-kit doctor`, `multiagent-kit install`, and `multiagent-kit run`.

## 1. Permission Denials (`status: permission_denied`, exit code `20`)

### Symptoms
- `multiagent-kit run` exits `20` with `"status": "permission_denied"`.
- `attempt-<n>-agy-stdout.txt` contains a non-empty `denied_actions` array, `"denied by pre-tool hook"`, or `JSON hook "..." failed`.

### How to Diagnose
1. Open `<repo>/.multiagent-kit/runs/<run-id>/record.json` and inspect `attempts[-1].agy.denied_actions` and `attempt-<n>-agy-stderr.txt`:
   - If `denied_actions` lists `{"action": "command", ...}`, the **platform permission layer** (`~/.gemini/antigravity-cli/settings.json`) denied a shell command.
   - If `denied_actions` is empty and `attempt-<n>-agy-stdout.txt` mentions `pre-tool hook` (or `<worktree>/.multiagent-kit/guard-log.jsonl` records a `deny`, `ask`, or `force_ask` entry), the **guard hook** (`hooks/guard.py`) blocked the tool call.
2. Run `multiagent-kit doctor --repo <repo>` and inspect `permission_profile` and `no_auto_approve`.

### Resolution
- Ensure `~/.gemini/antigravity-cli/settings.json` contains the anchored Go RE2 `allow` and `deny` rules from [PERMISSIONS.md](PERMISSIONS.md) (`multiagent-kit install --target <repo> --apply-permissions`).
- Ensure prompts and custom workflows do not ask agents to chain shell commands (`;`, `&&`, `||`, `|`), modify protected test/CI configs, read `.env` files, or run `git push`.
- **Never** add `--dangerously-skip-permissions`, `Turbo`, or `always-proceed` to bypass a denial.

---

## 2. Timeouts (`status: timeout`, exit code `21`)

### Symptoms
- `multiagent-kit run` exits `21` with `"status": "timeout"`.
- Note: Headless `agy --print-timeout` exits `0` with partial output when its timer expires; the harness detects `[agy] print timeout after` on stderr (or wall-clock expiry) and classifies the run as `timeout`.

### How to Diagnose
1. Check `<repo>/.multiagent-kit/runs/<run-id>/record.json`:
   - If `attempts[-1].agy.timed_out` is `true` or `attempt-<n>-agy-stderr.txt` contains `print timeout after`, the `agy` turn exceeded `--timeout` (default `1800` seconds).
   - If `baseline.txt` or `attempt-<n>-gate.txt` timed out, `test_cmd` hung or exceeded `--gate-timeout` (default `600` seconds).
   - Note: Independent review timeouts finish as `review_error` (exit `31`) with `timed_out: true` in `review.rounds[-1]`.

### Resolution
- Run your `test_cmd` directly in the repository to verify it terminates without waiting on interactive stdin or network hangs.
- Increase `--timeout <seconds>`, `--gate-timeout <seconds>`, or `--review-timeout <seconds>` (or set `timeout`, `gate_timeout`, `review_timeout` in `.agents/team.toml`) for large suites.

---

## 3. Hooks Not Firing or Failing Closed

### Symptoms
- Tool calls fail immediately with `JSON hook "jsonhook__multiagent-guard_PreToolUse_..." failed: command failed: exit status 9009` (or `exit status 1`).
- Expected guard entries do not appear when testing hooks interactively.

### How to Diagnose
1. Run `multiagent-kit doctor --repo <repo>` and check `hook_python` and `kit_installed`.
2. On Windows, check which `python` appears first on `PATH`:
   ```powershell
   (Get-Command python -ErrorAction SilentlyContinue).Source
   python --version
   ```
   If it points to `%LOCALAPPDATA%\Microsoft\WindowsApps\python.exe` (exit `9009`), hooks fail closed because Antigravity resolves `python hooks/guard.py` via `PATH`.
3. To trace every hook invocation (including `allow` decisions), set `$env:MULTIAGENT_KIT_HOOK_DEBUG = "1"` before running a probe and inspect `%TEMP%\multiagent-hook-debug.log` (or `<worktree>/.multiagent-kit/guard-log.jsonl`).
4. In headless `agy`, confirm the folder is bound (`multiagent-kit run` handles `--new-project` / `--project` automatically; manual `agy` runs without `--new-project` or `--project` join `default-cli-project` and do not load workspace `.agents/` hooks).

### Resolution
- Prepend a Python 3.11+ installation or `.venv\Scripts` ahead of `WindowsApps` on `PATH` (including in the shell used to launch the Antigravity IDE), or disable the `python.exe` / `python3.exe` App Execution Aliases in Windows Settings.
- If `hooks.json` or `hooks/guard.py` was modified or corrupted, repair it with `multiagent-kit install --target <repo> --force`.

---

## 4. Codex Sign-In and Review Errors (`status: review_error`, exit code `31`)

### Symptoms
- `doctor` check `codex` reports `FAIL` (or `WARN` when `review = "disabled"` in `.agents/team.toml`).
- `multiagent-kit run` fails preflight (`exit 40`) with `Codex CLI is not signed in` or `Codex CLI executable not found`, or exits `31` (`review_error`).

### How to Diagnose
1. Check whether `codex` is on `PATH` or at `$HOME\.codex\.sandbox-bin\codex.exe`.
2. Run the quota-free sign-in check:
   ```powershell
   codex login status
   ```
   A signed-in installation prints `Logged in using ChatGPT` and exits `0`.
3. If a run exited `31` (`review_error`), inspect `review-1-stderr.txt` and `review-1.json` in `<repo>/.multiagent-kit/runs/<run-id>/`:
   - Note: On Windows, the `.sandbox-bin` Codex build logs `failed to spawn code-mode host ... codex-code-mode-host.exe` when attempting to call its own file tools. `multiagent-kit` already works around this by passing the entire diff and changed file contents on stdin (`--sandbox read-only`), so only a missing/invalid `-o` JSON verdict, non-zero exit, or timeout causes `review_error`.

### Resolution
- Authenticate with `codex login` (or `& "$HOME\.codex\.sandbox-bin\codex.exe" login`) and re-run `codex login status`.
- Once the issue is resolved, re-run review on an existing gated run without re-running `agy`:
  ```powershell
  multiagent-kit review <run-id> --repo <repo>
  ```

---

## 5. `multiagent-kit doctor` Failures Reference

| Check ID | Failure / Warning Condition | How to Fix |
|---|---|---|
| `hook_python` | `FAIL`: `python` in `hooks.json` missing, resolves to Windows Store stub (`exit 9009`), or `< 3.11`. | Place Python 3.11+ (such as `.venv\Scripts`) ahead of `WindowsApps` on `PATH`. |
| `git` | `FAIL`: `git` not found on `PATH` or `git --version` fails. | Install Git and add `git` to `PATH`. |
| `agy_version` | `FAIL`: `agy` missing from `PATH` or version `< 1.2.9`. | Install or upgrade Antigravity CLI (`agy >= 1.2.9`). |
| `agy_auth` | `WARN`: Always `WARN` (`not checked (no quota-free check available)`). | Informational only; `doctor` never spends model quota silently. |
| `codex` | `FAIL` (or `WARN` if `team.toml` sets `review = "disabled"` or `reviewer = "claude"`): `codex` missing or not signed in. | Install Codex CLI and run `codex login`. |
| `claude` | *(Shown when `team.toml` sets `engine = "claude"` or `reviewer = "claude"\|"both"`)* `FAIL`: native `claude >= 2.0.0` missing, `.cmd` shim used, or not signed in. | Install native Claude Code CLI (`~/.local/bin/claude.exe`) and run `claude auth login`. |
| `kit_installed` | `FAIL`: `.agents/.multiagent-kit-manifest.json` missing, SHA-256 mismatch, invalid `hooks.json`, or invalid skill frontmatter. | Run `multiagent-kit install --target <repo> --force`. |
| `team_toml` | `FAIL`: `.agents/team.toml` missing, invalid TOML, missing `test_cmd`, or `test_cmd` executable not on `PATH`. | Set a valid `test_cmd` in `.agents/team.toml` and ensure its runner is on `PATH`. |
| `permission_profile` | `WARN` if D3 rules are absent/incomplete; `FAIL` if `settings.json` has invalid JSON syntax. | Repair JSON syntax or run `multiagent-kit install --target <repo> --apply-permissions`. |
| `no_auto_approve` | `FAIL`: `dangerously-skip-permissions`, `Turbo`, `always-proceed`, or wildcard command allow rule found in `settings.json` or `config.json`. | Remove auto-approval settings and set Antigravity Security Preset to `Default`. |
| `config_json` | `FAIL`: `~/.gemini/config/config.json` missing, `0` bytes (breaks plugin enablement), or invalid JSON. | Restore `~/.gemini/config/config.json` from backup or initialize it with `{}`. |
