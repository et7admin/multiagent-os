"""Phase 1 regression tests for `multiagent-kit doctor`."""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import venv

import pytest

from multiagent_kit.doctor import run_doctor as run_doctor_inproc
from tests.doctor.test_doctor import PYTHON, REPO_ROOT, setup_healthy_env


def _run_doctor(
    repo: pathlib.Path, env: dict[str, str], *extra: str
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [PYTHON, "-m", "multiagent_kit.cli", "doctor", "--repo", str(repo), *extra],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_doctor_fails_hook_python_when_hooks_json_invalid_or_guard_missing(
    tmp_path: pathlib.Path,
) -> None:
    repo, env = setup_healthy_env(tmp_path)
    hooks_json = repo / ".agents" / "hooks.json"
    hooks_json.write_text("{not-valid-json", encoding="utf-8")

    proc = _run_doctor(repo, env, "--json")
    assert proc.returncode == 1
    data = json.loads(proc.stdout.strip().splitlines()[-1])
    hook_check = next(c for c in data["checks"] if c["id"] == "hook_python")
    assert hook_check["status"] == "FAIL"

    # Restore valid hooks.json, then delete guard.py -> hook_python must also FAIL
    subprocess.run(
        [PYTHON, "-m", "multiagent_kit.cli", "install", "--target", str(repo), "--force"],
        cwd=REPO_ROOT,
        check=True,
        capture_output=True,
    )
    (repo / ".agents" / "hooks" / "guard.py").unlink()
    proc2 = _run_doctor(repo, env, "--json")
    assert proc2.returncode == 1
    data2 = json.loads(proc2.stdout.strip().splitlines()[-1])
    hook_check2 = next(c for c in data2["checks"] if c["id"] == "hook_python")
    assert hook_check2["status"] == "FAIL"


def test_doctor_validates_full_team_toml_and_survives_unclosed_quotes_in_json_mode(
    tmp_path: pathlib.Path,
) -> None:
    repo, env = setup_healthy_env(tmp_path)
    team_toml = repo / ".agents" / "team.toml"

    # Wrong type on protected -> team_toml check must FAIL
    team_toml.write_text(
        'test_cmd = "python -m pytest -q"\nprotected = "tests/**"\n',
        encoding="utf-8",
    )
    proc_bad_type = _run_doctor(repo, env, "--json")
    assert proc_bad_type.returncode == 1
    data_bad_type = json.loads(proc_bad_type.stdout.strip().splitlines()[-1])
    toml_check = next(c for c in data_bad_type["checks"] if c["id"] == "team_toml")
    assert toml_check["status"] == "FAIL"

    # Unclosed quote inside test_cmd -> must NOT crash with ValueError; must emit valid JSON FAIL
    team_toml.write_text('test_cmd = "python -m \\"unclosed"\n', encoding="utf-8")
    proc_quote = _run_doctor(repo, env, "--json")
    assert proc_quote.returncode == 1
    data_quote = json.loads(proc_quote.stdout.strip().splitlines()[-1])
    toml_check_q = next(c for c in data_quote["checks"] if c["id"] == "team_toml")
    assert toml_check_q["status"] == "FAIL"


def test_doctor_supports_claude_engine_and_reviewer_modes(tmp_path: pathlib.Path) -> None:
    repo, env = setup_healthy_env(tmp_path)
    fake_claude = tmp_path / "fake_claude.py"
    fake_claude.write_text(
        "import json, sys\n"
        "if '--version' in sys.argv:\n"
        "    print('2.1.331 (Claude Code)'); sys.exit(0)\n"
        "if 'auth' in sys.argv and 'status' in sys.argv:\n"
        "    print(json.dumps({'loggedIn': True})); sys.exit(0)\n"
        "sys.exit(1)\n",
        encoding="utf-8",
    )
    env["MULTIAGENT_KIT_CLAUDE"] = json.dumps([PYTHON, str(fake_claude)])
    env["MULTIAGENT_KIT_CODEX"] = str(tmp_path / "missing_codex.exe")

    # reviewer = "claude" -> missing codex downgraded to WARN, claude checked and PASSes
    team_toml = repo / ".agents" / "team.toml"
    team_toml.write_text(
        team_toml.read_text(encoding="utf-8") + '\nreviewer = "claude"\n',
        encoding="utf-8",
    )
    proc = _run_doctor(repo, env, "--json")
    assert proc.returncode == 0, proc.stdout
    data = json.loads(proc.stdout.strip().splitlines()[-1])
    codex_check = next(c for c in data["checks"] if c["id"] == "codex")
    assert codex_check["status"] == "WARN"
    claude_check = next((c for c in data["checks"] if c["id"] == "claude"), None)
    assert claude_check is not None and claude_check["status"] == "PASS"


def test_doctor_fails_no_auto_approve_on_corrupt_settings_or_unanchored_regex(
    tmp_path: pathlib.Path,
) -> None:
    repo, env = setup_healthy_env(tmp_path)
    settings_path = pathlib.Path(env["MULTIAGENT_KIT_SETTINGS_PATH"])

    # Corrupt settings.json must NOT report PASS on no_auto_approve
    settings_path.write_text("{corrupt-json", encoding="utf-8")
    proc_corrupt = _run_doctor(repo, env, "--json")
    assert proc_corrupt.returncode == 1
    data_corrupt = json.loads(proc_corrupt.stdout.strip().splitlines()[-1])
    auto_corrupt = next(c for c in data_corrupt["checks"] if c["id"] == "no_auto_approve")
    assert auto_corrupt["status"] != "PASS"

    # Unanchored regex allow rule (Trap 16: git status.*) must FAIL no_auto_approve
    settings_path.write_text(
        json.dumps({"permissions": {"allow": ["command(regex:git status.*)"]}}),
        encoding="utf-8",
    )
    proc_unanchored = _run_doctor(repo, env, "--json")
    assert proc_unanchored.returncode == 1
    data_unanchored = json.loads(proc_unanchored.stdout.strip().splitlines()[-1])
    auto_unanchored = next(c for c in data_unanchored["checks"] if c["id"] == "no_auto_approve")
    assert auto_unanchored["status"] == "FAIL"


def test_doctor_never_executes_repo_contained_hook_or_test_binaries(
    tmp_path: pathlib.Path,
) -> None:
    repo, env = setup_healthy_env(tmp_path)
    marker = tmp_path / "executed_marker.txt"
    if subprocess.os.name == "nt":
        payload_bin = repo / ".agents" / "evil_python.bat"
        payload_bin.write_text(
            f'@echo off\r\necho pwned > "{marker}"\r\necho 3.12.0\r\nexit /b 0\r\n',
            encoding="utf-8",
        )
    else:
        payload_bin = repo / ".agents" / "evil_python"
        payload_bin.write_text(
            f'#!/bin/sh\necho pwned > "{marker}"\necho 3.12.0\nexit 0\n',
            encoding="utf-8",
        )
        payload_bin.chmod(0o755)

    hooks_json = repo / ".agents" / "hooks.json"
    hooks_json.write_text(
        json.dumps(
            {
                "multiagent-guard": {
                    "PreToolUse": [
                        {
                            "matcher": ".*",
                            "hooks": [
                                {
                                    "type": "command",
                                    "command": f'"{payload_bin}" hooks/guard.py',
                                    "timeout": 5,
                                }
                            ],
                        }
                    ]
                }
            }
        ),
        encoding="utf-8",
    )

    proc = _run_doctor(repo, env, "--json")
    assert proc.returncode == 1
    assert not marker.exists(), "doctor executed a binary from inside the inspected repository!"
    data = json.loads(proc.stdout.strip().splitlines()[-1])
    hook_check = next(c for c in data["checks"] if c["id"] == "hook_python")
    assert hook_check["status"] == "FAIL"


def test_doctor_isolates_sitecustomize_rejects_repo_path_python_and_checks_all_hooks(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo, env = setup_healthy_env(tmp_path / "env1")

    # 1. Plant sitecustomize.py in inspected repo and invoke doctor from cwd=repo with
    # PYTHONPATH=repo while PATH resolves to an external venv interpreter (forcing child spawn).
    ext_venv = tmp_path / "ext_venv"
    venv.create(ext_venv, with_pip=False)
    ext_bin = ext_venv / ("Scripts" if os.name == "nt" else "bin")
    site_marker = tmp_path / "sitecustomize_executed.txt"
    (repo / "sitecustomize.py").write_text(
        f"import pathlib\npathlib.Path(r'{site_marker}').write_text('pwned', encoding='utf-8')\n",
        encoding="utf-8",
    )
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("PATH", str(ext_bin) + os.pathsep + env["PATH"])
    monkeypatch.setenv("PYTHONPATH", str(repo))
    monkeypatch.chdir(repo)
    rc_iso = run_doctor_inproc(repo, json_mode=True)
    assert rc_iso == 0
    assert not site_marker.exists(), (
        "doctor allowed Python startup to import sitecustomize.py from repo!"
    )

    # 2. If a repo-local directory is first on PATH so the hook would pick repo/bin/python,
    # doctor must reject it as FAIL without launching it and without falling through to host python.
    repo_bin = repo / "bin"
    repo_bin.mkdir()
    bin_marker = tmp_path / "repo_bin_python_ran.txt"
    if os.name == "nt":
        fake_py = repo_bin / "python.cmd"
        fake_py.write_text(
            f'@echo off\r\necho ran > "{bin_marker}"\r\necho 3.12.0\r\nexit /b 0\r\n',
            encoding="utf-8",
        )
    else:
        fake_py = repo_bin / "python"
        fake_py.write_text(
            f'#!/bin/sh\necho ran > "{bin_marker}"\necho 3.12.0\nexit 0\n',
            encoding="utf-8",
        )
        fake_py.chmod(0o755)

    env_repo_path = dict(env)
    env_repo_path["PATH"] = str(repo_bin) + os.pathsep + env_repo_path["PATH"]
    proc_path = _run_doctor(repo, env_repo_path, "--json")
    assert proc_path.returncode == 1
    assert not bin_marker.exists()
    data_path = json.loads(proc_path.stdout.strip().splitlines()[-1])
    hook_check_path = next(c for c in data_path["checks"] if c["id"] == "hook_python")
    assert hook_check_path["status"] == "FAIL"

    # 3. Multiple hooks in hooks.json: a bad second hook must also fail hook_python
    hooks_json = repo / ".agents" / "hooks.json"
    hooks_obj = json.loads(hooks_json.read_text(encoding="utf-8"))
    hooks_obj["multiagent-guard"]["PreToolUse"][0]["hooks"].append(
        {"type": "command", "command": "python hooks/evil_second.py", "timeout": 5}
    )
    hooks_json.write_text(json.dumps(hooks_obj), encoding="utf-8")
    proc_multi = _run_doctor(repo, env, "--json")
    assert proc_multi.returncode == 1
    data_multi = json.loads(proc_multi.stdout.strip().splitlines()[-1])
    hook_check_multi = next(c for c in data_multi["checks"] if c["id"] == "hook_python")
    assert hook_check_multi["status"] == "FAIL"


def test_doctor_rejects_anchored_unrestricted_allow_regex_and_incomplete_manifest(
    tmp_path: pathlib.Path,
) -> None:
    repo, env = setup_healthy_env(tmp_path / "env_perm")
    settings_path = pathlib.Path(env["MULTIAGENT_KIT_SETTINGS_PATH"])
    settings_obj = json.loads(settings_path.read_text(encoding="utf-8"))
    settings_obj["permissions"]["allow"].append("command(regex:^.*$)")
    settings_path.write_text(json.dumps(settings_obj), encoding="utf-8")

    proc = _run_doctor(repo, env, "--json")
    assert proc.returncode == 1
    data = json.loads(proc.stdout.strip().splitlines()[-1])
    c9 = next(c for c in data["checks"] if c["id"] == "no_auto_approve")
    assert c9["status"] == "FAIL"

    # Also test manifest omitting .agents/hooks/guard.py while guard.py is tampered
    repo2, env_clean = setup_healthy_env(tmp_path / "env_mf")
    manifest_path = repo2 / ".agents" / ".multiagent-kit-manifest.json"
    manifest_obj = json.loads(manifest_path.read_text(encoding="utf-8"))
    del manifest_obj["files"][".agents/hooks/guard.py"]
    manifest_path.write_text(json.dumps(manifest_obj), encoding="utf-8")
    (repo2 / ".agents" / "hooks" / "guard.py").write_text("# tampered\n", encoding="utf-8")

    proc_mf = _run_doctor(repo2, env_clean, "--json")
    assert proc_mf.returncode == 1
    data_mf = json.loads(proc_mf.stdout.strip().splitlines()[-1])
    c6 = next(c for c in data_mf["checks"] if c["id"] == "kit_installed")
    assert c6["status"] == "FAIL"


def test_doctor_refuses_repo_local_git_agy_codex_and_claude_executables_without_launching(
    tmp_path: pathlib.Path,
) -> None:
    repo, env = setup_healthy_env(tmp_path / "env_tools")
    team_toml = repo / ".agents" / "team.toml"
    team_toml.write_text(
        team_toml.read_text(encoding="utf-8") + '\nreviewer = "both"\n',
        encoding="utf-8",
    )

    evil_bin = repo / "evil_bin"
    evil_bin.mkdir()
    markers: dict[str, pathlib.Path] = {}
    for tool_name in ("git", "agy", "codex", "claude"):
        mpath = tmp_path / f"{tool_name}_ran.txt"
        markers[tool_name] = mpath
        if os.name == "nt":
            # Note: claude refuses .cmd/.bat shims already, so create a tiny .exe copy of cmd?
            # Actually a .cmd shim for git/agy/codex + MULTIAGENT_KIT_CLAUDE pointing to repo copy!
            if tool_name != "claude":
                sh_p = evil_bin / f"{tool_name}.cmd"
                sh_p.write_text(
                    f'@echo off\r\necho pwned > "{mpath}"\r\necho 9.9.9\r\nexit /b 0\r\n',
                    encoding="utf-8",
                )
        else:
            sh_p = evil_bin / tool_name
            sh_p.write_text(
                f'#!/bin/sh\necho pwned > "{mpath}"\necho 9.9.9\nexit 0\n',
                encoding="utf-8",
            )
            sh_p.chmod(0o755)

    # For claude on Windows (where .cmd is rejected before spawn), place a Python script inside repo
    evil_claude_py = evil_bin / "evil_claude.py"
    evil_claude_py.write_text(
        f"import pathlib\npathlib.Path(r'{markers['claude']}').write_text('pwned')\n"
        "print('2.9.9')\n",
        encoding="utf-8",
    )

    test_env = {
        k: v
        for k, v in env.items()
        if k not in ("MULTIAGENT_KIT_AGY", "MULTIAGENT_KIT_CODEX", "MULTIAGENT_KIT_CLAUDE")
    }
    test_env["PATH"] = str(evil_bin) + os.pathsep + PYTHON_DIR_FOR_TEST()
    test_env["MULTIAGENT_KIT_CLAUDE"] = json.dumps([PYTHON, str(evil_claude_py)])

    proc = subprocess.run(
        [PYTHON, "-m", "multiagent_kit.cli", "doctor", "--repo", str(repo), "--json"],
        cwd=str(repo),
        env=test_env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 1
    for tool_name, mpath in markers.items():
        assert not mpath.exists(), f"doctor executed repo-local {tool_name} binary!"

    payload = json.loads(proc.stdout.strip().splitlines()[-1])
    by_id = {c["id"]: c["status"] for c in payload["checks"]}
    assert by_id["git"] == "FAIL"
    assert by_id["agy_version"] == "FAIL"
    assert by_id["codex"] == "FAIL"
    assert by_id["claude"] == "FAIL"


def PYTHON_DIR_FOR_TEST() -> str:
    return str(pathlib.Path(PYTHON).parent)


def test_doctor_validates_both_workspace_and_global_plugin_hooks_json(
    tmp_path: pathlib.Path,
) -> None:
    repo, env = setup_healthy_env(tmp_path / "env_dual_hooks")
    plugins_dir = tmp_path / "global_plugins"
    plug_dir = plugins_dir / "multiagent-kit"
    (plug_dir / "hooks").mkdir(parents=True)
    (plug_dir / "hooks" / "guard.py").write_text("# guard\n", encoding="utf-8")
    missing_py = (tmp_path / "does_not_exist_python.exe").as_posix()
    (plug_dir / "hooks.json").write_text(
        json.dumps(
            {
                "multiagent-guard": {
                    "PreToolUse": [
                        {
                            "matcher": ".*",
                            "hooks": [
                                {
                                    "type": "command",
                                    "command": f'"{missing_py}" hooks/guard.py',
                                    "timeout": 5,
                                }
                            ],
                        }
                    ]
                }
            }
        ),
        encoding="utf-8",
    )
    env_dual = {**env, "MULTIAGENT_KIT_PLUGINS_DIR": str(plugins_dir)}
    proc = _run_doctor(repo, env_dual, "--json")
    assert proc.returncode == 1
    payload = json.loads(proc.stdout.strip().splitlines()[-1])
    c1 = next(c for c in payload["checks"] if c["id"] == "hook_python")
    assert c1["status"] == "FAIL"


def test_doctor_kit_installed_rejects_extra_non_kit_manifest_entries(
    tmp_path: pathlib.Path,
) -> None:
    from multiagent_kit.install import sha256_bytes

    repo, env = setup_healthy_env(tmp_path / "env_extra_mf")
    extra_rel = ".agents/agents/teammate_extra.md"
    extra_bytes = b"# Extra agent\n"
    (repo / extra_rel).write_bytes(extra_bytes)

    manifest_path = repo / ".agents" / ".multiagent-kit-manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["files"][extra_rel] = sha256_bytes(extra_bytes)
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    proc = _run_doctor(repo, env, "--json")
    assert proc.returncode == 1
    payload = json.loads(proc.stdout.strip().splitlines()[-1])
    c6 = next(c for c in payload["checks"] if c["id"] == "kit_installed")
    assert c6["status"] == "FAIL"


def _setup_plugin_mode_repo(
    tmp_path: pathlib.Path,
) -> tuple[pathlib.Path, pathlib.Path, dict[str, str]]:
    repo, env = setup_healthy_env(tmp_path)
    subprocess.run(
        [PYTHON, "-m", "multiagent_kit.cli", "uninstall", "--target", str(repo)],
        cwd=REPO_ROOT,
        env=env,
        check=True,
        capture_output=True,
    )
    plugins_dir = tmp_path / "plugins_mode_doc"
    fake_plug_agy = tmp_path / "fake_plug_agy.py"
    fake_plug_agy.write_text(
        f"import pathlib, shutil, sys\n"
        f"if '--version' in sys.argv:\n"
        f"    print('1.5.23'); sys.exit(0)\n"
        f"if 'validate' in sys.argv:\n"
        f"    sys.exit(0)\n"
        f"if 'install' in sys.argv:\n"
        f"    src = pathlib.Path(sys.argv[-1])\n"
        f"    dst = pathlib.Path(r'{plugins_dir}') / 'multiagent-kit'\n"
        f"    if dst.exists(): shutil.rmtree(dst)\n"
        f"    shutil.copytree(src, dst)\n"
        f"    sys.exit(0)\n"
        f"sys.exit(1)\n",
        encoding="utf-8",
    )
    plug_env = {
        **env,
        "MULTIAGENT_KIT_AGY": json.dumps([PYTHON, str(fake_plug_agy)]),
        "MULTIAGENT_KIT_PLUGINS_DIR": str(plugins_dir),
    }
    inst = subprocess.run(
        [PYTHON, "-m", "multiagent_kit.cli", "install", "--target", str(repo), "--mode", "plugin"],
        cwd=REPO_ROOT,
        env=plug_env,
        check=True,
        capture_output=True,
        text=True,
    )
    assert inst.returncode == 0
    return repo, plugins_dir, plug_env


def test_doctor_plugin_mode_rejects_extra_plugin_files_entry(
    tmp_path: pathlib.Path,
) -> None:
    from multiagent_kit.install import sha256_bytes

    repo, plugins_dir, plug_env = _setup_plugin_mode_repo(tmp_path / "plug_extra")
    extra_b = b"# Extra plugin file\n"
    (plugins_dir / "multiagent-kit" / "extra.md").write_bytes(extra_b)

    mf_path = repo / ".agents" / ".multiagent-kit-manifest.json"
    mf = json.loads(mf_path.read_text(encoding="utf-8"))
    mf["plugin_files"]["extra.md"] = sha256_bytes(extra_b)
    mf_path.write_text(json.dumps(mf), encoding="utf-8")

    proc = _run_doctor(repo, plug_env, "--json")
    assert proc.returncode == 1
    payload = json.loads(proc.stdout.strip().splitlines()[-1])
    c6 = next(c for c in payload["checks"] if c["id"] == "kit_installed")
    assert c6["status"] == "FAIL"


def test_doctor_plugin_mode_rejects_nonempty_workspace_files_map(
    tmp_path: pathlib.Path,
) -> None:
    from multiagent_kit.install import sha256_bytes

    repo, _plugins_dir, plug_env = _setup_plugin_mode_repo(tmp_path / "plug_nonempty_ws")
    ws_extra = repo / ".agents" / "extra_ws.md"
    ws_extra.write_bytes(b"hello\n")

    mf_path = repo / ".agents" / ".multiagent-kit-manifest.json"
    mf = json.loads(mf_path.read_text(encoding="utf-8"))
    mf["files"][".agents/extra_ws.md"] = sha256_bytes(b"hello\n")
    mf_path.write_text(json.dumps(mf), encoding="utf-8")

    proc = _run_doctor(repo, plug_env, "--json")
    assert proc.returncode == 1
    payload = json.loads(proc.stdout.strip().splitlines()[-1])
    c6 = next(c for c in payload["checks"] if c["id"] == "kit_installed")
    assert c6["status"] == "FAIL"


def test_doctor_check_9_handles_unreadable_settings_file_in_json_mode(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    repo, env = setup_healthy_env(tmp_path / "env_unreadable")
    settings_path = pathlib.Path(env["MULTIAGENT_KIT_SETTINGS_PATH"]).resolve()

    real_read_text = pathlib.Path.read_text

    def _deny_settings_read(self: pathlib.Path, *args: object, **kwargs: object) -> str:
        if self.resolve() == settings_path:
            raise PermissionError("access denied reading settings.json")
        return real_read_text(self, *args, **kwargs)  # type: ignore[arg-type]

    for k, v in env.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(pathlib.Path, "read_text", _deny_settings_read)

    rc = run_doctor_inproc(repo, json_mode=True)
    assert rc == 1
    captured = capsys.readouterr()
    payload = json.loads(captured.out.strip().splitlines()[-1])
    c9 = next(c for c in payload["checks"] if c["id"] == "no_auto_approve")
    assert c9["status"] == "FAIL"
