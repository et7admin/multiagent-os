from __future__ import annotations

import json
import os
import pathlib
import subprocess
from typing import Any

import pytest

from multiagent_kit.constants import RunStatus
from tests._support import (
    FIXED_CODE,
    PYTHON,
    REPO_ROOT,
    TEST_CMD,
    clean_subprocess_env,
    git_run,
)

FIX_TURN = [{"writes": {"textkit/slug.py": FIXED_CODE}}]
APPROVE_ROUND = {"verdict": {"approved": True, "summary": "Clean implementation", "findings": []}}
REJECT_ROUND = {
    "verdict": {
        "approved": False,
        "summary": "Edge case missing",
        "findings": [
            {
                "severity": "major",
                "file": "textkit/slug.py",
                "line": 4,
                "issue": "CLAUDE-FINDING-42",
            }
        ],
    }
}
BLOCKER_ROUND = {
    "verdict": {
        "approved": True,
        "summary": "Contradictory verdict",
        "findings": [
            {
                "severity": "blocker",
                "file": "textkit/slug.py",
                "line": 2,
                "issue": "CLAUDE-BLOCKER-99",
            }
        ],
    }
}


def run_cli(
    args: list[str],
    env: dict[str, str],
    timeout: float = 120,
) -> tuple[subprocess.CompletedProcess[str], dict[str, Any] | None]:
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


def read_record(summary: dict[str, Any] | None) -> dict[str, Any]:
    assert summary is not None, "Expected JSON summary on stdout"
    record_path = pathlib.Path(summary["record_path"])
    assert record_path.is_file(), f"Missing record file: {record_path}"
    return json.loads(record_path.read_text(encoding="utf-8"))


def pid_alive(pid: int) -> bool:
    if os.name == "nt":
        out = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
            capture_output=True,
            text=True,
        )
        return str(pid) in out.stdout
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def test_claude_reviewer_approves_with_scoped_readonly_flags_and_stdin_context(
    sample_repo: pathlib.Path, claude_env_builder: Any
) -> None:
    goal = 'Fix slugify " & echo INJECTED & " claude-marker-771'
    env = claude_env_builder.make_env(
        agy_turns=FIX_TURN,
        claude_turns=[APPROVE_ROUND],
    )
    proc, summary = run_cli(
        [
            "run",
            "--repo",
            str(sample_repo),
            "--goal",
            goal,
            "--test-cmd",
            TEST_CMD,
            "--reviewer",
            "claude",
            "--json",
        ],
        env,
    )
    assert proc.returncode == 0
    assert summary is not None
    assert summary["status"] == RunStatus.PASSED

    record = read_record(summary)
    assert record["config"]["engine"] == "agy"
    assert record["config"]["reviewer"] == "claude"
    assert record["tools"]["claude"] is not None
    assert record["tools"]["claude"]["version"] == "2.1.331"
    assert record["tools"]["codex"] is None
    raw_record_text = json.dumps(record)
    assert "total_cost_usd" not in raw_record_text
    assert "costUSD" not in raw_record_text
    assert "fake-user@example.invalid" not in raw_record_text

    assert claude_env_builder.get_codex_calls() == []
    claude_calls = claude_env_builder.get_claude_calls()
    assert len(claude_calls) == 1
    argv = claude_calls[0]["argv"]
    stdin = claude_calls[0]["stdin"]

    assert "-p" in argv
    assert argv[argv.index("--input-format") + 1] == "text"
    assert argv[argv.index("--output-format") + 1] == "json"
    assert "--json-schema" in argv
    assert "--restricted" in argv
    assert "--strict-mcp-config" in argv
    assert argv[argv.index("--tools") + 1] == ""
    assert "--disallowedTools" in argv
    assert ".env" in argv[argv.index("--disallowedTools") + 1]
    assert argv[argv.index("--permission-prompts") + 1] == "none"
    assert "--no-session-persistence" in argv
    assert "--dangerously-skip-permissions" not in argv
    assert not any("claude-marker-771" in part for part in argv)
    assert "claude-marker-771" in stdin
    assert "textkit/slug.py" in stdin and "re.findall" in stdin


def test_claude_reviewer_reject_then_fixed_and_approved(
    sample_repo: pathlib.Path, claude_env_builder: Any
) -> None:
    env = claude_env_builder.make_env(
        agy_turns=FIX_TURN,
        claude_turns=[REJECT_ROUND, APPROVE_ROUND],
    )
    proc, summary = run_cli(
        [
            "run",
            "--repo",
            str(sample_repo),
            "--goal",
            "Fix slugify",
            "--test-cmd",
            TEST_CMD,
            "--reviewer",
            "claude",
            "--retry-backoff",
            "0",
            "--json",
        ],
        env,
    )
    assert proc.returncode == 0
    assert summary is not None
    assert summary["status"] == RunStatus.PASSED

    record = read_record(summary)
    rounds = record["review"]["rounds"]
    assert len(rounds) == 2
    assert rounds[0]["approved"] is False
    assert rounds[1]["approved"] is True

    agy_calls = claude_env_builder.get_agy_calls()
    assert len(agy_calls) == 2
    assert "CLAUDE-FINDING-42" in agy_calls[1]["stdin"]


def test_claude_reviewer_rejected_twice_needs_human_review(
    sample_repo: pathlib.Path, claude_env_builder: Any
) -> None:
    env = claude_env_builder.make_env(
        agy_turns=FIX_TURN,
        claude_turns=[REJECT_ROUND],
    )
    proc, summary = run_cli(
        [
            "run",
            "--repo",
            str(sample_repo),
            "--goal",
            "Fix slugify",
            "--test-cmd",
            TEST_CMD,
            "--reviewer",
            "claude",
            "--retry-backoff",
            "0",
            "--json",
        ],
        env,
    )
    assert proc.returncode == 30
    assert summary is not None
    assert summary["status"] == RunStatus.NEEDS_HUMAN_REVIEW
    assert len(claude_env_builder.get_claude_calls()) == 2


def test_claude_reviewer_approved_with_blocker_is_inconsistent_rejection(
    sample_repo: pathlib.Path, claude_env_builder: Any
) -> None:
    env = claude_env_builder.make_env(
        agy_turns=FIX_TURN,
        claude_turns=[BLOCKER_ROUND, APPROVE_ROUND],
    )
    proc, summary = run_cli(
        [
            "run",
            "--repo",
            str(sample_repo),
            "--goal",
            "Fix slugify",
            "--test-cmd",
            TEST_CMD,
            "--reviewer",
            "claude",
            "--retry-backoff",
            "0",
            "--json",
        ],
        env,
    )
    assert proc.returncode == 0
    assert summary is not None
    assert summary["status"] == RunStatus.PASSED
    record = read_record(summary)
    assert record["review"]["rounds"][0]["inconsistent"] is True
    assert "CLAUDE-BLOCKER-99" in claude_env_builder.get_agy_calls()[1]["stdin"]


@pytest.mark.parametrize(
    "bad_round",
    [
        {"stdout_raw": "{not-valid-json"},
        {"verdict": {"approved": "not-a-bool", "summary": "bad", "findings": []}},
        {**APPROVE_ROUND, "is_error": True},
        {**APPROVE_ROUND, "exit_code": 1},
    ],
)
def test_claude_reviewer_malformed_or_error_is_review_error(
    sample_repo: pathlib.Path, claude_env_builder: Any, bad_round: dict[str, Any]
) -> None:
    env = claude_env_builder.make_env(
        agy_turns=FIX_TURN,
        claude_turns=[bad_round],
    )
    proc, summary = run_cli(
        [
            "run",
            "--repo",
            str(sample_repo),
            "--goal",
            "Fix slugify",
            "--test-cmd",
            TEST_CMD,
            "--reviewer",
            "claude",
            "--json",
        ],
        env,
    )
    assert proc.returncode == 31
    assert summary is not None
    assert summary["status"] == RunStatus.REVIEW_ERROR


def test_claude_reviewer_timeout_kills_process_and_returns_review_error(
    sample_repo: pathlib.Path, claude_env_builder: Any
) -> None:
    env = claude_env_builder.make_env(
        agy_turns=FIX_TURN,
        claude_turns=[{"sleep": 60}],
    )
    proc, summary = run_cli(
        [
            "run",
            "--repo",
            str(sample_repo),
            "--goal",
            "Fix slugify",
            "--test-cmd",
            TEST_CMD,
            "--reviewer",
            "claude",
            "--review-timeout",
            "2",
            "--json",
        ],
        env,
    )
    assert proc.returncode == 31
    assert summary is not None
    assert summary["status"] == RunStatus.REVIEW_ERROR
    claude_calls = claude_env_builder.get_claude_calls()
    assert len(claude_calls) == 1
    assert not pid_alive(claude_calls[0]["pid"])


def test_claude_missing_or_logged_out_fails_preflight_before_agy(
    sample_repo: pathlib.Path, claude_env_builder: Any, tmp_path: pathlib.Path
) -> None:
    missing_env = claude_env_builder.make_env(
        agy_turns=FIX_TURN,
        claude_turns=[APPROVE_ROUND],
        claude_cmd=[(tmp_path / "missing-claude.exe").as_posix()],
    )
    proc_missing, sum_missing = run_cli(
        [
            "run",
            "--repo",
            str(sample_repo),
            "--goal",
            "Fix slugify",
            "--test-cmd",
            TEST_CMD,
            "--reviewer",
            "claude",
            "--json",
        ],
        missing_env,
    )
    assert proc_missing.returncode == 40
    assert sum_missing is not None
    assert sum_missing["status"] == RunStatus.PREFLIGHT_FAILED
    assert claude_env_builder.get_agy_calls() == []

    logged_out_env = claude_env_builder.make_env(
        agy_turns=FIX_TURN,
        claude_turns=[APPROVE_ROUND],
        claude_logged_out=True,
    )
    proc_out, sum_out = run_cli(
        [
            "run",
            "--repo",
            str(sample_repo),
            "--goal",
            "Fix slugify",
            "--test-cmd",
            TEST_CMD,
            "--reviewer",
            "claude",
            "--json",
        ],
        logged_out_env,
    )
    assert proc_out.returncode == 40
    assert sum_out is not None
    assert sum_out["status"] == RunStatus.PREFLIGHT_FAILED
    assert "not signed in" in proc_out.stderr.lower()
    assert claude_env_builder.get_agy_calls() == []


def test_dual_reviewer_both_requires_unanimous_consensus(
    sample_repo: pathlib.Path, claude_env_builder: Any
) -> None:
    # Round 1: Codex approves, Claude rejects -> treated as rejection, findings fed back to agy
    # Round 2: Both Codex and Claude approve -> passed
    env = claude_env_builder.make_env(
        agy_turns=FIX_TURN,
        codex_rounds=[APPROVE_ROUND, APPROVE_ROUND],
        claude_turns=[REJECT_ROUND, APPROVE_ROUND],
    )
    proc, summary = run_cli(
        [
            "run",
            "--repo",
            str(sample_repo),
            "--goal",
            "Fix slugify",
            "--test-cmd",
            TEST_CMD,
            "--reviewer",
            "both",
            "--retry-backoff",
            "0",
            "--json",
        ],
        env,
    )
    assert proc.returncode == 0
    assert summary is not None
    assert summary["status"] == RunStatus.PASSED

    record = read_record(summary)
    assert record["config"]["reviewer"] == "both"
    assert record["tools"]["codex"] is not None
    assert record["tools"]["claude"] is not None
    rounds = record["review"]["rounds"]
    assert len(rounds) == 2
    assert rounds[0]["approved"] is False
    assert "codex" in rounds[0]["providers"]
    assert "claude" in rounds[0]["providers"]
    assert rounds[0]["providers"]["codex"]["approved"] is True
    assert rounds[0]["providers"]["claude"]["approved"] is False
    assert rounds[1]["approved"] is True

    agy_calls = claude_env_builder.get_agy_calls()
    assert len(agy_calls) == 2
    assert "CLAUDE-FINDING-42" in agy_calls[1]["stdin"]


def test_dual_reviewer_both_errors_if_either_reviewer_errors(
    sample_repo: pathlib.Path, claude_env_builder: Any
) -> None:
    env = claude_env_builder.make_env(
        agy_turns=FIX_TURN,
        codex_rounds=[{"raw": "corrupt-json"}],
        claude_turns=[APPROVE_ROUND],
    )
    proc, summary = run_cli(
        [
            "run",
            "--repo",
            str(sample_repo),
            "--goal",
            "Fix slugify",
            "--test-cmd",
            TEST_CMD,
            "--reviewer",
            "both",
            "--json",
        ],
        env,
    )
    assert proc.returncode == 31
    assert summary is not None
    assert summary["status"] == RunStatus.REVIEW_ERROR


def test_rerun_review_subcommand_supports_claude_and_both(
    sample_repo: pathlib.Path, claude_env_builder: Any
) -> None:
    env = claude_env_builder.make_env(
        agy_turns=FIX_TURN,
        codex_rounds=[APPROVE_ROUND],
        claude_turns=[APPROVE_ROUND],
    )
    proc, summary = run_cli(
        [
            "run",
            "--repo",
            str(sample_repo),
            "--goal",
            "Fix slugify",
            "--test-cmd",
            TEST_CMD,
            "--no-review",
            "--json",
        ],
        env,
    )
    assert proc.returncode == 0
    assert summary is not None
    run_id = summary["run_id"]

    r_proc, r_summary = run_cli(
        ["review", run_id, "--repo", str(sample_repo), "--reviewer", "both", "--json"],
        env,
    )
    assert r_proc.returncode == 0
    assert r_summary is not None
    assert r_summary["status"] == RunStatus.PASSED
    record = read_record(r_summary)
    assert len(record["review"]["rounds"]) == 1
    assert record["review"]["rounds"][0]["reviewer"] == "both"
    assert len(claude_env_builder.get_codex_calls()) == 1
    assert len(claude_env_builder.get_claude_calls()) == 1


def test_claude_engine_fixes_bug_and_passes_cross_family_codex_review(
    sample_repo: pathlib.Path, claude_env_builder: Any
) -> None:
    goal = 'Fix slugify " & echo INJECTED & " engine-claude-555'
    env = claude_env_builder.make_env(
        claude_turns=FIX_TURN,
        codex_rounds=[APPROVE_ROUND],
    )
    proc, summary = run_cli(
        [
            "run",
            "--repo",
            str(sample_repo),
            "--goal",
            goal,
            "--test-cmd",
            TEST_CMD,
            "--engine",
            "claude",
            "--reviewer",
            "codex",
            "--json",
        ],
        env,
    )
    assert proc.returncode == 0
    assert summary is not None
    assert summary["status"] == RunStatus.PASSED
    assert claude_env_builder.get_agy_calls() == []

    claude_calls = claude_env_builder.get_claude_calls()
    assert len(claude_calls) == 1
    argv = claude_calls[0]["argv"]
    stdin = claude_calls[0]["stdin"]

    assert "-p" in argv
    assert argv[argv.index("--permission-mode") + 1] == "acceptEdits"
    assert "--strict-mcp-config" in argv
    assert "--allowedTools" in argv
    assert "--disallowedTools" in argv
    assert argv[argv.index("--permission-prompts") + 1] == "none"
    assert "--no-session-persistence" in argv
    assert "--agents" in argv
    agents_spec = json.loads(argv[argv.index("--agents") + 1])
    assert set(agents_spec.keys()) == {"researcher", "builder", "validator"}
    assert "Edit" not in agents_spec["researcher"]["tools"]
    assert "Edit" not in agents_spec["validator"]["tools"]
    assert "--append-system-prompt" in argv
    assert "--dangerously-skip-permissions" not in argv
    assert not any("engine-claude-555" in part for part in argv)
    assert "engine-claude-555" in stdin

    record = read_record(summary)
    assert record["config"]["engine"] == "claude"
    assert record["config"]["reviewer"] == "codex"
    assert record["tools"]["claude"] is not None
    assert record["tools"]["codex"] is not None
    assert "total_cost_usd" not in json.dumps(record)


def test_claude_engine_self_review_blocked_in_preflight_and_rerun_review(
    sample_repo: pathlib.Path, claude_env_builder: Any
) -> None:
    env = claude_env_builder.make_env(
        claude_turns=FIX_TURN,
        codex_rounds=[APPROVE_ROUND],
    )
    # 1. Direct run with --engine claude --reviewer claude fails preflight
    proc, summary = run_cli(
        [
            "run",
            "--repo",
            str(sample_repo),
            "--goal",
            "Fix slugify",
            "--test-cmd",
            TEST_CMD,
            "--engine",
            "claude",
            "--reviewer",
            "claude",
            "--json",
        ],
        env,
    )
    assert proc.returncode == 40
    assert summary is not None
    assert summary["status"] == RunStatus.PREFLIGHT_FAILED
    assert claude_env_builder.get_claude_calls() == []

    # 2. Run with --engine claude --no-review succeeds, but rerun_review --reviewer claude refuses
    proc2, sum2 = run_cli(
        [
            "run",
            "--repo",
            str(sample_repo),
            "--goal",
            "Fix slugify",
            "--test-cmd",
            TEST_CMD,
            "--engine",
            "claude",
            "--no-review",
            "--json",
        ],
        env,
    )
    assert proc2.returncode == 0
    assert sum2 is not None
    assert sum2["status"] == RunStatus.PASSED_UNREVIEWED
    run_id = sum2["run_id"]
    calls_before_review = len(claude_env_builder.get_claude_calls())

    r_proc, r_sum = run_cli(
        ["review", run_id, "--repo", str(sample_repo), "--reviewer", "claude", "--json"],
        env,
    )
    assert r_proc.returncode == 31
    assert r_sum is not None
    assert r_sum["status"] == RunStatus.REVIEW_ERROR
    assert len(claude_env_builder.get_claude_calls()) == calls_before_review
    preserved = read_record(sum2)
    assert preserved["status"] == RunStatus.PASSED_UNREVIEWED


def test_claude_engine_turn_classifications(
    sample_repo: pathlib.Path, claude_env_builder: Any
) -> None:
    # 1. permission_denials -> permission_denied (20)
    denial_env = claude_env_builder.make_env(
        claude_turns=[
            {
                "permission_denials": [
                    {
                        "tool_name": "Bash",
                        "tool_use_id": "toolu_01",
                        "tool_input": {"command": "git push origin main"},
                    }
                ]
            }
        ]
    )
    p_den, s_den = run_cli(
        [
            "run",
            "--repo",
            str(sample_repo),
            "--goal",
            "Fix slugify",
            "--test-cmd",
            TEST_CMD,
            "--engine",
            "claude",
            "--no-review",
            "--max-attempts",
            "1",
            "--json",
        ],
        denial_env,
    )
    assert p_den.returncode == 20
    assert s_den is not None
    assert s_den["status"] == RunStatus.PERMISSION_DENIED
    rec_den = read_record(s_den)
    assert len(rec_den["attempts"][0]["claude"]["denied_actions"]) == 1

    # 2. is_error: true -> agent_error (22)
    err_env = claude_env_builder.make_env(claude_turns=[{"is_error": True, "response": "API fail"}])
    p_err, s_err = run_cli(
        [
            "run",
            "--repo",
            str(sample_repo),
            "--goal",
            "Fix slugify",
            "--test-cmd",
            TEST_CMD,
            "--engine",
            "claude",
            "--no-review",
            "--max-attempts",
            "1",
            "--json",
        ],
        err_env,
    )
    assert p_err.returncode == 22
    assert s_err is not None
    assert s_err["status"] == RunStatus.AGENT_ERROR

    # 3. malformed stdout -> protocol_error (23)
    proto_env = claude_env_builder.make_env(claude_turns=[{"stdout_raw": "not-json"}])
    p_pro, s_pro = run_cli(
        [
            "run",
            "--repo",
            str(sample_repo),
            "--goal",
            "Fix slugify",
            "--test-cmd",
            TEST_CMD,
            "--engine",
            "claude",
            "--no-review",
            "--max-attempts",
            "1",
            "--json",
        ],
        proto_env,
    )
    assert p_pro.returncode == 23
    assert s_pro is not None
    assert s_pro["status"] == RunStatus.PROTOCOL_ERROR

    # 4. timeout -> timeout (21) and process tree terminated
    t_env = claude_env_builder.make_env(claude_turns=[{"sleep": 60}])
    p_to, s_to = run_cli(
        [
            "run",
            "--repo",
            str(sample_repo),
            "--goal",
            "Fix slugify",
            "--test-cmd",
            TEST_CMD,
            "--engine",
            "claude",
            "--no-review",
            "--max-attempts",
            "1",
            "--timeout",
            "2",
            "--json",
        ],
        t_env,
    )
    assert p_to.returncode == 21
    assert s_to is not None
    assert s_to["status"] == RunStatus.TIMEOUT
    last_pid = claude_env_builder.get_claude_calls()[-1]["pid"]
    assert not pid_alive(last_pid)


def test_team_toml_engine_and_reviewer_config_and_invalid_values(
    sample_repo: pathlib.Path, claude_env_builder: Any
) -> None:
    agents_dir = sample_repo / ".agents"
    agents_dir.mkdir(parents=True, exist_ok=True)
    (agents_dir / "team.toml").write_text(
        f'test_cmd = "{TEST_CMD}"\nengine = "claude"\nreviewer = "both"\n',
        encoding="utf-8",
    )
    git_run(sample_repo, "add", "-A")
    git_run(sample_repo, "commit", "-qm", "configure claude engine and dual review")

    env = claude_env_builder.make_env(
        claude_turns=[FIX_TURN[0], APPROVE_ROUND],
        codex_rounds=[APPROVE_ROUND],
    )
    proc, summary = run_cli(
        ["run", "--repo", str(sample_repo), "--goal", "Fix slugify", "--json"],
        env,
    )
    assert proc.returncode == 0
    assert summary is not None
    assert summary["status"] == RunStatus.PASSED
    record = read_record(summary)
    assert record["config"]["engine"] == "claude"
    assert record["config"]["reviewer"] == "both"

    # Invalid reviewer value in team.toml fails preflight (40)
    (agents_dir / "team.toml").write_text(
        f'test_cmd = "{TEST_CMD}"\nreviewer = "invalid-provider"\n',
        encoding="utf-8",
    )
    git_run(sample_repo, "add", "-A")
    git_run(sample_repo, "commit", "-qm", "invalid reviewer in team.toml")

    p_bad, s_bad = run_cli(
        ["run", "--repo", str(sample_repo), "--goal", "Fix slugify", "--json"],
        env,
    )
    assert p_bad.returncode == 40
    assert s_bad is not None
    assert s_bad["status"] == RunStatus.PREFLIGHT_FAILED


def test_cpc_fix_claude_reviewer_denial_blocks_approval_and_scrubs_usd_artifacts(
    sample_repo: pathlib.Path, claude_env_builder: Any
) -> None:
    # Reviewer returning approved=True alongside a permission_denial must NOT pass in round 1
    denial_approve_round = {
        "verdict": {"approved": True, "summary": "Approved despite denial", "findings": []},
        "permission_denials": [
            {"tool_name": "Read", "tool_use_id": "toolu_1", "tool_input": {"file_path": ".env"}}
        ],
    }
    env = claude_env_builder.make_env(
        agy_turns=FIX_TURN,
        claude_turns=[denial_approve_round, APPROVE_ROUND],
    )
    proc, summary = run_cli(
        [
            "run",
            "--repo",
            str(sample_repo),
            "--goal",
            "Fix slugify",
            "--test-cmd",
            TEST_CMD,
            "--reviewer",
            "claude",
            "--retry-backoff",
            "0",
            "--json",
        ],
        env,
    )
    assert proc.returncode == 0
    assert summary is not None
    rec = read_record(summary)
    assert len(rec["review"]["rounds"]) == 2
    assert rec["review"]["rounds"][0]["approved"] is False
    assert rec["review"]["rounds"][1]["approved"] is True

    # Verify stored stdout artifacts have total_cost_usd / costUSD scrubbed
    run_dir = pathlib.Path(summary["record_path"]).parent
    for artifact in run_dir.glob("*claude*stdout.txt"):
        txt = artifact.read_text(encoding="utf-8")
        assert "total_cost_usd" not in txt
        assert "costUSD" not in txt


def test_cpc_fix_claude_empty_envelope_and_config_self_review_unit(
    sample_repo: pathlib.Path, claude_env_builder: Any
) -> None:
    from multiagent_kit.config import ConfigError, RunConfig

    with pytest.raises(ConfigError, match="Cross-family review required"):
        RunConfig.load(
            repo=sample_repo,
            goal="self review unit check",
            test_cmd=TEST_CMD,
            engine="claude",
            reviewer="claude",
        )

    # Empty {} stdout from claude engine -> protocol_error (23)
    env = claude_env_builder.make_env(claude_turns=[{"stdout_raw": "{}"}])
    proc, summary = run_cli(
        [
            "run",
            "--repo",
            str(sample_repo),
            "--goal",
            "Fix slugify",
            "--test-cmd",
            TEST_CMD,
            "--engine",
            "claude",
            "--no-review",
            "--max-attempts",
            "1",
            "--json",
        ],
        env,
    )
    assert proc.returncode == 23
    assert summary is not None
    assert summary["status"] == RunStatus.PROTOCOL_ERROR

    # Non-string result in envelope -> protocol_error (23)
    env_null = claude_env_builder.make_env(
        claude_turns=[{"stdout_raw": '{"type":"result","is_error":false,"result":null}'}]
    )
    p_null, s_null = run_cli(
        [
            "run",
            "--repo",
            str(sample_repo),
            "--goal",
            "Fix slugify",
            "--test-cmd",
            TEST_CMD,
            "--engine",
            "claude",
            "--no-review",
            "--max-attempts",
            "1",
            "--json",
        ],
        env_null,
    )
    assert p_null.returncode == 23
    assert s_null is not None
    assert s_null["status"] == RunStatus.PROTOCOL_ERROR

    # Truncated stdout cost field scrubbed by regex fallback
    from multiagent_kit.claude import scrub_claude_stdout

    partial = '{"type":"result","total_cost_usd":0.42,"costUSD":0.42,"truncated'
    scrubbed = scrub_claude_stdout(partial)
    assert "total_cost_usd" not in scrubbed
    assert "costUSD" not in scrubbed
