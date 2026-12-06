# MultiAgent OS

**An open-source software factory that runs on your own machine.** GitHub issues go in. Draft pull requests come out: each one triaged, optionally specified, built inside a test gate it can't tamper with, and reviewed by a different AI family. **A human always merges.**

It drives the agent CLIs you already use (Claude Code, OpenAI Codex, Antigravity `agy`). There's no hosted service and no new account.

## The two parts

| | `multiagent-factory` | `multiagent-kit` |
|---|---|---|
| Folder | [packages/factory](packages/factory) | [packages/kit](packages/kit) |
| Job | Decides **what** to build and **when** | Builds **one** thing and proves it works |
| Input | GitHub issues with your factory label, or a request | One goal and a repository |
| Output | A draft PR, a record of every stage, and scores | A branch, test evidence and a review verdict |
| Key ideas | Foreman, stage workers, routes, human gates, scorers | Isolated worktree, protected tests, retries, cross-family review |

The factory's implement stage uses one of two engines, set in `factory.toml`:
- **`engine = "kit"`** calls the kit. It's the stronger gate, and the recommended setting once the kit is installed.
- **`engine = "builtin"`** is a lighter gate that needs nothing else. The examples ship with this setting so they work out of the box.

There's no silent fallback between them: if the configured engine isn't available, the run stops with `preflight_failed`.

```
issue --> intake --> triage --> spec --(human approves)--> implement --> review --> draft PR --(human merges)
                                                              |
                                                       multiagent-kit run:
                                                       worktree -> agents -> protected-test gate
                                                       -> retries -> rival-family review
```

## Principles

1. **Failures look like failures.** A missing tool, a timeout, a denied action or a failed test stops the run with a named status and exit code. Nothing falls back to simulated success.
2. **Verify by running, not by trusting.** An agent saying "tests pass" isn't evidence. The gate runs the tests itself.
3. **No AI grades its own homework.** The family that wrote a change is never its only reviewer.
4. **Humans own decisions.** Spec approval, judgment calls and merging pause for a person.
5. **Everything is recorded.** Every stage keeps its prompt, raw output, result and timing.

## Quick start

Requires Python 3.12+, `git`, `gh`, and at least two of `claude`, `codex` and `agy`, signed in.

```bash
git clone https://github.com/et7admin/multiagent-os.git
cd multiagent-os
python -m venv .venv && . .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e packages/kit -e packages/factory

cd /path/to/your-repo
multiagent-kit install --target .                   # team agents, guard hook, team.toml
factory init --example issue-to-pr                  # factory.toml, workers, skills, scorers
# edit factory.toml: set [repository] github, test_cmd, and [implement] engine = "kit"
factory doctor                                      # checks tools, sign-ins, config
factory run --request "Fix the off-by-one in pagination" --dry-run
```

Then label an issue with your factory label and run `factory intake` and `factory run --issue N`. Add `--publish` when you want it to push a branch and open a draft PR. See the [factory README](packages/factory/README.md) and the [kit usage guide](packages/kit/docs/USAGE.md).

## Status

This is early, honest software.

- **The kit** keeps a per-component [status table](packages/kit/docs/STATUS.md). Each component is `Real` (verified by an independent reviewer), `Partial` or `Planned`. The kit was rebuilt from scratch after an audit found that its first version reported success on simulated output; [the audit summary](packages/kit/docs/remediation/AUDIT-SUMMARY.md) tells that story.
- **The factory** is v0.1. Its pipeline, gates, records and scoring are covered by tests that use fake agents. Real agent CLIs and GitHub have not yet been exercised end to end, so treat your first runs as trials, on a repository you don't mind.

Not built yet: Slack and Linear intake, webhooks and a daemon, cloud runners, automatic prompt self-improvement, and a dashboard.

## Credits

The factory's shape (foreman, workers, blueprint routes, human gates, scorers) and six of its skills are adapted from Warp's MIT-licensed [warp-factory-examples](https://github.com/warpdotdev/warp-factory-examples) and [common-skills](https://github.com/warpdotdev/common-skills). See [NOTICE](NOTICE). This project isn't affiliated with Warp.

## License

[MIT](LICENSE). Security reports: see [SECURITY.md](SECURITY.md).
