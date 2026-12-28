# Changelog

All notable changes to this project are recorded here. The format follows [Keep a Changelog](https://keepachangelog.com/), and the project follows [Semantic Versioning](https://semver.org/).

## [Unreleased]

Fixes from the first runs with real agents and from an audit.

### Security

- An issue by someone outside the repository now waits for a person before anything is built, and comments by such people are no longer given to agents.
- Tests and agents run without `gh`'s sign-in, GitHub tokens and git's saved logins. Tests also run without environment variables that look like secrets. SSH keys and files are not hidden.
- Text that agents wrote is cleaned before it is posted: keys, `.env` secrets, the home folder, mentions, issue references, HTML and images.
- A change that contains a key or a path in the home folder is rejected, and a run is always pushed as one commit, so a rejected attempt is not in the history.
- A run stops when Node would test the original packages of a workspace instead of the changed ones. Counts of passed tests cover every package, and skipped tests are shown.
- When tests already failed before the change, a run says so and stops after one attempt. The draft says when added test files did not run, and when the builder made files that git ignores.
- On an issue by a stranger, the pause for the description also shows the issue itself and who wrote it. Hidden characters are shown as `<U+200B>`.
- A change with `password = "..."`, or with more key formats, is refused. Files that `.gitattributes` keeps out of a diff are checked too.
- Files made by `setup_cmd` or by your own tests are no longer part of the change.
- The draft names Node packages that no `package.json` lists.
- `factory init` sets `npm test` for a Node project, and a run says which AI is working and for how long at most.
- Edits that a person makes in a run's folder are never deleted. Publishing stops and names them.
- When the base branch was rebased during a run, the message says how to bring the change over.
- On Windows a file called `nul`, which some commands make by accident, no longer fails the run.
- The draft shows the reviewer's findings and merge risk, not only the summary. A review that says nothing is refused.
- Works with current versions of `claude`, which refused the answer format the factory sent, so that no run with it could start.
- Stopping a run while git makes a folder no longer blocks the retry or leaves a half-filled folder in use.
- You can answer, retry and publish while your own checkout has uncommitted files. Runs that stopped at the loop limit, on an internal error or on a failed setup command can be retried. A closed output pipe or a failed last comment no longer fails a run.
- The project's git hooks are not run, commits are not signed, `claude` runs without the services connected to your account, and a push never takes tags along.
- A change to a workflow, or another file that runs as soon as it is pushed, is rejected.
- Only a plain go-ahead starts work on a stranger's issue, checked by code. `--post` puts no agent text on such an issue.

### Added

- `repository.setup_cmd`, `test_timeout`, `test_env`, `allow_test_setup` and `allow_private_data`.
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
- The builtin engine stops with `worker_failed` when an agent reports an error. An action that `agy` was denied also stops it; one that `claude` was denied is listed in the draft under "Not verified". Before, a second visit could pass on the earlier code.
- `questions` in the worker contract are objects. Plain strings from older workers and run records are still accepted.
- Publishing is refused, before anything is pushed, when the run started from base-branch commits that `origin` does not have. `factory doctor` and the start of a run warn about them.
- Later stages now get the checks the factory ran, with exit codes and the last output, instead of only the implementer's summary.

### Fixed

- `npm` and other `.cmd` programs start on Windows. The setup check and the run find the test command the same way, in the project's own `.venv` first.
- Python tests import from the fresh copy when the project is installed with links to the checkout. Before, they could pass on the old code.
- Work that a builder commits itself, or puts on another branch, is taken in. A reviewer's commits are undone.
- Names such as `task-list-...` are no longer mistaken for keys.
- The examples protect test files wherever they are, and the draft names existing tests that were changed.
- Whatever a command leaves running is ended after it. On Windows an agent also ends when the factory itself is killed; before, it went on working and a retry started a second one beside it.
- A program that holds a test copy open no longer breaks every later test run.
- A run's folder that lost its git link is replaced. Before, the factory's git commands could reach your own checkout.
- Output with arrows or other alphabets can be redirected to a file on Windows. It is written as UTF-8.
- When an agent stops with an error, the message shows its reason, such as a usage limit.
- `factory doctor` works on a repository without labels, and asks for an npm setup command only when the project needs one.
- A run whose setup command failed can be retried. After publishing, the link is shown. The commit carries the title of the request.
- Machine-made files (`__pycache__`, `node_modules` and similar) stay out of the change.
- Output from before a timeout is kept, and the message shows the last of it.
- `codex` on Windows gets a temporary folder of its own; its sandbox needed minutes for a full one.
- Publishing is refused when the branch moved after it was tested.
- `agy` never received its prompt: `-p` makes it ignore stdin. The adapter now uses text input and JSON output, passes the schema, and fails the stage on an error or a denied action.
- `factory doctor` recognises the Microsoft Store placeholder for `python` instead of passing it.
- A failed sign-in check names the command that fixes it, and JSON status output is no longer echoed.

## 0.1.0 (2026-12-06, never released)

The first version in this repository. No release has been published yet. A working skeleton of the design in `docs/DESIGN.md`.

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
