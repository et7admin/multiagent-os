"""Shell-free subprocess execution with process-tree kill on timeout."""

from __future__ import annotations

import contextlib
import os
import shlex
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Protocol

from multiagent_factory.winjob import Job

WAIT_STEP = 0.5
READER_GRACE = 10.0  # seconds to wait for the last output after a process ends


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


def kill_tree(proc: subprocess.Popen[bytes]) -> None:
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


class _Collector:
    """Reads one output stream in the background, so nothing is lost when a process is killed."""

    def __init__(self, stream: IO[bytes] | None) -> None:
        self._parts: list[bytes] = []
        self._stream = stream
        self._thread = threading.Thread(target=self._read, daemon=True)
        self._thread.start()

    def _read(self) -> None:
        if self._stream is None:
            return
        with contextlib.suppress(OSError, ValueError):
            while chunk := os.read(self._stream.fileno(), 65536):
                self._parts.append(chunk)
            self._stream.close()

    def text(self) -> str:
        self._thread.join(READER_GRACE)
        raw = b"".join(list(self._parts)).decode("utf-8", "replace")
        return raw.replace("\r\n", "\n").replace("\r", "\n")


def _feed(stream: IO[bytes] | None, text: str) -> None:
    """Write the prompt in the background. A program may exit before reading all of it."""
    if stream is None:
        return
    with contextlib.suppress(OSError, ValueError):
        stream.write(text.encode("utf-8", "replace"))
    with contextlib.suppress(OSError, ValueError):
        stream.close()


def _wait(proc: subprocess.Popen[bytes], deadline: float | None) -> None:
    """Wait in short steps: on Windows, Ctrl+C is only noticed between them."""
    while True:
        left = None if deadline is None else deadline - time.monotonic()
        step = WAIT_STEP if left is None else max(0.0, min(WAIT_STEP, left))
        try:
            proc.wait(timeout=step)
            return
        except subprocess.TimeoutExpired:
            if left is not None and left <= WAIT_STEP:
                raise


def run_process(
    argv: Sequence[str],
    *,
    cwd: Path | None = None,
    input_text: str | None = None,
    timeout: float | None = None,
    env: Mapping[str, str] | None = None,
) -> ProcResult:
    """Run ``argv`` with no shell. On timeout the whole process tree is killed.

    Programs that the command started and left running are ended after it, so a server that a test
    forgot cannot hold files open or keep spending.
    """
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
            shell=False,
            creationflags=creationflags,
            start_new_session=sys.platform != "win32",
        )
    except OSError as exc:
        raise ProcessStartError(f"cannot start {argv[0]!r}: {exc}") from exc
    job = Job(proc)
    timed_out = False
    # Threads collect output as it arrives, so a killed process still leaves what it said. A
    # program that outlives the kill can hold the pipes open: never wait for them without a limit.
    out, err = _Collector(proc.stdout), _Collector(proc.stderr)
    if input_text is not None:
        threading.Thread(target=_feed, args=(proc.stdin, input_text), daemon=True).start()
    try:
        _wait(proc, None if timeout is None else started + timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        kill_tree(proc)
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(timeout=READER_GRACE)
    except BaseException:
        kill_tree(proc)
        job.close()
        raise
    stdout, stderr = out.text(), err.text()
    job.close()
    if sys.platform != "win32":
        with contextlib.suppress(OSError):
            os.killpg(proc.pid, signal.SIGKILL)
    return ProcResult(
        exit_code=proc.returncode if proc.returncode is not None else -1,
        stdout=stdout,
        stderr=stderr,
        duration=time.monotonic() - started,
        timed_out=timed_out,
    )
