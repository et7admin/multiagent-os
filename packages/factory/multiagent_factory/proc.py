"""Shell-free subprocess execution with process-tree kill on timeout."""

from __future__ import annotations

import contextlib
import os
import shlex
import signal
import subprocess
import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


class ProcessStartError(OSError):
    """The executable could not be started (missing, not executable, bad cwd)."""


@dataclass(frozen=True)
class ProcResult:
    """Outcome of one subprocess run."""

    exit_code: int
    stdout: str
    stderr: str
    duration: float
    timed_out: bool = False


class ProcRunner(Protocol):
    """Anything that can run an argv list. Production uses :func:`run_process`."""

    def __call__(
        self,
        argv: Sequence[str],
        *,
        cwd: Path | None = None,
        input_text: str | None = None,
        timeout: float | None = None,
        env: Mapping[str, str] | None = None,
    ) -> ProcResult: ...


def split_command(command: str) -> list[str]:
    """Split a command string into argv without a shell, keeping Windows backslashes."""
    if sys.platform == "win32":
        parts = shlex.split(command, posix=False)
        return [p[1:-1] if len(p) >= 2 and p[0] == p[-1] and p[0] in "\"'" else p for p in parts]
    else:
        return shlex.split(command)


def kill_tree(proc: subprocess.Popen[str]) -> None:
    """Kill a process and all of its descendants."""
    if proc.poll() is not None:
        return
    if sys.platform == "win32":
        with contextlib.suppress(OSError):
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                capture_output=True,
                check=False,
                timeout=30,
            )
    else:
        with contextlib.suppress(ProcessLookupError, PermissionError, OSError):
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    with contextlib.suppress(OSError):
        proc.kill()


def run_process(
    argv: Sequence[str],
    *,
    cwd: Path | None = None,
    input_text: str | None = None,
    timeout: float | None = None,
    env: Mapping[str, str] | None = None,
) -> ProcResult:
    """Run ``argv`` with no shell. On timeout the whole process tree is killed."""
    if not argv:
        raise ProcessStartError("empty command")
    creationflags = 0
    if sys.platform == "win32":
        creationflags = subprocess.CREATE_NEW_PROCESS_GROUP
    started = time.monotonic()
    try:
        proc = subprocess.Popen(
            list(argv),
            cwd=str(cwd) if cwd is not None else None,
            env=dict(env) if env is not None else None,
            stdin=subprocess.PIPE if input_text is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            shell=False,
            creationflags=creationflags,
            start_new_session=sys.platform != "win32",
        )
    except OSError as exc:
        raise ProcessStartError(f"cannot start {argv[0]!r}: {exc}") from exc
    timed_out = False
    try:
        stdout, stderr = proc.communicate(input=input_text, timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        kill_tree(proc)
        try:
            stdout, stderr = proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            stdout, stderr = "", "process output was lost after the timeout kill"
    except BaseException:
        kill_tree(proc)
        raise
    return ProcResult(
        exit_code=proc.returncode if proc.returncode is not None else -1,
        stdout=stdout or "",
        stderr=stderr or "",
        duration=time.monotonic() - started,
        timed_out=timed_out,
    )
