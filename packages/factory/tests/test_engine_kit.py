from __future__ import annotations

import json
from pathlib import Path

import pytest

from multiagent_factory.config import FactoryConfig, load_config
from multiagent_factory.engine import EngineRequest, KitEngine, KitOutputError, parse_kit_summary
from multiagent_factory.proc import ProcessStartError, ProcResult
from multiagent_factory.records import WorkItem
from multiagent_factory.statuses import FactoryError, Status
from tests.fakes import FakeHarness, ScriptedRunner
from tests.helpers import write_factory


@pytest.fixture
def config(factory_dir: Path, repo: Path) -> FactoryConfig:
    return load_config(write_factory(factory_dir, repo, engine="kit", reviewer="codex"))


def request_for(config: FactoryConfig, tmp_path: Path) -> EngineRequest:
    run_dir = tmp_path / "run"
    run_dir.mkdir(parents=True, exist_ok=True)
    return EngineRequest(
        run_id="r1",
        run_dir=run_dir,
        seq=3,
        config=config,
        stage=config.blueprint.stages["implement"],
        worker=config.workers["implementer"],
        skills=[],
        harness=FakeHarness("claude"),  # type: ignore[arg-type]
        item=WorkItem(kind="request", title="t", body="b"),
        prior=[],
        answers=[],
        goal="GOAL TEXT",
        previous=None,
    )


def kit_result(
    status: str, exit_code: int, record: str, *, process_code: int | None = None, pre: str = ""
) -> ProcResult:
    summary = json.dumps(
        {
            "run_id": "20260101-000000-abcd",
            "status": status,
            "exit_code": exit_code,
            "record_path": record,
        }
    )
    return ProcResult(
        process_code if process_code is not None else exit_code, f"{pre}{summary}\n", "", 1.0
    )


def write_record(path: Path, **overrides: object) -> None:
    record = {
        "branch": "team/20260101-000000-abcd",
        "base_commit": "b" * 40,
        "worktree": "/somewhere/wt",
        "baseline": {"exit_code": 1, "duration_s": 0.5, "output_path": "baseline.txt"},
        "attempts": [{"duration_s": 2.0, "gate": {"exit_code": 0, "head_commit": "h" * 40}}],
        "review": {"rounds": [{"verdict": {"approved": True, "summary": "looks fine"}}]},
    }
    record.update(overrides)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record), encoding="utf-8")


def engine(runner: ScriptedRunner, binary: str | None = "/bin/multiagent-kit") -> KitEngine:
    return KitEngine(runner=runner, which=lambda _: binary)


def test_command_line_is_a_list_with_the_documented_flags(
    config: FactoryConfig, tmp_path: Path
) -> None:
    record = tmp_path / "rec" / "record.json"
    write_record(record)
    runner = ScriptedRunner([kit_result("passed", 0, str(record))])
    engine(runner).implement(request_for(config, tmp_path))
    call = runner.calls[0]
    argv = call["argv"]
    assert argv[:2] == ["/bin/multiagent-kit", "run"]
    assert argv[argv.index("--repo") + 1] == str(config.repo_path)
    assert argv[argv.index("--goal") + 1] == "GOAL TEXT"
    assert argv[argv.index("--engine") + 1] == "claude"
    assert argv[argv.index("--reviewer") + 1] == "codex"
    assert argv[argv.index("--max-attempts") + 1] == "3"
    assert "--json" in argv and "--no-review" not in argv
    assert call["cwd"] == config.repo_path


def test_passed_maps_to_success_with_branch_checks_and_review(
    config: FactoryConfig, tmp_path: Path
) -> None:
    record = tmp_path / "rec" / "record.json"
    write_record(record)
    runner = ScriptedRunner([kit_result("passed", 0, str(record))])
    outcome = engine(runner).implement(request_for(config, tmp_path))
    assert outcome.success and outcome.detail == "kit:passed"
    assert outcome.branch == "team/20260101-000000-abcd"
    assert outcome.base_commit == "b" * 40 and outcome.head_commit == "h" * 40
    assert [(c.name, c.exit_code) for c in outcome.checks] == [
        ("baseline tests (kit)", 1),
        ("gate tests (kit attempt 1)", 0),
    ]
    assert "approved" in outcome.review_notes[0] and "looks fine" in outcome.review_notes[0]
    assert outcome.not_verified == []
    assert (tmp_path / "run" / "kit-goal.md").read_text(encoding="utf-8") == "GOAL TEXT"
    assert (tmp_path / "run" / "stages" / "03-implement" / "kit-stdout.txt").is_file()


def test_record_path_may_be_a_directory(config: FactoryConfig, tmp_path: Path) -> None:
    write_record(tmp_path / "recdir" / "record.json")
    runner = ScriptedRunner([kit_result("passed", 0, str(tmp_path / "recdir"))])
    assert engine(runner).implement(request_for(config, tmp_path)).branch.startswith("team/")


def test_passed_unreviewed_is_success_but_flagged(config: FactoryConfig, tmp_path: Path) -> None:
    write_record(tmp_path / "r.json", review={})
    runner = ScriptedRunner([kit_result("passed_unreviewed", 0, str(tmp_path / "r.json"))])
    outcome = engine(runner).implement(request_for(config, tmp_path))
    assert outcome.success and any("independent review" in n for n in outcome.not_verified)


@pytest.mark.parametrize(
    ("status", "code"),
    [
        ("failed_gate", 10),
        ("integrity_violation", 11),
        ("empty_diff", 12),
        ("permission_denied", 20),
        ("timeout", 21),
        ("agent_error", 22),
        ("protocol_error", 23),
        ("needs_human_review", 30),
        ("review_error", 31),
        ("preflight_failed", 40),
        ("internal_error", 50),
    ],
)
def test_every_other_kit_status_is_a_failure_with_the_kit_status_recorded(
    config: FactoryConfig, tmp_path: Path, status: str, code: int
) -> None:
    runner = ScriptedRunner([kit_result(status, code, str(tmp_path / "missing.json"))])
    outcome = engine(runner).implement(request_for(config, tmp_path))
    assert not outcome.success
    assert outcome.detail == f"kit:{status}"


def test_garbage_last_line_is_a_failure_not_a_success(
    config: FactoryConfig, tmp_path: Path
) -> None:
    runner = ScriptedRunner([ProcResult(0, "all done!\nthis is not json\n", "", 1.0)])
    outcome = engine(runner).implement(request_for(config, tmp_path))
    assert not outcome.success and outcome.detail.startswith("kit_output_invalid")


def test_empty_stdout_and_wrong_shapes(config: FactoryConfig, tmp_path: Path) -> None:
    for stdout in [
        "",
        "\n\n",
        "[1, 2]",
        '{"status": "passed"}',
        '{"run_id": "x", "status": "passed", "exit_code": "0", "record_path": "p"}',
    ]:
        runner = ScriptedRunner([ProcResult(0, stdout, "", 1.0)])
        outcome = engine(runner).implement(request_for(config, tmp_path))
        assert not outcome.success and outcome.detail.startswith("kit_output_invalid"), stdout


def test_json_must_be_the_last_line_not_an_earlier_one(
    config: FactoryConfig, tmp_path: Path
) -> None:
    good = json.dumps({"run_id": "x", "status": "passed", "exit_code": 0, "record_path": "p"})
    runner = ScriptedRunner([ProcResult(0, good + "\ntrailing noise\n", "", 1.0)])
    assert not engine(runner).implement(request_for(config, tmp_path)).success


def test_process_exit_code_must_match_the_summary(config: FactoryConfig, tmp_path: Path) -> None:
    runner = ScriptedRunner([kit_result("passed", 0, "p", process_code=1)])
    outcome = engine(runner).implement(request_for(config, tmp_path))
    assert not outcome.success and outcome.detail.startswith("kit_exit_mismatch")


def test_unreadable_record_falls_back_to_documented_branch_name_and_says_so(
    config: FactoryConfig, tmp_path: Path
) -> None:
    runner = ScriptedRunner([kit_result("passed", 0, str(tmp_path / "gone.json"))])
    outcome = engine(runner).implement(request_for(config, tmp_path))
    assert outcome.success and outcome.branch == "team/20260101-000000-abcd"
    assert any("could not be read" in n for n in outcome.not_verified)


def test_timeout_is_worker_failed(config: FactoryConfig, tmp_path: Path) -> None:
    runner = ScriptedRunner([ProcResult(-1, "", "", 9.0, timed_out=True)])
    with pytest.raises(FactoryError) as info:
        engine(runner).implement(request_for(config, tmp_path))
    assert info.value.status is Status.WORKER_FAILED


def test_missing_kit_is_preflight_failed(config: FactoryConfig, tmp_path: Path) -> None:
    with pytest.raises(FactoryError) as info:
        engine(ScriptedRunner(), binary=None).implement(request_for(config, tmp_path))
    assert info.value.status is Status.PREFLIGHT_FAILED and "multiagent-kit" in info.value.message


def test_unstartable_kit_is_preflight_failed(config: FactoryConfig, tmp_path: Path) -> None:
    with pytest.raises(FactoryError) as info:
        engine(ScriptedRunner([ProcessStartError("denied")])).implement(
            request_for(config, tmp_path)
        )
    assert info.value.status is Status.PREFLIGHT_FAILED


def test_long_goals_are_clipped_for_the_command_line(config: FactoryConfig, tmp_path: Path) -> None:
    req = request_for(config, tmp_path)
    req.goal = "x" * 50_000
    argv = KitEngine(which=lambda _: "kit").build_argv("kit", req)
    goal = argv[argv.index("--goal") + 1]
    assert len(goal) < 21_000 and "truncated" in goal


def test_parse_kit_summary_accepts_the_documented_shape() -> None:
    summary = parse_kit_summary(
        'noise\n{"run_id": "r", "status": "passed", "exit_code": 0, "record_path": "x"}\n\n'
    )
    assert (summary.run_id, summary.status, summary.exit_code) == ("r", "passed", 0)
    with pytest.raises(KitOutputError):
        parse_kit_summary("not json")
