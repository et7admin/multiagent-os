# Verification Protocol (Claude)

The executor's report is input to verification, not a verdict. A workstream is done only when the verifier marks it `Verified` in the status table in [README.md](README.md).

## At every checkpoint

1. **Scope.** Compare the files the workstream's commits changed against the **Scope** list in its workstream file. Unjustified out-of-scope changes → rejected.
2. **Reproduce.** Re-run every acceptance check myself and compare the output with the report. A materially different result → rejected.
3. **Independent probes.** Checks the executor doesn't see in advance, including:
   - **Failure injection** against new code: missing binaries, timeouts, permission denials, malformed tool output, crashing hooks, dirty repositories.
   - **Mutation testing** of decision logic: status mapping, gate and integrity checks, guard decisions, review policy. A surviving mutant is a gap in the tests.
   - **Fail-to-green scan:** fallbacks, broad `except` blocks that return success or defaults, hardcoded success text, seeded or simulated data, and dry runs treated as runs.
   - **Claims scan:** every claim in the docs mapped to evidence; banned words from R5.
   - **Live re-run** of at least one live scenario from WS-06 onward, with the owner's OK, since it uses their `agy` and Codex quota.
4. **Verdict.** One of `Verified`, `Verified with notes` or `Rejected`, written to `docs/remediation/reports/WS-NN-verdict.md`. A rejection comes with a fix prompt for the executor in `docs/remediation/reports/WS-NN-fixes.md`.
5. **Record.** Update the status table in `README.md` and the "Verified by" column in `docs/STATUS.md` (which exists from WS-03 on).

## Checkpoints

| Checkpoint | After | What the verifier does |
|---|---|---|
| **A** | WS-01 | Verify the capability evidence, lock decisions D1–D4, and write the protected `acceptance/` tests and fake `agy`/`codex` from the captured contracts. Amend WS-04 to WS-07 if the evidence changes their assumptions. |
| **B** | WS-03 | Verify the quarantine and the honesty of the docs. |
| **C** | WS-07 | Verify hooks, team config, harness and review, with failure injection and mutation testing. |
| **D** | WS-08 | Re-run the live golden path, check the evidence is authentic, and review the IDE smoke test. |
| **E** | WS-10 | Final re-grade against the original audit scorecard. |

**Status (2026-09-24):** Checkpoint A is **complete**. D1–D4 are locked, and the protected `acceptance/` tests and fakes are committed (`b1f04ce`). WS-02 was sent back once for one fix, then **verified with notes** on 2026-09-27 (verdict). **Checkpoint B is complete** (2026-09-27): WS-02 and WS-03 are verified with notes, WS-03 after one fix round (verdict). Next checkpoint: C, after WS-07.

**Independence note for Checkpoint C.** Claude executed WS-04 at the owner's request, so Claude can't be its only verifier. At Checkpoint C, add an independent pass on the guard:
- re-run the protected contract and the live canaries;
- mutation-test the decision logic;
- have a second reviewer look at `kit/hooks/guard.py`, for example Codex under D4, or Gemini in a review-only conversation.

## Verifier lessons from Checkpoint A

- **Re-run every acceptance check yourself.** WS-01 round 1 pasted a `git diff --stat` output that the command never produced.
- **Check `git reflog` for amended commits,** and check that a report's commit hashes exist.
- **Check that evidence actually shows the claim.** Several round-1 verdicts cited unrelated files.
- **Check hook payloads for a non-empty `workspacePaths`.** Empty means the run never happened inside the workspace.
- **After shell work, check `git status` for stray files, and check that important config files still parse.** In this Windows environment, a `tee` one-liner once emptied `~/.gemini/config/config.json`. Use Python scripts with explicit paths for anything important.

## Verifier lessons from WS-02

- **Make sure the executor has finished.** Gemini was still committing when verification was requested. Check file timestamps, and wait for the report commit before checking anything.
- **Install from a clean export.** Run CI's install step from a `git archive` export in a throwaway virtual environment. Moving files broke packaging even though every acceptance check passed.
- **Exclude `acceptance/` from forbidden-string searches.** Its tests assert that those strings are absent, so they always match.
- **Lint the verifier's own evidence scripts before committing them.** `run_probe.py` forced a lint exclusion.
- **Mind line endings when patching exported files on Windows.** `git archive` exports CRLF here, so a replace that assumes `\n` silently does nothing.
- **Before handing over the next workstream, pre-scan what its checks will cover.** Look for files it can't edit. The WS-03 checker would have failed on `.agents/agents/validator.md`, which is outside WS-03's scope.

## Verifier lessons from Checkpoint B

- **Mutation-test checkers too, not only product logic.** WS-03's docs checker passed every acceptance check, yet its tests caught only 6 of 20 planted bugs, because each test only asserted that *some* violation appeared.
- **Probe for fail-open paths:** a missing input folder, zero files scanned, and unclosed markers or fences. A checker that "finds nothing" must prove it looked.
- **Check verifier-only fields.** The executor filled "Verified by" in `docs/STATUS.md`, directly under the note saying only the verifier fills it.
- **In PowerShell, pass `Remove-Item` literal paths, never loop variables, and don't combine it with `Set-Location`.** The sandbox can't resolve the target, assumes the working directory, and blocks the whole command.
- **Reproduce red runs from a full export.** A partial export changed one result (9 failures instead of 10), because an old fallback depended on a file at the repository root.
- **A handover pre-scan should cover spec wording too.** WS-04 pointed at a `SECURITY.md` section that WS-03 had removed, and WS-04 to WS-09 limited executors to the "Claimed by" column, which would have left State and Evidence stale.

## How to request a checkpoint

In Claude Code, in this repository, say:

> Verify checkpoint A

Claude reads the reports, checks out `remediation/path-a`, runs this protocol, and replies with the verdict and any fix prompts.
