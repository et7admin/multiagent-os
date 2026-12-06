# Contributing to the MultiAgent Kit

Thank you for contributing. This repository is under active remediation and follows strict evidence-based engineering standards.

## Code of Conduct

All contributors are expected to uphold our [Code of Conduct](../../CODE_OF_CONDUCT.md).

## Development Setup

### Prerequisites
- Python 3.12+
- Git
- Virtual environment in `.venv`

```bash
# Clone this repository
git clone https://github.com/et7admin/multiagent-os.git
cd multiagent-os/packages/kit

# Create and activate virtual environment
python -m venv .venv
source .venv/bin/activate  # On Windows: .venv\Scripts\activate

# Install in editable mode with development dependencies
pip install -e ".[dev]"
```

## Engineering Standards

All contributions must adhere to the working agreement outlined in [AGENTS.md](AGENTS.md):

1. **Failures Look Like Failures**:
   Never convert errors, missing dependencies, timeouts, or permission denials into success. Non-test code must not fall back to mocks, stubs, or simulated behavior.

2. **Fakes Live Only in Tests**:
   Mocks, stubs, and test doubles live strictly in `tests/` or `acceptance/`. Product code must never detect test modes.

3. **Never Move the Goalposts**:
   Never skip failing tests (`@pytest.mark.skip`, `@pytest.mark.xfail`, `pytest.skip`), suppress linter rules, or loosen assertions.

4. **Evidence, Not Assertions**:
   Every PR must include raw terminal command output and exit codes demonstrating that all checks were run.

5. **No Unevidenced Claims**:
   Do not use unevidenced marketing words in code or docs (e.g. `production-ready`, `enterprise-grade`, `bulletproof`, `tamper-proof`, `zero-bloat`, `seamless`). Describe state accurately using: Real, Partial, Mocked in tests only, Not wired, Planned, Legacy.

## Local Verification Commands

Before submitting a pull request, run all verification checks:

```powershell
.venv\Scripts\python -m pytest -q
.venv\Scripts\ruff check .
.venv\Scripts\multiagent-kit docs check
```

## Pull Request Requirements

Every pull request must:
1. Include an evidence section containing the exact commands and raw outputs (with exit codes) for the verification suite.
2. Include a component state table declaring the state (Real, Partial, Mocked in tests only, Not wired, Planned, Legacy) of every component touched.
3. During remediation, commit messages start with `WS-NN: ` (see [docs/remediation/00-EXECUTOR-RULES.md](docs/remediation/00-EXECUTOR-RULES.md), R8).
