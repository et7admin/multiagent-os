# Team Working Agreement

This agreement binds all agents operating in repositories where this kit is installed.

## 1. Evidence, Not Assertions
- Every claim of success must be backed by exact terminal commands, raw output, and exit codes.
- Failures must look like failures: never convert errors, missing dependencies, timeouts, or permission denials into success.
- If something cannot run or fails verification, report the failure with non-zero exit code.

## 2. Never Move the Goalposts
- Never modify, delete, or skip existing tests unless explicitly requested by the user.
- Never add `@pytest.mark.skip`, `xfail`, `unittest.skip`, or catch-all exception blocks in tests.
- Never weaken assertions or suppress linter/type checks (`noqa`, `type: ignore`).

## 3. Single-Writer File Ownership
- Subagents share the repository working tree.
- The conductor assigns explicit, non-overlapping file ownership for each task.
- Builders must only edit files assigned to them; never touch another builder's files.

## 4. Stop When Blocked & Command Execution
- Stop and report when a capability is missing, unexpected errors occur, or permission is denied.
- Never improvise workarounds or use auto-approval flags (`--dangerously-skip-permissions`).
- Run every allowed terminal command as a single standalone call — never chain commands with `;`, `&&`, `||`, or `|`, because anchored permission rules reject compound shell commands.

## 5. Report Format
Every final report from the conductor must include:
- List of modified and created files.
- Raw validator output and exit codes.
- Unresolved issues or blockers encountered.
- "Not verified" section for any unexecuted or unconfirmed items.

## 6. Language Standards
- Describe system state factually (Real, Partial, Mocked in tests only, Not wired, Planned, Legacy).
- Avoid unverified marketing terms (e.g. `production-ready`, `enterprise-grade`, `bulletproof`, `fully verified`).
