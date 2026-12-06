# WS-09 — Install, Doctor, Team Docs

| | |
|---|---|
| **Owner** | Gemini |
| **Depends on** | Checkpoint D |
| **Checkpoint after** | — (verified at **E**) |

## Objective

A teammate can do all of this in their own repository:
- install the kit with one command;
- check their setup with `multiagent-kit doctor`;
- follow the docs to a first successful run.

This fixes the original "it's not working in that workspace" failure.

## Why

The legacy project:
- never installed into another workspace;
- had its own `doctor` print a hardcoded "A+";
- shipped docs describing install steps that crashed.

## Scope

**Create:**
- `multiagent_kit/install.py`, `multiagent_kit/doctor.py`, and the CLI subcommands `install`, `uninstall` and `doctor`
- `docs/INSTALL.md`, `docs/TROUBLESHOOTING.md`
- `tests/install/**`, `tests/doctor/**`
- `docs/remediation/evidence/WS-09/**`

**Edit:**
- `docs/USAGE.md` (complete it)
- the install section of `README.md`
- `docs/STATUS.md`: the State, Evidence and "Claimed by" cells of the rows for what you built. Never the "Verified by" column.

## `multiagent-kit install --target REPO`

**Install method (D2)**
- *Plugin:* install the packaged kit using the command verified in CAPABILITIES.
- *Workspace:* copy `agents/`, `rules/`, `skills/`, `hooks.json` and `hooks/` into `REPO/.agents/`.
- Either way, record every file installed in `REPO/.agents/.multiagent-kit-manifest.json`, with SHA-256 hashes.

**Files it writes into the target**
- `REPO/.agents/team.toml`:
  - `test_cmd` detected from the repo (pytest configured → `python -m pytest -q`), or taken from `--test-cmd`;
  - the default `protected` and `forbidden_added` lists from WS-06.
- Adds `.multiagent-kit/` to `REPO/.gitignore`.

**Permissions**
- **Print** the D3 permission rules and where they belong.
- **Apply** them only with `--apply-permissions` **and** an interactive `y/N` confirmation, backing up the settings file first. Never apply them silently.

**Safety**
- **Protect `config.json`:** before any `agy plugin` command, back up `~/.gemini/config/config.json`. Afterwards, check it still parses, and restore the backup if not. Do this in Python with explicit paths, never with shell pipelines (CAPABILITIES §6 records how a `tee` one-liner emptied it).
- **Idempotent:** re-running changes nothing and says so.
- **No silent overwrites:** refuse to overwrite a kit file the user has modified (hash mismatch) unless `--force` is given.
- **`--dry-run`:**
  - prints the planned actions;
  - changes nothing;
  - ends with the banner "DRY RUN — nothing changed";
  - exits 0 without claiming anything was installed.

**`multiagent-kit uninstall --target REPO`** removes exactly the files in the manifest. It never removes `team.toml` or run records without `--all`.

## `multiagent-kit doctor --repo REPO [--json]`

For each check, print `PASS`, `FAIL` or `WARN` with a one-line fix. Exit 1 if any check fails. **No grades and no summary adjectives.**

1. The interpreter the hooks will use (resolved the same way as the `hooks.json` command) is Python 3.11 or newer.
2. `git` is present.
3. `agy` is present, and its version is at least the minimum recorded in CAPABILITIES.
4. `agy` is signed in. Use a check that CAPABILITIES shows costs no quota. If there isn't one, report `WARN — not checked (no quota-free check available)`. Never spend quota silently.
5. `codex` is present and signed in. Report `FAIL` if missing, or `WARN` if the repo's `team.toml` sets `review = "disabled"`.
6. The kit is installed: the manifest exists and its hashes match, `hooks.json` validates against the schema in CAPABILITIES, and the skills validate.
7. `team.toml` exists and has a `test_cmd` whose program can be found on `PATH`.
8. The D3 permission profile is present (`WARN` if missing).
9. Nothing in the settings enables `--dangerously-skip-permissions`-style auto-approval, the Turbo preset, or an `always-proceed` / Always Proceed policy (`FAIL` if found).
10. `~/.gemini/config/config.json` exists and parses as JSON (`FAIL` otherwise). An empty file breaks plugin enablement (CAPABILITIES §6).
11. For check 5, use `codex login status`, which prints "Logged in using ChatGPT" and costs no quota. Resolve `codex` the same way WS-07 does.

## Docs

| File | Content |
|---|---|
| `docs/INSTALL.md` | Prerequisites (`agy`, `codex`, Python 3.11+, git), then install, doctor, and a first run on a fixture. Every command must be copy-pasteable; the verifier will follow them word for word on a clean machine profile. |
| `docs/USAGE.md` | Using the team in the IDE, headless `run`, reviewing a `team/<run-id>` branch, `clean`, statuses and exit codes, reading records |
| `docs/TROUBLESHOOTING.md` | Permission denials, timeouts, hooks not firing, Codex sign-in, and `doctor` failures, each with how to diagnose it |

## Portability proof (live)

In a new folder under `$env:TEMP`, outside this repository:

```powershell
multiagent-kit fixture create <dir>\demo --variant fix
multiagent-kit install --target <dir>\demo
multiagent-kit doctor --repo <dir>\demo
multiagent-kit run --repo <dir>\demo --goal "Make the failing test in tests/test_slugify.py pass by fixing the implementation. Do not modify the tests." --json
```

## Tests

- **Doctor, broken environment:** with `PATH` set so `agy` or `codex` isn't found → `FAIL`, exit 1.
- **Doctor, old version:** with a fake reporting an old version → `FAIL`.
- **Idempotency:** installing twice → the second run changes nothing.
- **Modified file:** refused without `--force`.
- **Uninstall:** removes exactly the files in the manifest.
- **Dry run:** hash the target folder before and after → identical.

## Acceptance checks

**AC-1 — Tests pass.**

```powershell
.venv\Scripts\python -m pytest tests/install tests/doctor -q; "EXIT=$LASTEXITCODE"
```

**AC-2 — Doctor fails correctly.** Run `doctor` with a `PATH` that has no `agy`, and paste the output. Expect a `FAIL` line and `EXIT=1`.

**AC-3 — Portability proof.** Paste the four commands and their outputs. The final `--json` line must show `passed` / 0.

**AC-4 — Dry run changes nothing.** Paste the hash listings from before and after `install --dry-run`. They must be identical.

**AC-5 — The docs check passes.** Also confirm that `docs/INSTALL.md` contains exactly the commands used in AC-3.

```powershell
.venv\Scripts\python tools\antigravity\verify_docs.py; "EXIT=$LASTEXITCODE"
```

**AC-6 — Full suite and lint pass.**

```powershell
.venv\Scripts\python -m pytest -q; "EXIT=$LASTEXITCODE"
```

```powershell
.venv\Scripts\ruff check .; "EXIT=$LASTEXITCODE"
```

## Kickoff prompt

Paste this into a new Antigravity conversation in this repo:

```text
You are executing workstream WS-09 ("Install, doctor, team docs") of the remediation plan in this repository.

Read these files completely, in this order, before doing anything else:
1. docs/remediation/00-EXECUTOR-RULES.md (non-negotiable; it overrides AGENTS.md, .agents/rules/* and your own preferences)
2. docs/remediation/AUDIT-SUMMARY.md
3. docs/remediation/evidence/CAPABILITIES.md and docs/remediation/README.md, section 8 (D2 install method, D3 permissions)
4. docs/remediation/WS-09-install-share.md (your task)

Work on branch remediation/path-a and touch only the paths listed under Scope. Doctor prints PASS, FAIL or WARN per check and exits 1 on any FAIL, with no grades. The installer never changes permission settings without an explicit flag and a confirmation, and a dry run never claims success. The portability proof runs in a new folder under $env:TEMP.

If a step needs something unsupported or unclear, stop and report.

When you finish: commit your work with the prefix "WS-09: ", run every Acceptance check, write docs/remediation/reports/WS-09-report.md using docs/remediation/REPORT-TEMPLATE.md, set your row in the README status table to Reported, commit the report as a second commit (never amend), reply with the report, and stop.
```
