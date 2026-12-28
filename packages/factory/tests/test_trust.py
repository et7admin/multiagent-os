"""Who may start work, what a person is shown, and what leaves the computer."""

from __future__ import annotations

import dataclasses
import threading
from pathlib import Path

import pytest

from multiagent_factory.cli import main
from multiagent_factory.engine import EngineStopped
from multiagent_factory.records import Question, RunBusy
from multiagent_factory.runner import RunOptions, WorkRequest, build_pr_body
from multiagent_factory.statuses import Status
from tests.fakes import Call, FakeEngine, FakeGitHub, passing_outcome, stage_json
from tests.helpers import DEFAULT_STAGES, WORK_BRANCH, git, work_branch_sha
from tests.rig import NO_PR_STAGES, Rig, commit_branch, make_rig
from tests.test_cli import deps_for
from tests.test_runner import ISSUE

OPTS = RunOptions()
REQ = WorkRequest(request="add f.txt")


def stranger_rig(factory_dir: Path, repo: Path, **kw: object) -> Rig:
    issue = dataclasses.replace(ISSUE, author="eve", author_trusted=False, comments_left_out=2)
    done = passing_outcome(branch=WORK_BRANCH, head_commit=work_branch_sha(repo))
    return make_rig(
        factory_dir,
        repo,
        gh=FakeGitHub(issues={42: issue}),
        engine=FakeEngine([done]),
        **kw,  # type: ignore[arg-type]
    )


def test_a_strangers_issue_waits_before_any_code_is_written(factory_dir: Path, repo: Path) -> None:
    rig = stranger_rig(
        factory_dir,
        repo,
        claude=[stage_json("implement"), stage_json("end")],
        codex=[stage_json("handoff")],
    )
    waiting = rig.runner.start(WorkRequest(issue=42), OPTS)
    engine = rig.runner.engine
    assert isinstance(engine, FakeEngine)
    assert waiting.status is Status.WAITING_ON_HUMAN and engine.requests == []
    assert "eve" in waiting.message and "Please add the thing." in waiting.details
    refused = rig.runner.resume("run-1", "no", OPTS)
    assert refused.status is Status.PREFLIGHT_FAILED and "nothing was built" in refused.message
    assert engine.requests == [] and rig.store.load("run-1").answers == []
    done = rig.runner.resume("run-1", "Build.", OPTS)
    assert done.status is Status.HANDED_OFF, done.message
    assert len(engine.requests) == 1


def test_an_approved_description_is_enough(factory_dir: Path, repo: Path) -> None:
    rig = stranger_rig(
        factory_dir,
        repo,
        claude=[stage_json("spec"), stage_json(""), stage_json("implement"), stage_json("end")],
        codex=[stage_json("handoff")],
    )
    waiting = rig.runner.start(WorkRequest(issue=42), OPTS)
    assert "Written by eve" in waiting.details and "Please add the thing." in waiting.details
    assert rig.runner.resume("run-1", "approved", OPTS).status is Status.HANDED_OFF


def test_a_paused_run_shows_the_whole_description(
    factory_dir: Path, repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    text = "The spec, line one.\nThe last line."
    rig = make_rig(
        factory_dir, repo, claude=[stage_json("spec"), stage_json("", "short", {"spec": text})]
    )
    config = str(rig.config.path)
    main(["run", "--config", config, "--request", "x"], deps=deps_for(rig))
    assert text in capsys.readouterr().out
    main(["status", "--config", config, "cli-1"], deps=deps_for(rig))
    assert text in capsys.readouterr().out


def test_the_draft_shows_request_description_answers_and_questions(
    factory_dir: Path, repo: Path
) -> None:
    outcome = passing_outcome(branch=WORK_BRANCH, head_commit=work_branch_sha(repo))
    outcome.summary = "The gate is pending."
    outcome.questions = [Question("Is the migration wanted?", ["yes", "no"], "no")]
    outcome.left_out = ["__pycache__/a.pyc"]
    rig = make_rig(
        factory_dir,
        repo,
        stages=DEFAULT_STAGES,
        engine=FakeEngine([outcome]),
        claude=[
            stage_json("spec"),
            stage_json("", "s", {"spec": "Cap it at 100. @octocat"}),
            stage_json("implement"),
        ],
        codex=[stage_json("pr", "fine", questions=["Was page_items meant to go?"])],
    )
    rig.runner.start(WorkRequest(request="add f.txt\n\nbecause ghp_" + "a1" * 15), OPTS)
    waiting = rig.runner.resume("run-1", "Approved, but cap it at 50", OPTS)
    body = (rig.store.run_dir("run-1") / "pr-body.md").read_text(encoding="utf-8")
    assert body.strip() in waiting.details  # a person sees exactly what would be posted
    for part in [
        "because [removed]",
        "Cap it at 100.",
        "cap it at 50",
        "Is the migration wanted?",
        "Was page_items meant to go?",
        "__pycache__/",
        "> The gate is pending.",
        "**The tests the factory ran passed**",
    ]:
        assert part in body, part
    assert "@octocat" not in body
    assert body.index("the factory ran passed") < body.index("The gate is pending.")


def test_nothing_is_pushed_when_the_branch_moved_after_the_tests(
    factory_dir: Path, fresh_repo: Path
) -> None:
    other = commit_branch(fresh_repo, "factory/tested", {"g.txt": "tested\n"})
    rig = make_rig(
        factory_dir,
        fresh_repo,
        stages=DEFAULT_STAGES,
        engine=FakeEngine([passing_outcome(branch=WORK_BRANCH, head_commit=other)]),
        claude=[stage_json("implement")],
        codex=[stage_json("pr")],
        fake_push=True,
    )
    outcome = rig.runner.start(REQ, RunOptions(publish=True))
    assert outcome.status is Status.PUBLISH_FAILED and "nothing was pushed" in outcome.message
    assert rig.git_runner is not None and rig.git_runner.pushes == []


def test_a_reviewer_is_told_when_the_change_is_too_long(
    factory_dir: Path, fresh_repo: Path
) -> None:
    git(fresh_repo, "checkout", "-q", "-b", "factory/big")
    (fresh_repo / "a.txt").write_text("filler line\n" * 12_000, encoding="utf-8")
    (fresh_repo / "z_hidden.py").write_text("print('late')\n", encoding="utf-8")
    (fresh_repo / "pic.bin").write_bytes(bytes(range(256)))
    git(fresh_repo, "add", "-A")
    git(fresh_repo, "commit", "-q", "-m", "big")
    sha = git(fresh_repo, "rev-parse", "HEAD").strip()
    git(fresh_repo, "checkout", "-q", "main")
    rig = make_rig(
        factory_dir,
        fresh_repo,
        engine=FakeEngine([passing_outcome(branch="factory/big", head_commit=sha)]),
        claude=[stage_json("implement"), stage_json("end")],
        codex=[stage_json("handoff")],
    )
    rig.runner.start(REQ, OPTS)
    prompt = rig.harnesses("codex").calls[0].prompt
    assert "# The diff is not complete" in prompt and "z_hidden.py" in prompt
    body = build_pr_body(rig.store.load("run-1"), rig.config)
    assert "not put before the reviewer" in body and "binary files" in body


def test_files_a_reviewer_leaves_behind_are_removed(factory_dir: Path, fresh_repo: Path) -> None:
    sha = work_branch_sha(fresh_repo)
    tree = factory_dir.parent / "tree"
    git(fresh_repo, "worktree", "add", "-q", str(tree), WORK_BRANCH)

    def messy(call: Call) -> dict[str, object]:
        (call.cwd / "f.txt").write_text("changed", encoding="utf-8")
        (call.cwd / "junk.txt").write_text("junk", encoding="utf-8")
        return stage_json("handoff")

    rig = make_rig(
        factory_dir,
        fresh_repo,
        engine=FakeEngine(
            [passing_outcome(branch=WORK_BRANCH, head_commit=sha, worktree=str(tree))]
        ),
        claude=[stage_json("implement"), stage_json("end")],
        codex=[messy],
        fast_git=False,
    )
    assert rig.runner.start(REQ, OPTS).status is Status.HANDED_OFF
    assert git(tree, "status", "--porcelain") == ""


def press_ctrl_c(call: Call) -> str:
    raise KeyboardInterrupt


def test_a_stopped_run_can_be_retried(factory_dir: Path, repo: Path) -> None:
    rig = make_rig(factory_dir, repo, claude=[press_ctrl_c, stage_json("end")])
    stopped = rig.runner.start(REQ, OPTS)
    assert (stopped.status, stopped.exit_code) == (Status.INTERRUPTED, 130)
    assert rig.runner.retry("run-1", OPTS).status is Status.ENDED


def test_a_stopped_build_keeps_its_branch(factory_dir: Path, repo: Path) -> None:
    partial = passing_outcome(branch=WORK_BRANCH, success=False)
    engine = FakeEngine([EngineStopped(Status.INTERRUPTED, "stopped by the user", partial)])
    rig = make_rig(factory_dir, repo, engine=engine, claude=[stage_json("implement")])
    assert rig.runner.start(REQ, OPTS).status is Status.INTERRUPTED
    assert rig.store.load("run-1").branch == WORK_BRANCH


def test_a_run_that_was_cut_off_can_go_on(
    factory_dir: Path, repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rig = make_rig(
        factory_dir, repo, claude=[stage_json("spec"), stage_json(""), *[stage_json("end")] * 2]
    )
    rig.runner.start(REQ, OPTS)
    state = rig.store.load("run-1")
    state.status = "running"  # the power went out while the pause was being announced
    rig.store.save(state)
    main(["status", "--config", str(rig.config.path), "run-1"], deps=deps_for(rig))
    assert "it was cut off" in capsys.readouterr().out
    assert "factory resume" in rig.runner.retry("run-1", OPTS).message
    assert rig.runner.resume("run-1", "stop", OPTS).status is Status.ENDED
    state = rig.store.load("run-1")
    state.status, state.current_stage = "running", "intake"  # ... or in the middle of a stage
    rig.store.save(state)
    assert rig.runner.retry("run-1", OPTS).status is Status.ENDED


def test_only_one_command_works_on_a_run(factory_dir: Path, repo: Path) -> None:
    seen: list[str] = []

    def second_command(call: Call) -> dict[str, object]:
        def run() -> None:
            for refused in (rig.runner.retry("run-1", OPTS), rig.runner.resume("run-1", "x", OPTS)):
                seen.append(refused.message)

        other = threading.Thread(target=run)
        other.start()
        other.join()
        return stage_json("end")

    rig = make_rig(factory_dir, repo, claude=[second_command])
    assert rig.runner.start(REQ, OPTS).status is Status.ENDED
    assert len(seen) == 2 and all("another factory command" in m for m in seen)
    with rig.store.lock("run-1"):
        assert rig.store.is_busy("run-1")
        with pytest.raises(RunBusy), rig.store.lock("run-1"):
            pass
    assert not rig.store.is_busy("run-1")


assert NO_PR_STAGES  # the rig's default blueprint, which most of these tests run
