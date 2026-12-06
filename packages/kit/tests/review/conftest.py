from __future__ import annotations

import json
import pathlib

import pytest

from tests._support import (
    BUGGY_CODE,
    FAKE_AGY,
    FAKE_CODEX,
    PYTHON,
    TEST_CODE,
    git_run,
)


@pytest.fixture
def sample_repo(tmp_path: pathlib.Path) -> pathlib.Path:
    repo = tmp_path / "sample_repo"
    (repo / "textkit").mkdir(parents=True)
    (repo / "tests").mkdir()
    (repo / "textkit" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "textkit" / "slug.py").write_text(BUGGY_CODE, encoding="utf-8", newline="\n")
    (repo / "tests" / "test_slug.py").write_text(TEST_CODE, encoding="utf-8", newline="\n")

    git_run(repo, "init", "-q")
    git_run(repo, "config", "user.name", "Tester")
    git_run(repo, "config", "user.email", "tester@example.invalid")
    git_run(repo, "add", "-A")
    git_run(repo, "commit", "-qm", "initial commit")
    return repo


@pytest.fixture
def fake_env_builder(tmp_path: pathlib.Path):
    class FakeEnv:
        agy_log = tmp_path / "agy-log.jsonl"
        codex_log = tmp_path / "codex-log.jsonl"

        def make_env(
            self,
            agy_turns: list[dict],
            codex_rounds: list[dict] | None = None,
            agy_cmd: list[str] | None = None,
            codex_cmd: list[str] | None = None,
            logged_out: bool = False,
        ) -> dict[str, str]:
            scenario_path = tmp_path / "agy-scenario.json"
            scenario_path.write_text(json.dumps(agy_turns), encoding="utf-8")
            env = {
                "MULTIAGENT_KIT_AGY": json.dumps(agy_cmd or [PYTHON, FAKE_AGY.as_posix()]),
                "MULTIAGENT_KIT_CODEX": json.dumps(codex_cmd or [PYTHON, FAKE_CODEX.as_posix()]),
                "FAKE_AGY_SCENARIO": str(scenario_path),
                "FAKE_AGY_LOG": str(self.agy_log),
                "FAKE_CODEX_LOG": str(self.codex_log),
            }
            if codex_rounds is not None:
                codex_scenario_path = tmp_path / "codex-scenario.json"
                codex_scenario_path.write_text(json.dumps(codex_rounds), encoding="utf-8")
                env["FAKE_CODEX_SCENARIO"] = str(codex_scenario_path)
            if logged_out:
                env["FAKE_CODEX_LOGGED_OUT"] = "1"
            return env

        def get_agy_calls(self) -> list[dict]:
            if not self.agy_log.is_file():
                return []
            return [
                json.loads(line)
                for line in self.agy_log.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]

        def get_codex_calls(self) -> list[dict]:
            if not self.codex_log.is_file():
                return []
            return [
                json.loads(line)
                for line in self.codex_log.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]

    return FakeEnv()
