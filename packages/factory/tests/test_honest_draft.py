"""Ordinary projects and settings in which a pass, a push or a draft could mislead."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from multiagent_factory import changes
from multiagent_factory.doctor import _node_setup
from multiagent_factory.engine import Git
from multiagent_factory.outgoing import inert, local_secrets, redact
from multiagent_factory.records import Answer
from multiagent_factory.runner import (
    RunOptions,
    WorkRequest,
    _approves_build,
    build_pr_body,
    push_argv,
)
from multiagent_factory.statuses import Status
from multiagent_factory.testrun import (
    _in_the_copy,
    _missing_script,
    _python_of,
    linked_packages,
    passed_tests,
    skipped_tests,
)
from tests.fakes import FakeEngine, stage_json
from tests.helpers import git
from tests.rig import make_rig
from tests.test_runner import branch_outcome


def link(target: Path, at: Path) -> None:
    """A folder link that needs no special rights on Windows."""
    at.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(at), str(target)], check=True)
    else:
        at.symlink_to(target, target_is_directory=True)


def test_node_packages_that_lead_back_to_the_checkout_are_found(tmp_path: Path) -> None:
    repo, copy = tmp_path / "repo", tmp_path / "repo" / ".factory" / "run" / "fresh"
    for folder in (repo / "packages" / "price", repo / "node_modules" / "left-pad", copy):
        folder.mkdir(parents=True)
    assert linked_packages(copy, repo) == []
    link(repo / "packages" / "price", repo / "node_modules" / "@shop" / "price")
    assert linked_packages(copy, repo) == ["@shop/price"]
    (copy / "node_modules" / "@shop" / "price").mkdir(parents=True)  # what setup_cmd makes
    assert linked_packages(copy, repo) == []


def test_python_folders_of_an_older_run_are_moved_too(tmp_path: Path) -> None:
    repo, copy = tmp_path / "repo", tmp_path / "copy"
    old = repo / ".factory" / "runs" / "one" / "worktree"
    for root in (old, copy):
        (root / "packages" / "a").mkdir(parents=True)
    (repo / ".git").mkdir()
    (old / ".git").write_text(f"gitdir: {repo / '.git' / 'worktrees' / 'one'}\n")
    assert _in_the_copy(old / "packages" / "a", repo, copy) == copy / "packages" / "a"
    assert _in_the_copy(tmp_path / "elsewhere", repo, copy) is None
    assert _python_of(["C:/Windows/py.exe", "-3.14", "-m", "pytest"]) == [
        "C:/Windows/py.exe",
        "-3.14",
    ]


def test_the_totals_of_several_packages_are_added_up() -> None:
    two = "==== 3 passed in 0.1s ====\n\n==== 2 passed, 1 skipped in 0.1s ====\n"
    assert passed_tests(two) == 5 and skipped_tests(two) == 1
    assert skipped_tests("Ran 4 tests in 0.1s\n\nOK (skipped=2)\n") == 2
    assert skipped_tests("Tests:       1 skipped, 7 passed, 8 total\n") == 1
    assert skipped_tests("# pass 2\n# skipped 3\n") == 3
    assert skipped_tests("we skipped nothing: 9 skipped rows\n2 passed in 0.1s\n") == 0


def test_workspace_commands_need_no_script_at_the_top(tmp_path: Path) -> None:
    (tmp_path / "package.json").write_text('{"workspaces": ["packages/*"]}')
    assert _missing_script(["npm", "test"], tmp_path)
    for flags in (["test", "--workspaces"], ["-r", "test"], ["test", "--workspace=a"]):
        assert _missing_script(["npm", *flags], tmp_path) is None


def test_the_setup_hint_fits_the_project(tmp_path: Path) -> None:
    package = tmp_path / "package.json"
    package.write_text('{"scripts": {"test": "node --test"}}')
    assert _node_setup(tmp_path) == ""
    package.write_text('{"devDependencies": {"vitest": "*"}}')
    assert _node_setup(tmp_path) == "npm install"
    (tmp_path / "package-lock.json").write_text("{}")
    assert _node_setup(tmp_path) == "npm ci"


def test_a_file_in_a_folder_named_like_a_standard_module_is_fine() -> None:
    def problems(*paths: str) -> list[str]:
        return changes.test_setup_violations(
            [("A", p) for p in paths], test_cmd="pytest", base="a", head="b", read=lambda *_: None
        )

    assert problems("platform/api.py", "site/build.py") == []
    assert problems("platform/__init__.py") and problems("src/json.py") and problems("pytest.py")


@pytest.mark.parametrize(
    "path", ["shop/tests.py", "test.js", "cart-test.js", "spec/cart_spec.rb", "a/CartTests.cs"]
)
def test_common_test_names_are_named_and_protected(path: str) -> None:
    assert path in changes.changed_tests_note([("M", path)])
    config = Path(__file__).parent.parent / "examples" / "single-repo" / "factory.toml"
    from multiagent_factory.config import load_config

    assert changes.is_protected(path, load_config(config).protected)


def test_env_values_are_read_the_way_programs_read_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(os, "environ", {})
    (tmp_path / ".env").write_text(
        'API_TOKEN="Zq81mmPLx0" # production\nDB_PASSWORD=hunter2x9 # short\nAPP_SECRET=a#b8cdefg\n'
    )
    assert set(local_secrets(tmp_path)) == {"Zq81mmPLx0", "hunter2x9", "a#b8cdefg"}
    known = local_secrets(tmp_path)
    assert changes.private_data([("a.py", 'pw = "hunter2x9"')], [], known)
    assert changes.private_data([], [("debug.log", "key Zq81mmPLx0".encode("utf-16"))], known)
    assert changes.private_data([], [("logo.png", b"\x89PNG\0\1\2")], known) == []


def test_logins_without_a_name_and_hidden_mentions_are_cleaned() -> None:
    assert "s3cretpw" not in redact("redis://:s3cretpw@host/0")
    assert "&#x40;" not in inert("&#x40;octocat")


def test_git_hooks_get_no_tokens(fresh_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MY_API_KEY", "made-up")
    hook = fresh_repo / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text('#!/bin/sh\necho "seen:$MY_API_KEY" > hook.txt\n', newline="\n")
    hook.chmod(0o755)
    (fresh_repo / "new.txt").write_text("x")
    Git().out(["add", "new.txt"], fresh_repo)
    Git().out(["commit", "-m", "x"], fresh_repo)
    assert (fresh_repo / "hook.txt").read_text().strip() == "seen:"


def test_a_push_never_takes_tags_along(fresh_repo: Path, tmp_path: Path) -> None:
    origin = tmp_path / "origin.git"
    git(tmp_path, "init", "-q", "--bare", str(origin))
    git(fresh_repo, "remote", "add", "origin", str(origin))
    git(fresh_repo, "config", "push.followTags", "true")
    git(fresh_repo, "tag", "-a", "v9-draft", "-m", "private")
    git(fresh_repo, "branch", "work")
    Git().out(push_argv("work"), fresh_repo)
    assert git(origin, "for-each-ref", "--format=%(refname)").split() == ["refs/heads/work"]


def test_yes_to_an_agents_question_does_not_start_a_strangers_build() -> None:
    assert not _approves_build(Answer("spec", "spec-review", "yes", "now"))
    assert _approves_build(Answer("spec", "spec-review", "Approved.", "now"))
    assert _approves_build(Answer("intake", "request", "yes", "now"))


def reviewed(factory_dir: Path, repo: Path, summary: str) -> tuple[object, str]:
    rig = make_rig(
        factory_dir,
        repo,
        claude=[stage_json("implement"), stage_json("end")],
        codex=[
            stage_json(
                "handoff",
                summary,
                outputs={"findings": "a.py:3 | major | loses rows", "merge_risk": "High"},
            )
        ],
        engine=FakeEngine([branch_outcome(repo)]),
    )
    outcome = rig.runner.start(WorkRequest(request="x"), RunOptions())
    assert outcome.run_id is not None
    return outcome.status, build_pr_body(rig.store.load(outcome.run_id), rig.config)


def test_the_draft_shows_what_the_reviewer_found(factory_dir: Path, repo: Path) -> None:
    _, body = reviewed(factory_dir, repo, "See the outputs.")
    verdict = body.split("## Review verdict")[1].split("## Open questions")[0]
    assert "a.py:3 | major | loses rows" in verdict and "**Merge risk**" in verdict


def test_a_review_that_says_nothing_is_refused(factory_dir: Path, repo: Path) -> None:
    status, _ = reviewed(factory_dir, repo, " ")
    assert status == Status.WORKER_OUTPUT_INVALID


def test_a_repository_without_labels_is_not_an_error() -> None:
    from multiagent_factory.github import GhCli
    from multiagent_factory.proc import ProcResult

    gh = GhCli(runner=lambda *a, **k: ProcResult(0, "", "", 0.0), which=lambda _: "gh")  # type: ignore[arg-type]
    assert gh.label_exists("a/b", "x") is False


def test_claude_gets_no_schema_version_because_it_refuses_one() -> None:
    from multiagent_factory import contract
    from multiagent_factory.harness import ClaudeHarness

    argv = ClaudeHarness().build_argv(
        "claude", schema=contract.load_schema("stage-result"), model=None, writable=False
    )
    sent = argv[argv.index("--json-schema") + 1]
    assert "$schema" not in sent and '"route"' in sent and "--strict-mcp-config" in argv
