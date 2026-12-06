# WS-00 — Preparation

**Owner:** you (the repo owner) and Claude · **Gemini:** not involved · **Blocks:** every other workstream

## Tasks

1. **Claude** (once you approve): create branch `remediation/path-a` from `main`, commit `docs/remediation/`, and tag the audited state `audit-baseline-2026-09-24`.
2. **You: update the Antigravity CLI.** Version 1.2.6 is installed. The changelog shows headless fixes the harness depends on, for example 1.2.9 stops headless runs hanging on leftover background daemons.

   ```powershell
   agy update
   agy --version
   ```

3. **You: decide on the Codex CLI.** WS-01 found a signed-in copy at `~/.codex/.sandbox-bin/codex.exe`, not on `PATH`. It can review whatever it's sent on stdin, but it **can't use tools**, because a helper binary is missing.
   - That copy is enough for WS-07, which sends the full diff and changed files on stdin.
   - For a complete install, follow OpenAI's official instructions, sign in with your ChatGPT account, and confirm with `codex --version`.
4. **You: set Antigravity's permission preset for the whole remediation.** In Antigravity IDE 2.5, open **Agent Settings** (Command Palette → "Quick Settings Panel").
   - Set **Security Preset** to **Default** ("Ask for permission for sensitive operations"). Or choose **Custom** and set **Terminal Command Auto Execution** to **Require Review**.
   - Never use **Turbo** ("Always allow commands and file access") or **Always Proceed**.
   - Check the preset dropdown in the agent chat panel ("Agent Settings (For Project)") isn't set to Turbo for this repo.
   - The IDE doesn't offer its sandbox options on Windows.
5. **You: use a fresh conversation for each workstream.** This keeps context clean and avoids the drift of the original 54-turn build conversation.
6. **You: leave the two untracked files alone.** `ENTIRE_CONVERSATION_ARCHIVE.md` and `ARCHIVE_REGISTRY.json` are yours. No workstream touches them; commit or move them only if you decide to.

## Done when

- `git branch --list remediation/path-a` and `git tag --list audit-baseline-2026-09-24` each print one line.
- `agy --version` prints 1.2.9 or later. Claude records the output in the status table in `README.md`.
- `codex --version` prints a version, or WS-07 is marked deferred in the status table.
