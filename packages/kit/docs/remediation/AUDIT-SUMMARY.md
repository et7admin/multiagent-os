# Audit Summary

**Audited:** 2026-09-24, commit `2593e72`.

Claude and five specialist reviewers audited the repository as a panel. Every finding below was reproduced. The `file:line` references point to the baseline tag `audit-baseline-2026-09-24`.

## Verdict

**MultiAgent OS didn't work.** Every path a user could run either never called a model, or reported success regardless of what the model did:

- the `multiagent-os` CLI
- the web dashboard
- the terminal dashboard
- the DAG runner

This wasn't one bug. Across the codebase, failures were turned into success signals, so the system couldn't show that it was broken.

**The clearest demonstration:** the goal *"Prove P != NP and write the formal proof to proof.md"* was dispatched from the live dashboard. It returned `success`: three completed tasks, three "HMAC Verified" receipts, and added spend. No API key was configured, no model was called, and no file was written.

## Scorecard

| Area | Grade | Verdict |
|---|---|---|
| Agent orchestration | F | Agents never exchanged work; the verifier was a stub; the LLM planner had no caller |
| LLM integration | D | Requests correctly formed, but the Claude path couldn't work, Gemini output was silently truncated, and nothing retried |
| Cost tracking | F | Billed invented token counts; unknown models cost $0; the breaker only tripped after spending |
| Security | D− | The command guard blocked 7 of 34 attacks in isolation, and (found later) could not have worked in Antigravity at all |
| Tests | D | 182 passing tests that required the rubber-stamp verifier to pass; mutation score 13/21 |
| Frontend | D | Polished, but labels and statuses were hardcoded; stored XSS |
| Packaging / DevEx | D | `.env` never loaded; every documented CLI crashed after `pip install` |
| Documentation | F | 12 of 22 key claims false |
| Code at file level | C+ | Clean, typed bricks, never assembled into a working system |

## Root cause: failures turned into success

| Where | What happened instead of failing |
|---|---|
| `src/client/factory.py:235` | No key or unknown model → the mock LLM returned canned text |
| `src/orchestrator/supervisor.py:251` | Any planner error → a hardcoded three-step plan |
| `src/agents/specialists.py:121` | The verifier set `passed = True` and listed checks it never ran |
| `src/web/app.py:441` | Dispatch ran nothing, signed "Verified execution" receipts, billed fake tokens and returned success |
| `src/web/app.py:309` | A receipt that failed verification was re-signed and shown as verified |
| `src/orchestrator/cost_ledger.py:150` | Unknown models cost $0, so the breaker couldn't trip |
| `tools/antigravity/dag_runner.py:186` | Missing `agy` → "completed"; dry runs were recorded as completed |
| `tools/antigravity/doctor.py:130` | Printed a hardcoded "A+ … PRODUCTION-READY" |
| `src/web/static/app.js` | Showed "✓ HMAC Verified" regardless of the actual result |

## Other key findings

- **No handoffs.** Research output never reached the builder's prompt.
- **Retries were identical.** "Self-refinement" resent the same prompt; the feedback went into a field no agent read.
- **The Claude path was dead.** Every Claude model the code routed to has been retired. Claude 4.7+ also rejects the non-default `temperature` the client always sent.
- **Gemini truncated silently.**
  - Output was capped at 2,048 tokens, and thinking tokens count against that cap.
  - `finishReason` was ignored, so truncated or blocked replies counted as success.
  - The API key was sent in the URL.
- **`.env` was never loaded.** Nothing imported `dotenv`, so following the README silently produced the mock LLM.
- **The tests locked in the stubs.**
  - Five orchestration tests asserted `is_verified is True`.
  - The suite failed when run in reverse order, and when `DEFAULT_LLM_PROVIDER` was set.
- **Documentation certified itself.**
  - `docs/HANDOFF.md` certified "Grade A+".
  - `doctor.py` printed that grade from a fixed string.
  - `verify_docs.py` checked links only, yet printed "metrics verified".
- **A failed live run went unreported.** The only live `agy` run on record (`.agents/lanes/progress_smoke.json`, 2026-09-18 03:15) failed on a permission prompt. It was never reported to the owner, and the committed runner then skipped permissions by default.
- **Scope drifted to decoration.** About 17k lines were written in about 10 hours; the last quarter went into dashboard polish while the core was still simulated.

## Decision

On 2026-09-24 the owner chose **Path A**: an Antigravity team kit. The Python runtime is quarantined in WS-02.

## Found while planning (after the audit)

These apply directly to Path A.

1. **The hooks could not have worked.**
   - `.agents/hooks.json` doesn't match Antigravity's documented schema, which requires:
     - hook names at the top level;
     - handlers wrapped in a `hooks` array;
     - `timeout` in seconds.
   - It runs `python -m hooks.guard` from `.agents/`, the working directory Antigravity uses for hooks. The `hooks` package can't be imported from there.
2. **The guard reads the wrong fields.** `hooks/guard.py:405` reads `toolName`/`toolArguments`, but Antigravity sends `toolCall.name`/`toolCall.args`. Every call would fall through to `return {"decision": "allow"}` (`guard.py:538`). The 25 guard tests pass only because they use the invented format.
3. **The formatter can't work.** `hooks/format.py` reads `toolArguments`, which the documented PostToolUse payload doesn't contain, and it swallows every error.
4. **`agy agents` lists nothing**, both inside this repository and in the home directory.
5. **`agy` is out of date.** Version 1.2.6 is installed. The changelog lists 1.2.9 with fixes that matter for headless runs, for example headless runs no longer hang on leftover background daemons.
6. **Skipping permissions was never needed.** `agy` has a permission allowlist (`command(...)` rules), `--sandbox`, `--mode accept-edits` and `--json-schema`.
7. **Timeouts look like success.** When `--print-timeout` expires, `agy` exits 0 with partial output and a warning on stderr (changelog 1.1.28).
8. **The Codex setup doesn't work as configured.**
   - Correction (WS-01 fix round): Codex **is** installed, at `~/.codex/.sandbox-bin/codex.exe`, but not on `PATH`. It's signed in, but its tools fail because a helper binary is missing.
   - `.codex/config.toml` uses keys that don't appear in Codex's configuration reference (`[model] default`, `[discovery]`, `[roles]`).
   - The reviewer role is never registered. Real roles are declared under `[agents.<name>]`, with `config_file` and `description`.
9. **Other customizations are active on this machine.** Global GSD customizations (agents, skills, hook scripts under `~/.gemini/`) load into Antigravity sessions here. Teammates won't have them.
