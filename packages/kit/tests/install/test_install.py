"""Tests for `multiagent-kit install` and `multiagent-kit uninstall` (WS-09)."""

from __future__ import annotations

import hashlib
import json
import os
import pathlib
import re
import subprocess
import sys
import tomllib

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
PYTHON = pathlib.Path(sys.executable).as_posix()


def hash_tree(root: pathlib.Path) -> dict[str, str]:
    hashes: dict[str, str] = {}
    if not root.exists():
        return hashes
    for p in sorted(root.rglob("*")):
        if p.is_file():
            rel = p.relative_to(root).as_posix()
            hashes[rel] = hashlib.sha256(p.read_bytes()).hexdigest()
    return hashes


def run_cli(
    *args: str,
    input_text: str | None = None,
    env_extra: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("MULTIAGENT_KIT_")}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    # The output is decoded as UTF-8 below, so the child must write UTF-8 too.
    # On Windows a piped stdout otherwise uses the ANSI code page (cp1252).
    env["PYTHONIOENCODING"] = "utf-8"
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [PYTHON, "-m", "multiagent_kit.cli", *args],
        cwd=REPO_ROOT,
        input=input_text,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=60,
    )


def make_pytest_repo(dest: pathlib.Path, *, git_init: bool = True) -> pathlib.Path:
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "pyproject.toml").write_text(
        '[project]\nname = "sample"\nversion = "0.1.0"\n\n'
        '[tool.pytest.ini_options]\ntestpaths = ["tests"]\n',
        encoding="utf-8",
        newline="\n",
    )
    (dest / "tests").mkdir(exist_ok=True)
    (dest / "tests" / "test_ok.py").write_text(
        "def test_ok() -> None:\n    assert True\n",
        encoding="utf-8",
        newline="\n",
    )
    if git_init:
        subprocess.run(["git", "init", "-q"], cwd=dest, check=True)
        subprocess.run(["git", "add", "-A"], cwd=dest, check=True)
        subprocess.run(
            [
                "git",
                "-c",
                "user.name=Test",
                "-c",
                "user.email=test@example.invalid",
                "commit",
                "-qm",
                "init",
            ],
            cwd=dest,
            check=True,
        )
    return dest


def test_install_workspace_creates_manifest_team_toml_and_gitignore(
    tmp_path: pathlib.Path,
) -> None:
    repo = make_pytest_repo(tmp_path / "repo")
    fake_home = tmp_path / "home"
    settings_path = fake_home / ".gemini" / "antigravity-cli" / "settings.json"

    proc = run_cli(
        "install",
        "--target",
        str(repo),
        env_extra={"MULTIAGENT_KIT_SETTINGS_PATH": str(settings_path)},
    )
    assert proc.returncode == 0, f"STDERR:\n{proc.stderr}\nSTDOUT:\n{proc.stdout}"
    assert not settings_path.exists(), "install must never modify settings.json silently"
    assert "settings.json" in proc.stdout
    assert "command(regex:" in proc.stdout

    manifest_path = repo / ".agents" / ".multiagent-kit-manifest.json"
    assert manifest_path.is_file()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    files_map = manifest["files"]
    assert len(files_map) == 12
    for rel_path, expected_sha in files_map.items():
        installed_file = repo / rel_path
        assert installed_file.is_file(), f"Missing installed file: {rel_path}"
        actual_sha = hashlib.sha256(installed_file.read_bytes()).hexdigest()
        assert actual_sha == expected_sha

    team_toml = tomllib.loads((repo / ".agents" / "team.toml").read_text(encoding="utf-8"))
    assert team_toml["test_cmd"] == "python -m pytest -q"
    assert "tests/**" in team_toml["protected"]
    assert "pytest.mark.skip" in team_toml["forbidden_added"]

    gitignore_lines = [
        ln.strip() for ln in (repo / ".gitignore").read_text(encoding="utf-8").splitlines()
    ]
    assert ".multiagent-kit/" in gitignore_lines

    # Clean git repo stays clean after install so `multiagent-kit run` passes preflight
    git_status = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    )
    assert git_status.stdout.strip() == ""


def test_install_idempotency_second_run_changes_nothing(tmp_path: pathlib.Path) -> None:
    repo = make_pytest_repo(tmp_path / "idem_repo")
    first = run_cli("install", "--target", str(repo))
    assert first.returncode == 0, first.stderr

    before_second = hash_tree(repo)
    second = run_cli("install", "--target", str(repo))
    assert second.returncode == 0, second.stderr
    after_second = hash_tree(repo)

    assert before_second == after_second
    lower_out = second.stdout.lower()
    assert "nothing changed" in lower_out or "already installed" in lower_out


def test_install_refuses_modified_file_without_force_and_allows_with_force(
    tmp_path: pathlib.Path,
) -> None:
    repo = make_pytest_repo(tmp_path / "mod_repo")
    first = run_cli("install", "--target", str(repo))
    assert first.returncode == 0, first.stderr

    rules_file = repo / ".agents" / "rules" / "AGENTS.md"
    custom_text = "# Custom modified rule\n"
    rules_file.write_text(custom_text, encoding="utf-8")

    refused = run_cli("install", "--target", str(repo))
    assert refused.returncode != 0
    assert rules_file.read_text(encoding="utf-8") == custom_text

    forced = run_cli("install", "--target", str(repo), "--force")
    assert forced.returncode == 0, forced.stderr
    assert rules_file.read_text(encoding="utf-8") != custom_text


def test_uninstall_removes_exact_manifest_files_preserving_team_toml_and_records(
    tmp_path: pathlib.Path,
) -> None:
    repo = make_pytest_repo(tmp_path / "uninst_repo", git_init=False)
    inst = run_cli("install", "--target", str(repo))
    assert inst.returncode == 0, inst.stderr

    manifest_path = repo / ".agents" / ".multiagent-kit-manifest.json"
    manifest_files = list(json.loads(manifest_path.read_text(encoding="utf-8"))["files"].keys())
    assert len(manifest_files) == 12

    # Add a run record and a custom non-manifest file in .agents/
    rec_file = repo / ".multiagent-kit" / "runs" / "20261130-000000-abcd" / "record.json"
    rec_file.parent.mkdir(parents=True, exist_ok=True)
    rec_file.write_text('{"status": "passed"}\n', encoding="utf-8")
    user_note = repo / ".agents" / "NOTES.md"
    user_note.write_text("keep me\n", encoding="utf-8")

    uninst = run_cli("uninstall", "--target", str(repo))
    assert uninst.returncode == 0, uninst.stderr

    for rel in manifest_files:
        assert not (repo / rel).exists(), f"Manifest file was not removed: {rel}"
    assert not manifest_path.exists()

    # Non-manifest files preserved without --all
    assert (repo / ".agents" / "team.toml").is_file()
    assert rec_file.is_file()
    assert user_note.is_file()
    assert (repo / ".gitignore").is_file()

    # Re-install and test `uninstall --all`
    reinst = run_cli("install", "--target", str(repo))
    assert reinst.returncode == 0, reinst.stderr
    uninst_all = run_cli("uninstall", "--target", str(repo), "--all")
    assert uninst_all.returncode == 0, uninst_all.stderr
    assert not (repo / ".agents" / "team.toml").exists()
    assert not (repo / ".multiagent-kit").exists()
    assert user_note.is_file()


def test_install_dry_run_changes_nothing_and_ends_with_banner(
    tmp_path: pathlib.Path,
) -> None:
    repo = make_pytest_repo(tmp_path / "dry_repo")
    before = hash_tree(repo)

    proc = run_cli("install", "--target", str(repo), "--dry-run")
    assert proc.returncode == 0, proc.stderr
    after = hash_tree(repo)

    assert before == after
    non_empty = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
    assert non_empty[-1] == "DRY RUN — nothing changed"
    assert "installed" not in non_empty[-1].lower()


def test_install_apply_permissions_requires_interactive_confirmation_and_matches_doc(
    tmp_path: pathlib.Path,
    monkeypatch: object,
) -> None:
    import io

    import pytest

    from multiagent_kit.install import D3_PERMISSIONS, install_kit

    mp = monkeypatch
    assert isinstance(mp, pytest.MonkeyPatch)

    class FakeTTY(io.StringIO):
        def isatty(self) -> bool:
            return True

    doc_text = (REPO_ROOT / "docs" / "PERMISSIONS.md").read_text(encoding="utf-8")
    m = re.search(r"```json\s*(\{[\s\S]*?\})\s*```", doc_text)
    assert m is not None
    doc_perms = json.loads(m.group(1))["permissions"]
    assert D3_PERMISSIONS == doc_perms

    repo = make_pytest_repo(tmp_path / "perm_repo", git_init=False)
    settings_path = tmp_path / "settings.json"
    original_settings = {"colorScheme": "dark", "permissions": {"allow": ["command(node)"]}}
    settings_path.write_text(json.dumps(original_settings), encoding="utf-8")

    # Non-TTY redirected stdin ('y\n') must be rejected and leave settings.json untouched
    piped = run_cli(
        "install",
        "--target",
        str(repo),
        "--apply-permissions",
        input_text="y\n",
        env_extra={"MULTIAGENT_KIT_SETTINGS_PATH": str(settings_path)},
    )
    assert piped.returncode != 0
    assert json.loads(settings_path.read_text(encoding="utf-8")) == original_settings

    mp.setenv("MULTIAGENT_KIT_SETTINGS_PATH", str(settings_path))

    # Interactive TTY declined confirmation ('n') leaves settings.json untouched
    mp.setattr(sys, "stdin", FakeTTY("n\n"))
    rc_declined = install_kit(repo, apply_permissions=True)
    assert rc_declined == 0
    assert json.loads(settings_path.read_text(encoding="utf-8")) == original_settings

    # Interactive TTY accepted confirmation ('y') backs up settings.json and merges D3 rules
    mp.setattr(sys, "stdin", FakeTTY("y\n"))
    rc_accepted = install_kit(repo, apply_permissions=True)
    assert rc_accepted == 0
    updated = json.loads(settings_path.read_text(encoding="utf-8"))
    assert updated["colorScheme"] == "dark"
    assert "command(node)" in updated["permissions"]["allow"]
    for r in D3_PERMISSIONS["allow"]:
        assert r in updated["permissions"]["allow"]
    assert updated["permissions"]["deny"] == D3_PERMISSIONS["deny"]
    backup_files = list(tmp_path.glob("settings.json.bak*"))
    assert backup_files, "Expected settings.json backup file to be created"
    assert json.loads(backup_files[0].read_text(encoding="utf-8")) == original_settings


def test_install_plugin_mode_restores_config_json_if_plugin_cmd_corrupts_it(
    tmp_path: pathlib.Path,
) -> None:
    repo = make_pytest_repo(tmp_path / "plugin_repo", git_init=False)
    config_json = tmp_path / "config.json"
    good_bytes = b'{"plugins": {}}\n'
    config_json.write_bytes(good_bytes)
    ran_marker = tmp_path / "plugin_install_ran.txt"

    fake_agy = tmp_path / "fake_agy.py"
    fake_agy.write_text(
        f"import pathlib, sys\n"
        f"if '--version' in sys.argv:\n"
        f"    print('1.5.20'); sys.exit(0)\n"
        f"if 'validate' in sys.argv:\n"
        f"    sys.exit(0)\n"
        f"if 'install' in sys.argv:\n"
        f"    pathlib.Path(r'{ran_marker}').write_text('ran', encoding='utf-8')\n"
        f"    pathlib.Path(r'{config_json}').write_bytes(b'')\n"
        f"    sys.exit(0)\n"
        f"sys.exit(0)\n",
        encoding="utf-8",
    )

    proc = run_cli(
        "install",
        "--target",
        str(repo),
        "--mode",
        "plugin",
        env_extra={
            "MULTIAGENT_KIT_AGY": json.dumps([PYTHON, str(fake_agy)]),
            "MULTIAGENT_KIT_CONFIG_JSON_PATH": str(config_json),
        },
    )
    assert ran_marker.is_file()
    assert proc.returncode != 0
    assert config_json.read_bytes() == good_bytes


def test_install_fails_without_test_cmd_when_repo_has_no_pytest_config(
    tmp_path: pathlib.Path,
) -> None:
    bare = tmp_path / "bare_repo"
    bare.mkdir()
    (bare / "README.md").write_text("# Bare\n", encoding="utf-8")

    proc = run_cli("install", "--target", str(bare))
    assert proc.returncode != 0
    assert "test-cmd" in (proc.stdout + proc.stderr).lower()
