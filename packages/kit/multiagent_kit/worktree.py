from __future__ import annotations

import json
import logging
import pathlib
import re
import secrets
import shutil
import subprocess
from datetime import UTC, datetime

logger = logging.getLogger(__name__)
RUN_ID_PATTERN = re.compile(r"^\d{8}-\d{6}-[0-9a-f]{4}$")


def validate_run_id(run_id: str) -> None:
    if not isinstance(run_id, str) or not RUN_ID_PATTERN.match(run_id):
        raise ValueError(
            f"Invalid run_id '{run_id}': expected format YYYYMMDD-HHMMSS-<4 lowercase hex chars>"
        )


def generate_run_id() -> str:
    now = datetime.now(UTC)
    return f"{now.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(2)}"


def run_git(
    cwd: pathlib.Path, *args: str, check: bool = True, timeout: float = 60.0
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=check,
        timeout=timeout,
    )


def _has_dot_git_ancestor(path: pathlib.Path) -> bool:
    resolved = path.resolve()
    return any((p / ".git").exists() for p in (resolved, *resolved.parents))


def is_git_repo(repo: pathlib.Path) -> bool:
    if not repo.is_dir():
        return False
    try:
        res = run_git(repo, "rev-parse", "--is-inside-work-tree", check=False)
    except FileNotFoundError:
        if _has_dot_git_ancestor(repo):
            raise
        return False
    return res.returncode == 0 and res.stdout.strip() == "true"


def get_base_commit(repo: pathlib.Path) -> str:
    res = run_git(repo, "rev-parse", "HEAD")
    return res.stdout.strip()


def is_repo_clean(repo: pathlib.Path) -> bool:
    res = run_git(
        repo,
        "status",
        "--porcelain",
        "--",
        ":!.multiagent-kit",
        ":!.multiagent-kit/**",
    )
    return res.stdout.strip() == ""


def get_worktree_path(repo: pathlib.Path, run_id: str) -> pathlib.Path:
    validate_run_id(run_id)
    repo_dir = repo.resolve()
    worktrees_root = (repo_dir.parent / f".{repo_dir.name}.worktrees").resolve()
    candidate = (worktrees_root / run_id).resolve()
    if candidate.parent != worktrees_root:
        raise ValueError(f"Invalid run_id path traversal: {run_id}")
    return candidate


def create_worktree(repo: pathlib.Path, run_id: str, base_commit: str) -> tuple[pathlib.Path, str]:
    repo_dir = repo.resolve()
    worktree_path = get_worktree_path(repo_dir, run_id)
    branch_name = f"team/{run_id}"

    worktree_parent = worktree_path.parent
    worktree_parent.mkdir(parents=True, exist_ok=True)

    run_git(repo_dir, "worktree", "add", "-b", branch_name, str(worktree_path), base_commit)
    return worktree_path, branch_name


def commit_worktree_attempt(worktree: pathlib.Path, attempt_num: int) -> bool:
    status_res = run_git(
        worktree,
        "status",
        "--porcelain",
        "--",
        ":!.multiagent-kit",
        ":!.multiagent-kit/**",
        check=True,
    )
    if not status_res.stdout.strip():
        return False

    run_git(
        worktree,
        "add",
        "-A",
        "--",
        ":!.multiagent-kit",
        ":!.multiagent-kit/**",
        check=True,
    )

    staged_res = run_git(
        worktree,
        "diff",
        "--cached",
        "--name-only",
        "--",
        ":!.multiagent-kit",
        ":!.multiagent-kit/**",
        check=True,
    )
    if not staged_res.stdout.strip():
        return False

    run_git(
        worktree,
        "-c",
        "user.email=harness@multiagent-kit.invalid",
        "-c",
        "user.name=MultiAgent Kit",
        "commit",
        "-m",
        f"multiagent-kit: attempt {attempt_num}",
        check=True,
    )
    return True


def get_diff_text(worktree: pathlib.Path, base_commit: str) -> str:
    res = run_git(
        worktree,
        "diff",
        f"{base_commit}..HEAD",
        "--",
        ":!.multiagent-kit",
        ":!.multiagent-kit/**",
        check=True,
    )
    return res.stdout


def get_diff_stat(worktree: pathlib.Path, base_commit: str) -> str:
    res = run_git(
        worktree,
        "diff",
        "--stat",
        f"{base_commit}..HEAD",
        "--",
        ":!.multiagent-kit",
        ":!.multiagent-kit/**",
        check=True,
    )
    return res.stdout.strip()


def cleanup_project_file(worktree_path: pathlib.Path) -> bool:
    projects_dir = pathlib.Path.home() / ".gemini" / "config" / "projects"
    if not projects_dir.is_dir():
        return False

    target_posix = worktree_path.resolve().as_posix().lower()
    target_uri1 = f"file://{target_posix}"
    target_uri2 = f"file:///{target_posix}"

    removed = False
    for proj_file in projects_dir.glob("*.json"):
        try:
            content = proj_file.read_text(encoding="utf-8")
            data = json.loads(content)
            resources = data.get("projectResources", {}).get("resources", [])
            for res in resources:
                raw_uri = str(res.get("folderUri", "")).lower()
                clean_path = (
                    raw_uri.replace("file:///", "").replace("file://", "").rstrip("/").lower()
                )
                if (
                    raw_uri in (target_uri1, target_uri2)
                    or clean_path == target_posix
                    or clean_path == target_posix.lstrip("/")
                ):
                    proj_file.unlink(missing_ok=True)
                    removed = True
                    break
        except Exception as exc:
            logger.warning(
                "Warning: could not inspect project file %s during cleanup: %s", proj_file, exc
            )
            continue
    return removed


def clean_worktree_and_branch(repo: pathlib.Path, run_id: str, force: bool = False) -> None:
    validate_run_id(run_id)
    repo_dir = repo.resolve()
    worktree_path = get_worktree_path(repo_dir, run_id)
    branch_name = f"team/{run_id}"

    # Check if branch exists
    branch_exists = (
        run_git(
            repo_dir, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch_name}", check=False
        ).returncode
        == 0
    )

    if not worktree_path.exists() and not branch_exists:
        raise RuntimeError(f"Run '{run_id}' has no worktree or branch to clean.")

    if branch_exists:
        # Check if merged into HEAD
        is_merged = (
            run_git(
                repo_dir,
                "merge-base",
                "--is-ancestor",
                f"refs/heads/{branch_name}",
                "HEAD",
                check=False,
            ).returncode
            == 0
        )
        if not is_merged and not force:
            raise RuntimeError(
                f"Refusing to remove worktree and branch for run '{run_id}': "
                f"branch '{branch_name}' has unmerged commits. Use --force to delete."
            )

    # Remove worktree
    if worktree_path.exists():
        run_git(repo_dir, "worktree", "remove", "--force", str(worktree_path), check=False)
        if worktree_path.exists():
            shutil.rmtree(worktree_path)
        run_git(repo_dir, "worktree", "prune", check=False)

    # Delete branch
    if branch_exists:
        del_res = run_git(repo_dir, "branch", "-D", branch_name, check=False)
        if del_res.returncode != 0:
            raise RuntimeError(f"Failed to delete branch '{branch_name}': {del_res.stderr.strip()}")

    # Clean up project file in ~/.gemini/config/projects/
    cleanup_project_file(worktree_path)
