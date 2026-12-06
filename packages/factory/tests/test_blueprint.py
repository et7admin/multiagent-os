from __future__ import annotations

import pytest

from multiagent_factory.blueprint import Blueprint, Gate, Route, RouteError, Stage


def make() -> Blueprint:
    stages = {
        "a": Stage("a", routes=(Route("b", "go"), Route("end", "stop"))),
        "b": Stage("b", routes=(Route("c", "go"), Route("a", "back")), gate=Gate("g", "ask")),
        "c": Stage("c", routes=(Route("end", "done"),)),
        "orphan": Stage("orphan", routes=(Route("end", "never"),)),
    }
    return Blueprint(start="a", stages=stages)


def test_reachable_excludes_orphans_and_end() -> None:
    assert make().reachable() == {"a", "b", "c"}


def test_reachable_with_unknown_start_is_empty() -> None:
    assert Blueprint(start="zzz", stages=make().stages).reachable() == set()


def test_unknown_targets() -> None:
    bp = Blueprint(
        start="a", stages={"a": Stage("a", routes=(Route("nowhere", "x"), Route("end", "y")))}
    )
    assert bp.unknown_targets() == [("a", "nowhere")]


def test_targets_are_distinct_and_ordered() -> None:
    bp = Blueprint(
        start="a",
        stages={
            "a": Stage("a", routes=(Route("b", "1"), Route("b", "2"), Route("end", "3"))),
            "b": Stage("b"),
        },
    )
    assert bp.targets("a") == ["b", "end"]


def test_validate_route_accepts_declared_routes() -> None:
    route = make().validate_route("a", "b")
    assert route.when == "go"
    assert make().validate_route("a", "end").to == "end"


@pytest.mark.parametrize("bad", ["c", "", "nowhere", "END"])
def test_validate_route_rejects_illegal_routes(bad: str) -> None:
    with pytest.raises(RouteError) as info:
        make().validate_route("a", bad)
    assert "allowed" in str(info.value)


def test_describe_lists_stages_gates_and_unreachable() -> None:
    text = make().describe()
    assert "stage a [worker]" in text
    assert "gate g" in text
    assert "-> end: stop" in text
    assert "orphan [worker]  (unreachable)" in text
