from __future__ import annotations

import json
import os
import pathlib
import re
import secrets
import shutil
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any

from multiagent_kit.agy import (
    ResolvedTool,
    ToolResolutionError,
    _reject_if_within_repo,
    kill_process_tree,
)
from multiagent_kit.claude import resolve_claude, run_claude_review
from multiagent_kit.constants import STATUS_EXIT_CODES, VALID_REVIEWERS, RunStatus

DEFAULT_REVIEW_TIMEOUT: float = 600.0
MAX_DIFF_AND_FILES_BYTES: int = 120 * 1024  # 120 KB


@dataclass
class ReviewResult:
    round_num: int
    argv: list[str]
    exit_code: int
    duration_s: float
    timed_out: bool
    verdict_path: str
    stdout_path: str
    stderr_path: str
    stdout: str
    stderr: str
    verdict: dict[str, Any] | None
    approved: bool
    inconsistent: bool
    is_error: bool
    error_message: str | None = None
    reviewer: str | None = None
    permission_denials: list[dict[str, Any]] | None = None
    usage: dict[str, Any] | None = None

    def to_record(self) -> dict[str, Any]:
        rec: dict[str, Any] = {
            "round": self.round_num,
            "argv": self.argv,
            "exit_code": self.exit_code,
            "duration_s": round(self.duration_s, 2),
            "timed_out": self.timed_out,
            "verdict_path": self.verdict_path,
            "stdout_path": self.stdout_path,
            "stderr_path": self.stderr_path,
            "verdict": self.verdict,
            "approved": self.approved,
            "inconsistent": self.inconsistent,
        }
        if self.reviewer is not None:
            rec["reviewer"] = self.reviewer
        if self.permission_denials is not None:
            rec["permission_denials"] = self.permission_denials
        if self.usage is not None:
            rec["usage"] = self.usage
        return rec


@dataclass
class ReviewRoundOutcome:
    approved: bool
    inconsistent: bool
    is_error: bool
    verdict: dict[str, Any] | None
    round_record: dict[str, Any]


def find_kit_file(relative_subpath: str) -> pathlib.Path:
    override = os.environ.get("MULTIAGENT_KIT_SOURCE_DIR")
    candidates: list[pathlib.Path] = []
    if override and override.strip():
        base = pathlib.Path(override.strip()).resolve()
        candidates.extend([base / relative_subpath, base / "kit" / relative_subpath])
    pkg_dir = pathlib.Path(__file__).resolve().parent
    candidates.extend(
        [
            pkg_dir / "kit" / relative_subpath,
            pkg_dir.parent / "kit" / relative_subpath,
        ]
    )
    for c in candidates:
        if c.is_file():
            return c
    raise FileNotFoundError(f"Could not find kit file: kit/{relative_subpath}")


def _find_native_windows_codex() -> pathlib.Path | None:
    ext_root = pathlib.Path.home() / ".vscode" / "extensions"
    if ext_root.is_dir():
        matches = sorted(ext_root.glob("openai.chatgpt-*-win32-x64"), reverse=True)
        for d in matches:
            exe = d / "bin" / "windows-x86_64" / "codex.exe"
            if exe.is_file():
                return exe
    sandbox_codex = pathlib.Path.home() / ".codex" / ".sandbox-bin" / "codex.exe"
    if sandbox_codex.is_file():
        return sandbox_codex
    return None


def resolve_codex(*, reject_within_dir: pathlib.Path | None = None) -> ResolvedTool:
    override = os.environ.get("MULTIAGENT_KIT_CODEX")
    if override:
        override = override.strip()
        if override.startswith("["):
            try:
                parsed = json.loads(override)
            except json.JSONDecodeError as err:
                raise ToolResolutionError(f"MULTIAGENT_KIT_CODEX is not valid JSON: {err}") from err
            if not isinstance(parsed, list) or not parsed:
                raise ToolResolutionError("MULTIAGENT_KIT_CODEX must be a non-empty array")
            target = pathlib.Path(parsed[0])
            if not target.is_file():
                raise ToolResolutionError(f"MULTIAGENT_KIT_CODEX target not found: {target}")
            if len(parsed) > 1 and parsed[1].endswith(".py"):
                script = pathlib.Path(parsed[1])
                if not script.is_file():
                    raise ToolResolutionError(
                        f"Script specified in MULTIAGENT_KIT_CODEX not found: {script}"
                    )
            cmd_prefix = [str(x) for x in parsed]
            display_path = str(parsed[0])
        else:
            target = pathlib.Path(override)
            if not target.is_file():
                raise ToolResolutionError(f"MULTIAGENT_KIT_CODEX target not found: {target}")
            cmd_prefix = [override]
            display_path = override
    else:
        found = shutil.which("codex")
        if found and not found.lower().endswith((".bat", ".cmd")):
            cmd_prefix = [found]
            display_path = found
        else:
            native_win = _find_native_windows_codex() if os.name == "nt" else None
            if native_win is not None:
                cmd_prefix = [str(native_win)]
                display_path = str(native_win)
            elif found:
                cmd_prefix = [found]
                display_path = found
            else:
                raise ToolResolutionError(
                    "Codex CLI executable not found on PATH or in ~/.codex/.sandbox-bin/codex.exe"
                )

    _reject_if_within_repo(cmd_prefix, reject_within_dir)

    # Check version and login status from an isolated working directory and clean PYTHON* env
    import tempfile

    probe_env = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")}
    try:
        proc_ver = subprocess.run(
            [*cmd_prefix, "--version"],
            cwd=tempfile.gettempdir(),
            env=probe_env,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except Exception as exc:
        raise ToolResolutionError(f"Failed to run codex --version: {exc}") from exc

    if proc_ver.returncode != 0:
        raise ToolResolutionError(
            f"codex --version returned exit code {proc_ver.returncode}: {proc_ver.stderr.strip()}"
        )

    ver_output = (proc_ver.stdout + " " + proc_ver.stderr).strip()
    match = re.search(r"(\d+[\w.-]*)", ver_output)
    if not match:
        raise ToolResolutionError(f"Could not parse codex version from output: '{ver_output}'")
    version = match.group(1)

    # Check login status
    try:
        proc_login = subprocess.run(
            [*cmd_prefix, "login", "status"],
            cwd=tempfile.gettempdir(),
            env=probe_env,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except Exception as exc:
        raise ToolResolutionError(f"Failed to check codex login status: {exc}") from exc

    login_out = (proc_login.stdout + " " + proc_login.stderr).strip().lower()
    if proc_login.returncode != 0 or "logged in" not in login_out or "not logged in" in login_out:
        raise ToolResolutionError("Codex CLI is not signed in. Run 'codex login' to authenticate.")

    return ResolvedTool(
        cmd_prefix=cmd_prefix,
        display_path=display_path,
        version=version,
    )


def validate_verdict_schema(data: Any) -> tuple[bool, str | None]:
    if not isinstance(data, dict):
        return False, "Verdict must be a JSON object"

    allowed_top_keys = {"approved", "summary", "findings"}
    if set(data.keys()) != allowed_top_keys:
        return (
            False,
            f"Verdict keys must be exactly {allowed_top_keys}, got {set(data.keys())}",
        )

    if not isinstance(data["approved"], bool):
        return False, "Property 'approved' must be a boolean"

    if not isinstance(data["summary"], str):
        return False, "Property 'summary' must be a string"

    if not isinstance(data["findings"], list):
        return False, "Property 'findings' must be an array"

    allowed_finding_keys = {"severity", "file", "line", "issue"}
    for idx, f in enumerate(data["findings"]):
        if not isinstance(f, dict):
            return False, f"Finding at index {idx} must be an object"
        if set(f.keys()) != allowed_finding_keys:
            got_keys = set(f.keys())
            return (
                False,
                f"Finding at index {idx} keys must be exactly "
                f"{allowed_finding_keys}, got {got_keys}",
            )
        if f["severity"] not in ("blocker", "major", "minor"):
            return (
                False,
                f"Finding at index {idx} 'severity' must be blocker, major, or minor",
            )
        if not isinstance(f["file"], str):
            return False, f"Finding at index {idx} 'file' must be a string"
        line = f["line"]
        if line is not None and (not isinstance(line, int) or isinstance(line, bool)):
            return False, f"Finding at index {idx} 'line' must be an integer or null"
        if not isinstance(f["issue"], str):
            return False, f"Finding at index {idx} 'issue' must be a string"

    return True, None


def get_changed_files_contents(worktree: pathlib.Path, base_commit: str) -> dict[str, str]:
    proc = subprocess.run(
        [
            "git",
            "diff",
            "-z",
            "--name-only",
            f"{base_commit}..HEAD",
            "--",
            ":!.multiagent-kit",
            ":!.multiagent-kit/**",
        ],
        cwd=worktree,
        capture_output=True,
        check=False,
        timeout=60,
    )
    if proc.returncode != 0:
        err_msg = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"git diff --name-only failed (exit {proc.returncode}): {err_msg}")
    raw_names = proc.stdout.decode("utf-8", errors="replace").split("\0")
    filenames = [name for name in raw_names if name]
    if not filenames:
        return {}

    # Read committed git objects from HEAD using NUL-delimited exact paths
    ls_proc = subprocess.run(
        ["git", "ls-tree", "-z", "HEAD", "--", *filenames],
        cwd=worktree,
        capture_output=True,
        check=False,
        timeout=60,
    )
    if ls_proc.returncode != 0:
        err_msg = ls_proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"git ls-tree HEAD failed (exit {ls_proc.returncode}): {err_msg}")
    tree_entries: dict[str, tuple[str, str]] = {}
    for entry_str in ls_proc.stdout.decode("utf-8", errors="replace").split("\0"):
        if "\t" not in entry_str:
            continue
        meta, path_part = entry_str.split("\t", 1)
        meta_parts = meta.split()
        if len(meta_parts) >= 3:
            tree_entries[path_part] = (meta_parts[0], meta_parts[2])

    contents: dict[str, str] = {}
    for rel_path in filenames:
        entry = tree_entries.get(rel_path)
        if entry is None:
            contents[rel_path] = "<Deleted or not in HEAD>"
            continue
        mode, obj_sha = entry
        if mode == "160000":
            contents[rel_path] = f"<Submodule commit {obj_sha}>"
            continue
        blob_proc = subprocess.run(
            ["git", "cat-file", "-p", obj_sha],
            cwd=worktree,
            capture_output=True,
            check=False,
            timeout=60,
        )
        if blob_proc.returncode != 0:
            raise RuntimeError(f"git cat-file failed for {rel_path} (exit {blob_proc.returncode})")
        blob_text = blob_proc.stdout.decode("utf-8", errors="replace")
        if mode == "120000" or (worktree / rel_path).is_symlink():
            contents[rel_path] = f"<Symlink to {blob_text.strip()}; target not dereferenced>"
        else:
            contents[rel_path] = blob_text
    return contents


def build_review_stdin(
    reviewer_prompt: str,
    goal: str,
    test_cmd: str,
    gate_exit_code: int,
    integrity_violations: list[str],
    diff_text: str,
    changed_files: dict[str, str],
) -> str:
    boundary_id = secrets.token_hex(8)
    parts: list[str] = [
        reviewer_prompt.strip(),
        f"\n\n## Goal\n{goal}\n",
        (
            f"## Gate Evidence\n"
            f"- Test command: {test_cmd}\n"
            f"- Exit code: {gate_exit_code}\n"
            f"- Integrity violations: {len(integrity_violations)}\n"
        ),
    ]

    files_body_parts: list[str] = []
    for path_str, content in changed_files.items():
        files_body_parts.append(f"=== File: {path_str} ===\n{content}\n")
    files_body = "\n".join(files_body_parts)

    diff_bytes = diff_text.encode("utf-8")
    files_bytes = files_body.encode("utf-8")
    was_truncated = False

    if len(diff_bytes) + len(files_bytes) > MAX_DIFF_AND_FILES_BYTES:
        was_truncated = True
        half_budget = MAX_DIFF_AND_FILES_BYTES // 2
        if len(files_bytes) <= half_budget:
            files_limit = len(files_bytes)
            diff_limit = MAX_DIFF_AND_FILES_BYTES - files_limit
        elif len(diff_bytes) <= half_budget:
            diff_limit = len(diff_bytes)
            files_limit = MAX_DIFF_AND_FILES_BYTES - diff_limit
        else:
            diff_limit = half_budget
            files_limit = MAX_DIFF_AND_FILES_BYTES - half_budget

        diff_text = diff_bytes[:diff_limit].decode("utf-8", errors="ignore")
        files_body = files_bytes[:files_limit].decode("utf-8", errors="ignore")

    close_diff_tag = f"</untrusted_diff_{boundary_id}>"
    close_files_tag = f"</untrusted_files_{boundary_id}>"
    safe_diff = diff_text.replace(close_diff_tag, f"<escaped_untrusted_diff_{boundary_id}>")
    safe_files = files_body.replace(close_files_tag, f"<escaped_untrusted_files_{boundary_id}>")

    diff_section = (
        f'## Git Diff\n<untrusted_diff id="{boundary_id}">\n{safe_diff}\n{close_diff_tag}\n'
    )
    files_section = (
        f"## Current Changed Files Content\n"
        f'<untrusted_files id="{boundary_id}">\n{safe_files}\n{close_files_tag}\n'
    )
    combined_diff_and_files = diff_section + "\n" + files_section
    if was_truncated:
        combined_diff_and_files += (
            "\n[Notice: diff and file contents were truncated to 120 KB limit]\n"
        )

    parts.append(combined_diff_and_files)
    return "\n\n".join(parts)


def run_codex_review(
    worktree: pathlib.Path,
    run_dir: pathlib.Path,
    round_num: int,
    goal: str,
    test_cmd: str,
    gate_exit_code: int,
    integrity_violations: list[str],
    base_commit: str,
    codex_cmd: list[str],
    timeout_s: float = DEFAULT_REVIEW_TIMEOUT,
) -> ReviewResult:
    schema_path = find_kit_file("review/verdict.schema.json")
    prompt_path = find_kit_file("review/reviewer-prompt.md")
    reviewer_prompt = prompt_path.read_text(encoding="utf-8")

    verdict_filename = f"review-{round_num}.json"
    stdout_filename = f"review-{round_num}-stdout.txt"
    stderr_filename = f"review-{round_num}-stderr.txt"

    # Get diff and changed files (fail closed on git or read failure)
    try:
        diff_proc = subprocess.run(
            [
                "git",
                "diff",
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
        if diff_proc.returncode != 0:
            raise RuntimeError(
                f"git diff failed (exit {diff_proc.returncode}): {diff_proc.stderr.strip()}"
            )
        diff_text = diff_proc.stdout
        changed_files = get_changed_files_contents(worktree, base_commit)
    except Exception as exc:
        return ReviewResult(
            round_num=round_num,
            argv=[*codex_cmd, "exec", "-"],
            exit_code=-1,
            duration_s=0.0,
            timed_out=False,
            verdict_path=verdict_filename,
            stdout_path=stdout_filename,
            stderr_path=stderr_filename,
            stdout="",
            stderr=str(exc),
            verdict=None,
            approved=False,
            inconsistent=False,
            is_error=True,
            error_message=f"Review context collection failed: {exc}",
        )

    stdin_content = build_review_stdin(
        reviewer_prompt=reviewer_prompt,
        goal=goal,
        test_cmd=test_cmd,
        gate_exit_code=gate_exit_code,
        integrity_violations=integrity_violations,
        diff_text=diff_text,
        changed_files=changed_files,
    )

    out_file = run_dir / verdict_filename
    run_dir.mkdir(parents=True, exist_ok=True)

    # Build command matching contract:
    # codex exec - --sandbox read-only -C <worktree>
    #   --output-schema <kit/review/verdict.schema.json> -o <run-dir>/review-<n>.json --ephemeral
    argv = [
        *codex_cmd,
        "exec",
        "-",
        "--sandbox",
        "read-only",
        "-C",
        str(worktree),
        "--output-schema",
        str(schema_path),
        "-o",
        str(out_file),
        "--ephemeral",
    ]

    t0 = time.monotonic()
    timed_out = False
    stdout = ""
    stderr = ""
    exit_code = 0

    try:
        if (
            codex_cmd
            and codex_cmd[0].lower().endswith((".bat", ".cmd"))
            and re.search(r"[&|^<>!%\r\n]", f"{worktree} {schema_path} {out_file}")
        ):
            raise RuntimeError(
                "Refusing .bat/.cmd shim for codex when paths contain cmd.exe metacharacters"
            )
        proc = subprocess.Popen(
            argv,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            start_new_session=(os.name != "nt"),
            cwd=str(worktree),
        )
        try:
            stdout, stderr = proc.communicate(input=stdin_content, timeout=timeout_s)
            exit_code = proc.returncode
        except subprocess.TimeoutExpired:
            timed_out = True
            kill_process_tree(proc.pid)
            try:
                proc.kill()
            except OSError:
                pass
            stdout, stderr = proc.communicate()
            exit_code = -1
    except Exception as exc:
        return ReviewResult(
            round_num=round_num,
            argv=argv,
            exit_code=-1,
            duration_s=time.monotonic() - t0,
            timed_out=False,
            verdict_path=verdict_filename,
            stdout_path=stdout_filename,
            stderr_path=stderr_filename,
            stdout=stdout,
            stderr=str(exc),
            verdict=None,
            approved=False,
            inconsistent=False,
            is_error=True,
            error_message=f"Process launch error: {exc}",
        )

    duration_s = time.monotonic() - t0

    # Write raw output files
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / stdout_filename).write_text(stdout, encoding="utf-8")
    (run_dir / stderr_filename).write_text(stderr, encoding="utf-8")

    if timed_out:
        return ReviewResult(
            round_num=round_num,
            argv=argv,
            exit_code=exit_code,
            duration_s=duration_s,
            timed_out=True,
            verdict_path=verdict_filename,
            stdout_path=stdout_filename,
            stderr_path=stderr_filename,
            stdout=stdout,
            stderr=stderr,
            verdict=None,
            approved=False,
            inconsistent=False,
            is_error=True,
            error_message="Codex review timed out",
        )

    if exit_code != 0:
        return ReviewResult(
            round_num=round_num,
            argv=argv,
            exit_code=exit_code,
            duration_s=duration_s,
            timed_out=False,
            verdict_path=verdict_filename,
            stdout_path=stdout_filename,
            stderr_path=stderr_filename,
            stdout=stdout,
            stderr=stderr,
            verdict=None,
            approved=False,
            inconsistent=False,
            is_error=True,
            error_message=f"Codex process exited with non-zero code {exit_code}",
        )

    if not out_file.is_file():
        return ReviewResult(
            round_num=round_num,
            argv=argv,
            exit_code=exit_code,
            duration_s=duration_s,
            timed_out=False,
            verdict_path=verdict_filename,
            stdout_path=stdout_filename,
            stderr_path=stderr_filename,
            stdout=stdout,
            stderr=stderr,
            verdict=None,
            approved=False,
            inconsistent=False,
            is_error=True,
            error_message=f"Verdict output file not found: {out_file}",
        )

    try:
        raw_verdict_text = out_file.read_text(encoding="utf-8")
        parsed_verdict = json.loads(raw_verdict_text)
    except Exception as exc:
        return ReviewResult(
            round_num=round_num,
            argv=argv,
            exit_code=exit_code,
            duration_s=duration_s,
            timed_out=False,
            verdict_path=verdict_filename,
            stdout_path=stdout_filename,
            stderr_path=stderr_filename,
            stdout=stdout,
            stderr=stderr,
            verdict=None,
            approved=False,
            inconsistent=False,
            is_error=True,
            error_message=f"Could not parse verdict JSON: {exc}",
        )

    valid, schema_err = validate_verdict_schema(parsed_verdict)
    if not valid:
        return ReviewResult(
            round_num=round_num,
            argv=argv,
            exit_code=exit_code,
            duration_s=duration_s,
            timed_out=False,
            verdict_path=verdict_filename,
            stdout_path=stdout_filename,
            stderr_path=stderr_filename,
            stdout=stdout,
            stderr=stderr,
            verdict=parsed_verdict,
            approved=False,
            inconsistent=False,
            is_error=True,
            error_message=f"Verdict failed schema validation: {schema_err}",
        )

    has_blocker = any(f.get("severity") == "blocker" for f in parsed_verdict.get("findings", []))
    inconsistent = parsed_verdict.get("approved") is True and has_blocker

    was_truncated = stdin_content.endswith(
        "\n[Notice: diff and file contents were truncated to 120 KB limit]\n"
    )
    if was_truncated and parsed_verdict.get("approved") is True:
        parsed_verdict = dict(parsed_verdict)
        parsed_verdict["approved"] = False
        parsed_verdict["findings"] = [
            *parsed_verdict.get("findings", []),
            {
                "severity": "blocker",
                "file": "",
                "line": None,
                "issue": (
                    "Review context exceeded the 120 KB cap and was truncated; "
                    "automatic approval rejected."
                ),
            },
        ]
        out_file.write_text(json.dumps(parsed_verdict, indent=2) + "\n", encoding="utf-8")
        has_blocker = True

    if inconsistent:
        approved = False
    else:
        approved = bool(parsed_verdict.get("approved")) and not has_blocker

    return ReviewResult(
        round_num=round_num,
        argv=argv,
        exit_code=exit_code,
        duration_s=duration_s,
        timed_out=False,
        verdict_path=verdict_filename,
        stdout_path=stdout_filename,
        stderr_path=stderr_filename,
        stdout=stdout,
        stderr=stderr,
        verdict=parsed_verdict,
        approved=approved,
        inconsistent=inconsistent,
        is_error=False,
    )


def execute_review_round(
    *,
    reviewer: str,
    worktree: pathlib.Path,
    run_dir: pathlib.Path,
    round_num: int,
    goal: str,
    test_cmd: str,
    gate_exit_code: int,
    integrity_violations: list[str],
    base_commit: str,
    codex_cmd: list[str] | None = None,
    claude_cmd: list[str] | None = None,
    timeout_s: float = DEFAULT_REVIEW_TIMEOUT,
) -> ReviewRoundOutcome:
    if reviewer == "codex":
        assert codex_cmd is not None
        res = run_codex_review(
            worktree=worktree,
            run_dir=run_dir,
            round_num=round_num,
            goal=goal,
            test_cmd=test_cmd,
            gate_exit_code=gate_exit_code,
            integrity_violations=integrity_violations,
            base_commit=base_commit,
            codex_cmd=codex_cmd,
            timeout_s=timeout_s,
        )
        return ReviewRoundOutcome(
            approved=res.approved,
            inconsistent=res.inconsistent,
            is_error=res.is_error,
            verdict=res.verdict,
            round_record=res.to_record(),
        )

    if reviewer == "claude":
        assert claude_cmd is not None
        res = run_claude_review(
            worktree=worktree,
            run_dir=run_dir,
            round_num=round_num,
            goal=goal,
            test_cmd=test_cmd,
            gate_exit_code=gate_exit_code,
            integrity_violations=integrity_violations,
            base_commit=base_commit,
            claude_cmd=claude_cmd,
            timeout_s=timeout_s,
        )
        return ReviewRoundOutcome(
            approved=res.approved,
            inconsistent=res.inconsistent,
            is_error=res.is_error,
            verdict=res.verdict,
            round_record=res.to_record(),
        )

    if reviewer == "both":
        assert codex_cmd is not None and claude_cmd is not None
        with ThreadPoolExecutor(max_workers=2) as pool:
            fut_codex = pool.submit(
                run_codex_review,
                worktree=worktree,
                run_dir=run_dir,
                round_num=round_num,
                goal=goal,
                test_cmd=test_cmd,
                gate_exit_code=gate_exit_code,
                integrity_violations=integrity_violations,
                base_commit=base_commit,
                codex_cmd=codex_cmd,
                timeout_s=timeout_s,
            )
            fut_claude = pool.submit(
                run_claude_review,
                worktree=worktree,
                run_dir=run_dir,
                round_num=round_num,
                goal=goal,
                test_cmd=test_cmd,
                gate_exit_code=gate_exit_code,
                integrity_violations=integrity_violations,
                base_commit=base_commit,
                claude_cmd=claude_cmd,
                timeout_s=timeout_s,
            )
            codex_res = fut_codex.result()
            claude_res = fut_claude.result()

        is_error = codex_res.is_error or claude_res.is_error
        inconsistent = codex_res.inconsistent or claude_res.inconsistent
        approved = (not is_error) and codex_res.approved and claude_res.approved

        combined_verdict: dict[str, Any] | None = None
        if not is_error and codex_res.verdict is not None and claude_res.verdict is not None:
            merged_findings: list[dict[str, Any]] = []
            for label, v_dict in (("codex", codex_res.verdict), ("claude", claude_res.verdict)):
                for item in v_dict.get("findings", []):
                    merged_findings.append(
                        {
                            "severity": item["severity"],
                            "file": item["file"],
                            "line": item["line"],
                            "issue": f"[{label}] {item['issue']}",
                        }
                    )
            combined_verdict = {
                "approved": approved,
                "summary": (
                    f"[codex] {codex_res.verdict.get('summary', '')}\n"
                    f"[claude] {claude_res.verdict.get('summary', '')}"
                ),
                "findings": merged_findings,
            }

        round_rec: dict[str, Any] = {
            "round": round_num,
            "reviewer": "both",
            "approved": approved,
            "inconsistent": inconsistent,
            "timed_out": codex_res.timed_out or claude_res.timed_out,
            "verdict": combined_verdict,
            "providers": {
                "codex": codex_res.to_record(),
                "claude": claude_res.to_record(),
            },
        }
        return ReviewRoundOutcome(
            approved=approved,
            inconsistent=inconsistent,
            is_error=is_error,
            verdict=combined_verdict,
            round_record=round_rec,
        )

    raise ValueError(f"Unsupported reviewer mode: {reviewer}")


def build_review_feedback_prompt(
    goal: str,
    test_cmd: str,
    verdict: dict[str, Any] | None,
    inconsistent: bool = False,
    reviewer: str = "codex",
) -> str:
    reviewer_label = {
        "codex": "Codex review",
        "claude": "Claude review",
        "both": "dual-family review (Codex + Claude)",
    }.get(reviewer, "independent review")
    lines = [
        f"Goal: {goal}\n",
        f"Test Command:\n{test_cmd}\n",
        (
            f"The previous attempt passed repository tests, "
            f"but was REJECTED by the independent {reviewer_label}."
        ),
    ]

    if inconsistent:
        lines.append(
            "Note: The reviewer returned 'approved: true' but reported 'blocker' findings, "
            "which is treated as a rejection.\n"
        )
    else:
        lines.append("\n")

    if verdict:
        summary = verdict.get("summary", "")
        if summary:
            lines.append(f"Reviewer Summary:\n{summary}\n")
        findings = verdict.get("findings", [])
        if findings:
            lines.append("Review Findings to Address:")
            for f in findings:
                sev = f.get("severity", "issue").upper()
                file_str = f.get("file", "unknown")
                line_str = f":{f.get('line')}" if f.get("line") is not None else ""
                issue = f.get("issue", "")
                lines.append(f"- [{sev}] {file_str}{line_str}: {issue}")
            lines.append("")

    lines.extend(
        [
            "Instructions:",
            "1. Address and fix every finding identified by the independent reviewer.",
            "2. Ensure the test command continues to pass.",
            "3. Finish with the conductor's report summarizing the fixes.",
        ]
    )
    return "\n".join(lines)


def rerun_review(
    repo: pathlib.Path,
    run_id: str,
    review_timeout: float = DEFAULT_REVIEW_TIMEOUT,
    reviewer: str | None = None,
) -> tuple[str, int, pathlib.Path]:
    from multiagent_kit.worktree import get_base_commit, is_repo_clean, validate_run_id

    validate_run_id(run_id)
    repo_dir = repo.resolve()
    runs_dir = repo_dir / ".multiagent-kit" / "runs" / run_id
    record_file = runs_dir / "record.json"

    if not record_file.is_file():
        raise FileNotFoundError(f"Run record not found: {record_file}")

    record_data = json.loads(record_file.read_text(encoding="utf-8"))

    prior_status = record_data.get("status")
    if prior_status == RunStatus.NEEDS_HUMAN_REVIEW:
        raise RuntimeError(
            f"Cannot re-review run '{run_id}': run already finished as needs_human_review."
        )

    base_commit = record_data.get("base_commit")
    if not isinstance(base_commit, str) or not base_commit.strip():
        raise RuntimeError(
            f"Cannot review run '{run_id}': run has no recorded base_commit "
            f"(status: {prior_status})."
        )

    raw_worktree = record_data.get("worktree")
    if not isinstance(raw_worktree, str) or not raw_worktree.strip():
        raise RuntimeError(
            f"Cannot review run '{run_id}': run has no isolated worktree (status: {prior_status})."
        )

    worktree_path = pathlib.Path(raw_worktree)
    if not worktree_path.is_dir():
        raise RuntimeError(
            f"Cannot review run '{run_id}': worktree directory no longer exists: {worktree_path}"
        )

    attempts = record_data.get("attempts")
    if not isinstance(attempts, list) or not attempts:
        raise RuntimeError(f"Cannot review run '{run_id}': run has no completed attempts.")

    last_attempt = attempts[-1]
    gate = last_attempt.get("gate") or {}
    gate_exit = gate.get("exit_code")
    violations = gate.get("integrity_violations") or []
    if gate_exit != 0 or violations:
        raise RuntimeError(
            f"Cannot review run '{run_id}': final attempt did not pass gate checks "
            f"(exit_code={gate_exit}, violations={len(violations)})."
        )

    if not is_repo_clean(worktree_path):
        raise RuntimeError(
            f"Cannot review run '{run_id}': worktree has uncommitted modifications since gating."
        )
    recorded_head = gate.get("head_commit")
    if not isinstance(recorded_head, str) or not recorded_head.strip():
        raise RuntimeError(
            f"Cannot review run '{run_id}': gate record is missing gated head_commit."
        )
    current_head = get_base_commit(worktree_path)
    if current_head != recorded_head:
        raise RuntimeError(
            f"Cannot review run '{run_id}': worktree HEAD ({current_head}) differs from "
            f"gated commit ({recorded_head})."
        )

    cfg = record_data.get("config") or {}
    recorded_reviewer = cfg.get("reviewer")
    effective_reviewer = reviewer or recorded_reviewer or "codex"
    if effective_reviewer not in VALID_REVIEWERS:
        raise RuntimeError(
            f"Unsupported reviewer '{effective_reviewer}'; must be one of {VALID_REVIEWERS}."
        )
    if recorded_reviewer == "both" and effective_reviewer != "both":
        raise RuntimeError(
            f"Cannot downgrade dual-reviewer consensus run '{run_id}' from 'both' "
            f"to single reviewer '{effective_reviewer}'."
        )

    recorded_engine = cfg.get("engine") or "agy"
    if recorded_engine == "claude" and effective_reviewer == "claude":
        raise RuntimeError(
            "Cross-family review required: run authored by engine 'claude' "
            "must be reviewed with 'codex' or 'both'."
        )

    resolved_codex: ResolvedTool | None = None
    resolved_claude: ResolvedTool | None = None
    tools_dict = record_data.setdefault("tools", {})
    if effective_reviewer in ("codex", "both"):
        resolved_codex = resolve_codex()
        tools_dict["codex"] = {
            "path": resolved_codex.display_path,
            "version": resolved_codex.version,
        }
    if effective_reviewer in ("claude", "both"):
        resolved_claude = resolve_claude()
        tools_dict["claude"] = {
            "path": resolved_claude.display_path,
            "version": resolved_claude.version,
        }

    goal = record_data.get("goal", "")
    test_cmd = cfg.get("test_cmd", "")

    existing_review = record_data.get("review") or {}
    existing_rounds = existing_review.get("rounds", [])
    round_num = len(existing_rounds) + 1

    outcome = execute_review_round(
        reviewer=effective_reviewer,
        worktree=worktree_path,
        run_dir=runs_dir,
        round_num=round_num,
        goal=goal,
        test_cmd=test_cmd,
        gate_exit_code=gate_exit,
        integrity_violations=violations,
        base_commit=base_commit,
        codex_cmd=resolved_codex.cmd_prefix if resolved_codex else None,
        claude_cmd=resolved_claude.cmd_prefix if resolved_claude else None,
        timeout_s=review_timeout,
    )

    existing_rounds.append(outcome.round_record)
    record_data["review"] = {"rounds": existing_rounds}
    if isinstance(record_data.get("config"), dict):
        record_data["config"]["reviewer"] = effective_reviewer

    if outcome.is_error:
        status = RunStatus.REVIEW_ERROR
    elif outcome.approved:
        status = RunStatus.PASSED
    else:
        status = RunStatus.NEEDS_HUMAN_REVIEW

    exit_code = STATUS_EXIT_CODES.get(status, 1)
    record_data["status"] = status
    record_data["exit_code"] = exit_code

    record_file.write_text(json.dumps(record_data, indent=2) + "\n", encoding="utf-8")
    return status, exit_code, record_file
