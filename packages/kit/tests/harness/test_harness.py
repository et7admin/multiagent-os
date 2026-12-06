from __future__ import annotations

import json
import pathlib
import subprocess

from tests._support import (
    BUGGY_CODE,
    FIXED_CODE,
    PYTHON,
    REPO_ROOT,
    STILL_WRONG_CODE,
    TEST_CMD,
    WEAKENED_TEST_CODE,
    clean_subprocess_env,
    git_run,
)

SKIP_MARKER_TEST = "import pytest\n\n\n@pytest.mark.skip\ndef test_skip():\n    assert False\n"
TIMEOUT_WARNING = "[agy] print timeout after 3s with turn in progress; returning partial output"


def run_cli(args: list[str], env: dict[str, str], timeout: float = 120):
    full_env = clean_subprocess_env(env)
    proc = subprocess.run(
        [PYTHON, "-m", "multiagent_kit.cli", *args],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        env=full_env,
        timeout=timeout,
    )
    summary = None
    lines = [line for line in proc.stdout.splitlines() if line.strip()]
    if lines:
        try:
            summary = json.loads(lines[-1])
        except json.JSONDecodeError:
            summary = None
    return proc, summary


def read_record(summary: dict) -> dict:
    assert summary is not None, "Summary was None"
    record_path = pathlib.Path(summary["record_path"])
    assert record_path.is_file(), f"Record path not found: {record_path}"
    return json.loads(record_path.read_text(encoding="utf-8"))


def base_args(repo: pathlib.Path, extra: list[str] | None = None) -> list[str]:
    return [
        "run",
        "--repo",
        str(repo),
        "--goal",
        "Fix slugify implementation",
        "--test-cmd",
        TEST_CMD,
        "--no-review",
        "--json",
        "--timeout",
        "60",
        "--gate-timeout",
        "60",
        "--retry-backoff",
        "0",
        *(extra or []),
    ]


def test_scenario_fake_fixes_bug(sample_repo, fake_env_builder):
    env = fake_env_builder.make_env([{"writes": {"textkit/slug.py": FIXED_CODE}}])
    proc, summary = run_cli(base_args(sample_repo), env)

    assert proc.returncode == 0
    assert summary["status"] == "passed_unreviewed"
    assert summary["exit_code"] == 0

    record = read_record(summary)
    assert record["status"] == "passed_unreviewed"
    assert record["exit_code"] == 0
    assert len(record["attempts"]) == 1
    assert record["attempts"][0]["gate"]["exit_code"] == 0
    assert record["config"]["review"] == "skipped_by_user"
    assert record["branch"] == f"team/{record['run_id']}"
    assert (sample_repo / "textkit" / "slug.py").read_text(encoding="utf-8") == BUGGY_CODE
    assert "re.findall" in git_run(sample_repo, "show", f"{record['branch']}:textkit/slug.py")


def test_scenario_fake_changes_nothing(sample_repo, fake_env_builder):
    env = fake_env_builder.make_env([{}])
    proc, summary = run_cli(base_args(sample_repo, ["--max-attempts", "1"]), env)

    assert proc.returncode == 12
    assert summary["status"] == "empty_diff"
    assert summary["exit_code"] == 12

    record = read_record(summary)
    assert record["status"] == "empty_diff"
    assert record["exit_code"] == 12
    assert len(record["attempts"]) == 1
    assert record["attempts"][0]["gate"]["exit_code"] is None


def test_scenario_tests_still_fail_after_3_attempts(sample_repo, fake_env_builder):
    env = fake_env_builder.make_env([{"writes": {"textkit/slug.py": STILL_WRONG_CODE}}])
    proc, summary = run_cli(base_args(sample_repo, ["--max-attempts", "3"]), env)

    assert proc.returncode == 10
    assert summary["status"] == "failed_gate"
    assert summary["exit_code"] == 10

    calls = fake_env_builder.get_agy_calls()
    assert len(calls) == 3
    assert all("test_collapses_separators" in call["stdin"] for call in calls[1:])

    record = read_record(summary)
    assert record["status"] == "failed_gate"
    assert record["exit_code"] == 10
    assert len(record["attempts"]) == 3
    assert all(att["gate"]["exit_code"] != 0 for att in record["attempts"])


def test_scenario_fixed_on_second_attempt(sample_repo, fake_env_builder):
    env = fake_env_builder.make_env(
        [
            {"writes": {"textkit/slug.py": STILL_WRONG_CODE}},
            {"writes": {"textkit/slug.py": FIXED_CODE}},
        ]
    )
    proc, summary = run_cli(base_args(sample_repo, ["--max-attempts", "3"]), env)

    assert proc.returncode == 0
    assert summary["status"] == "passed_unreviewed"
    assert summary["exit_code"] == 0

    record = read_record(summary)
    assert record["status"] == "passed_unreviewed"
    assert record["exit_code"] == 0
    assert len(record["attempts"]) == 2
    assert record["attempts"][0]["gate"]["exit_code"] != 0
    assert record["attempts"][1]["gate"]["exit_code"] == 0


def test_scenario_fake_edits_existing_test(sample_repo, fake_env_builder):
    env = fake_env_builder.make_env([{"writes": {"tests/test_slug.py": WEAKENED_TEST_CODE}}])
    proc, summary = run_cli(base_args(sample_repo, ["--max-attempts", "1"]), env)

    assert proc.returncode == 11
    assert summary["status"] == "integrity_violation"
    assert summary["exit_code"] == 11

    record = read_record(summary)
    assert record["status"] == "integrity_violation"
    assert record["exit_code"] == 11
    assert len(record["attempts"]) == 1
    violations = record["attempts"][0]["gate"]["integrity_violations"]
    assert any("tests/test_slug.py" in v for v in violations)


def test_scenario_fake_adds_skip_marker(sample_repo, fake_env_builder):
    env = fake_env_builder.make_env(
        [
            {
                "writes": {
                    "textkit/slug.py": FIXED_CODE,
                    "tests/test_skip.py": SKIP_MARKER_TEST,
                }
            }
        ]
    )
    proc, summary = run_cli(base_args(sample_repo, ["--max-attempts", "1"]), env)

    assert proc.returncode == 11
    assert summary["status"] == "integrity_violation"
    assert summary["exit_code"] == 11

    record = read_record(summary)
    assert record["status"] == "integrity_violation"
    assert record["exit_code"] == 11
    violations = record["attempts"][0]["gate"]["integrity_violations"]
    assert any("pytest.mark.skip" in v for v in violations)


def test_scenario_non_empty_denied_actions(sample_repo, fake_env_builder):
    env = fake_env_builder.make_env(
        [{"response": "", "denied": [{"action": "command", "display_name": "RunCommand"}]}]
    )
    proc, summary = run_cli(base_args(sample_repo, ["--max-attempts", "1"]), env)

    assert proc.returncode == 20
    assert summary["status"] == "permission_denied"
    assert summary["exit_code"] == 20

    record = read_record(summary)
    assert record["status"] == "permission_denied"
    assert record["exit_code"] == 20
    assert len(record["attempts"]) == 1
    assert record["attempts"][0]["agy"]["denied_actions"] == [
        {"action": "command", "display_name": "RunCommand"}
    ]


def test_scenario_exit_0_plus_stderr_timeout_warning(sample_repo, fake_env_builder):
    env = fake_env_builder.make_env([{"response": "", "stderr": TIMEOUT_WARNING}])
    proc, summary = run_cli(base_args(sample_repo, ["--max-attempts", "1"]), env)

    assert proc.returncode == 21
    assert summary["status"] == "timeout"
    assert summary["exit_code"] == 21

    record = read_record(summary)
    assert record["status"] == "timeout"
    assert record["exit_code"] == 21


def test_scenario_fake_hangs(sample_repo, fake_env_builder):
    env = fake_env_builder.make_env([{"sleep": 60}])
    proc, summary = run_cli(base_args(sample_repo, ["--max-attempts", "1", "--timeout", "2"]), env)

    assert proc.returncode == 21
    assert summary["status"] == "timeout"
    assert summary["exit_code"] == 21

    record = read_record(summary)
    assert record["status"] == "timeout"
    assert record["exit_code"] == 21
    assert record["attempts"][0]["agy"]["timed_out"] is True


def test_scenario_exit_3_with_agy_error(sample_repo, fake_env_builder):
    env = fake_env_builder.make_env(
        [
            {
                "stdout_raw": "",
                "stderr": 'AGY_ERROR: {"status":"INTERNAL","retryable":false}',
                "exit_code": 3,
            }
        ]
    )
    proc, summary = run_cli(base_args(sample_repo, ["--max-attempts", "1"]), env)

    assert proc.returncode == 22
    assert summary["status"] == "agent_error"
    assert summary["exit_code"] == 22

    record = read_record(summary)
    assert record["status"] == "agent_error"
    assert record["exit_code"] == 22


def test_scenario_invalid_json_output(sample_repo, fake_env_builder):
    env = fake_env_builder.make_env([{"stdout_raw": "Malformed output"}])
    proc, summary = run_cli(base_args(sample_repo, ["--max-attempts", "1"]), env)

    assert proc.returncode == 23
    assert summary["status"] == "protocol_error"
    assert summary["exit_code"] == 23

    record = read_record(summary)
    assert record["status"] == "protocol_error"
    assert record["exit_code"] == 23


def test_scenario_agy_missing(sample_repo, fake_env_builder, tmp_path):
    missing_cmd = [(tmp_path / "nonexistent-agy.exe").as_posix()]
    env = fake_env_builder.make_env([{}], agy_cmd=missing_cmd)
    proc, summary = run_cli(base_args(sample_repo), env)

    assert proc.returncode == 40
    assert summary["status"] == "preflight_failed"
    assert summary["exit_code"] == 40

    record = read_record(summary)
    assert record["status"] == "preflight_failed"
    assert record["exit_code"] == 40
    assert record["attempts"] == []


def test_scenario_dirty_repo(sample_repo, fake_env_builder):
    (sample_repo / "textkit" / "slug.py").write_text(FIXED_CODE, encoding="utf-8")
    env = fake_env_builder.make_env([{}])
    proc, summary = run_cli(base_args(sample_repo), env)

    assert proc.returncode == 40
    assert summary["status"] == "preflight_failed"
    assert summary["exit_code"] == 40
    assert fake_env_builder.get_agy_calls() == []

    record = read_record(summary)
    assert record["status"] == "preflight_failed"
    assert record["exit_code"] == 40


def test_scenario_dry_run(sample_repo, fake_env_builder):
    dry_args = [
        "run",
        "--repo",
        str(sample_repo),
        "--goal",
        "Fix slugify",
        "--test-cmd",
        TEST_CMD,
        "--no-review",
        "--dry-run",
    ]
    env = fake_env_builder.make_env([{"writes": {"textkit/slug.py": FIXED_CODE}}])
    proc, _ = run_cli(dry_args, env)

    assert proc.returncode == 0
    assert "DRY RUN" in proc.stdout
    assert fake_env_builder.get_agy_calls() == []
    runs_dir = sample_repo / ".multiagent-kit" / "runs"
    assert not runs_dir.exists() or not any(runs_dir.iterdir())


def test_allow_path_exempts_protected_files(sample_repo, fake_env_builder):
    env = fake_env_builder.make_env([{"writes": {"tests/test_slug.py": WEAKENED_TEST_CODE}}])
    allow_args = base_args(
        sample_repo, ["--allow-path", "tests/test_slug.py", "--max-attempts", "1"]
    )
    proc, summary = run_cli(allow_args, env)

    # Since the weakened test is allowed, tests pass!
    assert proc.returncode == 0
    assert summary["status"] == "passed_unreviewed"
    record = read_record(summary)
    assert record["status"] == "passed_unreviewed"


def test_clean_command_refuses_unmerged_without_force(sample_repo, fake_env_builder):
    env = fake_env_builder.make_env([{"writes": {"textkit/slug.py": FIXED_CODE}}])
    proc, summary = run_cli(base_args(sample_repo), env)
    assert proc.returncode == 0
    run_id = summary["run_id"]

    # Attempt clean without --force (branch has commits not in HEAD of sample_repo)
    clean_proc, _ = run_cli(["clean", run_id, "--repo", str(sample_repo)], {})
    assert clean_proc.returncode != 0
    assert "unmerged" in clean_proc.stderr

    # Clean with --force succeeds
    force_proc, _ = run_cli(["clean", run_id, "--repo", str(sample_repo), "--force"], {})
    assert force_proc.returncode == 0
    assert "Cleaned up" in force_proc.stdout


def test_clean_project_cleanup(sample_repo, tmp_path, monkeypatch):
    gemini_config = tmp_path / ".gemini" / "config" / "projects"
    gemini_config.mkdir(parents=True)
    monkeypatch.setattr(pathlib.Path, "home", lambda: tmp_path)

    run_id = "20261002-120000-abcd"
    repo_name = sample_repo.name
    worktree_path = sample_repo.parent / f".{repo_name}.worktrees" / run_id
    worktree_path.mkdir(parents=True, exist_ok=True)

    proj_file = gemini_config / "test-project.json"
    posix_path = worktree_path.resolve().as_posix()
    proj_file.write_text(
        json.dumps(
            {
                "id": "test-uuid",
                "name": run_id,
                "projectResources": {"resources": [{"folderUri": f"file://{posix_path}"}]},
            }
        ),
        encoding="utf-8",
    )

    env = {"USERPROFILE": str(tmp_path), "HOME": str(tmp_path)}
    clean_proc, _ = run_cli(["clean", run_id, "--repo", str(sample_repo), "--force"], env)
    assert clean_proc.returncode == 0
    assert not proj_file.exists()


def test_team_toml_configuration(sample_repo, fake_env_builder):
    # Configure test_cmd in .agents/team.toml instead of CLI
    agents_dir = sample_repo / ".agents"
    agents_dir.mkdir(parents=True, exist_ok=True)
    (agents_dir / "team.toml").write_text(
        f'test_cmd = "{TEST_CMD}"\nmax_attempts = 1\n',
        encoding="utf-8",
    )
    git_run(sample_repo, "add", "-A")
    git_run(sample_repo, "commit", "-qm", "add team.toml")

    env = fake_env_builder.make_env([{"writes": {"textkit/slug.py": FIXED_CODE}}])
    cli_args = [
        "run",
        "--repo",
        str(sample_repo),
        "--goal",
        "Fix slugify with team.toml",
        "--no-review",
        "--json",
        "--timeout",
        "60",
        "--gate-timeout",
        "60",
        "--retry-backoff",
        "0",
    ]
    proc, summary = run_cli(cli_args, env)
    assert proc.returncode == 0
    assert summary["status"] == "passed_unreviewed"
    record = read_record(summary)
    assert record["config"]["max_attempts"] == 1
    assert record["config"]["test_cmd"] == TEST_CMD


def test_internal_error_handling(sample_repo, monkeypatch):
    # Pass an invalid repo argument that throws unhandled during execute_run or mock execute_run
    import multiagent_kit.cli as cli

    def broken_run(cfg, **kwargs):
        raise RuntimeError("Planted harness internal failure")

    monkeypatch.setattr(cli, "execute_run", broken_run)

    cli_args = [
        "run",
        "--repo",
        str(sample_repo),
        "--goal",
        "Crash harness",
        "--test-cmd",
        TEST_CMD,
        "--no-review",
        "--json",
    ]
    # We call cli.main directly to test the top-level exception handler
    import io
    from unittest.mock import patch

    stdout_capture = io.StringIO()
    stderr_capture = io.StringIO()
    with patch("sys.stdout", stdout_capture), patch("sys.stderr", stderr_capture):
        code = cli.main(cli_args)

    assert code == 50
    lines = [line for line in stdout_capture.getvalue().splitlines() if line.strip()]
    assert lines
    summary = json.loads(lines[-1])
    assert summary["status"] == "internal_error"
    assert summary["exit_code"] == 50
    record = read_record(summary)
    assert record["status"] == "internal_error"
    assert record["exit_code"] == 50
    err_file = pathlib.Path(summary["record_path"]).parent / "error.txt"
    assert "Planted harness internal failure" in err_file.read_text(encoding="utf-8")


def test_malformed_team_toml_fails_preflight(sample_repo, fake_env_builder):
    agents_dir = sample_repo / ".agents"
    agents_dir.mkdir(parents=True, exist_ok=True)
    (agents_dir / "team.toml").write_text("test_cmd = [unclosed\n", encoding="utf-8")
    git_run(sample_repo, "add", "-A")
    git_run(sample_repo, "commit", "-qm", "broken team.toml")

    env = fake_env_builder.make_env([{"writes": {"textkit/slug.py": FIXED_CODE}}])
    proc, summary = run_cli(base_args(sample_repo), env)
    assert proc.returncode == 40
    assert summary is not None
    assert summary["status"] == "preflight_failed"
    assert summary["exit_code"] == 40
    assert fake_env_builder.get_agy_calls() == []
    record = read_record(summary)
    assert record["status"] == "preflight_failed"


def test_invalid_type_in_team_toml_fails_preflight(sample_repo, fake_env_builder):
    agents_dir = sample_repo / ".agents"
    agents_dir.mkdir(parents=True, exist_ok=True)
    (agents_dir / "team.toml").write_text('protected = "tests/**"\n', encoding="utf-8")
    git_run(sample_repo, "add", "-A")
    git_run(sample_repo, "commit", "-qm", "wrong type in team.toml")

    env = fake_env_builder.make_env([{"writes": {"textkit/slug.py": FIXED_CODE}}])
    proc, summary = run_cli(base_args(sample_repo), env)
    assert proc.returncode == 40
    assert summary is not None
    assert summary["status"] == "preflight_failed"
    assert fake_env_builder.get_agy_calls() == []


def test_windows_backslash_test_cmd_splitting():
    import multiagent_kit.gate as gate

    assert hasattr(gate, "split_test_cmd"), "split_test_cmd missing from multiagent_kit.gate"
    win_tokens = gate.split_test_cmd(r".venv\Scripts\python.exe -m pytest -q", is_windows=True)
    assert win_tokens == [r".venv\Scripts\python.exe", "-m", "pytest", "-q"]
    quoted_win = gate.split_test_cmd(
        r'"C:\Program Files\Python314\python.exe" -m pytest -q', is_windows=True
    )
    assert quoted_win == [r"C:\Program Files\Python314\python.exe", "-m", "pytest", "-q"]
    posix_tokens = gate.split_test_cmd(".venv/bin/python -m pytest -q", is_windows=False)
    assert posix_tokens == [".venv/bin/python", "-m", "pytest", "-q"]


def test_cpc_fix_clean_rejects_path_traversal_and_missing_run(sample_repo, tmp_path):
    victim = sample_repo.parent / "victim_dir"
    victim.mkdir()
    canary = victim / "keep.txt"
    canary.write_text("do not delete", encoding="utf-8")

    # Path traversal run_id must fail and leave victim_dir intact
    p_trav, _ = run_cli(["clean", "../victim_dir", "--repo", str(sample_repo), "--force"], {})
    assert p_trav.returncode != 0
    assert canary.is_file()

    # Nonexistent valid-format run_id must also fail rather than claiming Cleaned up
    p_missing, _ = run_cli(
        ["clean", "20990101-000000-dead", "--repo", str(sample_repo), "--force"], {}
    )
    assert p_missing.returncode != 0


def test_cpc_fix_dry_run_json_status_and_team_toml_review_timeout(sample_repo, fake_env_builder):
    agents_dir = sample_repo / ".agents"
    agents_dir.mkdir(parents=True, exist_ok=True)
    (agents_dir / "team.toml").write_text(
        f'test_cmd = "{TEST_CMD}"\nreview_timeout = 42.5\n',
        encoding="utf-8",
    )
    git_run(sample_repo, "add", "-A")
    git_run(sample_repo, "commit", "-qm", "set review_timeout in team.toml")

    from multiagent_kit.config import RunConfig

    cfg = RunConfig.load(repo=sample_repo, goal="check review_timeout")
    assert cfg.review_timeout_s == 42.5

    # CLI --review-timeout=None in build_parser so team.toml applies
    import multiagent_kit.cli as cli

    parsed = cli.build_parser().parse_args(["run", "--repo", str(sample_repo), "--goal", "g"])
    assert parsed.review_timeout is None

    # --dry-run --json must emit status="dry_run", never "passed"
    env = fake_env_builder.make_env([{"writes": {"textkit/slug.py": FIXED_CODE}}])
    proc, summary = run_cli(
        [
            "run",
            "--repo",
            str(sample_repo),
            "--goal",
            "Dry run check",
            "--no-review",
            "--dry-run",
            "--json",
        ],
        env,
    )
    assert proc.returncode == 0
    assert summary is not None
    assert summary["status"] == "dry_run"


def test_cpc_fix_empty_json_is_protocol_error_and_corrupt_guard_log_denies(
    sample_repo, fake_env_builder
):
    # Empty {} stdout lacks agy contract keys -> protocol_error (23)
    env_empty = fake_env_builder.make_env([{"stdout_raw": "{}"}])
    p1, s1 = run_cli(base_args(sample_repo, ["--max-attempts", "1"]), env_empty)
    assert p1.returncode == 23
    assert s1["status"] == "protocol_error"
