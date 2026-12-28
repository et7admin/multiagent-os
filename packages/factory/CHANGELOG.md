# Changelog

All notable changes to this project are recorded here. The format follows [Keep a Changelog](https://keepachangelog.com/), and the project follows [Semantic Versioning](https://semver.org/).

## [Unreleased]

Fixes from the first runs with real agents and from an audit.

### Security

- An issue by someone outside the repository now waits for a person before anything is built, and comments by such people are no longer given to agents.
- Tests run without a GitHub sign-in and without environment variables that look like secrets. Agents run without the GitHub sign-in.
- Text that agents wrote is cleaned before it is posted: keys, `.env` secrets, the home folder, mentions, issue references, HTML and images.
- A change that contains a key or a path in the home folder is rejected.

### Added

- `repository.setup_cmd`, `test_timeout`, `test_env` and `allow_test_setup`.
- `factory init --builder` and `--reviewer` choose which AIs build and review.
- A run you stop ends as `interrupted` (exit 130). `factory retry` goes on from there, also when the computer went down in the middle.
- Only one command at a time can work on a run.
- Every stop and failure ends with the commands you can use next, including the one that shows the change. A failed test run names the tests.
- `factory retry RUN_ID` runs only the step that failed and keeps the finished ones.
- `factory doctor --live` sends every agent a small real prompt and checks the answer.
- Every agent call is recorded with the model asked for, the model the CLI reported and its tokens. They appear in `factory status` and the PR body, and `factory report` totals the tokens.
- Gate questions carry choices, a recommendation and a reason. `factory resume RUN_ID --accept-recommended` takes them all.

### Changed

- **"Passed" is stricter.** The tests run on a fresh copy of exactly the commit that is delivered. A change that alters how tests run is rejected, and so is a pass that ran fewer tests than before or an answer that does not say the work is finished. An answer that could not be read used to be accepted.
- A paused run prints everything needed to decide: the whole description at a gate, the whole draft before publishing.
- The draft pull request starts with what was asked, the agreed description and your answers. It lists every open question of the builder and the reviewer, and marks the builder's words as its own.
- The reviewer and the draft are told when the change was too long to show in full.
- The `kit` engine is labelled experimental. The factory repeats its tests and shows its reason when it fails.
- The scheduled example takes the label off an issue before it starts, so no issue runs twice.
- The builtin engine stops with `worker_failed` when an agent reports an error or a denied action. Before, a second visit could pass on the earlier code.
- `questions` in the worker contract are objects. Plain strings from older workers and run records are still accepted.
- Publishing is refused, before anything is pushed, when the run started from base-branch commits that `origin` does not have. `factory doctor` and the start of a run warn about them.
- Later stages now get the checks the factory ran, with exit codes and the last output, instead of only the implementer's summary.

### Fixed

- `npm` and other `.cmd` programs start on Windows. The setup check and the run find the test command the same way, in the project's own `.venv` first.
- Machine-made files (`__pycache__`, `node_modules` and similar) stay out of the change.
- Output from before a timeout is kept, and the message shows the last of it.
- `codex` on Windows gets a temporary folder of its own; its sandbox needed minutes for a full one.
- Publishing is refused when the branch moved after it was tested.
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
