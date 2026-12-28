"""Projects with several packages, tests that were already red, and files that git ignores."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from multiagent_factory import changes
from multiagent_factory.config import FactoryConfig
from multiagent_factory.engine import BuiltinEngine, Git, _name_of
from multiagent_factory.outgoing import assigns_secret, looks_secret
from multiagent_factory.proc import run_process
from multiagent_factory.records import WorkItem, visible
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


def test_files_that_the_projects_own_tests_make_are_not_in_the_change(
    project: FactoryConfig,
    tmp_path: Path,
) -> None:
    test = project.repo_path / "tests" / "test_old.py"
    test.write_text(
        "from pathlib import Path\n\n\ndef test_export():\n"
        "    Path('export.csv').write_text('a,b')\n    Path('thing.lock').write_text('new')\n"
    )
    (project.repo_path / "thing.lock").write_text("old")
    git(project.repo_path, "add", "-A")
    git(project.repo_path, "commit", "-q", "-m", "a test that writes")
    outcome = BuiltinEngine(Git()).implement(
        make_request(project, FakeHarness("claude", [writer({"two.py": "x = 2\n"})]), tmp_path)
    )
    assert outcome.success, outcome.detail
    names = git(project.repo_path, "diff", "--name-only", f"main...{outcome.branch}").split()
    assert names == ["two.py"]


def test_a_key_is_found_in_a_file_that_git_does_not_diff(
    project: FactoryConfig,
    tmp_path: Path,
) -> None:
    (project.repo_path / ".gitattributes").write_text("*.lock -diff\n")
    (project.repo_path / "app.lock").write_text("one\n")
    git(project.repo_path, "add", "-A")
    git(project.repo_path, "commit", "-q", "-m", "lock")
    files = {"app.lock": "one\nghp_" + "a1B2" * 9 + "\n"}
    harness = FakeHarness("claude", [writer(files)] * 2)
    outcome = BuiltinEngine(Git()).implement(make_request(project, harness, tmp_path))
    assert not outcome.success and "app.lock adds text in the format of a key" in outcome.detail


@pytest.mark.parametrize(
    ("line", "real"),
    [
        ('DB_PASSWORD = "S3cretPass!word99"', True),
        ('  "api_key": "9f8e7d6c5b4a",', True),
        ("password: str = 'hunter2hunter2'", True),
        ('password = os.environ["DB_PASSWORD_1"]', False),
        ('password = "your-password-1"', False),
        ('SECRET_NAME = "database"', False),
        ('token_url = "https://a.example/1"', False),
    ],
)
def test_passwords_in_code(line: str, real: bool) -> None:
    assert assigns_secret(line) is real
    problems = changes.private_data([("app.py", line)], [], [])
    assert bool(problems) is real
    assert changes.private_data([("tests/test_app.py", line)], [], []) == []


def test_more_key_formats_are_known() -> None:
    body = "a1B2" * 9
    for key in (f"npm_{body}", f"hf_{body}", f"whsec_{body}", f"SG.{body}.{body}"):
        assert looks_secret(key)
    assert not looks_secret("npm_config_registry") and not looks_secret("hf_hub_download")


def test_a_package_that_only_this_computer_has_is_named(tmp_path: Path) -> None:
    repo, copy = tmp_path / "repo", tmp_path / "copy"
    for name in ("extra", "listed"):
        (repo / "node_modules" / name).mkdir(parents=True)
        (repo / "node_modules" / name / "package.json").write_text("{}")
    copy.mkdir()
    (copy / "package.json").write_text('{"name": "a", "devDependencies": {"listed": "1"}}')
    added = [("a.js", "const x = require('extra').hi"), ("b.ts", 'import y from "listed"')]
    note = changes.undeclared_note(added, copy, repo)
    assert "extra" in note and "listed," not in note
    assert changes.undeclared_note(added[1:], copy, repo) == ""


def test_hidden_characters_in_an_issue_are_shown() -> None:
    item = WorkItem("issue", "Fix", "a\u200bb\rc\U000e0041\r\nd", number=1)
    assert "a<U+200B>b<U+000D>c<U+E0041>\nd" in item.render()
    assert visible("caf\u00e9 \U0001f600\n\tok") == "caf\u00e9 \U0001f600\n\tok"
