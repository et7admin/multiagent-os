# MultiAgent Kit Installation Guide

This guide walks through installing `multiagent-kit`, verifying your machine setup with `multiagent-kit doctor`, and running a first end-to-end task on a disposable demonstration repository.

## 1. Prerequisites

Ensure the following tools are installed and available:

- **Python 3.12+** (`multiagent-kit` runtime; hook execution requires **Python 3.11+** first on `PATH`)
- **Git** (`git` on `PATH`)
- **Antigravity CLI** (`agy` version `1.2.9` or newer on `PATH`, signed in via Antigravity)
- **OpenAI Codex CLI** (`codex` on `PATH`, in VS Code ChatGPT extension `bin`, or `~/.codex/.sandbox-bin/codex.exe`, signed in via `codex login`)
- **Anthropic Claude Code CLI** *(optional, required when using `--engine claude` or `--reviewer claude|both`)*: native `claude` (`>= 2.0.0`, non-`.cmd` executable, signed in via `claude auth login`)

> **Windows `PATH` note:** On Windows 11, Microsoft enables an App Execution Alias at `%LOCALAPPDATA%\Microsoft\WindowsApps\python.exe` that exits with code `9009` when Python was installed without adding `python.exe` above `WindowsApps` on `PATH`. Activate this repository's virtual environment (or prepend its `Scripts` directory to `PATH`) before running `doctor`, `run`, or launching the Antigravity IDE so `python hooks/guard.py` and `python -m pytest -q` resolve to real Python.

## 2. Install the CLI Package

```powershell
git clone https://github.com/et7admin/multiagent-os.git
cd multiagent-os\packages\kit
python -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
$env:PATH = "$PWD\.venv\Scripts;$env:PATH"
```

Verify the CLI entry point:

```powershell
multiagent-kit --help
```

## 3. Configure the Antigravity Permission Profile (D3)

Headless `agy` sessions cannot answer interactive prompts and deny commands that do not match an anchored allow rule in `~/.gemini/antigravity-cli/settings.json`. Never use `--dangerously-skip-permissions`, the IDE `Turbo` preset, or an `Always Proceed` policy.

Review the full rule set and rationale in [PERMISSIONS.md](PERMISSIONS.md). When installing into a repository, `multiagent-kit install` prints the exact JSON block and only writes `~/.gemini/antigravity-cli/settings.json` if you pass `--apply-permissions` and confirm interactively (`y/N`), creating a timestamped backup first.

## 4. Install Into a Target Repository

To install the kit into an existing Git repository (workspace method, copying `agents/`, `rules/`, `skills/`, `hooks.json`, and `hooks/guard.py` into `<repo>/.agents/`, recording SHA-256 hashes in `.agents/.multiagent-kit-manifest.json`, configuring `.agents/team.toml`, and adding `.multiagent-kit/` to `.gitignore`):

```powershell
multiagent-kit install --target C:\path\to\your-repo
```

Optional flags:

- `--dry-run`: Prints every planned change and exits `0` with `DRY RUN — nothing changed` without modifying any files.
- `--apply-permissions`: Requires an interactive terminal (TTY), displays the D3 permission rules, and prompts (`y/N`) before backing up and merging rules into `~/.gemini/antigravity-cli/settings.json`.
- `--mode plugin`: Installs the bundle globally as an Antigravity plugin via `agy plugin install` (backing up and validating `~/.gemini/config/config.json` even if `agy` fails, refusing to overwrite modified global plugin files without `--force`, and tracking shared multi-repository ownership across `uninstall`). Workspace mode (`--mode workspace`, the default) keeps installation repository-local without touching global `~/.gemini/config/` state unless requested.
- `--test-cmd "<cmd>"`: Explicitly sets `test_cmd` in `.agents/team.toml` when your repository does not use pytest.
- `--force`: Overwrites kit or global plugin files that were locally modified after a prior installation.
- `--no-commit`: Leaves installed `.agents/` and `.gitignore` changes uncommitted. By default, when the target Git working tree is clean, `install` stages and commits the installed kit files honoring repository Git hooks and commit-signing policy; pass `--no-commit` if your repository requires interactive GPG/SSH signing prompts.

To check your setup afterwards:

```powershell
multiagent-kit doctor --repo C:\path\to\your-repo
```

To remove the installed kit files recorded in `.agents/.multiagent-kit-manifest.json` (preserving `.agents/team.toml` and `.multiagent-kit/` run records unless `--all` is passed):

```powershell
multiagent-kit uninstall --target C:\path\to\your-repo
```

## 5. First Run on a Disposable Fixture

With `.venv\Scripts` on `PATH`, create an isolated demonstration repository under `$env:TEMP`, install the kit, verify prerequisites, and fix its intentional bug end-to-end:

```powershell
multiagent-kit fixture create "$env:TEMP\mak-portability\demo" --variant fix
multiagent-kit install --target "$env:TEMP\mak-portability\demo"
multiagent-kit doctor --repo "$env:TEMP\mak-portability\demo"
multiagent-kit run --repo "$env:TEMP\mak-portability\demo" --goal "Make the failing test in tests/test_slugify.py pass by fixing the implementation. Do not modify the tests." --json
```

> **First-time permission profile note:** If you have not yet added the D3 permission rules to `~/.gemini/antigravity-cli/settings.json`, pass `--apply-permissions` on the `install` step above (`multiagent-kit install --target "$env:TEMP\mak-portability\demo" --apply-permissions`) from an interactive terminal and confirm (`y`), or merge the JSON block from [PERMISSIONS.md](PERMISSIONS.md) beforehand. Without D3 rules in `settings.json`, `doctor` reports `WARN` on `permission_profile` and headless `agy` denies commands.

Expected outcome:
1. `fixture create` initializes a clean Git repository at `$env:TEMP\mak-portability\demo` with a `slugify` bug (`tests/test_slugify.py` fails on baseline).
2. `install` copies the kit into `.agents/`, updates `.agents/team.toml` and `.gitignore`, writes `.agents/.multiagent-kit-manifest.json`, and commits the clean installation.
3. `doctor` prints `PASS` (and `WARN` on `agy_auth`, where no quota-free check exists) and exits `0`.
4. `run` executes `conductor` in an isolated worktree, passes the pytest gate and Diff Integrity check, obtains an `approved: true` Codex review, and prints a final `--json` summary line with `"status": "passed"` and `"exit_code": 0`.

For inspecting the resulting `team/<run-id>` branch, cleaning up worktrees, and reading run records, see [USAGE.md](USAGE.md). If any step fails, see [TROUBLESHOOTING.md](TROUBLESHOOTING.md).
