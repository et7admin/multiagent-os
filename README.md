# MultiAgent OS

**An open-source software factory that runs on your own machine.** GitHub issues go in. Draft pull requests come out: each one planned, built, tested by the factory itself on a fresh copy, and reviewed by a different AI. **A human always merges.**

It drives the agent CLIs you already use (Claude Code, OpenAI Codex, Antigravity `agy`). There's no hosted service and no new account.

**See one finished example:** [a request, the questions, the change and the review](packages/factory/docs/EXAMPLE.md).

## When to use it, and when not

| Asking one AI is better when | This is better when |
|---|---|
| You are there and want to talk it through | You want to hand over a request and come back to a draft |
| It is a quick fix you will read line by line | You want proof that the tests ran, and a second AI's opinion, before you look |
| The project has no tests | The project has tests that you trust |

Hosted agents, such as GitHub Copilot's coding agent, also go from an issue to a pull request, and need no computer of yours to stay on. This one is for you if you want the work to run on your own machine with the AI programs you already pay for, the tests run again by something other than the AI that wrote the change, and a review by another vendor's AI.

It costs more: the short version makes about 4 AI calls for each change, the full one about 7, and the review uses a second subscription. In our trial, 47 lines of code and their tests took about 7 minutes and 110,000 tokens in the three calls that reported them, after a first try that ran into its 10-minute limit. If things keep failing, the shipped settings allow up to 9 builder calls of 30 minutes each; lower `timeout`, `max_attempts` and `max_stage_visits` in `factory.toml` to cap it.

## The two parts

| | `multiagent-factory` | `multiagent-kit` |
|---|---|---|
| Folder | [packages/factory](packages/factory) | [packages/kit](packages/kit) |
| Job | Takes a request to a draft pull request | Builds one change behind its own checks |
| State | Early. Tried with real agents on a practice project | Experimental together with the factory. Not needed |

```
issue --> intake --> triage --> spec --(you approve)--> build --> tests on a fresh copy --> review --> draft PR --(you merge)
```

## Principles

1. **Failures look like failures.** A missing tool, a timeout or a failed test stops the run with a named status and exit code. Nothing falls back to simulated success.
2. **Verify by running, not by trusting.** An agent saying "tests pass" isn't evidence. The gate runs the tests itself.
3. **No AI grades its own homework.** The family that wrote a change is never its only reviewer.
4. **Humans own decisions.** Spec approval, judgment calls and merging pause for a person.
5. **Everything is recorded.** Every stage keeps its prompt, raw output, result and timing.

## Quick start

You need Python 3.12 or newer, `git`, `gh`, and **two** of `claude`, `codex` and `agy`, all signed in. One AI builds, the other reviews.

**1. Install.** On Windows, in PowerShell:

```powershell
git clone https://github.com/et7admin/multiagent-os.git
cd multiagent-os
py -m venv .venv
.venv\Scripts\python -m pip install .\packages\factory
Set-Alias factory "$PWD\.venv\Scripts\factory.exe"
```

On macOS or Linux:

```bash
git clone https://github.com/et7admin/multiagent-os.git
cd multiagent-os
python3 -m venv .venv
.venv/bin/python -m pip install ./packages/factory
alias factory="$PWD/.venv/bin/factory"
```

**2. Set it up in your project.** Name the two AIs you have:

```
cd path/to/your/repo
factory init --example single-repo --builder claude --reviewer codex
```

Open `factory.toml`, set `github`, and check `test_cmd`: it must pass before you start, because a change is accepted only when every test passes. **Commit and push** the new files and `.gitignore`: a draft is only opened from a main branch that GitHub also has. Then create the label that marks requests for the factory:

```
gh label create factory:single-repo
```

`single-repo` is the short version: it builds straight from your request, without writing a description for you to approve. For the full line above, use `--example issue-to-pr` (its label is `factory:issue-to-pr`).

**3. Check, look, run.**

```
factory doctor
factory run --request "Fix the off-by-one in pagination" --dry-run
factory run --request "Fix the off-by-one in pagination"
```

Or start from the GitHub issues that have the label:

```
factory intake
factory run --issue 42
```

**What leaves your computer:** the two AIs you chose get your request, and they read your code through their own services, as they always do. They and the tests of what they wrote run as you, so anything else you can read on this computer could be sent too. Nothing goes to GitHub until you add `--publish`, except comments on an issue if you add `--post`. The run stops when it needs you and prints what to type next, including the command that shows you the change. The short name `factory` lasts until you close the window; repeat its line to get it back. More in the [factory README](packages/factory/README.md).

## Status

Early software. Four small changes have been made with real agents, all on a private practice project on Windows. One went on to a draft pull request; the other three stayed on the computer. Three were made with `codex` building and `agy` reviewing, one with `claude` building and `codex` reviewing. [What has been tried](packages/factory/README.md#what-has-been-tried) says exactly what has and has not. Start on a repository you don't mind.

It is **not a security sandbox**: the agents, and the tests of what they wrote, run as you. Read [the security notes](packages/factory/SECURITY.md) first.

Not built: Slack and Linear intake, a service that runs all the time, cloud runners and a dashboard.

## Credits

The factory's shape (foreman, workers, blueprint routes, human gates, scorers) and six of its skills are adapted from Warp's MIT-licensed [warp-factory-examples](https://github.com/warpdotdev/warp-factory-examples) and [common-skills](https://github.com/warpdotdev/common-skills). See [NOTICE](NOTICE). This project isn't affiliated with Warp.

## License

[MIT](LICENSE). Security reports: see [SECURITY.md](SECURITY.md).
