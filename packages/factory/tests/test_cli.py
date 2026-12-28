from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from multiagent_factory.cli import Deps, main
from multiagent_factory.config import load_config
from multiagent_factory.doctor import environment_checks
from multiagent_factory.github import Issue
from multiagent_factory.proc import ProcResult
from tests.fakes import FakeEngine, FakeGitHub, FastGitRunner, passing_outcome, stage_json
from tests.helpers import WORK_FILES, git, write_factory
from tests.rig import Rig, commit_branch, make_rig

ISSUE = Issue(
    number=42,
    title="Add the thing",
    body="Please.",
    state="OPEN",
    labels=("factory:test",),
    author_trusted=True,
)


def deps_for(rig: Rig, **overrides: object) -> Deps:
    counter = iter(f"cli-{i}" for i in range(1, 50))
    base = Deps(
        harnesses=rig.harnesses,
        github=rig.gh,
        engine=rig.engine,
        run_id_factory=lambda: next(counter),
    )
    for key, value in overrides.items():
        setattr(base, key, value)
    return base


def run_cli(rig: Rig, *argv: str, **overrides: object) -> int:
    if argv[0] != "doctor":  # doctor tests exercise real git preflight; the rest use canned answers
        overrides.setdefault("runner", FastGitRunner())
    return main(
        [*argv, "--config", str(rig.config.path)] if argv[0] != "init" else list(argv),
        deps=deps_for(rig, **overrides),
    )


def last_json(capsys: pytest.CaptureFixture[str]) -> dict[str, object]:
    out = capsys.readouterr().out.strip().splitlines()
    return json.loads(out[-1])  # type: ignore[no-any-return]


def tree(*roots: Path) -> set[str]:
    return {
        str(p) for root in roots if root.exists() for p in root.rglob("*") if ".git" not in p.parts
    }


# ------------------------------------------------------------------ run / resume contract


def test_run_json_last_line_contract_on_handoff(
    factory_dir: Path, repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    sha = commit_branch(repo, "factory/work", WORK_FILES)
    rig = make_rig(
        factory_dir,
        repo,
        engine=FakeEngine([passing_outcome(branch="factory/work", head_commit=sha)]),
        claude=[stage_json("implement"), stage_json("", "r")],
        codex=[stage_json("handoff")],
    )
    code = run_cli(rig, "run", "--request", "add f", "--json")
    payload = last_json(capsys)
    assert code == 0
    assert set(payload) == {"run_id", "status", "exit_code", "record_path"}
    assert (
        payload["status"] == "handed_off"
        and payload["exit_code"] == 0
        and payload["run_id"] == "cli-1"
    )
    assert Path(str(payload["record_path"])).is_dir()


def test_waiting_run_exits_10_and_resume_finishes_it(
    factory_dir: Path, repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    sha = commit_branch(repo, "factory/work", WORK_FILES)
    rig = make_rig(
        factory_dir,
        repo,
        engine=FakeEngine([passing_outcome(branch="factory/work", head_commit=sha)]),
        claude=[
            stage_json("spec"),
            stage_json("", "spec drafted", {"spec": "S"}),
            stage_json("implement"),
            stage_json("", "r"),
        ],
        codex=[stage_json("handoff")],
    )
    assert run_cli(rig, "run", "--request", "big thing", "--json") == 10
    paused = last_json(capsys)
    assert paused["status"] == "waiting_on_human" and paused["exit_code"] == 10
    assert run_cli(rig, "resume", "cli-1", "--answer", "approved", "--json") == 0
    assert last_json(capsys)["status"] == "handed_off"


def test_failures_exit_with_their_named_codes(
    factory_dir: Path, repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rig = make_rig(factory_dir, repo, claude=[stage_json("review")])
    assert run_cli(rig, "run", "--request", "x", "--json") == 41
    assert last_json(capsys)["status"] == "worker_output_invalid"
    rig2 = make_rig(factory_dir / "b", repo)
    rig2.harnesses("codex").installed = False
    assert run_cli(rig2, "run", "--request", "x", "--json") == 30
    payload = last_json(capsys)
    assert (
        payload["status"] == "preflight_failed"
        and payload["run_id"] is None
        and payload["record_path"] is None
    )


def test_config_invalid_exits_20_with_a_json_line(
    factory_dir: Path, repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rig = make_rig(factory_dir, repo)
    rig.config.path.write_text(
        rig.config.path.read_text(encoding="utf-8") + "\nsurprise = 1\n", encoding="utf-8"
    )
    assert run_cli(rig, "run", "--request", "x", "--json") == 20
    captured = capsys.readouterr()
    assert "unknown key 'blueprint.stages.handoff.surprise'" in captured.err
    assert json.loads(captured.out.strip().splitlines()[-1])["status"] == "config_invalid"
    assert run_cli(rig, "status") == 20


def test_unexpected_exception_exits_99(
    factory_dir: Path, repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rig = make_rig(factory_dir, repo)

    def explode(name: str) -> object:
        raise RuntimeError("harness factory exploded")

    assert run_cli(rig, "doctor", "--offline", harnesses=explode) == 99
    assert "internal_error" in capsys.readouterr().err


def test_resume_of_an_unknown_run_exits_30(
    factory_dir: Path, repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rig = make_rig(factory_dir, repo)
    assert run_cli(rig, "resume", "ghost", "--answer", "x", "--json") == 30
    assert last_json(capsys)["status"] == "preflight_failed"


def test_usage_errors_exit_2() -> None:
    for argv in (["run"], ["run", "--issue", "1", "--request", "x"], ["resume", "id"], ["bogus"]):
        with pytest.raises(SystemExit) as info:
            main(argv)
        assert info.value.code == 2


# ------------------------------------------------------------------ dry run


def test_dry_run_prints_blueprint_and_first_prompt_and_writes_nothing(
    factory_dir: Path, repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rig = make_rig(factory_dir, repo)
    before = tree(factory_dir, repo)
    code = run_cli(rig, "run", "--request", "do the thing", "--dry-run")
    out = capsys.readouterr().out
    assert code == 0
    assert "start: intake" in out and "stage review [worker] worker=reviewer" in out
    assert (
        "first stage: intake [worker]" in out
        and "do the thing" in out
        and "You are the foreman." in out
    )
    assert "nothing was written" in out
    assert tree(factory_dir, repo) == before and not (factory_dir / ".factory").exists()
    assert rig.harnesses.all_calls() == [] and rig.gh.calls == [] and rig.engine.requests == []


def test_dry_run_json_reports_dry_run_status(
    factory_dir: Path, repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rig = make_rig(factory_dir, repo)
    assert run_cli(rig, "run", "--request", "x", "--dry-run", "--json") == 0
    assert last_json(capsys) == {
        "run_id": None,
        "status": "dry_run",
        "exit_code": 0,
        "record_path": None,
    }


def test_dry_run_with_an_issue_only_reads_it(
    factory_dir: Path, repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    gh = FakeGitHub(issues={42: ISSUE})
    rig = make_rig(factory_dir, repo, gh=gh)
    assert run_cli(rig, "run", "--issue", "42", "--dry-run") == 0
    assert "Add the thing" in capsys.readouterr().out
    assert gh.names() == ["get_issue"] and not (factory_dir / ".factory").exists()


def test_dry_run_with_a_missing_issue_fails_honestly(
    factory_dir: Path, repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rig = make_rig(factory_dir, repo)
    assert run_cli(rig, "run", "--issue", "9", "--dry-run", "--json") == 30
    assert last_json(capsys)["status"] == "preflight_failed"


# ------------------------------------------------------------------ init


@pytest.mark.parametrize("example", ["single-repo", "issue-to-pr"])
def test_init_output_loads_and_validates(
    tmp_path: Path, example: str, capsys: pytest.CaptureFixture[str]
) -> None:
    target = tmp_path / "factory"
    assert main(["init", "--path", str(target), "--example", example]) == 0
    config = load_config(target / "factory.toml")
    assert config.name == example and config.engine == "builtin"
    assert {"foreman", "triage", "spec", "implementer", "reviewer"} <= set(config.workers)
    assert set(config.scorers) == {"task-compliance", "review-quality"}
    assert (
        config.workers["implementer"].harness == "claude"
        and config.workers["reviewer"].harness == "codex"
    )
    assert ".factory/" in (target / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert "factory.toml" in capsys.readouterr().out


def test_init_never_overwrites(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["init", "--path", str(tmp_path)]) == 0
    marker = (tmp_path / "factory.toml").read_text(encoding="utf-8")
    assert main(["init", "--path", str(tmp_path)]) == 30
    assert (tmp_path / "factory.toml").read_text(encoding="utf-8") == marker
    other = tmp_path / "other"
    (other / "workers").mkdir(parents=True)
    assert main(["init", "--path", str(other)]) == 30
    assert "refusing to overwrite" in capsys.readouterr().err


def test_init_appends_to_an_existing_gitignore_once(tmp_path: Path) -> None:
    (tmp_path / ".gitignore").write_text("node_modules", encoding="utf-8")
    main(["init", "--path", str(tmp_path)])
    assert (tmp_path / ".gitignore").read_text(encoding="utf-8") == "node_modules\n.factory/\n"
    other = tmp_path / "again"
    other.mkdir()
    (other / ".gitignore").write_text(".factory/\n", encoding="utf-8")
    main(["init", "--path", str(other)])
    assert (other / ".gitignore").read_text(encoding="utf-8") == ".factory/\n"


def test_init_example_dry_runs_end_to_end(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    main(["init", "--path", str(tmp_path), "--example", "issue-to-pr"])
    capsys.readouterr()
    code = main(["run", "--request", "x", "--dry-run", "--config", str(tmp_path / "factory.toml")])
    out = capsys.readouterr().out
    assert code == 0 and "gate spec-review" in out and "gate handoff-decision (final" in out
    assert not (tmp_path / ".factory").exists()


# ------------------------------------------------------------------ doctor


def test_doctor_passes_with_a_healthy_fake_environment(
    factory_dir: Path, repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rig = make_rig(factory_dir, repo)
    assert run_cli(rig, "doctor", "--json") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    names = {c["name"] for c in payload["checks"]}
    assert {
        "config",
        "git",
        "repository",
        "base branch",
        "working tree",
        "gh auth",
        "label",
        "auth claude",
        "auth codex",
    } <= names
    assert not any(c["status"] == "FAIL" for c in payload["checks"])
    assert [c["status"] for c in payload["checks"] if c["name"] == "git remote"] == ["WARN"]


def test_doctor_reports_environment_failures_honestly(
    factory_dir: Path, fresh_repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = fresh_repo
    gh = FakeGitHub(authed=False)
    rig = make_rig(factory_dir, repo, gh=gh)
    rig.harnesses("codex").installed = False
    rig.harnesses("claude").signed_in = False
    (repo / "dirty.txt").write_text("x", encoding="utf-8")
    assert run_cli(rig, "doctor") == 30
    out = capsys.readouterr().out
    assert "[FAIL] harness codex" in out and "[FAIL] auth claude: not signed in" in out
    assert "[FAIL] working tree" in out and "[FAIL] gh auth" in out


def test_doctor_offline_skips_every_account_check(
    factory_dir: Path, repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    gh = FakeGitHub(authed=False, labels=set())
    rig = make_rig(factory_dir, repo, gh=gh)
    assert run_cli(rig, "doctor", "--offline") == 0
    out = capsys.readouterr().out
    assert "auth" not in out and "label" not in out and "offline" in out
    assert "label_exists" not in gh.names()


def test_doctor_config_failure_exits_20(
    factory_dir: Path, repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = write_factory(factory_dir, repo, reviewer_harness="claude")
    assert main(["doctor", "--config", str(path)]) == 20
    assert "[FAIL] config: cross-family" in capsys.readouterr().out


def test_doctor_flags_the_placeholder_repo_and_a_missing_test_command(
    factory_dir: Path, repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rig = make_rig(factory_dir, repo, test_cmd="no-such-runner-xyz -q")
    rig.config.path.write_text(
        rig.config.path.read_text(encoding="utf-8").replace("acme/webapp", "owner/name"),
        encoding="utf-8",
    )
    assert run_cli(rig, "doctor", "--offline") == 30
    out = capsys.readouterr().out
    assert "placeholder" in out and "[FAIL] test command" in out


def test_doctor_warns_about_unpushed_base_commits(
    factory_dir: Path, fresh_repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rig = make_rig(factory_dir, fresh_repo)
    git(fresh_repo, "update-ref", "refs/remotes/origin/main", "main")
    assert run_cli(rig, "doctor", "--offline") == 0
    assert "[PASS] base branch pushed" in capsys.readouterr().out
    git(fresh_repo, "commit", "-q", "--allow-empty", "-m", "local only")
    assert run_cli(rig, "doctor", "--offline") == 0
    out = capsys.readouterr().out
    assert "[WARN] base branch pushed: 1 commit(s)" in out and "local only" in out


@pytest.mark.parametrize(("code", "expected"), [(9009, "FAIL"), (0, "PASS")])
def test_doctor_spots_the_microsoft_store_python_placeholder(
    factory_dir: Path, repo: Path, code: int, expected: str
) -> None:
    alias = r"C:\Users\x\AppData\Local\Microsoft\WindowsApps\python.EXE"
    rig = make_rig(factory_dir, repo, test_cmd="python -m pytest -q")
    checks = environment_checks(
        rig.config,
        harnesses=rig.harnesses,
        github=None,
        git=rig.runner.git,
        which=lambda name: alias if name == "python" else f"/bin/{name}",
        runner=lambda *a, **k: ProcResult(code, "", "", 0.0),
        need_repo=False,
    )
    found = next(c for c in checks if c.name == "test command")
    assert found.status == expected and ("Microsoft Store" in found.detail) == (code != 0)


def test_doctor_requires_the_kit_for_the_kit_engine(
    factory_dir: Path, repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rig = make_rig(factory_dir, repo, config_engine="kit", test_cmd="")
    code = run_cli(
        rig,
        "doctor",
        "--offline",
        which=lambda name: None if name == "multiagent-kit" else sys.executable,
    )
    assert code == 30 and "[FAIL] engine kit" in capsys.readouterr().out


# ------------------------------------------------------------------ intake / status / score / report


def test_intake_lists_labelled_issues_without_a_run(
    factory_dir: Path, repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    other = Issue(number=43, title="Second", body="", state="OPEN", labels=("factory:test",))
    unlabelled = Issue(number=44, title="Nope", body="", state="OPEN", labels=("bug",))
    gh = FakeGitHub(issues={42: ISSUE, 43: other, 44: unlabelled})
    rig = make_rig(factory_dir, repo, gh=gh, claude=[stage_json("end")])
    assert run_cli(rig, "intake", "--json") == 0
    assert [i["number"] for i in json.loads(capsys.readouterr().out)["issues"]] == [42, 43]
    run_cli(rig, "run", "--issue", "42")
    capsys.readouterr()
    assert run_cli(rig, "intake") == 0
    out = capsys.readouterr().out
    assert "#43" in out and "#42" not in out
    assert ("list_issues", ("acme/webapp", "factory:test", 40)) in gh.calls


def test_intake_retries_issues_whose_run_only_failed_setup(
    factory_dir: Path, repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    gh = FakeGitHub(issues={42: ISSUE})
    rig = make_rig(factory_dir, repo, gh=gh, claude=[stage_json("end")])
    rig.harnesses("codex").installed = False
    run_cli(rig, "run", "--issue", "42")  # preflight_failed: no run record at all
    capsys.readouterr()
    assert run_cli(rig, "intake") == 0 and "#42" in capsys.readouterr().out


def test_intake_needs_a_real_repo_name(
    factory_dir: Path, repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rig = make_rig(factory_dir, repo)
    rig.config.path.write_text(
        rig.config.path.read_text(encoding="utf-8").replace("acme/webapp", "owner/name"),
        encoding="utf-8",
    )
    assert run_cli(rig, "intake") == 30
    assert "placeholder" in capsys.readouterr().err


def test_intake_reports_gh_errors(
    factory_dir: Path, repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rig = make_rig(factory_dir, repo, gh=FakeGitHub(fail={"list_issues"}))
    assert run_cli(rig, "intake") == 30
    assert "cannot list issues" in capsys.readouterr().err


def test_status_lists_and_shows_runs(
    factory_dir: Path, repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rig = make_rig(
        factory_dir, repo, claude=[stage_json("spec"), stage_json("", "drafted", {}, ["Which?"])]
    )
    assert run_cli(rig, "status") == 0 and "no runs yet" in capsys.readouterr().out
    run_cli(rig, "run", "--request", "needs spec")
    capsys.readouterr()
    assert run_cli(rig, "status") == 0
    assert "cli-1\twaiting_on_human\tspec\tneeds spec" in capsys.readouterr().out
    assert run_cli(rig, "status", "cli-1") == 0
    detail = capsys.readouterr().out
    assert "run cli-1: waiting_on_human (exit 10)" in detail and "1. Which?" in detail
    assert run_cli(rig, "status", "cli-1", "--json") == 0
    assert json.loads(capsys.readouterr().out)["pause"]["gate"] == "spec-review"
    assert run_cli(rig, "status", "ghost") == 30


def test_score_and_report_commands(
    factory_dir: Path, repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    sha = commit_branch(repo, "factory/work", WORK_FILES)
    rig = make_rig(
        factory_dir,
        repo,
        extra_scorers=(("quality", "review", 100),),
        engine=FakeEngine([passing_outcome(branch="factory/work", head_commit=sha)]),
        claude=[
            stage_json("implement"),
            stage_json("", "r"),
            {"label": "good", "reason": "ok"},
            {"label": "stellar", "reason": "r"},
        ],
        codex=[stage_json("handoff")],
    )
    run_cli(rig, "run", "--request", "x")
    capsys.readouterr()
    assert run_cli(rig, "score", "cli-1") == 0
    assert "quality: good (score 1, pass)" in capsys.readouterr().out
    assert run_cli(rig, "score", "cli-1", "--json") == 0
    assert json.loads(capsys.readouterr().out)["skipped"] == [
        {"scorer": "quality", "reason": "already scored"}
    ]
    assert run_cli(rig, "report") == 0
    assert "quality: pass rate 100% (1/1; good=1)" in capsys.readouterr().out
    assert run_cli(rig, "report", "--json") == 0
    assert json.loads(capsys.readouterr().out)["scorers"]["quality"]["passed"] == 1
    assert run_cli(rig, "score", "nope") == 30


def test_score_with_an_illegal_label_exits_41(
    factory_dir: Path, repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    sha = commit_branch(repo, "factory/work", WORK_FILES)
    rig = make_rig(
        factory_dir,
        repo,
        extra_scorers=(("quality", "review", 100),),
        engine=FakeEngine([passing_outcome(branch="factory/work", head_commit=sha)]),
        claude=[stage_json("implement"), stage_json("", "r"), {"label": "stellar", "reason": "r"}],
        codex=[stage_json("handoff")],
    )
    run_cli(rig, "run", "--request", "x")
    capsys.readouterr()
    assert run_cli(rig, "score", "cli-1") == 41
    assert "worker_output_invalid" in capsys.readouterr().err


def test_init_can_choose_the_two_agents(tmp_path: Path) -> None:
    from multiagent_factory.config import load_config

    args = ["init", "--path", str(tmp_path / "a"), "--example", "issue-to-pr"]
    assert main([*args, "--builder", "codex", "--reviewer", "agy"]) == 0
    config = load_config(tmp_path / "a" / "factory.toml")
    assert {w.harness for n, w in config.workers.items() if n != "reviewer"} == {"codex"}
    assert config.workers["reviewer"].harness == "agy" and config.reviewer == "agy"
    assert {s.harness for s in config.scorers.values()} == {"codex"}
    assert main(["init", "--path", str(tmp_path / "b"), "--builder", "codex"]) == 20
    assert not (tmp_path / "b").exists()


def test_init_in_a_folder_of_its_own_points_at_the_repository(
    fresh_repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (fresh_repo / "workers").mkdir()
    assert main(["init", "--path", str(fresh_repo)]) == 30
    assert "--path factory" in capsys.readouterr().err
    assert main(["init", "--path", str(fresh_repo / "factory")]) == 0
    said = capsys.readouterr().out
    assert (
        ".gitignore" in said
        and load_config(fresh_repo / "factory" / "factory.toml").repo_path == fresh_repo
    )


def test_every_stop_says_what_to_do_next(
    factory_dir: Path, repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rig = make_rig(factory_dir, repo, claude=[ProcResult(1, "", "boom", 0.1)])
    assert run_cli(rig, "run", "--request", "x") == 40
    assert "factory retry cli-1" in capsys.readouterr().out
    assert run_cli(rig, "status", "cli-1") == 0
    assert "Next:\n  run the failed step again:   factory retry cli-1" in capsys.readouterr().out
