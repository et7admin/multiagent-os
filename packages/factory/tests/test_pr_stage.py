from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest

from multiagent_factory.contract import render_checks
from multiagent_factory.github import PullRequest
from multiagent_factory.records import CheckRecord
from multiagent_factory.runner import RunOptions, WorkRequest, build_pr_body, push_argv
from multiagent_factory.statuses import Status
from tests.fakes import FakeEngine, FakeGitHub, passing_outcome, stage_json
from tests.helpers import DEFAULT_STAGES, git, work_branch_sha
from tests.rig import Rig, commit_branch, make_rig

REQ = WorkRequest(request="add f.txt")
SEED_ORIGIN: list[Path] = []
BRANCH = "factory/work"


@pytest.fixture
def repo(fresh_repo: Path) -> Path:
    return fresh_repo


@pytest.fixture(autouse=True)
def _seed_origin_path(seed_origin: Path) -> None:
    SEED_ORIGIN[:] = [seed_origin]


def add_origin(repo: Path, url: Path) -> None:
    """Point ``origin`` at ``url`` by editing .git/config directly (no git process needed)."""
    with (repo / ".git" / "config").open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(
            f'[remote "origin"]\n\turl = {url.as_posix()}\n\tfetch = +refs/heads/*:refs/remotes/origin/*\n'
        )


def origin_for(repo: Path, tmp_path: Path) -> Path:
    """A private bare origin that already has main (copied from a session-wide seed)."""
    origin = tmp_path / "origin.git"
    shutil.copytree(SEED_ORIGIN[0], origin)
    add_origin(repo, origin)
    return origin


def make_pr_rig(
    factory_dir: Path,
    repo: Path,
    *,
    gh: FakeGitHub | None = None,
    branch: str = BRANCH,
    **kwargs: object,
) -> Rig:
    sha = (
        commit_branch(repo, branch, {"f.txt": "hello\n"})
        if branch != "main"
        else work_branch_sha(repo)
    )
    return make_rig(
        factory_dir,
        repo,
        stages=DEFAULT_STAGES,
        gh=gh,
        engine=FakeEngine([passing_outcome(branch=branch, head_commit=sha)]),
        claude=[stage_json("implement", "small"), stage_json("", "handoff report")],
        codex=[stage_json("pr", "no findings")],
        **kwargs,  # type: ignore[arg-type]
    )


def origin_branches(origin: Path) -> set[str]:
    return {
        line.strip().lstrip("* ")
        for line in git(origin, "branch", "--format=%(refname:short)").splitlines()
    }


def test_without_publish_nothing_leaves_the_machine(
    factory_dir: Path, repo: Path, tmp_path: Path
) -> None:
    origin = origin_for(repo, tmp_path)
    gh = FakeGitHub(fail={"find_pr", "create_draft_pr", "update_pr_body", "comment"})
    rig = make_pr_rig(factory_dir, repo, gh=gh)
    outcome = rig.runner.start(REQ, RunOptions())
    assert outcome.status is Status.WAITING_ON_HUMAN and outcome.exit_code == 10
    assert "nothing was pushed" in outcome.message and "git diff" in outcome.next_steps[0]
    assert origin_branches(origin) == {"main"}
    assert [
        n for n in gh.names() if n in {"find_pr", "create_draft_pr", "update_pr_body", "comment"}
    ] == []
    state = rig.store.load("run-1")
    assert state.pause is not None and state.pause.kind == "publish" and state.pr_url == ""
    assert (
        (rig.store.run_dir("run-1") / "pr-body.md")
        .read_text(encoding="utf-8")
        .startswith("## What was asked")
    )
    assert git(repo, "rev-parse", "--verify", BRANCH).strip()  # the branch exists locally


def test_with_publish_pushes_the_branch_and_opens_a_labelled_draft_pr(
    factory_dir: Path, repo: Path, tmp_path: Path
) -> None:
    origin = origin_for(repo, tmp_path)
    main_before = git(origin, "rev-parse", "main").strip()
    gh = FakeGitHub()
    rig = make_pr_rig(factory_dir, repo, gh=gh)
    outcome = rig.runner.start(REQ, RunOptions(publish=True))
    assert outcome.status is Status.HANDED_OFF, outcome.message
    assert origin_branches(origin) == {"main", BRANCH}
    assert (
        git(origin, "rev-parse", "main").strip() == main_before
    )  # the base branch is never pushed
    created = [c for c in gh.calls if c[0] == "create_draft_pr"]
    assert len(created) == 1
    _, (repo_name, base, head, title, body, label) = created[0]
    assert (repo_name, base, head, label) == ("acme/webapp", "main", BRANCH, "factory:test")
    assert title == "add f.txt"
    state = rig.store.load("run-1")
    assert state.pr_url == "https://github.com/acme/webapp/pull/7"
    assert "gh pr merge" not in str(body)


def test_publish_true_in_config_is_enough(factory_dir: Path, seed_repo: Path) -> None:
    rig = make_pr_rig(factory_dir, seed_repo, publish=True, fake_push=True)
    assert rig.runner.start(REQ, RunOptions()).status is Status.HANDED_OFF
    assert rig.git_runner is not None and rig.git_runner.pushes == [push_argv(BRANCH)]


def test_resume_with_publish_completes_the_pr_stage_once(
    factory_dir: Path, repo: Path, tmp_path: Path
) -> None:
    origin = origin_for(repo, tmp_path)
    rig = make_pr_rig(factory_dir, repo)
    assert rig.runner.start(REQ, RunOptions()).status is Status.WAITING_ON_HUMAN
    still = rig.runner.resume("run-1", "yes", RunOptions())
    assert still.status is Status.WAITING_ON_HUMAN and BRANCH not in origin_branches(origin)
    outcome = rig.runner.resume("run-1", "publish", RunOptions(publish=True))
    assert outcome.status is Status.HANDED_OFF
    state = rig.store.load("run-1")
    assert state.visits["pr"] == 1 and BRANCH in origin_branches(origin) and state.pause is None


def test_existing_pr_gets_its_body_updated_instead(factory_dir: Path, seed_repo: Path) -> None:
    gh = FakeGitHub(existing_pr=PullRequest(5, "https://github.com/acme/webapp/pull/5"))
    rig = make_pr_rig(factory_dir, seed_repo, gh=gh, fake_push=True)
    assert rig.runner.start(REQ, RunOptions(publish=True)).status is Status.HANDED_OFF
    assert "create_draft_pr" not in gh.names() and "update_pr_body" in gh.names()
    assert rig.store.load("run-1").pr_url.endswith("/pull/5")


def test_push_failure_is_publish_failed_and_retryable(
    factory_dir: Path, repo: Path, tmp_path: Path
) -> None:
    add_origin(repo, tmp_path / "does-not-exist.git")
    rig = make_pr_rig(factory_dir, repo)
    outcome = rig.runner.start(REQ, RunOptions(publish=True))
    assert outcome.status is Status.PUBLISH_FAILED and outcome.exit_code == 60
    assert "cannot compare 'main' with origin" in outcome.message
    assert rig.gh.names().count("create_draft_pr") == 0
    state = rig.store.load("run-1")
    assert (
        state.status == "publish_failed"
        and state.pause is not None
        and state.pause.kind == "publish"
    )
    origin = tmp_path / "does-not-exist.git"
    git(tmp_path, "init", "--bare", "-q", str(origin))
    git(repo, "push", "-q", "origin", "main")
    retried = rig.runner.resume("run-1", "retry", RunOptions(publish=True))
    assert retried.status is Status.HANDED_OFF and BRANCH in origin_branches(origin)


def test_rejected_push_is_publish_failed(factory_dir: Path, repo: Path, tmp_path: Path) -> None:
    origin = origin_for(repo, tmp_path)
    git(origin, "update-ref", "refs/heads/factory", "main")  # blocks creating factory/work
    outcome = make_pr_rig(factory_dir, repo).runner.start(REQ, RunOptions(publish=True))
    assert outcome.status is Status.PUBLISH_FAILED and "git push failed" in outcome.message


def test_unpushed_base_commits_block_publishing_until_pushed(
    factory_dir: Path, repo: Path, tmp_path: Path
) -> None:
    origin = origin_for(repo, tmp_path)
    (repo / "private.txt").write_text("not reviewed\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "local settings")
    base = git(repo, "rev-parse", "main").strip()
    git(repo, "checkout", "-q", "-b", "factory/new")
    (repo / "g.txt").write_text("work\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "the work")
    head = git(repo, "rev-parse", "HEAD").strip()
    git(repo, "checkout", "-q", "main")
    outcome_ = passing_outcome(branch="factory/new", base_commit=base, head_commit=head)
    rig = make_rig(
        factory_dir,
        repo,
        stages=DEFAULT_STAGES,
        engine=FakeEngine([outcome_]),
        claude=[stage_json("implement"), stage_json("", "report")],
        codex=[stage_json("pr")],
    )
    # Pausing before publishing still works, and the refusal comes before any push.
    assert rig.runner.start(REQ, RunOptions()).status is Status.WAITING_ON_HUMAN
    said_no = rig.runner.resume("run-1", "No, do not publish", RunOptions(publish=True))
    assert said_no.status is Status.PREFLIGHT_FAILED and "nothing was published" in said_no.message
    assert rig.store.load("run-1").status == "waiting_on_human"
    blocked = rig.runner.resume("run-1", "publish", RunOptions(publish=True))
    assert blocked.status is Status.PUBLISH_FAILED
    assert "local settings" in blocked.message and "the work" not in blocked.message
    assert origin_branches(origin) == {"main"} and "create_draft_pr" not in rig.gh.names()
    git(repo, "push", "-q", "origin", "main")
    done = rig.runner.resume("run-1", "publish", RunOptions(publish=True))
    assert done.status is Status.HANDED_OFF, done.message
    assert origin_branches(origin) == {"main", "factory/new"}


def test_later_stages_see_the_checks_the_factory_recorded(factory_dir: Path, repo: Path) -> None:
    rig = make_pr_rig(factory_dir, repo)
    rig.runner.start(REQ, RunOptions())
    intake = rig.harnesses("claude").calls[0].prompt
    review = rig.harnesses("codex").calls[0].prompt
    assert "# Checks the factory ran" not in intake
    assert "- gate tests (attempt 1): `pytest` -> exit code 0" in review
    assert "Output of" not in review  # this fake check kept no log


def test_check_output_is_quoted_as_data_and_clipped() -> None:
    checks = [CheckRecord("baseline", "t", 0, 0.1), CheckRecord("gate", "t", 1, 0.1, "g.txt")]
    text = render_checks(checks, "x" * 9000 + "THE END")
    assert "- gate: `t` -> exit code 1" in text and "Output of 'gate':" in text
    assert '<untrusted id="' in text and "THE END" in text and len(text) < 5000
    assert render_checks([]) == ""


def test_pr_creation_failure_is_publish_failed(factory_dir: Path, seed_repo: Path) -> None:
    rig = make_pr_rig(
        factory_dir, seed_repo, gh=FakeGitHub(fail={"create_draft_pr"}), fake_push=True
    )
    outcome = rig.runner.start(REQ, RunOptions(publish=True))
    assert outcome.status is Status.PUBLISH_FAILED and "PR step failed" in outcome.message
    assert rig.git_runner is not None and len(rig.git_runner.pushes) == 1  # pushed, PR step failed


def test_the_base_branch_is_never_published(factory_dir: Path, repo: Path, tmp_path: Path) -> None:
    origin = origin_for(repo, tmp_path)
    rig = make_pr_rig(factory_dir, repo, branch="main")
    outcome = rig.runner.start(REQ, RunOptions(publish=True))
    assert (
        outcome.status is Status.PUBLISH_FAILED
        and "refusing to publish the base branch" in outcome.message
    )
    assert origin_branches(origin) == {"main"} and rig.gh.names().count("create_draft_pr") == 0


def test_publishing_needs_an_origin_remote(factory_dir: Path, repo: Path) -> None:
    rig = make_pr_rig(factory_dir, repo)
    outcome = rig.runner.start(REQ, RunOptions(publish=True))
    assert outcome.status is Status.PREFLIGHT_FAILED and "no 'origin' remote" in outcome.message


def test_push_command_never_forces() -> None:
    argv = push_argv("factory/x")
    assert argv[:3] == ["push", "-u", "origin"]
    assert argv[-1] == "refs/heads/factory/x:refs/heads/factory/x"
    assert not any(
        a in {"-f", "--force", "--force-with-lease", "--mirror", "--delete"} or a.startswith("+")
        for a in argv
    )


def test_package_source_never_forces_merges_or_uses_a_shell() -> None:
    root = Path(__file__).resolve().parents[1] / "multiagent_factory"
    banned = [
        r"--force",
        r"--force-with-lease",
        r"shell\s*=\s*True",
        r"""["']merge["']""",
        r"pr\s+merge",
        r"os\.system",
    ]
    for file in root.rglob("*.py"):
        text = file.read_text(encoding="utf-8")
        for pattern in banned:
            assert not re.search(pattern, text), f"{file.name} matches {pattern}"
    assert "shell=False" in (root / "proc.py").read_text(encoding="utf-8")


def test_pr_body_sections_checks_review_and_not_verified(
    factory_dir: Path, repo: Path, tmp_path: Path
) -> None:
    origin_for(repo, tmp_path)
    rig = make_pr_rig(factory_dir, repo)
    rig.runner.start(REQ, RunOptions())
    state = rig.store.load("run-1")
    body = build_pr_body(state, rig.config)
    for heading in [
        "## What was asked",
        "## What the builder says",
        "## Open questions",
        "## Checks the factory ran",
        "## Review verdict",
        "## Not verified",
    ]:
        assert heading in body
    assert "| gate tests (attempt 1) | `pytest` | 0 |" in body and "the factory ran passed" in body
    assert "review (codex) -> pr: no findings" in body
    assert "CI on GitHub" in body and "never merges" in body


def test_pr_body_is_honest_about_failures_and_missing_review(factory_dir: Path, repo: Path) -> None:
    rig = make_pr_rig(factory_dir, repo)
    from datetime import UTC, datetime

    from multiagent_factory.records import RunState, WorkItem, iso

    now = iso(datetime(2026, 1, 1, tzinfo=UTC))
    handmade = RunState(
        run_id="r",
        factory="f",
        status="running",
        created_at=now,
        updated_at=now,
        work_item=WorkItem(kind="issue", title="T", body="b", number=9),
        checks=[CheckRecord("gate tests", "pytest", 3, 1.0)],
        not_verified=["kit record unreadable"],
    )
    body = build_pr_body(handmade, rig.config)
    assert "Refs #9" in body and "No independent review result is recorded" in body
    assert (
        "The last check had a non-zero exit code: gate tests" in body
        and "kit record unreadable" in body
    )
    assert "No independent review ran." in body


def test_pr_stage_requires_an_implemented_branch(factory_dir: Path, repo: Path) -> None:
    rig = make_rig(
        factory_dir,
        repo,
        stages=DEFAULT_STAGES,
        engine=FakeEngine([passing_outcome(branch="")]),
        claude=[stage_json("implement")],
        codex=[stage_json("pr")],
    )
    outcome = rig.runner.start(REQ, RunOptions())
    assert outcome.status is Status.PUBLISH_FAILED and "no implemented branch" in outcome.message
