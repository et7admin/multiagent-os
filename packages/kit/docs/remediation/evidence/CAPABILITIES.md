# Antigravity & Codex Platform Capabilities

**Version 2**, from the WS-01 fix round, 2026-09-24.
- **Executor:** Claude, at the owner's request.
- **Tools:** `agy` 1.2.9 and `codex-cli` 0.155.0-alpha.9.2, on Windows 11.

Version 1 (commit `f2ae8f4`) was rejected; see WS-01-verdict.md. Where a v1 statement was wrong, the correction is listed at the end.

**Evidence** lives in `WS-01/fix/<probe-id>/`. Each probe folder holds `command.json` (argv, working directory, prompt, exit code, duration), `stdout.txt`, `stderr.txt` and `cli-log-excerpt.txt`, with emails redacted. Every probe was produced by run_probe.py, with no hand editing. WS-01/fix/README.md indexes every probe.

## Summary

| Q | Capability | Verdict | Evidence | Notes |
|---|---|---|---|---|
| Q1 | Custom agents: location and format | CONFIRMED | `fix/F6a-workspace-agent`, `fix/Q8a-plugin-agent` | Workspace agents (`.agents/agents/<name>.md`) and plugin agents (`agents/<name>.md`) both answer via `--agent <name>`. No namespace is needed for plugin agents. `agy agents` prints nothing and can't be used as a check. |
| Q2 | Subagents: delegation | CONFIRMED | `fix/F4-subagent-run1..3` | 3 of 3 runs delegated. The worker runs as its own conversation in the **same working tree**, and its tool calls go through hooks. |
| Q3 | Hooks: payloads and failure behaviour | CONFIRMED | `fix/F5a..F5f`, `fix/payloads-bound/` | Workspace and plugin hooks both run. Crashing, invalid JSON, timing out, denying or returning `{}` all **block** the tool call. |
| Q4 | Permissions in headless mode | CONFIRMED | `fix/E3b`, `fix/E4`, `fix/E5*`, `fix/F3-settings/` | Rules in `~/.gemini/antigravity-cli/settings.json` are loaded. Plain rules match the exact command only, and loose regexes allow chaining, so use **anchored regexes**. Writes need `--mode accept-edits`. A hook's `allow` does **not** grant permission. |
| Q5 | Headless output contract | CONFIRMED | `fix/E3b`, `fix/T1-print-timeout`, `fix/F5*` | A denial, a timeout or a hook block all still return `"status": "SUCCESS"` with exit 0. The prompt can go on stdin (`--input-format text`). Exit code 3 / `AGY_ERROR` was **not reproduced**. |
| Q6 | Codex CLI | PARTIAL | `fix/F7-codex-read` | Signed in ("Logged in using ChatGPT"). This install can't use tools: a helper binary is missing. It still exits 0. |
| Q7 | Rules and skills discovery | CONFIRMED | `fix/F6b-rule-agents-skill-canaries`, `fix/Q8b-plugin-canaries-and-hook` | Workspace `.agents/rules/*.md` (`trigger: always_on`), `AGENTS.md`, skills, plugin `rules/AGENTS.md` and plugin skills all load. |
| Q8 | Plugins | CONFIRMED | `fix/Q8-plugin/` | `agy plugin validate` / `install` / `list` / `uninstall` work. The install is copied to `~/.gemini/config/plugins/<name>`. **Incident:** the verifier's own shell command emptied `~/.gemini/config/config.json`; it was restored (§6). |
| Q9 | Environment | CONFIRMED | v1 files `WS-01/agy/agy_version.txt`, `agy_models.txt`; CLI logs | `agy` 1.2.9. The IDE is Antigravity IDE 2.5.5 and was running during the probes. |
| Q10 | Running headless in a chosen folder | CONFIRMED | `fix/E0-baseline`, `fix/E1-new-project`, `fix/E2-project-by-name`, `fix/E3-write-accept-edits`, `fix/P1-payload-capture` | The default "CLI Project" has no folders, which is why v1's runs saw no workspace. `--new-project` binds the working directory; `--project <name>` reuses that project. |

## Contracts

### 1. Running headless in a chosen folder (Q10)

**E0: without a project, the agent sees no workspace.** Run from the folder with no project flag, the conversation joins the default project `CLI Project` (`default-cli-project`), which has no `projectResources`. The agent reports `{"workspace_folders": [], ...}`, hook payloads carry `"workspacePaths": []`, and commands default to `~/.gemini/antigravity-cli/scratch`. This explains every v1 capture.

**E1: `--new-project` binds the folder.** Run `agy --new-project` with the working directory set to the target folder. It creates `~/.gemini/config/projects/<uuid>.json`:

```json
{"id": "<uuid>", "name": "<folder name>", "projectResources": {"resources": [{"folderUri": "file://C:/path/to/folder"}]}}
```

The agent then reports the folder as its workspace.

**E2: `--project <name>` reuses it.** Later runs use `--project <name>` (the folder name) or `--project <uuid>`. No new project file is created.

**E3 / P1: with a bound project, everything happens in the folder.**
- Relative writes land in the folder.
- The workspace's `.agents/` hooks, rules, agents and skills load.
- Payloads carry `"workspacePaths": ["C:/path/to/folder"]` (forward slashes).
- `run_command` runs with `Cwd` set to the folder.

**No CLI command to delete a project.** There's no `agy project` subcommand. Removing a project means deleting its JSON file, which is undocumented storage.

### 2. Headless output (Q5)

**Fields:**
- `conversation_id`
- `status`
- `response`
- `duration_seconds`
- `num_turns`
- `usage`: `input_tokens`, `output_tokens`, `thinking_tokens`, `cache_read_tokens`, `total_tokens`
- optional `denied_actions`: `[{"action": "command"|"write_file"|…, "display_name": "RunCommand"|"WriteToFile"|…}]`
- optional `structured_output` (v1 capture `agy_schema.json`)

| Case | stdout JSON | stderr | Exit | Evidence |
|---|---|---|---|---|
| Success | `status: SUCCESS`, `response` present | — | 0 | `fix/E3-write-accept-edits` |
| Permission denied (headless can't prompt) | `status: SUCCESS`, `response: ""`, `denied_actions` non-empty | `jetski: no output produced — a tool required the "<perm>" permission …` | **0** | `fix/E3b`, `fix/E4`, `fix/E6` |
| `--print-timeout` expired | `status: SUCCESS`, `response: ""`, all usage 0 | `[agy] print timeout after 3s with turn in progress; returning partial output` | **0** | `fix/T1-print-timeout` |
| Blocked by a hook | `status: SUCCESS`, `response` contains the block message, **no `denied_actions`** | — | **0** | `fix/F5b`–`F5f` |
| Model/API failure | `AGY_ERROR {...}` on stderr, exit 3, per changelog 1.2.6 | — | 3 | **Not reproduced** |

**`status` and the exit code prove nothing.** A harness must treat any of these as failure:
- non-empty `denied_actions`;
- the timeout notice on stderr;
- a hook-block message (or a guard log entry);
- exit code 3 or an `AGY_ERROR` line.

**Prompt on stdin.** Passing `--input-format text` with the prompt on stdin works; every probe in `fix/` used it. This keeps untrusted text off the command line.

### 3. Permissions (Q4)

**Where rules live.** `~/.gemini/antigravity-cli/settings.json` is read at start-up. The log shows `CLI settings initialized: permissions=&{Allow:[…] Deny:[] Ask:[]}, toolPermission=request-review`, and also `applyUserSettings: no shared config permissions from ~/.gemini/config/config.json`, which suggests a second, shared location (not tested).

**Per-project grants.** The log line `ApplyProjectPermissionGrants: no grants for project "<name>"` shows projects can carry their own grants (not tested).

**Test results:**

| Rule(s) | Command | Result | Evidence |
|---|---|---|---|
| `command(git status)` | `git status` | allowed | `E5b` |
| `command(git status)` | `git status --short --branch` | **denied** (plain rules match the exact command only) | `E5` |
| none for it | `git log -1 --oneline` | denied | `E6` |
| `command(regex:git status.*)` | `git status --short --branch` | allowed | `E5c` |
| `command(regex:git status.*)` | `git status; echo CHAIN-CANARY-5D` | **allowed: the chained command ran** | `E5d` |
| `command(regex:^git status(\s+--?[A-Za-z-]+)*$)` | `git status --short --branch` | allowed | `E5e` |
| `command(regex:^git status(\s+--?[A-Za-z-]+)*$)` | `git status; echo CHAIN-CANARY-5F` | denied | `E5f` |

**Implications:**
- Every command rule must be an **anchored regex that excludes shell metacharacters**. Plain rules are too narrow; loose regexes are unsafe.
- **Writes:** without `--mode accept-edits`, a workspace write is denied (`E3b`, `denied_actions: write_file`). With it, the write is allowed (`E3`). A `write_file(<path>)` rule was not tested.
- **Reads:** reading a file inside a bound workspace needed no rule (`Q8b`: `view_file` on `README.md`).
- **Hook `allow` ≠ permission:** a PreToolUse hook returning `{"decision":"allow"}` did **not** get a write (`E3b`) or a command (`E4`) past the permission check.
- **Hook `ask`:** a hook returning `ask`, when no rule matched, was denied (`E7`). `ask` combined with a *matching* rule was not tested.

### 4. Hooks (Q3)

**Schema** (it loaded both from the workspace `.agents/hooks.json` and from a plugin's `hooks.json`):

```json
{"<hook-name>": {
  "PreToolUse":  [{"matcher": ".*", "hooks": [{"type": "command", "command": "python hook_logger.py pre",  "timeout": 5}]}],
  "PostToolUse": [{"matcher": ".*", "hooks": [{"type": "command", "command": "python hook_logger.py post", "timeout": 5}]}]
}}
```

**Execution:**
- The working directory is the folder containing `hooks.json`: `<workspace>\.agents` (`E3`), or the installed plugin folder `~/.gemini/config/plugins/<name>` (`Q8b`).
- `python` is resolved through `cmd`'s `PATH`. On this machine that finds `…\Python314\python.exe`, although the Windows Store stub appears first in `where python`: a portability risk for teammates.
- When both a workspace hook and a plugin hook exist, **both run**.

**Payloads:**
- **Verbatim captures** from a bound workspace are in `fix/payloads-bound/`, one file per tool per event.
  - **Tools:** `write_to_file`, `replace_file_content`, `view_file`, `run_command`.
  - **Events:** `pre_` and `post_`.
- **Argument keys by tool:**

  | Tool | Argument keys |
  |---|---|
  | `write_to_file` | `CodeContent`, `Description`, `Overwrite`, `TargetFile` |
  | `replace_file_content` | `AllowMultiple`, `Description`, `EndLine`, `Instruction`, `ReplacementContent`, `StartLine`, `TargetContent`, `TargetFile` |
  | `view_file` | `AbsolutePath` |
  | `run_command` | `CommandLine`, `Cwd`, `WaitMsBeforeAsync` |

  All four also carry `toolAction` and `toolSummary`.
- **Paths can be relative.** `TargetFile` can be relative or absolute (`E3b`: `probe_noaccept.txt`, then `C:\…\probe_noaccept.txt`). **A guard must resolve relative paths against `workspacePaths[0]`.**
- **PostToolUse includes the full `toolCall`.**
- **PreToolUse may fire more than once for one tool call** (`E3`: 2 pre, 1 post). Hooks must be safe to run repeatedly.
- **Subagent tool calls go through the same hooks** (`F4`: the worker's `write_to_file`).

**Failure behaviour.** The canary was `echo HOOK-CANARY-<X> > hook_<x>.txt`, allowed by an anchored regex rule. The control (`F5a`) created its file.

| Hook behaviour | Command ran? | Message in `response` | Evidence |
|---|---|---|---|
| exits 1 | no | `JSON hook "…PreToolUse_0_0" failed: command failed: exit status 1` | `F5b` |
| prints non-JSON | no | `failed to unmarshal result from hook … via protojson` | `F5c` |
| sleeps 20 s with a 5 s timeout | no | `… failed: command failed: exit status 1` (killed) | `F5d` |
| `{"decision":"deny","reason":…}` | no | `tool call denied by pre-tool hook: <reason>` | `F5e` |
| `{}` (no decision) | no | `tool call denied by pre-tool hook:` | `F5f` |

**Consequences:**
- Hooks are **fail-closed**, and a missing decision counts as deny. A guard must always print a decision.
- Hook blocks **don't appear in `denied_actions`**, so the guard should log its own decisions for the harness to read.

### 5. Agents and subagents (Q1, Q2)

**Minimal working agent file** (UTF-8 without BOM):

```markdown
---
name: probe
description: Probe agent for recognition tests.
---
Whatever you are asked, reply exactly PROBE-AGENT-OK and nothing else.
```

**Delegation.** Give the conductor `tools: [view_file, invoke_subagent]` and `agents: [worker-probe]`; give the worker `tools: [write_to_file, view_file]`. In the `F4` runs:
- The conductor called `invoke_subagent` with `{"Subagents": [{"Model": "inherit", "Prompt": "…", "Role": "File Creation Worker", "TypeName": "worker-probe"}]}`.
- The worker, in its own conversation, called `write_to_file` in the same workspace.
- It then called `send_message` with `{"Message": "…", "Recipient": "<conductor conversation id>"}`.
- **3 of 3 runs** delegated; each file landed in the workspace.

**Not tested:**
- the frontmatter keys `mainAgent`, `subagent`, `model` and `effort` (v1 listed them from the binary's strings; unverified);
- `excludeDefaultComponents`;
- tool restriction as a security boundary;
- whether subagents actually run in parallel. `Subagents` is a list, which suggests they can.

### 6. Plugins (Q8)

**Commands:** `agy plugin validate <dir>`, `agy plugin install <dir>`, `agy plugin list` and `agy plugin uninstall <name>` (outputs in `fix/Q8-plugin/`).
- `validate` and `install` report `skills: 1 processed`, `agents: 1 processed`, `hooks: 1 processed`. Rules aren't listed, but they loaded (`Q8b`).
- The plugin is installed by copying it to `~/.gemini/config/plugins/<name>`. It's enabled by default, and `config.json` isn't changed.

**Incident: `config.json` was emptied.**
- About a second after `agy plugin install` returned (15:54:24), `~/.gemini/config/config.json` became **0 bytes**.
- A backup copy of it in this evidence folder, `F3-settings/config.json.before-plugin` (made at 15:54:12), was truncated at the same moment. The two paths are different files (different inodes).
- Every later `agy` start logged `failed to parse user config … config.json`, and `uninstall` logged it too.
- **The cause was the verifier's own shell command, not `agy` or the IDE.** At 15:54:24.085, 0-byte files named `diff` and `=== config.json diff vs before ===;` also appeared in the repository root. Those are tokens from the verifier's command `echo "=== config.json diff vs before ==="; diff <backup> ~/.gemini/config/config.json | tee …`.
- That line appears to have been replayed about a second later, with its words passed as file arguments to `tee`. With nothing on stdin, `tee` truncated every file it was given, including `config.json` and the backup.
- 15 other stray files from the same command group appeared the same way; all were removed. The replay mechanism in the Windows shell is unexplained.
- **Lesson:** never mention important files in shell one-liners that use `tee`. Read and write them through a script with explicit paths.
- **Remedy applied:** the known-good 320-byte content (shown in the v1 report's AC-5, and captured at the start of Checkpoint A) was restored and verified to parse.
- **Requirement for the installer (defensive, even though `agy` didn't cause this):** back up `config.json` before any `agy plugin` command, check it parses afterwards, and restore it if needed. `doctor` must check that it parses.

### 7. Codex (Q6)

**Binary:** `~/.codex/.sandbox-bin/codex.exe`, v0.155.0-alpha.9.2. A native `.exe`, not on `PATH`.

**Sign-in:** `codex login status` prints `Logged in using ChatGPT` (exit 0).

**Relevant `exec` flags:** `-s/--sandbox`, `-C/--cd`, `--skip-git-repo-check`, `--ephemeral`, `--output-schema`, `--json`, `-o/--output-last-message`, `-m`, `-p/--profile`, `-c key=value`.

**Read test (`F7`):**
- Command: `codex exec - -s read-only -C <repo> --ephemeral --json -o <file>`, with the prompt on stdin.
- The final message was "I couldn't read README.md because the file-access tool failed."
- stderr: `failed to spawn code-mode host …\.sandbox-bin\codex-code-mode-host.exe: The system cannot find the file specified.`
- Exit code: **0**.

**Consequences:**
- **This Codex install can't use tools.** The review must send the diff and the relevant file contents on stdin, or the official Codex CLI must be installed properly.
- **The exit code proves nothing.** The review must be judged from its schema-validated verdict.

## Decisions (locked)

The owner locked these at Checkpoint A on 2026-09-24.

- **D1 Orchestration: native subagents through the conductor.**
  - **Evidence:** 3 of 3 runs delegated in a bound workspace (`F4`).
  - **Caveat:** subagents share the working tree. Isolation happens per run (the harness's git worktree), and single-writer ownership must be enforced by the conductor's instructions and checked by the harness gate.
- **D2 Packaging: an Antigravity plugin, installed with `agy plugin install <kit dir>`.**
  - **Evidence:** agents, rules, skills and hooks all load from the plugin (`Q8a`, `Q8b`).
  - **Condition:** the installer must protect `~/.gemini/config/config.json` (see Q8).
- **D3 Permission profile.**
  - **Invocation:** `--mode accept-edits` (workspace writes) and `--project <run project>`.
  - **Rules:** only **anchored** regex command rules, in `~/.gemini/antigravity-cli/settings.json`, for example:

    ```text
    command(regex:^git (status|diff)(\s+--?[A-Za-z-]+)*$)
    command(regex:^python -m pytest(\s+[\w./:=-]+)*$)
    ```

    The pytest rule's argument class must exclude `;`, `&`, `|`, `>`, `<`, backticks and `$`.
  - **Never** use `--dangerously-skip-permissions`.
  - **Sandbox:** not available on Windows (the IDE hides the option there); not tested.
- **D4 Codex contract.**
  - **Command:** `codex exec - -s read-only -C <worktree> --ephemeral --output-schema <schema> -o <file>` (plus `--json` for the event log), with the prompt on stdin.
  - **Context on stdin:** the review input includes the full diff and the changed files' contents.
  - **Verdict:** judge only the schema-validated `-o` file.
  - **Tools:** install the official Codex CLI on `PATH` if tool use is wanted; the `.sandbox-bin` copy is incomplete.

## Corrections to v1

| v1 statement | What the evidence shows |
|---|---|
| Q2 "NOT SUPPORTED", 1 of 3 | 3 of 3 once the workspace is bound. v1's runs had no workspace and were denied `RunCommand`. |
| "Workspace AGENTS.md and rules require trusted workspace context" | They load once the project is bound (`F6b`). No trust step is involved. |
| "Workspace-local hooks failed to load in untrusted workspaces" | They load once the project is bound (`E3`). |
| "Allow rules … unless PreToolUse hooks return allow" | A hook's `allow` doesn't grant permission (`E3b`, `E4`). |
| Hooks are fail-closed | Confirmed, now with captures (`F5b`–`F5f`), including that `{}` is treated as a deny. |
| `read_file` in the permission profile | Not needed for reads inside a bound workspace (`Q8b`). Not tested as a rule. |
| D1 "harness-sequenced" | Superseded: native subagents. |

## Not verified

- **Exit code 3 / `AGY_ERROR`** on model or API failure. It comes only from the changelog.
- **Hook `ask` with a matching allow rule.**
- **The `write_file(<path>)` rule form.**
- **The `~/.gemini/config/config.json` and per-project permission-grant locations.**
- **Parallel subagents.**
- **Tool restriction as a security boundary.**
- **`--sandbox` on Windows.**
- **The `-p` flag-order behaviour** reported in v1. Stdin is used instead.
- **Codex with a complete install** (tool use).
- **How the verifier's shell command came to be replayed**, which truncated `config.json` (see §6).
