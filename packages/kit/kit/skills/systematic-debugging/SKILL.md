---
name: systematic-debugging
description: Protocol for isolating root causes, formulating hypotheses, creating reproduction tests, and verifying fixes.
---

# Systematic Debugging Protocol

Follow this 4-phase protocol whenever an unexpected error, test failure, or defect occurs:

## Phase 1: Problem Isolation
- Capture the exact error message, full stack trace, environment details, and exit codes.
- Identify the smallest reproducible failure scenario.
- Review recent diffs or changes to isolate what introduced the failure.

## Phase 2: Hypothesis & Root Cause Analysis
- Formulate a testable hypothesis explaining why the defect occurs.
- Trace the call stack and data flow leading to the error state.
- Do not make speculative edits hoping to fix the problem without understanding the root cause.

## Phase 3: Reproduction Test
- Write a failing test in the test suite that isolates and reproduces the bug before modifying any implementation code.
- Run the reproduction test and confirm that it fails with the expected error.
- Record the raw test output and exit code.

## Phase 4: Minimal Fix & Verification
- Implement the minimal code change necessary to resolve the root cause.
- Re-run the reproduction test and confirm it now passes with exit code 0.
- Run the full test suite and linters to confirm no regressions were introduced.
