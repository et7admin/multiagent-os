"""`factory retry`: run only the stage that failed, and never skip a human gate."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from multiagent_factory.engine import EngineOutcome, EngineStopped
from multiagent_factory.proc import ProcResult
from multiagent_factory.runner import RunOptions, WorkRequest
from multiagent_factory.statuses import Status
from tests.fakes import Call, FakeEngine, FakeGitHub, ScriptItem, passing_outcome, stage_json
from tests.rig import NO_PR_STAGES, Rig, make_rig
from tests.test_runner import rig_with_branch

REQ = WorkRequest(request="add feature.txt")
OPTS = RunOptions()
CRASH = ProcResult(1, "", "boom", 0.1)


def test_a_failed_review_is_retried_without_repeating_the_build(
    factory_dir: Path, repo: Path
) -> None:
    rig = rig_with_branch(
        factory_dir,
        repo,
        claude=[stage_json("implement"), stage_json("end")],
        codex=[CRASH, stage_json("handoff")],
        max_visits=1,
    )
    assert rig.runner.start(REQ, OPTS).status is Status.WORKER_FAILED
    outcome = rig.runner.retry("run-1", OPTS)
    assert outcome.status is Status.HANDED_OFF, outcome.message
    assert len(rig.engine.requests) == 1  # built once
    state = rig.store.load("run-1")
    assert state.visits == {"intake": 1, "implement": 1, "review": 1, "handoff": 1}
    assert [e.stage for e in state.stage_log] == ["intake", "implement", "review", "handoff"]
    assert state.retry_note == "" and state.error == ""
    review = rig.harnesses("codex").calls[1].prompt
    assert "# Retry" in review and "boom" in review
    assert "# Retry" not in rig.harnesses("claude").calls[1].prompt  # later stages are not retries
    assert "retried" in [e["event"] for e in rig.store.read_events("run-1")]


def test_a_second_failure_can_be_retried_again(factory_dir: Path, repo: Path) -> None:
    rig = make_rig(factory_dir, repo, claude=["no json", CRASH, stage_json("end")])
    assert rig.runner.start(REQ, OPTS).status is Status.WORKER_OUTPUT_INVALID
    assert rig.runner.retry("run-1", OPTS).status is Status.WORKER_FAILED
    assert rig.runner.retry("run-1", OPTS).status is Status.ENDED
    folders = sorted(p.name for p in (rig.store.run_dir("run-1") / "stages").iterdir())
    assert folders == ["01-intake", "02-intake", "03-intake"]  # every try stays on record


def test_failed_routing_after_a_gate_retries_the_routing_only(
    factory_dir: Path, repo: Path
) -> None:
    rig = make_rig(
        factory_dir,
        repo,
        claude=[stage_json("spec"), stage_json(""), CRASH, stage_json("end")],
    )
    rig.runner.start(REQ, OPTS)
    assert rig.runner.resume("run-1", "Cancel it", OPTS).status is Status.WORKER_FAILED
    assert rig.runner.retry("run-1", OPTS).status is Status.ENDED
    calls = rig.harnesses("claude").calls
    assert len(calls) == 4 and "Cancel it" in calls[3].prompt and "# Routing" in calls[3].prompt
    assert rig.store.load("run-1").pause is None


def test_retry_never_passes_a_gate_nobody_answered(factory_dir: Path, repo: Path) -> None:
    rig = make_rig(factory_dir, repo, claude=[stage_json("spec"), stage_json("")])
    rig.runner.start(REQ, OPTS)
    waiting = rig.runner.retry("run-1", OPTS)
    assert waiting.status is Status.PREFLIGHT_FAILED and "factory resume" in waiting.message
    assert rig.store.load("run-1").status == "waiting_on_human"
    state = rig.store.load("run-1")
    state.status = "worker_failed"  # a damaged record must not open the gate either
    rig.store.save(state)
    assert "no recorded answer" in rig.runner.retry("run-1", OPTS).message
    assert len(rig.harnesses("claude").calls) == 2


def test_a_failed_gate_comment_is_not_retryable(factory_dir: Path, repo: Path) -> None:
    from multiagent_factory.github import Issue

    gh = FakeGitHub(
        issues={
            5: Issue(number=5, title="t", body="b", url="u", state="OPEN", labels=("factory:test",))
        },
        fail={"comment"},
    )
    rig = make_rig(factory_dir, repo, claude=[stage_json("spec"), stage_json("")], gh=gh)
    out = rig.runner.start(WorkRequest(issue=5), RunOptions(post=True))
    assert out.status is Status.PUBLISH_FAILED
    assert rig.runner.retry("run-1", OPTS).status is Status.PREFLIGHT_FAILED
    assert len(rig.harnesses("claude").calls) == 2


def test_finished_and_unknown_runs_are_refused(factory_dir: Path, repo: Path) -> None:
    rig = make_rig(factory_dir, repo, claude=[stage_json("end")])
    rig.runner.start(REQ, OPTS)
    refused = rig.runner.retry("run-1", OPTS)
    assert refused.status is Status.PREFLIGHT_FAILED and "'ended'" in refused.message
    assert rig.runner.retry("nope", OPTS).run_id is None


def test_resume_points_a_failed_run_at_retry(factory_dir: Path, repo: Path) -> None:
    rig = make_rig(factory_dir, repo, claude=[CRASH])
    rig.runner.start(REQ, OPTS)
    assert "factory retry run-1" in rig.runner.resume("run-1", "x", OPTS).message


def test_a_stage_removed_from_the_blueprint_is_refused(factory_dir: Path, repo: Path) -> None:
    rig = make_rig(factory_dir, repo, claude=[CRASH])
    rig.runner.start(REQ, OPTS)
    state = rig.store.load("run-1")
    state.current_stage = "gone"
    rig.store.save(state)
    assert "no longer in the blueprint" in rig.runner.retry("run-1", OPTS).message


def test_the_family_that_wrote_the_code_cannot_become_its_reviewer(
    factory_dir: Path, repo: Path
) -> None:
    rig = rig_with_branch(factory_dir, repo, claude=[stage_json("implement")], codex=[CRASH])
    rig.runner.start(REQ, OPTS)
    state = rig.store.load("run-1")
    state.builders = ["codex"]  # as if the reviewer's harness was swapped after the build
    rig.store.save(state)
    before = rig.store.load("run-1").to_json()
    refused = rig.runner.retry("run-1", OPTS)
    assert refused.status is Status.PREFLIGHT_FAILED and "cross-family" in refused.message
    assert rig.store.load("run-1").to_json() == before


def test_a_stopped_engine_keeps_its_branch_and_evidence(factory_dir: Path, repo: Path) -> None:
    partial = passing_outcome(branch="factory/work")
    partial.success = False
    rig = make_rig(
        factory_dir,
        repo,
        claude=[stage_json("implement")],
        engine=FakeEngine([EngineStopped(Status.WORKER_FAILED, "timed out", partial)]),
    )
    assert rig.runner.start(REQ, OPTS).status is Status.WORKER_FAILED
    state = rig.store.load("run-1")
    assert state.branch == "factory/work" and len(state.checks) == 1


def write_ok(call: Call) -> ScriptItem:
    (call.cwd / "feature.txt").write_text("ok", encoding="utf-8")
    return stage_json("review")


def half_done_then_killed(call: Call) -> ScriptItem:
    (call.cwd / "half.txt").write_text("half", encoding="utf-8")
    return ProcResult(-1, "", "", 60.0, timed_out=True)


def real_engine_rig(factory_dir: Path, repo: Path, claude: list[ScriptItem], **kw: object) -> Rig:
    rig = make_rig(factory_dir, repo, claude=claude, codex=[stage_json("handoff")], **kw)  # type: ignore[arg-type]
    from multiagent_factory.engine import make_engine

    rig.runner.engine = make_engine(rig.config)
    return rig


def test_a_killed_implementer_continues_in_the_same_worktree(
    factory_dir: Path, fresh_repo: Path
) -> None:
    rig = real_engine_rig(
        factory_dir,
        fresh_repo,
        [stage_json("implement"), half_done_then_killed, write_ok, stage_json("end")],
    )
    assert rig.runner.start(REQ, OPTS).status is Status.WORKER_FAILED
    failed = rig.store.load("run-1")
    assert failed.worktree and failed.branch == "factory/run-1"
    outcome = rig.runner.retry("run-1", OPTS)
    assert outcome.status is Status.HANDED_OFF, outcome.message
    state = rig.store.load("run-1")
    assert state.worktree == failed.worktree and state.base_commit == failed.base_commit
    names = [c.name for c in state.checks]
    assert names == ["baseline tests", "gate tests (attempt 1)"]  # the baseline is kept, once
    prompt = rig.harnesses("claude").calls[2].prompt
    assert "timed out" in prompt and "already be in the working tree" in prompt
    assert [c.role for c in state.invocations] == [
        "foreman",
        "implement",
        "implement",
        "review",
        "foreman",
    ]


def test_a_red_gate_retry_starts_from_the_failing_output(
    factory_dir: Path, fresh_repo: Path
) -> None:
    def wrong(call: Call) -> ScriptItem:
        (call.cwd / "feature.txt").write_text("nearly", encoding="utf-8")
        return stage_json("review")

    rig = real_engine_rig(
        factory_dir,
        fresh_repo,
        [stage_json("implement"), wrong, write_ok, stage_json("end")],
        max_attempts=1,
    )
    assert rig.runner.start(REQ, OPTS).status is Status.IMPLEMENT_FAILED
    assert rig.runner.retry("run-1", OPTS).status is Status.HANDED_OFF
    assert "feature.txt says nearly" in rig.harnesses("claude").calls[2].prompt


@pytest.mark.parametrize("reported", ["gpt-1", None])
def test_calls_are_recorded_and_a_different_model_is_flagged(
    factory_dir: Path, repo: Path, reported: str | None
) -> None:
    from dataclasses import replace

    from multiagent_factory.runner import build_pr_body
    from multiagent_factory.usage import Usage

    rig = rig_with_branch(
        factory_dir,
        repo,
        claude=[stage_json("implement"), stage_json("end")],
        codex=[stage_json("handoff")],
    )
    workers = dict(rig.config.workers)
    workers["reviewer"] = replace(workers["reviewer"], model="gpt-6.2-sol")
    rig.runner.config = replace(rig.config, workers=workers)
    rig.harnesses("codex").reports = Usage(model=reported, total_tokens=1234)
    assert rig.runner.start(REQ, OPTS).status is Status.HANDED_OFF
    state = rig.store.load("run-1")
    call = next(c for c in state.invocations if c.role == "review")
    assert (call.model_asked, call.model_reported) == ("gpt-6.2-sol", reported)
    meta = json.loads(
        (rig.store.run_dir("run-1") / "stages" / "03-review" / "meta.json").read_text("utf-8")
    )
    assert meta["total_tokens"] == 1234 and meta["model_reported"] == reported
    flagged = "model_mismatch" in [e["event"] for e in rig.store.read_events("run-1")]
    assert flagged is (reported is not None)
    body = build_pr_body(state, rig.runner.config)
    unverified = body.split("## Not verified")[1]
    assert "1,234" in body and ("ran gpt-1 (asked for gpt-6.2-sol)" in unverified) is flagged


def test_the_no_pr_blueprint_is_what_these_tests_use() -> None:
    assert "implement" in NO_PR_STAGES and EngineOutcome(False, "").invocations == []


def test_an_older_answer_cannot_pass_a_newer_visit_to_the_same_gate(
    factory_dir: Path, repo: Path
) -> None:
    rig = make_rig(
        factory_dir,
        repo,
        claude=[stage_json("spec"), stage_json(""), stage_json("spec"), stage_json("")],
    )
    rig.runner.start(REQ, OPTS)
    assert rig.runner.resume("run-1", "Add B", OPTS).status is Status.WAITING_ON_HUMAN
    state = rig.store.load("run-1")
    state.status = "worker_failed"
    rig.store.save(state)
    assert "no recorded answer" in rig.runner.retry("run-1", OPTS).message


def test_a_run_that_did_not_record_its_builder_is_refused(factory_dir: Path, repo: Path) -> None:
    rig = rig_with_branch(factory_dir, repo, claude=[stage_json("implement")], codex=[CRASH])
    rig.runner.start(REQ, OPTS)
    state = rig.store.load("run-1")
    assert state.builders == ["claude"]
    state.builders = []
    rig.store.save(state)
    assert "earlier version" in rig.runner.retry("run-1", OPTS).message


def test_a_new_branch_drops_what_was_recorded_about_the_old_one(
    factory_dir: Path, repo: Path
) -> None:
    rig = make_rig(factory_dir, repo, claude=[stage_json("end")])
    rig.runner.start(REQ, OPTS)
    state = rig.store.load("run-1")
    first = passing_outcome(branch="team/one")
    first.worktree, first.head_commit, first.review_notes = "/one", "aaa", ["not approved"]
    rig.runner._absorb(state, first)
    rig.runner._absorb(state, EngineOutcome(True, "", branch="team/two"))
    assert (state.branch, state.worktree, state.head_commit) == ("team/two", "", "")
    assert state.checks == [] and state.review_notes == []


def test_an_agent_that_reports_an_error_does_not_pass_on_earlier_code(
    factory_dir: Path, fresh_repo: Path
) -> None:
    rig = real_engine_rig(
        factory_dir,
        fresh_repo,
        [stage_json("implement"), write_ok, "is_error_marker"],
    )
    rig.harnesses("codex").script[:] = [stage_json("implement")]  # the review sends it back
    outcome = rig.runner.start(REQ, OPTS)
    assert outcome.status is Status.WORKER_FAILED and "reported an error" in outcome.message


def test_retried_routing_is_told_why_the_last_try_failed(factory_dir: Path, repo: Path) -> None:
    rig = make_rig(
        factory_dir,
        repo,
        claude=[stage_json("spec"), stage_json(""), CRASH, stage_json("end")],
    )
    rig.runner.start(REQ, OPTS)
    rig.runner.resume("run-1", "Cancel it", OPTS)
    rig.runner.retry("run-1", OPTS)
    assert "boom" in rig.harnesses("claude").calls[3].prompt


def test_a_retried_kit_run_is_told_why_the_last_try_failed(factory_dir: Path, repo: Path) -> None:
    from multiagent_factory.engine import KIT_GOAL_LIMIT, KitEngine

    failed = EngineOutcome(False, "kit:tests_failed")
    rig = make_rig(
        factory_dir,
        repo,
        claude=[stage_json("implement")],
        engine=FakeEngine([failed, failed]),
    )
    rig.runner.start(REQ, OPTS)
    rig.runner.retry("run-1", OPTS)
    assert "kit:tests_failed" in rig.engine.requests[1].notice
    request = rig.engine.requests[1]
    request.goal = "x" * (KIT_GOAL_LIMIT * 2)
    argv = KitEngine().build_argv("kit", request)
    goal = argv[argv.index("--goal") + 1]
    assert "kit:tests_failed" in goal and len(goal) <= KIT_GOAL_LIMIT + 200
