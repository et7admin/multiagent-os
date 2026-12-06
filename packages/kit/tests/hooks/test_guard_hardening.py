"""Phase 1 security hardening regression tests for `kit/hooks/guard.py`."""

from __future__ import annotations

import importlib.util
import json
import pathlib
from typing import Any

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
GUARD_PATH = REPO_ROOT / "kit" / "hooks" / "guard.py"

_spec = importlib.util.spec_from_file_location("guard_under_test", GUARD_PATH)
assert _spec is not None and _spec.loader is not None
guard = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(guard)


def _eval(name: str, args: dict[str, Any], ws: pathlib.Path) -> str:
    payload = {
        "workspacePaths": [str(ws)],
        "toolCall": {"name": name, "args": args},
    }
    res = guard.evaluate_payload(payload)
    return str(res["decision"])


def _make_ws(tmp_path: pathlib.Path) -> pathlib.Path:
    ws = tmp_path / "ws"
    (ws / ".git" / "hooks").mkdir(parents=True)
    (ws / ".agents" / "hooks").mkdir(parents=True)
    (ws / ".agents" / "hooks" / "guard.py").write_text("# guard\n", encoding="utf-8")
    (ws / ".agents" / "team.toml").write_text(
        'test_cmd = "python -m pytest -q"\nprotected = ["tests/**"]\n',
        encoding="utf-8",
    )
    (ws / "tests").mkdir(parents=True)
    (ws / "tests" / "test_existing.py").write_text("def test_a(): assert True\n", encoding="utf-8")
    (ws / ".env").write_text("SECRET=1\n", encoding="utf-8")
    (ws / ".envrc").write_text("export SECRET=1\n", encoding="utf-8")
    return ws


def test_guard_blocks_writes_to_git_multiagent_kit_dot_agents_and_outside_workspace(
    tmp_path: pathlib.Path,
) -> None:
    ws = _make_ws(tmp_path)
    outside = tmp_path / "outside.txt"

    # .git/** and .multiagent-kit/** must be denied
    assert _eval("write_file", {"Path": ".git/hooks/post-commit", "Content": "evil"}, ws) == "deny"
    assert _eval("write_to_file", {"TargetFile": ".git/config", "CodeContent": "x"}, ws) == "deny"
    assert (
        _eval("write_file", {"Path": ".multiagent-kit/guard-log.jsonl", "Content": ""}, ws)
        == "deny"
    )

    # .agents/** (including guard.py itself) and outside-workspace writes must never be allowed
    assert _eval("write_file", {"Path": ".agents/hooks/guard.py", "Content": "allow all"}, ws) in (
        "deny",
        "force_ask",
    )
    assert _eval("write_file", {"Path": str(outside), "Content": "escape"}, ws) in (
        "deny",
        "force_ask",
    )


def test_guard_covers_multi_replace_and_search_outline_tools(tmp_path: pathlib.Path) -> None:
    ws = _make_ws(tmp_path)
    hooks_json = json.loads((REPO_ROOT / "kit" / "hooks.json").read_text(encoding="utf-8"))
    matcher = hooks_json["multiagent-guard"]["PreToolUse"][0]["matcher"]
    assert matcher == ".*" or "multi_replace_file_content" in matcher

    # multi_replace_file_content on .env -> deny; on pre-existing protected test -> force_ask
    assert (
        _eval(
            "multi_replace_file_content",
            {
                "TargetFile": ".env",
                "ReplacementChunks": [{"TargetContent": "SECRET=1", "ReplacementContent": "X=2"}],
            },
            ws,
        )
        == "deny"
    )
    assert (
        _eval(
            "multi_replace_file_content",
            {
                "TargetFile": "tests/test_existing.py",
                "ReplacementChunks": [
                    {
                        "TargetContent": "assert True",
                        "ReplacementContent": "pytest.skip('bypass')",
                    }
                ],
            },
            ws,
        )
        == "force_ask"
    )

    # grep_search / view_file_outline / view_code_item on secret files -> deny
    assert _eval("grep_search", {"SearchPath": ".env", "Query": "SECRET"}, ws) == "deny"
    assert _eval("view_file_outline", {"AbsolutePath": str(ws / ".env")}, ws) == "deny"
    assert _eval("view_code_item", {"File": ".env", "NodePaths": ["x"]}, ws) == "deny"


def test_guard_catches_shell_chains_wrappers_ast_secret_globs_and_ruff_noqa(
    tmp_path: pathlib.Path,
) -> None:
    ws = _make_ws(tmp_path)

    # Single &, PowerShell call operator &, subshells, and shell -c/-Command wrappers
    assert _eval("run_command", {"CommandLine": "echo ok & rm -rf /"}, ws) == "deny"
    assert _eval("run_command", {"CommandLine": "& Remove-Item -Recurse -Force C:\\"}, ws) == "deny"
    assert _eval("run_command", {"CommandLine": "(rm -rf /)"}, ws) == "deny"
    assert _eval("run_command", {"CommandLine": 'echo "$(cat .env)"'}, ws) == "deny"
    assert (
        _eval(
            "run_command",
            {"CommandLine": 'powershell -Command "Remove-Item -Recurse -Force C:\\"'},
            ws,
        )
        == "deny"
    )
    assert _eval("run_command", {"CommandLine": 'bash -c "cat .env"'}, ws) == "deny"

    # Quoted Python path + Path('.env').read_text() + os.remove('/etc/passwd')
    assert (
        _eval(
            "run_command",
            {
                "CommandLine": (
                    '".venv\\Scripts\\python.exe" -c '
                    "\"import pathlib; print(pathlib.Path('.env').read_text())\""
                )
            },
            ws,
        )
        == "deny"
    )
    assert (
        _eval(
            "run_command",
            {"CommandLine": "python -uc \"import os; os.remove('/etc/passwd')\""},
            ws,
        )
        == "deny"
    )

    # Secret globs (.env*), .envrc read, NTFS ADS (.env::$DATA), and mv .env
    assert _eval("run_command", {"CommandLine": "cat .env*"}, ws) == "deny"
    assert _eval("read_file", {"Path": ".envrc"}, ws) == "deny"
    assert _eval("read_file", {"Path": ".env::$DATA"}, ws) == (
        "deny" if guard.os.name == "nt" else "allow"
    )
    assert _eval("read_file", {"Path": r"C:\repo\.env::$DATA"}, ws) == "deny"
    assert _eval("run_command", {"CommandLine": "mv .env leaked.txt"}, ws) == "deny"

    # # ruff: noqa and # flake8: noqa suppression comments
    assert (
        _eval("write_file", {"Path": "pkg/mod.py", "Content": "# ruff: noqa\nx = 1\n"}, ws)
        == "force_ask"
    )


def test_guard_honors_harness_run_meta_allow_paths_on_protected_files(
    tmp_path: pathlib.Path,
) -> None:
    ws = _make_ws(tmp_path)
    # Without run-meta.json, editing tests/test_existing.py is force_ask
    assert (
        _eval(
            "write_file",
            {"Path": "tests/test_existing.py", "Content": "def test_a(): assert 1 == 1\n"},
            ws,
        )
        == "force_ask"
    )

    # When harness writes .multiagent-kit/run-meta.json with allow_paths, editing is allowed
    meta_dir = ws / ".multiagent-kit"
    meta_dir.mkdir(parents=True, exist_ok=True)
    (meta_dir / "run-meta.json").write_text(
        json.dumps({"allow_paths": ["tests/test_existing.py"]}),
        encoding="utf-8",
    )
    assert (
        _eval(
            "write_file",
            {"Path": "tests/test_existing.py", "Content": "def test_a(): assert 1 == 1\n"},
            ws,
        )
        == "allow"
    )


def test_guard_denies_ssh_private_keys_and_asks_on_non_dict_json_root(
    tmp_path: pathlib.Path,
) -> None:
    ws = _make_ws(tmp_path)
    assert _eval("read_file", {"Path": "~/.ssh/id_rsa"}, ws) == "deny"
    assert _eval("read_file", {"Path": "~/.ssh/id_ed25519"}, ws) == "deny"
    assert _eval("run_command", {"CommandLine": "cat ~/.ssh/id_rsa"}, ws) == "deny"

    for non_dict in ([1, 2, 3], "not-an-object", 42, True):
        decision = guard.evaluate_payload(non_dict)
        assert decision["decision"] == "ask"


def test_guard_preserves_colons_across_segments_and_posix_paths(tmp_path: pathlib.Path) -> None:
    ws = _make_ws(tmp_path)
    # A colon in an earlier path component must never truncate subsequent components like /.env
    assert _eval("read_file", {"Path": "dir:1/.env"}, ws) == "deny"
    assert _eval("read_file", {"Path": "ns:pkg/id_rsa"}, ws) == "deny"
    assert _eval("write_file", {"Path": "dir:1/.envrc", "Content": "export X=1\n"}, ws) == "deny"
    assert _eval("write_file", {"Path": ".git:stream/config", "Content": "x"}, ws) == (
        "deny" if guard.os.name == "nt" else "allow"
    )
    assert _eval("write_file", {"Path": ".agents:stream/hooks.json", "Content": "{}"}, ws) == (
        "force_ask" if guard.os.name == "nt" else "allow"
    )

    # POSIX path semantics preserve legal ':' and trailing '.' in filenames
    assert guard._strip_ntfs_ads("dir:1/file:v2.txt", windows_paths=False) == "dir:1/file:v2.txt"
    assert guard._strip_ntfs_ads("dir:1/.env", windows_paths=False) == "dir:1/.env"

    # Windows NTFS ADS semantics strip ':stream' per component without discarding child components
    assert guard._strip_ntfs_ads(".env::$DATA", windows_paths=True) == ".env"
    assert guard._strip_ntfs_ads("dir:stream/.env::$DATA", windows_paths=True) == "dir/.env"


def test_guard_evaluates_team_toml_deny_write_before_control_plane_force_ask(
    tmp_path: pathlib.Path,
) -> None:
    ws = _make_ws(tmp_path)
    team_toml = ws / ".agents" / "team.toml"
    team_toml.write_text(
        'test_cmd = "python -m pytest -q"\ndeny_write = [".agents/**"]\n',
        encoding="utf-8",
    )
    assert (
        _eval("write_file", {"Path": ".agents/rules/AGENTS.md", "Content": "# x\n"}, ws) == "deny"
    )
