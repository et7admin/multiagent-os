# WS-11 — Run Viewer (Optional)

| | |
|---|---|
| **Owner** | Gemini |
| **Depends on** | Checkpoint E, and the owner choosing to build it (decision D5) |
| **Checkpoint after** | The verifier reviews it on request |

## Objective

A local, read-only web page that shows real run records (`<repo>/.multiagent-kit/runs/*/record.json`), so you can browse:

- runs and their statuses;
- attempts;
- gate output;
- review verdicts.

It keeps the visual style you liked from the legacy dashboard, but everything it shows comes from a record.

## Why

The legacy dashboard was the most visible part of the project, and entirely simulated:

- seeded telemetry;
- hardcoded "✓ Verified" labels;
- a dispatch button that ran nothing.

It also had a stored XSS and froze under load.

## Scope

**Create:**
- `multiagent_kit/viewer/**`
- `tests/viewer/**`
- the viewer section of `docs/USAGE.md`
- `docs/remediation/evidence/WS-11/**`

**Add** the CLI subcommand `multiagent-kit view --repo PATH [--port N]`.

**Dependencies:** use either the standard library alone, or an optional `viewer` extra (for example FastAPI and uvicorn). Justify the choice. The core kit must not require them.

You may copy styles from `legacy/python_os/src/web/static/styles.css`. Copy them; never import from `legacy/`.

## Requirements

**Read-only**
- No endpoint writes, dispatches or changes anything.
- Runs are started only from the CLI.

**Honest**
- **Empty state:** with no records, the page says "No runs yet".
- **Every value comes from a record:** each status, count and duration shown is read from a record, never computed optimistically or hardcoded.
- **Statuses shown verbatim** as recorded.
- **Nothing implies progress:** no animation suggests progress on finished runs, and nothing is seeded.

**Secure**
- **Network:** binds to `127.0.0.1` only.
- **Access token:** generates a random token at startup, printed in the terminal, and requires it on every request.
- **Host check:** rejects requests whose `Host` header isn't `127.0.0.1:<port>` or `localhost:<port>`. This blocks DNS rebinding.
- **Headers:** sends `Content-Security-Policy: default-src 'self'`, `X-Content-Type-Options: nosniff` and `frame-ancestors 'none'`.
- **Rendering:** record data reaches the page only through `textContent` or DOM APIs. Never through `innerHTML`, `outerHTML`, `insertAdjacentHTML` or template-string HTML.
- **Limits:** pagination at 50 runs per page; each log view limited to its last 64 KB.

**Robust**
- Failed requests show a visible error state.
- The page stops polling after repeated failures, and shows that it is disconnected.

## Tests

- **Records unchanged:** the API returns the records exactly as stored, and paginates.
- **Access control:** a request without the token → 401; a wrong `Host` header → 400 or 403.
- **XSS:** a record whose goal is `<img src=x onerror=alert(1)>` is rendered as text. Use a browser test if one is available. Otherwise add a test that fails if the viewer's JavaScript uses any HTML-injection sink.
- **Empty state:** with no records, the page shows "No runs yet".

## Acceptance checks

**AC-1 — Viewer tests pass.**

```powershell
.venv\Scripts\python -m pytest tests/viewer -q; "EXIT=$LASTEXITCODE"
```

**AC-2 — No HTML-injection sinks.** Expect `EXIT=1`:

```powershell
git grep -n -E "innerHTML|outerHTML|insertAdjacentHTML" -- multiagent_kit/viewer; "EXIT=$LASTEXITCODE"
```

**AC-3 — It shows real records.** Take screenshots of the viewer showing the WS-08 records, and save them to `evidence/WS-11/`.

**AC-4 — Full suite and local CI pass.**

```powershell
powershell -ExecutionPolicy Bypass -File scripts\ci-local.ps1; "EXIT=$LASTEXITCODE"
```

## Kickoff prompt

Paste this into a new Antigravity conversation in this repo:

```text
You are executing workstream WS-11 ("Run viewer", optional) of the remediation plan in this repository.

Read these files completely, in this order, before doing anything else:
1. docs/remediation/00-EXECUTOR-RULES.md (non-negotiable; it overrides AGENTS.md, .agents/rules/* and your own preferences)
2. docs/remediation/AUDIT-SUMMARY.md (the legacy dashboard section explains what not to repeat)
3. docs/remediation/WS-11-run-viewer.md (your task)

Work on branch remediation/path-a and touch only the paths listed under Scope. The viewer is read-only and shows only values read from run records. It has no seeded data, no hardcoded status labels, and no HTML injection sinks.

If something blocks you, stop and report.

When you finish: commit your work with the prefix "WS-11: ", run every Acceptance check, write docs/remediation/reports/WS-11-report.md using docs/remediation/REPORT-TEMPLATE.md, set your row in the README status table to Reported, commit the report as a second commit (never amend), reply with the report, and stop.
```
