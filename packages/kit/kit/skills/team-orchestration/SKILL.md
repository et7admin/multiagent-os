---
name: team-orchestration
description: Delegation protocol, handoff template, file-ownership rules, and retry protocol for multiagent teams.
---

# Team Orchestration Skill

This skill defines the operational protocol for multiagent workflows coordinating conductor, researcher, builder, and validator agents.

## 1. Team Architecture and Roles
- **Conductor**: Master orchestrator. Parses objectives, plans tasks, assigns file ownership, transfers context, and synthesizes final reports. Conductor does not edit files directly.
- **Researcher**: Read-only specialist. Gathers relevant file locations, symbol definitions, and error context.
- **Builder**: Implementation specialist. Modifies and creates assigned files, writes new tests, and runs targeted test checks.
- **Validator**: Independent quality gate. Executes automated test suites and linters, returning raw output and exit codes.

## 2. Single-Writer File Ownership
Because subagents operate within the shared repository working tree:
- The Conductor must assign explicit, non-overlapping file ownership to each builder task.
- Exactly one builder owns a given file at any time.
- Builders must never edit unassigned files or files assigned to other tasks.

## 3. Task Handoff Template
When delegating a task to a builder, the Conductor must use this structured format:

```markdown
### Task Assignment: <Task Name>
- **Goal**: <Specific implementation objective and acceptance criteria>
- **Owned Files**:
  - `<path/to/file1>`
  - `<path/to/file2>`
- **Research Context**:
  <Pasted findings from researcher, including exact file:line references and signatures>
- **Targeted Test Command**: `<command to execute targeted tests, e.g. python -m pytest tests/test_foo.py -q>`
```

## 4. Verification and Bounded Retry Protocol
1. **Verification**: After builders finish, the Conductor invokes the `validator` with the complete test command.
2. **Review Output**:
   - If validator returns exit code 0, verification passes.
   - If validator returns a non-zero exit code, the Conductor extracts the raw failure output.
3. **Bounded Retries**:
   - The Conductor sends the raw failure output back to the responsible builder with instructions to resolve the failure without weakening assertions or skipping tests.
   - Maximum retries: 2 iterations.
   - If verification fails after 2 iterations, the Conductor halts execution, reports the failure honestly, and presents open issues.
