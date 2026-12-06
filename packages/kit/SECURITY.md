# Security Policy

## Current State

The security mechanisms previously claimed in legacy 1.x versions of this repository were non-functional or simulated, as detailed in [docs/remediation/AUDIT-SUMMARY.md](docs/remediation/AUDIT-SUMMARY.md). Legacy versions (`1.x`) are quarantined in `legacy/python_os/` and are not supported.

Under Path A remediation (`remediation/path-a`), security controls are split into empirically verified layers tracked in [docs/STATUS.md](docs/STATUS.md):

1. **Platform Permission Allowlist (`Real`, verified at Checkpoint D)**:
   Headless `agy` runs use `--mode accept-edits` paired with Go RE2-compatible anchored `allow` and `deny` regular expressions in `~/.gemini/antigravity-cli/settings.json` ([docs/PERMISSIONS.md](docs/PERMISSIONS.md)). `multiagent-kit install` never modifies `settings.json` without `--apply-permissions` and an interactive `y/N` confirmation, merging rules after creating a timestamped backup.

2. **Worktree Isolation (`Real`, verified at Checkpoint D)**:
   Every `multiagent-kit run` executes inside a disposable Git worktree on branch `team/<run-id>`, leaving the user's main checkout untouched.

3. **Independent Harness Integrity Gate (`Real`, verified at Checkpoint D)**:
   `multiagent_kit/gate.py` runs repository test suites directly after each turn and inspects `git diff` against the base commit to block edits to pre-existing protected files (`.agents/**`, `tests/**`, `.github/**`, linter/test configs), `.gitignore`/`.gitattributes` tampering, and added test-skip or lint/type-suppression directives.

4. **Independent Cross-Family Review (`Real` for Codex; `Real` claimed for Claude)**:
   After tests and integrity checks pass, `multiagent_kit/review.py` delivers the diff and changed files over stdin wrapped in nonce-matched `<untrusted_diff>` / `<untrusted_files>` boundaries to a rival model family (`--reviewer codex`, `--reviewer claude` with `--tools ""`, or `--reviewer both` unanimous consensus). Reviewers can veto a run (`needs_human_review`) and can never approve a run whose tests failed.

5. **Advisory Pre-Tool Guard Hook (`Partial` — headless CLI verified; IDE smoke test pending owner)**:
   `kit/hooks/guard.py` intercepts pre-tool calls (`PreToolUse` matcher `.*`) across CLI and IDE file, search, and command tools, returning `deny`, `force_ask`, `ask`, or `allow` and logging non-`allow` decisions to `<worktree>/.multiagent-kit/guard-log.jsonl`. The guard fails closed to `ask` on malformed input or unreadable `team.toml`. When installed in `--mode plugin`, `multiagent-kit install` stages `hooks.json` with a verified host Python `>= 3.11` interpreter path to avoid the Windows Store `python.exe` stub (`exit 9009`); in `--mode workspace`, `.agents/hooks.json` stays portable across machines (`python hooks/guard.py`) and `multiagent-kit doctor` validates the active `PATH` interpreter and script path.

6. **Platform Sandboxing (`Partial` — OS-dependent)**:
   As documented in [docs/PERMISSIONS.md](docs/PERMISSIONS.md), `agy --sandbox` is unavailable on Windows (Decision D3); Codex reviews execute under `--sandbox read-only`, and Claude reviews execute under `--restricted --strict-mcp-config --tools ""`.

## Reporting a Vulnerability

If you discover a security vulnerability in this repository, please do not open a public issue.

Please report vulnerabilities privately by contacting the repository maintainers or opening a confidential security advisory on GitHub.

Please include:
- A description of the issue and potential impact.
- Steps to reproduce or proof-of-concept commands.
- Any suggested fixes or mitigations.
