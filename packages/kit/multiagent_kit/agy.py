from __future__ import annotations

import json
import os
import pathlib
import re
import shutil
import signal
import subprocess
import time
from dataclasses import dataclass, field
from typing import Any

from multiagent_kit.constants import MIN_AGY_VERSION, RunStatus

_CMD_SHIM_UNSAFE_RE = re.compile(r"[&|^<>!%\r\n]")


class ToolResolutionError(Exception):
    """Raised when agy tool resolution fails or version check fails."""


@dataclass
class ResolvedTool:
    cmd_prefix: list[str]
    display_path: str
    version: str


def _reject_if_within_repo(cmd_prefix: list[str], reject_within_dir: pathlib.Path | None) -> None:
    if reject_within_dir is None:
        return
    import sys

    repo_resolved = reject_within_dir.resolve()
    running_py = pathlib.Path(sys.executable).resolve()
    for idx, tok in enumerate(cmd_prefix):
        cand = pathlib.Path(tok)
        if not cand.is_absolute():
            cand = (pathlib.Path.cwd() / cand).resolve()
        try:
            resolved_cand = cand.resolve()
            if idx == 0 and len(cmd_prefix) > 1 and resolved_cand == running_py:
                continue
            if cand.exists() and resolved_cand.is_relative_to(repo_resolved):
                raise ToolResolutionError(
                    f"Refusing untrusted executable inside inspected repository: {cand}"
                )
        except OSError:
            continue


def resolve_agy(*, reject_within_dir: pathlib.Path | None = None) -> ResolvedTool:
    override = os.environ.get("MULTIAGENT_KIT_AGY")
    if override:
        override = override.strip()
        if override.startswith("["):
            try:
                parsed = json.loads(override)
            except json.JSONDecodeError as err:
                raise ToolResolutionError(f"MULTIAGENT_KIT_AGY is not valid JSON: {err}") from err
            if not isinstance(parsed, list) or not parsed:
                raise ToolResolutionError("MULTIAGENT_KIT_AGY must be a non-empty array")
            target = pathlib.Path(parsed[0])
            if not target.is_file():
                raise ToolResolutionError(f"MULTIAGENT_KIT_AGY target not found: {target}")
            if len(parsed) > 1 and parsed[1].endswith(".py"):
                script = pathlib.Path(parsed[1])
                if not script.is_file():
                    raise ToolResolutionError(
                        f"Script specified in MULTIAGENT_KIT_AGY not found: {script}"
                    )
            cmd_prefix = [str(x) for x in parsed]
            display_path = str(parsed[0])
        else:
            target = pathlib.Path(override)
            if not target.is_file():
                raise ToolResolutionError(f"MULTIAGENT_KIT_AGY target not found: {target}")
            cmd_prefix = [override]
            display_path = override
    else:
        found = shutil.which("agy")
        if not found:
            raise ToolResolutionError("agy executable not found on PATH")
        cmd_prefix = [found]
        display_path = found

    _reject_if_within_repo(cmd_prefix, reject_within_dir)

    # Check version from an isolated working directory and clean PYTHON* environment
    import tempfile

    probe_env = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")}
    try:
        proc = subprocess.run(
            [*cmd_prefix, "--version"],
            cwd=tempfile.gettempdir(),
            env=probe_env,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except Exception as exc:
        raise ToolResolutionError(f"Failed to run agy --version: {exc}") from exc

    if proc.returncode != 0:
        raise ToolResolutionError(
            f"agy --version returned exit code {proc.returncode}: {proc.stderr.strip()}"
        )

    version_output = (proc.stdout + " " + proc.stderr).strip()
    match = re.search(r"(\d+)\.(\d+)\.(\d+)", version_output)
    if not match:
        raise ToolResolutionError(f"Could not parse agy version from output: '{version_output}'")

    parsed_ver = (int(match.group(1)), int(match.group(2)), int(match.group(3)))
    if parsed_ver < MIN_AGY_VERSION:
        raise ToolResolutionError(
            f"agy version {match.group(0)} is below the minimum required "
            f"{'.'.join(map(str, MIN_AGY_VERSION))}"
        )

    return ResolvedTool(
        cmd_prefix=cmd_prefix,
        display_path=display_path,
        version=match.group(0),
    )


def kill_process_tree(pid: int) -> None:
    import sys

    if sys.platform == "win32":
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(pid)],
            capture_output=True,
            check=False,
            timeout=15,
        )
    else:
        try:
            os.killpg(pid, signal.SIGKILL)
        except OSError:
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass


def build_initial_prompt(
    goal: str,
    test_cmd: str,
    protected: list[str],
    allow_paths: list[str] | None = None,
) -> str:
    from multiagent_kit.gate import is_path_exempt

    exempt = list(allow_paths or [])
    effective_protected = [p for p in protected if not is_path_exempt(p, exempt)]
    protected_str = "\n".join(f"- {p}" for p in effective_protected)
    allow_note = ""
    if exempt:
        allow_str = "\n".join(f"- {p}" for p in exempt)
        allow_note = f"\nExplicitly Exempted Paths (allowed to modify for this run):\n{allow_str}\n"
    return (
        f"Goal: {goal}\n\n"
        f"Test Command:\n"
        f"{test_cmd}\n\n"
        f"Protected Paths (do not modify or delete pre-existing files matching these paths):\n"
        f"{protected_str}\n"
        f"{allow_note}\n"
        f"Instructions:\n"
        f"1. Implement the requested changes in this workspace to achieve the goal.\n"
        f"2. Ensure the test command passes.\n"
        f"3. Finish with the conductor's report summarizing what was done.\n"
    )


def build_retry_prompt(
    goal: str,
    test_cmd: str,
    test_output: str,
    violations: list[str] | None = None,
    base_commit: str | None = None,
    protected: list[str] | None = None,
) -> str:
    max_output_len = 8192
    if len(test_output) > max_output_len:
        truncated_output = "... [truncated to last 8 KB]\n" + test_output[-max_output_len:]
    else:
        truncated_output = test_output

    violations_block = ""
    if violations:
        violations_block = (
            "Integrity Violations:\n" + "\n".join(f"- {v}" for v in violations) + "\n\n"
        )

    base_note = (
        f"Base Commit (prior attempts are committed; inspect cumulative changes with "
        f"'git diff {base_commit}'):\n{base_commit}\n\n"
        if base_commit
        else ""
    )
    protected_note = (
        "Protected Paths:\n" + "\n".join(f"- {p}" for p in protected) + "\n\n" if protected else ""
    )
    test_block = (
        f"Test Output:\n{truncated_output}\n\n"
        if (truncated_output and (not violations or truncated_output != "\n".join(violations)))
        else ""
    )

    return (
        f"Goal: {goal}\n\n"
        f"Test Command:\n"
        f"{test_cmd}\n\n"
        f"{base_note}"
        f"{protected_note}"
        f"The previous attempt failed gate checks. Please fix the issues:\n\n"
        f"{violations_block}"
        f"{test_block}"
        f"Instructions:\n"
        f"1. Fix the failing tests and any integrity violations.\n"
        f"2. Ensure the test command passes.\n"
        f"3. Finish with the conductor's report.\n"
    )


@dataclass
class TurnResult:
    argv: list[str]
    exit_code: int
    duration_s: float
    timed_out: bool
    stdout: str
    stderr: str
    status: str | None = None
    conversation_id: str | None = None
    denied_actions: list[dict[str, Any]] = field(default_factory=list)
    usage: dict[str, Any] = field(default_factory=dict)
    response: str = ""


def invoke_agy(
    worktree: pathlib.Path,
    agy_cmd: list[str],
    prompt: str,
    attempt: int,
    agent: str,
    timeout_s: float,
    guard_log_offset: int,
) -> tuple[TurnResult, int]:
    if attempt == 1:
        argv = [
            *agy_cmd,
            "--new-project",
            "--agent",
            agent,
            "--mode",
            "accept-edits",
            "--output-format",
            "json",
            "--print-timeout",
            f"{int(timeout_s)}s",
            "--input-format",
            "text",
        ]
    else:
        argv = [
            *agy_cmd,
            "--project",
            worktree.name,
            "--agent",
            agent,
            "--mode",
            "accept-edits",
            "--output-format",
            "json",
            "--print-timeout",
            f"{int(timeout_s)}s",
            "--input-format",
            "text",
        ]

    if (
        agy_cmd
        and agy_cmd[0].lower().endswith((".bat", ".cmd"))
        and _CMD_SHIM_UNSAFE_RE.search(str(worktree))
    ):
        raise ToolResolutionError(
            f"Refusing .bat/.cmd shim for agy when worktree path contains cmd.exe metacharacters: "
            f"'{worktree}'"
        )

    start_time = time.monotonic()
    timed_out = False
    proc = subprocess.Popen(
        argv,
        cwd=str(worktree),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        start_new_session=(os.name != "nt"),
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
    )

    try:
        stdout, stderr = proc.communicate(input=prompt, timeout=timeout_s)
    except subprocess.TimeoutExpired:
        kill_process_tree(proc.pid)
        stdout, stderr = proc.communicate()
        timed_out = True

    duration_s = round(time.monotonic() - start_time, 2)
    exit_code = proc.returncode if proc.returncode is not None else -1

    # Classify the turn
    status: str | None = None
    conversation_id: str | None = None
    denied_actions: list[dict[str, Any]] = []
    usage: dict[str, Any] = {}
    response_text = ""

    # Timeout classification
    if timed_out or "[agy] print timeout after" in stderr or "print timeout after" in stderr:
        status = RunStatus.TIMEOUT
    # Agent error classification
    elif exit_code == 3 or "AGY_ERROR" in stderr or "AGY_ERROR" in stdout or exit_code != 0:
        status = RunStatus.AGENT_ERROR
    else:
        # Parse JSON output
        try:
            parsed = json.loads(stdout)
            if not isinstance(parsed, dict) or (
                "status" not in parsed and "response" not in parsed
            ):
                status = RunStatus.PROTOCOL_ERROR
            else:
                conversation_id = parsed.get("conversation_id")
                raw_denied = parsed.get("denied_actions", [])
                if not isinstance(raw_denied, list):
                    status = RunStatus.PROTOCOL_ERROR
                else:
                    denied_actions = raw_denied
                    usage = parsed.get("usage", {})
                    response_text = str(parsed.get("response", ""))

                    if denied_actions:
                        status = RunStatus.PERMISSION_DENIED
                    elif "denied by pre-tool hook" in response_text or (
                        "JSON hook " in response_text and " failed" in response_text
                    ):
                        status = RunStatus.PERMISSION_DENIED
        except Exception:
            status = RunStatus.PROTOCOL_ERROR

    # Check guard log (fail-closed on truncation, read error, or corrupt JSON line)
    new_guard_log_offset = guard_log_offset
    guard_log_path = worktree / ".multiagent-kit" / "guard-log.jsonl"
    if guard_log_path.is_file():
        try:
            lines = guard_log_path.read_text(encoding="utf-8").splitlines()
            if len(lines) < guard_log_offset:
                status = RunStatus.PERMISSION_DENIED
                new_guard_log_offset = len(lines)
            else:
                new_lines = lines[guard_log_offset:]
                new_guard_log_offset = len(lines)
                for line in new_lines:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        entry = json.loads(line)
                    except json.JSONDecodeError:
                        status = RunStatus.PERMISSION_DENIED
                        continue
                    if not isinstance(entry, dict):
                        status = RunStatus.PERMISSION_DENIED
                    else:
                        decision = str(entry.get("decision", "")).strip().lower()
                        if decision != "allow":
                            status = RunStatus.PERMISSION_DENIED
        except OSError:
            status = RunStatus.PERMISSION_DENIED

    return (
        TurnResult(
            argv=argv,
            exit_code=exit_code,
            duration_s=duration_s,
            timed_out=timed_out,
            stdout=stdout,
            stderr=stderr,
            status=status,
            conversation_id=conversation_id,
            denied_actions=denied_actions,
            usage=usage,
            response=response_text,
        ),
        new_guard_log_offset,
    )
