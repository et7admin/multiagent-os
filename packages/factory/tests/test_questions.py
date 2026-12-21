"""Gate questions: choices, a recommendation, and taking every recommendation at once."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from multiagent_factory import contract
from multiagent_factory.harness import OutputInvalid
from multiagent_factory.records import Question, RunState
from multiagent_factory.runner import RunOptions, WorkRequest
from multiagent_factory.statuses import Status
from tests.fakes import stage_json
from tests.rig import Rig, make_rig
from tests.test_cli import run_cli

REQ = WorkRequest(request="add feature.txt")
ASK = {
    "question": "How many neighbours?",
    "options": ["Two", "Three"],
    "recommendation": "Two",
    "reason": "It fits on a phone.",
}
NO_VIEW = {"question": "Which colour?", "options": [], "recommendation": "", "reason": ""}


def paused(factory_dir: Path, repo: Path, *asked: object) -> Rig:
    spec = {**stage_json(""), "questions": list(asked)}
    rig = make_rig(factory_dir, repo, claude=[stage_json("spec"), spec, stage_json("end")])
    assert rig.runner.start(REQ, RunOptions()).status is Status.WAITING_ON_HUMAN
    return rig


def test_questions_are_shown_with_the_recommendation(
    factory_dir: Path, repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rig = paused(factory_dir, repo, ASK)
    assert rig.store.load("run-1").pause.questions == [Question(**ASK)]  # type: ignore[union-attr,arg-type]
    assert run_cli(rig, "status", "run-1") == 0
    out = capsys.readouterr().out
    assert "1. How many neighbours?" in out and "- Two (recommended)" in out
    assert "- Three\n" in out and "Why: It fits on a phone." in out


def test_accept_recommended_answers_every_question(factory_dir: Path, repo: Path) -> None:
    rig = paused(factory_dir, repo, ASK)
    assert run_cli(rig, "resume", "run-1", "--accept-recommended") == 0
    assert "How many neighbours? -> Two" in rig.store.load("run-1").answers[0].text
    assert "How many neighbours? -> Two" in rig.harnesses("claude").calls[2].prompt


@pytest.mark.parametrize(
    ("asked", "why"), [([ASK, NO_VIEW], "question 2"), ([], "no questions"), (["Old?"], "1")]
)
def test_accept_recommended_never_invents_an_answer(
    factory_dir: Path, repo: Path, asked: list[object], why: str
) -> None:
    rig = paused(factory_dir, repo, *asked)
    refused = rig.runner.resume("run-1", None, RunOptions())
    assert refused.status is Status.PREFLIGHT_FAILED and why in refused.message
    state = rig.store.load("run-1")
    assert state.status == "waiting_on_human" and state.answers == []


def test_answer_and_accept_recommended_exclude_each_other(factory_dir: Path, repo: Path) -> None:
    rig = paused(factory_dir, repo, ASK)
    for argv in (["--answer", "x", "--accept-recommended"], []):
        with pytest.raises(SystemExit):
            run_cli(rig, "resume", "run-1", *argv)


def test_runs_recorded_with_plain_text_questions_still_load(factory_dir: Path, repo: Path) -> None:
    rig = paused(factory_dir, repo, "Keep it opt-in?")
    data = json.loads(rig.store.load("run-1").to_json())
    for entry in [data["pause"], *data["stage_log"]]:
        entry["questions"] = [q["question"] for q in entry["questions"]]
    for added in ("invocations", "retry_note"):
        del data[added]
    data.pop("schema")
    state = RunState.from_dict(data)
    assert state.pause is not None and state.pause.questions == [Question("Keep it opt-in?")]


@pytest.mark.parametrize(
    "bad",
    [3, {}, {"question": " "}, {"question": "q", "options": [1]}, {"question": "q", "reason": 2}],
)
def test_malformed_questions_are_invalid_output(bad: object) -> None:
    with pytest.raises(OutputInvalid):
        contract.parse_stage_result({"route": "", "summary": "", "questions": [bad]})


def test_a_recommendation_outside_the_options_is_still_shown() -> None:
    lines = contract.render_questions([Question("q", ["a"], "b")])
    assert lines == ["1. q", "   - a", "   - Recommended: b"]


def test_schema_objects_satisfy_strict_structured_output() -> None:
    """codex rejects a schema with an object that allows extra keys or has optional ones."""

    def walk(node: object) -> None:
        if isinstance(node, dict):
            if node.get("type") == "object":
                assert node["additionalProperties"] is False
                assert set(node["required"]) == set(node["properties"])
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(contract.load_schema("stage-result"))


def test_blank_recorded_questions_do_not_break_the_record(factory_dir: Path, repo: Path) -> None:
    rig = paused(factory_dir, repo, ASK)
    data = json.loads(rig.store.load("run-1").to_json())
    data["pause"]["questions"] = [""]
    state = RunState.from_dict(data)
    assert state.pause is not None and state.pause.questions == []
    with pytest.raises(OutputInvalid):
        contract.parse_stage_result({"route": "", "summary": "", "questions": ["  "]})


def test_questions_are_shown_when_the_gate_comment_could_not_be_posted(
    factory_dir: Path, repo: Path
) -> None:
    from multiagent_factory.github import Issue
    from tests.fakes import FakeGitHub

    gh = FakeGitHub(issues={5: Issue(5, "t", "b")}, fail={"comment"})
    spec = {**stage_json(""), "questions": [ASK]}
    rig = make_rig(factory_dir, repo, claude=[stage_json("spec"), spec], gh=gh)
    outcome = rig.runner.start(WorkRequest(issue=5), RunOptions(post=True))
    assert outcome.status is Status.PUBLISH_FAILED
    assert outcome.questions[0].recommendation == "Two"
