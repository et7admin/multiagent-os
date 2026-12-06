# WS-05 — The Team: Agents, Rules, Skills, Permissions, Packaging

| | |
|---|---|
| **Owner** | Gemini |
| **Depends on** | WS-04 |
| **Checkpoint after** | — (verified at **C**) |
| **Read before you start** | `CAPABILITIES.md` Q1, Q2, Q4, Q7 and Q8, and decisions D1–D3 locked at Checkpoint A |

## Objective

Define the conductor, builder, researcher and validator in the format Antigravity actually recognizes, with least-privilege tools, a working delegation protocol, a short working agreement, useful skills and a documented permission profile.

Package it all as the kit, following decision D2.

## Why

**The current setup has never worked:**
- `agy agents` lists nothing.
- The agent frontmatter contains keys that were never verified (`mainAgent`, `subagent`, `model: flash`, `commandExecutionPolicy`).
- The MCP config points to a folder that doesn't exist.
- The in-IDE team was never exercised.

**It also contradicts itself:**
- The validator is told to use a report schema from the legacy runtime.
- The conductor is told to call a Codex gate that doesn't exist.

## Scope

**Create:**
- `kit/plugin.json` (following D2)
- `kit/agents/*.md`
- `kit/rules/AGENTS.md`
- `kit/skills/**`
- `docs/PERMISSIONS.md`
- `docs/remediation/evidence/WS-05/**`
- tests for the skill validator under `tests/skills/`

**Edit:**
- `tools/antigravity/skill_manager.py`, so it validates skills from any working directory and exits non-zero on invalid skills
- this repo's `.agents/`: remove `agents/`, `skills/`, `LANES.md` and `mcp_config.json`; keep `rules/` and the `hooks.json` from WS-04
- `docs/STATUS.md`: the State, Evidence and "Claimed by" cells of the rows for what you built. Never the "Verified by" column.

**Not in scope:** `.codex/` (WS-07) and the harness (WS-06).

## Tasks

### 1. Agents (`kit/agents/`)

- **Format:** use only the frontmatter keys CAPABILITIES confirmed: `name`, `description`, `tools`, `agents`. Subagents share the conductor's working tree, so file ownership is enforced by the conductor's instructions and checked by the harness gate.
- **Tools:** use the exact tool names from the captured payloads.
- **Delegation:** follow the verified syntax (`invoke_subagent` and/or an `agents:` list).

**conductor**

- **Tools:**
  - read and search tools, plus `invoke_subagent`;
  - no file-edit tools;
  - `run_command` only if needed for `git status` and `git diff`, and say so in the file.
- **Workflow:**
  1. Restate the goal and its acceptance criteria.
  2. Ask the **researcher** for context when needed.
  3. Split the implementation into tasks with **explicit, non-overlapping file ownership**: one writer per file.
  4. Delegate each task to a **builder**, passing:
     - the goal;
     - the files the builder owns;
     - the relevant research findings, pasted in (this is the handoff the original system never did);
     - the test command.
  5. When the builders finish, delegate to the **validator** to run the test command (and lint, if configured) and return the raw output.
  6. If the validator reports failures, send the raw failure output back to the builder responsible. At most 2 rounds.
- **Final report must contain:**
  - the files changed;
  - the validator's raw output with exit codes;
  - open issues;
  - a "Not verified" list.
- **Never:**
  - claim success without the validator reporting exit code 0;
  - edit files itself;
  - change tests to make them pass;
  - work around a blocker (stop and report instead).

**builder**
- Edits only the files it owns. May add new test files.
- Never modifies existing tests unless told to.
- Never adds skip or xfail markers, `noqa` or `type: ignore`.
- Runs targeted tests, and reports a diff summary plus raw test output.
- Stops and reports when blocked.

**researcher**
- Read-only tools only.
- Returns findings with `file:line` references.
- Never runs commands or edits files. If CAPABILITIES shows tools can't be restricted, say so in the file.

**validator**
- Uses a command-running tool and a file-viewing tool.
- Runs exactly the configured commands, and reports raw output and exit codes.
- Gives the verdict PASS only if every exit code is 0.
- Never edits files.

### 2. Rules (`kit/rules/AGENTS.md`)

The working agreement for agents in teammates' repos: evidence rules, don't move the goalposts, stop when blocked, one writer per file, and the report format. Keep it to **60 lines or fewer**.

### 3. Skills (`kit/skills/`)

Each skill needs frontmatter with `name` and `description`, following the skills documentation.

| Skill | Content |
|---|---|
| `team-orchestration` | The delegation protocol, a handoff template, file-ownership rules and the retry protocol. Replaces `multi-agent-orchestrator` and `LANES.md`. |
| `code-review` | A review checklist (correctness, security, tests) and the output format. |
| `systematic-debugging` | Keep if useful; trim to what's specific to this workflow. |
| `team-run` | When to use the headless `multiagent-kit run` instead of the IDE conductor, how to read `record.json`, and what each status means. Mark it "available after WS-06". |
| `codex-review` | How the independent review works, and how to respond to findings: fix or explain, never dismiss. Mark it "available after WS-07". |

### 4. Permissions (`docs/PERMISSIONS.md`)

Following D3, document the rules below. **Only anchored regex command rules are acceptable.** A loose rule such as `command(regex:git status.*)` also allowed `git status; echo …`, and a plain rule matches only the exact command (CAPABILITIES §3). Document:
- the exact allow and deny rules, and where they go;
- whether to use the sandbox;
- why each rule exists.

State that the installer (WS-09) applies them only with the user's confirmation. `--dangerously-skip-permissions` must be listed as not supported.

### 5. Packaging

- **Plugin (D2 = plugin):** create `kit/plugin.json` containing `{"name": "multiagent-kit"}`. Show that installing it the way CAPABILITIES documents loads the agents, rules, skills and the WS-04 hooks.
- **Workspace (D2 = workspace):** document the manual copy steps. The WS-09 installer will automate them.

### 6. The skill validator

- Make `skill_manager.py` validate a skills directory given as an argument, from any working directory.
- Errors print `path: problem` and exit 1.
- Add tests for a valid skill, a missing `name`, a missing `description`, and malformed frontmatter.

### 7. Clean up this repo's `.agents/`

Remove the old team config listed under Scope. Its replacements live in `kit/`.

## Live evidence

Use a temporary git repo outside this repo, with the kit installed the way D2 describes. Bind it first: run `agy --new-project` from inside the repo, then pass `--project <folder name>`. Plugin agents are addressed by their plain name, for example `--agent conductor`. Save raw JSON output and transcript excerpts to `docs/remediation/evidence/WS-05/`.

**Global changes need the owner's OK first** (R7). *Added by the verifier on 2026-09-28.*
- **Why it's global:** `agy plugin install` puts the kit into `~/.gemini/config/plugins/`. It's enabled by default, so it loads in every Antigravity session on the machine until it's uninstalled. E4 also needs the D3 rules in `~/.gemini/antigravity-cli/settings.json`.
- **Before either:** stop and ask the owner. Back up `~/.gemini/config/config.json` and `settings.json` with a Python script that uses explicit paths (never a shell one-liner with `tee`; see CAPABILITIES §6).
- **After every `agy plugin` command:** check that `config.json` still parses.
- **When the evidence is captured:**
  - run `agy plugin uninstall <name>`;
  - restore `settings.json`, or remove it if it didn't exist;
  - confirm `config.json` parses;
  - record all of this in the evidence.
- **Reference:** `docs/remediation/evidence/WS-04/run_live_probes.py` shows the pattern: reuse a bound project, back up and restore in `finally`, and check for leaks.

**Invocation.** Use the verified form from CAPABILITIES §1–2: the prompt on stdin with `--input-format text`, plus `--project <folder name>` and `--output-format json`. E4 also needs `--mode accept-edits` (D3). The `-p` examples below show the prompt only; `-p` flag order is not verified.

- **E1 — agents recognized:** `agy agents` lists the kit's agents (or the equivalent observation method from CAPABILITIES Q1).
- **E2 — rules and skills loaded:** shown using the observation method from CAPABILITIES Q7.
- **E3 — delegation to the researcher:**
  - Prompt: `agy -p --agent conductor "Using the researcher, summarize README.md in one sentence. Do not edit anything." --output-format json`
  - Expect: evidence of `invoke_subagent` to the researcher, and the summary in the final answer.
- **E4 — builder and validator:**
  - Prompt: `agy -p --agent conductor "Create hello.py with a function hello() returning 'hi' and a pytest test for it; have the validator run python -m pytest -q" --output-format json`
  - Run it with the D3 permission profile and without skipping permissions.
  - Expect:
    - both files exist;
    - the final report contains the validator's raw pytest output with exit code 0;
    - `denied_actions` is empty, or its contents are explained.

## Acceptance checks

**AC-1 — Skills are valid.**

```powershell
.venv\Scripts\python tools\antigravity\skill_manager.py validate kit/skills; "EXIT=$LASTEXITCODE"
```

(Use the real command-line syntax you implement, and say so in the report.)

**AC-2 — Only verified frontmatter keys are used.** Print the frontmatter keys of every file in `kit/agents/*.md` and `kit/skills/*/SKILL.md`, and compare them with the list confirmed in CAPABILITIES. Paste both.

**AC-3 — No references to legacy paths.** Expect `EXIT=1`:

```powershell
git grep -n -i -E "distillation|agent_protocol|src/schemas|o3-mini" -- kit .agents; "EXIT=$LASTEXITCODE"
```

**AC-4 — Live evidence.** List the files in `docs/remediation/evidence/WS-05/`, and paste the lines that show E1–E4.

**AC-5 — Tests and lint pass.**

```powershell
.venv\Scripts\python -m pytest -q; "EXIT=$LASTEXITCODE"
```

```powershell
.venv\Scripts\ruff check .; "EXIT=$LASTEXITCODE"
```

## Kickoff prompt

Paste this into a new Antigravity conversation in this repo:

```text
You are executing workstream WS-05 ("The team") of the remediation plan in this repository.

Read these files completely, in this order, before doing anything else:
1. docs/remediation/00-EXECUTOR-RULES.md (non-negotiable; it overrides AGENTS.md, .agents/rules/* and your own preferences)
2. docs/remediation/AUDIT-SUMMARY.md
3. docs/remediation/evidence/CAPABILITIES.md (verified agent, permission and plugin contracts; use only confirmed keys and tool names)
4. docs/remediation/README.md, section 8 (the locked decisions D1 to D3)
5. docs/remediation/WS-05-team.md (your task)

Work on branch remediation/path-a and touch only the paths listed under Scope. Use only frontmatter keys and tool names confirmed in CAPABILITIES.md. Live evidence runs in a temporary repo outside this one, with the documented permission profile. Never use --dangerously-skip-permissions or any auto-approve setting. Ask me before installing the plugin or changing ~/.gemini settings, back up config.json and settings.json first, and uninstall and restore afterwards, as the Live evidence section describes.

If something the task needs is not supported, stop and report; do not simulate it.

When you finish: commit your work with the prefix "WS-05: ", run every Acceptance check, write docs/remediation/reports/WS-05-report.md using docs/remediation/REPORT-TEMPLATE.md, set your row in the README status table to Reported, commit the report as a second commit (never amend), reply with the report, and stop.
```
