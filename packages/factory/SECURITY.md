# Security

## Reporting a vulnerability

Please report security problems **privately** through GitHub's security advisories: open the repository's **Security** tab and choose **Report a vulnerability**. Do not open a public issue for a vulnerability.

Include what you found, how to reproduce it, and what you think the impact is. We will acknowledge the report, work with you on a fix, and credit you in the changelog if you want that.

## What you should know before running the factory

- **It runs agent CLIs with your credentials.** `claude`, `codex`, `agy` and `gh` run as your user, with whatever sign-in and permissions you have given them. The factory adds no extra isolation of its own.
- **The builtin engine is not a security sandbox.** It works inside a git worktree and checks the change before and after the tests, but those checks catch mistakes and shortcuts; they are not containment. An agent run by the builtin engine can do anything your account can do. Use a throwaway machine, container or VM account for repositories or issues you do not fully trust.
- **The tests run code that an AI wrote, as you.** That happens before you have read it. Tests get no GitHub sign-in and no environment variables whose name or value looks like a secret, but they can still read files that you can read and use the network.
- **Issue text is untrusted input.** An issue by someone who is not an owner, member or collaborator of the repository waits before anything is built, until a person answers `build` or approves its description. Read the issue first: that answer lets an agent work on a stranger's text. Comments by people outside the repository are left out and counted. Prompts mark all of this text as data, which lowers prompt-injection risk but does not remove it. The read-only stages before the pause do read a stranger's issue.
- **Text is cleaned before it is posted, by pattern.** Known key formats, values from the repository's `.env` files and from environment variables with secret-looking names, and your home folder are removed. A secret in another form can get through. Read the draft that the run prints before you publish.
- **Remote writes are opt-in.** Pushes and PR creation need `--publish` (or `defaults.publish = true`); issue comments need `--post`. The code never merges, never force-pushes, and refuses to publish the base branch.
- **Read-only stages are enforced by the agent CLI, not by this project.** `claude` runs with `--tools "Read,Glob,Grep"` and `codex` with `--sandbox read-only`. `agy` has no verified read-only switch, so treat `agy` workers as able to write.
- **Records may contain secrets.** `.factory/runs/` stores prompts and raw agent output, including any secret an agent read or echoed. The folder is git-ignored by `factory init`; keep it out of commits and backups you share.
- **Scheduled runs cost money and have write access.** If you run the factory from CI, read the comments in `examples/github-action/factory-intake.yml.example` about secrets, token scope and spend limits first.

## Supported versions

Only the latest released version receives security fixes.
