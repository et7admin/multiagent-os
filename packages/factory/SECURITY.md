# Security

## Reporting a vulnerability

Please report security problems **privately** through GitHub's security advisories: open the repository's **Security** tab and choose **Report a vulnerability**. Do not open a public issue for a vulnerability.

Include what you found, how to reproduce it, and what you think the impact is. We will acknowledge the report, work with you on a fix, and credit you in the changelog if you want that.

## What you should know before running the factory

- **It runs agent CLIs with your credentials.** `claude`, `codex`, `agy` and `gh` run as your user, with whatever sign-in and permissions you have given them. The factory adds no extra isolation of its own.
- **The builtin engine is not a security sandbox.** It works inside a git worktree and rejects attempts that edit protected files or add skip markers, but those are integrity checks on the diff, not containment. An agent run by the builtin engine can do anything your account can do. Use a throwaway machine, container or VM account for repositories or issues you do not fully trust.
- **Issue text is untrusted input.** Anyone who can file an issue with your factory label can steer an agent. Prompts fence issue text, comments and diffs as data, which lowers prompt-injection risk but does not remove it. Restrict who can add the label, and keep human gates on.
- **Remote writes are opt-in.** Pushes and PR creation need `--publish` (or `defaults.publish = true`); issue comments need `--post`. The code never merges, never force-pushes, and refuses to publish the base branch.
- **Read-only stages are enforced by the agent CLI, not by this project.** `claude` runs with `--tools "Read,Glob,Grep"` and `codex` with `--sandbox read-only`. `agy` has no verified read-only switch, so treat `agy` workers as able to write.
- **Records may contain secrets.** `.factory/runs/` stores prompts and raw agent output, including any secret an agent read or echoed. The folder is git-ignored by `factory init`; keep it out of commits and backups you share.
- **Scheduled runs cost money and have write access.** If you run the factory from CI, read the comments in `examples/github-action/factory-intake.yml.example` about secrets, token scope and spend limits first.

## Supported versions

Only the latest released version receives security fixes.
