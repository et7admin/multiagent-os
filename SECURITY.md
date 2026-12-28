# Security

## Reporting a vulnerability

Please report security problems **privately** through GitHub's security advisories: open this repository's **Security** tab and choose **Report a vulnerability**. Do not open a public issue for a vulnerability.

Include what you found, how to reproduce it and what you think the impact is. We'll acknowledge the report, work on a fix with you, and credit you in the changelog if you'd like that.

## Before you run anything

MultiAgent OS starts AI coding agents (`claude`, `codex`, `agy`) and `gh` **as your user, with your sign-ins**. Read the package policies before pointing it at a repository you care about:

- [packages/kit/SECURITY.md](packages/kit/SECURITY.md): the guard hook, the permission profile and what the kit does and does not block.
- [packages/factory/SECURITY.md](packages/factory/SECURITY.md): untrusted issue text, opt-in remote writes, run records and scheduled runs.

The short version:

- Neither package is a security sandbox.
- Issue text is untrusted input. An issue by someone outside your repository waits for you before anything is built.
- Nothing is pushed unless you pass `--publish`.
- Nothing is ever merged by the software.
