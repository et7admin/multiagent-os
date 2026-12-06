from __future__ import annotations

import json
import os
import pathlib
import re
import shutil
import subprocess
import time
from typing import TYPE_CHECKING, Any

from multiagent_kit.agy import (
    ResolvedTool,
    ToolResolutionError,
    TurnResult,
    _reject_if_within_repo,
    kill_process_tree,
)
from multiagent_kit.constants import MIN_CLAUDE_VERSION, RunStatus
from multiagent_kit.gate import split_test_cmd

if TYPE_CHECKING:
    from multiagent_kit.review import ReviewResult

CLAUDE_REVIEWER_DISALLOWED: str = ",".join(
    [
        "Read(.env)",
        "Read(.env.*)",
        "Read(**/.env)",
        "Read(**/.env.*)",
        "Read(.envrc)",
        "Read(**/.envrc)",
        "Read(*.pem)",
        "Read(**/*.pem)",
        "Read(*.key)",
        "Read(**/*.key)",
        "Read(*id_rsa*)",
        "Read(**/*id_rsa*)",
        "Read(*id_ed25519*)",
        "Read(**/*id_ed25519*)",
        "Read(.git-credentials)",
        "Read(**/.git-credentials)",
        "Read(.netrc)",
        "Read(**/.netrc)",
        "Read(**/.aws/credentials)",
        "Grep(.env)",
        "Grep(**/.env)",
        "Grep(**/.env.*)",
        "Grep(.envrc)",
        "Grep(**/.envrc)",
        "Grep(*.pem)",
        "Grep(**/*.pem)",
        "Grep(*.key)",
        "Grep(**/*.key)",
        "Grep(*id_rsa*)",
        "Grep(**/*id_rsa*)",
        "Grep(*id_ed25519*)",
        "Grep(**/*id_ed25519*)",
        "Grep(.git-credentials)",
        "Grep(**/.git-credentials)",
        "Grep(.netrc)",
        "Grep(**/.netrc)",
        "Grep(**/.aws/credentials)",
    ]
)

_SHELL_META_RE = re.compile(r"[;&|><`$\r\n]")


def _clean_claude_env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k != "CLAUDECODE"}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def _regex_scrub_cost_fields(text: str) -> str:
    pattern = (
        r'"(?:total_cost_usd|costUSD)"\s*'
        r'(?::\s*(?:"[^"\r\n]*"?|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?|[A-Za-z0-9_.-]*)?)?\s*,?'
    )
    return re.sub(pattern, "", text)


def scrub_claude_stdout(raw_stdout: str) -> str:
    """Strip USD cost estimates from Claude JSON envelopes before saving artifacts."""
    stripped = raw_stdout.strip()
    if not stripped:
        return raw_stdout
    try:
        data = json.loads(stripped)
    except json.JSONDecodeError:
        return _regex_scrub_cost_fields(raw_stdout)
    if not isinstance(data, dict):
        return _regex_scrub_cost_fields(raw_stdout)
    data.pop("total_cost_usd", None)
    model_usage = data.get("modelUsage")
    if isinstance(model_usage, dict):
        for entry in model_usage.values():
            if isinstance(entry, dict):
                entry.pop("costUSD", None)
    return json.dumps(data) + "\n"


def resolve_claude(*, reject_within_dir: pathlib.Path | None = None) -> ResolvedTool:
    override = os.environ.get("MULTIAGENT_KIT_CLAUDE")
    if override:
        override = override.strip()
        if override.startswith("["):
            try:
                parsed = json.loads(override)
            except json.JSONDecodeError as err:
                raise ToolResolutionError(
                    f"MULTIAGENT_KIT_CLAUDE is not valid JSON: {err}"
                ) from err
            if not isinstance(parsed, list) or not parsed:
                raise ToolResolutionError("MULTIAGENT_KIT_CLAUDE must be a non-empty array")
            target = pathlib.Path(parsed[0])
            if not target.is_file():
                raise ToolResolutionError(f"MULTIAGENT_KIT_CLAUDE target not found: {target}")
            if len(parsed) > 1 and str(parsed[1]).endswith(".py"):
                script = pathlib.Path(parsed[1])
                if not script.is_file():
                    raise ToolResolutionError(
                        f"Script specified in MULTIAGENT_KIT_CLAUDE not found: {script}"
                    )
            cmd_prefix = [str(x) for x in parsed]
            display_path = str(parsed[0])
        else:
            target = pathlib.Path(override)
            if not target.is_file():
                raise ToolResolutionError(f"MULTIAGENT_KIT_CLAUDE target not found: {target}")
            cmd_prefix = [override]
            display_path = override
    else:
        candidates = [
            pathlib.Path.home() / ".local" / "bin" / "claude.exe",
            pathlib.Path.home() / ".local" / "bin" / "claude",
        ]
        found = shutil.which("claude")
        if found and not found.lower().endswith((".bat", ".cmd")):
            cmd_prefix = [found]
            display_path = found
        else:
            local_bin = next(
                (
                    c
                    for c in candidates
                    if c.is_file() and not c.name.lower().endswith((".bat", ".cmd"))
                ),
                None,
            )
            if local_bin is not None:
                cmd_prefix = [str(local_bin)]
                display_path = str(local_bin)
            elif found:
                cmd_prefix = [found]
                display_path = found
            else:
                raise ToolResolutionError(
                    "Claude Code CLI executable not found on PATH or in ~/.local/bin/claude"
                )

    if cmd_prefix[0].lower().endswith((".bat", ".cmd")):
        raise ToolResolutionError(
            f"Refusing .bat/.cmd shim for Claude CLI ({cmd_prefix[0]}): "
            "native executable required to prevent cmd.exe argument re-parsing."
        )

    _reject_if_within_repo(cmd_prefix, reject_within_dir)

    import tempfile

    probe_env = {k: v for k, v in _clean_claude_env().items() if not k.startswith("PYTHON")}
    try:
        proc_ver = subprocess.run(
            [*cmd_prefix, "--version"],
            cwd=tempfile.gettempdir(),
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
            env=probe_env,
        )
    except Exception as exc:
        raise ToolResolutionError(f"Failed to run claude --version: {exc}") from exc

    if proc_ver.returncode != 0:
        raise ToolResolutionError(
            f"claude --version returned exit code {proc_ver.returncode}: {proc_ver.stderr.strip()}"
        )

    ver_output = (proc_ver.stdout + " " + proc_ver.stderr).strip()
    match = re.search(r"(\d+)\.(\d+)\.(\d+)", ver_output)
    if not match:
        raise ToolResolutionError(f"Could not parse claude version from output: '{ver_output}'")

    parsed_ver = (int(match.group(1)), int(match.group(2)), int(match.group(3)))
    if parsed_ver < MIN_CLAUDE_VERSION:
        raise ToolResolutionError(
            f"claude version {match.group(0)} is below the minimum required "
            f"{'.'.join(map(str, MIN_CLAUDE_VERSION))}"
        )

    try:
        proc_auth = subprocess.run(
            [*cmd_prefix, "auth", "status"],
            cwd=tempfile.gettempdir(),
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
            env=probe_env,
        )
    except Exception as exc:
        raise ToolResolutionError(f"Failed to check claude auth status: {exc}") from exc

    auth_ok = False
    if proc_auth.returncode == 0 and proc_auth.stdout.strip():
        try:
            auth_payload = json.loads(proc_auth.stdout)
            if isinstance(auth_payload, dict) and auth_payload.get("loggedIn") is True:
                auth_ok = True
        except json.JSONDecodeError:
            auth_ok = False

    if not auth_ok:
        raise ToolResolutionError(
            "Claude Code CLI is not signed in. Run 'claude auth login' to authenticate."
        )

    return ResolvedTool(
        cmd_prefix=cmd_prefix,
        display_path=display_path,
        version=match.group(0),
    )


def normalize_claude_usage(raw_usage: Any) -> dict[str, int]:
    """Extract token counts from Claude CLI JSON output without persisting USD estimates."""
    if not isinstance(raw_usage, dict):
        return {}
    out: dict[str, int] = {}
    for key in (
        "input_tokens",
        "output_tokens",
        "cache_read_input_tokens",
        "cache_creation_input_tokens",
    ):
        val = raw_usage.get(key)
        if isinstance(val, int) and not isinstance(val, bool):
            out[key] = val
    details = raw_usage.get("output_tokens_details")
    if isinstance(details, dict):
        thinking = details.get("thinking_tokens")
        if isinstance(thinking, int) and not isinstance(thinking, bool):
            out["thinking_tokens"] = thinking
    if "input_tokens" in out and "output_tokens" in out:
        out["total_tokens"] = out["input_tokens"] + out["output_tokens"]
    return out


def _strip_frontmatter(markdown_text: str) -> str:
    if markdown_text.startswith("---"):
        parts = markdown_text.split("---", 2)
        if len(parts) == 3:
            return parts[2].strip()
    return markdown_text.strip()


def _load_agent_body(agent_name: str) -> str:
    override = os.environ.get("MULTIAGENT_KIT_SOURCE_DIR")
    candidates: list[pathlib.Path] = []
    if override and override.strip():
        base = pathlib.Path(override.strip()).resolve()
        candidates.extend(
            [
                base / "agents" / f"{agent_name}.md",
                base / "kit" / "agents" / f"{agent_name}.md",
            ]
        )
    pkg_dir = pathlib.Path(__file__).resolve().parent
    candidates.extend(
        [
            pkg_dir / "kit" / "agents" / f"{agent_name}.md",
            pkg_dir.parent / "kit" / "agents" / f"{agent_name}.md",
        ]
    )
    for candidate in candidates:
        if candidate.is_file():
            body = _strip_frontmatter(candidate.read_text(encoding="utf-8"))
            body = body.replace(" (e.g., `EXIT=$LASTEXITCODE`)", "")
            return (
                f"{body}\n\n"
                "## Headless Claude Code Execution Rules\n"
                "- Tool mapping in Claude Code: `view_file` -> `Read`/`Glob`/`Grep`, "
                "`write_to_file` -> `Write`, `replace_file_content` -> `Edit`, "
                "`run_command` -> `Bash`, `invoke_subagent` -> `Agent`.\n"
                "- When delegating to specialists (`researcher`, `builder`, `validator`), "
                "use the `Agent` tool with `subagent_type` set to the specialist name.\n"
                "- Run every allowed `Bash` command as a single standalone command with no "
                "shell chaining (`;`, `&&`, `||`, `|`), redirection, `cd` prefixes, or "
                "`echo` exit-code suffixes. The `Bash` tool reports exit codes directly, and "
                "chained commands are rejected by headless permission rules."
            )
    raise FileNotFoundError(f"Could not find agent definition: kit/agents/{agent_name}.md")


def build_claude_agents_spec() -> dict[str, dict[str, Any]]:
    return {
        "researcher": {
            "description": "Read-only context and discovery specialist that inspects files.",
            "prompt": _load_agent_body("researcher"),
            "tools": ["Read", "Glob", "Grep"],
        },
        "builder": {
            "description": "Implementation specialist that edits assigned files and runs tests.",
            "prompt": _load_agent_body("builder"),
            "tools": ["Read", "Glob", "Grep", "Edit", "Write", "Bash"],
        },
        "validator": {
            "description": "Quality gate specialist that runs automated test commands.",
            "prompt": _load_agent_body("validator"),
            "tools": ["Read", "Glob", "Grep", "Bash"],
        },
    }


def build_claude_engine_tools(
    test_cmd: str,
    deny_write: list[str] | None = None,
) -> tuple[list[str], list[str]]:
    allowed = [
        "Read",
        "Glob",
        "Grep",
        "Edit",
        "Write",
        "Agent",
        "Bash(git status*)",
        "Bash(git diff*)",
        "Bash(python -m pytest*)",
        "Bash(ruff check*)",
    ]
    clean_test = test_cmd.strip()
    if clean_test and not _SHELL_META_RE.search(clean_test):
        tokens = split_test_cmd(clean_test)
        if tokens:
            for candidate_cmd in dict.fromkeys((clean_test, clean_test.replace("\\", "/"))):
                for rule in (f"Bash({candidate_cmd})", f"Bash({candidate_cmd} *)"):
                    if rule not in allowed:
                        allowed.append(rule)

    effective_deny_write = list(deny_write) if deny_write is not None else ["acceptance/**"]
    if "acceptance/**" not in effective_deny_write:
        effective_deny_write.insert(0, "acceptance/**")

    disallowed = [
        "Read(.env)",
        "Read(.env.*)",
        "Read(**/.env)",
        "Read(**/.env.*)",
        "Read(.envrc)",
        "Read(**/.envrc)",
        "Edit(.env)",
        "Edit(.env.*)",
        "Edit(**/.env)",
        "Edit(**/.env.*)",
        "Edit(.envrc)",
        "Edit(**/.envrc)",
        "Write(.env)",
        "Write(.env.*)",
        "Write(**/.env)",
        "Write(**/.env.*)",
        "Write(.envrc)",
        "Write(**/.envrc)",
        "Read(*.pem)",
        "Read(**/*.pem)",
        "Read(*.key)",
        "Read(**/*.key)",
        "Read(*id_rsa*)",
        "Read(**/*id_rsa*)",
        "Read(*id_ed25519*)",
        "Read(**/*id_ed25519*)",
        "Read(.git-credentials)",
        "Read(**/.git-credentials)",
        "Read(.netrc)",
        "Read(**/.netrc)",
        "Read(**/.aws/credentials)",
        "Grep(.env)",
        "Grep(**/.env)",
        "Grep(**/.env.*)",
        "Grep(.envrc)",
        "Grep(**/.envrc)",
        "Grep(*.pem)",
        "Grep(**/*.pem)",
        "Grep(*.key)",
        "Grep(**/*.key)",
        "Grep(*id_rsa*)",
        "Grep(**/*id_rsa*)",
        "Grep(*id_ed25519*)",
        "Grep(**/*id_ed25519*)",
        "Grep(.git-credentials)",
        "Grep(**/.git-credentials)",
        "Grep(.netrc)",
        "Grep(**/.netrc)",
        "Grep(**/.aws/credentials)",
        "Edit(.git/**)",
        "Write(.git/**)",
        "Edit(.multiagent-kit/**)",
        "Write(.multiagent-kit/**)",
        "Edit(.agents/**)",
        "Write(.agents/**)",
    ]
    for pat in effective_deny_write:
        for tool_prefix in ("Edit", "Write"):
            entry = f"{tool_prefix}({pat})"
            if entry not in disallowed:
                disallowed.append(entry)

    disallowed.extend(
        [
            "Bash(git push*)",
            "Bash(git reset*)",
            "Bash(git clean*)",
            "Bash(git checkout --*)",
            "Bash(git diff*--output*)",
            "Bash(git diff*--no-index*)",
            "Bash(*--deselect*)",
            "Bash(*--collect-only*)",
            "Bash(*--co)",
            "Bash(*--co *)",
            "Bash(* -k*)",
            "Bash(*pytest* -m*)",
            "Bash(*--ignore*)",
            "Bash(*--ignore-glob*)",
            "Bash(*--rootdir*)",
            "Bash(* -p*)",
            "Bash(* -c*)",
            "Bash(* -o*)",
            "Bash(*--exit-zero*)",
            "Bash(*--select*)",
            "Bash(*--exclude*)",
            "Bash(*--fix*)",
            "Bash(*--unsafe-fixes*)",
            "Bash(*--config*)",
            "Bash(rm -rf*)",
        ]
    )
    return allowed, disallowed


def invoke_claude(
    worktree: pathlib.Path,
    claude_cmd: list[str],
    prompt: str,
    attempt: int,
    agent: str,
    test_cmd: str,
    timeout_s: float,
    guard_log_offset: int,
    deny_write: list[str] | None = None,
) -> tuple[TurnResult, int]:
    del attempt
    allowed_tools, disallowed_tools = build_claude_engine_tools(test_cmd, deny_write=deny_write)
    agents_spec = build_claude_agents_spec()
    system_prompt = _load_agent_body(agent)

    argv = [
        *claude_cmd,
        "-p",
        "--input-format",
        "text",
        "--output-format",
        "json",
        "--restricted",
        "--disable-slash-commands",
        "--tools",
        "Read,Glob,Grep,Edit,Write,Agent,Bash",
        "--permission-mode",
        "acceptEdits",
        "--strict-mcp-config",
        "--allowedTools",
        ",".join(allowed_tools),
        "--disallowedTools",
        ",".join(disallowed_tools),
        "--permission-prompts",
        "none",
        "--no-session-persistence",
        "--agents",
        json.dumps(agents_spec, separators=(",", ":")),
        "--append-system-prompt",
        system_prompt,
    ]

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
        env=_clean_claude_env(),
    )

    try:
        stdout, stderr = proc.communicate(input=prompt, timeout=timeout_s)
    except subprocess.TimeoutExpired:
        kill_process_tree(proc.pid)
        stdout, stderr = proc.communicate()
        timed_out = True

    duration_s = round(time.monotonic() - start_time, 2)
    exit_code = proc.returncode if proc.returncode is not None else -1
    clean_stdout = scrub_claude_stdout(stdout)

    status: str | None = None
    session_id: str | None = None
    denied_actions: list[dict[str, Any]] = []
    usage: dict[str, Any] = {}
    response_text = ""

    if timed_out:
        status = RunStatus.TIMEOUT
    else:
        parsed: Any = None
        if stdout.strip():
            try:
                parsed = json.loads(stdout)
            except json.JSONDecodeError:
                parsed = None

        if isinstance(parsed, dict):
            raw_sid = parsed.get("session_id")
            session_id = str(raw_sid) if raw_sid is not None else None
            usage = normalize_claude_usage(parsed.get("usage"))
            raw_denials = parsed.get("permission_denials", [])
            if not isinstance(raw_denials, list) or any(
                not isinstance(d, dict) for d in raw_denials
            ):
                status = RunStatus.PROTOCOL_ERROR
            else:
                denied_actions = list(raw_denials)
                if denied_actions:
                    status = RunStatus.PERMISSION_DENIED
                elif exit_code != 0 or bool(parsed.get("is_error")):
                    status = RunStatus.AGENT_ERROR
                elif parsed.get("type") != "result" or not isinstance(parsed.get("result"), str):
                    status = RunStatus.PROTOCOL_ERROR
                else:
                    response_text = parsed["result"]
        elif exit_code != 0:
            status = RunStatus.AGENT_ERROR
        else:
            status = RunStatus.PROTOCOL_ERROR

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
            stdout=clean_stdout,
            stderr=stderr,
            status=status,
            conversation_id=session_id,
            denied_actions=denied_actions,
            usage=usage,
            response=response_text,
        ),
        new_guard_log_offset,
    )


def run_claude_review(
    worktree: pathlib.Path,
    run_dir: pathlib.Path,
    round_num: int,
    goal: str,
    test_cmd: str,
    gate_exit_code: int,
    integrity_violations: list[str],
    base_commit: str,
    claude_cmd: list[str],
    timeout_s: float = 600.0,
) -> ReviewResult:
    from multiagent_kit.review import (
        ReviewResult,
        build_review_stdin,
        find_kit_file,
        get_changed_files_contents,
        validate_verdict_schema,
    )

    verdict_filename = f"review-{round_num}-claude.json"
    stdout_filename = f"review-{round_num}-claude-stdout.txt"
    stderr_filename = f"review-{round_num}-claude-stderr.txt"

    schema_path = find_kit_file("review/verdict.schema.json")
    compact_schema = json.dumps(
        json.loads(schema_path.read_text(encoding="utf-8")),
        separators=(",", ":"),
    )
    prompt_path = find_kit_file("review/reviewer-prompt.md")
    claude_reviewer_prompt = prompt_path.read_text(encoding="utf-8")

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
            argv=[*claude_cmd, "-p"],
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
            reviewer="claude",
        )

    stdin_content = build_review_stdin(
        reviewer_prompt=claude_reviewer_prompt,
        goal=goal,
        test_cmd=test_cmd,
        gate_exit_code=gate_exit_code,
        integrity_violations=integrity_violations,
        diff_text=diff_text,
        changed_files=changed_files,
    )

    out_file = run_dir / verdict_filename
    run_dir.mkdir(parents=True, exist_ok=True)

    argv = [
        *claude_cmd,
        "-p",
        "--input-format",
        "text",
        "--output-format",
        "json",
        "--json-schema",
        compact_schema,
        "--restricted",
        "--strict-mcp-config",
        "--tools",
        "",
        "--disallowedTools",
        CLAUDE_REVIEWER_DISALLOWED,
        "--permission-prompts",
        "none",
        "--no-session-persistence",
    ]

    t0 = time.monotonic()
    timed_out = False
    stdout = ""
    stderr = ""
    exit_code = 0

    try:
        proc = subprocess.Popen(
            argv,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            cwd=str(run_dir),
            env=_clean_claude_env(),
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
            reviewer="claude",
        )

    duration_s = time.monotonic() - t0
    clean_stdout = scrub_claude_stdout(stdout)
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / stdout_filename).write_text(clean_stdout, encoding="utf-8")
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
            stdout=clean_stdout,
            stderr=stderr,
            verdict=None,
            approved=False,
            inconsistent=False,
            is_error=True,
            error_message="Claude review timed out",
            reviewer="claude",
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
            stdout=clean_stdout,
            stderr=stderr,
            verdict=None,
            approved=False,
            inconsistent=False,
            is_error=True,
            error_message=f"Claude process exited with non-zero code {exit_code}",
            reviewer="claude",
        )

    try:
        envelope = json.loads(stdout)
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
            stdout=clean_stdout,
            stderr=stderr,
            verdict=None,
            approved=False,
            inconsistent=False,
            is_error=True,
            error_message=f"Could not parse Claude JSON envelope: {exc}",
            reviewer="claude",
        )

    if (
        not isinstance(envelope, dict)
        or bool(envelope.get("is_error"))
        or envelope.get("type") != "result"
    ):
        return ReviewResult(
            round_num=round_num,
            argv=argv,
            exit_code=exit_code,
            duration_s=duration_s,
            timed_out=False,
            verdict_path=verdict_filename,
            stdout_path=stdout_filename,
            stderr_path=stderr_filename,
            stdout=clean_stdout,
            stderr=stderr,
            verdict=None,
            approved=False,
            inconsistent=False,
            is_error=True,
            error_message="Claude review returned error or non-result envelope",
            reviewer="claude",
        )

    raw_denials = envelope.get("permission_denials", [])
    if not isinstance(raw_denials, list) or any(not isinstance(d, dict) for d in raw_denials):
        return ReviewResult(
            round_num=round_num,
            argv=argv,
            exit_code=exit_code,
            duration_s=duration_s,
            timed_out=False,
            verdict_path=verdict_filename,
            stdout_path=stdout_filename,
            stderr_path=stderr_filename,
            stdout=clean_stdout,
            stderr=stderr,
            verdict=None,
            approved=False,
            inconsistent=False,
            is_error=True,
            error_message="Malformed permission_denials in Claude review envelope",
            reviewer="claude",
        )
    denials = list(raw_denials)
    usage = normalize_claude_usage(envelope.get("usage"))

    parsed_verdict: Any = envelope.get("structured_output")
    if parsed_verdict is None and isinstance(envelope.get("result"), str):
        try:
            parsed_verdict = json.loads(envelope["result"])
        except json.JSONDecodeError:
            parsed_verdict = None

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
            stdout=clean_stdout,
            stderr=stderr,
            verdict=parsed_verdict if isinstance(parsed_verdict, dict) else None,
            approved=False,
            inconsistent=False,
            is_error=True,
            error_message=f"Verdict failed schema validation: {schema_err}",
            reviewer="claude",
            permission_denials=denials,
            usage=usage,
        )

    raw_approved = bool(parsed_verdict.get("approved"))
    raw_has_blocker = any(
        f.get("severity") == "blocker" for f in parsed_verdict.get("findings", [])
    )
    inconsistent = raw_approved and raw_has_blocker

    was_truncated = stdin_content.endswith(
        "\n[Notice: diff and file contents were truncated to 120 KB limit]\n"
    )
    if (inconsistent or denials or was_truncated) and parsed_verdict.get("approved") is True:
        parsed_verdict = dict(parsed_verdict)
        parsed_verdict["approved"] = False
        extra_findings = list(parsed_verdict.get("findings", []))
        if denials:
            extra_findings.append(
                {
                    "severity": "blocker",
                    "file": "",
                    "line": None,
                    "issue": (
                        f"Reviewer encountered {len(denials)} permission denial(s) during "
                        "inspection; approval rejected."
                    ),
                }
            )
        if was_truncated:
            extra_findings.append(
                {
                    "severity": "blocker",
                    "file": "",
                    "line": None,
                    "issue": (
                        "Review context exceeded the 120 KB cap and was truncated; "
                        "automatic approval rejected."
                    ),
                }
            )
        parsed_verdict["findings"] = extra_findings

    out_file.write_text(json.dumps(parsed_verdict, indent=2) + "\n", encoding="utf-8")

    has_blocker = any(f.get("severity") == "blocker" for f in parsed_verdict.get("findings", []))
    approved = False if inconsistent else (bool(parsed_verdict.get("approved")) and not has_blocker)

    return ReviewResult(
        round_num=round_num,
        argv=argv,
        exit_code=exit_code,
        duration_s=duration_s,
        timed_out=False,
        verdict_path=verdict_filename,
        stdout_path=stdout_filename,
        stderr_path=stderr_filename,
        stdout=clean_stdout,
        stderr=stderr,
        verdict=parsed_verdict,
        approved=approved,
        inconsistent=inconsistent,
        is_error=False,
        reviewer="claude",
        permission_denials=denials,
        usage=usage,
    )
