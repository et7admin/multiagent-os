# MultiAgent Kit

Builds one change with an AI, behind checks that a small program runs: a separate worktree, protected test files, your own test command, retries, and a review by a different AI.

**State: experimental.** You do not need it for the [factory](../factory), which has its own engine. The two have not been used together with real agents.

| Part | State |
|---|---|
| Run harness, review, installer, setup check, rules, skills | Work, and were tried with real agents by the people who built them |
| Guard hook, team agents | Partly tried: not yet in the Antigravity editor |
| Automatic checks on GitHub | See the repository's Actions tab |

[docs/STATUS.md](docs/STATUS.md) has the details for each part. Some of the reports it names were kept in the private copy where the kit was built and are not in this repository, so you cannot check those claims here. The plans in [docs/remediation](docs/remediation/README.md) are history, not instructions.

## Prerequisites

- Antigravity CLI (`agy >= 1.2.9`)
- OpenAI Codex CLI (`codex`, signed in via `codex login`)
- Python 3.12+ (with Python 3.11+ ahead of `WindowsApps` on `PATH` for hook execution)
- Git

## Installation

Install the CLI in a virtual environment, install the kit into a target repository, and check prerequisites with `doctor`:

```powershell
git clone https://github.com/et7admin/multiagent-os.git
cd multiagent-os\packages\kit
python -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
$env:PATH = "$PWD\.venv\Scripts;$env:PATH"

multiagent-kit install --target C:\path\to\your-repo
multiagent-kit doctor --repo C:\path\to\your-repo
```

See [docs/INSTALL.md](docs/INSTALL.md) for full setup and first-run instructions, [docs/PERMISSIONS.md](docs/PERMISSIONS.md) for the D3 permission profile, [docs/USAGE.md](docs/USAGE.md) for IDE and CLI workflows, and [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md) for diagnosing failures.
