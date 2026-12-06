from __future__ import annotations

import pathlib
import shutil

from multiagent_kit.worktree import run_git

VALID_FIXTURE_VARIANTS: tuple[str, ...] = ("fix", "green")
TEMPLATE_DIR: pathlib.Path = pathlib.Path(__file__).resolve().parent / "fixtures" / "demo_repo"

GREEN_SLUGIFY_SOURCE: str = '''from __future__ import annotations

import re


def slugify(text: str) -> str:
    """Convert text into a lowercase hyphen-separated slug."""
    lowered = text.lower()
    collapsed = re.sub(r"[^a-z0-9]+", "-", lowered)
    return collapsed.strip("-")
'''

DEMO_PYPROJECT_TOML: str = """[project]
name = "textkit"
version = "0.1.0"
requires-python = ">=3.12"

[tool.pytest.ini_options]
pythonpath = ["."]
testpaths = ["tests"]
"""

DEMO_TEAM_TOML: str = """test_cmd = "python -m pytest -q"
protected = [
    ".agents/**",
    "tests/**",
    "**/test_*.py",
    "**/*_test.py",
    "**/conftest.py",
    ".github/**",
    "pytest.ini",
    "tox.ini",
    "setup.cfg",
    "ruff.toml",
    ".ruff.toml",
    "mypy.ini",
]
"""

REQUIRED_FIXTURE_FILES: tuple[str, ...] = (
    "pyproject.toml",
    ".agents/team.toml",
    "textkit/__init__.py",
    "textkit/slugify.py",
    "tests/test_slugify.py",
)


def create_fixture(target_dir: pathlib.Path, variant: str = "fix") -> pathlib.Path:
    if variant not in VALID_FIXTURE_VARIANTS:
        raise ValueError(
            f"Unsupported fixture variant '{variant}'; must be one of {VALID_FIXTURE_VARIANTS}"
        )
    if not TEMPLATE_DIR.is_dir():
        raise FileNotFoundError(f"Fixture template directory not found: {TEMPLATE_DIR}")

    dest = target_dir.resolve()
    if dest.exists():
        if not dest.is_dir():
            raise FileExistsError(f"Target path exists and is not a directory: {dest}")
        if any(dest.iterdir()):
            raise FileExistsError(f"Target directory already exists and is not empty: {dest}")
    else:
        dest.mkdir(parents=True, exist_ok=True)

    shutil.copytree(
        TEMPLATE_DIR,
        dest,
        dirs_exist_ok=True,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".pytest_cache"),
    )

    pyproject_file = dest / "pyproject.toml"
    if not pyproject_file.is_file():
        pyproject_file.write_text(DEMO_PYPROJECT_TOML, encoding="utf-8", newline="\n")

    team_toml_file = dest / ".agents" / "team.toml"
    if not team_toml_file.is_file():
        team_toml_file.parent.mkdir(parents=True, exist_ok=True)
        team_toml_file.write_text(DEMO_TEAM_TOML, encoding="utf-8", newline="\n")

    if variant == "green":
        (dest / "textkit" / "slugify.py").write_text(
            GREEN_SLUGIFY_SOURCE, encoding="utf-8", newline="\n"
        )

    for rel_path in REQUIRED_FIXTURE_FILES:
        if not (dest / rel_path).is_file():
            raise FileNotFoundError(
                f"Created fixture is missing required file '{rel_path}' in {dest}"
            )

    init_res = run_git(dest, "init", "-q", "-b", "main", check=False)
    if init_res.returncode != 0:
        run_git(dest, "init", "-q", check=True)
    run_git(dest, "add", "-A", check=True)
    run_git(
        dest,
        "-c",
        "user.email=fixture@multiagent-kit.invalid",
        "-c",
        "user.name=MultiAgent Kit",
        "commit",
        "-qm",
        f"Initial demo_repo fixture ({variant})",
        check=True,
    )
    return dest
