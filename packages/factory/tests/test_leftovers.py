"""Programs, folders and messages that a stopped or careless run leaves behind."""

from __future__ import annotations

import io
import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

from multiagent_factory import cli, engine, proc, testrun
from multiagent_factory.config import load_config
from multiagent_factory.engine import BuiltinEngine, Git, GitError, PreviousWork, failure_reason
from multiagent_factory.proc import ProcResult, run_process
from multiagent_factory.testrun import fresh_copy
from tests.fakes import FakeHarness
from tests.helpers import git, write_factory
from tests.test_engine_builtin import make_request, writer

BEAT = (
    "import pathlib, sys, time\n"
    "while True:\n    pathlib.Path(sys.argv[1]).write_text(str(time.time())); time.sleep(0.1)\n"
)


def still_beating(file: Path) -> bool:
    first = file.read_text()
    time.sleep(0.8)
    return file.read_text() != first


def wait_for(file: Path) -> None:
    for _ in range(100):
        if file.exists() and file.read_text():
            return
        time.sleep(0.1)
    raise AssertionError("the helper never started")


def test_ctrl_c_ends_the_running_program(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    beat = tmp_path / "beat"

    def pressed(running: object, deadline: object) -> None:
        wait_for(beat)
        raise KeyboardInterrupt

    monkeypatch.setattr(proc, "_wait", pressed)
    with pytest.raises(KeyboardInterrupt):
        run_process([sys.executable, "-c", BEAT, str(beat)])
    assert not still_beating(beat)


def test_a_helper_left_by_a_command_is_ended(tmp_path: Path) -> None:
    beat = tmp_path / "beat"
    parent = (
        "import subprocess, sys, time, os\n"
        "n = subprocess.DEVNULL\n"
        "subprocess.Popen([sys.executable, '-c', sys.argv[1], sys.argv[2]], stdout=n, stderr=n)\n"
        "while not os.path.exists(sys.argv[2]): time.sleep(0.05)\n"
    )
    assert run_process([sys.executable, "-c", parent, BEAT, str(beat)]).exit_code == 0
    wait_for(beat)
    assert not still_beating(beat)


@pytest.mark.skipif(sys.platform != "win32", reason="job objects are a Windows feature")
def test_the_agent_ends_when_the_factory_is_killed(tmp_path: Path) -> None:
    beat = tmp_path / "beat"
    code = (
        "import sys; from multiagent_factory.proc import run_process\n"
        "run_process([sys.executable, '-c', sys.argv[1], sys.argv[2]])\n"
    )
    factory = subprocess.Popen([sys._base_executable, "-c", code, BEAT, str(beat)])
    wait_for(beat)
    factory.kill()
    factory.wait()
    time.sleep(0.3)
    assert not still_beating(beat)


def test_a_held_copy_does_not_stop_the_next_one(
    fresh_repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "fresh"
    folder.mkdir()
    (folder / "held.log").write_text("x")
    monkeypatch.setattr(testrun.shutil, "rmtree", lambda *a, **k: None)
    monkeypatch.setattr(testrun.time, "sleep", lambda s: None)
    with fresh_copy(Git(), fresh_repo, "main", folder) as copy:
        assert copy.name == "fresh-2" and (copy / ".git").exists()


def test_a_copy_that_git_cannot_remove_is_removed_anyway(fresh_repo: Path, tmp_path: Path) -> None:
    folder = tmp_path / "fresh"
    folder.mkdir()
    (folder / "old.log").write_text("x")
    with fresh_copy(Git(), fresh_repo, "main", folder) as copy:
        assert copy == folder and not (copy / "old.log").exists()
    assert not folder.exists()


def test_tests_that_run_out_of_time_never_pass(
    fresh_repo: Path, factory_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    slow = f'"{sys.executable}" -c "import time; time.sleep(30)"'
    path = write_factory(factory_dir, fresh_repo, test_cmd=slow)
    text = path.read_text(encoding="utf-8").replace(
        "protected = ", "test_timeout = 1\nprotected = "
    )
    path.write_text(text, encoding="utf-8")
    gate = engine.TestGate(Git(), run_process, lambda name: name)
    record = gate.tests(fresh_repo, load_config(path), "gate tests", tmp_path / "log.txt")
    assert record.exit_code == -1
    assert "timed out after 1s" in (tmp_path / "log.txt").read_text(encoding="utf-8")


def test_a_broken_worktree_never_becomes_the_users_checkout(
    fresh_repo: Path, factory_dir: Path
) -> None:
    config = load_config(write_factory(factory_dir, fresh_repo))
    inside = fresh_repo / ".factory-runs"
    first = BuiltinEngine(Git()).implement(
        make_request(config, FakeHarness("claude", [writer({"feature.txt": "ok"})]), inside)
    )
    broken = Path(first.worktree)
    (broken / ".git").unlink()
    (fresh_repo / "app.py").write_text("my unfinished work\n")
    before = git(fresh_repo, "rev-parse", "main")
    with pytest.raises(GitError):
        BuiltinEngine(Git())._commit(broken, "m", first.branch, first.base_commit)
    second = BuiltinEngine(Git()).implement(
        make_request(
            config,
            FakeHarness("claude", [writer({"more.txt": "x"})]),
            inside,
            previous=PreviousWork(first.branch, first.worktree, first.base_commit),
            seq=4,
        )
    )
    assert second.success and (Path(second.worktree) / ".git").is_file()
    assert git(fresh_repo, "rev-parse", "main") == before
    assert git(fresh_repo, "diff", "--cached", "--name-only") == ""


def test_the_reason_comes_from_the_agents_own_error() -> None:
    said = {"is_error": True, "result": "usage limit reached", "usage": {"x": "y" * 400}}
    assert failure_reason(ProcResult(1, json.dumps(said), "", 0.1)) == "usage limit reached"
    nested = json.dumps({"type": "error", "error": {"message": "not allowed"}})
    assert failure_reason(ProcResult(1, nested, "noise", 0.1)) == "not allowed"
    assert failure_reason(ProcResult(1, "", "plain words", 0.1)) == "plain words"


def test_any_text_can_be_written_to_a_file(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PYTHONIOENCODING", raising=False)
    raw = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(raw, encoding="cp1252"))
    cli._write_any_text()
    print("a \u2192 \u0436", flush=True)
    assert raw.getvalue().decode("utf-8").strip() == "a \u2192 \u0436"
