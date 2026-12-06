# WS-01 — Platform Discovery: Evidence, Not Assumptions

| | |
|---|---|
| **Owner** | Gemini |
| **Depends on** | WS-00 |
| **Checkpoint after** | **A** (verifier) |
| **Product code changes** | None |

## Objective

Establish, with captured evidence, how Antigravity (the `agy` CLI and the IDE) and the Codex CLI actually behave, for every capability the kit relies on.

The original build never did this. Its hooks, agent definitions and Codex config were written from assumptions, and none of them works (AUDIT-SUMMARY, "Found while planning"). Every later workstream is built on the contracts you capture here.

## Scope

- **Repo files you may create:** only `docs/remediation/evidence/CAPABILITIES.md` and anything under `docs/remediation/evidence/WS-01/`.
  - Plus your report, and your row in the status table in `README.md`.
- **Where experiments run:** in a separate probe workspace outside this repo:
  - Create it: `mkdir $env:USERPROFILE\agy-probe; git -C $env:USERPROFILE\agy-probe init`
  - Copy the captures you need from there into `evidence/WS-01/`.
- **Out of scope:** every other file in this repo. Don't fix anything you find; record it.
- **Files outside the repo:** before changing anything under `~/.gemini/` or `~/.codex/`:
  1. Ask the owner.
  2. Copy the file to `<name>.bak-ws01`.
  3. Restore it at the end unless the owner tells you to keep the change.

## Starting knowledge

These points were found by the verifier while planning. **Treat them as leads, not facts:** confirm or refute each one.

**Where customizations live**
- **Workspace customizations** live in `.agents/` at the repo root. Also accepted: `.agent/`, `_agents/`, `_agent/`.
- **Rules** come from `GEMINI.md`, `AGENTS.md` and `.agents/rules/*.md`.
- **Global customizations** live in `~/.gemini/config/`.
- Source: the built-in skill at `~/.gemini/antigravity/builtin/skills/agy-customizations/`, including `docs/*.md`.

**hooks.json schema**
- **Structure:** top-level keys are hook *names*. Under each name are events: `PreToolUse`, `PostToolUse`, `PreInvocation`, `PostInvocation` and `Stop`.
- **Tool events** take groups of the form `{"matcher": "<regex>", "hooks": [{"type": "command", "command": "...", "timeout": <seconds>}]}`.
- **Execution:** the hook's working directory is the folder containing `hooks.json`. On Windows it runs via `cmd /c`.
- **Input:** JSON on stdin with camelCase keys. PreToolUse input contains `toolCall.name` and `toolCall.args` (for example `CommandLine`).
- **Output:** PreToolUse returns `{"decision": "allow|deny|ask|force_ask", "reason", "permissionOverrides", "overwrite"}`. PostToolUse returns `{}`.
- Source: `docs/hooks.md` in the same built-in skill.

**Plugins**
- **Layout:** `plugins/<name>/` containing `plugin.json`, `hooks.json`, `mcp_config.json`, `rules/AGENTS.md` and `skills/`.
- **Agents:** the online features page says plugins can also contain `agents/`: <https://antigravity.google/docs/cli/features>.

**Permissions and settings**
- **Allow/deny rules** such as `"command(git)"` go in `~/.gemini/antigravity-cli/settings.json`: <https://antigravity.google/docs/cli/features>.
- **Settings keys:** `toolPermission` (`request-review | proceed-in-sandbox | always-proceed | strict`), `enableTerminalSandbox` and `allowNonWorkspaceAccess`: <https://antigravity.google/docs/cli/reference>.
- **IDE settings (Antigravity IDE 2.5.5 on Windows):**
  - Agent Settings has a **Security Preset** (Default, Turbo, Custom) and a Strict Mode.
  - Under Custom, **Terminal Command Auto Execution** offers Require Review, Always Proceed and Proceed in Sandbox.
  - The IDE hides its sandbox options on Windows.
  - Source: UI strings in the installed IDE bundle; confirm in the UI.

**`agy` flags** (`agy --help`, version 1.2.6)
- **Flags:** `--agent`, `--model`, `--effort`, `--mode (accept-edits|plan)`, `--sandbox`, `--json-schema`, `--output-format (text|json|stream-json)`, `--input-format (text|stream-json)`, `--print-timeout`, `--conversation`, `--continue`, `--add-dir` and `--dangerously-skip-permissions`.
- **Subcommands:** `agents`, `models`, `plugin` and `mcp`.

**`agy changelog`**
- **Custom agents are Markdown files** whose frontmatter includes `tools`, `skills`, `agents`, `excludeDefaultComponents` and `enable_mcp_tools`.
- **Delegation:** agents that list `invoke_subagent` get the roster of available subagents (1.2.5).
- **Headless JSON output** reports `denied_actions` (1.1.27).
- **Model/API failures** print an `AGY_ERROR {...}` line on stderr and exit with code 3 (1.2.6).
- **Timeouts exit 0:** when `--print-timeout` expires, agy returns partial output, prints a warning on stderr, and exits 0 (1.1.28).
- **Plan approval:** headless runs approve implementation plans automatically (1.1.28).

**This machine**
- `agy agents` prints nothing (exit code 0), both inside this repo and in the home directory.
- Global GSD customizations are installed (`~/.gemini/config/agents|skills|rules`, and hook scripts in `~/.gemini/antigravity/hooks/`). Teammates won't have them.

**Codex** (official docs: <https://learn.chatgpt.com/docs/non-interactive-mode>, <https://learn.chatgpt.com/docs/config-file/config-reference>)
- **Headless invocation:** `codex exec -` reads the prompt from stdin.
- **Flags:** `--sandbox read-only|workspace-write|danger-full-access`, `-C/--cd`, `--json`, `-o/--output-last-message`, `--output-schema`, `--ephemeral`.
- **Project config:** a project `.codex/config.toml` loads only for trusted projects.
- **Roles** are declared under `[agents.<name>]` with `config_file` and `description`.
- Codex was **not installed** at planning time.

## Questions to answer

Give each question a verdict of **CONFIRMED**, **NOT SUPPORTED** or **UNCLEAR**, with evidence.

Only use harmless actions in experiments: `echo`, `git status`, or file writes inside the probe workspace.

### Q1. Custom agents: location and format

1. **Workspace location.** In the probe repo, create `.agents/agents/probe.md` with only `name` and `description` in its frontmatter. Its body: "Whatever you are asked, reply exactly PROBE-AGENT-OK."
2. **Test it.** From the probe repo, run `agy agents` and `agy -p "hello" --agent probe --output-format json`.
3. **Plugin location.** Repeat with the agent at `.agents/plugins/probe-kit/agents/probe.md`, plus a `plugin.json`.
4. **Frontmatter keys.** Record which frontmatter keys are honoured. To test one restriction, give the probe agent only a file-viewing tool and ask it to run `echo X`.

**Answer:** which locations work, the minimal working frontmatter, and what `agy agents` lists.

### Q2. Subagents: delegation and isolation

Set up a probe conductor whose `tools` include `invoke_subagent`, plus a probe worker subagent. Run headless: "Delegate to the worker: create hello.txt containing HELLO, then report what it did."

Record:
- whether delegation happened (transcript or JSON evidence);
- whether the file appeared, and where: the same working tree, or a worktree such as `.system_generated/worktrees`;
- how the result came back to the conductor;
- whether two subagents can run in parallel.

Run it 3 times and report how many of the 3 delegated successfully.

### Q3. Hooks: real payloads and failure behaviour

In the probe repo, write `.agents/hooks.json` in the documented schema, with these handlers:
- a **PreToolUse logger** (matcher matching all tools): appends its raw stdin plus `sys.executable` and the working directory to a log, and returns `{"decision":"allow"}`;
- a **PostToolUse logger** that returns `{}`;
- a **deny hook** for any command containing `HOOK-CANARY-DENY`.

Then drive tool calls with headless prompts. Run a command, write a new file, edit a file, view a file, and run `echo HOOK-CANARY-DENY`.

Capture and record:
- **Payloads verbatim:** the real tool names and argument keys for each tool. Copy these payloads into `evidence/WS-01/payloads/`; they become test fixtures later.
- **PostToolUse contents:** whether its payload identifies the tool or the file that changed.
- **Execution environment:** the hook's working directory, and which interpreter `python` resolves to under `cmd /c`.
- **Denials:** how a deny shows up in the JSON output and the transcript.
- **Failure modes:** what happens when a hook exits non-zero, prints invalid JSON, or runs past its timeout. Does the tool call still run (fail-open), or is it blocked (fail-closed)? Use a canary such as `echo HOOK-CANARY-CRASH`.
- **Matcher syntax:** whether `matcher` accepts `a|b` or needs `a\|b`.
- **Plugin hooks:** repeat one canary with the hook inside a plugin, and record that hook's working directory.

### Q4. Permissions in headless mode

- **Default behaviour:** with default settings, ask `agy -p` to run `git status` in the probe repo. Is the command denied (listed in `denied_actions`), or does something else happen?
- **Allow rules:** find where allow and deny rules can live (global `settings.json`, project level, plugin). Check the built-in skills and <https://antigravity.google/docs/permissions>. Add `command(git status)` and re-run.
- **Sandbox on Windows:** check whether `agy --sandbox` works on Windows at all, since the IDE hides its sandbox options there.
- **Flags:** test what `--mode accept-edits` and `--sandbox` actually change. For example: are file edits auto-approved? Are network or out-of-workspace writes blocked? Does `python -m pytest` still work under `--sandbox`?
- **Deliverable:** the least-privilege configuration that lets a headless builder do all of the following **without** `--dangerously-skip-permissions`:
  - edit files in the workspace;
  - run `python -m pytest`;
  - run `git status` and `git diff`.

### Q5. Headless output contract

Capture `--output-format json` output and exit codes for each of these:
- a successful turn;
- a denied action;
- `--print-timeout 5s` on a task that takes longer (record the exit code and stderr);
- a model/API error, if you can trigger one safely (otherwise UNCLEAR, citing the changelog);
- `--json-schema` with a small schema (does the output conform?).

List every JSON field you observe, including token usage and conversation ID. Also find how to pass a prompt without putting untrusted text on the command line, for example `--input-format stream-json` on stdin, and record the exact format.

### Q6. Codex CLI

- **If installed:**
  1. Capture `codex --version`, `codex exec --help` and `where codex`. Note whether the command resolves to a `.cmd` or `.bat` shim; that matters for command-line injection on Windows.
  2. In the probe repo, make a small commit-diff, then run one real review:
     ```powershell
     codex exec - --sandbox read-only -C <probe> --output-schema <schema> -o <out> --ephemeral
     ```
     Pass the prompt on stdin, and capture the output file and the exit code.
  3. From the official config reference, list the real keys for roles and instructions. State whether this repo's `.codex/config.toml` and `.codex/agents/adversarial_reviewer.toml` would do anything.
- **If not installed:** mark Q6 UNCLEAR and move on.

### Q7. Rules and skills discovery

In the probe repo, add:
- a canary rule, `.agents/rules/canary.md` with `trigger: always_on`: "If the user says RULE-CANARY, reply RULE-CANARY-OK";
- the same line in an `AGENTS.md` (as `AGENTS-CANARY`);
- a canary skill in `.agents/skills/canary/SKILL.md`.

Test each one headless and record which load.

### Q8. Plugins: install and share

- **Install:** run `agy plugin --help`. Can `agy plugin install` take a local directory? A git URL? Where does the plugin end up?
- **Loading:** with a probe plugin installed, do its agents, rules, skills and hooks load? Repeat the Q1, Q3 and Q7 canaries.
- **Enable/disable:** how do you enable and disable it, and where is that state stored?

### Q9. Environment

- **Versions:** `agy --version` (after WS-00) and `agy models`.
- **Global customizations:** list names only (not contents) in `~/.gemini/config/agents`, `skills`, `rules` and `plugins`, plus the contents of `~/.gemini/config/hooks.json`.
- **Interference:** did any global hook or rule visibly affect your probes?

## Deliverable: `docs/remediation/evidence/CAPABILITIES.md`

1. **Summary table:** one row per question, formatted `| Q1 | <capability> | CONFIRMED/NOT SUPPORTED/UNCLEAR | <evidence file or URL> | <notes> |`.
2. **Contracts:** exact working formats, copied from captures (redact secrets):
   - minimal agent file;
   - `hooks.json`;
   - a PreToolUse payload for each tool type;
   - a PostToolUse payload;
   - headless JSON output for success, denial, timeout and error;
   - permission rule syntax and where it lives;
   - how to pass the prompt;
   - the `codex exec` invocation and its output.
3. **Proposed decisions**, each with the evidence behind it:
   - **D1 Orchestration.** Choose *native subagents* if at least 2 of 3 Q2 runs delegated and produced the file. Otherwise choose *harness-sequenced tasks*.
   - **D2 Packaging.** Choose *plugin* if a locally installed plugin loaded agents, rules, skills and hooks. Otherwise choose *workspace `.agents/` copied by an installer*, or a hybrid, and explain.
   - **D3 Permission profile.** The exact rules, where they go, and whether to use the sandbox.
   - **D4 Codex contract.** The exact command, how input is passed, how output is parsed, and the exit codes.
4. **Surprises:** anything that contradicts the starting knowledge above.

## Acceptance checks

**AC-1 — Scope.** Expect only `docs/remediation/evidence/**`, `docs/remediation/reports/WS-01-report.md` and `docs/remediation/README.md` (your status row):

```powershell
git diff --stat <START>..HEAD; "EXIT=$LASTEXITCODE"
```

**AC-2 — Every question has a verdict.** Expect exactly 9 lines:

```powershell
Select-String -Path docs/remediation/evidence/CAPABILITIES.md -Pattern '^\| Q[1-9] \|'
```

**AC-3 — Evidence exists.** Expect PreToolUse payloads for a command tool, a write tool, an edit tool and a read tool; a PostToolUse payload; `agy` JSON outputs for success, denial and timeout; and Codex output (or Q6 marked UNCLEAR):

```powershell
Get-ChildItem -Recurse -File docs/remediation/evidence/WS-01 | Select-Object FullName, Length
```

**AC-4 — No secrets in evidence.** Expect no output:

```powershell
Get-ChildItem -Recurse -File docs/remediation/evidence | Select-String -Pattern 'AIza[0-9A-Za-z_-]{20}|sk-[A-Za-z0-9]{20}|ghp_[A-Za-z0-9]{20}|Bearer [A-Za-z0-9._-]{20}'
```

**AC-5 — Cleanup.** State what happened to the probe workspace and to any settings you changed (restored, or kept with the owner's approval). Paste the command output that shows it.

## Kickoff prompt

Paste this into a new Antigravity conversation in this repo:

```text
You are executing workstream WS-01 ("Platform discovery") of the remediation plan in this repository.

Read these files completely, in this order, before doing anything else:
1. docs/remediation/00-EXECUTOR-RULES.md (non-negotiable; it overrides AGENTS.md, .agents/rules/* and your own preferences)
2. docs/remediation/AUDIT-SUMMARY.md
3. docs/remediation/WS-01-platform-discovery.md (your task)

This workstream is research only. Do not change any file in this repository except under docs/remediation/evidence/, your report, and your row in the README status table. Run the experiments in the separate probe workspace described in the task file.

Every verdict needs evidence: a captured output file or an official documentation URL. Files already in this repository are not evidence. If you cannot establish something, mark it UNCLEAR and say what you tried.

Before changing anything under ~/.gemini or ~/.codex, ask me, back the file up, and restore it at the end unless I tell you to keep the change. Never use --dangerously-skip-permissions or any auto-approve setting.

When you finish: run the Acceptance checks, write docs/remediation/reports/WS-01-report.md using docs/remediation/REPORT-TEMPLATE.md, set your row in the README status table to Reported, commit with the prefix "WS-01: ", reply with the report, and stop.
```
