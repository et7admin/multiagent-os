# WS-NN Report — <title>

- **Executor:** <model name exactly as shown in Antigravity>
- **Branch:** `remediation/path-a`
- **START:** <output of `git rev-parse HEAD` before your first change>
- **Commits:** <work commit hash(es)>; the report is committed separately afterwards (never amended)
- **Started / finished:** <local timestamps>
- **Executor's claim:** Complete / Partial / Blocked. Only the verifier marks a workstream Verified.

## 1. What changed

Raw output of:

```powershell
git diff --stat <START>..HEAD
```

Then, for each group of files, one or two sentences on why it changed.

## 2. Acceptance checks

Include every check from the workstream file, in the same order.

### AC-1 <name from the WS file>

Command:

```powershell
<exact command>
```

Raw output, including the `EXIT=` line:

```text
<output>
```

Result: **PASS** or **FAIL**. No other values.

(Repeat for AC-2, AC-3, …)

## 3. State of each component in scope

| Component | State | Evidence |
|---|---|---|
| <component> | Real / Partial / Mocked in tests only / Not wired / Planned | <file under evidence/ or test name> |

## 4. Deviations from the spec

What you did differently from the workstream file, why, and the evidence that forced it. Write "None" if there were none.

## 5. Blockers and open questions

Anything that stopped you or needs a decision from the owner or the verifier.

## 6. Not verified

List everything you didn't verify directly. "None" is rarely true.

## 7. Notes for the verifier

Anything that would help the verifier reproduce your evidence: environment details, commands to replay, files to inspect.
