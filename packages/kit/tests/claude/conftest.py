from __future__ import annotations

import json
import pathlib
from typing import Any

import pytest

from tests._support import (
    BUGGY_CODE,
    FAKE_AGY,
    FAKE_CLAUDE,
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
def claude_env_builder(tmp_path: pathlib.Path):
    class ClaudeFakeEnv:
        agy_log = tmp_path / "agy-log.jsonl"
        codex_log = tmp_path / "codex-log.jsonl"
        claude_log = tmp_path / "claude-log.jsonl"

        def make_env(
            self,
            *,
            agy_turns: list[dict[str, Any]] | None = None,
            codex_rounds: list[dict[str, Any]] | None = None,
            claude_turns: list[dict[str, Any]] | None = None,
            agy_cmd: list[str] | None = None,
            codex_cmd: list[str] | None = None,
            claude_cmd: list[str] | None = None,
            claude_logged_out: bool = False,
            codex_logged_out: bool = False,
        ) -> dict[str, str]:
            env = {
                "MULTIAGENT_KIT_AGY": json.dumps(agy_cmd or [PYTHON, FAKE_AGY.as_posix()]),
                "MULTIAGENT_KIT_CODEX": json.dumps(codex_cmd or [PYTHON, FAKE_CODEX.as_posix()]),
                "MULTIAGENT_KIT_CLAUDE": json.dumps(claude_cmd or [PYTHON, FAKE_CLAUDE.as_posix()]),
                "FAKE_AGY_LOG": str(self.agy_log),
                "FAKE_CODEX_LOG": str(self.codex_log),
                "FAKE_CLAUDE_LOG": str(self.claude_log),
            }
            if agy_turns is not None:
                agy_path = tmp_path / "agy-scenario.json"
                agy_path.write_text(json.dumps(agy_turns), encoding="utf-8")
                env["FAKE_AGY_SCENARIO"] = str(agy_path)
            if codex_rounds is not None:
                codex_path = tmp_path / "codex-scenario.json"
                codex_path.write_text(json.dumps(codex_rounds), encoding="utf-8")
                env["FAKE_CODEX_SCENARIO"] = str(codex_path)
            if claude_turns is not None:
                claude_path = tmp_path / "claude-scenario.json"
                claude_path.write_text(json.dumps(claude_turns), encoding="utf-8")
                env["FAKE_CLAUDE_SCENARIO"] = str(claude_path)
            if claude_logged_out:
                env["FAKE_CLAUDE_LOGGED_OUT"] = "1"
            if codex_logged_out:
                env["FAKE_CODEX_LOGGED_OUT"] = "1"
            return env

        def _read_jsonl(self, path: pathlib.Path) -> list[dict[str, Any]]:
            if not path.is_file():
                return []
            return [
                json.loads(line)
                for line in path.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]

        def get_agy_calls(self) -> list[dict[str, Any]]:
            return self._read_jsonl(self.agy_log)

        def get_codex_calls(self) -> list[dict[str, Any]]:
            return self._read_jsonl(self.codex_log)

        def get_claude_calls(self) -> list[dict[str, Any]]:
            return self._read_jsonl(self.claude_log)

    return ClaudeFakeEnv()
