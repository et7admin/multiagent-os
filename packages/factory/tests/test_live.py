"""`factory doctor --live`: a real round trip through every agent the blueprint uses."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from multiagent_factory.doctor import FAIL, PASS, WARN, Check, live_checks, new_code
from multiagent_factory.proc import ProcResult
from multiagent_factory.usage import Usage
from tests.fakes import Call, FakeHarnesses, ScriptItem, stage_json
from tests.helpers import load
from tests.test_cli import run_cli


def echo(call: Call) -> ScriptItem:
    found = re.search(r"code word is (\S+)\. Set", call.prompt)
    assert found is not None and call.writable is False
    return stage_json("", found.group(1))


def check(
    factory_dir: Path, repo: Path, codex: ScriptItem, earlier: list[Check] | None = None
) -> tuple[dict[str, Check], FakeHarnesses]:
    harnesses = FakeHarnesses({"claude": [echo], "codex": [codex]})
    checks = live_checks(load(factory_dir, repo), harnesses, earlier or [], new_code)
    return {c.name: c for c in checks}, harnesses


def test_each_agent_is_asked_once_and_must_repeat_its_code(factory_dir: Path, repo: Path) -> None:
    checks, harnesses = check(factory_dir, repo, echo)
    assert {n: c.status for n, c in checks.items()} == {"live claude": PASS, "live codex": PASS}
    calls = harnesses.all_calls()
    assert len(calls) == 2 and calls[0].prompt != calls[1].prompt  # one call per model, not worker
    assert "not reported" in checks["live codex"].detail


@pytest.mark.parametrize(
    ("answer", "why"),
    [
        (stage_json("", "Hello! How can I help?"), "without the code word"),
        ("no json", "no JSON"),
        (ProcResult(2, "", "bad flag", 0.1), "exited 2: bad flag"),
        (ProcResult(-1, "", "", 60.0, timed_out=True), "no answer within"),
        ("is_error_marker", "reported an error"),
    ],
)
def test_an_agent_that_does_not_answer_properly_fails(
    factory_dir: Path, repo: Path, answer: ScriptItem, why: str
) -> None:
    checks, _ = check(factory_dir, repo, answer)
    assert checks["live codex"].status == FAIL and why in checks["live codex"].detail
    assert checks["live claude"].status == PASS


def test_nothing_is_sent_to_an_agent_that_already_failed(factory_dir: Path, repo: Path) -> None:
    checks, harnesses = check(factory_dir, repo, echo, [Check("auth codex", FAIL, "signed out")])
    assert checks["live codex"].status == WARN and not harnesses("codex").calls
    only, harnesses = check(factory_dir, repo, echo, [Check("repository", FAIL, "gone")])
    assert list(only) == ["live"] and not harnesses.all_calls()


def test_another_model_answering_is_a_warning(factory_dir: Path, repo: Path) -> None:
    from dataclasses import replace

    config = load(factory_dir, repo)
    workers = {
        n: replace(w, model="gpt-6.2-sol") if w.harness == "codex" else w
        for n, w in config.workers.items()
    }
    harnesses = FakeHarnesses({"claude": [echo], "codex": [echo]})
    harnesses("codex").reports = Usage(model="gpt-1", total_tokens=5)
    checks = live_checks(replace(config, workers=workers), harnesses, [], new_code)
    codex = next(c for c in checks if "codex" in c.name)
    assert codex.name == "live codex (gpt-6.2-sol)" and codex.status == WARN
    assert "another model answered" in codex.detail


def test_live_and_offline_exclude_each_other(factory_dir: Path, repo: Path) -> None:
    from tests.rig import make_rig

    rig = make_rig(factory_dir, repo, claude=[echo], codex=[echo])
    with pytest.raises(SystemExit):
        run_cli(rig, "doctor", "--live", "--offline")
    run_cli(rig, "doctor")
    assert not rig.harnesses.all_calls()  # a plain doctor never spends tokens
    run_cli(rig, "doctor", "--live")
    assert len(rig.harnesses.all_calls()) == 2
