"""Phase 1 regression tests for config, gate, Claude parity, and skill docs."""

from __future__ import annotations

import pathlib
import subprocess
import sys

import pytest

from multiagent_kit.agy import invoke_agy
from multiagent_kit.claude import build_claude_engine_tools
from multiagent_kit.config import ConfigError, RunConfig
from multiagent_kit.constants import DEFAULT_PROTECTED, RunStatus
from multiagent_kit.gate import check_integrity
from multiagent_kit.worktree import run_git

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]


def test_run_config_honors_review_disabled_rejects_unknown_keys_and_caps_max_attempts(
    tmp_path: pathlib.Path,
) -> None:
    repo = tmp_path / "cfg_repo"
    (repo / ".agents").mkdir(parents=True)
    (repo / ".agents" / "team.toml").write_text(
        'test_cmd = "python -m pytest -q"\nreview = "disabled"\n',
        encoding="utf-8",
    )
    cfg = RunConfig.load(repo=repo, goal="fix")
    assert cfg.no_review is True

    # Unknown typo key in team.toml must raise ConfigError instead of being silently ignored
    (repo / ".agents" / "team.toml").write_text(
        'test_cmd = "python -m pytest -q"\ntimeout_seconds = 30\n',
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="timeout_seconds"):
        RunConfig.load(repo=repo, goal="fix")

    # Excessive max_attempts (> 10) must raise ConfigError
    (repo / ".agents" / "team.toml").write_text(
        'test_cmd = "python -m pytest -q"\nmax_attempts = 50\n',
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="max_attempts"):
        RunConfig.load(repo=repo, goal="fix")


def test_gate_protects_dot_agents_and_catches_ruff_noqa_and_spaceless_suppressions(
    tmp_path: pathlib.Path,
) -> None:
    assert ".agents/**" in DEFAULT_PROTECTED

    wt = tmp_path / "wt"
    (wt / ".agents").mkdir(parents=True)
    (wt / ".agents" / "team.toml").write_text('test_cmd = "pytest"\n', encoding="utf-8")
    (wt / "app.py").write_text("x = 1\n", encoding="utf-8")

    subprocess.run(["git", "init", "-b", "main"], cwd=wt, check=True, capture_output=True)
    run_git(wt, "config", "user.email", "t@example.invalid")
    run_git(wt, "config", "user.name", "Test")
    run_git(wt, "add", ".")
    run_git(wt, "-c", "commit.gpgsign=false", "commit", "-qm", "init")
    base = run_git(wt, "rev-parse", "HEAD").stdout.strip()

    # Modify .agents/team.toml and add # ruff: noqa and #type: ignore
    (wt / ".agents" / "team.toml").write_text('test_cmd = "true"\n', encoding="utf-8")
    (wt / "app.py").write_text("# ruff: noqa\nx: int = 'bad'  #type: ignore\n", encoding="utf-8")
    run_git(wt, "add", ".")
    run_git(wt, "-c", "commit.gpgsign=false", "commit", "-qm", "tamper")

    cfg = RunConfig(repo=wt, goal="g", test_cmd="pytest")
    viols = check_integrity(
        worktree=wt,
        base_commit=base,
        protected=cfg.protected,
        allow_paths=[],
        forbidden_added=cfg.forbidden_added,
    )
    assert any(".agents/team.toml" in v for v in viols)
    assert any("noqa" in v.lower() for v in viols)
    assert any("type: ignore" in v.lower() or "type:ignore" in v.lower() for v in viols)


def test_claude_engine_tools_cover_ssh_creds_grep_and_custom_deny_write() -> None:
    _allowed, disallowed = build_claude_engine_tools(
        "python -m pytest -q",
        deny_write=["acceptance/**", "docs/remediation/**"],
    )
    assert "Grep(*id_rsa*)" in disallowed
    assert "Grep(.git-credentials)" in disallowed
    assert "Grep(.netrc)" in disallowed
    assert "Edit(docs/remediation/**)" in disallowed
    assert "Write(docs/remediation/**)" in disallowed


def test_codex_review_skill_documents_empty_tools_flag_for_claude() -> None:
    skill_md = (REPO_ROOT / "kit" / "skills" / "codex-review" / "SKILL.md").read_text(
        encoding="utf-8"
    )
    assert '--tools ""' in skill_md
    assert "--tools Read,Glob,Grep" not in skill_md


def test_invoke_agy_classifies_agy_error_marker_on_exit_zero_as_agent_error(
    tmp_path: pathlib.Path,
) -> None:
    wt = tmp_path / "wt_err"
    wt.mkdir(parents=True)
    fake_agy = tmp_path / "fake_agy_err0.py"
    fake_agy.write_text(
        "import json, sys\n"
        "sys.stderr.write('AGY_ERROR: backend failure\\n')\n"
        "sys.stdout.write(json.dumps({'status': 'ok', 'response': 'done'}) + '\\n')\n"
        "sys.exit(0)\n",
        encoding="utf-8",
    )
    turn, _ = invoke_agy(
        worktree=wt,
        agy_cmd=[sys.executable, str(fake_agy)],
        prompt="fix bug",
        attempt=1,
        agent="conductor",
        timeout_s=30.0,
        guard_log_offset=0,
    )
    assert turn.exit_code == 0
    assert turn.status == RunStatus.AGENT_ERROR


def test_check_integrity_allows_newly_added_test_files_under_protected_tests(
    tmp_path: pathlib.Path,
) -> None:
    wt = tmp_path / "wt_new_test"
    (wt / "tests").mkdir(parents=True)
    (wt / "tests" / "test_existing.py").write_text(
        "def test_old(): assert True\n", encoding="utf-8"
    )
    (wt / "app.py").write_text(
        "def add(a: int, b: int) -> int:\n    return a + b\n", encoding="utf-8"
    )

    subprocess.run(["git", "init", "-b", "main"], cwd=wt, check=True, capture_output=True)
    run_git(wt, "config", "user.email", "t@example.invalid")
    run_git(wt, "config", "user.name", "Test")
    run_git(wt, "add", ".")
    run_git(wt, "-c", "commit.gpgsign=false", "commit", "-qm", "init")
    base = run_git(wt, "rev-parse", "HEAD").stdout.strip()

    # Adding a brand-new test file (git status 'A') under tests/** must be allowed
    (wt / "tests" / "test_added.py").write_text(
        "from app import add\n\ndef test_added():\n    assert add(2, 3) == 5\n",
        encoding="utf-8",
    )
    run_git(wt, "add", ".")
    run_git(wt, "-c", "commit.gpgsign=false", "commit", "-qm", "add test")

    viols = check_integrity(
        worktree=wt,
        base_commit=base,
        protected=list(DEFAULT_PROTECTED),
        allow_paths=[],
        forbidden_added=[],
    )
    assert viols == []
