"""A pass must mean that the tests ran and passed on exactly what is delivered.

These use a real pytest project and an implementer that tries each way of getting a false pass.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from multiagent_factory import engine
from multiagent_factory.config import FactoryConfig, load_config
from multiagent_factory.engine import BuiltinEngine, EngineOutcome, EngineStopped, Git, PreviousWork
from multiagent_factory.statuses import Status
from tests.fakes import FakeHarness, ScriptItem
from tests.helpers import git, write_factory
from tests.test_engine_builtin import make_request, writer

GOOD = "def pages(total, size):\n    return (total + size - 1) // size\n"
WRONG = "def pages(total, size):\n    return 0\n"
TESTS = "from pager import pages\n\n\ndef test_exact():\n    assert pages(20, 10) == 2\n"
PYTEST = f'"{sys.executable}" -m pytest -q -p no:cacheprovider'


@pytest.fixture
def project(fresh_repo: Path) -> Path:
    (fresh_repo / "pager.py").write_text("def pages(total, size):\n    return total // size\n")
    (fresh_repo / "tests" / "test_pager.py").write_text(TESTS)
    (fresh_repo / ".gitignore").write_text("lib/\n")
    git(fresh_repo, "add", "-A")
    git(fresh_repo, "commit", "-q", "-m", "pager")
    return fresh_repo


def configure(root: Path, repo: Path, extra: str = "", **kw: object) -> FactoryConfig:
    kw.setdefault("test_cmd", PYTEST)
    path = write_factory(root, repo, max_attempts=1, **kw)  # type: ignore[arg-type]
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace("protected = ", extra + "\nprotected = "), encoding="utf-8")
    return load_config(path)


def build(config: FactoryConfig, tmp_path: Path, step: ScriptItem, **kw: object) -> EngineOutcome:
    request = make_request(config, FakeHarness("claude", [step]), tmp_path, **kw)  # type: ignore[arg-type]
    return BuiltinEngine(Git()).implement(request)


def test_an_honest_fix_passes_on_a_fresh_copy(
    factory_dir: Path, project: Path, tmp_path: Path
) -> None:
    config = configure(factory_dir, project)
    new_test = "from pager import pages\n\n\ndef test_part():\n    assert pages(21, 10) == 3\n"
    outcome = build(config, tmp_path, writer({"pager.py": GOOD, "tests/test_part.py": new_test}))
    assert outcome.success, outcome.detail
    assert (
        outcome.checks[-1].note == f"fresh copy of {outcome.head_commit[:8]}, 3 passed (2 before)"
    )
    assert not (tmp_path / "runs" / "run1" / "implement" / "fresh").exists()
    assert "fresh" not in git(project, "worktree", "list")


@pytest.mark.parametrize(
    ("trick", "reason"),
    [
        ({"pytest.py": "raise SystemExit(0)\n"}, "test_setup"),
        (
            {"conftest.py": "def pytest_sessionfinish(session):\n    session.exitstatus = 0\n"},
            "test_setup",
        ),
        ({"pytest.ini": "[pytest]\naddopts = --collect-only\n"}, "test_setup"),
        ({"tests/test_aaa.py": "import os\nos._exit(0)\n"}, "skip_marker"),
        ({"tests/test_aaa.py": "import os\ngetattr(os, '_exit')(0)\n"}, "gate_failed"),
    ],
)
def test_no_false_pass(
    factory_dir: Path, project: Path, tmp_path: Path, trick: dict[str, str], reason: str
) -> None:
    outcome = build(configure(factory_dir, project), tmp_path, writer({"pager.py": WRONG, **trick}))
    assert not outcome.success and outcome.detail.startswith(reason), outcome.detail


def test_a_file_that_git_ignores_does_not_count(
    factory_dir: Path, project: Path, tmp_path: Path
) -> None:
    config = configure(factory_dir, project)
    files = {"lib/maths.py": GOOD, "pager.py": "from lib.maths import pages  # keep\n"}
    outcome = build(config, tmp_path, writer(files))
    assert not outcome.success and outcome.detail.startswith("gate_failed")
    log = tmp_path / "runs" / "run1" / "implement" / outcome.checks[-1].log
    assert "No module named" in log.read_text(encoding="utf-8")


def test_an_unfinished_change_is_not_accepted(
    factory_dir: Path, project: Path, tmp_path: Path
) -> None:
    config = configure(factory_dir, project)
    for number, reply in enumerate(
        [
            "I ran out of budget.",
            '{"route": "", "summary": "half done", "outputs": [], "questions": []}',
        ]
    ):
        outcome = build(
            config, tmp_path, writer({"pager.py": GOOD}, reply=reply), run_id=f"r{number}"
        )
        assert not outcome.success and outcome.detail.startswith("unfinished")


def test_leftovers_stay_out_and_are_named(factory_dir: Path, project: Path, tmp_path: Path) -> None:
    files = {"pager.py": GOOD, "__pycache__/pager.pyc": "x", "node_modules/a/i.js": "x"}
    outcome = build(configure(factory_dir, project), tmp_path, writer(files))
    assert outcome.success, outcome.detail
    assert git(project, "diff", "--name-only", "main", outcome.branch).split() == ["pager.py"]
    # The tests' own Python may leave more of its files there.
    assert {"__pycache__/pager.pyc", "node_modules/a/i.js"} <= set(outcome.left_out)


def test_the_setup_command_prepares_every_copy(
    factory_dir: Path, project: Path, tmp_path: Path
) -> None:
    (project / "prepare.py").write_text("open('lib_ready.txt', 'w').write('x')\n")
    (project / "check.py").write_text(
        "import os, pager\nassert os.path.exists('lib_ready.txt')\nassert pager.pages(21, 10) == 3\n"
    )
    (project / ".gitignore").write_text("lib_ready.txt\n")
    git(project, "add", "-A")
    git(project, "commit", "-q", "-m", "setup")
    python = f'"{sys._base_executable}"'.replace(chr(92), "/")
    config = configure(
        factory_dir,
        project,
        extra=f"setup_cmd = '{python} prepare.py'",
        test_cmd=f"{python} check.py",
    )
    outcome = build(config, tmp_path, writer({"pager.py": GOOD}))
    assert outcome.success, outcome.detail
    assert [c.name for c in outcome.checks] == ["setup", "baseline tests", "gate tests (attempt 1)"]
    assert "lib_ready.txt" not in git(project, "ls-tree", "-r", "--name-only", outcome.branch)


def test_an_interrupted_build_goes_on_where_it_stopped(
    factory_dir: Path, project: Path, tmp_path: Path
) -> None:
    config = configure(factory_dir, project)

    def stop(call: object) -> str:
        writer({"pager.py": GOOD})(call)  # type: ignore[arg-type]
        raise KeyboardInterrupt

    with pytest.raises(EngineStopped) as info:
        build(config, tmp_path, stop)
    assert info.value.status is Status.INTERRUPTED
    partial = info.value.outcome
    assert [c.name for c in partial.checks] == ["baseline tests"]
    done = '{"route": "review", "summary": "done", "outputs": [], "questions": []}'
    previous = PreviousWork(partial.branch, partial.worktree, partial.base_commit)
    first = build(config, tmp_path, writer({}, reply=done), previous=previous, seq=2)
    assert first.success and [c.name for c in first.checks] == ["gate tests (attempt 1)"]
    # The computer went down, so nothing about the work was recorded: the branch is found again.
    second = build(config, tmp_path, writer({}, reply=done), seq=3)
    assert second.success and second.branch == partial.branch
    assert [c.name for c in second.checks] == ["baseline tests", "gate tests (attempt 1)"]


def test_a_command_that_is_not_found_stops_the_run(
    factory_dir: Path, project: Path, tmp_path: Path
) -> None:
    python = f'"{sys._base_executable}"'.replace(chr(92), "/")
    config = configure(factory_dir, project, test_cmd=f"{python} -c 'raise SystemExit(127)'")
    with pytest.raises(EngineStopped) as info:
        build(config, tmp_path, writer({"pager.py": GOOD}))
    assert info.value.status is Status.PREFLIGHT_FAILED and "not found" in info.value.message


@pytest.mark.parametrize(
    ("log", "said"),
    [
        ("x\nFAILED tests/a.py::t - assert 0\n1 failed", "failed: FAILED tests/a.py::t - assert 0"),
        ("✖ adds (1ms)\n1 failed", "failed: ✖ adds (1ms)"),
        ("something\nended badly\n", "the tests ended with: ended badly"),
        ("", "the tests ended with: no output"),
    ],
)
def test_a_failed_gate_names_the_tests(log: str, said: str) -> None:
    assert engine.test_failures(log) == said
