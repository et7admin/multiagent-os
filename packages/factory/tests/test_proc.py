from __future__ import annotations

import sys
import textwrap
import time
from pathlib import Path

import pytest

from multiagent_factory.proc import ProcessStartError, run_process, split_command

PY = sys._base_executable  # the base interpreter starts faster than a venv launcher
QUICK = ["-I", "-S"]


def test_run_process_captures_output_and_stdin() -> None:
    result = run_process(
        [
            PY,
            "-c",
            "import sys; data = sys.stdin.read(); print(data.upper()); sys.stderr.write('err')",
        ],
        input_text="hello",
    )
    assert result.exit_code == 0
    assert result.stdout.strip() == "HELLO"
    assert result.stderr == "err"
    assert not result.timed_out
    assert result.duration >= 0


def test_run_process_reports_exit_code_and_cwd(tmp_path: Path) -> None:
    result = run_process(
        [PY, *QUICK, "-c", "import os, sys; print(os.getcwd()); sys.exit(3)"], cwd=tmp_path
    )
    assert result.exit_code == 3
    assert Path(result.stdout.strip()).resolve() == tmp_path.resolve()


def test_missing_executable_raises_a_named_error() -> None:
    with pytest.raises(ProcessStartError):
        run_process(["definitely-not-a-real-binary-xyz"])
    with pytest.raises(ProcessStartError):
        run_process([])


def test_no_shell_interpretation_of_metacharacters() -> None:
    result = run_process(
        [PY, *QUICK, "-c", "import sys; print(sys.argv[1])", "a && echo injected | cat"]
    )
    assert result.stdout.strip() == "a && echo injected | cat"


def test_timeout_kills_the_whole_process_tree(tmp_path: Path) -> None:
    beat = tmp_path / "heartbeat.txt"
    child = textwrap.dedent(
        f"""
        import pathlib, time
        p = pathlib.Path({str(beat)!r})
        while True:
            p.write_text(str(time.time()))
            time.sleep(0.1)
        """
    )
    parent = textwrap.dedent(
        f"""
        import subprocess, sys, time
        subprocess.Popen([sys.executable, "-I", "-S", "-c", {child!r}])
        time.sleep(60)
        """
    )
    started = time.monotonic()
    result = run_process([PY, *QUICK, "-c", parent], timeout=0.8)
    assert result.timed_out and time.monotonic() - started < 15
    assert beat.exists(), "the grandchild never started"
    time.sleep(0.25)
    first = beat.stat().st_mtime_ns
    time.sleep(0.4)
    assert beat.stat().st_mtime_ns == first, "the grandchild is still running after the kill"


def test_split_command_without_shell() -> None:
    assert split_command("python -m pytest -q") == ["python", "-m", "pytest", "-q"]
    parts = split_command('tool --opt "two words"')
    assert parts == ["tool", "--opt", "two words"]
    assert split_command("") == []


def test_a_timeout_keeps_what_the_program_said() -> None:
    code = "import sys, time; print('halfway', flush=True); time.sleep(30)"
    result = run_process([PY, *QUICK, "-c", code], timeout=1)
    assert result.timed_out and result.stdout == "halfway\n"
