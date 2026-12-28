# multiagent-factory

A local-first software factory. GitHub issues go in. Draft pull requests come out, each one triaged, optionally specified, implemented behind a test gate, reviewed by a different AI model family, and handed to a human. **The factory never merges.**

It runs on your own machine, with the agent CLIs you already use (`claude`, `codex`, `agy`) and the GitHub CLI (`gh`). There is no hosted service and no runtime dependency beyond the Python standard library.

```
issue ──> intake ──> triage ──> spec ──[human gate]──> implement ──> review ──> pr ──> handoff
                                                     (test gate)   (other AI)  (draft)  (human merges)
```

Status: **v0.1, early.** Four small changes have been made with real agents, all on a practice project. See [one finished example](docs/EXAMPLE.md) and [What has been tried](#what-has-been-tried).

## Why

The design rules are in [docs/DESIGN.md](docs/DESIGN.md#principles-non-negotiable). In short:

1. **Failures look like failures.** A missing tool, a failed sign-in, a timeout, bad worker output or a failed test stops the run with a named status and a distinct exit code. Nothing falls back to simulated output.
2. **Verify by running, not by trusting.** A worker saying "tests pass" is not evidence. Only the factory's own test run is.
3. **Cross-family review.** The model family that wrote a change may not be its only reviewer. Config validation enforces this.
4. **Humans own decisions.** Spec approval and merging belong to people. Gates pause the run and save its state.
5. **Everything is recorded.** Every stage writes its prompt, raw output, parsed result and timing to a run folder.
6. **Small and dependency-free.** Python 3.12+, standard library only at runtime.

## Relation to Warp Factories

The shape of this project (a foreman, stage workers, blueprint routes, human gates and scorers) follows [Warp Factories](https://github.com/warpdotdev/warp-factory-examples). Several worker, scorer and skill texts are adapted from `warpdotdev/warp-factory-examples` and `warpdotdev/common-skills`, which are MIT licensed. See [NOTICE](NOTICE) for the exact credits and licence text.

The differences: this project runs locally against agent CLIs you already pay for, and needs no hosted platform. It is **not affiliated with, endorsed by or sponsored by Warp.**

## Requirements

- Python 3.12 or newer
- `git`
- `gh` (GitHub CLI), signed in, for issues, comments and pull requests
- **Two** of the agent CLIs `claude`, `codex` and `agy`, each signed in: one builds, another one reviews. `factory init` picks `claude` to build and `codex` to review; choose others with `--builder` and `--reviewer`.

The factory runs these CLIs **with your credentials and your permissions**. Read [SECURITY.md](SECURITY.md) before pointing it at a repository you care about.

## Quick start

Install it in its own environment, and give the command a short name for this window.

Windows (PowerShell):

```powershell
git clone https://github.com/et7admin/multiagent-os.git
cd multiagent-os
py -m venv .venv
.venv\Scripts\python -m pip install .\packages\factory
Set-Alias factory "$PWD\.venv\Scripts\factory.exe"
```

macOS or Linux:

```bash
git clone https://github.com/et7admin/multiagent-os.git
cd multiagent-os
python3 -m venv .venv
.venv/bin/python -m pip install ./packages/factory
alias factory="$PWD/.venv/bin/factory"
```

Create a factory inside the repository you want it to work on:

```
cd path/to/your/repo
factory init --example issue-to-pr        # or: single-repo
```

For example, `factory init --example issue-to-pr --builder codex --reviewer agy` needs no `claude`.

Edit `factory.toml`: set `repository.github` (`owner/name`), `repository.test_cmd` and `label`. Create the label on GitHub, commit and push the factory files, then check the setup:

```
factory doctor                            # config, tools, sign-in, gh repo and label
factory run --request "Add a --version flag" --dry-run     # prints the blueprint and first prompt; writes nothing
factory run --request "Add a --version flag"               # runs; stops at gates and before publishing
```

A run that reaches a human gate exits with code 10 and waits. It prints everything you need to decide, for example the whole description. Answer it with:

```
factory status                            # list runs
factory status RUN_ID                     # one run, with what it is waiting on
factory resume RUN_ID --answer "Approved. Keep it opt-in."
factory retry RUN_ID                      # if a step failed or was stopped: run only that step again
```

Nothing is pushed until you pass `--publish`. With `--publish`, the factory pushes the branch `factory/<run-id>` and opens a **draft** PR carrying your label. A human reviews and merges it. A run branches from your local base branch, so publishing is refused while that branch has commits that `origin` does not: they would otherwise land in the pull request without a review.

Issue-driven use:

```
factory intake                            # open issues with the label and no factory run yet
factory run --issue 42 --post --publish   # --post comments gate questions on the issue
```

If the issue was written by someone who does not belong to the repository, the run stops before anything is built, shows you the text, and goes on only after `factory resume RUN_ID --answer "build"`. Comments by such people are left out.

`factory init` writes a complete working example: `factory.toml`, `workers/` (foreman, triage, spec, implementer, reviewer), `skills/`, and two scorers. Complete copies live in [examples/](examples).

### Commands

| Command | What it does |
|---|---|
| `factory init [--path DIR] [--example single-repo\|issue-to-pr] [--builder AI] [--reviewer AI]` | Write an example factory. Never overwrites. |
| `factory doctor [--json] [--offline \| --live]` | Validate config and check tools, sign-in, repo state, gh repo and label. `--offline` skips every check that contacts an account. `--live` also asks each agent to repeat a code word, which uses some tokens. |
| `factory intake [--limit N] [--json]` | List open issues with the label and no factory run. |
| `factory run (--issue N \| --request TEXT) [--publish] [--post] [--json] [--dry-run]` | Run one work item. |
| `factory resume RUN_ID (--answer TEXT \| --accept-recommended) [--publish] [--post] [--json]` | Continue a run waiting at a gate, or retry a failed publish. If a gate comment could not be posted, this answers the gate; the questions are in the output and in `factory status`. `--accept-recommended` takes the recommended answer to every question, and so approves what the gate shows. |
| `factory retry RUN_ID [--publish] [--post] [--json]` | Run the step that failed or was interrupted again, keeping the steps before it. |
| `factory status [RUN_ID] [--json]` | List runs or show one. |
| `factory score RUN_ID [--json]` | Run the sampled scorers against a run. |
| `factory report [--json]` | Pass rate per scorer, statuses per stage, mean durations, tokens per agent. |

With `--json`, the last line printed to stdout by `run` and `resume` is `{"run_id", "status", "exit_code", "record_path"}`. `--dry-run` reports status `dry_run` with `null` ids.

### Run records

Each run lives in `.factory/runs/<run-id>/` next to `factory.toml`: `state.json`, `events.jsonl`, and one folder per stage with `prompt.md`, `stdout.txt`, `stderr.txt`, `result.json` and `meta.json`. The output of every test run is in `implement/`. The `.factory/` folder is git-ignored by `factory init`.

## What "the tests passed" means

The factory runs your `test_cmd` itself, on a **fresh copy of exactly the commit it will deliver**, in a folder without anything the builder left behind. Before that, it rejects a change that:

- is empty, or edits a protected file that already existed. In the examples that means every test file with a common name;
- adds a skip marker (`pytest.mark.skip`, `xfail`, `# noqa`, `it.only(` and similar);
- changes a file that decides how tests run: `conftest.py`, `pytest.ini`, `tox.ini`, jest, vitest and similar settings, the test settings in `pyproject.toml`, the scripts in `package.json`, a file named in `test_cmd`, or a module that would be loaded in place of the test tool or the standard library. If a change needs one of these, make it yourself or allow it in `repository.allow_test_setup`;
- contains a key in a known format, a value from your `.env` files, code such as `password = "..."` with a value that looks real (test files excepted), or a path in your home folder. This goes by patterns, so it can miss one (`repository.allow_private_data` lists files where such text is harmless);
- adds or changes a file that GitHub or another service would run as soon as it is pushed, such as a workflow. Nobody has read it at that point;
- comes with an answer that does not say the work is finished.

Everything the builder made becomes **one commit** on the run's own branch, wherever the builder put it. Rejected attempts are not in the history that gets pushed. The reviewer gets the diff of exactly the commit that was tested, and if a reviewer changes files or commits, that is undone.

Python packages of your project are imported from the copy, also when they are installed, as links or as files, and when a script starts the tests. Packages in subfolders need an `__init__.py` for that. In a project with npm, pnpm or yarn workspaces, set `setup_cmd`: without it Node would load the original packages, so the factory stops and says so. Other packages come from the `node_modules` of your checkout when the copy has none, or lacks one. The draft says so when the change loads a package that no `package.json` lists. If a change touches an existing test whose name follows a common pattern, the draft names the file.

A pass also has to run at least as many tests as passed before the change, when the output of the test tool shows the number (pytest, unittest, jest, vitest, `node --test`).

**What it does not mean.** The tests run code that an AI wrote, so this catches mistakes and shortcuts, not an attacker: a new test can still change how other tests behave while they run. It also says nothing about what your tests do not cover. Read the diff.

### Settings for the test run

| Key in `[repository]` | Default | What it does |
|---|---|---|
| `test_cmd` | required | The command that decides. Run without a shell. |
| `setup_cmd` | none | Prepares each fresh copy first, for example `npm ci`. |
| `test_timeout` | 600 | Seconds for each of the two. |
| `test_env` | none | Names of environment variables the tests need although they look like secrets. |
| `allow_test_setup` | none | Globs of files that decide how tests run, or run when pushed, and may still change. |
| `allow_private_data` | none | Globs of files that may hold text that looks like a key, for example made-up keys in tests. |

A plain program name such as `python`, `pytest` or `npm` is taken from the repository's own `.venv` or `venv` if it has one, then from PATH. `factory doctor` looks it up the same way as a run does.

## Engines: `builtin` or `kit`

`[implement] engine` chooses what turns an approved work item into a tested branch.

| | `builtin` | `kit` (experimental) |
|---|---|---|
| Tried with real agents | **Yes**, four changes | **No.** Only with stand-ins |
| What it is | A loop inside this project | Calls `multiagent-kit run` from [`packages/kit`](../kit) |
| Who can build | `claude`, `codex`, `agy` | `claude`, `agy` |
| Who can review inside it | Nobody; the review stage does | `claude`, `codex`, `both` |
| Branch | `factory/<run-id>` | `team/<id>` |
| Retries | Up to `max_attempts`, with the last 8 KB of failing output | The kit's own rules |

Use `builtin`. With `kit`, the factory reads the kit's result, then repeats the tests on a fresh copy itself (when `test_cmd` is set) and shows the kit's reason when it fails.

**Neither engine is a security sandbox.** An agent can do anything your user account can do. See [SECURITY.md](SECURITY.md).

## Statuses and exit codes

| Status | Exit | When |
|---|---|---|
| `handed_off` | 0 | Draft PR exists (or the branch is ready) and the handoff gate is open. |
| `ended` | 0 | Routed to `end` (not for this factory, or cancelled). |
| `waiting_on_human` | 10 | Paused at a gate, or at the publish step without `--publish`. |
| `config_invalid` | 20 | Bad `factory.toml`, worker, skill or scorer. |
| `preflight_failed` | 30 | Missing tool, not signed in, uncommitted files when a run starts, missing label, gh not authenticated, unknown run. |
| `worker_failed` | 40 | Harness non-zero exit, timeout or crash. |
| `worker_output_invalid` | 41 | Output is not valid JSON, or names a route the stage does not allow. |
| `implement_failed` | 50 | The engine did not pass the gate. |
| `publish_failed` | 60 | Push or PR creation failed. |
| `loop_limit` | 70 | A stage ran too many times, or the run made too many transitions. |
| `interrupted` | 130 | You stopped it. `factory retry` goes on from that step. |
| `internal_error` | 99 | Unexpected exception; the traceback is in the run folder. |

Command-line usage errors exit with 2 (the `argparse` default).

## Safety model

- **Humans merge.** The code never calls `gh pr merge` and has no merge path. A test scans the source for it.
- **Remote writes are opt-in.** Nothing is pushed or opened without `--publish` (or `defaults.publish = true`). Gate comments are posted only with `--post`.
- **No force pushes, no base-branch writes.** The only push is the factory's own branch (`refs/heads/<branch>:refs/heads/<branch>`), without tags or submodules, and the factory refuses to publish the base branch.
- **No shell.** Every subprocess uses an argument list. On timeout the whole process tree is killed, and whatever a finished command left running is ended too. If the factory itself is killed by force, its agents end with it on Windows. On macOS and Linux an agent can live on after a `kill -9`: check before you retry.
- **Read-only stages.** `claude` never gets the services connected to your account (`--strict-mcp-config`). Non-implement stages run it with `--tools "Read,Glob,Grep"` and `codex` with `--sandbox read-only`. `agy` has no verified read-only switch, so its read-only behaviour rests on the prompt.
- **Strangers cannot start a build.** An issue by someone outside the repository waits for your `build` (or a plain `approved` to its description). The factory checks that word itself; no AI decides what you meant. Their comments are never given to an agent, and `--post` puts no agent text on their issue.
- **The easy ways to your GitHub sign-in are closed** for tests and agents: `gh`, its tokens, and git's saved logins. SSH keys, and anything else your account can read, are not. Tests also get no environment variables that look like secrets.
- **Your project's git hooks do not run** for the factory's own commit and push, and the commit is not signed: a hook could run code from the change, or stop every run. `factory doctor` names the hooks it finds. Let CI do those checks.
- **Posted text is cleaned.** Known key formats, secrets in your `.env` files (by name or look, 8 characters or more) and your home folder are removed from pull requests and comments, and nothing in them can notify people, close issues or load images.
- **What you see is what is pushed.** One commit: the one that was tested and reviewed. If the branch moved since, publishing is refused.
- **One command at a time.** A second command on the same run is refused.
- **Untrusted text is fenced.** Issue text, comments and diffs go into prompts inside tagged blocks marked as data. This reduces prompt-injection risk; it does not remove it.
- **Everything is recorded** so a human can audit what each worker saw and said.

Details and limits are in [SECURITY.md](SECURITY.md).

## Configuration at a glance

`factory.toml` (schema v1) holds the name, `label`, `[repository]`, `[defaults]`, `[implement]` and the `[blueprint]` of stages, routes and gates. Validation is strict: unknown keys, routes to missing stages, unreachable stages, missing worker or skill files, a `builtin` engine without `test_cmd`, and same-family implementer and reviewer are all `config_invalid`. Read the commented examples in [examples/](examples) and the schema notes in [docs/DESIGN.md](docs/DESIGN.md).

Workers are Markdown files with frontmatter (`description`, `role`, `harness`, `model`, `skills`). Skills follow the Agent Skills format and are appended to the prompt of any worker that lists them. The six adapted skills are in [skills/](skills).

Scoring is measurement only in v0.1: `factory score` runs sampled judge prompts and `factory report` shows which scorers fail most. You edit workers and skills by hand.

## What is not done yet

From the v0.1 design, deliberately left out:

- Slack and Linear intake
- Webhooks and an always-on daemon (use a scheduled task or a GitHub Action; see [examples/github-action](examples/github-action))
- Cloud runners and multi-repo work items
- Automatic prompt self-improvement from scores
- A web dashboard

## What has been tried

| | With real agents | With stand-ins |
|---|---|---|
| `builtin` engine | Four changes on a practice project, on Windows | Yes |
| `codex` building, `agy` reviewing | Three changes | Yes |
| `claude` building, `codex` reviewing | One change | Yes |
| `claude` writing a spec that stops for approval | Once | Yes |
| `kit` engine | No | Yes |
| The scheduled example | No | No |
| macOS | No | No |
| Linux | No | The test suite, on every change |

One change went to a draft pull request; the other three stopped before that step. Expect rough edges, and please report them.

Also worth knowing:

- A finished handoff cannot be resumed; request changes by starting a new run.
- A run keeps its worktree in `.factory/runs/<run-id>/`. Remove it with `git worktree remove` when you no longer need it.

## Development

```
python -m venv .venv
.venv/bin/python -m pip install -e ".[dev]"     # Windows: .venv\Scripts\python
ruff check . && ruff format --check . && mypy multiagent_factory && pytest
```

The tests are hermetic and fast: fake harnesses, a fake `gh` layer, and temporary git repositories. They never call a real agent or the network. See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

MIT. See [LICENSE](LICENSE) and [NOTICE](NOTICE).
