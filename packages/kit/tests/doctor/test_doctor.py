"""Tests for `multiagent-kit doctor` (WS-09)."""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
PYTHON = pathlib.Path(sys.executable).as_posix()
PYTHON_DIR = str(pathlib.Path(sys.executable).parent)


def make_fake_tool(dest: pathlib.Path, body: str) -> list[str]:
    dest.write_text(body, encoding="utf-8")
    return [PYTHON, str(dest)]


def setup_healthy_env(tmp_path: pathlib.Path) -> tuple[pathlib.Path, dict[str, str]]:
    from multiagent_kit.install import D3_PERMISSIONS

    repo = tmp_path / "repo"
    repo.mkdir(parents=True, exist_ok=True)
    (repo / "pyproject.toml").write_text(
        '[project]\nname = "demo"\nversion = "0.1.0"\n\n'
        '[tool.pytest.ini_options]\ntestpaths = ["tests"]\n',
        encoding="utf-8",
        newline="\n",
    )
    (repo / "tests").mkdir(exist_ok=True)
    (repo / "tests" / "test_ok.py").write_text(
        "def test_ok() -> None:\n    assert True\n",
        encoding="utf-8",
        newline="\n",
    )

    inst = subprocess.run(
        [PYTHON, "-m", "multiagent_kit.cli", "install", "--target", str(repo)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert inst.returncode == 0, inst.stderr

    fake_agy = tmp_path / "fake_agy.py"
    fake_agy.write_text(
        "import sys\n"
        "if '--version' in sys.argv:\n"
        "    print('1.5.20')\n"
        "    sys.exit(0)\n"
        "sys.exit(1)\n",
        encoding="utf-8",
    )
    fake_codex = tmp_path / "fake_codex.py"
    fake_codex.write_text(
        "import sys\n"
        "if '--version' in sys.argv:\n"
        "    print('codex-cli 0.171.0')\n"
        "    sys.exit(0)\n"
        "if 'login' in sys.argv and 'status' in sys.argv:\n"
        "    print('Logged in using ChatGPT')\n"
        "    sys.exit(0)\n"
        "sys.exit(1)\n",
        encoding="utf-8",
    )

    settings_path = tmp_path / "settings.json"
    settings_path.write_text(
        json.dumps({"permissions": D3_PERMISSIONS}, indent=2),
        encoding="utf-8",
    )
    config_json = tmp_path / "config.json"
    config_json.write_text('{"plugins": {}}\n', encoding="utf-8")

    git_dir = str(pathlib.Path(_which_git()).parent)
    env = {k: v for k, v in os.environ.items() if not k.startswith("MULTIAGENT_KIT_")}
    env.update(
        {
            "PATH": os.pathsep.join([PYTHON_DIR, git_dir]),
            "MULTIAGENT_KIT_AGY": json.dumps([PYTHON, str(fake_agy)]),
            "MULTIAGENT_KIT_CODEX": json.dumps([PYTHON, str(fake_codex)]),
            "MULTIAGENT_KIT_SETTINGS_PATH": str(settings_path),
            "MULTIAGENT_KIT_CONFIG_JSON_PATH": str(config_json),
            "PYTHONDONTWRITEBYTECODE": "1",
        }
    )
    return repo, env


def _which_git() -> str:
    import shutil

    found = shutil.which("git")
    assert found is not None
    return found


def run_doctor(
    repo: pathlib.Path, env: dict[str, str], *extra_args: str
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [PYTHON, "-m", "multiagent_kit.cli", "doctor", "--repo", str(repo), *extra_args],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=60,
    )


def test_doctor_valid_environment_exits_0_and_supports_json(
    tmp_path: pathlib.Path,
) -> None:
    repo, env = setup_healthy_env(tmp_path)
    proc = run_doctor(repo, env)
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "FAIL" not in proc.stdout
    assert "WARN" in proc.stdout  # Check 4: no quota-free agy sign-in check
    assert "no quota-free check available" in proc.stdout
    masked = proc.stdout.replace(str(tmp_path), "<tmp>")
    for banned in ("A+", "production-ready", "healthy", "excellent"):
        assert banned.lower() not in masked.lower()

    json_proc = run_doctor(repo, env, "--json")
    assert json_proc.returncode == 0
    payload = json.loads(json_proc.stdout.strip().splitlines()[-1])
    assert payload["ok"] is True
    assert len(payload["checks"]) == 10
    statuses = {c["id"]: c["status"] for c in payload["checks"]}
    assert statuses["agy_auth"] == "WARN"
    assert all(v in ("PASS", "WARN") for v in statuses.values())


def test_doctor_broken_environment_missing_agy_fails_exit_1(
    tmp_path: pathlib.Path,
) -> None:
    repo, env = setup_healthy_env(tmp_path)
    env.pop("MULTIAGENT_KIT_AGY", None)
    # PATH has only PYTHON_DIR and git_dir, no agy
    proc = run_doctor(repo, env)
    assert proc.returncode == 1
    assert "FAIL" in proc.stdout
    assert "agy" in proc.stdout.lower()


def test_doctor_old_agy_version_fails_exit_1(tmp_path: pathlib.Path) -> None:
    repo, env = setup_healthy_env(tmp_path)
    old_agy = tmp_path / "old_agy.py"
    old_agy.write_text(
        "import sys\nprint('1.2.0')\nsys.exit(0)\n",
        encoding="utf-8",
    )
    env["MULTIAGENT_KIT_AGY"] = json.dumps([PYTHON, str(old_agy)])

    proc = run_doctor(repo, env)
    assert proc.returncode == 1
    assert "FAIL" in proc.stdout
    assert "1.2.0" in proc.stdout


def test_doctor_missing_codex_fails_unless_review_disabled_in_team_toml(
    tmp_path: pathlib.Path,
) -> None:
    repo, env = setup_healthy_env(tmp_path)
    missing_codex = tmp_path / "does_not_exist_codex.exe"
    env["MULTIAGENT_KIT_CODEX"] = str(missing_codex)

    fail_proc = run_doctor(repo, env)
    assert fail_proc.returncode == 1
    assert "FAIL" in fail_proc.stdout

    # Setting review = "disabled" in team.toml downgrades missing codex to WARN
    team_toml = repo / ".agents" / "team.toml"
    team_toml.write_text(
        team_toml.read_text(encoding="utf-8") + '\nreview = "disabled"\n',
        encoding="utf-8",
    )
    warn_proc = run_doctor(repo, env, "--json")
    assert warn_proc.returncode == 0, warn_proc.stdout
    data = json.loads(warn_proc.stdout.strip().splitlines()[-1])
    codex_check = next(c for c in data["checks"] if c["id"] == "codex")
    assert codex_check["status"] == "WARN"


def test_doctor_detects_auto_approve_turbo_and_always_proceed(
    tmp_path: pathlib.Path,
) -> None:
    repo, env = setup_healthy_env(tmp_path)
    settings_path = pathlib.Path(env["MULTIAGENT_KIT_SETTINGS_PATH"])

    for bad_obj in (
        {"securityPreset": "Turbo"},
        {"policy": "always-proceed"},
        {"flags": ["--dangerously-skip-permissions"]},
    ):
        settings_path.write_text(json.dumps(bad_obj), encoding="utf-8")
        proc = run_doctor(repo, env, "--json")
        assert proc.returncode == 1
        data = json.loads(proc.stdout.strip().splitlines()[-1])
        auto_check = next(c for c in data["checks"] if c["id"] == "no_auto_approve")
        assert auto_check["status"] == "FAIL"


def test_doctor_detects_empty_config_json_and_missing_d3_permissions(
    tmp_path: pathlib.Path,
) -> None:
    repo, env = setup_healthy_env(tmp_path)

    # Missing settings.json -> WARN on permission_profile, still exit 0
    pathlib.Path(env["MULTIAGENT_KIT_SETTINGS_PATH"]).unlink()
    warn_proc = run_doctor(repo, env, "--json")
    assert warn_proc.returncode == 0
    warn_data = json.loads(warn_proc.stdout.strip().splitlines()[-1])
    perm_check = next(c for c in warn_data["checks"] if c["id"] == "permission_profile")
    assert perm_check["status"] == "WARN"

    # Empty 0-byte config.json -> FAIL on config_json, exit 1
    pathlib.Path(env["MULTIAGENT_KIT_CONFIG_JSON_PATH"]).write_bytes(b"")
    fail_proc = run_doctor(repo, env, "--json")
    assert fail_proc.returncode == 1
    fail_data = json.loads(fail_proc.stdout.strip().splitlines()[-1])
    cfg_check = next(c for c in fail_data["checks"] if c["id"] == "config_json")
    assert cfg_check["status"] == "FAIL"


def test_doctor_detects_tampered_manifest_and_windows_store_python_stub(
    tmp_path: pathlib.Path,
) -> None:
    repo, env = setup_healthy_env(tmp_path)

    # Tamper with an installed kit file
    (repo / ".agents" / "rules" / "AGENTS.md").write_text("tampered\n", encoding="utf-8")
    tampered_proc = run_doctor(repo, env, "--json")
    assert tampered_proc.returncode == 1
    tampered_data = json.loads(tampered_proc.stdout.strip().splitlines()[-1])
    kit_check = next(c for c in tampered_data["checks"] if c["id"] == "kit_installed")
    assert kit_check["status"] == "FAIL"

    # Restore kit and test Windows Store python stub (exit 9009) in hooks.json
    subprocess.run(
        [PYTHON, "-m", "multiagent_kit.cli", "install", "--target", str(repo), "--force"],
        cwd=REPO_ROOT,
        check=True,
        capture_output=True,
    )
    stub_dir = tmp_path / "stub_bin"
    stub_dir.mkdir()
    stub_script = stub_dir / ("python.bat" if os.name == "nt" else "python")
    if os.name == "nt":
        stub_script.write_text(
            "@echo Python was not found; run without arguments to install "
            "from the Microsoft Store 1>&2\r\n@exit /b 9009\r\n",
            encoding="utf-8",
        )
    else:
        stub_script.write_text("#!/bin/sh\nexit 9009\n", encoding="utf-8")
        stub_script.chmod(0o755)

    stub_env = dict(env)
    stub_env["PATH"] = os.pathsep.join([str(stub_dir), str(pathlib.Path(_which_git()).parent)])
    stub_proc = run_doctor(repo, stub_env, "--json")
    assert stub_proc.returncode == 1
    stub_data = json.loads(stub_proc.stdout.strip().splitlines()[-1])
    py_check = next(c for c in stub_data["checks"] if c["id"] == "hook_python")
    assert py_check["status"] == "FAIL"
