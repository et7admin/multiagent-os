# Changelog

All notable changes to this project are recorded here. The format follows [Keep a Changelog](https://keepachangelog.com/), and the project follows [Semantic Versioning](https://semver.org/).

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

- The `kit` engine needs `multiagent-kit`, which is not public yet.
- The agent CLI adapters were not exercised against the real paid services.
- Slack and Linear intake, a daemon, cloud runners and a dashboard are not part of this release.
