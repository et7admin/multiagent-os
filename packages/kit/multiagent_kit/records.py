from __future__ import annotations

import json
import pathlib
from typing import Any

from multiagent_kit.constants import RECORD_SCHEMA


def create_record_data(
    run_id: str,
    goal: str,
    repo_path: str,
    base_commit: str | None,
    branch: str | None,
    worktree: str | None,
    agy_path: str | None,
    agy_version: str | None,
    test_cmd: str,
    protected: list[str],
    forbidden_added: list[str],
    max_attempts: int,
    timeout_s: float,
    gate_timeout_s: float,
    review_status: str,
    baseline: dict[str, Any] | None,
    attempts: list[dict[str, Any]],
    status: str,
    exit_code: int,
    started_at: str,
    finished_at: str,
    codex_path: str | None = None,
    codex_version: str | None = None,
    claude_path: str | None = None,
    claude_version: str | None = None,
    review: dict[str, Any] | None = None,
    review_timeout_s: float = 600.0,
    engine: str = "agy",
    reviewer: str = "codex",
) -> dict[str, Any]:
    return {
        "schema": RECORD_SCHEMA,
        "run_id": run_id,
        "goal": goal,
        "repo": repo_path,
        "base_commit": base_commit,
        "branch": branch,
        "worktree": worktree,
        "tools": {
            "agy": (
                {
                    "path": agy_path,
                    "version": agy_version,
                }
                if agy_path
                else None
            ),
            "codex": (
                {
                    "path": codex_path,
                    "version": codex_version,
                }
                if codex_path
                else None
            ),
            "claude": (
                {
                    "path": claude_path,
                    "version": claude_version,
                }
                if claude_path
                else None
            ),
        },
        "config": {
            "engine": engine,
            "reviewer": reviewer,
            "test_cmd": test_cmd,
            "protected": protected,
            "forbidden_added": forbidden_added,
            "max_attempts": max_attempts,
            "timeout_s": timeout_s,
            "gate_timeout_s": gate_timeout_s,
            "review_timeout_s": review_timeout_s,
            "review": review_status,
        },
        "baseline": baseline,
        "attempts": attempts,
        "review": review,
        "status": status,
        "exit_code": exit_code,
        "started_at": started_at,
        "finished_at": finished_at,
    }


def write_run_record(
    repo: pathlib.Path,
    run_id: str,
    record_data: dict[str, Any],
    artifacts: dict[str, str],
) -> pathlib.Path:
    runs_dir = repo.resolve() / ".multiagent-kit" / "runs" / run_id
    runs_dir.mkdir(parents=True, exist_ok=True)

    for filename, content in artifacts.items():
        file_path = runs_dir / filename
        file_path.write_text(content, encoding="utf-8")

    record_path = runs_dir / "record.json"
    record_path.write_text(json.dumps(record_data, indent=2) + "\n", encoding="utf-8")
    return record_path
