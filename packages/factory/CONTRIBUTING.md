# Contributing

Thanks for helping. This project is small on purpose, so a few rules keep it that way.

## Ground rules

- **Standard library only at runtime.** Dev-only tools are `pytest`, `ruff` and `mypy`. Do not add a runtime dependency.
- **Failures must look like failures.** Every failure path ends in a named status and exit code from the table in [docs/DESIGN.md](docs/DESIGN.md). Never add a fallback that fakes success.
- **Never merge, never force-push, never write to the base branch.** A test scans the source for `--force`, `shell=True` and `merge`. Keep that test green rather than weakening it.
- **No shell.** Use argument lists with `multiagent_factory.proc.run_process`, so timeouts kill the whole process tree.
- **Strict typing.** `mypy --strict` must pass. Avoid `Any`.
- **No personal or private data** in code, tests, examples or docs: no real names, emails, company names, client names or local paths. Use `owner/name` and `acme/webapp` in examples.

## Setup

```
python -m venv .venv
.venv/bin/python -m pip install -e ".[dev]"     # Windows: .venv\Scripts\python
```

## Checks (all must pass)

```
ruff check .
ruff format --check .
mypy multiagent_factory
pytest
```

CI runs the same four commands on Python 3.12, 3.13 and 3.14.

## Tests

- Fast and hermetic: no network, no real agents, no real `gh`. The whole suite should stay around 30 seconds.
- Inject test doubles through constructors and parameters (`HarnessFactory`, `GitHubClient`, `Engine`, `ProcRunner`). Do not monkeypatch production modules from the inside.
- Use temporary git repositories for engine and record code. `tests/conftest.py` shares one seeded repository; tests that create worktrees, branches or remotes must use `fresh_repo`.
- Windows process start-up is slow, so avoid spawning processes you do not need. `FastGitRunner` answers the cheap preflight git queries for tests that are not about git.
- A new status path, config validation rule or CLI flag needs a test.

## Examples and templates

`multiagent_factory/templates/` is what `factory init` writes. `examples/` must be byte-identical copies, and a test enforces it. After editing a template, copy it over:

```
cp -r multiagent_factory/templates/issue-to-pr multiagent_factory/templates/single-repo examples/
```

The adapted skills live in `skills/`. The copies under the templates must match them.

## Adding a harness

Implement the `Harness` protocol in `multiagent_factory/harness.py` (`locate`, `auth_status`, `invoke`, `extract`), register it in `_HARNESS_CLASSES` and in the config's harness and family tables, and add tests with a scripted process runner. Verify flags against the CLI's `--help`; do not invoke a paid service from tests.

## Pull requests

Keep changes focused and describe what was verified. Update [CHANGELOG.md](CHANGELOG.md) for user-visible changes. If a change departs from [docs/DESIGN.md](docs/DESIGN.md), say so and update its Deviations section.

## Licence

By contributing you agree that your contribution is licensed under the MIT licence of this project.
