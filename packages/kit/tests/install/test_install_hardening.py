"""Phase 1 security and config-preservation regression tests for install/uninstall."""

from __future__ import annotations

import io
import json
import os
import pathlib
import subprocess
import sys

import pytest

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
PYTHON = pathlib.Path(sys.executable).as_posix()


class _FakeTTY(io.StringIO):
    def isatty(self) -> bool:
        return True


def _run_cli(
    *args: str,
    input_text: str | None = None,
    env_extra: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("MULTIAGENT_KIT_")}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [PYTHON, "-m", "multiagent_kit.cli", *args],
        cwd=REPO_ROOT,
        input=input_text,
        capture_output=True,
        text=True,
        timeout=60,
        env=env,
    )


def _make_repo(path: pathlib.Path) -> pathlib.Path:
    path.mkdir(parents=True, exist_ok=True)
    (path / "pyproject.toml").write_text(
        '[project]\nname = "demo"\nversion = "0.1.0"\n\n'
        '[tool.pytest.ini_options]\ntestpaths = ["tests"]\n',
        encoding="utf-8",
        newline="\n",
    )
    (path / "README.md").write_text("# Keep Me\n", encoding="utf-8", newline="\n")
    (path / "tests").mkdir(exist_ok=True)
    (path / "tests" / "test_ok.py").write_text(
        "def test_ok() -> None:\n    assert True\n",
        encoding="utf-8",
        newline="\n",
    )
    return path


def test_uninstall_rejects_manifest_paths_outside_dot_agents(tmp_path: pathlib.Path) -> None:
    repo = _make_repo(tmp_path / "repo")
    inst = _run_cli("install", "--target", str(repo))
    assert inst.returncode == 0, inst.stderr

    manifest_path = repo / ".agents" / ".multiagent-kit-manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["files"]["README.md"] = "deadbeef"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    uninst = _run_cli("uninstall", "--target", str(repo))
    assert uninst.returncode != 0
    assert "must reside under '.agents/'" in (uninst.stdout + uninst.stderr)
    assert (repo / "README.md").is_file(), "uninstall must never delete files outside .agents/"


def _create_dir_link(link_path: pathlib.Path, target_dir: pathlib.Path) -> None:
    if os.name == "nt":
        subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link_path), str(target_dir)],
            check=True,
            capture_output=True,
            text=True,
        )
    else:
        link_path.symlink_to(target_dir, target_is_directory=True)


def test_uninstall_unlinks_or_rejects_reparse_link_without_deleting_target(
    tmp_path: pathlib.Path,
) -> None:
    repo = _make_repo(tmp_path / "sym_repo")
    inst = _run_cli("install", "--target", str(repo))
    assert inst.returncode == 0, inst.stderr

    outside_dir = tmp_path / "outside_keep"
    outside_dir.mkdir()
    keep_file = outside_dir / "AGENTS.md"
    keep_file.write_text("# Keep External\n", encoding="utf-8")

    rules_dir = repo / ".agents" / "rules"
    for child in rules_dir.iterdir():
        child.unlink()
    rules_dir.rmdir()
    _create_dir_link(rules_dir, outside_dir)

    uninst = _run_cli("uninstall", "--target", str(repo))
    assert uninst.returncode != 0
    assert keep_file.is_file(), "uninstall traversed directory link and deleted external file!"


def test_install_rejects_reparse_linked_target_directory(tmp_path: pathlib.Path) -> None:
    repo = _make_repo(tmp_path / "sym_inst_repo")
    outside_dir = tmp_path / "outside_victim_dir"
    outside_dir.mkdir()
    victim_file = outside_dir / "AGENTS.md"
    victim_file.write_text("do-not-overwrite\n", encoding="utf-8")

    agents_dir = repo / ".agents"
    agents_dir.mkdir(parents=True, exist_ok=True)
    _create_dir_link(agents_dir / "rules", outside_dir)

    proc = _run_cli("install", "--target", str(repo), "--force")
    assert proc.returncode != 0
    assert victim_file.read_text(encoding="utf-8") == "do-not-overwrite\n"


def test_install_preserves_custom_team_toml_keys_and_merges_permissions(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from multiagent_kit.install import D3_PERMISSIONS, install_kit

    repo = _make_repo(tmp_path / "preserve_repo")
    agents_dir = repo / ".agents"
    agents_dir.mkdir(parents=True, exist_ok=True)
    (agents_dir / "team.toml").write_text(
        'test_cmd = "python -m pytest"\n'
        'engine = "claude"\n'
        'reviewer = "codex"\n'
        "max_attempts = 2\n"
        "timeout = 900.0\n"
        'deny_write = ["acceptance/**", "docs/remediation/**"]\n',
        encoding="utf-8",
        newline="\n",
    )

    settings_path = tmp_path / "settings.json"
    settings_path.write_text(
        json.dumps(
            {
                "colorScheme": "dark",
                "permissions": {
                    "allow": ["command(node)"],
                    "deny": ["command(rm -rf /)"],
                    "ask": ["command(docker *)"],
                },
            }
        ),
        encoding="utf-8",
    )

    monkeypatch.setenv("MULTIAGENT_KIT_SETTINGS_PATH", str(settings_path))
    monkeypatch.setattr(sys, "stdin", _FakeTTY("y\n"))
    rc = install_kit(
        repo,
        test_cmd="python -m pytest -q",
        apply_permissions=True,
    )
    assert rc == 0

    import tomllib

    parsed_toml = tomllib.loads((agents_dir / "team.toml").read_text(encoding="utf-8"))
    assert parsed_toml["test_cmd"] == "python -m pytest -q"
    assert parsed_toml["engine"] == "claude"
    assert parsed_toml["reviewer"] == "codex"
    assert parsed_toml["max_attempts"] == 2
    assert parsed_toml["timeout"] == 900.0
    assert parsed_toml["deny_write"] == ["acceptance/**", "docs/remediation/**"]

    updated_settings = json.loads(settings_path.read_text(encoding="utf-8"))
    assert updated_settings["colorScheme"] == "dark"
    assert "command(node)" in updated_settings["permissions"]["allow"]
    for rule in D3_PERMISSIONS["allow"]:
        assert rule in updated_settings["permissions"]["allow"]
    assert "command(rm -rf /)" in updated_settings["permissions"]["deny"]
    for rule in D3_PERMISSIONS["deny"]:
        assert rule in updated_settings["permissions"]["deny"]
    assert updated_settings["permissions"]["ask"] == ["command(docker *)"]


def test_protect_config_json_restores_backup_when_callback_raises(
    tmp_path: pathlib.Path,
) -> None:
    from multiagent_kit.install import InstallError, protect_config_json

    cfg_path = tmp_path / "config.json"
    original_bytes = b'{"enabledPlugins": ["keep-me"]}\n'
    cfg_path.write_bytes(original_bytes)

    def _corrupt_then_fail() -> None:
        cfg_path.write_bytes(b"")
        raise InstallError("agy plugin command exited 1")

    with pytest.raises(InstallError, match="agy plugin command exited 1"):
        protect_config_json(cfg_path, _corrupt_then_fail)

    assert cfg_path.read_bytes() == original_bytes


def test_uninstall_rejects_manifest_containing_team_toml_before_deleting_files(
    tmp_path: pathlib.Path,
) -> None:
    repo = _make_repo(tmp_path / "tampered_manifest_repo")
    inst = _run_cli("install", "--target", str(repo))
    assert inst.returncode == 0, inst.stderr

    manifest_path = repo / ".agents" / ".multiagent-kit-manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["files"][".agents/team.toml"] = "deadbeef"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    uninst = _run_cli("uninstall", "--target", str(repo))
    assert uninst.returncode != 0
    assert (repo / ".agents" / "team.toml").is_file()
    assert (repo / ".agents" / "rules" / "AGENTS.md").is_file()


def test_plugin_mode_refuses_modified_global_plugin_without_force_and_tracks_shared_owners(
    tmp_path: pathlib.Path,
) -> None:
    repo_a = _make_repo(tmp_path / "repo_a")
    repo_b = _make_repo(tmp_path / "repo_b")
    plugins_dir = tmp_path / "plugins"
    config_json = tmp_path / "config.json"
    config_json.write_text('{"plugins": {}}\n', encoding="utf-8")
    uninstall_calls = tmp_path / "uninstall_calls.txt"

    fake_agy = tmp_path / "fake_agy_shared.py"
    fake_agy.write_text(
        f"import pathlib, shutil, sys\n"
        f"if '--version' in sys.argv:\n"
        f"    print('1.5.20'); sys.exit(0)\n"
        f"if 'validate' in sys.argv:\n"
        f"    sys.exit(0)\n"
        f"if 'install' in sys.argv:\n"
        f"    src = pathlib.Path(sys.argv[-1])\n"
        f"    dst = pathlib.Path(r'{plugins_dir}') / 'multiagent-kit'\n"
        f"    if dst.exists(): shutil.rmtree(dst)\n"
        f"    shutil.copytree(src, dst)\n"
        f"    sys.exit(0)\n"
        f"if 'uninstall' in sys.argv:\n"
        f"    pathlib.Path(r'{uninstall_calls}').write_text('uninstalled\\n', encoding='utf-8')\n"
        f"    dst = pathlib.Path(r'{plugins_dir}') / sys.argv[-1]\n"
        f"    if dst.exists(): shutil.rmtree(dst)\n"
        f"    sys.exit(0)\n"
        f"sys.exit(1)\n",
        encoding="utf-8",
    )
    plugin_env = {
        "MULTIAGENT_KIT_AGY": json.dumps([PYTHON, str(fake_agy)]),
        "MULTIAGENT_KIT_CONFIG_JSON_PATH": str(config_json),
        "MULTIAGENT_KIT_PLUGINS_DIR": str(plugins_dir),
    }

    inst_a = _run_cli("install", "--target", str(repo_a), "--mode", "plugin", env_extra=plugin_env)
    assert inst_a.returncode == 0, inst_a.stderr

    # Modify a global plugin file -> installing repo_b without --force must fail
    global_agents_md = plugins_dir / "multiagent-kit" / "rules" / "AGENTS.md"
    global_agents_md.write_text("# Locally edited global plugin rule\n", encoding="utf-8")

    inst_b_refused = _run_cli(
        "install", "--target", str(repo_b), "--mode", "plugin", env_extra=plugin_env
    )
    assert inst_b_refused.returncode != 0
    assert global_agents_md.read_text(encoding="utf-8") == "# Locally edited global plugin rule\n"

    # With --force, repo_b installs cleanly and shares the global plugin with repo_a
    inst_b_forced = _run_cli(
        "install", "--target", str(repo_b), "--mode", "plugin", "--force", env_extra=plugin_env
    )
    assert inst_b_forced.returncode == 0, inst_b_forced.stderr

    # Uninstalling repo_a must NOT delete the global plugin while repo_b still owns it
    uninst_a = _run_cli("uninstall", "--target", str(repo_a), env_extra=plugin_env)
    assert uninst_a.returncode == 0, uninst_a.stderr
    assert (plugins_dir / "multiagent-kit" / "plugin.json").is_file()
    assert not uninstall_calls.exists()

    # Uninstalling repo_b (last owner) removes the global plugin
    uninst_b = _run_cli("uninstall", "--target", str(repo_b), env_extra=plugin_env)
    assert uninst_b.returncode == 0, uninst_b.stderr
    assert not (plugins_dir / "multiagent-kit").exists()
    assert uninstall_calls.is_file()


def test_install_refuses_mode_switch_without_uninstall_and_pins_plugin_python(
    tmp_path: pathlib.Path,
) -> None:
    repo = _make_repo(tmp_path / "mode_repo")
    ws_inst = _run_cli("install", "--target", str(repo), "--mode", "workspace")
    assert ws_inst.returncode == 0, ws_inst.stderr

    plugins_dir = tmp_path / "plugins"
    config_json = tmp_path / "config.json"
    config_json.write_text('{"plugins": {}}\n', encoding="utf-8")

    fake_agy = tmp_path / "fake_agy_plugin.py"
    fake_agy.write_text(
        f"import pathlib, shutil, sys\n"
        f"if '--version' in sys.argv:\n"
        f"    print('1.5.20'); sys.exit(0)\n"
        f"if 'validate' in sys.argv:\n"
        f"    src = pathlib.Path(sys.argv[-1])\n"
        f"    assert (src / 'plugin.json').is_file()\n"
        f"    sys.exit(0)\n"
        f"if 'install' in sys.argv:\n"
        f"    src = pathlib.Path(sys.argv[-1])\n"
        f"    dst = pathlib.Path(r'{plugins_dir}') / 'multiagent-kit'\n"
        f"    if dst.exists(): shutil.rmtree(dst)\n"
        f"    shutil.copytree(src, dst)\n"
        f"    sys.exit(0)\n"
        f"if 'uninstall' in sys.argv:\n"
        f"    dst = pathlib.Path(r'{plugins_dir}') / sys.argv[-1]\n"
        f"    if dst.exists(): shutil.rmtree(dst)\n"
        f"    sys.exit(0)\n"
        f"sys.exit(1)\n",
        encoding="utf-8",
    )
    plugin_env = {
        "MULTIAGENT_KIT_AGY": json.dumps([PYTHON, str(fake_agy)]),
        "MULTIAGENT_KIT_CONFIG_JSON_PATH": str(config_json),
        "MULTIAGENT_KIT_PLUGINS_DIR": str(plugins_dir),
    }

    # Switching workspace -> plugin without uninstalling first must fail closed
    switch_fail = _run_cli(
        "install", "--target", str(repo), "--mode", "plugin", env_extra=plugin_env
    )
    assert switch_fail.returncode != 0

    # Uninstall workspace first, then install in plugin mode succeeds and pins Python in hooks.json
    uninst_ws = _run_cli("uninstall", "--target", str(repo))
    assert uninst_ws.returncode == 0, uninst_ws.stderr

    plug_inst = _run_cli("install", "--target", str(repo), "--mode", "plugin", env_extra=plugin_env)
    assert plug_inst.returncode == 0, plug_inst.stderr

    installed_hooks = json.loads(
        (plugins_dir / "multiagent-kit" / "hooks.json").read_text(encoding="utf-8")
    )
    cmd_str = installed_hooks["multiagent-guard"]["PreToolUse"][0]["hooks"][0]["command"]
    assert cmd_str != "python hooks/guard.py", "Expected plugin hooks.json to pin verified Python"
    assert "hooks/guard.py" in cmd_str


def test_install_non_tty_apply_permissions_fails_upfront_before_writing_files(
    tmp_path: pathlib.Path,
) -> None:
    repo = _make_repo(tmp_path / "fresh_non_tty")
    settings = tmp_path / "settings.json"
    res = subprocess.run(
        [
            PYTHON,
            "-m",
            "multiagent_kit.cli",
            "install",
            "--target",
            str(repo),
            "--apply-permissions",
        ],
        input="y\n",
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**os.environ, "MULTIAGENT_KIT_SETTINGS_PATH": str(settings)},
        check=False,
    )
    assert res.returncode != 0
    assert not (repo / ".agents").exists(), (
        "Non-TTY --apply-permissions wrote files before failing!"
    )
    assert not settings.exists()


def test_plugin_full_kit_hashes_corrupt_owner_registry_and_per_attempt_config_restore(
    tmp_path: pathlib.Path,
) -> None:
    repo_a = _make_repo(tmp_path / "plug_a")
    repo_b = _make_repo(tmp_path / "plug_b")
    plugins_dir = tmp_path / "plugins"
    config_json = tmp_path / "config.json"
    config_json.write_text('{"theme": "dark", "plugins": {}}\n', encoding="utf-8")
    uninstall_marker = tmp_path / "uninstall_called.txt"

    fake_agy = tmp_path / "fake_agy.py"
    fake_agy.write_text(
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
        f"if 'uninstall' in sys.argv:\n"
        f"    pathlib.Path(r'{uninstall_marker}').write_text('yes', encoding='utf-8')\n"
        f"    sys.exit(0)\n"
        f"sys.exit(1)\n",
        encoding="utf-8",
    )
    plugin_env = {
        "MULTIAGENT_KIT_AGY": json.dumps([PYTHON, str(fake_agy)]),
        "MULTIAGENT_KIT_CONFIG_JSON_PATH": str(config_json),
        "MULTIAGENT_KIT_PLUGINS_DIR": str(plugins_dir),
    }

    assert (
        _run_cli(
            "install", "--target", str(repo_a), "--mode", "plugin", env_extra=plugin_env
        ).returncode
        == 0
    )
    assert (
        _run_cli(
            "install", "--target", str(repo_b), "--mode", "plugin", env_extra=plugin_env
        ).returncode
        == 0
    )

    # 1. Modifying plugin.json or review/reviewer-prompt.md must be caught by plugin_files hashes
    plug_json = plugins_dir / "multiagent-kit" / "plugin.json"
    orig_plug_json = plug_json.read_text(encoding="utf-8")
    plug_json.write_text('{"name": "tampered"}\n', encoding="utf-8")
    refused = _run_cli("install", "--target", str(repo_a), "--mode", "plugin", env_extra=plugin_env)
    assert refused.returncode != 0
    plug_json.write_text(orig_plug_json, encoding="utf-8")

    # 2. Corrupting the shared owner registry must fail closed on uninstall
    owners_reg = plugins_dir / ".multiagent-kit-plugin-owners.json"
    owners_reg.write_text("{corrupt-json", encoding="utf-8")
    uninst_corrupt = _run_cli("uninstall", "--target", str(repo_a), env_extra=plugin_env)
    assert uninst_corrupt.returncode != 0
    assert not uninstall_marker.exists()
    assert (plugins_dir / "multiagent-kit" / "plugin.json").is_file()


def test_plugin_install_per_attempt_config_restore_and_other_plugin_preservation(
    tmp_path: pathlib.Path,
) -> None:
    repo = _make_repo(tmp_path / "plug_retry")
    plugins_dir = tmp_path / "plugins"
    config_json = tmp_path / "config.json"
    initial_cfg = {
        "theme": "dark",
        "plugins": {"other-plugin": {"enabled": True, "version": "1.0.0"}},
    }
    config_json.write_text(json.dumps(initial_cfg) + "\n", encoding="utf-8")

    attempt_counter = tmp_path / "attempts.txt"
    second_saw_other_plugin = tmp_path / "saw_other.txt"
    flaky_agy = tmp_path / "flaky_agy.py"
    flaky_agy.write_text(
        f"import json, pathlib, shutil, sys\n"
        f"if '--version' in sys.argv:\n"
        f"    print('1.5.23'); sys.exit(0)\n"
        f"if 'validate' in sys.argv:\n"
        f"    sys.exit(0)\n"
        f"if 'install' in sys.argv:\n"
        f"    cnt_f = pathlib.Path(r'{attempt_counter}')\n"
        f"    n = int(cnt_f.read_text()) + 1 if cnt_f.exists() else 1\n"
        f"    cnt_f.write_text(str(n))\n"
        f"    cfg = pathlib.Path(r'{config_json}')\n"
        f"    if n == 1:\n"
        f"        bad_obj = {{'theme': 'dark', 'plugins': {{}}}}\n"
        f"        cfg.write_text(json.dumps(bad_obj), encoding='utf-8')\n"
        f"        sys.exit(1)\n"
        f"    cur = json.loads(cfg.read_text(encoding='utf-8'))\n"
        f"    if cur.get('plugins', {{}}).get('other-plugin', {{}}).get('enabled') is True:\n"
        f"        pathlib.Path(r'{second_saw_other_plugin}').write_text('yes', encoding='utf-8')\n"
        f"    src = pathlib.Path(sys.argv[-1])\n"
        f"    dst = pathlib.Path(r'{plugins_dir}') / 'multiagent-kit'\n"
        f"    if dst.exists(): shutil.rmtree(dst)\n"
        f"    shutil.copytree(src, dst)\n"
        f"    sys.exit(0)\n"
        f"sys.exit(1)\n",
        encoding="utf-8",
    )
    flaky_env = {
        "MULTIAGENT_KIT_AGY": json.dumps([PYTHON, str(flaky_agy)]),
        "MULTIAGENT_KIT_CONFIG_JSON_PATH": str(config_json),
        "MULTIAGENT_KIT_PLUGINS_DIR": str(plugins_dir),
    }
    res = _run_cli("install", "--target", str(repo), "--mode", "plugin", env_extra=flaky_env)
    assert res.returncode == 0, res.stderr
    assert attempt_counter.read_text(encoding="utf-8") == "2"
    assert second_saw_other_plugin.is_file(), (
        "Attempt 1 wiped other-plugin in config.json and it was not restored before attempt 2!"
    )
    assert (plugins_dir / "multiagent-kit" / "plugin.json").is_file()
    final_cfg = json.loads(config_json.read_text(encoding="utf-8"))
    assert final_cfg["theme"] == "dark"
    assert final_cfg["plugins"]["other-plugin"] == {"enabled": True, "version": "1.0.0"}


def test_plugin_readback_verification_missing_registry_safety_and_lock_interleaving(
    tmp_path: pathlib.Path,
) -> None:
    import threading
    import time

    # 1. No-op agy plugin install (exits 0 without copying bundle) must fail readback check
    repo_noop = _make_repo(tmp_path / "repo_noop")
    plugins_noop = tmp_path / "plugins_noop"
    cfg_noop = tmp_path / "cfg_noop.json"
    cfg_noop.write_text('{"plugins": {}}\n', encoding="utf-8")
    noop_agy = tmp_path / "noop_agy.py"
    noop_agy.write_text(
        "import sys\nif '--version' in sys.argv: print('1.5.23')\nsys.exit(0)\n",
        encoding="utf-8",
    )
    noop_res = _run_cli(
        "install",
        "--target",
        str(repo_noop),
        "--mode",
        "plugin",
        env_extra={
            "MULTIAGENT_KIT_AGY": json.dumps([PYTHON, str(noop_agy)]),
            "MULTIAGENT_KIT_CONFIG_JSON_PATH": str(cfg_noop),
            "MULTIAGENT_KIT_PLUGINS_DIR": str(plugins_noop),
        },
    )
    assert noop_res.returncode != 0
    assert not (repo_noop / ".agents" / ".multiagent-kit-manifest.json").exists()

    # 2. Missing owner registry on an already-installed shared plugin must NOT grant sole ownership
    repo_a = _make_repo(tmp_path / "shared_a")
    repo_b = _make_repo(tmp_path / "shared_b")
    plugins_dir = tmp_path / "plugins_shared"
    cfg_shared = tmp_path / "cfg_shared.json"
    cfg_shared.write_text('{"plugins": {}}\n', encoding="utf-8")
    real_copy_agy = tmp_path / "copy_agy.py"
    real_copy_agy.write_text(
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
        f"if 'uninstall' in sys.argv:\n"
        f"    dst = pathlib.Path(r'{plugins_dir}') / sys.argv[-1]\n"
        f"    if dst.exists(): shutil.rmtree(dst)\n"
        f"    sys.exit(0)\n"
        f"sys.exit(1)\n",
        encoding="utf-8",
    )
    shared_env = {
        "MULTIAGENT_KIT_AGY": json.dumps([PYTHON, str(real_copy_agy)]),
        "MULTIAGENT_KIT_CONFIG_JSON_PATH": str(cfg_shared),
        "MULTIAGENT_KIT_PLUGINS_DIR": str(plugins_dir),
    }
    assert (
        _run_cli(
            "install", "--target", str(repo_a), "--mode", "plugin", env_extra=shared_env
        ).returncode
        == 0
    )
    assert (
        _run_cli(
            "install", "--target", str(repo_b), "--mode", "plugin", env_extra=shared_env
        ).returncode
        == 0
    )

    # Delete registry -> reinstall repo_a without --force must fail; even with --force, uninstalling
    # repo_a afterwards must NOT delete the pre-existing global plugin still needed by repo_b!
    reg_file = plugins_dir / ".multiagent-kit-plugin-owners.json"
    reg_file.unlink()
    reinst_no_force = _run_cli(
        "install", "--target", str(repo_a), "--mode", "plugin", env_extra=shared_env
    )
    assert reinst_no_force.returncode != 0
    reinst_forced = _run_cli(
        "install", "--target", str(repo_a), "--mode", "plugin", "--force", env_extra=shared_env
    )
    assert reinst_forced.returncode == 0, reinst_forced.stderr
    uninst_a = _run_cli("uninstall", "--target", str(repo_a), env_extra=shared_env)
    assert uninst_a.returncode == 0, uninst_a.stderr
    assert (plugins_dir / "multiagent-kit" / "plugin.json").is_file(), (
        "Reinstall after missing registry let repo_a claim sole ownership and delete global plugin!"
    )

    # 3. Lock held across global inspection + install + registration prevents uninstall interleaving
    import shutil as _sh

    plugins_race = tmp_path / "plugins_race"
    plugins_race.mkdir(parents=True)
    _sh.copytree(plugins_dir / "multiagent-kit", plugins_race / "multiagent-kit")
    (plugins_race / ".multiagent-kit-plugin-owners.json").write_text(
        json.dumps([str(repo_a.resolve())]) + "\n", encoding="utf-8"
    )
    lock_file = plugins_race / ".multiagent-kit-plugin-owners.lock"
    race_fh = open(lock_file, "a+b")
    race_fh.write(b"0")
    race_fh.flush()
    if sys.platform == "win32":
        import msvcrt

        race_fh.seek(0)
        msvcrt.locking(race_fh.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(race_fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _simulate_concurrent_last_owner_uninstall() -> None:
        time.sleep(0.35)
        _sh.rmtree(plugins_race / "multiagent-kit")
        (plugins_race / ".multiagent-kit-plugin-owners.json").unlink(missing_ok=True)
        if sys.platform == "win32":
            import msvcrt

            race_fh.seek(0)
            msvcrt.locking(race_fh.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(race_fh.fileno(), fcntl.LOCK_UN)
        race_fh.close()

    t = threading.Thread(target=_simulate_concurrent_last_owner_uninstall)
    t.start()
    try:
        repo_race = _make_repo(tmp_path / "repo_race")
        race_agy = tmp_path / "race_agy.py"
        race_agy.write_text(
            real_copy_agy.read_text(encoding="utf-8").replace(str(plugins_dir), str(plugins_race)),
            encoding="utf-8",
        )
        race_res = _run_cli(
            "install",
            "--target",
            str(repo_race),
            "--mode",
            "plugin",
            env_extra={
                "MULTIAGENT_KIT_AGY": json.dumps([PYTHON, str(race_agy)]),
                "MULTIAGENT_KIT_CONFIG_JSON_PATH": str(cfg_shared),
                "MULTIAGENT_KIT_PLUGINS_DIR": str(plugins_race),
            },
        )
    finally:
        t.join(timeout=5)
    assert race_res.returncode == 0, race_res.stderr
    assert (plugins_race / "multiagent-kit" / "plugin.json").is_file(), (
        "install inspected plugin_target BEFORE acquiring lock, missing concurrent uninstall!"
    )


def test_uninstall_rejects_non_kit_files_in_damaged_manifest_before_deleting_anything(
    tmp_path: pathlib.Path,
) -> None:
    repo = _make_repo(tmp_path / "repo_custom_agent")
    assert _run_cli("install", "--target", str(repo), "--no-commit").returncode == 0
    custom_agent = repo / ".agents" / "agents" / "teammate_custom.md"
    custom_agent.write_text("# Teammate agent\n", encoding="utf-8")

    manifest_path = repo / ".agents" / ".multiagent-kit-manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["files"][".agents/agents/teammate_custom.md"] = "0" * 64
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    res = _run_cli("uninstall", "--target", str(repo))
    assert res.returncode != 0
    assert custom_agent.is_file(), (
        "Damaged manifest caused uninstall to delete teammate's custom agent!"
    )
    assert (repo / ".agents" / "rules" / "AGENTS.md").is_file()


def _init_clean_git(repo: pathlib.Path) -> pathlib.Path:
    subprocess.run(["git", "init"], cwd=repo, capture_output=True, check=True)
    subprocess.run(["git", "add", "-A"], cwd=repo, capture_output=True, check=True)
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.com",
            "commit",
            "-qm",
            "init",
        ],
        cwd=repo,
        capture_output=True,
        check=True,
    )
    return repo


def test_install_git_add_error_propagation_commit_path_scoping_and_uninstall_all_validation(
    tmp_path: pathlib.Path,
) -> None:
    # 1. Pre-staged file inside .multiagent-kit/ must NOT be swept into the install commit
    repo_scoped = _init_clean_git(_make_repo(tmp_path / "repo_scoped"))
    mak_dir = repo_scoped / ".multiagent-kit"
    mak_dir.mkdir()
    (mak_dir / "pre_staged.txt").write_text("do not commit me\n", encoding="utf-8")
    subprocess.run(
        ["git", "add", "-f", ".multiagent-kit/pre_staged.txt"], cwd=repo_scoped, check=True
    )

    inst_ok = _run_cli("install", "--target", str(repo_scoped))
    assert inst_ok.returncode == 0, inst_ok.stderr
    committed_files = subprocess.check_output(
        ["git", "show", "--name-only", "--pretty=format:", "HEAD"],
        cwd=repo_scoped,
        text=True,
    ).splitlines()
    assert ".multiagent-kit/pre_staged.txt" not in [c.strip() for c in committed_files]

    # 2. If .git/info/exclude ignores .agents/* so git add fails on a clean repo, install fails
    repo_ignored = _init_clean_git(_make_repo(tmp_path / "repo_ignored"))
    exclude_file = repo_ignored / ".git" / "info" / "exclude"
    exclude_file.write_text(".agents/\n.agents/*\n", encoding="utf-8")
    inst_ignored = _run_cli("install", "--target", str(repo_ignored))
    assert inst_ignored.returncode != 0

    # 3. uninstall --all validates .multiagent-kit junction up front before deleting manifest/files
    repo_all = _make_repo(tmp_path / "repo_all")
    assert _run_cli("install", "--target", str(repo_all), "--no-commit").returncode == 0
    outside_dir = tmp_path / "outside_runs"
    outside_dir.mkdir()
    junction_target = repo_all / ".multiagent-kit"
    if os.name == "nt":
        subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(junction_target), str(outside_dir)],
            capture_output=True,
            check=True,
        )
    else:
        junction_target.symlink_to(outside_dir, target_is_directory=True)

    uninst_all_fail = _run_cli("uninstall", "--target", str(repo_all), "--all")
    assert uninst_all_fail.returncode != 0
    assert (repo_all / ".agents" / ".multiagent-kit-manifest.json").is_file()
    assert (repo_all / ".agents" / "rules" / "AGENTS.md").is_file()


def test_plugin_last_owner_uninstall_fails_if_global_plugin_dir_not_removed(
    tmp_path: pathlib.Path,
) -> None:
    repo = _make_repo(tmp_path / "repo_noop_uninst")
    plugins_dir = tmp_path / "plugins_noop_uninst"
    cfg_json = tmp_path / "cfg.json"
    cfg_json.write_text('{"plugins": {}}\n', encoding="utf-8")

    fake_agy = tmp_path / "noop_uninst_agy.py"
    fake_agy.write_text(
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
        f"if 'uninstall' in sys.argv:\n"
        f"    sys.exit(0)\n"  # Buggy/no-op CLI exits 0 without deleting global plugin dir!
        f"sys.exit(1)\n",
        encoding="utf-8",
    )
    env = {
        "MULTIAGENT_KIT_AGY": json.dumps([PYTHON, str(fake_agy)]),
        "MULTIAGENT_KIT_CONFIG_JSON_PATH": str(cfg_json),
        "MULTIAGENT_KIT_PLUGINS_DIR": str(plugins_dir),
    }
    assert (
        _run_cli("install", "--target", str(repo), "--mode", "plugin", env_extra=env).returncode
        == 0
    )

    uninst = _run_cli("uninstall", "--target", str(repo), env_extra=env)
    assert uninst.returncode != 0
    assert (plugins_dir / ".multiagent-kit-plugin-owners.json").is_file()
    assert (repo / ".agents" / ".multiagent-kit-manifest.json").is_file()


def test_plugin_owner_registry_preserves_unreachable_volume_owner(
    tmp_path: pathlib.Path,
) -> None:
    import shutil as _sh

    repo_a = _make_repo(tmp_path / "vol_a")
    repo_b = _make_repo(tmp_path / "vol_b")
    plugins_dir = tmp_path / "plugins_vol"
    cfg_json = tmp_path / "cfg_vol.json"
    cfg_json.write_text('{"plugins": {}}\n', encoding="utf-8")

    fake_agy = tmp_path / "vol_agy.py"
    fake_agy.write_text(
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
        f"if 'uninstall' in sys.argv:\n"
        f"    dst = pathlib.Path(r'{plugins_dir}') / sys.argv[-1]\n"
        f"    if dst.exists(): shutil.rmtree(dst)\n"
        f"    sys.exit(0)\n"
        f"sys.exit(1)\n",
        encoding="utf-8",
    )
    env = {
        "MULTIAGENT_KIT_AGY": json.dumps([PYTHON, str(fake_agy)]),
        "MULTIAGENT_KIT_CONFIG_JSON_PATH": str(cfg_json),
        "MULTIAGENT_KIT_PLUGINS_DIR": str(plugins_dir),
    }
    assert (
        _run_cli("install", "--target", str(repo_a), "--mode", "plugin", env_extra=env).returncode
        == 0
    )
    assert (
        _run_cli("install", "--target", str(repo_b), "--mode", "plugin", env_extra=env).returncode
        == 0
    )

    # Simulate repo_b residing on an unmounted volume (manifest temporarily unreachable)
    _sh.rmtree(repo_b)

    uninst_a = _run_cli("uninstall", "--target", str(repo_a), env_extra=env)
    assert uninst_a.returncode == 0, uninst_a.stderr
    assert (plugins_dir / "multiagent-kit" / "plugin.json").is_file(), (
        "Uninstalling repo_a dropped unreachable repo_b and removed shared global plugin!"
    )


def test_plugin_owners_os_file_lock_blocks_even_with_stale_pid_text(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import threading
    import time

    from multiagent_kit.install import _plugin_owners_lock

    plugins_dir = tmp_path / "plugins_oslock"
    plugins_dir.mkdir(parents=True)
    monkeypatch.setenv("MULTIAGENT_KIT_PLUGINS_DIR", str(plugins_dir))
    lock_path = plugins_dir / ".multiagent-kit-plugin-owners.lock"

    # Acquire an OS-level advisory/byte-range lock in a separate open file descriptor while
    # writing a non-existent PID ('99999999') into the file; _plugin_owners_lock must NOT
    # unlink or bypass the live OS lock!
    fh = open(lock_path, "a+b")
    fh.seek(0)
    fh.write(b"99999999\n")
    fh.flush()
    if sys.platform == "win32":
        import msvcrt

        fh.seek(0)
        msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

    entered_at: list[float] = []
    released_at: list[float] = []

    def _release_later() -> None:
        time.sleep(0.35)
        released_at.append(time.monotonic())
        if sys.platform == "win32":
            import msvcrt

            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        fh.close()

    t = threading.Thread(target=_release_later)
    t.start()
    try:
        with _plugin_owners_lock():
            entered_at.append(time.monotonic())
    finally:
        t.join(timeout=5)

    assert entered_at and released_at and entered_at[0] >= released_at[0], (
        "_plugin_owners_lock bypassed an active OS file lock instead of waiting for release!"
    )


def test_protect_config_json_retains_unique_backup_when_restore_raises(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import multiagent_kit.install as inst_mod

    cfg_path = tmp_path / "config.json"
    orig_bytes = b'{"theme": "solarized", "plugins": {}}\n'
    cfg_path.write_bytes(orig_bytes)

    preexisting_bak = tmp_path / "config.json.mak-bak"
    preexisting_bak.write_bytes(b'{"older": true}\n')

    real_atomic = inst_mod._atomic_write_bytes

    def _failing_restore(path: pathlib.Path, data: bytes) -> None:
        if path == cfg_path:
            raise OSError("simulated disk write failure on restore")
        real_atomic(path, data)

    monkeypatch.setattr(inst_mod, "_atomic_write_bytes", _failing_restore)

    def _corrupt_cfg() -> None:
        cfg_path.write_bytes(b"")

    with pytest.raises(inst_mod.InstallError) as exc_info:
        inst_mod.protect_config_json(cfg_path, _corrupt_cfg)

    # Pre-existing .mak-bak must NOT be overwritten or deleted, and unique backup must be retained
    assert preexisting_bak.read_bytes() == b'{"older": true}\n'
    retained_backups = [p for p in tmp_path.glob(".config.json.mak-bak.*") if p.is_file()]
    assert len(retained_backups) == 1, f"Expected retained unique backup, got {retained_backups}"
    assert retained_backups[0].read_bytes() == orig_bytes
    assert str(retained_backups[0]) in str(exc_info.value)


def test_protect_config_json_retains_backup_on_post_command_read_error(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import multiagent_kit.install as inst_mod

    cfg_path = tmp_path / "config.json"
    orig_bytes = b'{"theme": "monokai", "plugins": {}}\n'
    cfg_path.write_bytes(orig_bytes)

    real_read_bytes = pathlib.Path.read_bytes
    read_calls = 0

    def _fail_second_read_and_restore(self: pathlib.Path) -> bytes:
        nonlocal read_calls
        if self == cfg_path:
            read_calls += 1
            if read_calls >= 2:
                raise OSError("post-command config read permission denied")
        return real_read_bytes(self)

    real_atomic = inst_mod._atomic_write_bytes

    def _fail_restore_too(path: pathlib.Path, data: bytes) -> None:
        if path == cfg_path:
            raise OSError("restore write failed after read error")
        real_atomic(path, data)

    monkeypatch.setattr(pathlib.Path, "read_bytes", _fail_second_read_and_restore)
    monkeypatch.setattr(inst_mod, "_atomic_write_bytes", _fail_restore_too)

    with pytest.raises(inst_mod.InstallError) as exc_info:
        inst_mod.protect_config_json(cfg_path, lambda: None)

    retained = [p for p in tmp_path.glob(".config.json.mak-bak.*") if p.is_file()]
    assert len(retained) == 1, f"Backup deleted despite post-command read/restore error: {retained}"
    assert real_read_bytes(retained[0]) == orig_bytes
    assert str(retained[0]) in str(exc_info.value)


def test_plugin_install_does_not_retry_failed_config_restoration(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import multiagent_kit.install as inst_mod

    repo = _make_repo(tmp_path / "repo_no_retry_restore")
    plugins_dir = tmp_path / "plugins_no_retry"
    cfg_path = tmp_path / "config.json"
    orig_bytes = b'{"theme": "nord", "plugins": {"keep-plugin": {"enabled": true}}}\n'
    cfg_path.write_bytes(orig_bytes)

    attempts_file = tmp_path / "attempts.txt"
    fake_agy = tmp_path / "bad_restore_agy.py"
    fake_agy.write_text(
        f"import json, pathlib, shutil, sys\n"
        f"if '--version' in sys.argv:\n"
        f"    print('1.5.23'); sys.exit(0)\n"
        f"if 'validate' in sys.argv:\n"
        f"    sys.exit(0)\n"
        f"if 'install' in sys.argv:\n"
        f"    af = pathlib.Path(r'{attempts_file}')\n"
        f"    n = int(af.read_text()) + 1 if af.exists() else 1\n"
        f"    af.write_text(str(n))\n"
        f"    # Drop unrelated 'keep-plugin' while leaving valid JSON\n"
        f"    pathlib.Path(r'{cfg_path}').write_text('{{}}', encoding='utf-8')\n"
        f"    src = pathlib.Path(sys.argv[-1])\n"
        f"    dst = pathlib.Path(r'{plugins_dir}') / 'multiagent-kit'\n"
        f"    if dst.exists(): shutil.rmtree(dst)\n"
        f"    shutil.copytree(src, dst)\n"
        f"    sys.exit(0)\n"
        f"sys.exit(1)\n",
        encoding="utf-8",
    )

    real_atomic = inst_mod._atomic_write_bytes

    def _fail_cfg_restore(path: pathlib.Path, data: bytes) -> None:
        if path == cfg_path:
            raise OSError("cannot restore config.json")
        real_atomic(path, data)

    monkeypatch.setenv("MULTIAGENT_KIT_AGY", json.dumps([PYTHON, str(fake_agy)]))
    monkeypatch.setenv("MULTIAGENT_KIT_CONFIG_JSON_PATH", str(cfg_path))
    monkeypatch.setenv("MULTIAGENT_KIT_PLUGINS_DIR", str(plugins_dir))
    monkeypatch.setattr(inst_mod, "_atomic_write_bytes", _fail_cfg_restore)

    with pytest.raises(inst_mod.InstallError) as exc_info:
        inst_mod.install_kit(repo, mode="plugin", no_commit=True)

    # Must stop immediately after attempt 1 (never running attempt 2 against '{}'!)
    assert attempts_file.read_text(encoding="utf-8") == "1"
    retained = [p for p in tmp_path.glob(".config.json.mak-bak.*") if p.is_file()]
    assert len(retained) == 1
    assert str(retained[0]) in str(exc_info.value)


def test_plugin_uninstall_is_retryable_when_manifest_delete_fails(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import multiagent_kit.install as inst_mod

    repo = _make_repo(tmp_path / "repo_retry_uninst")
    plugins_dir = tmp_path / "plugins_retry_uninst"
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text('{"plugins": {}}\n', encoding="utf-8")

    fake_agy = tmp_path / "uninst_agy.py"
    fake_agy.write_text(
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
        f"if 'uninstall' in sys.argv:\n"
        f"    dst = pathlib.Path(r'{plugins_dir}') / sys.argv[-1]\n"
        f"    if dst.exists(): shutil.rmtree(dst)\n"
        f"    sys.exit(0)\n"
        f"sys.exit(1)\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("MULTIAGENT_KIT_AGY", json.dumps([PYTHON, str(fake_agy)]))
    monkeypatch.setenv("MULTIAGENT_KIT_CONFIG_JSON_PATH", str(cfg_path))
    monkeypatch.setenv("MULTIAGENT_KIT_PLUGINS_DIR", str(plugins_dir))

    assert inst_mod.install_kit(repo, mode="plugin", no_commit=True) == 0
    manifest_path = (repo / ".agents" / ".multiagent-kit-manifest.json").resolve()

    real_unlink = pathlib.Path.unlink
    fail_once = True

    def _fail_manifest_unlink_once(self: pathlib.Path, missing_ok: bool = False) -> None:
        nonlocal fail_once
        if fail_once and self.resolve() == manifest_path:
            fail_once = False
            raise PermissionError("manifest locked by editor")
        real_unlink(self, missing_ok=missing_ok)

    monkeypatch.setattr(pathlib.Path, "unlink", _fail_manifest_unlink_once)

    with pytest.raises((PermissionError, inst_mod.InstallError)):
        inst_mod.uninstall_kit(repo)

    # Second call (retry after editor closes manifest) must succeed cleanly!
    assert inst_mod.uninstall_kit(repo) == 0
    assert not manifest_path.exists()
    assert not (plugins_dir / ".multiagent-kit-plugin-owners.json").exists()


def test_install_fails_before_writing_when_git_missing_on_git_checkout(
    tmp_path: pathlib.Path,
) -> None:
    repo = _init_clean_git(_make_repo(tmp_path / "git_checkout_no_git_exe"))
    py_dir = str(pathlib.Path(PYTHON).parent)
    no_git_env = {k: v for k, v in os.environ.items() if not k.startswith("MULTIAGENT_KIT_")}
    # Keep only Python dir on PATH if git is not in py_dir
    import shutil as _sh

    if _sh.which("git", path=py_dir) is not None:
        empty_dir = tmp_path / "empty_path"
        empty_dir.mkdir()
        no_git_env["PATH"] = str(empty_dir)
    else:
        no_git_env["PATH"] = py_dir

    proc = subprocess.run(
        [PYTHON, "-m", "multiagent_kit.cli", "install", "--target", str(repo)],
        cwd=REPO_ROOT,
        env=no_git_env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode != 0
    assert not (repo / ".agents").exists(), (
        "install wrote files and skipped promised commit when git binary was unavailable!"
    )
