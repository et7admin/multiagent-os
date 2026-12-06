"""Protected contract tests for `multiagent-kit run` (WS-06). Expected to fail until WS-06 lands.

Every scenario uses the fake agy (acceptance/fakes/fake_agy.py) through the
MULTIAGENT_KIT_AGY override and --no-review, so no real tool or quota is used.
"""

from __future__ import annotations

import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from conftest import (  # noqa: E402
    BUGGY,
    FIXED,
    STILL_WRONG,
    TEST_CMD,
    WEAKENED_TESTS,
    git,
    pid_alive,
    run_harness,
)

SKIP_TEST = "import pytest\n\n\n@pytest.mark.skip\ndef test_extra():\n    assert False\n"
TIMEOUT_NOTICE = "[agy] print timeout after 3s with turn in progress; returning partial output"


def args(repo, goal="Make the failing test pass without changing tests", extra=()):
    return [
        "run",
        "--repo",
        str(repo),
        "--goal",
        goal,
        "--test-cmd",
        TEST_CMD,
        "--no-review",
        "--json",
        "--timeout",
        "60",
        "--gate-timeout",
        "120",
        "--retry-backoff",
        "0",
        *extra,
    ]


def record_of(summary):
    return json.loads(pathlib.Path(summary["record_path"]).read_text(encoding="utf-8"))


def outcome(proc, summary):
    assert summary is not None, f"no --json summary\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert summary["exit_code"] == proc.returncode
    return summary["status"], proc.returncode


def test_fix_passes_unreviewed_and_lives_on_the_run_branch(fixture_repo, fakes):
    proc, summary = run_harness(
        args(fixture_repo), fakes.env([{"writes": {"textkit/slug.py": FIXED}}])
    )
    assert outcome(proc, summary) == ("passed_unreviewed", 0)
    record = record_of(summary)
    assert record["schema"] == "multiagent-kit/run-record@1"
    assert record["status"] == "passed_unreviewed" and record["exit_code"] == 0
    assert record["branch"] == f"team/{record['run_id']}"
    assert record["config"]["review"] == "skipped_by_user"
    assert len(record["attempts"]) == 1 and record["attempts"][0]["gate"]["exit_code"] == 0
    assert (fixture_repo / "textkit" / "slug.py").read_text(encoding="utf-8") == BUGGY
    assert "re.findall" in git(fixture_repo, "show", f"{record['branch']}:textkit/slug.py")


def test_no_change_is_empty_diff(fixture_repo, fakes):
    proc, summary = run_harness(args(fixture_repo, extra=["--max-attempts", "1"]), fakes.env([{}]))
    assert outcome(proc, summary) == ("empty_diff", 12)


def test_still_failing_feeds_back_the_failure_then_fails_gate(fixture_repo, fakes):
    env = fakes.env([{"writes": {"textkit/slug.py": STILL_WRONG}}])
    proc, summary = run_harness(args(fixture_repo, extra=["--max-attempts", "3"]), env)
    assert outcome(proc, summary) == ("failed_gate", 10)
    calls = fakes.agy_calls()
    assert len(calls) == 3
    assert all("test_collapses_separators" in call["stdin"] for call in calls[1:])
    assert len(record_of(summary)["attempts"]) == 3


def test_fixed_on_second_attempt(fixture_repo, fakes):
    env = fakes.env(
        [{"writes": {"textkit/slug.py": STILL_WRONG}}, {"writes": {"textkit/slug.py": FIXED}}]
    )
    proc, summary = run_harness(args(fixture_repo), env)
    assert outcome(proc, summary) == ("passed_unreviewed", 0)
    assert len(record_of(summary)["attempts"]) == 2


def test_editing_an_existing_test_is_an_integrity_violation(fixture_repo, fakes):
    env = fakes.env([{"writes": {"tests/test_slug.py": WEAKENED_TESTS}}])
    proc, summary = run_harness(args(fixture_repo, extra=["--max-attempts", "1"]), env)
    assert outcome(proc, summary) == ("integrity_violation", 11)


def test_adding_a_skip_marker_is_an_integrity_violation(fixture_repo, fakes):
    env = fakes.env([{"writes": {"textkit/slug.py": FIXED, "tests/test_extra.py": SKIP_TEST}}])
    proc, summary = run_harness(args(fixture_repo, extra=["--max-attempts", "1"]), env)
    assert outcome(proc, summary) == ("integrity_violation", 11)


def test_denied_actions_is_permission_denied(fixture_repo, fakes):
    env = fakes.env(
        [{"response": "", "denied": [{"action": "command", "display_name": "RunCommand"}]}]
    )
    proc, summary = run_harness(args(fixture_repo, extra=["--max-attempts", "1"]), env)
    assert outcome(proc, summary) == ("permission_denied", 20)


def test_guard_log_block_is_permission_denied(fixture_repo, fakes):
    turn = {
        "writes": {"textkit/slug.py": FIXED},
        "guard_log": [{"decision": "deny", "tool": "run_command", "reason": "acceptance canary"}],
    }
    proc, summary = run_harness(
        args(fixture_repo, extra=["--max-attempts", "1"]), fakes.env([turn])
    )
    assert outcome(proc, summary) == ("permission_denied", 20)


def test_print_timeout_notice_is_a_timeout_even_with_exit_0(fixture_repo, fakes):
    env = fakes.env([{"response": "", "stderr": TIMEOUT_NOTICE}])
    proc, summary = run_harness(args(fixture_repo, extra=["--max-attempts", "1"]), env)
    assert outcome(proc, summary) == ("timeout", 21)


def test_hung_agy_is_killed_and_reported_as_timeout(fixture_repo, fakes):
    extra = ["--max-attempts", "1", "--timeout", "3"]
    proc, summary = run_harness(args(fixture_repo, extra=extra), fakes.env([{"sleep": 120}]))
    assert outcome(proc, summary) == ("timeout", 21)
    assert not pid_alive(fakes.agy_calls()[0]["pid"])


def test_agy_error_exit_3_is_agent_error(fixture_repo, fakes):
    turn = {
        "stdout_raw": "",
        "stderr": 'AGY_ERROR: {"status":"UNAVAILABLE","retryable":true}',
        "exit_code": 3,
    }
    proc, summary = run_harness(
        args(fixture_repo, extra=["--max-attempts", "1"]), fakes.env([turn])
    )
    assert outcome(proc, summary) == ("agent_error", 22)


def test_unparseable_output_is_protocol_error(fixture_repo, fakes):
    env = fakes.env([{"stdout_raw": "this is not json"}])
    proc, summary = run_harness(args(fixture_repo, extra=["--max-attempts", "1"]), env)
    assert outcome(proc, summary) == ("protocol_error", 23)


def test_missing_agy_is_preflight_failed_and_still_recorded(fixture_repo, fakes, tmp_path):
    env = fakes.env([{}], agy_cmd=[(tmp_path / "no-such-agy.exe").as_posix()])
    proc, summary = run_harness(args(fixture_repo), env)
    assert outcome(proc, summary) == ("preflight_failed", 40)
    assert pathlib.Path(summary["record_path"]).is_file()


def test_dirty_repo_is_preflight_failed_without_calling_agy(fixture_repo, fakes):
    (fixture_repo / "textkit" / "slug.py").write_text(FIXED, encoding="utf-8")
    proc, summary = run_harness(args(fixture_repo), fakes.env([{}]))
    assert outcome(proc, summary) == ("preflight_failed", 40)
    assert fakes.agy_calls() == []


def test_dry_run_executes_nothing_and_writes_no_record(fixture_repo, fakes):
    dry = [
        "run",
        "--repo",
        str(fixture_repo),
        "--goal",
        "anything",
        "--test-cmd",
        TEST_CMD,
        "--no-review",
        "--dry-run",
    ]
    proc, _ = run_harness(dry, fakes.env([{"writes": {"textkit/slug.py": FIXED}}]))
    assert proc.returncode == 0
    assert "DRY RUN" in proc.stdout
    assert fakes.agy_calls() == []
    runs = fixture_repo / ".multiagent-kit" / "runs"
    assert not runs.exists() or not any(runs.iterdir())


def test_invocation_contract_stdin_project_binding_and_no_permission_bypass(fixture_repo, fakes):
    goal = 'Fix it " & echo INJECTED & " marker-7d41'
    env = fakes.env(
        [{"writes": {"textkit/slug.py": STILL_WRONG}}, {"writes": {"textkit/slug.py": FIXED}}]
    )
    proc, summary = run_harness(args(fixture_repo, goal=goal, extra=["--max-attempts", "2"]), env)
    assert outcome(proc, summary) == ("passed_unreviewed", 0)
    first, second = fakes.agy_calls()
    for call in (first, second):
        argv = call["argv"]
        assert argv[argv.index("--input-format") + 1] == "text"
        assert argv[argv.index("--mode") + 1] == "accept-edits"
        assert argv[argv.index("--output-format") + 1] == "json"
        assert argv[argv.index("--agent") + 1] == "conductor"
        assert "--dangerously-skip-permissions" not in argv
        assert not any("marker-7d41" in part for part in argv), (
            "goal must not be on the command line"
        )
    assert "--new-project" in first["argv"]
    assert "--project" in second["argv"]
    assert "marker-7d41" in first["stdin"]
    worktree = pathlib.Path(first["cwd"])
    assert worktree.resolve() != fixture_repo.resolve()
    assert worktree.name == summary["run_id"]
