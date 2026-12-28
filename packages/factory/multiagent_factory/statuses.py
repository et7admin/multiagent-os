"""Named run statuses and their process exit codes (see docs/DESIGN.md)."""

from __future__ import annotations

from enum import StrEnum


class Status(StrEnum):
    """Every way a run can end or pause. Each final status has one exit code."""

    RUNNING = "running"
    HANDED_OFF = "handed_off"
    ENDED = "ended"
    WAITING_ON_HUMAN = "waiting_on_human"
    CONFIG_INVALID = "config_invalid"
    PREFLIGHT_FAILED = "preflight_failed"
    WORKER_FAILED = "worker_failed"
    WORKER_OUTPUT_INVALID = "worker_output_invalid"
    IMPLEMENT_FAILED = "implement_failed"
    PUBLISH_FAILED = "publish_failed"
    LOOP_LIMIT = "loop_limit"
    INTERNAL_ERROR = "internal_error"
    INTERRUPTED = "interrupted"
    DRY_RUN = "dry_run"


_EXIT_CODES: dict[Status, int] = {
    Status.HANDED_OFF: 0,
    Status.ENDED: 0,
    Status.DRY_RUN: 0,
    Status.WAITING_ON_HUMAN: 10,
    Status.CONFIG_INVALID: 20,
    Status.PREFLIGHT_FAILED: 30,
    Status.WORKER_FAILED: 40,
    Status.WORKER_OUTPUT_INVALID: 41,
    Status.IMPLEMENT_FAILED: 50,
    Status.PUBLISH_FAILED: 60,
    Status.LOOP_LIMIT: 70,
    Status.INTERNAL_ERROR: 99,
    Status.INTERRUPTED: 130,
}

#: Statuses that mean "nothing went wrong, the run is simply not finished or is done".
OK_STATUSES = frozenset({Status.HANDED_OFF, Status.ENDED, Status.DRY_RUN, Status.WAITING_ON_HUMAN})

#: Statuses where no agent work happened, so retrying after fixing the environment is safe.
SETUP_FAILURES = frozenset({Status.CONFIG_INVALID, Status.PREFLIGHT_FAILED})


def exit_code_for(status: Status) -> int:
    """Return the exit code for a final or paused status."""
    try:
        return _EXIT_CODES[status]
    except KeyError:
        raise ValueError(f"status {status.value!r} has no exit code (not a final status)") from None


class FactoryError(Exception):
    """An error that ends a run with a named status."""

    def __init__(self, status: Status, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


class ConfigError(FactoryError):
    """``factory.toml`` or a worker, skill or scorer file is invalid. Lists every problem."""

    def __init__(self, problems: list[str]) -> None:
        super().__init__(Status.CONFIG_INVALID, "; ".join(problems))
        self.problems = problems
