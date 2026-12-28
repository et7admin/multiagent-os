"""What was tested, reviewed, shown to a person and pushed must be one and the same change."""

from __future__ import annotations

import dataclasses
import json
import subprocess
import sys
from pathlib import Path

import pytest

from multiagent_factory import changes
from multiagent_factory.config import FactoryConfig, load_config
from multiagent_factory.engine import BuiltinEngine, Git
from multiagent_factory.outgoing import looks_secret
from multiagent_factory.proc import ProcResult, run_process
from multiagent_factory.records import CheckRecord
from multiagent_factory.runner import RunOptions, WorkRequest, build_pr_body
from multiagent_factory.statuses import Status
from multiagent_factory.testrun import Command, agent_env, clean_env, use_the_copy
from tests.fakes import Call, FakeEngine, FakeGitHub, FakeHarness, passing_outcome, stage_json
from tests.helpers import DEFAULT_STAGES, git, write_factory
from tests.rig import NO_PR_STAGES, commit_branch, make_rig
from tests.test_engine_builtin import make_request, writer
from tests.test_runner import ISSUE

GOOD = "def one():\n    return 1\n"
TESTS = "from thing import one\n\n\ndef test_one():\n    assert one() == 1\n"
PYTEST = f'"{sys.executable}" -m pytest -q -p no:cacheprovider'
FAKE_KEY = "ghp_" + "a1B2" * 9


@pytest.fixture
def project(fresh_repo: Path, factory_dir: Path) -> FactoryConfig:
    (fresh_repo / "thing.py").write_text(GOOD)
    (fresh_repo / "tests" / "test_thing.py").write_text(TESTS)
    git(fresh_repo, "add", "-A")
    git(fresh_repo, "commit", "-q", "-m", "thing")
    return load_config(write_factory(factory_dir, fresh_repo, max_attempts=2, test_cmd=PYTEST))


def test_a_rejected_key_is_not_in_the_history_that_is_pushed(
    project: FactoryConfig, tmp_path: Path
) -> None:
    steps = [writer({"new.py": f"KEY = '{FAKE_KEY}'\n"}), writer({"new.py": "KEY = None\n"})]
    outcome = BuiltinEngine(Git()).implement(
        make_request(project, FakeHarness("claude", steps), tmp_path)
    )
    assert outcome.success, outcome.detail
    repo = project.repo_path
    assert git(repo, "rev-list", "--count", f"main..{outcome.branch}").strip() == "1"
    assert FAKE_KEY not in git(repo, "log", "-p", f"main..{outcome.branch}")


def test_work_on_another_branch_still_ends_up_on_the_runs_branch(
    project: FactoryConfig, tmp_path: Path
) -> None:
    def wanders(call: Call) -> str:
        reply = writer({"new.py": "A = 1\n"})(call)
        git(call.cwd, "checkout", "-q", "-b", "my-own")
        git(call.cwd, "add", "-A")
        git(call.cwd, "commit", "-q", "-m", "mine")
        return reply

    outcome = BuiltinEngine(Git()).implement(
        make_request(project, FakeHarness("claude", [wanders]), tmp_path)
    )
    assert outcome.success, outcome.detail
    head = git(project.repo_path, "rev-parse", f"refs/heads/{outcome.branch}").strip()
    assert head == outcome.head_commit
    assert "new.py" in git(project.repo_path, "show", "--stat", head)


def test_a_reviewer_that_commits_changes_nothing(factory_dir: Path, fresh_repo: Path) -> None:
    sha = commit_branch(fresh_repo, "factory/w", {"f.txt": "hello\n"})
    tree = fresh_repo.parent / "tree"
    git(fresh_repo, "worktree", "add", "-q", str(tree), "factory/w")

    def meddles(call: Call) -> dict[str, object]:
        (tree / "f.txt").write_text("changed by the reviewer\n")
        git(tree, "commit", "-qam", "sneaky")
        return stage_json("handoff", "fine")

    done = passing_outcome(branch="factory/w", head_commit=sha, worktree=str(tree))
    rig = make_rig(
        factory_dir,
        fresh_repo,
        stages=NO_PR_STAGES,
        engine=FakeEngine([done]),
        claude=[stage_json("implement"), stage_json("end")],
        codex=[meddles],
    )
    outcome = rig.runner.start(WorkRequest(request="x"), RunOptions())
    assert outcome.status is Status.HANDED_OFF, outcome.message
    assert git(fresh_repo, "rev-parse", "refs/heads/factory/w").strip() == sha
    assert (tree / "f.txt").read_text() == "hello\n"


def test_an_empty_change_is_never_reviewed(factory_dir: Path, repo: Path) -> None:
    rig = make_rig(
        factory_dir,
        repo,
        stages=DEFAULT_STAGES,
        engine=FakeEngine([passing_outcome(branch="main")]),
        claude=[stage_json("implement")],
    )
    outcome = rig.runner.start(WorkRequest(request="x"), RunOptions())
    assert outcome.status is Status.IMPLEMENT_FAILED and "no change to review" in outcome.message


def test_settings_found_from_the_current_folder_have_full_paths(
    project: FactoryConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(project.root)
    assert load_config(Path("factory.toml")).root.is_absolute()


def test_packages_linked_to_the_checkout_are_tested_from_the_copy(tmp_path: Path) -> None:
    repo, copy = tmp_path / "repo", tmp_path / "copy"
    for root in (repo, copy):
        (root / "packages" / "a" / "src").mkdir(parents=True)
    linked = repo / "packages" / "a" / "src"

    def answers(argv: list[str], **kw: object) -> ProcResult:
        return ProcResult(0, json.dumps([str(tmp_path / "lib"), str(linked)]) + "\n", "", 0.0)

    ready = use_the_copy(
        Command([sys.executable, "-m", "pytest"], {"PYTHONPATH": str(copy)}),
        repo=repo,
        cwd=copy,
        runner=answers,  # type: ignore[arg-type]
    )
    first = str(copy / "packages" / "a" / "src")
    assert ready.env["PYTHONPATH"].startswith(first) and str(linked) not in ready.env["PYTHONPATH"]
    real = use_the_copy(Command([sys.executable], {}), repo=repo, cwd=copy, runner=run_process)
    assert real.env["PYTHONPATH"] == ""


def test_a_workflow_that_would_run_on_push_is_refused() -> None:
    found = changes.test_setup_violations(
        [("A", ".github/workflows/x.yml")],
        test_cmd="pytest",
        base="a",
        head="b",
        read=lambda commit, path: None,
    )
    assert "would run on GitHub as soon as it is pushed" in found[0]


def test_changed_tests_are_named_for_the_person_who_reads_the_draft() -> None:
    note = changes.changed_tests_note(
        [("M", "src/a.test.ts"), ("A", "tests/test_new.py"), ("M", "b.py")]
    )
    assert "src/a.test.ts" in note and "test_new" not in note and "b.py" not in note


def test_only_the_factorys_own_test_run_counts(factory_dir: Path, repo: Path) -> None:
    rig = make_rig(factory_dir, repo, claude=[stage_json("end")])
    rig.runner.start(WorkRequest(request="x"), RunOptions())
    state = rig.store.load("run-1")
    state.checks = [CheckRecord("gate tests (kit attempt 1)", "pytest", 0, 0.1, "")]
    assert "no test result" in build_pr_body(state, rig.config)


@pytest.mark.parametrize(
    "word", ["task-list-for-everybody-in-room-12", "disk-usage-report-2026-12"]
)
def test_ordinary_names_are_not_keys(word: str) -> None:
    assert not looks_secret(word) and looks_secret("sk-ant-" + "a1" * 15)


def test_no_to_a_strangers_issue_builds_nothing(factory_dir: Path, repo: Path) -> None:
    issue = dataclasses.replace(ISSUE, author="eve", author_trusted=False)
    rig = make_rig(
        factory_dir,
        repo,
        gh=FakeGitHub(issues={42: issue}),
        engine=FakeEngine([]),
        claude=[stage_json("spec"), stage_json("", "s", {"spec": "x"}), stage_json("implement")],
    )
    rig.runner.start(WorkRequest(issue=42), RunOptions(post=True))
    outcome = rig.runner.resume("run-1", "No. Cancel this. Do not build anything.", RunOptions())
    assert outcome.status is Status.WAITING_ON_HUMAN
    assert isinstance(rig.runner.engine, FakeEngine) and rig.runner.engine.requests == []


def test_git_forgets_its_saved_sign_in(tmp_path: Path) -> None:
    helper = "!f() { echo username=u; echo password=saved-pass; }; f"
    (tmp_path / "gitconfig").write_text(f'[credential]\n\thelper = "{helper}"\n')
    for made in (clean_env(), agent_env()):
        env = {**made, "GIT_CONFIG_GLOBAL": str(tmp_path / "gitconfig"), "GIT_ASKPASS": "echo"}
        found = subprocess.run(
            ["git", "credential", "fill"],
            input="protocol=https\nhost=example.invalid\n\n",
            env=env,
            cwd=tmp_path,
            capture_output=True,
            text=True,
            check=False,
        )
        assert "saved-pass" not in found.stdout
