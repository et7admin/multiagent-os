from __future__ import annotations

import fnmatch
import os
import pathlib
import re
import shlex
import subprocess
import tempfile
import time

from multiagent_kit.agy import kill_process_tree

_NOQA_COMMENT_RE = re.compile(r"#\s*(?:(?:ruff|flake8)\s*:\s*)?noqa\b", re.IGNORECASE)
_TYPE_IGNORE_COMMENT_RE = re.compile(r"#\s*type:\s*ignore\b", re.IGNORECASE)


def _strip_dot_slash(path_str: str) -> str:
    norm = path_str.replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    return norm.lstrip("/")


def matches_pattern(rel_path: str, pattern: str) -> bool:
    posix = _strip_dot_slash(rel_path)
    norm_pat = _strip_dot_slash(pattern)
    if norm_pat.endswith("/**"):
        prefix = norm_pat[:-3]
        if posix == prefix or posix.startswith(prefix + "/"):
            return True
    p = pathlib.PurePosixPath(posix)
    if p.match(norm_pat):
        return True
    if norm_pat.startswith("**/") and p.match(norm_pat[3:]):
        return True
    if fnmatch.fnmatch(posix, norm_pat):
        return True
    return False


def is_path_exempt(path: str, allow_paths: list[str]) -> bool:
    return any(matches_pattern(path, pat) for pat in allow_paths)


def is_path_protected(path: str, protected: list[str], allow_paths: list[str]) -> bool:
    if is_path_exempt(path, allow_paths):
        return False
    return any(matches_pattern(path, pat) for pat in protected)


def get_ignored_paths(worktree: pathlib.Path) -> set[str]:
    ignored_res = subprocess.run(
        [
            "git",
            "-c",
            "core.quotePath=false",
            "status",
            "--porcelain",
            "--ignored",
            "--",
            ":!.multiagent-kit",
            ":!.multiagent-kit/**",
        ],
        cwd=worktree,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=60,
    )
    if ignored_res.returncode != 0:
        raise RuntimeError(
            f"git status --ignored failed during integrity check (exit {ignored_res.returncode}): "
            f"{ignored_res.stderr.strip()}"
        )
    benign_cache_parts = {"__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache"}
    found: set[str] = set()
    for line in ignored_res.stdout.splitlines():
        if not line.startswith("!! "):
            continue
        ign_path = line[3:].strip().replace("\\", "/").rstrip("/")
        parts = set(ign_path.split("/"))
        if parts & benign_cache_parts:
            continue
        found.add(ign_path)
    return found


def check_integrity(
    worktree: pathlib.Path,
    base_commit: str,
    protected: list[str],
    allow_paths: list[str],
    forbidden_added: list[str],
    baseline_ignored: set[str] | None = None,
) -> list[str]:
    violations: list[str] = []

    # 1. Get pre-existing files in base_commit
    ls_res = subprocess.run(
        ["git", "-c", "core.quotePath=false", "ls-tree", "-r", "--name-only", base_commit],
        cwd=worktree,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=60,
    )
    if ls_res.returncode != 0:
        raise RuntimeError(
            f"git ls-tree failed during integrity check (exit {ls_res.returncode}): "
            f"{ls_res.stderr.strip()}"
        )
    base_files = {
        line.strip().replace("\\", "/") for line in ls_res.stdout.splitlines() if line.strip()
    }

    # 2. Check modified, deleted, renamed, or type-changed pre-existing files
    diff_status_res = subprocess.run(
        [
            "git",
            "-c",
            "core.quotePath=false",
            "diff",
            "--name-status",
            f"{base_commit}..HEAD",
            "--",
            ":!.multiagent-kit",
            ":!.multiagent-kit/**",
        ],
        cwd=worktree,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=60,
    )
    if diff_status_res.returncode != 0:
        raise RuntimeError(
            f"git diff --name-status failed during integrity check "
            f"(exit {diff_status_res.returncode}): {diff_status_res.stderr.strip()}"
        )

    for line in diff_status_res.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        cols = line.split("\t")
        if len(cols) < 2:
            continue
        status_code = cols[0].strip()
        if status_code.startswith(("M", "D", "T", "A")):
            path = cols[1].strip().replace("\\", "/")
            if path in (".gitignore", ".gitattributes") or path.endswith(
                ("/.gitignore", "/.gitattributes")
            ):
                violations.append(f"Modified or added git metadata file: {path}")
                continue
            if status_code.startswith(("M", "D", "T")) and (
                path in base_files and is_path_protected(path, protected, allow_paths)
            ):
                violations.append(f"Modified or deleted pre-existing protected file: {path}")
        elif status_code.startswith(("R", "C")):
            old_path = cols[1].strip().replace("\\", "/")
            new_path = cols[2].strip().replace("\\", "/") if len(cols) >= 3 else ""
            for cand in (old_path, new_path):
                if cand in (".gitignore", ".gitattributes") or cand.endswith(
                    ("/.gitignore", "/.gitattributes")
                ):
                    violations.append(f"Modified or added git metadata file: {cand}")
            if old_path in base_files and is_path_protected(old_path, protected, allow_paths):
                violations.append(
                    f"Modified or deleted pre-existing protected file (renamed): {old_path}"
                )

    # 2b. Check for newly added non-cache gitignored files created after baseline
    current_ignored = get_ignored_paths(worktree)
    new_ignored = sorted(current_ignored - (baseline_ignored or set()))
    for ign_path in new_ignored:
        violations.append(f"Untracked gitignored file or directory in worktree: {ign_path}")

    # 3. Check forbidden added patterns in diff (--text prevents .gitattributes -diff bypass)
    diff_u0_res = subprocess.run(
        [
            "git",
            "diff",
            "--text",
            "-U0",
            f"{base_commit}..HEAD",
            "--",
            ":!.multiagent-kit",
            ":!.multiagent-kit/**",
        ],
        cwd=worktree,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=60,
    )
    if diff_u0_res.returncode != 0:
        raise RuntimeError(
            f"git diff -U0 failed during integrity check (exit {diff_u0_res.returncode}): "
            f"{diff_u0_res.stderr.strip()}"
        )

    for line in diff_u0_res.stdout.splitlines():
        if line.startswith("+") and not line.startswith("+++"):
            added_content = line[1:]
            matched_content = added_content.strip()
            matched_any = False
            for forbidden in forbidden_added:
                if forbidden in added_content:
                    violations.append(
                        f"Forbidden added pattern '{forbidden}' found in diff: {matched_content}"
                    )
                    matched_any = True
            if not matched_any:
                if "# noqa" in forbidden_added and _NOQA_COMMENT_RE.search(added_content):
                    violations.append(
                        f"Forbidden added pattern '# noqa' found in diff: {matched_content}"
                    )
                if "# type: ignore" in forbidden_added and _TYPE_IGNORE_COMMENT_RE.search(
                    added_content
                ):
                    violations.append(
                        f"Forbidden added pattern '# type: ignore' found in diff: {matched_content}"
                    )

    return violations


def split_test_cmd(test_cmd: str, *, is_windows: bool | None = None) -> list[str]:
    """Split a test command without shell invocation while preserving Windows backslashes."""
    use_win = (os.name == "nt") if is_windows is None else is_windows
    if not use_win:
        return shlex.split(test_cmd, posix=True)
    raw_tokens = shlex.split(test_cmd, posix=False)
    cleaned: list[str] = []
    for tok in raw_tokens:
        if len(tok) >= 2 and tok[0] == tok[-1] and tok[0] in ('"', "'"):
            cleaned.append(tok[1:-1])
        else:
            cleaned.append(tok)
    return cleaned


def run_test_cmd(
    worktree: pathlib.Path,
    test_cmd: str,
    timeout_s: float,
) -> tuple[int, float, str, bool]:
    parts = split_test_cmd(test_cmd)
    start_time = time.monotonic()
    timed_out = False

    with tempfile.TemporaryDirectory(prefix="mak-pycache-") as pycache_dir:
        proc = subprocess.Popen(
            parts,
            cwd=str(worktree),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            start_new_session=(os.name != "nt"),
            env={
                **os.environ,
                "PYTHONDONTWRITEBYTECODE": "1",
                "PYTHONPYCACHEPREFIX": pycache_dir,
            },
        )

        try:
            output, _ = proc.communicate(timeout=timeout_s)
        except subprocess.TimeoutExpired:
            kill_process_tree(proc.pid)
            output, _ = proc.communicate()
            timed_out = True

    duration_s = round(time.monotonic() - start_time, 2)
    exit_code = proc.returncode if proc.returncode is not None else -1
    return exit_code, duration_s, output, timed_out
