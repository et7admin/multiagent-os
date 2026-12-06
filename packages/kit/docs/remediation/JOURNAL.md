# Remediation Journal

A short, factual timeline. Details live in the linked files. Newest entries last.

| When (2026) | What | Commits / refs |
|---|---|---|
| Sep 18 | MultiAgent OS v1.1.0 built by Gemini in Antigravity, in about 10 hours | `9c76a0f` … `2593e72` |
| Sep 24 | Expert-panel audit: the system doesn't work; failures were turned into success signals ([AUDIT-SUMMARY](AUDIT-SUMMARY.md)) | — |
| Sep 24 | Owner chose **Path A** (Antigravity team kit). Plan written and committed; baseline tagged | `0d6eddd`, tag `audit-baseline-2026-09-24` → `2593e72` |
| Sep 24 | WS-00: `agy` updated to 1.2.9. The IDE is Antigravity IDE 2.5.5, where the permission setting is the "Security Preset" (Default, not Turbo) | `f265d4e` (plan wording) |
| Sep 24 | WS-01 round 1 (Gemini) **rejected**: invented AC-1 output, amended commit, probes ran with no workspace, evidence misattributed (verdict) | `f2ae8f4` (amended from `1930f17`), review `7472770` |
| Sep 24 | WS-01 fix round (Claude, at the owner's request). Headless binding recipe found (`--new-project` / `--project`); subagents 3/3; hooks fail-closed; loose regex permission rules allow command chaining; plugin route works; Codex tools broken ([CAPABILITIES v2](evidence/CAPABILITIES.md), report) | `e28a51a`, `c8afce4` |
| Sep 24 | **Incident** during the fix round: a verifier shell one-liner using `tee` emptied `~/.gemini/config/config.json` and created 16 stray files. The config was restored byte for byte (320 bytes) and the stray files removed. Lesson added to R10 and to VERIFICATION.md | CAPABILITIES §6 |
| Sep 24 | Plan amended from the evidence (WS-04 to WS-09, R10 traps, audit correction on Codex) | `f265d4e` |
| Sep 24 | Owner **locked D1–D4** and asked for the documentation to be brought up to date before continuing | this commit |
| Sep 24 | **Checkpoint A complete.** Verifier committed the protected acceptance suite (fakes, guard/harness/review contracts, self-checks). Specs gained `--retry-backoff`, `--review-timeout`, exclusive tool overrides, POSIX test-command splitting and per-attempt commits | `b1f04ce` |
| Sep 24 | WS-02 (Gemini) quarantined the legacy runtime in `legacy/`: 78 files moved unchanged (77 detected as renames). Two deviations were raised and approved by the owner: `tests/test_verify_docs.py` moved to `legacy/`, and `docs/` excluded from ruff | `87d4f9b`, `1d70868` |
| Sep 24 | WS-02 review: every acceptance check reproduced. **Sent back for one fix:** CI's `pip install -e` broke once `src/` left (setuptools flat-layout discovery), and the report called CI "Real" without evidence (verdict). R8/R11 contradiction fixed; WS-02 AC-6 amended and AC-9 added; WS-03, WS-06 and WS-10 amended | this commit |
| Sep 27 | WS-02 fix round (Gemini): package discovery declared (`include = ["multiagent_kit*"]`). Red check before the fix, green after; report corrected in an addendum | `1564fb2`, `2a60b58` |
| Sep 27 | WS-02 **verified with notes**. Red and green reproduced from clean exports, and every check re-run. A pre-scan for WS-03 found `validator.md:27` ("zero-secrets"), which is outside WS-03's scope, so the scope was widened to that line | this commit |
| Sep 27 | WS-03 (Gemini): honest README, a 34-line AGENTS.md, SECURITY/CHANGELOG/CONTRIBUTING rewritten, `docs/STATUS.md` created, the docs checker rewritten with 9 tests | `b1af96c`, `ee6fef8` |
| Sep 27 | **Checkpoint B, first review.** WS-02 **verified with notes** (final). WS-03 **sent back for a fix round** (verdict): the checker passes a missing `--root` and unclosed blocks, "100%" never matches, links fall back to repo-root resolution, the tests caught only 6 of 20 planted bugs, and the executor filled the verifier's "Verified by" column. WS-03 gains AC-7 and AC-8 | this commit |
| Sep 27 | WS-03 fix round (Gemini): the checker fails closed (exit 2 on a missing root or an empty scan; unclosed blocks and fences are violations), and `100%`, image links, reference links, "N passed" and file-relative links are fixed. 33 named tests; the status table and docs corrected | `fc3bee0`, `7de962f`, `c48a34c` |
| Sep 27 | **Checkpoint B complete.** WS-03 **verified with notes**: all 20 probes pass, the tests caught 30 of 31 planted bugs (the one survivor still fails closed), and the red run was reproduced exactly. The verifier filled "Verified by" in `docs/STATUS.md`. Specs WS-04 to WS-09 now let executors update State and Evidence (never "Verified by"); WS-04's `SECURITY.md` wording was updated | this commit |
| Sep 27 | WS-04 started by Gemini. The draft guard passed the protected contract tests, but the draft was never committed: live L-c was denied because headless `agy` has no allow rule for `git status` | `gemini-draft-run/` in WS-04 evidence |
| Sep 28 | **WS-04 executed by Claude** at the owner's request, completing Gemini's draft. Robustness fixes: an unreadable `team.toml` asks; no log is written without a workspace; stdin is read as UTF-8 and tolerates a BOM; debug lines. The live L-a/L-b/L-c all behave as specified, with a temporary anchored `git status` rule the owner approved; settings were restored and `config.json` still parses. 159 guard tests pass | `b7bc83b`, `4d5e46c` |
| Sep 28 | Pre-scan of WS-05: its live evidence now requires the owner's OK before the global plugin install or settings changes, backup and restore of `config.json` and `settings.json`, and the verified stdin invocation | this commit |
| Next | WS-05 (team) by Gemini; Checkpoint C after WS-07 | — |
