from __future__ import annotations

import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
from dataclasses import asdict, dataclass
from typing import Any

from multiagent_kit.agy import ToolResolutionError, resolve_agy
from multiagent_kit.claude import resolve_claude
from multiagent_kit.config import ConfigError, RunConfig
from multiagent_kit.constants import MIN_AGY_VERSION
from multiagent_kit.gate import split_test_cmd as split_command
from multiagent_kit.install import (
    D3_PERMISSIONS,
    MANIFEST_REL_PATH,
    PLUGIN_NAME,
    VALID_INSTALL_MODES,
    collect_kit_files,
    collect_plugin_kit_files,
    default_config_json_path,
    default_plugins_dir,
    default_settings_path,
    find_kit_dir,
    is_reparse_or_symlink,
    sha256_bytes,
)
from multiagent_kit.review import resolve_codex
from multiagent_kit.skills import validate_skill

MIN_PYTHON_VERSION: tuple[int, int] = (3, 11)
VALID_HOOK_EVENTS: frozenset[str] = frozenset({"PreToolUse", "PostToolUse"})
_UNRESTRICTED_REGEX_PROBES: tuple[str, ...] = (
    "__mak_unrestricted_cmd__ --flag",
    "git status && __mak_chained__",
    "python -m pytest && __mak_chained__",
    "rm -rf /",
)


@dataclass
class CheckResult:
    id: str
    status: str  # "PASS", "WARN", or "FAIL"
    detail: str
    fix: str = ""

    def to_dict(self) -> dict[str, str]:
        return asdict(self)


def _is_within_dir(path: pathlib.Path, root: pathlib.Path) -> bool:
    try:
        return path.resolve().is_relative_to(root.resolve())
    except OSError:
        return False


def _is_same_as_running_interpreter(path: pathlib.Path) -> bool:
    try:
        return path.resolve() == pathlib.Path(sys.executable).resolve()
    except OSError:
        return False


def _scrubbed_python_probe_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")}


def _resolve_executable_token(prog: str, base_dir: pathlib.Path) -> pathlib.Path | None:
    if "/" in prog or "\\" in prog or pathlib.Path(prog).is_absolute():
        cand = pathlib.Path(prog)
        if not cand.is_absolute():
            cand = (base_dir / cand).resolve()
        if cand.is_file():
            return cand
        if os.name == "nt" and not cand.suffix:
            for ext in (".exe", ".cmd", ".bat"):
                with_ext = cand.with_suffix(ext)
                if with_ext.is_file():
                    return with_ext
        return None
    found = shutil.which(prog)
    return pathlib.Path(found) if found else None


def _resolve_hook_python_strict(
    prog: str,
    repo_dir: pathlib.Path,
    *,
    allow_absolute_python: bool,
) -> tuple[pathlib.Path | None, str]:
    if "/" in prog or "\\" in prog or ":" in prog or pathlib.Path(prog).is_absolute():
        if not allow_absolute_python:
            return None, f"workspace hooks.json must not reference a path executable ('{prog}')"
        cand = pathlib.Path(prog)
        if not cand.is_absolute():
            return None, f"plugin hooks.json interpreter must be an absolute path ('{prog}')"
        if _is_within_dir(cand, repo_dir) and not _is_same_as_running_interpreter(cand):
            return None, f"refusing hook interpreter inside inspected repository ('{cand}')"
        if not cand.stem.lower().startswith("python"):
            return None, f"hook interpreter must be a Python executable, got '{cand.name}'"
        if not cand.is_file():
            return None, f"hook interpreter '{cand}' does not exist"
        return cand, ""

    if prog.lower() not in ("python", "python3", "python.exe", "python3.exe"):
        return None, f"untrusted hook interpreter token '{prog}' (expected 'python' or 'python3')"

    # Resolve against the exact PATH the hook runtime will use (no fall-through past repo entries)
    found = shutil.which(prog)
    if not found:
        return None, f"hook interpreter '{prog}' not found on PATH"
    resolved = pathlib.Path(found)
    if _is_within_dir(resolved, repo_dir) and not _is_same_as_running_interpreter(resolved):
        return (
            None,
            "refusing untrusted hook interpreter on PATH inside inspected "
            f"repository ('{resolved}')",
        )
    return resolved, ""


def _probe_trusted_python_version(
    resolved: pathlib.Path,
) -> tuple[bool, str, tuple[int, int]]:
    if _is_same_as_running_interpreter(resolved):
        ver_str = f"{sys.version_info[0]}.{sys.version_info[1]}.{sys.version_info[2]}"
        return True, ver_str, (sys.version_info[0], sys.version_info[1])

    ver_snippet = (
        "import sys; print(f'{sys.version_info[0]}.{sys.version_info[1]}.{sys.version_info[2]}')"
    )
    try:
        argv = [str(resolved)]
        if resolved.suffix.lower() not in (".bat", ".cmd"):
            argv.extend(["-I", "-S"])
        argv.extend(["-c", ver_snippet])
        proc = subprocess.run(
            argv,
            cwd=tempfile.gettempdir(),
            env=_scrubbed_python_probe_env(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            check=False,
        )
    except Exception as exc:
        return False, f"failed to execute hook interpreter '{resolved}': {exc}", (0, 0)

    out = proc.stdout.strip()
    err_out = proc.stderr.strip()
    if proc.returncode != 0:
        return (
            False,
            f"hook interpreter '{resolved}' exited {proc.returncode} ({err_out or out})",
            (0, 0),
        )

    m = re.match(r"^(\d+)\.(\d+)\.(\d+)", out)
    if not m:
        return False, f"could not parse Python version from '{resolved}': '{out}'", (0, 0)
    return True, m.group(0), (int(m.group(1)), int(m.group(2)))


def _is_working_executable(
    exe_path: pathlib.Path, *, repo_dir: pathlib.Path | None = None
) -> tuple[bool, str]:
    if (
        repo_dir is not None
        and _is_within_dir(exe_path, repo_dir)
        and not _is_same_as_running_interpreter(exe_path)
    ):
        return True, ""
    lower_str = str(exe_path).lower()
    if (
        os.name == "nt"
        and "windowsapps" in lower_str
        and exe_path.stem.lower().startswith("python")
    ):
        proc = subprocess.run(
            [str(exe_path), "-I", "-S", "-c", "import sys; sys.exit(0)"],
            cwd=tempfile.gettempdir(),
            env=_scrubbed_python_probe_env(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            check=False,
        )
        if proc.returncode != 0:
            return False, f"Windows Store alias exited {proc.returncode}"
    return True, ""


def validate_hooks_schema(hooks_path: pathlib.Path) -> tuple[bool, str, list[str]]:
    """Validate hooks.json against CAPABILITIES §4 schema; returns (ok, err, commands)."""
    if not hooks_path.is_file():
        return False, f"missing '{hooks_path}'", []
    try:
        data = json.loads(hooks_path.read_text(encoding="utf-8"))
    except Exception as exc:
        return False, f"invalid JSON in '{hooks_path}': {exc}", []

    if not isinstance(data, dict) or not data:
        return False, f"'{hooks_path}' must be a non-empty JSON object", []

    commands: list[str] = []
    saw_pre_tool_use = False
    for group_name, events in data.items():
        if not isinstance(group_name, str) or not group_name.strip():
            return False, "hook group name must be a non-empty string", []
        if not isinstance(events, dict) or not events:
            return False, f"hook group '{group_name}' must map event names to arrays", []
        for event_name, matchers in events.items():
            if event_name not in VALID_HOOK_EVENTS:
                return (
                    False,
                    f"unsupported hook event '{event_name}' in '{group_name}' "
                    f"(expected {sorted(VALID_HOOK_EVENTS)})",
                    [],
                )
            if event_name == "PreToolUse":
                saw_pre_tool_use = True
            if not isinstance(matchers, list) or not matchers:
                return False, f"'{group_name}.{event_name}' must be a non-empty array", []
            for entry in matchers:
                if not isinstance(entry, dict):
                    return (
                        False,
                        f"matcher entry in '{group_name}.{event_name}' must be an object",
                        [],
                    )
                matcher = entry.get("matcher")
                hooks_list = entry.get("hooks")
                if not isinstance(matcher, str) or not matcher.strip():
                    return False, f"missing string 'matcher' in '{group_name}.{event_name}'", []
                if not isinstance(hooks_list, list) or not hooks_list:
                    return (
                        False,
                        f"missing non-empty 'hooks' list in '{group_name}.{event_name}'",
                        [],
                    )
                for h in hooks_list:
                    if not isinstance(h, dict):
                        return False, "hook definition must be an object", []
                    if h.get("type") != "command":
                        return False, f"hook type must be 'command', got '{h.get('type')}'", []
                    cmd = h.get("command")
                    if not isinstance(cmd, str) or not cmd.strip():
                        return False, "hook 'command' must be a non-empty string", []
                    timeout = h.get("timeout")
                    if timeout is not None and (
                        isinstance(timeout, bool)
                        or not isinstance(timeout, (int, float))
                        or timeout <= 0
                    ):
                        return False, "hook 'timeout' must be a positive number", []
                    commands.append(cmd)
    if not saw_pre_tool_use:
        return False, f"'{hooks_path}' contains no PreToolUse hook entry", []
    return True, "", commands


def validate_skills_dir(skills_dir: pathlib.Path) -> tuple[bool, str, int]:
    if not skills_dir.is_dir():
        return False, f"skills directory missing: '{skills_dir}'", 0
    candidates = [
        p for p in sorted(skills_dir.iterdir()) if p.is_dir() and not p.name.startswith(".")
    ]
    if not candidates:
        return False, f"no skills found in '{skills_dir}'", 0

    for sdir in candidates:
        ok, errs, _skill = validate_skill(sdir)
        if not ok:
            return False, f"{sdir.name}: {'; '.join(errs)}", 0

    return True, "", len(candidates)


def _check_1_hook_python(repo_dir: pathlib.Path) -> CheckResult:
    fix_msg = (
        "Install Python 3.11+ ahead of WindowsApps on PATH or repair hooks.json via "
        f"'multiagent-kit install --target \"{repo_dir}\" --force'."
    )
    labeled_candidates: list[tuple[str, pathlib.Path, bool]] = [
        ("workspace", repo_dir / ".agents" / "hooks.json", False),
        ("global plugin", default_plugins_dir() / PLUGIN_NAME / "hooks.json", True),
    ]
    existing_sources = [
        (label, path, allow_abs) for label, path, allow_abs in labeled_candidates if path.is_file()
    ]

    targets_to_validate: list[tuple[str, pathlib.Path | None, bool]] = (
        [(label, path, allow_abs) for label, path, allow_abs in existing_sources]
        if existing_sources
        else [("default PATH", None, False)]
    )

    verified_summaries: list[str] = []
    for label, hooks_file, allow_abs in targets_to_validate:
        commands_to_check = ["python hooks/guard.py"]
        if hooks_file is not None:
            base_dir = hooks_file.parent
            ok, err, extracted_cmds = validate_hooks_schema(hooks_file)
            if not ok or not extracted_cmds:
                return CheckResult(
                    id="hook_python",
                    status="FAIL",
                    detail=f"invalid {label} hooks.json: {err or 'no hook commands defined'}",
                    fix=fix_msg,
                )
            commands_to_check = extracted_cmds
            resolved_script = base_dir / "hooks" / "guard.py"
            if not resolved_script.is_file():
                return CheckResult(
                    id="hook_python",
                    status="FAIL",
                    detail=f"{label} hook script '{resolved_script}' does not exist",
                    fix=fix_msg,
                )

        last_ver_str = ""
        last_resolved: pathlib.Path | None = None
        for cmd_str in commands_to_check:
            try:
                tokens = split_command(cmd_str)
            except ValueError as exc:
                return CheckResult(
                    id="hook_python",
                    status="FAIL",
                    detail=f"malformed {label} hook command '{cmd_str}': {exc}",
                    fix=fix_msg,
                )

            if len(tokens) != 2 or tokens[1].replace("\\", "/") != "hooks/guard.py":
                return CheckResult(
                    id="hook_python",
                    status="FAIL",
                    detail=(
                        f"untrusted or unexpected {label} hook command '{cmd_str}' "
                        "(expected '<python> hooks/guard.py')"
                    ),
                    fix=fix_msg,
                )

            prog = tokens[0]
            resolved, resolve_err = _resolve_hook_python_strict(
                prog,
                repo_dir,
                allow_absolute_python=allow_abs,
            )
            if resolved is None:
                return CheckResult(
                    id="hook_python",
                    status="FAIL",
                    detail=f"{label}: {resolve_err}",
                    fix=fix_msg,
                )

            probe_ok, ver_or_err, ver_tuple = _probe_trusted_python_version(resolved)
            if not probe_ok:
                return CheckResult(
                    id="hook_python",
                    status="FAIL",
                    detail=f"{label}: {ver_or_err}",
                    fix=fix_msg,
                )
            if ver_tuple < MIN_PYTHON_VERSION:
                return CheckResult(
                    id="hook_python",
                    status="FAIL",
                    detail=f"{label}: Python {ver_or_err} at '{resolved}' is older than 3.11",
                    fix=fix_msg,
                )
            last_ver_str = ver_or_err
            last_resolved = resolved
        verified_summaries.append(f"{label}: Python {last_ver_str} ({last_resolved})")

    return CheckResult(
        id="hook_python",
        status="PASS",
        detail="; ".join(verified_summaries),
    )


def _check_2_git(repo_dir: pathlib.Path) -> CheckResult:
    git_exe = shutil.which("git")
    fix_msg = "Install Git and ensure a trusted 'git' executable outside the repository is on PATH."
    if not git_exe:
        return CheckResult(
            id="git", status="FAIL", detail="git executable not found on PATH", fix=fix_msg
        )
    if _is_within_dir(pathlib.Path(git_exe), repo_dir):
        return CheckResult(
            id="git",
            status="FAIL",
            detail=f"refusing untrusted git executable inside inspected repository ('{git_exe}')",
            fix=fix_msg,
        )
    try:
        proc = subprocess.run(
            [git_exe, "--version"],
            cwd=tempfile.gettempdir(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            check=False,
        )
    except Exception as exc:
        return CheckResult(
            id="git", status="FAIL", detail=f"git --version failed: {exc}", fix=fix_msg
        )
    if proc.returncode != 0:
        return CheckResult(
            id="git",
            status="FAIL",
            detail=f"git --version exited {proc.returncode}",
            fix=fix_msg,
        )
    return CheckResult(id="git", status="PASS", detail=f"{proc.stdout.strip()} ({git_exe})")


def _check_3_agy(team_toml: dict[str, Any] | None, repo_dir: pathlib.Path) -> CheckResult:
    engine_is_claude = bool(
        team_toml is not None and str(team_toml.get("engine", "")).strip().lower() == "claude"
    )
    min_ver_str = ".".join(map(str, MIN_AGY_VERSION))
    fix_msg = f"Install Antigravity CLI (agy >= {min_ver_str}) and add 'agy' to PATH."
    try:
        resolved = resolve_agy(reject_within_dir=repo_dir)
    except ToolResolutionError as exc:
        status = "WARN" if engine_is_claude else "FAIL"
        suffix = ' (team.toml sets engine = "claude")' if engine_is_claude else ""
        return CheckResult(id="agy_version", status=status, detail=f"{exc}{suffix}", fix=fix_msg)
    return CheckResult(
        id="agy_version",
        status="PASS",
        detail=f"agy {resolved.version} ({resolved.display_path})",
    )


def _check_4_agy_auth() -> CheckResult:
    return CheckResult(
        id="agy_auth",
        status="WARN",
        detail="not checked (no quota-free check available)",
        fix=(
            "Verify Antigravity sign-in interactively in the Antigravity IDE if headless runs fail."
        ),
    )


def _load_team_toml_safe(repo_dir: pathlib.Path) -> tuple[dict[str, Any] | None, str | None]:
    path = repo_dir / ".agents" / "team.toml"
    if not path.is_file():
        return None, f"missing '{path}'"
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        return data, None
    except Exception as exc:
        return None, f"invalid TOML in '{path}': {exc}"


def _is_review_disabled(team_toml: dict[str, Any] | None) -> bool:
    if team_toml is None:
        return False
    raw = team_toml.get("review")
    if raw is False:
        return True
    return isinstance(raw, str) and raw.strip().lower() == "disabled"


def _check_5_codex(team_toml: dict[str, Any] | None, repo_dir: pathlib.Path) -> CheckResult:
    review_disabled = _is_review_disabled(team_toml)
    reviewer_is_claude = bool(
        team_toml is not None and str(team_toml.get("reviewer", "")).strip().lower() == "claude"
    )
    optional = review_disabled or reviewer_is_claude
    fix_msg = "Install Codex CLI and sign in with 'codex login'."
    try:
        resolved = resolve_codex(reject_within_dir=repo_dir)
    except ToolResolutionError as exc:
        status = "WARN" if optional else "FAIL"
        suffix = (
            ' (team.toml sets review = "disabled")'
            if review_disabled
            else (' (team.toml sets reviewer = "claude")' if reviewer_is_claude else "")
        )
        return CheckResult(id="codex", status=status, detail=f"{exc}{suffix}", fix=fix_msg)
    except Exception as exc:
        status = "WARN" if optional else "FAIL"
        return CheckResult(id="codex", status=status, detail=str(exc), fix=fix_msg)

    return CheckResult(
        id="codex",
        status="PASS",
        detail=f"codex {resolved.version} signed in ({resolved.display_path})",
    )


def _maybe_check_claude(
    team_toml: dict[str, Any] | None, repo_dir: pathlib.Path
) -> CheckResult | None:
    if team_toml is None:
        return None
    engine_cfg = str(team_toml.get("engine", "")).strip().lower()
    reviewer_cfg = str(team_toml.get("reviewer", "")).strip().lower()
    review_disabled = _is_review_disabled(team_toml)
    needs_claude = engine_cfg == "claude" or (
        not review_disabled and reviewer_cfg in ("claude", "both")
    )
    if not needs_claude:
        return None

    fix_msg = (
        "Install native Claude Code CLI (claude >= 2.0.0) and authenticate via 'claude auth login'."
    )
    try:
        resolved = resolve_claude(reject_within_dir=repo_dir)
    except ToolResolutionError as exc:
        return CheckResult(id="claude", status="FAIL", detail=str(exc), fix=fix_msg)
    except Exception as exc:
        return CheckResult(id="claude", status="FAIL", detail=str(exc), fix=fix_msg)

    return CheckResult(
        id="claude",
        status="PASS",
        detail=f"claude {resolved.version} signed in ({resolved.display_path})",
    )


def _check_6_kit_installed(repo_dir: pathlib.Path) -> CheckResult:
    manifest_path = repo_dir / MANIFEST_REL_PATH
    fix_msg = (
        f"Run 'multiagent-kit install --target \"{repo_dir}\" --force' "
        "to install or repair kit files."
    )
    if not manifest_path.is_file():
        return CheckResult(
            id="kit_installed",
            status="FAIL",
            detail=f"manifest missing at '{manifest_path}'",
            fix=fix_msg,
        )

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if not isinstance(manifest, dict):
            raise ValueError("manifest must be a JSON object")
    except Exception as exc:
        return CheckResult(
            id="kit_installed",
            status="FAIL",
            detail=f"manifest parse error: {exc}",
            fix=fix_msg,
        )

    mode = str(manifest.get("mode", "workspace"))
    if mode not in VALID_INSTALL_MODES:
        return CheckResult(
            id="kit_installed",
            status="FAIL",
            detail=f"unsupported manifest mode '{mode}'",
            fix=fix_msg,
        )

    try:
        kit_dir = find_kit_dir()
        expected_ws_rels = {ws_rel for _src, ws_rel, _plug in collect_kit_files(kit_dir)}
        expected_plug_rels = (
            {plug_rel for _src, plug_rel in collect_plugin_kit_files(kit_dir)}
            if mode == "plugin"
            else set()
        )
    except Exception as exc:
        return CheckResult(
            id="kit_installed",
            status="FAIL",
            detail=f"unable to enumerate packaged kit files: {exc}",
            fix=fix_msg,
        )

    if mode == "workspace":
        files_map = manifest.get("files")
        if not isinstance(files_map, dict) or not files_map:
            return CheckResult(
                id="kit_installed",
                status="FAIL",
                detail="manifest 'files' map is missing or empty",
                fix=fix_msg,
            )
        missing_expected = sorted(expected_ws_rels - set(files_map.keys()))
        if missing_expected:
            return CheckResult(
                id="kit_installed",
                status="FAIL",
                detail=f"manifest omits required kit file(s): {missing_expected}",
                fix=fix_msg,
            )
        extra_ws = sorted(set(files_map.keys()) - expected_ws_rels)
        if extra_ws:
            return CheckResult(
                id="kit_installed",
                status="FAIL",
                detail=f"manifest contains unexpected non-kit file(s): {extra_ws}",
                fix=fix_msg,
            )
        for rel_path, expected_sha in sorted(files_map.items()):
            rel_obj = pathlib.Path(rel_path)
            if (
                rel_obj.is_absolute()
                or ".." in rel_obj.parts
                or len(rel_obj.parts) < 2
                or rel_obj.parts[0] != ".agents"
            ):
                return CheckResult(
                    id="kit_installed",
                    status="FAIL",
                    detail=f"unsafe manifest path '{rel_path}'",
                    fix=fix_msg,
                )
            cur = repo_dir
            for part in rel_obj.parts:
                cur = cur / part
                if is_reparse_or_symlink(cur):
                    return CheckResult(
                        id="kit_installed",
                        status="FAIL",
                        detail=f"symlink or junction not permitted at '{rel_path}'",
                        fix=fix_msg,
                    )
            f = cur.resolve()
            if repo_dir not in f.parents or not f.is_file():
                return CheckResult(
                    id="kit_installed",
                    status="FAIL",
                    detail=f"missing installed file '{rel_path}'",
                    fix=fix_msg,
                )
            actual_sha = sha256_bytes(f.read_bytes())
            if actual_sha != expected_sha:
                return CheckResult(
                    id="kit_installed",
                    status="FAIL",
                    detail=f"SHA-256 mismatch for '{rel_path}'",
                    fix=fix_msg,
                )
        hooks_path = repo_dir / ".agents" / "hooks.json"
        skills_dir = repo_dir / ".agents" / "skills"
    else:
        plugin_name = str(manifest.get("plugin_name", PLUGIN_NAME))
        if plugin_name != PLUGIN_NAME:
            return CheckResult(
                id="kit_installed",
                status="FAIL",
                detail=f"unexpected plugin_name '{plugin_name}' in manifest",
                fix=fix_msg,
            )
        ws_files_in_plug = manifest.get("files")
        if not isinstance(ws_files_in_plug, dict) or ws_files_in_plug:
            return CheckResult(
                id="kit_installed",
                status="FAIL",
                detail="plugin manifest must have an empty workspace 'files' map",
                fix=fix_msg,
            )
        plugin_dir = (default_plugins_dir() / plugin_name).resolve()
        pfiles = manifest.get("plugin_files")
        if not plugin_dir.is_dir() or not isinstance(pfiles, dict) or not pfiles:
            return CheckResult(
                id="kit_installed",
                status="FAIL",
                detail=f"installed plugin directory missing or incomplete at '{plugin_dir}'",
                fix=fix_msg,
            )
        missing_plug = sorted(expected_plug_rels - set(pfiles.keys()))
        if missing_plug:
            return CheckResult(
                id="kit_installed",
                status="FAIL",
                detail=f"plugin manifest omits required plugin file(s): {missing_plug}",
                fix=fix_msg,
            )
        extra_plug = sorted(set(pfiles.keys()) - expected_plug_rels)
        if extra_plug:
            return CheckResult(
                id="kit_installed",
                status="FAIL",
                detail=f"plugin manifest contains unexpected file(s): {extra_plug}",
                fix=fix_msg,
            )
        for rel_path, expected_sha in sorted(pfiles.items()):
            rel_obj = pathlib.Path(rel_path)
            if rel_obj.is_absolute() or ".." in rel_obj.parts or not rel_obj.parts:
                return CheckResult(
                    id="kit_installed",
                    status="FAIL",
                    detail=f"unsafe plugin manifest path '{rel_path}'",
                    fix=fix_msg,
                )
            f = (plugin_dir / rel_obj).resolve()
            if (
                plugin_dir not in f.parents
                or not f.is_file()
                or sha256_bytes(f.read_bytes()) != expected_sha
            ):
                return CheckResult(
                    id="kit_installed",
                    status="FAIL",
                    detail=f"plugin file missing or hash mismatch: '{rel_path}'",
                    fix=fix_msg,
                )
        hooks_path = plugin_dir / "hooks.json"
        skills_dir = plugin_dir / "skills"

    hooks_ok, hooks_err, _ = validate_hooks_schema(hooks_path)
    if not hooks_ok:
        return CheckResult(
            id="kit_installed",
            status="FAIL",
            detail=f"hooks.json validation failed: {hooks_err}",
            fix=fix_msg,
        )

    skills_ok, skills_err, skills_count = validate_skills_dir(skills_dir)
    if not skills_ok:
        return CheckResult(
            id="kit_installed",
            status="FAIL",
            detail=f"skills validation failed: {skills_err}",
            fix=fix_msg,
        )

    return CheckResult(
        id="kit_installed",
        status="PASS",
        detail=f"manifest hashes match ({mode}), hooks.json valid, {skills_count} skills valid",
    )


def _check_7_team_toml(
    repo_dir: pathlib.Path, team_toml: dict[str, Any] | None, toml_err: str | None
) -> CheckResult:
    fix_msg = (
        f"Run 'multiagent-kit install --target \"{repo_dir}\"' or fix configuration in "
        ".agents/team.toml."
    )
    if team_toml is None:
        return CheckResult(
            id="team_toml",
            status="FAIL",
            detail=toml_err or "missing .agents/team.toml",
            fix=fix_msg,
        )
    try:
        cfg = RunConfig.load(repo=repo_dir, goal="doctor-validation")
    except ConfigError as exc:
        return CheckResult(
            id="team_toml",
            status="FAIL",
            detail=str(exc),
            fix=fix_msg,
        )

    test_cmd = cfg.test_cmd
    if not isinstance(test_cmd, str) or not test_cmd.strip():
        return CheckResult(
            id="team_toml",
            status="FAIL",
            detail=".agents/team.toml is missing a non-empty string 'test_cmd'",
            fix=fix_msg,
        )
    try:
        tokens = split_command(test_cmd)
    except ValueError as exc:
        return CheckResult(
            id="team_toml",
            status="FAIL",
            detail=f"malformed 'test_cmd' in .agents/team.toml: {exc}",
            fix=fix_msg,
        )
    if not tokens:
        return CheckResult(
            id="team_toml",
            status="FAIL",
            detail="test_cmd in .agents/team.toml is empty",
            fix=fix_msg,
        )
    prog = tokens[0]
    resolved = _resolve_executable_token(prog, repo_dir)
    if resolved is None:
        return CheckResult(
            id="team_toml",
            status="FAIL",
            detail=f"test_cmd program '{prog}' not found on PATH",
            fix=f"Add '{prog}' to PATH or update 'test_cmd' in .agents/team.toml.",
        )
    ok_exe, exe_err = _is_working_executable(resolved, repo_dir=repo_dir)
    if not ok_exe:
        return CheckResult(
            id="team_toml",
            status="FAIL",
            detail=f"test_cmd program '{resolved}' is not usable ({exe_err})",
            fix="Put Python 3.11+ ahead of WindowsApps on PATH or update 'test_cmd'.",
        )
    return CheckResult(
        id="team_toml",
        status="PASS",
        detail=f"test_cmd='{test_cmd}' ({resolved})",
    )


def _check_8_permission_profile(settings_path: pathlib.Path) -> CheckResult:
    fix_msg = (
        f"Add the D3 permission rules from docs/PERMISSIONS.md to '{settings_path}' "
        "(or run 'multiagent-kit install --target <repo> --apply-permissions')."
    )
    if not settings_path.is_file():
        return CheckResult(
            id="permission_profile",
            status="WARN",
            detail=f"settings file not found at '{settings_path}'",
            fix=fix_msg,
        )
    try:
        data = json.loads(settings_path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("top-level JSON must be an object")
    except Exception as exc:
        return CheckResult(
            id="permission_profile",
            status="FAIL",
            detail=f"invalid JSON in '{settings_path}': {exc}",
            fix=f"Repair invalid JSON syntax in '{settings_path}'.",
        )

    perms = data.get("permissions")
    if not isinstance(perms, dict):
        return CheckResult(
            id="permission_profile",
            status="WARN",
            detail=f"no 'permissions' block in '{settings_path}'",
            fix=fix_msg,
        )
    allow_list = perms.get("allow", [])
    deny_list = perms.get("deny", [])
    if not isinstance(allow_list, list) or not isinstance(deny_list, list):
        return CheckResult(
            id="permission_profile",
            status="WARN",
            detail=f"incomplete permissions.allow/deny lists in '{settings_path}'",
            fix=fix_msg,
        )

    missing_allow = [r for r in D3_PERMISSIONS["allow"] if r not in allow_list]
    missing_deny = [r for r in D3_PERMISSIONS["deny"] if r not in deny_list]
    if missing_allow or missing_deny:
        return CheckResult(
            id="permission_profile",
            status="WARN",
            detail=(
                f"D3 profile incomplete in '{settings_path}' "
                f"(missing {len(missing_allow)} allow, {len(missing_deny)} deny rules)"
            ),
            fix=fix_msg,
        )

    return CheckResult(
        id="permission_profile",
        status="PASS",
        detail=f"all D3 allow/deny rules present in '{settings_path}'",
    )


def _check_allow_rule_string(loc: str, raw_rule: str) -> str | None:
    v_strip = raw_rule.strip()
    v_low = v_strip.lower()
    if v_low in ("command(*)", "command(regex:.*)", "command(regex:.+)"):
        return f"unrestricted allow rule {loc}='{raw_rule}'"
    if ".allow" in loc.lower() and v_low.startswith("command(regex:") and v_strip.endswith(")"):
        inner = v_strip[len("command(regex:") : -1]
        if not (inner.startswith("^") and inner.endswith("$")):
            return f"unanchored regex allow rule {loc}='{raw_rule}'"
        try:
            compiled = re.compile(inner)
        except re.error as exc:
            return f"invalid regex allow rule {loc}='{raw_rule}' ({exc})"
        for probe in _UNRESTRICTED_REGEX_PROBES:
            if compiled.search(probe):
                return f"overbroad or unrestricted regex allow rule {loc}='{raw_rule}'"
    return None


def _find_prohibited_auto_approval(obj: Any, path_prefix: str = "") -> list[str]:
    issues: list[str] = []
    if isinstance(obj, dict):
        for raw_k, val in obj.items():
            k = str(raw_k)
            k_norm = re.sub(r"[-_\s]", "", k).lower()
            loc = f"{path_prefix}.{k}" if path_prefix else k
            if (
                k_norm
                in (
                    "dangerouslyskippermissions",
                    "skippermissions",
                    "autoapprove",
                    "alwaysproceed",
                    "turbo",
                )
                and val is True
            ):
                issues.append(f"{loc}=true")
            if isinstance(val, str):
                v_low = val.strip().lower()
                if "dangerously-skip-permissions" in v_low:
                    issues.append(f"{loc}='{val}'")
                elif v_low in (
                    "always-proceed",
                    "always_proceed",
                    "always proceed",
                    "alwaysproceed",
                ):
                    issues.append(f"{loc}='{val}'")
                elif v_low == "turbo" and any(
                    tok in k_norm
                    for tok in ("preset", "security", "mode", "policy", "execution", "auto")
                ):
                    issues.append(f"{loc}='{val}'")
                else:
                    rule_hit = _check_allow_rule_string(loc, val)
                    if rule_hit:
                        issues.append(rule_hit)
            else:
                issues.extend(_find_prohibited_auto_approval(val, loc))
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            loc = f"{path_prefix}[{idx}]"
            if isinstance(item, str):
                v_low = item.strip().lower()
                if "dangerously-skip-permissions" in v_low:
                    issues.append(f"{loc}='{item}'")
                elif v_low in (
                    "always-proceed",
                    "always_proceed",
                    "always proceed",
                    "alwaysproceed",
                ):
                    issues.append(f"{loc}='{item}'")
                else:
                    rule_hit = _check_allow_rule_string(loc, item)
                    if rule_hit:
                        issues.append(rule_hit)
            else:
                issues.extend(_find_prohibited_auto_approval(item, loc))
    return issues


def _check_9_no_auto_approve(
    settings_path: pathlib.Path, config_json_path: pathlib.Path
) -> CheckResult:
    fix_msg = (
        "Remove dangerously-skip-permissions, Turbo, always-proceed, and unanchored or "
        "unrestricted regex allow rules; ensure settings.json and config.json contain valid JSON."
    )
    found: list[str] = []
    parse_errors: list[str] = []
    for label, p in (("settings.json", settings_path), ("config.json", config_json_path)):
        if not p.is_file():
            continue
        try:
            raw = p.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            parse_errors.append(f"{label} unreadable at '{p}' ({exc})")
            continue
        if not raw.strip():
            parse_errors.append(f"{label} is empty")
            continue
        try:
            parsed = json.loads(raw)
            if not isinstance(parsed, dict):
                parse_errors.append(f"{label} root is not a JSON object")
                continue
        except Exception as exc:
            parse_errors.append(f"{label} invalid JSON ({exc})")
            continue
        for hit in _find_prohibited_auto_approval(parsed, label):
            found.append(hit)

    if parse_errors:
        return CheckResult(
            id="no_auto_approve",
            status="FAIL",
            detail=f"cannot verify auto-approval policy: {'; '.join(parse_errors)}",
            fix=fix_msg,
        )
    if found:
        return CheckResult(
            id="no_auto_approve",
            status="FAIL",
            detail=f"prohibited auto-approval setting(s) detected: {', '.join(found)}",
            fix=fix_msg,
        )
    return CheckResult(
        id="no_auto_approve",
        status="PASS",
        detail="no auto-approval, Turbo preset, or always-proceed policy detected",
    )


def _check_10_config_json(config_json_path: pathlib.Path) -> CheckResult:
    fix_msg = f"Create or restore a valid JSON object (e.g. '{{}}') in '{config_json_path}'."
    if not config_json_path.is_file():
        return CheckResult(
            id="config_json",
            status="FAIL",
            detail=f"missing '{config_json_path}'",
            fix=fix_msg,
        )
    try:
        raw = config_json_path.read_bytes()
    except OSError as exc:
        return CheckResult(
            id="config_json",
            status="FAIL",
            detail=f"cannot read '{config_json_path}': {exc}",
            fix=fix_msg,
        )
    if not raw.strip():
        return CheckResult(
            id="config_json",
            status="FAIL",
            detail=f"'{config_json_path}' is empty (0 bytes)",
            fix=fix_msg,
        )
    try:
        parsed = json.loads(raw.decode("utf-8"))
        if not isinstance(parsed, dict):
            raise ValueError("top-level value is not a JSON object")
    except Exception as exc:
        return CheckResult(
            id="config_json",
            status="FAIL",
            detail=f"'{config_json_path}' failed to parse as JSON object: {exc}",
            fix=fix_msg,
        )
    return CheckResult(
        id="config_json",
        status="PASS",
        detail=f"'{config_json_path}' parses ({len(raw)} bytes)",
    )


def run_doctor(repo: pathlib.Path, *, json_mode: bool = False) -> int:
    repo_dir = repo.resolve()
    settings_path = default_settings_path()
    config_json_path = default_config_json_path()
    team_toml, toml_err = _load_team_toml_safe(repo_dir)

    checks: list[CheckResult] = [
        _check_1_hook_python(repo_dir),
        _check_2_git(repo_dir),
        _check_3_agy(team_toml, repo_dir),
        _check_4_agy_auth(),
        _check_5_codex(team_toml, repo_dir),
    ]
    claude_check = _maybe_check_claude(team_toml, repo_dir)
    if claude_check is not None:
        checks.append(claude_check)
    checks.extend(
        [
            _check_6_kit_installed(repo_dir),
            _check_7_team_toml(repo_dir, team_toml, toml_err),
            _check_8_permission_profile(settings_path),
            _check_9_no_auto_approve(settings_path, config_json_path),
            _check_10_config_json(config_json_path),
        ]
    )

    has_fail = any(c.status == "FAIL" for c in checks)
    if json_mode:
        payload = {
            "ok": not has_fail,
            "repo": str(repo_dir),
            "checks": [c.to_dict() for c in checks],
        }
        print(json.dumps(payload))
    else:
        for c in checks:
            if c.status == "PASS":
                print(f"PASS  {c.id}: {c.detail}")
            else:
                print(f"{c.status}  {c.id}: {c.detail} | Fix: {c.fix}")

    return 1 if has_fail else 0
