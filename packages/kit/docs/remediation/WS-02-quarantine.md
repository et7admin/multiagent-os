# WS-02 — Quarantine the Legacy Runtime

| | |
|---|---|
| **Owner** | Gemini |
| **Depends on** | Checkpoint A |
| **Checkpoint after** | — (verified together with WS-03 at **B**) |

## Objective

Shrink the active code to what Path A uses, and move everything else into `legacy/`, where it can't mislead people or AI agents.

Nothing in the moved code is repaired. It's quarantined as-is, with its git history kept.

## Why

The v1.1.0 Python runtime (supervisor, agents, LLM clients, cost ledger, dashboards) is not part of Path A, and it doesn't work (AUDIT-SUMMARY).

Every file left active is something an AI agent will read and build on. The original build kept compounding on code like this.

## Scope

**Move with `git mv`** (history must show renames):

| From | To |
|---|---|
| `src/` | `legacy/python_os/src/` |
| `examples/` | `legacy/python_os/examples/` |
| `tests/*` except `__init__.py`, `test_guard.py`, `test_skill_manager.py`, `test_verify_docs.py` | `legacy/python_os/tests/` |
| `tools/antigravity/` except `skill_manager.py` and `verify_docs.py` (includes `dags/`, `dag_runner.py`, `doctor.py`, `doc_shelf.py`, `doc_reader.py`, `compressor.py`, `code_analyzer.py`, `notify.py`, `spill_manager.py`) | `legacy/tools/antigravity/` |
| `docs/assets/` | `legacy/python_os/docs/assets/` |
| `docs/HANDOFF.md`, `DESIGN_SYSTEM_GOLDEN_RULES.md`, `2026-09-18-antigravity-multi-tool-agent-setup.md` | `legacy/docs/` |
| `.env.example` | `legacy/python_os/.env.example` |
| `.agents/rules/agent-verification.md` | `legacy/agents/rules/agent-verification.md` |

**Edit:**
- `pyproject.toml`
- `.github/workflows/ci.yml`
- `README.md` (interim version, see task 4)
- `tools/antigravity/verify_docs.py`, only to update the list of scanned files after the moves
- the new `.agents/rules/agent-verification.md` (see task 3)

**Create:** `legacy/README.md`.

**Leave untouched:**
- `hooks/`, `.agents/agents/`, `.agents/skills/`, `.agents/hooks.json`, `.agents/mcp_config.json`, `.codex/` (they are rebuilt in WS-04, WS-05 and WS-07)
- `LICENSE`, `CODE_OF_CONDUCT.md`, `CHANGELOG.md`, `SECURITY.md`, `CONTRIBUTING.md` (WS-03 updates these)
- the owner's untracked `ENTIRE_CONVERSATION_ARCHIVE.md` and `ARCHIVE_REGISTRY.json`

## Tasks

1. **Do the moves above** with `git mv`, in a single commit if practical, so git records them as renames.

2. **Create `legacy/README.md`** with this content (the date is filled in by you):

   ```markdown
   # Legacy (quarantined)

   Code from MultiAgent OS v1.1.0, quarantined on <date> by WS-02 of the remediation plan.

   - It is not maintained, tested, packaged or used by the kit.
   - It does not work as its original documentation claimed. See docs/remediation/AUDIT-SUMMARY.md.
   - Imports inside it still use the old layout (`src.`, `tools.antigravity.`) and fail if run.
   - Active code must not import from legacy/. Copy what you need into an active module, with tests.
   ```

3. **Replace `.agents/rules/agent-verification.md`** with this (Antigravity loads it automatically, and the old version told agents to run the fake "A+" doctor):

   ```markdown
   ---
   trigger: always_on
   description: Remediation in progress — follow the executor rules
   ---
   During remediation, follow docs/remediation/00-EXECUTOR-RULES.md. It overrides other rules in this repository.
   ```

4. **Replace `README.md` with an interim version of at most 20 lines.** WS-03 writes the full one. It should contain:
   - a one-paragraph statement that the project is under remediation, and why (link to `docs/remediation/AUDIT-SUMMARY.md`);
   - a link to `docs/remediation/README.md`;
   - a sentence saying the v1.1.0 runtime is in `legacy/` and doesn't work.

   Don't include badges, images or feature claims.

5. **Edit `pyproject.toml`:**
   - Set `version = "2.0.0.dev0"`.
   - Set the description to "Multi-agent team kit (under remediation; see docs/remediation/)".
   - Change the classifier to `Development Status :: 2 - Pre-Alpha`.
   - Remove the whole `[project.scripts]` table. The new CLI arrives in WS-06.
   - Remove runtime dependencies that active code doesn't import (`fastapi`, `uvicorn`, `python-dotenv`, and `pydantic` if unused). Show the `git grep` evidence for each one you remove.
   - Add `extend-exclude = ["legacy"]` under `[tool.ruff]`.
   - Under `[tool.pytest.ini_options]`, keep `testpaths = ["tests"]` and add `norecursedirs = ["legacy", ".venv", ".git"]`.

6. **Edit `.github/workflows/ci.yml`** so it runs only active lint and tests: ruff on the repo (with `legacy/` excluded by config), pytest on `tests/`, and the docs checker. Remove references to `src/` and `examples/`. WS-10 redesigns CI; keep this change minimal.

7. **Make `tools/antigravity/verify_docs.py` run** against the new layout. Only update which files it scans; WS-03 rewrites it.

## Acceptance checks

**AC-1 — History preserved.** The moved files must appear as renames (`=>` or `{a => b}`), not as delete plus add:

```powershell
git diff --stat -M <START>..HEAD; "EXIT=$LASTEXITCODE"
```

*Note added at verification (2026-09-24):* `.agents/rules/agent-verification.md` is moved and replaced in the same commit, so plain `-M` shows it as modify plus add. `git diff --stat -B -M` shows the rename.

**AC-2 — Active tests pass.**

```powershell
.venv\Scripts\python -m pytest -q; "EXIT=$LASTEXITCODE"
```

**AC-3 — Lint passes.**

```powershell
.venv\Scripts\ruff check .; "EXIT=$LASTEXITCODE"
```

**AC-4 — No active code imports moved code.** `git grep` exits 1 when nothing matches, so `EXIT=1` with no output is a PASS:

```powershell
git grep -n -E "^\s*(from|import)\s+(src|legacy)(\.|\s|$)" -- . ":!legacy"; "EXIT=$LASTEXITCODE"
```

**AC-5 — No console scripts left in `pyproject.toml`.** Expect no output:

```powershell
Select-String -Path pyproject.toml -Pattern '^\[project\.scripts\]|src\.|dag_runner'
```

**AC-6 — No permission bypass in active code.** Expect `EXIT=1`:

```powershell
git grep -n "dangerously-skip-permissions" -- . ":!legacy" ":!docs/remediation" ":!acceptance"; "EXIT=$LASTEXITCODE"
```

*Amended at verification (2026-09-24):* `acceptance/` is excluded because the protected acceptance suite asserts that the flag is absent.

**AC-7 — The docs checker still runs.**

```powershell
.venv\Scripts\python tools\antigravity\verify_docs.py; "EXIT=$LASTEXITCODE"
```

**AC-8 — Clean tree.** Only the owner's two untracked archive files should remain:

```powershell
git status --porcelain
```

**AC-9 — CI's steps pass from a clean install.** *Added at verification (2026-09-24), after WS-02 broke `pip install -e`.*

This exports the **committed** state, so commit first. Expect `EXIT=0` for every step:

```powershell
$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$tmp = Join-Path $env:TEMP "ws02-ci-$stamp"
git archive --format=zip -o "$tmp.zip" HEAD; "EXIT=$LASTEXITCODE"
Expand-Archive -Path "$tmp.zip" -DestinationPath $tmp
py -3 -m venv "$tmp-venv"; "EXIT=$LASTEXITCODE"
Push-Location $tmp
& "$tmp-venv\Scripts\python.exe" -m pip install -e ".[dev]"; "EXIT=$LASTEXITCODE"
& "$tmp-venv\Scripts\ruff.exe" check .; "EXIT=$LASTEXITCODE"
& "$tmp-venv\Scripts\python.exe" -m pytest tests/ -v; "EXIT=$LASTEXITCODE"
& "$tmp-venv\Scripts\python.exe" tools/antigravity/verify_docs.py; "EXIT=$LASTEXITCODE"
Pop-Location
```

## Kickoff prompt

Paste this into a new Antigravity conversation in this repo:

```text
You are executing workstream WS-02 ("Quarantine the legacy runtime") of the remediation plan in this repository.

Read these files completely, in this order, before doing anything else:
1. docs/remediation/00-EXECUTOR-RULES.md (non-negotiable; it overrides AGENTS.md, .agents/rules/* and your own preferences)
2. docs/remediation/AUDIT-SUMMARY.md
3. docs/remediation/WS-02-quarantine.md (your task)

Work on branch remediation/path-a. Move files with git mv so history is preserved. Do not fix or refactor any code you move; quarantine it as-is. Touch only the paths listed under Scope. Do not touch ENTIRE_CONVERSATION_ARCHIVE.md or ARCHIVE_REGISTRY.json.

If anything blocks you or the spec is unclear, stop and report; do not work around it.

When you finish: commit your work with the prefix "WS-02: ", run every Acceptance check, write docs/remediation/reports/WS-02-report.md using docs/remediation/REPORT-TEMPLATE.md, set your row in the README status table to Reported, commit the report as a second commit (never amend), reply with the report, and stop.
```
