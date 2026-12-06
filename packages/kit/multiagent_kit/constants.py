from __future__ import annotations

from typing import Final


class RunStatus:
    PASSED: Final[str] = "passed"
    PASSED_UNREVIEWED: Final[str] = "passed_unreviewed"
    FAILED_GATE: Final[str] = "failed_gate"
    INTEGRITY_VIOLATION: Final[str] = "integrity_violation"
    EMPTY_DIFF: Final[str] = "empty_diff"
    PERMISSION_DENIED: Final[str] = "permission_denied"
    TIMEOUT: Final[str] = "timeout"
    AGENT_ERROR: Final[str] = "agent_error"
    PROTOCOL_ERROR: Final[str] = "protocol_error"
    NEEDS_HUMAN_REVIEW: Final[str] = "needs_human_review"
    REVIEW_ERROR: Final[str] = "review_error"
    PREFLIGHT_FAILED: Final[str] = "preflight_failed"
    INTERNAL_ERROR: Final[str] = "internal_error"


STATUS_EXIT_CODES: Final[dict[str, int]] = {
    RunStatus.PASSED: 0,
    RunStatus.PASSED_UNREVIEWED: 0,
    RunStatus.FAILED_GATE: 10,
    RunStatus.INTEGRITY_VIOLATION: 11,
    RunStatus.EMPTY_DIFF: 12,
    RunStatus.PERMISSION_DENIED: 20,
    RunStatus.TIMEOUT: 21,
    RunStatus.AGENT_ERROR: 22,
    RunStatus.PROTOCOL_ERROR: 23,
    RunStatus.NEEDS_HUMAN_REVIEW: 30,
    RunStatus.REVIEW_ERROR: 31,
    RunStatus.PREFLIGHT_FAILED: 40,
    RunStatus.INTERNAL_ERROR: 50,
}

DEFAULT_PROTECTED: Final[list[str]] = [
    ".agents/**",
    "tests/**",
    "**/test_*.py",
    "**/*_test.py",
    "**/conftest.py",
    ".github/**",
    "pytest.ini",
    "tox.ini",
    "setup.cfg",
    "ruff.toml",
    ".ruff.toml",
    "mypy.ini",
]

DEFAULT_FORBIDDEN_ADDED: Final[list[str]] = [
    "pytest.mark.skip",
    "pytest.mark.xfail",
    "pytest.skip(",
    "unittest.skip",
    "collect_ignore",
    "# noqa",
    "# type: ignore",
]

DEFAULT_MAX_ATTEMPTS: Final[int] = 3
MAX_ATTEMPTS_LIMIT: Final[int] = 10
DEFAULT_TIMEOUT: Final[float] = 1800.0
DEFAULT_GATE_TIMEOUT: Final[float] = 600.0
DEFAULT_RETRY_BACKOFF: Final[float] = 5.0
DEFAULT_AGENT: Final[str] = "conductor"
DEFAULT_ENGINE: Final[str] = "agy"
DEFAULT_REVIEWER: Final[str] = "codex"
VALID_ENGINES: Final[tuple[str, ...]] = ("agy", "claude")
VALID_REVIEWERS: Final[tuple[str, ...]] = ("codex", "claude", "both")

RECORD_SCHEMA: Final[str] = "multiagent-kit/run-record@1"
MIN_AGY_VERSION: Final[tuple[int, int, int]] = (1, 2, 9)
MIN_CLAUDE_VERSION: Final[tuple[int, int, int]] = (2, 0, 0)
