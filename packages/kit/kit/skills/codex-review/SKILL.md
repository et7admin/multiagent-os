---
name: codex-review
description: Guide for independent second-family review (Codex, Claude, or both), schema-validated verdicts, and responding to findings.
---

# Independent Second-Family Review Skill

> **Note**: The independent review integration is available after WS-07.

This skill explains how independent cross-family code review operates and how agents must handle review findings.

## 1. How Independent Review Works
- **Cross-Family Reviewers**: Reviews are performed by an independent model family via `--reviewer codex` (default), `--reviewer claude`, or `--reviewer both` (unanimous dual-reviewer consensus). When `--engine claude` authors a run, self-review (`--reviewer claude` alone) is rejected in preflight so an authoring family never grades its own work alone.
- **Read-Only Sandboxing**:
  - Codex executes in an ephemeral read-only sandbox (`-s read-only`).
  - Claude executes in restricted headless mode (`--restricted --strict-mcp-config --tools ""`) with secret paths denied and `--permission-prompts none`.
- **Context Delivery**: Context including the prompt, diff, and modified file contents is supplied via standard input wrapped in untrusted data boundaries.
- **Schema-Validated Verdict**: Every reviewer produces structured JSON evaluated strictly against `kit/review/verdict.schema.json` (`approved`: boolean `true` or `false`, `summary`: string, and `findings`: array of `blocker`, `major`, or `minor` items). In `--reviewer both` mode, approval requires both reviewers to return `approved: true` with no `blocker` findings.

## 2. Responding to Review Findings
When a review rejects a diff or flags findings, agents must adhere to the following protocol:
- **Fix Legitimate Issues**: If a finding identifies a defect, omission, security concern, or test gap, update the implementation and re-verify through automated tests.
- **Explain Intentional Decisions**: If a finding is based on a misunderstanding or conflicts with explicit project requirements, provide a factual, evidence-backed explanation citing specific requirements.
- **Never Dismiss Findings**:
  - Never ignore findings without addressing them.
  - Never claim a finding is invalid without citing verifiable code or specification evidence.
  - Never alter review schemas or bypass review gates to force approval.
