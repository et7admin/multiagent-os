from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from multiagent_factory.records import (
    Answer,
    CheckRecord,
    Pause,
    Question,
    RunState,
    RunStore,
    StageEntry,
    WorkItem,
    atomic_write,
    is_open_status,
    iso,
    new_run_id,
)

NOW = datetime(2026, 3, 4, 5, 6, 7, tzinfo=UTC)


def make_state(run_id: str = "20260304-050607-abcd") -> RunState:
    return RunState(
        run_id=run_id,
        factory="f",
        status="running",
        work_item=WorkItem(kind="issue", title="Fix it", body="body", number=7, comments=["c1"]),
        created_at=iso(NOW),
        updated_at=iso(NOW),
    )


def test_run_id_format() -> None:
    assert new_run_id(lambda: NOW).startswith("20260304-050607-")
    assert len(new_run_id(lambda: NOW)) == len("20260304-050607-abcd")


def test_atomic_write_replaces_and_leaves_no_temp_files(tmp_path: Path) -> None:
    target = tmp_path / "sub" / "file.txt"
    atomic_write(target, "one")
    atomic_write(target, "two")
    assert target.read_text(encoding="utf-8") == "two"
    assert [p.name for p in target.parent.iterdir()] == ["file.txt"]


def test_state_round_trip(tmp_path: Path) -> None:
    store = RunStore(tmp_path / "runs", lambda: NOW)
    state = make_state()
    state.stage_log.append(StageEntry(1, "intake", 1, "spec", "sum", {"a": "b"}, [Question("q")]))
    state.answers.append(Answer("spec", "spec-review", "yes", iso(NOW)))
    state.checks.append(CheckRecord("tests", "pytest", 0, 1.5, "log.txt"))
    state.pause = Pause("gate", "spec", "spec-review", "ask", "summary", [Question("q?")])
    state.visits = {"intake": 1}
    store.create(state)
    loaded = store.load(state.run_id)
    assert loaded == state
    assert json.loads((store.run_dir(state.run_id) / "state.json").read_text(encoding="utf-8"))[
        "schema"
    ].startswith("multiagent-factory/")


def test_create_refuses_to_reuse_a_run_id(tmp_path: Path) -> None:
    store = RunStore(tmp_path / "runs")
    store.create(make_state())
    with pytest.raises(FileExistsError):
        store.create(make_state())


@pytest.mark.parametrize("bad", ["", ".", "..", "a/b", "a\\b"])
def test_run_ids_cannot_escape_the_runs_folder(tmp_path: Path, bad: str) -> None:
    with pytest.raises(ValueError):
        RunStore(tmp_path).run_dir(bad)


def test_load_errors(tmp_path: Path) -> None:
    store = RunStore(tmp_path / "runs")
    with pytest.raises(FileNotFoundError):
        store.load("nope")
    store.create(make_state("bad"))
    (store.run_dir("bad") / "state.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(ValueError, match="not valid JSON"):
        store.load("bad")
    (store.run_dir("bad") / "state.json").write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError, match="JSON object"):
        store.load("bad")
    (store.run_dir("bad") / "state.json").write_text('{"run_id": "x"}', encoding="utf-8")
    with pytest.raises(ValueError, match="malformed"):
        store.load("bad")


def test_events_and_scores_skip_garbage_lines(tmp_path: Path) -> None:
    store = RunStore(tmp_path / "runs", lambda: NOW)
    store.create(make_state("r1"))
    store.append_event("r1", "hello", stage="a")
    with (store.run_dir("r1") / "events.jsonl").open("a", encoding="utf-8") as handle:
        handle.write("garbage\n[1]\n")
    store.append_event("r1", "bye")
    assert [e["event"] for e in store.read_events("r1")] == ["hello", "bye"]
    assert store.read_scores("r1") == []
    store.append_score("r1", {"scorer": "s", "passed": True})
    assert store.read_scores("r1") == [{"scorer": "s", "passed": True}]


def test_list_ids_and_open_status(tmp_path: Path) -> None:
    store = RunStore(tmp_path / "runs")
    assert store.list_ids() == []
    store.create(make_state("b"))
    store.create(make_state("a"))
    assert store.list_ids() == ["a", "b"]
    assert store.exists("a") and not store.exists("zzz")
    assert is_open_status("running") and is_open_status("waiting_on_human")
    assert not is_open_status("handed_off")


def test_work_item_render() -> None:
    issue = WorkItem(kind="issue", title="T", body="B", number=3, comments=["first"])
    text = issue.render()
    assert "issue #3: T" in text and "comment 1" in text and "first" in text
    assert WorkItem(kind="request", title="T", body="Do it").render().startswith("Request: T")


def test_a_file_in_use_for_a_moment_does_not_stop_a_save(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real, calls = Path.replace, []

    def busy(self: Path, target: Path) -> Path:
        calls.append(target)
        if len(calls) < 3:
            raise PermissionError("in use")
        return real(self, target)

    monkeypatch.setattr(Path, "replace", busy)
    atomic_write(tmp_path / "state.json", "{}")
    assert (tmp_path / "state.json").read_text() == "{}" and len(calls) == 3
