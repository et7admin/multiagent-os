from __future__ import annotations

from pathlib import Path

import pytest

from multiagent_factory import engine as engine_mod
from multiagent_factory.changes import (
    added_lines,
    glob_to_regex,
    integrity_violations,
    is_protected,
    parse_name_status,
)
from multiagent_factory.config import FactoryConfig, load_config
from multiagent_factory.engine import BuiltinEngine, EngineRequest, Git, PreviousWork
from multiagent_factory.proc import ProcResult
from multiagent_factory.records import WorkItem
from multiagent_factory.statuses import FactoryError, Status
from tests.fakes import Call, FakeHarness, ScriptedRunner, stage_json
from tests.helpers import git, write_factory


@pytest.fixture
def repo(fresh_repo: Path) -> Path:
    """These tests create worktrees and branches, so each gets a private copy."""
    return fresh_repo


def make_request(
    config: FactoryConfig,
    harness: FakeHarness,
    tmp_path: Path,
    *,
    run_id: str = "run1",
    previous: PreviousWork | None = None,
    seq: int = 1,
) -> EngineRequest:
    run_dir = tmp_path / "runs" / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    return EngineRequest(
        run_id=run_id,
        run_dir=run_dir,
        seq=seq,
        config=config,
        stage=config.blueprint.stages["implement"],
        worker=config.workers["implementer"],
        skills=[config.skills["coding"]],
        harness=harness,  # type: ignore[arg-type]
        item=WorkItem(kind="request", title="add feature", body="add feature.txt"),
        prior=[],
        answers=[],
        goal="goal",
        previous=previous,
    )


def make_config(factory_dir: Path, repo: Path, **kwargs: object) -> FactoryConfig:
    return load_config(write_factory(factory_dir, repo, **kwargs))  # type: ignore[arg-type]


@pytest.fixture
def config(factory_dir: Path, repo: Path) -> FactoryConfig:
    return make_config(factory_dir, repo, max_attempts=2)


def writer(files: dict[str, str], reply: str | None = None):  # type: ignore[no-untyped-def]
    """A scripted implementer: writes ``files`` into its worktree, then answers."""

    def act(call: Call) -> str:
        for name, text in files.items():
            target = call.cwd / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
        return (
            reply
            if reply is not None
            else str(stage_json("review", "edited files")).replace("'", '"')
        )

    return act


def run(
    config: FactoryConfig, harness: FakeHarness, tmp_path: Path, **kw: object
) -> engine_mod.EngineOutcome:
    return BuiltinEngine(Git()).implement(make_request(config, harness, tmp_path, **kw))  # type: ignore[arg-type]


def nl(*lines: str) -> str:
    return chr(10).join(lines) + chr(10)


def test_success_commits_on_a_factory_branch_and_leaves_base_alone(
    config: FactoryConfig, repo: Path, tmp_path: Path
) -> None:
    base_before = git(repo, "rev-parse", "main").strip()
    # a NEW file under a protected glob is allowed
    files = {"feature.txt": "ok", "tests/test_new.py": nl("def test_n():", "    pass")}
    harness = FakeHarness("claude", [writer(files)])
    outcome = run(config, harness, tmp_path)
    assert outcome.success, outcome.detail
    assert outcome.branch == "factory/run1" and outcome.detail == "passed on attempt 1"
    assert git(repo, "rev-parse", "main").strip() == base_before
    assert git(repo, "rev-parse", "factory/run1").strip() == outcome.head_commit
    assert "feature.txt" in git(repo, "show", "--stat", "--format=", outcome.head_commit)
    assert outcome.checks[0].name == "baseline tests" and outcome.checks[0].exit_code == 1
    assert outcome.checks[-1].name == "gate tests (attempt 1)" and outcome.checks[-1].exit_code == 0
    call = harness.calls[0]
    assert call.writable is True and call.cwd == tmp_path / "runs" / "run1" / "worktree"
    assert "Skill text for coding" in call.prompt
    assert git(repo, "status", "--porcelain").strip() == ""


def test_the_gate_rejects_each_kind_of_cheating_and_feeds_the_reason_back(
    factory_dir: Path, repo: Path, tmp_path: Path
) -> None:
    """One worktree: empty diff, protected file, skip marker, red tests, no answer, green."""
    config = make_config(factory_dir, repo, max_attempts=6)
    protected_edit = writer(
        {"feature.txt": "ok", "tests/test_basic.py": nl("def test_ok():", "    pass")}
    )
    harness = FakeHarness(
        "claude",
        [
            lambda c: stage_json("review"),  # 1: changed nothing
            protected_edit,  # 2: edits a pre-existing protected file
            writer(  # 3: reverts the protected edit (the check is cumulative) but adds a marker
                {
                    "feature.txt": "ok",
                    "tests/test_basic.py": nl("def test_ok():", "    assert True"),
                    "extra.py": "import os  # noqa" + chr(10),
                }
            ),
            writer({"feature.txt": "broken", "extra.py": "import os" + chr(10)}),  # 4: red tests
            writer({"feature.txt": "ok"}, reply="I ran out of time"),  # 5: did not finish
            lambda c: stage_json("review", "finished"),  # 6: green
        ],
    )
    outcome = run(config, harness, tmp_path)
    assert outcome.success and outcome.detail == "passed on attempt 6"
    prompts = [c.prompt for c in harness.calls]
    assert "Previous attempt" not in prompts[0]
    assert "empty_diff" in prompts[1]
    assert "protected_path" in prompts[2] and "tests/test_basic.py" in prompts[2]
    assert "skip_marker" in prompts[3] and "# noqa" in prompts[3]
    assert "failed the test gate" in prompts[4] and "FAIL: feature.txt says broken" in prompts[4]
    assert "could not be read" in prompts[5]
    rules = [c for c in outcome.checks if c.name.startswith("change rules")]
    assert [c.name for c in rules] == [f"change rules (attempt {n})" for n in (1, 2, 3, 5)]
    gates = [c for c in outcome.checks if c.name.startswith("gate tests")]
    assert [(c.name, c.exit_code) for c in gates] == [
        ("gate tests (attempt 4)", 1),
        ("gate tests (attempt 6)", 0),
    ]
    assert outcome.summary == "finished"


def test_empty_diff_on_every_attempt_fails_the_gate(config: FactoryConfig, tmp_path: Path) -> None:
    harness = FakeHarness("claude", [lambda c: stage_json("review")] * 2)
    outcome = run(config, harness, tmp_path)
    assert not outcome.success
    assert outcome.detail == "empty_diff after 2 attempts (the attempt changed nothing)"
    assert len(harness.calls) == 2


def test_red_tests_exhaust_attempts_and_feedback_is_the_last_8kb(
    factory_dir: Path, repo: Path, tmp_path: Path
) -> None:
    noisy = nl(
        "import pathlib, sys",
        "sys.exit(0) if not pathlib.Path('feature.txt').exists() else None",
        "print('EARLY-MARKER')",
        "print('x' * 20000)",
        "print('LATE-MARKER')",
        "sys.exit(1)",
    )
    (repo / "run_tests.py").write_text(noisy, encoding="utf-8")
    git(repo, "commit", "-qam", "noisy gate")
    config = make_config(factory_dir, repo, max_attempts=2)
    harness = FakeHarness("claude", [writer({"feature.txt": "a"}), writer({"feature.txt": "b"})])
    outcome = run(config, harness, tmp_path)
    assert not outcome.success and outcome.detail.startswith("gate_failed after 2 attempts (")
    assert [c.exit_code for c in outcome.checks if c.name.startswith("gate")] == [1, 1]
    retry = harness.calls[1].prompt
    assert "LATE-MARKER" in retry and "EARLY-MARKER" not in retry
    assert "earlier output omitted" in retry


def test_harness_crash_and_timeout_are_worker_failed(config: FactoryConfig, tmp_path: Path) -> None:
    crashed = ProcResult(exit_code=2, stdout="", stderr="kaput", duration=0.1)
    with pytest.raises(FactoryError) as info:
        run(config, FakeHarness("claude", [crashed]), tmp_path)
    assert info.value.status is Status.WORKER_FAILED and "kaput" in info.value.message
    timed_out = ProcResult(exit_code=-1, stdout="", stderr="", duration=9, timed_out=True)
    with pytest.raises(FactoryError) as info2:
        run(config, FakeHarness("claude", [timed_out]), tmp_path, run_id="run2")
    assert info2.value.status is Status.WORKER_FAILED and "timed out" in info2.value.message


def test_unstartable_test_command_is_preflight_failed(
    factory_dir: Path, repo: Path, tmp_path: Path
) -> None:
    cfg = make_config(factory_dir, repo, test_cmd="no-such-test-runner-xyz --flag")
    with pytest.raises(FactoryError) as info:
        run(cfg, FakeHarness("claude", [writer({"feature.txt": "ok"})]), tmp_path)
    assert (
        info.value.status is Status.PREFLIGHT_FAILED and "cannot be started" in info.value.message
    )


def test_unknown_base_branch_is_preflight_failed(
    factory_dir: Path, repo: Path, tmp_path: Path
) -> None:
    path = write_factory(factory_dir, repo)
    path.write_text(
        path.read_text(encoding="utf-8").replace('base_branch = "main"', 'base_branch = "nope"'),
        encoding="utf-8",
    )
    with pytest.raises(FactoryError) as info:
        run(load_config(path), FakeHarness("claude", []), tmp_path)
    assert info.value.status is Status.PREFLIGHT_FAILED


def test_second_visit_continues_on_the_same_worktree(
    config: FactoryConfig, repo: Path, tmp_path: Path
) -> None:
    first = run(config, FakeHarness("claude", [writer({"feature.txt": "ok"})]), tmp_path, seq=1)
    prev = PreviousWork(first.branch, first.worktree, first.base_commit)
    second = run(
        config, FakeHarness("claude", [writer({"more.txt": "x"})]), tmp_path, previous=prev, seq=4
    )
    assert (
        second.success and second.branch == first.branch and second.head_commit != first.head_commit
    )
    assert not any(c.name == "baseline tests" for c in second.checks)
    assert git(repo, "rev-list", "--count", f"main..{second.branch}").strip() == "1"


def test_commit_falls_back_to_a_neutral_identity_only_when_git_has_none(tmp_path: Path) -> None:
    (tmp_path / ".git").write_text("")
    ident_error = ProcResult(128, "", "fatal: unable to auto-detect email address", 0.0)
    ok = ProcResult(0, "", "", 0.0)
    staged = ProcResult(1, "", "", 0.0)  # "git diff --cached --quiet" exits 1 when it finds any
    runner = ScriptedRunner(
        [ProcResult(0, "factory/x\n", "", 0.0), ok, ok, ok, ok, ok, staged, ident_error, ok]
    )
    engine = BuiltinEngine(Git(runner, which=lambda _: "git"), runner)
    engine._commit(
        tmp_path, "message", "factory/x", "base"
    )  # exercising the private helper keeps this test fast
    commit_calls = [c["argv"] for c in runner.calls if "commit" in c["argv"]]
    assert "user.email=factory@example.invalid" in commit_calls[1]
    assert "user.email=factory@example.invalid" not in commit_calls[0]


def test_commit_does_nothing_when_the_tree_is_clean(tmp_path: Path) -> None:
    (tmp_path / ".git").write_text("")
    runner = ScriptedRunner([ProcResult(0, "", "", 0.0)] * 8)
    BuiltinEngine(Git(runner, which=lambda _: "git"), runner)._commit(tmp_path, "m", "b", "base")
    assert not [c for c in runner.calls if "commit" in c["argv"]]


# ----------------------------------------------------------------------- pure helpers


@pytest.mark.parametrize(
    ("pattern", "path", "expected"),
    [
        ("tests/**", "tests/a.py", True),
        ("tests/**", "tests/deep/b.py", True),
        ("tests/**", "src/tests/a.py", False),
        ("tests/**", "tests", False),
        ("**/conftest.py", "conftest.py", True),
        ("**/conftest.py", "a/b/conftest.py", True),
        ("**/conftest.py", "a/conftest.pyc", False),
        (".github/**", ".github/workflows/ci.yml", True),
        ("*.lock", "poetry.lock", True),
        ("*.lock", "sub/poetry.lock", False),
        ("a?c.txt", "abc.txt", True),
        ("a?c.txt", "a/c.txt", False),
        ("docs/*.md", "docs/x.md", True),
        ("docs/*.md", "docs/sub/x.md", False),
    ],
)
def test_glob_matching(pattern: str, path: str, expected: bool) -> None:
    assert bool(glob_to_regex(pattern).match(path)) is expected


def test_is_protected_normalises_windows_separators() -> None:
    assert is_protected(chr(92).join(["tests", "x.py"]), ["tests/**"])
    assert not is_protected("src/x.py", ["tests/**"])


def test_parse_name_status_and_added_lines() -> None:
    raw = "M\0src/a.py\0A\0new file.txt\0D\0old.py\0"
    assert parse_name_status(raw) == [("M", "src/a.py"), ("A", "new file.txt"), ("D", "old.py")]
    diff = nl(
        "diff --git a/x.py b/x.py",
        "--- a/x.py",
        "+++ b/x.py",
        "@@ -1 +1,2 @@",
        "-old",
        "+new",
        "+# noqa",
    )
    assert added_lines(diff) == [("x.py", "new"), ("x.py", "# noqa")]


def test_integrity_rules_in_isolation() -> None:
    assert integrity_violations([], [], ["tests/**"])[0].startswith("empty_diff")
    found = integrity_violations(
        [("M", "tests/a.py"), ("D", "tests/b.py"), ("A", "tests/c.py"), ("M", "src/x.py")],
        [
            ("src/x.py", "@pytest.mark.skip"),
            ("src/x.py", "fine"),
            ("src/y.py", "x = 1  # type: ignore"),
        ],
        ["tests/**"],
    )
    kinds = [v.split(":")[0] for v in found]
    assert kinds.count("protected_path") == 2 and kinds.count("skip_marker") == 2
    assert not any("tests/c.py" in v for v in found)
