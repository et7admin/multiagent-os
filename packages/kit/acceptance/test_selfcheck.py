"""Self-checks for the acceptance infrastructure itself. These must pass today.

They prove the fixture repo and the fakes behave as the contract tests assume,
so a red contract test means missing product code, not a broken test harness.
"""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys

from conftest import (
    FAKE_AGY,
    FAKE_CODEX,
    FIXED,
    PAYLOADS,
    PYTHON,
    TEST_CMD,
    write_scenario,
)


def _run_tests(repo):
    return subprocess.run(shlex.split(TEST_CMD), cwd=repo, capture_output=True, text=True)


def test_fixture_repo_fails_then_passes_when_fixed(fixture_repo):
    assert _run_tests(fixture_repo).returncode != 0
    (fixture_repo / "textkit" / "slug.py").write_text(FIXED, encoding="utf-8")
    assert _run_tests(fixture_repo).returncode == 0


def test_fake_agy_follows_turns_and_logs(tmp_path):
    scenario = write_scenario(
        tmp_path / "s.json",
        [
            {
                "writes": {"a/b.txt": "hello"},
                "denied": [{"action": "command", "display_name": "RunCommand"}],
            },
            {"stdout_raw": "not json", "stderr": "boom", "exit_code": 3},
        ],
    )
    env = {
        **os.environ,
        "FAKE_AGY_SCENARIO": str(scenario),
        "FAKE_AGY_LOG": str(tmp_path / "log.jsonl"),
    }
    first = subprocess.run(
        [PYTHON, str(FAKE_AGY), "--input-format", "text"],
        input="goal one",
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
    )
    out = json.loads(first.stdout)
    assert first.returncode == 0 and out["status"] == "SUCCESS"
    assert out["denied_actions"][0]["action"] == "command"
    assert (tmp_path / "a" / "b.txt").read_text(encoding="utf-8") == "hello"
    second = subprocess.run(
        [PYTHON, str(FAKE_AGY)],
        input="goal two",
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
    )
    assert second.returncode == 3 and second.stdout == "not json" and "boom" in second.stderr
    version = subprocess.run(
        [PYTHON, str(FAKE_AGY), "--version"], env=env, capture_output=True, text=True
    )
    assert version.stdout.strip() == "1.2.9"
    log = [json.loads(x) for x in (tmp_path / "log.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [entry["stdin"] for entry in log] == ["goal one", "goal two"]


def test_fake_codex_writes_verdict_and_logs(tmp_path):
    scenario = write_scenario(
        tmp_path / "c.json", [{"verdict": {"approved": True, "summary": "ok", "findings": []}}]
    )
    env = {
        **os.environ,
        "FAKE_CODEX_SCENARIO": str(scenario),
        "FAKE_CODEX_LOG": str(tmp_path / "clog.jsonl"),
    }
    out_file = tmp_path / "verdict.json"
    done = subprocess.run(
        [PYTHON, str(FAKE_CODEX), "exec", "-", "-s", "read-only", "-o", str(out_file)],
        input="review this",
        env=env,
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0
    assert json.loads(out_file.read_text(encoding="utf-8"))["approved"] is True
    status = subprocess.run(
        [PYTHON, str(FAKE_CODEX), "login", "status"], env=env, capture_output=True, text=True
    )
    assert "Logged in using ChatGPT" in status.stdout
    log = json.loads((tmp_path / "clog.jsonl").read_text(encoding="utf-8").splitlines()[0])
    assert log["stdin"] == "review this"


def test_payload_fixtures_are_bound_captures():
    for tool in ("write_to_file", "replace_file_content", "view_file", "run_command"):
        payload = json.loads((PAYLOADS / f"pre_{tool}.json").read_text(encoding="utf-8"))
        assert payload["toolCall"]["name"] == tool
        assert payload["workspacePaths"], f"{tool} capture has no workspacePaths"


def test_python_path_has_no_spaces():
    # TEST_CMD is split with POSIX shlex; the interpreter path must survive that.
    assert " " not in PYTHON and sys.executable
