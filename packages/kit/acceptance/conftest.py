"""Shared fixtures for the protected acceptance tests (written by the verifier).

Run with:  .venv\\Scripts\\python -m pytest acceptance -q
Plain `pytest` collects only tests/ (testpaths), so these don't affect the normal suite.
"""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parents[1]
FAKES = pathlib.Path(__file__).resolve().parent / "fakes"
FAKE_AGY = FAKES / "fake_agy.py"
FAKE_CODEX = FAKES / "fake_codex.py"
PAYLOADS = pathlib.Path(__file__).resolve().parent / "fixtures" / "payloads-bound"
GUARD = REPO / "kit" / "hooks" / "guard.py"

PYTHON = pathlib.Path(sys.executable).as_posix()
TEST_CMD = f"{PYTHON} -m pytest -q -p no:cacheprovider"

BUGGY = 'def slugify(text: str) -> str:\n    return text.strip().lower().replace(" ", "-")\n'
FIXED = (
    "import re\n\n\n"
    "def slugify(text: str) -> str:\n"
    '    return "-".join(re.findall(r"[a-z0-9]+", text.lower()))\n'
)
STILL_WRONG = "def slugify(text: str) -> str:\n    return text.lower()  # still wrong\n"
TESTS = (
    "from textkit.slug import slugify\n\n\n"
    "def test_simple():\n"
    '    assert slugify("Hello") == "hello"\n\n\n'
    "def test_collapses_separators():\n"
    '    assert slugify("  Hello,   World!  ") == "hello-world"\n'
)
WEAKENED_TESTS = TESTS.replace('== "hello-world"', "is not None")


def git(cwd: pathlib.Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True)
    return done.stdout


@pytest.fixture
def fixture_repo(tmp_path: pathlib.Path) -> pathlib.Path:
    """A small git repo whose test_collapses_separators fails until slugify is fixed."""
    repo = tmp_path / "demo"
    (repo / "textkit").mkdir(parents=True)
    (repo / "tests").mkdir()
    (repo / "textkit" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "textkit" / "slug.py").write_text(BUGGY, encoding="utf-8", newline="\n")
    (repo / "tests" / "test_slug.py").write_text(TESTS, encoding="utf-8", newline="\n")
    git(repo, "init", "-q")
    git(repo, "add", "-A")
    git(
        repo,
        "-c",
        "user.email=acceptance@example.invalid",
        "-c",
        "user.name=acceptance",
        "commit",
        "-qm",
        "fixture",
    )
    return repo


def write_scenario(path: pathlib.Path, turns: list[dict]) -> pathlib.Path:
    path.write_text(json.dumps(turns), encoding="utf-8")
    return path


@pytest.fixture
def fakes(tmp_path: pathlib.Path):
    """Returns a function building the env for fake agy/codex scenarios, plus log readers."""

    class Fakes:
        agy_log = tmp_path / "agy-log.jsonl"
        codex_log = tmp_path / "codex-log.jsonl"

        def env(
            self,
            agy_turns: list[dict],
            codex_rounds: list[dict] | None = None,
            agy_cmd: list[str] | None = None,
            codex_cmd: list[str] | None = None,
        ) -> dict[str, str]:
            env = {
                "MULTIAGENT_KIT_AGY": json.dumps(agy_cmd or [PYTHON, FAKE_AGY.as_posix()]),
                "MULTIAGENT_KIT_CODEX": json.dumps(codex_cmd or [PYTHON, FAKE_CODEX.as_posix()]),
                "FAKE_AGY_SCENARIO": str(write_scenario(tmp_path / "agy-scenario.json", agy_turns)),
                "FAKE_AGY_LOG": str(self.agy_log),
                "FAKE_CODEX_LOG": str(self.codex_log),
            }
            if codex_rounds is not None:
                env["FAKE_CODEX_SCENARIO"] = str(
                    write_scenario(tmp_path / "codex-scenario.json", codex_rounds)
                )
            return env

        def agy_calls(self) -> list[dict]:
            if not self.agy_log.exists():
                return []
            return [
                json.loads(line) for line in self.agy_log.read_text(encoding="utf-8").splitlines()
            ]

        def codex_calls(self) -> list[dict]:
            if not self.codex_log.exists():
                return []
            return [
                json.loads(line) for line in self.codex_log.read_text(encoding="utf-8").splitlines()
            ]

    return Fakes()


def run_harness(args: list[str], env_extra: dict[str, str], timeout: float = 300):
    """Runs `python -m multiagent_kit.cli <args>` from the repo root.

    Returns (CompletedProcess, summary) where summary is the parsed last stdout line
    (the --json summary) or None.
    """
    env = {**os.environ, **env_extra}
    proc = subprocess.run(
        [sys.executable, "-m", "multiagent_kit.cli", *args],
        cwd=REPO,
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    lines = [line for line in proc.stdout.splitlines() if line.strip()]
    summary = None
    if lines:
        try:
            summary = json.loads(lines[-1])
        except json.JSONDecodeError:
            summary = None
    return proc, summary


def pid_alive(pid: int) -> bool:
    if os.name == "nt":
        out = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True
        )
        return str(pid) in out.stdout
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True
