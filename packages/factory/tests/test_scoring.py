from __future__ import annotations

from pathlib import Path

import pytest

from multiagent_factory.engine import Git
from multiagent_factory.proc import ProcResult
from multiagent_factory.runner import RunOptions, WorkRequest
from multiagent_factory.scoring import sampled, score_run
from multiagent_factory.statuses import FactoryError, Status
from tests.fakes import FakeEngine, FakeHarnesses, passing_outcome, stage_json
from tests.rig import Rig, commit_branch, make_rig


def finished_run(factory_dir: Path, repo: Path, scorers: tuple[tuple[str, str, float], ...]) -> Rig:
    sha = commit_branch(repo, "factory/work", {"f.txt": "hello\n"})
    rig = make_rig(
        factory_dir,
        repo,
        extra_scorers=scorers,
        engine=FakeEngine([passing_outcome(branch="factory/work", head_commit=sha)]),
        claude=[stage_json("implement"), stage_json("", "report")],
        codex=[stage_json("handoff", "fine")],
    )
    assert (
        rig.runner.start(WorkRequest(request="add f.txt"), RunOptions()).status is Status.HANDED_OFF
    )
    return rig


def judge(rig: Rig, script: list[object]) -> FakeHarnesses:
    return FakeHarnesses({"claude": script})  # type: ignore[dict-item]


def test_sampling_is_deterministic_and_respects_the_extremes() -> None:
    assert sampled("run-1", "s", 100) and not sampled("run-1", "s", 0)
    assert all(sampled("x", "s", 50) == sampled("x", "s", 50) for _ in range(5))
    ids = [f"20260101-000000-{i:04x}" for i in range(400)]
    hits = sum(sampled(i, "task-compliance", 25) for i in ids)
    assert 60 <= hits <= 140, hits
    assert (
        sum(sampled(i, "a", 25) != sampled(i, "b", 25) for i in ids) > 20
    )  # scorers roll independently
    assert [sampled(i, "s", 25) for i in ids[:20]] == [sampled(i, "s", 25) for i in ids[:20]]


def test_sampling_is_pinned_so_the_algorithm_cannot_drift_silently() -> None:
    import hashlib

    digest = hashlib.sha256(b"run-1:s").digest()
    roll = int.from_bytes(digest[:8], "big") / 2**64 * 100
    assert sampled("run-1", "s", roll + 0.001) and not sampled("run-1", "s", roll - 0.001)


def test_score_writes_a_verdict_with_label_score_and_evidence(
    factory_dir: Path, repo: Path
) -> None:
    rig = finished_run(factory_dir, repo, (("quality", "review", 100),))
    harnesses = judge(rig, [{"label": "good", "reason": "findings were specific"}])
    result = score_run(rig.config, rig.store, harnesses, Git(), "run-1")
    assert [(r.scorer, r.label, r.score, r.passed) for r in result.results] == [
        ("quality", "good", 1.0, True)
    ]
    row = rig.store.read_scores("run-1")[0]
    assert row["scorer"] == "quality" and row["label"] == "good" and row["passed"] is True
    assert row["reason"] == "findings were specific" and row["diff_available"] is True
    call = harnesses("claude").calls[0]
    assert "Judge quality." in call.prompt and "`good` (score 1)" in call.prompt
    assert "+hello" in call.prompt and "add f.txt" in call.prompt and call.writable is False
    assert call.schema is not None and call.schema["properties"]["label"] == {
        "type": "string",
        "enum": ["good", "bad"],
    }  # type: ignore[index]


def test_a_failing_label_is_recorded_as_not_passed(factory_dir: Path, repo: Path) -> None:
    rig = finished_run(factory_dir, repo, (("quality", "review", 100),))
    result = score_run(
        rig.config, rig.store, judge(rig, [{"label": "bad", "reason": "vague"}]), Git(), "run-1"
    )
    assert (
        result.results[0].passed is False and rig.store.read_scores("run-1")[0]["passed"] is False
    )


def test_an_illegal_label_is_worker_output_invalid_and_writes_nothing(
    factory_dir: Path, repo: Path
) -> None:
    rig = finished_run(factory_dir, repo, (("quality", "review", 100),))
    with pytest.raises(FactoryError) as info:
        score_run(
            rig.config,
            rig.store,
            judge(rig, [{"label": "excellent", "reason": "r"}]),
            Git(),
            "run-1",
        )
    assert info.value.status is Status.WORKER_OUTPUT_INVALID
    assert "'excellent'" in info.value.message and "allowed: good, bad" in info.value.message
    assert rig.store.read_scores("run-1") == []


@pytest.mark.parametrize(
    "payload", [{"label": "good"}, {"reason": "x"}, {"label": 3, "reason": "x"}, "no json"]
)
def test_missing_or_mistyped_fields_are_invalid(
    factory_dir: Path, repo: Path, payload: object
) -> None:
    rig = finished_run(factory_dir, repo, (("quality", "review", 100),))
    with pytest.raises(FactoryError) as info:
        score_run(rig.config, rig.store, judge(rig, [payload]), Git(), "run-1")
    assert info.value.status is Status.WORKER_OUTPUT_INVALID


def test_scorer_harness_failures_are_worker_failed(factory_dir: Path, repo: Path) -> None:
    rig = finished_run(factory_dir, repo, (("quality", "review", 100),))
    for crash in [ProcResult(3, "", "boom", 0.1), ProcResult(-1, "", "", 9.0, timed_out=True)]:
        with pytest.raises(FactoryError) as info:
            score_run(rig.config, rig.store, judge(rig, [crash]), Git(), "run-1")
        assert info.value.status is Status.WORKER_FAILED


def test_only_scorers_for_visited_stages_run_and_sampling_skips_are_reported(
    factory_dir: Path, repo: Path
) -> None:
    rig = finished_run(
        factory_dir,
        repo,
        (("on-review", "review", 100), ("on-spec", "spec", 100), ("never", "review", 0)),
    )
    harnesses = judge(rig, [{"label": "good", "reason": "ok"}])
    result = score_run(rig.config, rig.store, harnesses, Git(), "run-1")
    assert [r.scorer for r in result.results] == ["on-review"]
    skipped = dict(result.skipped)
    assert skipped["on-spec"] == "none of its stages ran" and "not sampled" in skipped["never"]
    assert len(harnesses("claude").calls) == 1


def test_scoring_twice_does_not_double_count(factory_dir: Path, repo: Path) -> None:
    rig = finished_run(factory_dir, repo, (("quality", "review", 100),))
    harnesses = judge(rig, [{"label": "good", "reason": "ok"}])
    score_run(rig.config, rig.store, harnesses, Git(), "run-1")
    again = score_run(rig.config, rig.store, harnesses, Git(), "run-1")
    assert again.results == [] and again.skipped == [("quality", "already scored")]
    assert len(rig.store.read_scores("run-1")) == 1


def test_scoring_an_unknown_run_raises(factory_dir: Path, repo: Path) -> None:
    rig = finished_run(factory_dir, repo, ())
    with pytest.raises(FileNotFoundError):
        score_run(rig.config, rig.store, judge(rig, []), Git(), "nope")


def test_missing_diff_is_flagged_not_hidden(factory_dir: Path, repo: Path) -> None:
    rig = finished_run(factory_dir, repo, (("quality", "review", 100),))
    state = rig.store.load("run-1")
    state.branch, state.head_commit = "gone", "0" * 40
    rig.store.save(state)
    score_run(
        rig.config, rig.store, judge(rig, [{"label": "good", "reason": "ok"}]), Git(), "run-1"
    )
    assert rig.store.read_scores("run-1")[0]["diff_available"] is False
