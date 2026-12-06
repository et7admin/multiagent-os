# MultiAgent Kit

An Antigravity team kit designed to orchestrate multi-agent workflows using native agent capabilities, official tool interfaces (`agy`, `codex`), and verification gates.

The repository is currently undergoing active remediation following the 2026-09-24 audit.

## Current State

The legacy Python runtime previously housed here was quarantined in `legacy/python_os/` during WS-02 because execution paths were non-functional or simulated. Under the Path A remediation plan, the following components are **claimed `Real`** by the executor (only the verifier confirms `Real` claims at checkpoints; see [docs/STATUS.md](docs/STATUS.md) for full verification status):

- **Kit rules** (`Real`): [kit/rules/AGENTS.md](kit/rules/AGENTS.md) (WS-05 evidence)
- **Skills** (`Real`): [kit/skills/](kit/skills/) (WS-05 evidence)
- **Permission profile** (`Real`, verified at Checkpoint D): [docs/PERMISSIONS.md](docs/PERMISSIONS.md) (WS-08 summary, WS-08 verdict)
- **Run harness and fixture CLI** (`Real`): [multiagent_kit/run.py](multiagent_kit/run.py), [multiagent_kit/fixtures.py](multiagent_kit/fixtures.py) (WS-08 summary)
- **Codex review** (`Real`): [multiagent_kit/review.py](multiagent_kit/review.py) (WS-07 evidence, WS-08 summary)
- **Docs checker** (`Real`): [multiagent_kit/docs_check.py](multiagent_kit/docs_check.py) (`multiagent-kit docs check`; WS-03 verdict)

**Still `Partial` or `Planned`:**

- **Guard hook** and **Team agents** remain `Partial`: exercised in headless `agy` sessions (WS-04 evidence, WS-08 summary), awaiting the owner's interactive Antigravity IDE smoke test (IDE-SMOKE.md).
- **CI** remains `Partial`: all 8 local CI checks and 23 single-point mutants pass on Windows ([ci-local.ps1](scripts/ci-local.ps1), [mutation_check.py](scripts/mutation_check.py), WS-10 report), awaiting the first remote GitHub Actions matrix run on [.github/workflows/ci.yml](../../.github/workflows/kit.yml).
- **Claude integration**, **Installer**, and **Doctor** (claimed `Real`; awaiting Checkpoint E confirmation): [multiagent_kit/claude.py](multiagent_kit/claude.py), [multiagent_kit/install.py](multiagent_kit/install.py), [multiagent_kit/doctor.py](multiagent_kit/doctor.py) (live Claude proofs)

For the authoritative implementation and verification table, see [docs/STATUS.md](docs/STATUS.md).

## Remediation Plan and Audit

- **Plain-English Overview**: [ABOUT.md](ABOUT.md)
- **Audit Summary**: [docs/remediation/AUDIT-SUMMARY.md](docs/remediation/AUDIT-SUMMARY.md)
- **Remediation Roadmap**: [docs/remediation/README.md](docs/remediation/README.md)
- **Component Status**: [docs/STATUS.md](docs/STATUS.md)

## Prerequisites

- Antigravity CLI (`agy >= 1.2.9`)
- OpenAI Codex CLI (`codex`, signed in via `codex login`)
- Python 3.12+ (with Python 3.11+ ahead of `WindowsApps` on `PATH` for hook execution)
- Git

## Installation

Install the CLI in a virtual environment, install the kit into a target repository, and check prerequisites with `doctor`:

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
$env:PATH = "$PWD\.venv\Scripts;$env:PATH"

multiagent-kit install --target C:\path\to\your-repo
multiagent-kit doctor --repo C:\path\to\your-repo
```

See [docs/INSTALL.md](docs/INSTALL.md) for full setup and first-run instructions, [docs/PERMISSIONS.md](docs/PERMISSIONS.md) for the D3 permission profile, [docs/USAGE.md](docs/USAGE.md) for IDE and CLI workflows, and [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md) for diagnosing failures.
