"""Projects with several packages, tests that were already red, and files that git ignores."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from multiagent_factory import changes
from multiagent_factory.config import FactoryConfig
from multiagent_factory.engine import BuiltinEngine, Git, _name_of
from multiagent_factory.proc import run_process
from multiagent_factory.testrun import Command, nested_packages, use_the_copy
from tests.fakes import FakeHarness
from tests.helpers import git
from tests.test_engine_builtin import make_request, writer
from tests.test_same_change import project

__all__ = ["project"]


def test_packages_installed_as_files_or_run_by_a_script_come_from_the_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, copy, installed = tmp_path / "repo", tmp_path / "copy", tmp_path / "site"
    for root in (repo / "packages" / "core", copy / "packages" / "core", installed):
        (root / "corepkg").mkdir(parents=True)
        (root / "corepkg" / "__init__.py").write_text("")
    (copy / "vendor" / "other").mkdir(parents=True)
    (copy / "vendor" / "other" / "__init__.py").write_text("")
    assert list(nested_packages(copy)) == ["corepkg"]
    monkeypatch.setattr("multiagent_factory.testrun._python_behind", lambda _: [sys.executable])
    for argv in ([sys.executable, "-m", "pytest"], ["./test.sh"]):
        ready = use_the_copy(
            Command(argv, {"PYTHONPATH": str(installed)}), repo=repo, cwd=copy, runner=run_process
        )
        assert ready.env["PYTHONPATH"].startswith(str(copy / "packages" / "core"))


def test_a_test_that_was_already_red_stops_the_run_after_one_try(
    project: FactoryConfig,
    tmp_path: Path,
) -> None:
    old = project.repo_path / "tests" / "test_old.py"
    old.write_text("def test_old():\n    assert False\n")
    git(project.repo_path, "add", "-A")
    git(project.repo_path, "commit", "-q", "-m", "red")
    harness = FakeHarness("claude", [writer({"two.py": "x = 2\n"})] * 2)
    outcome = BuiltinEngine(Git()).implement(make_request(project, harness, tmp_path))
    assert not outcome.success and "failed before the change too" in outcome.detail
    assert len(harness.calls) == 1 and "already failed before" in harness.calls[0].prompt


def test_the_draft_hears_about_ignored_files_and_idle_tests(
    project: FactoryConfig,
    tmp_path: Path,
) -> None:
    (project.repo_path / ".gitignore").write_text("lib/\n.factory*/\n__pycache__/\n")
    git(project.repo_path, "add", "-A")
    git(project.repo_path, "commit", "-q", "-m", "ignore")
    files = {"two.py": "x = 2\n", "lib/rates.py": "r = 1\n", "tests/two_checks.py": "y = 1\n"}
    outcome = BuiltinEngine(Git()).implement(
        make_request(project, FakeHarness("claude", [writer(files)]), tmp_path)
    )
    said = " ".join(outcome.not_verified)
    assert outcome.success and "lib/" in said and "tests/two_checks.py" in said


def test_notes_stay_away_when_there_is_nothing_to_say() -> None:
    added = [("A", "tests/test_new.py")]
    assert changes.idle_tests_note(added, 1, 2) == "" and changes.idle_tests_note([], 1, 1) == ""
    assert changes.ignored_note([]) == ""
    assert _name_of("FAILED tests/a.py::b - assert 1 == 2") == "FAILED tests/a.py::b"
