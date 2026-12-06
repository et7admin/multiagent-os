from __future__ import annotations

import json
import os
import pathlib
import sys
import time
from datetime import UTC, datetime
from typing import Any

from multiagent_kit.agy import (
    ResolvedTool,
    ToolResolutionError,
    build_initial_prompt,
    build_retry_prompt,
    invoke_agy,
    resolve_agy,
)
from multiagent_kit.claude import invoke_claude, resolve_claude
from multiagent_kit.config import RunConfig
from multiagent_kit.constants import STATUS_EXIT_CODES, RunStatus
from multiagent_kit.gate import check_integrity, get_ignored_paths, run_test_cmd
from multiagent_kit.records import create_record_data, write_run_record
from multiagent_kit.review import (
    build_review_feedback_prompt,
    execute_review_round,
    resolve_codex,
)
from multiagent_kit.worktree import (
    commit_worktree_attempt,
    create_worktree,
    generate_run_id,
    get_base_commit,
    get_diff_stat,
    get_diff_text,
    is_git_repo,
    is_repo_clean,
)


def execute_run(
    config: RunConfig, review_timeout: float | None = None
) -> tuple[str, int, pathlib.Path | None]:
    run_id = generate_run_id()
    started_at = datetime.now(UTC).isoformat()
    repo_dir = config.repo.resolve()

    if config.dry_run:
        print("=== DRY RUN — nothing executed ===")
        print(f"Run ID: {run_id}")
        print(f"Repository: {repo_dir}")
        print(f"Goal: {config.goal}")
        print(f"Engine: {config.engine}")
        print(f"Reviewer: {'skipped_by_user' if config.no_review else config.reviewer}")
        print(f"Test command: {config.test_cmd}")
        print(f"Max attempts: {config.max_attempts}")
        print(f"Timeout (s): {config.timeout_s}")
        print(f"Gate timeout (s): {config.gate_timeout_s}")
        print(f"Retry backoff (s): {config.retry_backoff_s}")
        print(f"Agent: {config.agent}")
        print(f"Review: {'skipped_by_user' if config.no_review else 'enabled'}")
        return "dry_run", 0, None

    # Track record fields
    base_commit: str | None = None
    branch_name: str | None = None
    worktree_path: pathlib.Path | None = None
    baseline_record: dict[str, Any] | None = None
    attempts_records: list[dict[str, Any]] = []
    artifacts: dict[str, str] = {}
    resolved_agy: ResolvedTool | None = None
    agy_path_for_record: str | None = "agy" if config.engine == "agy" else None
    agy_ver_for_record: str | None = None
    resolved_codex: ResolvedTool | None = None
    codex_path_for_record: str | None = None
    codex_ver_for_record: str | None = None
    resolved_claude: ResolvedTool | None = None
    claude_path_for_record: str | None = None
    claude_ver_for_record: str | None = None
    review_rounds: list[dict[str, Any]] = []
    review_record: dict[str, Any] | None = None
    rev_timeout: float = review_timeout if review_timeout is not None else config.review_timeout_s

    def record_and_return(status: str) -> tuple[str, int, pathlib.Path]:
        finished_at = datetime.now(UTC).isoformat()
        exit_code = STATUS_EXIT_CODES.get(status, 1)
        record_data = create_record_data(
            run_id=run_id,
            goal=config.goal,
            repo_path=str(repo_dir),
            base_commit=base_commit,
            branch=branch_name,
            worktree=str(worktree_path) if worktree_path else None,
            agy_path=agy_path_for_record,
            agy_version=agy_ver_for_record,
            test_cmd=config.test_cmd or "",
            protected=config.protected,
            forbidden_added=config.forbidden_added,
            max_attempts=config.max_attempts,
            timeout_s=config.timeout_s,
            gate_timeout_s=config.gate_timeout_s,
            review_status="skipped_by_user" if config.no_review else "enabled",
            baseline=baseline_record,
            attempts=attempts_records,
            status=status,
            exit_code=exit_code,
            started_at=started_at,
            finished_at=finished_at,
            codex_path=codex_path_for_record,
            codex_version=codex_ver_for_record,
            claude_path=claude_path_for_record,
            claude_version=claude_ver_for_record,
            review=review_record,
            review_timeout_s=rev_timeout,
            engine=config.engine,
            reviewer=config.reviewer,
        )
        rec_path = write_run_record(repo_dir, run_id, record_data, artifacts)
        return status, exit_code, rec_path

    # Step 1: Preflight checks
    if config.engine == "claude" and not config.no_review and config.reviewer == "claude":
        print(
            "Preflight failed: Cross-family review required: engine 'claude' cannot use "
            "reviewer 'claude' alone; use --reviewer codex, --reviewer both, or --no-review.",
            file=sys.stderr,
        )
        return record_and_return(RunStatus.PREFLIGHT_FAILED)

    if not is_git_repo(repo_dir):
        print(
            f"Preflight failed: {repo_dir} is not a valid git repository",
            file=sys.stderr,
        )
        return record_and_return(RunStatus.PREFLIGHT_FAILED)

    if not is_repo_clean(repo_dir):
        print(
            "Preflight failed: repository working tree is dirty",
            file=sys.stderr,
        )
        return record_and_return(RunStatus.PREFLIGHT_FAILED)

    if not config.test_cmd or not config.test_cmd.strip():
        print(
            "Preflight failed: no test command configured",
            file=sys.stderr,
        )
        return record_and_return(RunStatus.PREFLIGHT_FAILED)

    if config.engine == "agy":
        try:
            resolved_agy = resolve_agy()
            agy_path_for_record = resolved_agy.display_path
            agy_ver_for_record = resolved_agy.version
        except ToolResolutionError as exc:
            print(f"Preflight failed: {exc}", file=sys.stderr)
            override = os.environ.get("MULTIAGENT_KIT_AGY")
            if override:
                agy_path_for_record = override
            return record_and_return(RunStatus.PREFLIGHT_FAILED)
    else:
        try:
            resolved_claude = resolve_claude()
            claude_path_for_record = resolved_claude.display_path
            claude_ver_for_record = resolved_claude.version
        except ToolResolutionError as exc:
            print(f"Preflight failed: {exc}", file=sys.stderr)
            override = os.environ.get("MULTIAGENT_KIT_CLAUDE")
            if override:
                claude_path_for_record = override
            return record_and_return(RunStatus.PREFLIGHT_FAILED)

    if not config.no_review:
        if config.reviewer in ("codex", "both"):
            try:
                resolved_codex = resolve_codex()
                codex_path_for_record = resolved_codex.display_path
                codex_ver_for_record = resolved_codex.version
            except ToolResolutionError as exc:
                print(f"Preflight failed: {exc}", file=sys.stderr)
                override = os.environ.get("MULTIAGENT_KIT_CODEX")
                if override:
                    codex_path_for_record = override
                return record_and_return(RunStatus.PREFLIGHT_FAILED)

        if config.reviewer in ("claude", "both") and resolved_claude is None:
            try:
                resolved_claude = resolve_claude()
                claude_path_for_record = resolved_claude.display_path
                claude_ver_for_record = resolved_claude.version
            except ToolResolutionError as exc:
                print(f"Preflight failed: {exc}", file=sys.stderr)
                override = os.environ.get("MULTIAGENT_KIT_CLAUDE")
                if override:
                    claude_path_for_record = override
                return record_and_return(RunStatus.PREFLIGHT_FAILED)

    # Step 2: Isolate (worktree)
    try:
        base_commit = get_base_commit(repo_dir)
        worktree_path, branch_name = create_worktree(repo_dir, run_id, base_commit)
    except Exception as exc:
        print(f"Failed to create worktree: {exc}", file=sys.stderr)
        return record_and_return(RunStatus.INTERNAL_ERROR)

    # Step 2b: Persist harness-owned run-meta.json when allow_paths are configured
    if config.allow_paths:
        wt_meta_dir = worktree_path / ".multiagent-kit"
        wt_meta_dir.mkdir(parents=True, exist_ok=True)
        (wt_meta_dir / "run-meta.json").write_text(
            json.dumps(
                {"run_id": run_id, "allow_paths": list(config.allow_paths)},
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )

    # Step 3: Baseline
    try:
        base_exit, base_dur, base_out, base_timed_out = run_test_cmd(
            worktree_path, config.test_cmd, config.gate_timeout_s
        )
        artifacts["baseline.txt"] = base_out
        baseline_record = {
            "exit_code": base_exit,
            "duration_s": base_dur,
            "output_path": "baseline.txt",
        }
        if base_timed_out:
            print("Baseline test command timed out", file=sys.stderr)
            return record_and_return(RunStatus.TIMEOUT)
        baseline_ignored = get_ignored_paths(worktree_path)
    except FileNotFoundError as exc:
        print(f"Preflight failed: test command cannot start: {exc}", file=sys.stderr)
        return record_and_return(RunStatus.PREFLIGHT_FAILED)
    except Exception as exc:
        print(f"Baseline error: {exc}", file=sys.stderr)
        return record_and_return(RunStatus.INTERNAL_ERROR)

    # Step 4-7: Attempts loop
    guard_log_offset = 0
    last_failure_output = ""
    last_violations: list[str] = []
    final_status = RunStatus.FAILED_GATE

    active_worktree = worktree_path
    active_base_commit = base_commit

    def run_engine_turn(attempt_n: int, turn_prompt: str) -> tuple[Any, dict[str, Any]]:
        nonlocal guard_log_offset
        if config.engine == "agy":
            assert resolved_agy is not None
            turn_res, guard_log_offset = invoke_agy(
                worktree=active_worktree,
                agy_cmd=resolved_agy.cmd_prefix,
                prompt=turn_prompt,
                attempt=attempt_n,
                agent=config.agent,
                timeout_s=config.timeout_s,
                guard_log_offset=guard_log_offset,
            )
            stdout_file = f"attempt-{attempt_n}-agy-stdout.txt"
            stderr_file = f"attempt-{attempt_n}-agy-stderr.txt"
        else:
            assert resolved_claude is not None
            turn_res, guard_log_offset = invoke_claude(
                worktree=active_worktree,
                claude_cmd=resolved_claude.cmd_prefix,
                prompt=turn_prompt,
                attempt=attempt_n,
                agent=config.agent,
                test_cmd=config.test_cmd or "",
                timeout_s=config.timeout_s,
                guard_log_offset=guard_log_offset,
                deny_write=config.deny_write,
            )
            stdout_file = f"attempt-{attempt_n}-claude-stdout.txt"
            stderr_file = f"attempt-{attempt_n}-claude-stderr.txt"

        artifacts[stdout_file] = turn_res.stdout
        artifacts[stderr_file] = turn_res.stderr
        turn_rec = {
            "argv": turn_res.argv,
            "exit_code": turn_res.exit_code,
            "duration_s": turn_res.duration_s,
            "timed_out": turn_res.timed_out,
            "stdout_path": stdout_file,
            "stderr_path": stderr_file,
            "conversation_id": turn_res.conversation_id,
            "denied_actions": turn_res.denied_actions,
            "usage": turn_res.usage,
        }
        return turn_res, turn_rec

    def make_attempt_entry(
        attempt_n: int, turn_rec: dict[str, Any], gate_rec: dict[str, Any]
    ) -> dict[str, Any]:
        if config.engine == "agy":
            return {"n": attempt_n, "agy": turn_rec, "gate": gate_rec}
        return {
            "n": attempt_n,
            "engine": config.engine,
            config.engine: turn_rec,
            "gate": gate_rec,
        }

    empty_gate_record: dict[str, Any] = {
        "exit_code": None,
        "duration_s": 0.0,
        "output_path": None,
        "diff_stat": "",
        "integrity_violations": [],
    }

    for attempt_num in range(1, config.max_attempts + 1):
        if attempt_num > 1:
            wait_s = config.retry_backoff_s if attempt_num == 2 else 3.0 * config.retry_backoff_s
            if wait_s > 0:
                time.sleep(wait_s)
            prompt = build_retry_prompt(
                config.goal,
                config.test_cmd,
                last_failure_output,
                last_violations,
                base_commit=active_base_commit,
                protected=config.protected,
            )
        else:
            prompt = build_initial_prompt(
                config.goal,
                config.test_cmd,
                config.protected,
                allow_paths=config.allow_paths,
            )

        turn_result, engine_attempt_record = run_engine_turn(attempt_num, prompt)

        if turn_result.status is not None:
            final_status = turn_result.status
            attempts_records.append(
                make_attempt_entry(attempt_num, engine_attempt_record, dict(empty_gate_record))
            )
            break

        # Step 6: Gate checks
        try:
            commit_worktree_attempt(worktree_path, attempt_num)

            diff_text = get_diff_text(worktree_path, base_commit)
            diff_stat = get_diff_stat(worktree_path, base_commit)

            if not diff_text.strip():
                final_status = RunStatus.EMPTY_DIFF
                attempts_records.append(
                    make_attempt_entry(attempt_num, engine_attempt_record, dict(empty_gate_record))
                )
                break

            violations = check_integrity(
                worktree=worktree_path,
                base_commit=base_commit,
                protected=config.protected,
                allow_paths=config.allow_paths,
                forbidden_added=config.forbidden_added,
                baseline_ignored=baseline_ignored,
            )
        except Exception as exc:
            print(f"Internal gate error: {exc}", file=sys.stderr)
            attempts_records.append(
                make_attempt_entry(attempt_num, engine_attempt_record, dict(empty_gate_record))
            )
            final_status = RunStatus.INTERNAL_ERROR
            break

        if violations:
            gate_attempt_record = {
                "exit_code": None,
                "duration_s": 0.0,
                "output_path": None,
                "diff_stat": diff_stat,
                "integrity_violations": violations,
            }
            attempts_records.append(
                make_attempt_entry(attempt_num, engine_attempt_record, gate_attempt_record)
            )
            if attempt_num == config.max_attempts:
                final_status = RunStatus.INTEGRITY_VIOLATION
                break
            last_violations = violations
            last_failure_output = "\n".join(violations)
            continue

        try:
            test_exit, test_dur, test_out, test_timed_out = run_test_cmd(
                worktree_path, config.test_cmd, config.gate_timeout_s
            )
        except FileNotFoundError as exc:
            print(f"Preflight failed: test command cannot start: {exc}", file=sys.stderr)
            final_status = RunStatus.PREFLIGHT_FAILED
            break
        gate_filename = f"attempt-{attempt_num}-gate.txt"
        artifacts[gate_filename] = test_out

        gate_attempt_record = {
            "exit_code": test_exit,
            "duration_s": test_dur,
            "output_path": gate_filename,
            "diff_stat": diff_stat,
            "head_commit": get_base_commit(worktree_path),
            "integrity_violations": [],
        }
        attempts_records.append(
            make_attempt_entry(attempt_num, engine_attempt_record, gate_attempt_record)
        )

        if test_timed_out:
            final_status = RunStatus.TIMEOUT
            break

        if test_exit == 0:
            if config.no_review:
                final_status = RunStatus.PASSED_UNREVIEWED
                break

            run_dir = repo_dir / ".multiagent-kit" / "runs" / run_id
            rev_outcome_1 = execute_review_round(
                reviewer=config.reviewer,
                worktree=worktree_path,
                run_dir=run_dir,
                round_num=1,
                goal=config.goal,
                test_cmd=config.test_cmd,
                gate_exit_code=test_exit,
                integrity_violations=violations,
                base_commit=base_commit,
                codex_cmd=resolved_codex.cmd_prefix if resolved_codex else None,
                claude_cmd=resolved_claude.cmd_prefix if resolved_claude else None,
                timeout_s=rev_timeout,
            )
            review_rounds.append(rev_outcome_1.round_record)
            review_record = {"rounds": review_rounds}

            if rev_outcome_1.is_error:
                final_status = RunStatus.REVIEW_ERROR
                break

            if rev_outcome_1.approved:
                final_status = RunStatus.PASSED
                break

            # Rejection: exactly one feedback round
            feedback_prompt = build_review_feedback_prompt(
                goal=config.goal,
                test_cmd=config.test_cmd,
                verdict=rev_outcome_1.verdict,
                inconsistent=rev_outcome_1.inconsistent,
                reviewer=config.reviewer,
            )

            feedback_attempt_num = attempt_num + 1
            if config.retry_backoff_s > 0:
                time.sleep(config.retry_backoff_s)

            turn_result, engine_attempt_record = run_engine_turn(
                feedback_attempt_num, feedback_prompt
            )

            if turn_result.status is not None:
                final_status = turn_result.status
                attempts_records.append(
                    make_attempt_entry(
                        feedback_attempt_num, engine_attempt_record, dict(empty_gate_record)
                    )
                )
                break

            try:
                commit_worktree_attempt(worktree_path, feedback_attempt_num)

                diff_text = get_diff_text(worktree_path, base_commit)
                diff_stat = get_diff_stat(worktree_path, base_commit)

                if not diff_text.strip():
                    final_status = RunStatus.EMPTY_DIFF
                    attempts_records.append(
                        make_attempt_entry(
                            feedback_attempt_num, engine_attempt_record, dict(empty_gate_record)
                        )
                    )
                    break

                violations = check_integrity(
                    worktree=worktree_path,
                    base_commit=base_commit,
                    protected=config.protected,
                    allow_paths=config.allow_paths,
                    forbidden_added=config.forbidden_added,
                    baseline_ignored=baseline_ignored,
                )
            except Exception as exc:
                print(f"Internal gate error: {exc}", file=sys.stderr)
                attempts_records.append(
                    make_attempt_entry(
                        feedback_attempt_num, engine_attempt_record, dict(empty_gate_record)
                    )
                )
                final_status = RunStatus.INTERNAL_ERROR
                break

            if violations:
                attempts_records.append(
                    make_attempt_entry(
                        feedback_attempt_num,
                        engine_attempt_record,
                        {
                            "exit_code": None,
                            "duration_s": 0.0,
                            "output_path": None,
                            "diff_stat": diff_stat,
                            "integrity_violations": violations,
                        },
                    )
                )
                final_status = RunStatus.INTEGRITY_VIOLATION
                break

            try:
                test_exit, test_dur, test_out, test_timed_out = run_test_cmd(
                    worktree_path, config.test_cmd, config.gate_timeout_s
                )
            except FileNotFoundError as exc:
                print(f"Preflight failed: test command cannot start: {exc}", file=sys.stderr)
                final_status = RunStatus.PREFLIGHT_FAILED
                break
            gate_filename = f"attempt-{feedback_attempt_num}-gate.txt"
            artifacts[gate_filename] = test_out

            attempts_records.append(
                make_attempt_entry(
                    feedback_attempt_num,
                    engine_attempt_record,
                    {
                        "exit_code": test_exit,
                        "duration_s": test_dur,
                        "output_path": gate_filename,
                        "diff_stat": diff_stat,
                        "head_commit": get_base_commit(worktree_path),
                        "integrity_violations": [],
                    },
                )
            )

            if test_timed_out:
                final_status = RunStatus.TIMEOUT
                break
            if test_exit != 0:
                final_status = RunStatus.FAILED_GATE
                break

            rev_outcome_2 = execute_review_round(
                reviewer=config.reviewer,
                worktree=worktree_path,
                run_dir=run_dir,
                round_num=2,
                goal=config.goal,
                test_cmd=config.test_cmd,
                gate_exit_code=test_exit,
                integrity_violations=[],
                base_commit=base_commit,
                codex_cmd=resolved_codex.cmd_prefix if resolved_codex else None,
                claude_cmd=resolved_claude.cmd_prefix if resolved_claude else None,
                timeout_s=rev_timeout,
            )
            review_rounds.append(rev_outcome_2.round_record)
            review_record = {"rounds": review_rounds}

            if rev_outcome_2.is_error:
                final_status = RunStatus.REVIEW_ERROR
                break

            if rev_outcome_2.approved:
                final_status = RunStatus.PASSED
                break
            final_status = RunStatus.NEEDS_HUMAN_REVIEW
            break
        else:
            if attempt_num == config.max_attempts:
                final_status = RunStatus.FAILED_GATE
                break
            last_violations = []
            last_failure_output = test_out
            continue

    status, exit_code, rec_path = record_and_return(final_status)

    if status == RunStatus.PASSED_UNREVIEWED:
        print(
            "Warning: Independent review was skipped by user (--no-review).",
            file=sys.stderr,
        )

    if status in (RunStatus.PASSED, RunStatus.PASSED_UNREVIEWED) and branch_name and base_commit:
        print(f"\nRun {run_id} completed successfully.")
        print(f'To inspect changes: git -C "{repo_dir}" diff {base_commit}..{branch_name}')
        print(f'To clean up: multiagent-kit clean {run_id} --repo "{repo_dir}"')

    return status, exit_code, rec_path
