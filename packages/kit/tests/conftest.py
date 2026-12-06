"""Root pytest configuration enforcing environment and filesystem isolation."""

from __future__ import annotations

import os
import pathlib
import re

import pytest

_SCRUB_ENV_RE = re.compile(
    r"^(MULTIAGENT_KIT_|AGY_|CODEX_|CLAUDE_|CLAUDECODE|GEMINI_|OPENAI_|ANTHROPIC_|DEFAULT_LLM_)"
)


def pytest_configure(config: pytest.Config) -> None:
    """Scrub ambient LLM and tool-override variables at session startup."""
    del config
    for key in list(os.environ):
        if _SCRUB_ENV_RE.match(key):
            os.environ.pop(key, None)


@pytest.fixture(autouse=True)
def isolate_ambient_agent_env(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> None:
    """Clear ambient agent env vars and redirect home/config/cwd writes under tmp_path."""
    for key in list(os.environ):
        if _SCRUB_ENV_RE.match(key):
            monkeypatch.delenv(key, raising=False)

    isolated_home = tmp_path / ".isolated_home"
    isolated_home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(isolated_home))
    monkeypatch.setenv("USERPROFILE", str(isolated_home))
    monkeypatch.setenv(
        "MULTIAGENT_KIT_SETTINGS_PATH",
        str(isolated_home / ".gemini" / "antigravity-cli" / "settings.json"),
    )
    monkeypatch.setenv(
        "MULTIAGENT_KIT_CONFIG_JSON_PATH",
        str(isolated_home / ".gemini" / "config" / "config.json"),
    )
    monkeypatch.setenv(
        "MULTIAGENT_KIT_PLUGINS_DIR",
        str(isolated_home / ".gemini" / "config" / "plugins"),
    )
    monkeypatch.chdir(tmp_path)
