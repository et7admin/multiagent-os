# WS-10 — Packaging, CI, Test Quality

| | |
|---|---|
| **Owner** | Gemini |
| **Depends on** | WS-09 |
| **Checkpoint after** | **E** (final re-grade against the audit scorecard) |

## Objective

Make the kit installable from a wheel, and make CI test what users actually run. Tests must not depend on order or environment. Mutation testing must show the tests would catch real regressions in the decision logic.

## Why

In the legacy project:
- every documented command crashed after `pip install`, yet CI stayed green;
- mypy was claimed but never run;
- tests failed in reverse order, or when a documented environment variable was set;
- 8 of 21 mutants survived, including every mutant that targeted a headline behaviour.

## Scope

**Edit:**
- `pyproject.toml`
- `.github/workflows/ci.yml`
- `tests/conftest.py` (create it if needed)
- docs that reference moved paths

**Create:**
- `scripts/ci-local.ps1` and `scripts/ci-local.sh`
- a lock file for development dependencies (for example with `uv pip compile` or `pip-tools`; justify the choice)
- `scripts/mutation_check.py`
- a mypy configuration

**Move** `tools/antigravity/skill_manager.py` and `verify_docs.py` into `multiagent_kit/`, as `multiagent-kit skills validate` and `multiagent-kit docs check`, then delete `tools/antigravity/`. Update every reference, including CI, the docs and `AGENTS.md`.

**Packaging the kit files:** the installed wheel must contain the kit files so that `install` works outside a checkout. Choose the approach and justify it in your report. Examples: move `kit/` under the package with `git mv` and update all references, or include `kit/` as package data. Don't break the WS-08 and WS-09 evidence paths without noting it.

## Tasks

1. **Packaging**
   - Declare packages explicitly with `[tool.setuptools.packages.find]`. The WS-02 fix round already added `include = ["multiagent_kit*"]`, because moving `src/` out broke setuptools' automatic discovery. Keep it, and extend it only if you add packages.
   - Provide the `multiagent-kit` console script.
   - Build a wheel. In a clean virtual environment, from a neutral directory, install it and run `--help`, `fixture create`, `install --dry-run` and `doctor`.
2. **CI** (`.github/workflows/ci.yml`)
   - **Matrix:** `ubuntu-latest` and `windows-latest`, each with Python 3.12, 3.13 and 3.14.
   - **Action pinning:** pin actions to a commit SHA, with the version in a comment.
   - **Permissions:** add `permissions: contents: read`.
   - **Secrets:** none.
   - **Steps:**
     1. Install from the lock file.
     2. `ruff check` and `ruff format --check`.
     3. `mypy` in strict mode on `multiagent_kit` and the hook scripts.
     4. `pytest` in random order (`pytest-randomly`), over `tests/` and `acceptance/`.
     5. `multiagent-kit docs check`.
     6. Build the wheel and install it into a fresh virtual environment.
     7. `multiagent-kit --help`.
     8. **Assert that `multiagent-kit doctor --json` fails**, with a `FAIL` for the missing `agy`. CI has no `agy`, so a passing doctor there would be a bug.
   - **No live runs:** CI never calls real `agy` or `codex`.
3. **Local CI.** `scripts/ci-local.ps1` (and a `.sh` equivalent) runs the same steps locally and exits non-zero on the first failure.
4. **Test isolation.** Add an autouse fixture in `tests/conftest.py` that:
   - clears environment variables matching `^(MULTIAGENT_KIT_|AGY_|CODEX_|GEMINI_|OPENAI_|ANTHROPIC_|DEFAULT_LLM_)`;
   - makes tests write only under `tmp_path`.

   Remove any module-level mutable state that tests rely on.
5. **Mutation check.** `scripts/mutation_check.py` applies at least 15 named mutants, one at a time. For each, it runs the relevant tests, restores the file, and reports whether the mutant was killed or survived. Cover:
   - **Run classification (`run.py`):** timeout detected despite exit 0; `denied_actions` → `permission_denied`; an `AGY_ERROR` line → `agent_error`; invalid JSON → `protocol_error`; an empty diff; the exit-code table.
   - **Integrity gate (`gate.py`):** a modified protected file; forbidden added markers; new test files allowed.
   - **Review policy (`review.py`):** an error is never approval; approval with a blocker counts as rejection; exactly one feedback round.
   - **Guard decisions (`kit/hooks/guard.py`):** the D-1 to D-6 and F-1 to F-4 categories; malformed input → `ask`.

   **Every mutant must be killed.** The verifier adds hidden mutants at Checkpoint E.

## Acceptance checks

**AC-1 — Local CI passes.** Paste the full output:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\ci-local.ps1; "EXIT=$LASTEXITCODE"
```

**AC-2 — The wheel works outside the repo.**

```powershell
python -m build --wheel
python -m venv $env:TEMP\mak-venv
& $env:TEMP\mak-venv\Scripts\python -m pip install (Get-ChildItem dist\*.whl | Select-Object -Last 1).FullName
Push-Location $env:TEMP
& $env:TEMP\mak-venv\Scripts\multiagent-kit --help
& $env:TEMP\mak-venv\Scripts\multiagent-kit fixture create $env:TEMP\mak-demo --variant fix
& $env:TEMP\mak-venv\Scripts\multiagent-kit install --target $env:TEMP\mak-demo --dry-run
Pop-Location
```

Paste every command's output. If you use a different build tool, say which.

**AC-3 — Mutation report.** Paste the full output: at least 15 mutants, all killed.

```powershell
.venv\Scripts\python scripts\mutation_check.py; "EXIT=$LASTEXITCODE"
```

**AC-4 — Order and environment independence.** Paste each run.
- Random order with seed 1 and with seed 2:
  ```powershell
  .venv\Scripts\python -m pytest -q -p randomly --randomly-seed=1
  ```
  ```powershell
  .venv\Scripts\python -m pytest -q -p randomly --randomly-seed=2
  ```
- Test files in reverse order:
  ```powershell
  $files = Get-ChildItem tests,acceptance -Recurse -Filter "test_*.py" | Sort-Object FullName -Descending | ForEach-Object FullName; .venv\Scripts\python -m pytest -q $files; "EXIT=$LASTEXITCODE"
  ```
- With these set first: `$env:GEMINI_API_KEY="dummy"`, `$env:DEFAULT_LLM_PROVIDER="gemini"`, `$env:MULTIAGENT_KIT_AGY="C:\does\not\exist.exe"`.

Every run must end with `EXIT=0`.

**AC-5 — Type checking passes.**

```powershell
.venv\Scripts\python -m mypy; "EXIT=$LASTEXITCODE"
```

(This uses the configured targets.)

**AC-6 — Actions are pinned and permissions are set.**

```powershell
Select-String -Path .github/workflows/ci.yml -Pattern 'uses:|permissions:'
```

Every `uses:` line must reference a 40-character SHA.

## Kickoff prompt

Paste this into a new Antigravity conversation in this repo:

```text
You are executing workstream WS-10 ("Packaging, CI, test quality") of the remediation plan in this repository.

Read these files completely, in this order, before doing anything else:
1. docs/remediation/00-EXECUTOR-RULES.md (non-negotiable; it overrides AGENTS.md, .agents/rules/* and your own preferences)
2. docs/remediation/AUDIT-SUMMARY.md
3. docs/remediation/WS-10-hygiene-ci.md (your task)

Work on branch remediation/path-a and touch only the paths listed under Scope. CI must test the installed wheel and must assert that doctor fails where agy is absent. Every mutant in your mutation check must be killed by strengthening tests, never by weakening or removing mutants. Do not edit anything under acceptance/.

If something blocks you, stop and report.

When you finish: commit your work with the prefix "WS-10: ", run every Acceptance check, write docs/remediation/reports/WS-10-report.md using docs/remediation/REPORT-TEMPLATE.md, set your row in the README status table to Reported, commit the report as a second commit (never amend), reply with the report, and stop.
```
