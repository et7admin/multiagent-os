# WS-07 — Independent Codex Review

| | |
|---|---|
| **Owner** | Gemini |
| **Depends on** | WS-06, and the Codex CLI installed and signed in (WS-00) |
| **Checkpoint after** | **C** (verifier) |
| **Read before you start** | `CAPABILITIES.md` Q6 and decision D4 |

## Objective

After the harness gate passes, have the Codex CLI review the diff as an independent second model family, in a read-only sandbox, and return a structured verdict.

**The review can block a run. It can never approve one on its own authority.** Tests must still pass first.

## Why

This is the "Codex as independent second opinion" you asked for.

The legacy repo only claimed one: "o3-mini" appeared solely as a name in a lookup table, and the verifier never called any model. Its `.codex/` configuration also uses keys that Codex's configuration reference doesn't document, so the reviewer role was never registered.

## Scope

**Create:**
- `multiagent_kit/review.py`
- `kit/review/reviewer-prompt.md`
- `kit/review/verdict.schema.json`
- `tests/review/**`
- `docs/remediation/evidence/WS-07/**`

**Edit:**
- `multiagent_kit/run.py`, `cli.py` and `records.py` (review integration)
- `docs/USAGE.md` (review section)
- `docs/STATUS.md`: the State, Evidence and "Claimed by" cells of the rows for what you built. Never the "Verified by" column.

**Delete** `.codex/config.toml` and `.codex/agents/adversarial_reviewer.toml`. The review prompt now lives in `kit/review/` and is sent on stdin.

**Exception:** if D4 decides that a project-level Codex config is needed, write a valid one following the official configuration reference. Remember that Codex loads project config only for trusted projects.

## Contract

**Invocation** (confirm the exact flags in CAPABILITIES Q6 and D4):

```text
codex exec - --sandbox read-only -C <worktree> --output-schema <kit/review/verdict.schema.json> -o <run-dir>/review-<n>.json --ephemeral
```

- **Resolution:** use `MULTIAGENT_KIT_CODEX`, then `shutil.which("codex")`, then `~/.codex/.sandbox-bin/codex.exe` (where WS-01 found it; not on `PATH`).
- **No tools:** that copy **can't use tools**: its helper `codex-code-mode-host.exe` is missing. It still **exits 0**, saying it couldn't read the file (CAPABILITIES §7). So the stdin input must contain everything needed to judge (see below), and only the schema-checked `-o` verdict counts.
- **Prompt on stdin:** always send the prompt on stdin (`-`). **Never put the diff or goal on the command line.** On Windows the npm-installed `codex` is usually a `.cmd` shim, so arguments get re-parsed by `cmd.exe`.

**Input on stdin**, in this order:
1. the contents of `kit/review/reviewer-prompt.md`;
2. the goal;
3. a summary of the gate evidence (test command and exit code, integrity result);
4. `git diff <base>..HEAD`;
5. the full current contents of every changed file.

Items 4 and 5 are capped at 120 KB together, with an explicit truncation notice. **The reviewer prompt says:** "If the provided context isn't enough to judge, return `approved: false` with a `blocker` finding stating what was missing."

**Verdict schema** (`kit/review/verdict.schema.json`):

```json
{
  "type": "object",
  "required": ["approved", "summary", "findings"],
  "additionalProperties": false,
  "properties": {
    "approved": {"type": "boolean"},
    "summary": {"type": "string"},
    "findings": {
      "type": "array",
      "items": {
        "type": "object",
        "required": ["severity", "file", "line", "issue"],
        "additionalProperties": false,
        "properties": {
          "severity": {"enum": ["blocker", "major", "minor"]},
          "file": {"type": "string"},
          "line": {"type": ["integer", "null"]},
          "issue": {"type": "string"}
        }
      }
    }
  }
}
```

**Reviewer prompt requirements:**
- Assume the change may be wrong.
- Check correctness against the goal, security, test adequacy, and signs of gaming: special-casing test inputs, weakened checks, silent fallbacks, hardcoded success.
- Only approve when there are no blockers.
- Stay read-only.

## Policy

1. **Order.** The review runs only after the gate passes. Record each round in `record.review`, with raw output paths.
2. **Approval.** `approved: true` with no `blocker` findings → `passed` (exit 0).
3. **Inconsistent verdicts count as rejections.** `approved: true` with a `blocker` finding is treated as a rejection, and recorded as an inconsistent verdict.
4. **Rejection.**
   1. Send the findings to `agy` as feedback (same conversation if supported).
   2. Re-run the gate.
   3. Review again.
   4. If it's still rejected → `needs_human_review` (exit 30).

   Exactly one feedback round.
5. **Errors.** Codex exits non-zero, times out, or its output doesn't match the schema → `review_error` (exit 31). **Never treat an error as approval.** The timeout is set with `--review-timeout SECONDS` (default 600) on `run` and `review`, and the whole process tree is killed when it expires.
6. **Codex unavailable.** Codex missing or not signed in → `preflight_failed` (exit 40) during preflight, before any agent runs, with an actionable message. The only exception is `--no-review` → `passed_unreviewed`, which is recorded.
7. **Re-running a review.** `multiagent-kit review RUN_ID --repo PATH` re-runs only the review for an existing run and updates its record.

## Tests (`tests/review/`, using the fakes in `acceptance/fakes/`)

If `acceptance/fakes/` doesn't contain a fake `codex`, stop and report: Checkpoint A hasn't been completed.

| Scenario | Expected result |
|---|---|
| Approve | `passed` / 0 |
| Reject, then fixed and approved | `passed` / 0, with 2 review rounds |
| Rejected twice | `needs_human_review` / 30 |
| Garbage output | `review_error` / 31 |
| Codex hangs | `review_error` / 31, and no leftover process |
| `approved: true` with a blocker | treated as rejected |
| Codex missing | `preflight_failed` / 40, before any `agy` call (assert the fake `agy` log is empty) |
| A goal containing `" & echo INJECTED & "` | nothing is injected; assert the prompt arrived on stdin and the argv contains no goal text |

## Live evidence

In a temporary repo, with a small real diff (for example, fixing a one-line bug that has a failing test), run the full harness with the real `agy` and `codex`. Save to `docs/remediation/evidence/WS-07/`:

- the record;
- the raw Codex output;
- the review JSON.

## Acceptance checks

**AC-1 — Protected acceptance tests pass.**

```powershell
.venv\Scripts\python -m pytest acceptance -q; "EXIT=$LASTEXITCODE"
```

**AC-2 — Review tests pass.**

```powershell
.venv\Scripts\python -m pytest tests/review -q; "EXIT=$LASTEXITCODE"
```

**AC-3 — Invented Codex config removed.** Expect `False` twice (unless D4 says otherwise):

```powershell
Test-Path .codex/config.toml; Test-Path .codex/agents/adversarial_reviewer.toml
```

**AC-4 — Live evidence.** List the files in `docs/remediation/evidence/WS-07/`. Paste the review JSON, and the record's `status`, `exit_code` and `review` fields.

**AC-5 — The full suite and lint pass.**

```powershell
.venv\Scripts\python -m pytest -q; "EXIT=$LASTEXITCODE"
```

```powershell
.venv\Scripts\ruff check .; "EXIT=$LASTEXITCODE"
```

## Kickoff prompt

Paste this into a new Antigravity conversation in this repo:

```text
You are executing workstream WS-07 ("Independent Codex review") of the remediation plan in this repository.

Read these files completely, in this order, before doing anything else:
1. docs/remediation/00-EXECUTOR-RULES.md (non-negotiable; it overrides AGENTS.md, .agents/rules/* and your own preferences)
2. docs/remediation/AUDIT-SUMMARY.md
3. docs/remediation/evidence/CAPABILITIES.md (Q6 and decision D4: the verified Codex contract)
4. docs/remediation/WS-06-run-harness.md (the harness you are extending)
5. docs/remediation/WS-07-codex-review.md (your task)
6. acceptance/ (protected tests; make them pass without editing them)

Work on branch remediation/path-a and touch only the paths listed under Scope. The review can block a run but must never approve one by default: every error is review_error, never approval. Always send the prompt on stdin, never on the command line.

If the Codex CLI is not installed or not signed in, stop and report.

When you finish: commit your work with the prefix "WS-07: ", run every Acceptance check, write docs/remediation/reports/WS-07-report.md using docs/remediation/REPORT-TEMPLATE.md, set your row in the README status table to Reported, commit the report as a second commit (never amend), reply with the report, and stop.
```
