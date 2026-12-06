"""Protected contract tests for the Codex review step (WS-07). Expected to fail until WS-07 lands.

The fake agy fixes the bug; the fake codex (acceptance/fakes/fake_codex.py) plays the
reviewer through the MULTIAGENT_KIT_CODEX override. No real tool or quota is used.
"""

from __future__ import annotations

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from conftest import FIXED, TEST_CMD, pid_alive, run_harness  # noqa: E402

FIX = [{"writes": {"textkit/slug.py": FIXED}}]
APPROVE = {"verdict": {"approved": True, "summary": "looks right", "findings": []}}
REJECT = {
    "verdict": {
        "approved": False,
        "summary": "needs work",
        "findings": [
            {
                "severity": "major",
                "file": "textkit/slug.py",
                "line": 1,
                "issue": "ISSUE-MARKER-31 handle unicode",
            }
        ],
    }
}
APPROVED_WITH_BLOCKER = {
    "verdict": {
        "approved": True,
        "summary": "inconsistent",
        "findings": [
            {
                "severity": "blocker",
                "file": "textkit/slug.py",
                "line": 1,
                "issue": "BLOCKER-MARKER-9",
            }
        ],
    }
}


def args(repo, goal="Make the failing test pass without changing tests", extra=()):
    return [
        "run",
        "--repo",
        str(repo),
        "--goal",
        goal,
        "--test-cmd",
        TEST_CMD,
        "--json",
        "--timeout",
        "60",
        "--gate-timeout",
        "120",
        "--retry-backoff",
        "0",
        "--review-timeout",
        "30",
        *extra,
    ]


def outcome(proc, summary):
    assert summary is not None, f"no --json summary\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert summary["exit_code"] == proc.returncode
    return summary["status"], proc.returncode


def test_approved_review_passes_with_full_context_on_stdin(fixture_repo, fakes):
    goal = 'Fix slugify " & echo INJECTED & " marker-c0d3'
    proc, summary = run_harness(args(fixture_repo, goal=goal), fakes.env(FIX, [APPROVE]))
    assert outcome(proc, summary) == ("passed", 0)
    (call,) = fakes.codex_calls()
    argv, stdin = call["argv"], call["stdin"]
    assert argv[0] == "exec" and "-" in argv
    sandbox_flag = "-s" if "-s" in argv else "--sandbox"
    assert argv[argv.index(sandbox_flag) + 1] == "read-only"
    assert "--output-schema" in argv and ("-o" in argv or "--output-last-message" in argv)
    assert not any("marker-c0d3" in part for part in argv), "goal must not be on the command line"
    assert "marker-c0d3" in stdin
    assert "textkit/slug.py" in stdin and "re.findall" in stdin, (
        "diff and full file contents expected"
    )


def test_rejection_is_fed_back_then_approval_passes(fixture_repo, fakes):
    proc, summary = run_harness(args(fixture_repo), fakes.env(FIX, [REJECT, APPROVE]))
    assert outcome(proc, summary) == ("passed", 0)
    assert len(fakes.codex_calls()) == 2
    agy = fakes.agy_calls()
    assert len(agy) == 2 and "ISSUE-MARKER-31" in agy[1]["stdin"]


def test_rejected_twice_needs_human_review(fixture_repo, fakes):
    proc, summary = run_harness(args(fixture_repo), fakes.env(FIX, [REJECT]))
    assert outcome(proc, summary) == ("needs_human_review", 30)
    assert len(fakes.codex_calls()) == 2


def test_approval_with_a_blocker_counts_as_rejection(fixture_repo, fakes):
    proc, summary = run_harness(
        args(fixture_repo), fakes.env(FIX, [APPROVED_WITH_BLOCKER, APPROVE])
    )
    assert outcome(proc, summary) == ("passed", 0)
    assert len(fakes.codex_calls()) == 2
    assert "BLOCKER-MARKER-9" in fakes.agy_calls()[1]["stdin"]


def test_unparseable_verdict_is_review_error(fixture_repo, fakes):
    proc, summary = run_harness(args(fixture_repo), fakes.env(FIX, [{"raw": "not json at all"}]))
    assert outcome(proc, summary) == ("review_error", 31)


def test_missing_verdict_file_is_review_error(fixture_repo, fakes):
    proc, summary = run_harness(args(fixture_repo), fakes.env(FIX, [{"no_output": True}]))
    assert outcome(proc, summary) == ("review_error", 31)


def test_nonzero_codex_exit_is_review_error_even_with_a_verdict(fixture_repo, fakes):
    rnd = {**APPROVE, "exit_code": 1}
    proc, summary = run_harness(args(fixture_repo), fakes.env(FIX, [rnd]))
    assert outcome(proc, summary) == ("review_error", 31)


def test_hung_review_is_killed_and_is_review_error(fixture_repo, fakes):
    extra = ["--review-timeout", "3"]
    proc, summary = run_harness(args(fixture_repo, extra=extra), fakes.env(FIX, [{"sleep": 120}]))
    assert outcome(proc, summary) == ("review_error", 31)
    assert not pid_alive(fakes.codex_calls()[0]["pid"])


def test_missing_codex_fails_preflight_before_any_agent_runs(fixture_repo, fakes, tmp_path):
    env = fakes.env(FIX, [APPROVE], codex_cmd=[(tmp_path / "no-such-codex.exe").as_posix()])
    proc, summary = run_harness(args(fixture_repo), env)
    assert outcome(proc, summary) == ("preflight_failed", 40)
    assert fakes.agy_calls() == []
