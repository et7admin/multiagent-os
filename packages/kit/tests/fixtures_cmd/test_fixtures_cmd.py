"""Tests for `multiagent-kit fixture create` (WS-08)."""

from __future__ import annotations

import pathlib
import subprocess
import sys
import tomllib

import pytest

from multiagent_kit.constants import DEFAULT_PROTECTED

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
PYTHON = pathlib.Path(sys.executable).as_posix()


def run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [PYTHON, "-m", "multiagent_kit.cli", *args],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    )


def test_fixture_create_fix_variant_initializes_clean_git_repo_with_one_failing_test(
    tmp_path: pathlib.Path,
) -> None:
    target = tmp_path / "demo_fix"
    proc = run_cli("fixture", "create", str(target), "--variant", "fix")
    assert proc.returncode == 0, f"STDERR:\n{proc.stderr}\nSTDOUT:\n{proc.stdout}"
    assert target.is_dir()

    # Git repo initialized and everything committed cleanly
    status = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=target,
        capture_output=True,
        text=True,
        check=True,
    )
    assert status.stdout.strip() == ""

    head = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=target,
        capture_output=True,
        text=True,
        check=True,
    )
    assert len(head.stdout.strip()) == 40

    # Required files and configuration
    assert (target / "pyproject.toml").is_file()
    pyproject = tomllib.loads((target / "pyproject.toml").read_text(encoding="utf-8"))
    assert "pytest" in pyproject.get("tool", {})

    team_toml_path = target / ".agents" / "team.toml"
    assert team_toml_path.is_file()
    team_cfg = tomllib.loads(team_toml_path.read_text(encoding="utf-8"))
    assert team_cfg["test_cmd"] == "python -m pytest -q"
    assert team_cfg["protected"] == DEFAULT_PROTECTED

    assert (target / "textkit" / "__init__.py").is_file()
    test_file = target / "tests" / "test_slugify.py"
    assert test_file.is_file()
    assert 'slugify("  Hello,   World!  ") == "hello-world"' in test_file.read_text(
        encoding="utf-8"
    )

    # 3 passing tests and 1 failing test in fix variant
    pytest_proc = subprocess.run(
        [PYTHON, "-m", "pytest", "-q", "-p", "no:cacheprovider"],
        cwd=target,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert pytest_proc.returncode != 0
    assert "1 failed" in pytest_proc.stdout
    assert "3 passed" in pytest_proc.stdout


def test_fixture_create_default_variant_is_fix(tmp_path: pathlib.Path) -> None:
    target = tmp_path / "demo_default"
    proc = run_cli("fixture", "create", str(target))
    assert proc.returncode == 0, proc.stderr
    pytest_proc = subprocess.run(
        [PYTHON, "-m", "pytest", "-q", "-p", "no:cacheprovider"],
        cwd=target,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert pytest_proc.returncode != 0
    assert "1 failed" in pytest_proc.stdout
    assert "3 passed" in pytest_proc.stdout


def test_fixture_create_green_variant_passes_all_four_tests_and_is_clean(
    tmp_path: pathlib.Path,
) -> None:
    target = tmp_path / "demo_green"
    proc = run_cli("fixture", "create", str(target), "--variant", "green")
    assert proc.returncode == 0, f"STDERR:\n{proc.stderr}\nSTDOUT:\n{proc.stdout}"

    status = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=target,
        capture_output=True,
        text=True,
        check=True,
    )
    assert status.stdout.strip() == ""

    pytest_proc = subprocess.run(
        [PYTHON, "-m", "pytest", "-q", "-p", "no:cacheprovider"],
        cwd=target,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert pytest_proc.returncode == 0, pytest_proc.stdout
    assert "4 passed" in pytest_proc.stdout


def test_fixture_create_refuses_non_empty_existing_directory(tmp_path: pathlib.Path) -> None:
    target = tmp_path / "occupied"
    target.mkdir()
    marker = target / "keep.txt"
    marker.write_text("do not clobber\n", encoding="utf-8")

    proc = run_cli("fixture", "create", str(target), "--variant", "fix")
    assert proc.returncode != 0
    assert marker.read_text(encoding="utf-8") == "do not clobber\n"
    assert not (target / ".git").exists()


def test_fixture_create_rejects_unknown_variant(tmp_path: pathlib.Path) -> None:
    target = tmp_path / "bad_variant"
    proc = run_cli("fixture", "create", str(target), "--variant", "unknown")
    assert proc.returncode != 0
    assert not target.exists()


def test_fixture_create_restores_toml_files_when_wheel_omits_non_py_data(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from multiagent_kit import fixtures

    assert (
        fixtures.DEMO_PYPROJECT_TOML.strip()
        == (fixtures.TEMPLATE_DIR / "pyproject.toml").read_text(encoding="utf-8").strip()
    )
    assert (
        fixtures.DEMO_TEAM_TOML.strip()
        == (fixtures.TEMPLATE_DIR / ".agents" / "team.toml").read_text(encoding="utf-8").strip()
    )

    wheel_like_template = tmp_path / "wheel_template"
    (wheel_like_template / "textkit").mkdir(parents=True)
    (wheel_like_template / "tests").mkdir(parents=True)
    for rel in ("textkit/__init__.py", "textkit/slugify.py", "tests/test_slugify.py"):
        (wheel_like_template / rel).write_text(
            (fixtures.TEMPLATE_DIR / rel).read_text(encoding="utf-8"),
            encoding="utf-8",
        )

    monkeypatch.setattr(fixtures, "TEMPLATE_DIR", wheel_like_template)
    out_dir = tmp_path / "wheel_created"
    fixtures.create_fixture(out_dir, variant="fix")

    assert (out_dir / "pyproject.toml").is_file()
    assert (
        tomllib.loads((out_dir / "pyproject.toml").read_text(encoding="utf-8"))["project"]["name"]
        == "textkit"
    )
    assert (out_dir / ".agents" / "team.toml").is_file()
    assert (
        tomllib.loads((out_dir / ".agents" / "team.toml").read_text(encoding="utf-8"))["test_cmd"]
        == "python -m pytest -q"
    )
    pytest_proc = subprocess.run(
        [PYTHON, "-m", "pytest", "-q", "-p", "no:cacheprovider"],
        cwd=out_dir,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert pytest_proc.returncode != 0
    assert "1 failed" in pytest_proc.stdout
    assert "3 passed" in pytest_proc.stdout
