"""Stopping at any moment must leave something that can go on, and must really stop."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from multiagent_factory import cli
from multiagent_factory.engine import EngineRequest, Git, _git_folder, ready_worktree
from multiagent_factory.records import RunState
from multiagent_factory.runner import RunOptions, WorkRequest, _can_retry, next_steps
from multiagent_factory.statuses import Status
from multiagent_factory.testrun import fresh_copy
from tests.fakes import FakeEngine, FakeGitHub, FakeHarness, passing_outcome, stage_json
from tests.helpers import DEFAULT_STAGES, git
from tests.rig import make_rig
from tests.test_engine_builtin import make_request, writer
from tests.test_pr_stage import add_origin
from tests.test_runner import OPTS, REQ, branch_outcome
from tests.test_same_change import GOOD, project

__all__ = ["project"]

WAITING = """
import sys
from multiagent_factory.cli import _stop_politely
from multiagent_factory.proc import run_process
print("ready", flush=True)
try:
    with _stop_politely():
        run_process([sys.executable, "-c", "import time; time.sleep(60)"])
except KeyboardInterrupt:
    sys.exit(7)
"""


def test_a_request_to_stop_is_noticed_while_an_agent_works() -> None:
    windows = os.name == "nt"
    flags = subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0
    child = subprocess.Popen(
        [sys.executable, "-c", WAITING], stdout=subprocess.PIPE, creationflags=flags
    )
    try:
        assert child.stdout is not None
        child.stdout.readline()
        time.sleep(1)
        child.send_signal(signal.CTRL_BREAK_EVENT if windows else signal.SIGTERM)  # type: ignore[attr-defined,unused-ignore]
        assert child.wait(timeout=15) == 7
    finally:
        child.kill()


def half_made(worktree: Path) -> None:
    """What git leaves when it is killed while it writes the files."""
    notes = _git_folder(worktree)
    assert notes is not None
    (notes / "locked").write_text("initializing")
    (notes / "index.lock").write_text("")


def test_a_half_made_copy_does_not_block_the_next_one(fresh_repo: Path, tmp_path: Path) -> None:
    folder = tmp_path / "runs" / "fresh"
    git(fresh_repo, "worktree", "add", "-q", "--detach", str(folder), "main")
    half_made(folder)
    with fresh_copy(Git(), fresh_repo, "main", folder) as copy:
        assert copy == folder and ready_worktree(copy)
    git(fresh_repo, "worktree", "add", "-q", "--detach", str(folder), "main")
    half_made(folder)
    folder.rename(tmp_path / "gone")
    with fresh_copy(Git(), fresh_repo, "main", folder) as copy:
        assert ready_worktree(copy)


def test_a_half_filled_folder_is_made_again(project, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    from multiagent_factory.engine import BuiltinEngine

    request: EngineRequest = make_request(
        project, FakeHarness("claude", [writer({"two.py": "def two():\n    return 2\n"})]), tmp_path
    )
    worktree = request.run_dir / "worktree"
    branch = f"factory/{request.run_id}"
    git(project.repo_path, "worktree", "add", "-q", "-b", branch, str(worktree), "main")
    (worktree / "thing.py").unlink()  # git had not written this file yet
    half_made(worktree)
    outcome = BuiltinEngine(Git()).implement(request)
    assert outcome.success, outcome.detail
    assert git(project.repo_path, "show", f"{branch}:thing.py") == GOOD
    changed = git(project.repo_path, "diff", "--name-only", f"main...{branch}").split()
    assert changed == ["two.py"]


@pytest.mark.parametrize(
    "status", [Status.PREFLIGHT_FAILED, Status.INTERNAL_ERROR, Status.LOOP_LIMIT]
)
def test_failures_between_steps_can_be_retried(
    status: Status, factory_dir: Path, repo: Path
) -> None:
    rig = make_rig(factory_dir, repo, claude=[stage_json("implement")], engine=FakeEngine([]))
    run_id = rig.runner.start(REQ, OPTS).run_id
    assert run_id is not None
    state: RunState = rig.store.load(run_id)
    state.status = status.value
    assert _can_retry(state) and f"factory retry {run_id}" in next_steps(state, rig.store)[-1]
    state.stage_log = []
    assert not _can_retry(state)


def test_a_failed_last_comment_does_not_undo_a_finished_run(factory_dir: Path, repo: Path) -> None:
    from tests.test_runner import ISSUE

    rig = make_rig(
        factory_dir,
        repo,
        claude=[stage_json("implement"), stage_json("end")],
        codex=[stage_json("handoff")],
        engine=FakeEngine([branch_outcome(repo)]),
        gh=FakeGitHub(issues={ISSUE.number: ISSUE}, fail={"comment"}),
    )
    outcome = rig.runner.start(WorkRequest(issue=ISSUE.number), RunOptions(post=True))
    assert outcome.status is Status.HANDED_OFF


def test_output_that_nobody_reads_does_not_stop_a_run(monkeypatch: pytest.MonkeyPatch) -> None:
    class Closed:
        def write(self, text: str) -> int:
            raise OSError(22, "Invalid argument")

        def flush(self) -> None:
            raise OSError(22, "Invalid argument")

    monkeypatch.setattr(sys, "stdout", Closed())
    cli._Out.out("one")
    cli._Out.out("two")


def test_unfinished_work_is_still_there_after_a_kill(project, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    from multiagent_factory.engine import BuiltinEngine

    seen: list[bool] = []

    def looks(call):  # type: ignore[no-untyped-def]
        seen.append((Path(call.cwd) / "half.py").is_file())
        return writer({"two.py": "x = 2\n"})(call)

    request: EngineRequest = make_request(project, FakeHarness("claude", [looks]), tmp_path)
    worktree = request.run_dir / "worktree"
    branch = f"factory/{request.run_id}"
    git(project.repo_path, "worktree", "add", "-q", "-b", branch, str(worktree), "main")
    (worktree / "half.py").write_text("h = 1\n")
    outcome = BuiltinEngine(Git()).implement(request)
    assert outcome.success and seen == [True]


def waiting_to_publish(factory_dir: Path, repo: Path, tmp_path: Path):  # type: ignore[no-untyped-def]
    """A run that waits at the publish gate, with a worktree of its own."""
    folder = tmp_path / "wt"
    git(repo, "worktree", "add", "-q", "-b", "factory/mine", str(folder), "main")
    (folder / "f.txt").write_text("hello\n")
    git(folder, "add", "f.txt")
    git(folder, "commit", "-q", "-m", "work")
    outcome = passing_outcome(
        branch="factory/mine", head_commit=git(folder, "rev-parse", "HEAD").strip()
    )
    outcome.worktree = str(folder)
    outcome.base_commit = git(repo, "rev-parse", "main").strip()
    rig = make_rig(
        factory_dir,
        repo,
        stages=DEFAULT_STAGES,
        claude=[stage_json("implement"), stage_json("", "report")],
        codex=[stage_json("pr", "no findings")],
        engine=FakeEngine([outcome]),
    )
    origin = tmp_path / "origin.git"
    git(tmp_path, "clone", "-q", "--bare", str(repo), str(origin))
    add_origin(repo, origin)
    waiting = rig.runner.start(REQ, RunOptions())
    assert waiting.status is Status.WAITING_ON_HUMAN, waiting.message
    return rig, folder, waiting.run_id


def test_unsaved_work_in_the_checkout_does_not_stop_an_answer(
    factory_dir: Path, fresh_repo: Path, tmp_path: Path
) -> None:
    rig, _, run_id = waiting_to_publish(factory_dir, fresh_repo, tmp_path)
    rig.runner.git = Git()  # the stand-in calls every checkout clean
    (fresh_repo / "my-notes.txt").write_text("mine")
    answered = rig.runner.resume(run_id, "publish", RunOptions(publish=True))
    assert answered.status is Status.HANDED_OFF, answered.message


def test_a_persons_edits_stop_the_publishing_and_stay(
    factory_dir: Path, fresh_repo: Path, tmp_path: Path
) -> None:
    rig, folder, run_id = waiting_to_publish(factory_dir, fresh_repo, tmp_path)
    readme = next(p for p in folder.iterdir() if p.is_file() and p.name != ".git")
    readme.write_text("polished by hand")
    refused = rig.runner.resume(run_id, "publish", RunOptions(publish=True))
    assert refused.status is Status.PUBLISH_FAILED and readme.name in refused.message
    assert readme.read_text() == "polished by hand"


def test_tidying_keeps_what_was_edited_before(
    factory_dir: Path, fresh_repo: Path, tmp_path: Path
) -> None:
    rig, folder, run_id = waiting_to_publish(factory_dir, fresh_repo, tmp_path)
    state = rig.store.load(run_id)
    files = [p for p in folder.iterdir() if p.is_file() and p.name != ".git"]
    (folder / "mine.py").write_text("mine")
    before = rig.runner._position(state)
    dirt = rig.runner._dirt(folder)
    files[0].write_text("by the reviewer")
    (folder / "junk.py").write_text("junk")
    git(folder, "add", "junk.py")
    git(folder, "commit", "-q", "-m", "by the reviewer")
    rig.runner._tidy(state, before, dirt)
    assert rig.runner._position(state) == before and list(rig.runner._dirt(folder)) == ["mine.py"]


def test_a_rebased_main_gets_advice_that_works(
    factory_dir: Path, fresh_repo: Path, tmp_path: Path
) -> None:
    rig, _, run_id = waiting_to_publish(factory_dir, fresh_repo, tmp_path)
    state = rig.store.load(run_id)
    root = git(fresh_repo, "commit-tree", "-m", "root", "main^{tree}").strip()
    git(fresh_repo, "push", "-q", "origin", f"{root}:refs/heads/spare")
    git(tmp_path / "origin.git", "update-ref", "refs/heads/main", root)
    git(fresh_repo, "commit", "-q", "--amend", "-m", "rewritten")
    git(fresh_repo, "push", "-q", "-f", "origin", "main")
    refused = rig.runner.resume(run_id, "publish", RunOptions(publish=True))
    assert refused.status is Status.PUBLISH_FAILED
    assert f"git cherry-pick {state.head_commit[:8]}" in refused.message, refused.message
