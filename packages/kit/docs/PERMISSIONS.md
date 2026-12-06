# Antigravity Permission Profile

This document defines the platform permission profile for the MultiAgent Kit, implementing Decision D3 locked at Checkpoint A.

## 1. Overview and Rationale

In headless Antigravity sessions (`agy`), interactive permission prompts cannot be answered. Any action requiring user approval that does not match an explicit allow rule is automatically denied (returning `denied_actions` and generating no output, see CAPABILITIES §3).

To enable automated workflows while maintaining safety boundaries:

1. File modifications require the CLI invocation flag `--mode accept-edits`.
2. Commands require explicit allow rules in `~/.gemini/antigravity-cli/settings.json`.
3. Commands must strictly adhere to anchored regular expressions.

## 2. Location of Configuration

Rules are configured in the user's Antigravity CLI settings file:

- **Path**: `~/.gemini/antigravity-cli/settings.json`
- **Schema** (must use Go RE2-compatible syntax — `[ \t]+` instead of `\s+` so newlines never match, and no `(?!)` lookarounds):

```json
{
  "permissions": {
    "allow": [
      "command(regex:^git (status|diff)([ \\t]+[\\w./-]+)*$)",
      "command(regex:^(?:\\.venv[/\\\\](?:Scripts|bin)[/\\\\])?python(?:\\.exe)? -m pytest([ \\t]+[\\w./:=-]+)*$)",
      "command(regex:^(?:\\.venv[/\\\\](?:Scripts|bin)[/\\\\])?ruff(?:\\.exe)? check([ \\t]+[\\w./:=-]+)*$)"
    ],
    "deny": [
      "command(regex:(?m)^git (push|reset|clean).*)",
      "command(regex:(?m).*\\.\\..*)",
      "command(regex:(?m).*--(debug|output|no-index|deselect|collect-only|collectonly|co|ignore|ignore-glob|rootdir|confcutdir|noconftest|override-ini|basetemp|junitxml|log-file|pastebin|select|exclude|extend-exclude|per-file-ignores|add-noqa|fix|unsafe-fixes|config|exit-zero)\\b.*)",
      "command(regex:(?m).*(pytest|ruff).*[ \\t]-[a-zA-Z]*(k|p|c|o|e)([ \\t=:\\w./-]|$).*)",
      "command(regex:(?m).*pytest.*[ \\t]-[a-zA-Z]*m([ \\t=:\\w./-]|$).*)"
    ]
  }
}
```

## 3. Why Anchored Regex Rules Only

Evidence captured during platform discovery (CAPABILITIES §3) established three critical security behaviors:

1. **Plain rules match exact text only**:
   A rule like `command(git status)` allows `git status`, but denies `git status --short --branch` (probes E5 and E5b). Plain rules are too narrow for standard developer flags.

2. **Loose regex rules allow command chaining**:
   A rule like `command(regex:git status.*)` allows `git status --short`, but also allows `git status; echo CHAINED_COMMAND` (probe E5d). The shell executes both commands, completely bypassing permission controls.

3. **Anchored regex rules enforce strict bounds**:
   A rule like `command(regex:^git (status|diff)([ \t]+[\w./-]+)*$)` allows legitimate flags and relative paths while strictly denying shell chaining metacharacters and embedded newlines (probe E5e vs E5f; Go RE2 `\s` matches `\n`, so `[ \t]+` is mandatory).

### Metacharacter Exclusion

All regex argument classes must strictly exclude shell metacharacters:

- Semicolons (`;`), ampersands (`&`), pipes (`|`)
- Redirection symbols (`>`, `<`)
- Command substitution tokens (`` ` ``, `$()`, `$VAR`)
- Newline and carriage-return characters (`\n`, `\r` — excluded by using `[ \t]+` rather than `\s+`)

For Python tools, argument classes use `[\w./:=-]+`, restricting parameters to alphanumeric characters, dots, slashes, colons, equals signs, and hyphens.

## 4. Rule Justifications

| Rule Pattern | Purpose | Why Allowed / Denied |
| --- | --- | --- |
| `command(regex:^git (status\|diff)([ \t]+[\w./-]+)*$)` | Allow | Allows read-only status and diff checks without permitting shell chaining, newlines, or remote modification. |
| Anchored `python -m pytest` RE2 rule (see Section 2) | Allow | Allows running automated test suites via system or `.venv` Python using Go RE2 syntax with `[ \t]+` separators. |
| Anchored `ruff check` RE2 rule (see Section 2) | Allow | Allows read-only lint checks via system or `.venv` `ruff` using Go RE2 syntax with `[ \t]+` separators. |
| `command(regex:(?m)^git (push\|reset\|clean).*)` | Deny | Explicitly blocks remote push attempts, destructive worktree resets, and untracked file deletions across any line. |
| `command(regex:(?m).*\.\..*)` | Deny | Blocks `..` parent-directory traversal outside the worktree across allowed commands. |
| `command(regex:(?m).*--(debug\|output\|no-index\|deselect\|collect-only\|collectonly\|co\|ignore\|ignore-glob\|rootdir\|confcutdir\|noconftest\|override-ini\|basetemp\|junitxml\|log-file\|pastebin\|select\|exclude\|extend-exclude\|per-file-ignores\|add-noqa\|fix\|unsafe-fixes\|config\|exit-zero)\b.*)` | Deny | Blocks `git diff` file writes/external reads, `pytest` debug/test skipping/retargeting/external file writes, and `ruff` mutation/suppression flags. |
| `command(regex:(?m).*(pytest\|ruff).*[ \t]-[a-zA-Z]*(k\|p\|c\|o\|e)([ \t=:\w./-]\|$).*)` | Deny | Blocks `pytest` and `ruff` short-flag filter, plugin, config, option, and exit-code overrides (`-k`, `-p`, `-c`, `-o`, `-e`, including clustered forms such as `-qk`) while keeping `git diff -p` / `git status -s` available. |
| `command(regex:(?m).*pytest.*[ \t]-[a-zA-Z]*m([ \t=:\w./-]\|$).*)` | Deny | Blocks `pytest -m` / `-qm` marker selection while preserving `python -m pytest`. |

## 5. Hook Decisions vs. Permissions

Platform discovery proved that a PreToolUse hook returning `{"decision": "allow"}` does **not** grant platform permission (probes E3b and E4). Tool use is gated at two independent layers:

- **Platform Layer**: Governed by `settings.json` allow/deny rules and `--mode accept-edits`.
- **Hook Layer**: Governed by `hooks/guard.py` fail-closed safety checks.

Both layers must permit an operation for it to run.

## 6. Sandboxing on Windows

The `--sandbox` flag is not supported on Windows (the option is hidden by the IDE on Windows, see CAPABILITIES §3 and Decision D3). Isolation on Windows relies on:

- Operating within temporary git worktrees (`team/<run-id>`).
- Strict anchored-regex permission allowlists.
- Single-writer file ownership.
- Hook guardrails intercepting dangerous filesystem and command patterns.

## 7. Unsupported and Prohibited Options

- `--dangerously-skip-permissions`: **NOT SUPPORTED**. This flag must never be used. It was originally introduced after an unhandled permission prompt and disables safety guarantees.
- **IDE Turbo / Always Proceed**: Automated auto-approval presets are prohibited for multiagent execution.

## 8. Installation and Consent

The installer (`multiagent-kit install`) never silently modifies `~/.gemini/antigravity-cli/settings.json`. It displays the exact rules to be merged and prompts for explicit interactive confirmation (`--apply-permissions` + `y/N`) before backing up and updating existing settings.
