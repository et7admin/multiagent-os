from __future__ import annotations

import json
from pathlib import Path

from multiagent_factory.runner import RunOptions, WorkRequest
from multiagent_factory.scoring import build_report, format_report, report_json
from multiagent_factory.statuses import Status
from tests.fakes import FakeEngine, passing_outcome, stage_json
from tests.helpers import WORK_FILES
from tests.rig import Rig, commit_branch, make_rig


def three_runs(factory_dir: Path, repo: Path) -> Rig:
    sha = commit_branch(repo, "factory/work", WORK_FILES)
    good = passing_outcome(branch="factory/work", head_commit=sha)
    rig = make_rig(
        factory_dir,
        repo,
        engine=FakeEngine([good, good]),
        claude=[
            stage_json("implement"),
            stage_json("", "r1"),  # run-1: handed off
            stage_json("end"),  # run-2: ended
            "is_error_marker",  # run-3: worker_failed
        ],
        codex=[stage_json("handoff")],
    )
    for text in ["one", "two", "three"]:
        rig.runner.start(WorkRequest(request=text), RunOptions())
    return rig


def test_report_aggregates_statuses_stages_and_durations(factory_dir: Path, repo: Path) -> None:
    rig = three_runs(factory_dir, repo)
    report = build_report(rig.store)
    assert report["runs"] == {
        "total": 3,
        "by_status": {"handed_off": 1, "ended": 1, "worker_failed": 1},
    }
    stages = report["stages"]
    assert isinstance(stages, dict)
    assert stages["intake"]["count"] == 3
    assert stages["intake"]["statuses"] == {"ok": 2, "worker_failed": 1}
    assert stages["handoff"]["statuses"] == {"handed_off": 1}
    assert stages["review"]["count"] == 1
    assert isinstance(stages["intake"]["mean_duration_s"], float)
    assert report["scorers"] == {} and report["failing_scorers"] == []


def test_report_pass_rates_and_the_scorers_that_fail_most(factory_dir: Path, repo: Path) -> None:
    rig = three_runs(factory_dir, repo)
    rows = [
        ("run-1", "task-compliance", "compliant", 1.0, True),
        ("run-2", "task-compliance", "partial", 0.5, False),
        ("run-3", "task-compliance", "non_compliant", 0.0, False),
        ("run-1", "review-quality", "actionable", 1.0, True),
        ("run-2", "review-quality", "vague", 0.5, False),
        ("run-3", "always-ok", "good", 1.0, True),
    ]
    for run_id, scorer, label, score, passed in rows:
        rig.store.append_score(
            run_id, {"scorer": scorer, "label": label, "score": score, "passed": passed}
        )
    report = build_report(rig.store)
    scorers = report["scorers"]
    assert isinstance(scorers, dict)
    assert scorers["task-compliance"] == {
        "scored": 3,
        "passed": 1,
        "pass_rate": 0.333,
        "labels": {"compliant": 1, "partial": 1, "non_compliant": 1},
    }
    assert (
        scorers["review-quality"]["pass_rate"] == 0.5 and scorers["always-ok"]["pass_rate"] == 1.0
    )
    assert report["failing_scorers"] == [
        "task-compliance",
        "review-quality",
    ]  # worst first, perfect ones omitted


def test_report_text_and_json_forms(factory_dir: Path, repo: Path) -> None:
    rig = three_runs(factory_dir, repo)
    rig.store.append_score("run-1", {"scorer": "s", "label": "bad", "score": 0.0, "passed": False})
    report = build_report(rig.store)
    text = format_report(report)
    assert "runs: 3" in text and "handed_off: 1" in text and "intake: 3 visits" in text
    assert "s: pass rate 0% (0/1; bad=1)" in text and "scorers failing most" in text
    assert json.loads(report_json(report))["runs"]["total"] == 3


def test_empty_report_and_unreadable_runs(factory_dir: Path, repo: Path) -> None:
    rig = make_rig(factory_dir, repo)
    empty = build_report(rig.store)
    assert empty["runs"] == {"total": 0, "by_status": {}}
    assert "(no stage events yet)" in format_report(empty) and "no scores yet" in format_report(
        empty
    )
    broken = rig.store.run_dir("broken")
    broken.mkdir(parents=True)
    (broken / "state.json").write_text("{nope", encoding="utf-8")
    assert build_report(rig.store)["runs"] == {"total": 1, "by_status": {"unreadable": 1}}


def test_report_ignores_non_numeric_durations(factory_dir: Path, repo: Path) -> None:
    rig = make_rig(factory_dir, repo, claude=[stage_json("end")])
    rig.runner.start(WorkRequest(request="x"), RunOptions())
    rig.store.append_event("run-1", "stage_finished", stage="intake", status="ok", duration="fast")
    assert rig.store.load("run-1").status == Status.ENDED.value
    assert build_report(rig.store)["stages"]["intake"]["count"] == 2  # type: ignore[index]
