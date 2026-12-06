# Contributing

Thanks for helping. This repository holds two Python packages that are released together:

| Package | Folder | What it does |
|---|---|---|
| `multiagent-kit` | [packages/kit](packages/kit) | The engine. It turns one goal into one tested, independently reviewed branch. |
| `multiagent-factory` | [packages/factory](packages/factory) | The orchestration. It turns GitHub issues into triage, specs, engine runs and draft pull requests. |

Each package has its own `CONTRIBUTING.md` with setup and test commands:
- [packages/kit/CONTRIBUTING.md](packages/kit/CONTRIBUTING.md)
- [packages/factory/CONTRIBUTING.md](packages/factory/CONTRIBUTING.md)

Work inside one package at a time, and run that package's checks before you open a pull request. CI runs both packages on every pull request:
- `.github/workflows/kit.yml`
- `.github/workflows/factory.yml`

Two rules apply everywhere:

1. **Failures must look like failures.** Never add a fallback that turns a missing tool, a timeout or a failed test into success.
2. **Verify by running.** A claim that something works needs a test or a recorded run that shows it.

By contributing you agree to follow the [Code of Conduct](CODE_OF_CONDUCT.md). Contributions are licensed under the [MIT License](LICENSE).
