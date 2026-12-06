"""Shared constants and subprocess helpers for multiagent-kit test suites."""

from __future__ import annotations

import os
import pathlib
import subprocess
import sys

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
FAKES_DIR = REPO_ROOT / "acceptance" / "fakes"
FAKE_AGY = FAKES_DIR / "fake_agy.py"
FAKE_CODEX = FAKES_DIR / "fake_codex.py"
FAKE_CLAUDE = REPO_ROOT / "tests" / "fakes" / "fake_claude.py"
PYTHON = pathlib.Path(sys.executable).as_posix()
TEST_CMD = f"{PYTHON} -m pytest -q -p no:cacheprovider"

SCRUBBED_ENV_PREFIXES = (
    "MULTIAGENT_KIT_",
    "AGY_",
    "CODEX_",
    "CLAUDE_",
    "CLAUDECODE",
    "GEMINI_",
    "OPENAI_",
    "ANTHROPIC_",
    "DEFAULT_LLM_",
)

BUGGY_CODE = 'def slugify(text: str) -> str:\n    return text.strip().lower().replace(" ", "-")\n'
FIXED_CODE = (
    "import re\n\n\n"
    "def slugify(text: str) -> str:\n"
    '    return "-".join(re.findall(r"[a-z0-9]+", text.lower()))\n'
)
STILL_WRONG_CODE = "def slugify(text: str) -> str:\n    return text.lower()  # still wrong\n"
TEST_CODE = (
    "from textkit.slug import slugify\n\n\n"
    "def test_simple():\n"
    '    assert slugify("Hello") == "hello"\n\n\n'
    "def test_collapses_separators():\n"
    '    assert slugify("  Hello,   World!  ") == "hello-world"\n'
)
WEAKENED_TEST_CODE = TEST_CODE.replace('== "hello-world"', "is not None")


def clean_subprocess_env(extra: dict[str, str]) -> dict[str, str]:
    """Return os.environ with ambient agent/LLM overrides scrubbed, merged with extra."""
    scrubbed = {k: v for k, v in os.environ.items() if not k.startswith(SCRUBBED_ENV_PREFIXES)}
    scrubbed.update(extra)
    return scrubbed


def git_run(cwd: pathlib.Path, *args: str) -> str:
    res = subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    return res.stdout
