# Changelog

All notable changes to this project are recorded here. The format follows [Keep a Changelog](https://keepachangelog.com/), and the project follows [Semantic Versioning](https://semver.org/).

## [Unreleased]

Fixes from the first run with real agents, and four additions that came out of it.

### Added

- `factory retry RUN_ID` runs only the step that failed and keeps the finished ones.
- `factory doctor --live` sends every agent a small real prompt and checks the answer.
- Every agent call is recorded with the model asked for, the model the CLI reported and its tokens. They appear in `factory status` and the PR body, and `factory report` totals the tokens.
- Gate questions carry choices, a recommendation and a reason. `factory resume RUN_ID --accept-recommended` takes them all.

### Changed

- The builtin engine stops with `worker_failed` when an agent reports an error or a denied action. Before, a second visit could pass on the earlier code.
- `questions` in the worker contract are objects. Plain strings from older workers and run records are still accepted.
- Publishing is refused, before anything is pushed, when the run started from base-branch commits that `origin` does not have. `factory doctor` and the start of a run warn about them.
- Later stages now get the checks the factory ran, with exit codes and the last output, instead of only the implementer's summary.

### Fixed

- `agy` never received its prompt: `-p` makes it ignore stdin. The adapter now uses text input and JSON output, passes the schema, and fails the stage on an error or a denied action.
- `factory doctor` recognises the Microsoft Store placeholder for `python` instead of passing it.
- A failed sign-in check names the command that fixes it, and JSON status output is no longer echoed.

## [0.1.0] - 2026-12-06

First release. A working skeleton of the design in `docs/DESIGN.md`.

### Added

- `factory` command line: `init`, `doctor`, `intake`, `run`, `resume`, `status`, `score`, `report`, with `--json` and `--dry-run`.
- Strictly validated `factory.toml` (schema v1), worker, skill and scorer files, with a small strict frontmatter parser.
- Blueprint stage graph with routes, reachability checks, route validation, human gates, visit and transition caps.
- Named statuses with distinct exit codes (0, 10, 20, 30, 40, 41, 50, 60, 70, 99).
- Harnesses for `claude`, `codex` and `agy`; prompts on stdin, no shell, whole-process-tree kill on timeout.
- Two implementation engines: `builtin` (git worktree, baseline, protected paths, skip-marker rejection, test gate, bounded retries) and a `multiagent-kit` adapter.
- PR stage that pushes only with `--publish` and opens or updates a labelled draft PR; the factory never merges.
- Run records: `state.json`, `events.jsonl`, per-stage prompt, raw output, parsed result and timing.
- Sampled, deterministic scorers (`factory score`) and an aggregate `factory report`.
- Two complete examples (`single-repo`, `issue-to-pr`) with five workers and two scorers each, written by `factory init` and mirrored under `examples/`.
- Six skills adapted from `warpdotdev/common-skills` (MIT), credited in `NOTICE`.
- A scheduled-workflow example (`examples/github-action/factory-intake.yml.example`).
- Hermetic test suite and CI on Python 3.12, 3.13 and 3.14.

### Known limits

- The `kit` engine needs `multiagent-kit` (in this repository under `packages/kit`).
- The agent CLI adapters were not exercised against the real paid services.
- Slack and Linear intake, a daemon, cloud runners and a dashboard are not part of this release.
