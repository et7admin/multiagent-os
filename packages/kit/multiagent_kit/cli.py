from __future__ import annotations

import argparse
import json
import pathlib
import sys
import traceback
from datetime import UTC, datetime
from typing import Any

from multiagent_kit.config import ConfigError, RunConfig
from multiagent_kit.constants import (
    DEFAULT_FORBIDDEN_ADDED,
    DEFAULT_GATE_TIMEOUT,
    DEFAULT_MAX_ATTEMPTS,
    DEFAULT_PROTECTED,
    DEFAULT_TIMEOUT,
    STATUS_EXIT_CODES,
    RunStatus,
)
from multiagent_kit.docs_check import run_docs_check
from multiagent_kit.doctor import run_doctor
from multiagent_kit.fixtures import VALID_FIXTURE_VARIANTS, create_fixture
from multiagent_kit.install import VALID_INSTALL_MODES, install_kit, uninstall_kit
from multiagent_kit.records import create_record_data, write_run_record
from multiagent_kit.review import rerun_review
from multiagent_kit.run import execute_run
from multiagent_kit.skills import (
    activate_skill,
    default_skills_dir,
    discover_skills,
    format_discovery_xml,
    run_skills_validate,
)
from multiagent_kit.worktree import clean_worktree_and_branch, generate_run_id


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="multiagent-kit",
        description="Multi-agent team orchestration and verification harness",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    # Subcommand: run
    run_parser = subparsers.add_parser("run", help="Run the team harness in an isolated worktree")
    run_parser.add_argument(
        "--repo", required=True, type=pathlib.Path, help="Path to git repository"
    )
    run_parser.add_argument(
        "--goal", required=True, type=str, help="Goal description for the agent team"
    )
    run_parser.add_argument(
        "--test-cmd",
        type=str,
        default=None,
        help="Command to run tests (overrides team.toml)",
    )
    run_parser.add_argument(
        "--max-attempts",
        type=int,
        default=None,
        help="Maximum attempts (default 3: 1 initial attempt + 2 retries)",
    )
    run_parser.add_argument(
        "--timeout",
        type=float,
        default=None,
        help="Timeout in seconds per agy invocation (default: 1800)",
    )
    run_parser.add_argument(
        "--gate-timeout",
        type=float,
        default=None,
        help="Timeout in seconds per test run (default: 600)",
    )
    run_parser.add_argument(
        "--retry-backoff",
        type=float,
        default=None,
        help="Retry backoff in seconds (default: 5; waits S before 1st retry, 3xS before 2nd)",
    )
    run_parser.add_argument(
        "--allow-path",
        action="append",
        nargs="*",
        default=[],
        help="Exempts paths from the protected list for this run",
    )
    run_parser.add_argument(
        "--agent",
        type=str,
        default=None,
        help="Agent name to invoke (default: conductor)",
    )
    run_parser.add_argument(
        "--engine",
        choices=["agy", "claude"],
        default=None,
        help="Implementation engine to run in the worktree (default: agy)",
    )
    run_parser.add_argument(
        "--reviewer",
        choices=["codex", "claude", "both"],
        default=None,
        help="Independent reviewer family: codex, claude, or both (default: codex)",
    )
    run_parser.add_argument(
        "--review-timeout",
        type=float,
        default=None,
        help="Timeout in seconds for independent review (default: 600, or team.toml)",
    )
    run_parser.add_argument(
        "--no-review",
        action="store_true",
        help="Skip independent review; status becomes passed_unreviewed",
    )
    run_parser.add_argument(
        "--json",
        action="store_true",
        help="Print a one-line JSON summary as the last line of stdout",
    )
    run_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print what would run; invoke nothing; write no record",
    )

    # Subcommand: review
    review_parser = subparsers.add_parser(
        "review", help="Re-run the independent review for an existing run"
    )
    review_parser.add_argument("run_id", type=str, help="Run ID to review")
    review_parser.add_argument(
        "--repo", required=True, type=pathlib.Path, help="Path to git repository"
    )
    review_parser.add_argument(
        "--reviewer",
        choices=["codex", "claude", "both"],
        default=None,
        help="Independent reviewer family: codex, claude, or both",
    )
    review_parser.add_argument(
        "--review-timeout",
        type=float,
        default=None,
        help="Timeout in seconds for independent review (defaults to recorded config or 600)",
    )
    review_parser.add_argument(
        "--json",
        action="store_true",
        help="Print a one-line JSON summary as the last line of stdout",
    )

    # Subcommand: clean
    clean_parser = subparsers.add_parser("clean", help="Remove the worktree and branch for a run")
    clean_parser.add_argument("run_id", type=str, help="Run ID to clean up")
    clean_parser.add_argument(
        "--repo", required=True, type=pathlib.Path, help="Path to git repository"
    )
    clean_parser.add_argument(
        "--force",
        action="store_true",
        help="Force removal of worktree and branch even if unmerged",
    )

    # Subcommand: fixture
    fixture_parser = subparsers.add_parser(
        "fixture", help="Manage demonstration repositories for live testing"
    )
    fixture_sub = fixture_parser.add_subparsers(dest="fixture_action", required=True)
    fixture_create_parser = fixture_sub.add_parser(
        "create", help="Create an initialized demo_repo git fixture"
    )
    fixture_create_parser.add_argument(
        "path", type=pathlib.Path, help="Destination directory for the new fixture"
    )
    fixture_create_parser.add_argument(
        "--variant",
        choices=list(VALID_FIXTURE_VARIANTS),
        default="fix",
        help="Fixture variant: 'fix' (one failing test) or 'green' (all passing)",
    )

    # Subcommand: install
    install_parser = subparsers.add_parser(
        "install", help="Install the multiagent-kit into a target repository"
    )
    install_parser.add_argument(
        "--target", required=True, type=pathlib.Path, help="Target repository path"
    )
    install_parser.add_argument(
        "--mode",
        choices=list(VALID_INSTALL_MODES),
        default="workspace",
        help=(
            "Installation method: 'workspace' (copies into .agents/) or "
            "'plugin' (agy plugin install)"
        ),
    )
    install_parser.add_argument(
        "--test-cmd",
        type=str,
        default=None,
        help="Explicit test command for .agents/team.toml (auto-detected if omitted)",
    )
    install_parser.add_argument(
        "--apply-permissions",
        action="store_true",
        help="Interactively prompt (y/N) to apply D3 permission rules to settings.json",
    )
    install_parser.add_argument(
        "--force",
        action="store_true",
        help="Overwrite modified kit files in target repository",
    )
    install_parser.add_argument(
        "--no-commit",
        action="store_true",
        help="Do not auto-commit installed kit files even when target git repo is clean",
    )
    install_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print planned actions without changing any files",
    )

    # Subcommand: uninstall
    uninstall_parser = subparsers.add_parser(
        "uninstall", help="Remove files recorded in the multiagent-kit manifest"
    )
    uninstall_parser.add_argument(
        "--target", required=True, type=pathlib.Path, help="Target repository path"
    )
    uninstall_parser.add_argument(
        "--all",
        dest="remove_all",
        action="store_true",
        help="Also remove .agents/team.toml and .multiagent-kit/ run records",
    )

    # Subcommand: doctor
    doctor_parser = subparsers.add_parser(
        "doctor", help="Check prerequisites, kit installation, and safety configuration"
    )
    doctor_parser.add_argument(
        "--repo",
        type=pathlib.Path,
        default=pathlib.Path("."),
        help="Path to target repository (default: current working directory)",
    )
    doctor_parser.add_argument(
        "--json",
        action="store_true",
        help="Output machine-readable JSON check results",
    )

    # Subcommand: skills
    skills_parser = subparsers.add_parser(
        "skills", help="Validate, catalog, and activate AgentSkills definitions"
    )
    skills_sub = skills_parser.add_subparsers(dest="skills_action", required=True)
    skills_val_parser = skills_sub.add_parser("validate", help="Validate skills in a directory")
    skills_val_parser.add_argument(
        "dir",
        type=pathlib.Path,
        nargs="?",
        default=None,
        help="Path to skills directory (defaults to kit/skills or .agents/skills)",
    )
    skills_cat_parser = skills_sub.add_parser(
        "catalog", help="Print progressive disclosure discovery XML"
    )
    skills_cat_parser.add_argument(
        "dir",
        type=pathlib.Path,
        nargs="?",
        default=None,
        help="Path to skills directory",
    )
    skills_act_parser = skills_sub.add_parser(
        "activate", help="Activate and print full skill instructions"
    )
    skills_act_parser.add_argument("skill_name", type=str, help="Name of skill to activate")
    skills_act_parser.add_argument(
        "--dir",
        type=pathlib.Path,
        default=None,
        help="Path to skills directory",
    )

    # Subcommand: docs
    docs_parser = subparsers.add_parser(
        "docs", help="Documentation integrity and ground-truth verification"
    )
    docs_sub = docs_parser.add_subparsers(dest="docs_action", required=True)
    docs_check_parser = docs_sub.add_parser(
        "check", help="Check Markdown links, anchors, banned claims, and test-count rules"
    )
    docs_check_parser.add_argument(
        "--root",
        type=pathlib.Path,
        default=None,
        help="Root directory to scan as a directory tree",
    )
    docs_check_parser.add_argument(
        "--repo",
        type=pathlib.Path,
        default=None,
        help="Repository root to scan in repository mode (tracked files only)",
    )

    return parser


def flatten_allow_paths(raw_paths: list[Any]) -> list[str]:
    flattened: list[str] = []
    for item in raw_paths:
        if isinstance(item, list):
            flattened.extend(str(x) for x in item)
        else:
            flattened.append(str(item))
    return flattened


def _resolve_rerun_timeout(
    repo: pathlib.Path, run_id: str, explicit_timeout: float | None
) -> float:
    if explicit_timeout is not None:
        return explicit_timeout
    rec_file = repo / ".multiagent-kit" / "runs" / run_id / "record.json"
    if rec_file.is_file():
        try:
            rec_obj = json.loads(rec_file.read_text(encoding="utf-8"))
            cfg_t = rec_obj.get("config", {}).get("review_timeout_s")
            if isinstance(cfg_t, (int, float)) and not isinstance(cfg_t, bool) and cfg_t > 0:
                return float(cfg_t)
        except Exception:
            pass
    return 600.0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "skills":
        skills_dir = args.dir if args.dir is not None else default_skills_dir()
        if args.skills_action == "validate":
            return run_skills_validate(skills_dir)
        if args.skills_action == "catalog":
            skills = discover_skills(skills_dir)
            print(format_discovery_xml(skills))
            return 0
        if args.skills_action == "activate":
            skills = discover_skills(skills_dir)
            if args.skill_name not in skills:
                print(f"Skill '{args.skill_name}' not found.", file=sys.stderr)
                return 1
            print(activate_skill(skills[args.skill_name]))
            return 0
        return 0

    if args.command == "docs":
        if args.docs_action == "check":
            return run_docs_check(root=args.root, repo=args.repo)
        return 0

    if args.command == "fixture":
        if args.fixture_action == "create":
            try:
                created = create_fixture(args.path, variant=args.variant)
                print(f"Created fixture ({args.variant}) at '{created}'.")
                return 0
            except Exception as exc:
                print(f"Error creating fixture at '{args.path}': {exc}", file=sys.stderr)
                return 1

    if args.command == "install":
        try:
            return install_kit(
                args.target,
                mode=args.mode,
                test_cmd=args.test_cmd,
                force=args.force,
                dry_run=args.dry_run,
                apply_permissions=args.apply_permissions,
                no_commit=args.no_commit,
            )
        except Exception as exc:
            print(f"Error installing into '{args.target}': {exc}", file=sys.stderr)
            return 1

    if args.command == "uninstall":
        try:
            return uninstall_kit(args.target, remove_all=args.remove_all)
        except Exception as exc:
            print(f"Error uninstalling from '{args.target}': {exc}", file=sys.stderr)
            return 1

    if args.command == "doctor":
        try:
            return run_doctor(args.repo, json_mode=args.json)
        except Exception as exc:
            print(f"Error running doctor for '{args.repo}': {exc}", file=sys.stderr)
            return 1

    if args.command == "clean":
        try:
            clean_worktree_and_branch(args.repo, args.run_id, force=args.force)
            print(f"Cleaned up worktree and branch for run '{args.run_id}'.")
            return 0
        except Exception as exc:
            print(f"Error cleaning run '{args.run_id}': {exc}", file=sys.stderr)
            return 1

    if args.command == "review":
        try:
            eff_timeout = _resolve_rerun_timeout(args.repo, args.run_id, args.review_timeout)
            status, exit_code, record_path = rerun_review(
                args.repo,
                args.run_id,
                review_timeout=eff_timeout,
                reviewer=args.reviewer,
            )
            if args.json:
                summary = {
                    "run_id": args.run_id,
                    "status": status,
                    "exit_code": exit_code,
                    "record_path": str(record_path) if record_path else "",
                }
                print(json.dumps(summary))
            return exit_code
        except Exception as exc:
            print(f"Error reviewing run '{args.run_id}': {exc}", file=sys.stderr)
            if args.json:
                summary = {
                    "run_id": args.run_id,
                    "status": RunStatus.REVIEW_ERROR,
                    "exit_code": STATUS_EXIT_CODES[RunStatus.REVIEW_ERROR],
                    "record_path": "",
                }
                print(json.dumps(summary))
            return STATUS_EXIT_CODES[RunStatus.REVIEW_ERROR]

    if args.command == "run":
        allow_paths = flatten_allow_paths(args.allow_path)
        try:
            config = RunConfig.load(
                repo=args.repo,
                goal=args.goal,
                test_cmd=args.test_cmd,
                max_attempts=args.max_attempts,
                timeout=args.timeout,
                gate_timeout=args.gate_timeout,
                retry_backoff=args.retry_backoff,
                review_timeout=args.review_timeout,
                allow_paths=allow_paths,
                agent=args.agent,
                engine=args.engine,
                reviewer=args.reviewer,
                no_review=args.no_review,
                json_mode=args.json,
                dry_run=args.dry_run,
            )
        except ConfigError as exc:
            print(f"Preflight failed: {exc}", file=sys.stderr)
            status = RunStatus.PREFLIGHT_FAILED
            exit_code = STATUS_EXIT_CODES[status]
            rec_path: pathlib.Path | None = None
            rec_id = generate_run_id()
            if not args.dry_run:
                now_iso = datetime.now(UTC).isoformat()
                rec_data = create_record_data(
                    run_id=rec_id,
                    goal=args.goal,
                    repo_path=str(args.repo.resolve()),
                    base_commit=None,
                    branch=None,
                    worktree=None,
                    agy_path="agy" if (args.engine or "agy") == "agy" else None,
                    agy_version=None,
                    test_cmd=args.test_cmd or "",
                    protected=list(DEFAULT_PROTECTED),
                    forbidden_added=list(DEFAULT_FORBIDDEN_ADDED),
                    max_attempts=args.max_attempts or DEFAULT_MAX_ATTEMPTS,
                    timeout_s=args.timeout or DEFAULT_TIMEOUT,
                    gate_timeout_s=args.gate_timeout or DEFAULT_GATE_TIMEOUT,
                    review_timeout_s=args.review_timeout or 600.0,
                    review_status="skipped_by_user" if args.no_review else "enabled",
                    baseline=None,
                    attempts=[],
                    status=status,
                    exit_code=exit_code,
                    started_at=now_iso,
                    finished_at=now_iso,
                    engine=args.engine or "agy",
                    reviewer=args.reviewer or "codex",
                )
                rec_path = write_run_record(
                    args.repo.resolve(),
                    rec_id,
                    rec_data,
                    {"preflight-error.txt": str(exc)},
                )
            if args.json:
                summary = {
                    "run_id": rec_id,
                    "status": status,
                    "exit_code": exit_code,
                    "record_path": str(rec_path) if rec_path else "",
                }
                print(json.dumps(summary))
            return exit_code

        try:
            status, exit_code, run_record_path = execute_run(
                config, review_timeout=config.review_timeout_s
            )
            if args.json:
                summary = {
                    "run_id": run_record_path.parent.name if run_record_path else "",
                    "status": status,
                    "exit_code": exit_code,
                    "record_path": str(run_record_path) if run_record_path else "",
                }
                print(json.dumps(summary))
            return exit_code
        except Exception as exc:
            traceback.print_exc(file=sys.stderr)
            status = RunStatus.INTERNAL_ERROR
            exit_code = STATUS_EXIT_CODES[status]
            rec_id = generate_run_id()
            now_iso = datetime.now(UTC).isoformat()
            rec_data = create_record_data(
                run_id=rec_id,
                goal=config.goal,
                repo_path=str(config.repo.resolve()),
                base_commit=None,
                branch=None,
                worktree=None,
                agy_path="agy" if config.engine == "agy" else None,
                agy_version=None,
                test_cmd=config.test_cmd or "",
                protected=config.protected,
                forbidden_added=config.forbidden_added,
                max_attempts=config.max_attempts,
                timeout_s=config.timeout_s,
                gate_timeout_s=config.gate_timeout_s,
                review_timeout_s=config.review_timeout_s,
                review_status="skipped_by_user" if config.no_review else "enabled",
                baseline=None,
                attempts=[],
                status=status,
                exit_code=exit_code,
                started_at=now_iso,
                finished_at=now_iso,
                engine=config.engine,
                reviewer=config.reviewer,
            )
            try:
                rec_path = write_run_record(
                    config.repo,
                    rec_id,
                    rec_data,
                    {"error.txt": str(exc)},
                )
            except Exception:
                rec_path = None

            if args.json:
                summary = {
                    "run_id": rec_id,
                    "status": status,
                    "exit_code": exit_code,
                    "record_path": str(rec_path) if rec_path else "",
                }
                print(json.dumps(summary))
            return exit_code

    return 0


if __name__ == "__main__":
    sys.exit(main())
