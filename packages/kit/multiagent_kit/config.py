from __future__ import annotations

import pathlib
import tomllib
from dataclasses import dataclass, field
from typing import Any

from multiagent_kit.constants import (
    DEFAULT_AGENT,
    DEFAULT_ENGINE,
    DEFAULT_FORBIDDEN_ADDED,
    DEFAULT_GATE_TIMEOUT,
    DEFAULT_MAX_ATTEMPTS,
    DEFAULT_PROTECTED,
    DEFAULT_RETRY_BACKOFF,
    DEFAULT_REVIEWER,
    DEFAULT_TIMEOUT,
    MAX_ATTEMPTS_LIMIT,
    VALID_ENGINES,
    VALID_REVIEWERS,
)

KNOWN_TEAM_TOML_KEYS: frozenset[str] = frozenset(
    {
        "test_cmd",
        "protected",
        "forbidden_added",
        "deny_write",
        "max_attempts",
        "timeout",
        "gate_timeout",
        "retry_backoff",
        "review_timeout",
        "agent",
        "engine",
        "reviewer",
        "review",
    }
)


class ConfigError(Exception):
    """Raised when .agents/team.toml cannot be parsed or contains invalid types."""


def _parse_str_list(data: dict[str, Any], key: str, default: list[str]) -> list[str]:
    if key not in data:
        return list(default)
    val = data[key]
    if not isinstance(val, list) or not all(isinstance(x, str) for x in val):
        raise ConfigError(f"team.toml '{key}' must be a list of strings")
    return list(val)


def _parse_int(data: dict[str, Any], key: str, default: int, *, minimum: int = 1) -> int:
    if key not in data:
        return default
    raw = data[key]
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise ConfigError(f"team.toml '{key}' must be an integer")
    if raw < minimum:
        raise ConfigError(f"team.toml '{key}' must be >= {minimum}")
    return raw


def _parse_float(data: dict[str, Any], key: str, default: float, *, min_val: float = 0.0) -> float:
    if key not in data:
        return default
    raw = data[key]
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise ConfigError(f"team.toml '{key}' must be a number")
    val = float(raw)
    if val < min_val:
        raise ConfigError(f"team.toml '{key}' must be >= {min_val}")
    return val


@dataclass
class RunConfig:
    repo: pathlib.Path
    goal: str
    test_cmd: str | None = None
    max_attempts: int = DEFAULT_MAX_ATTEMPTS
    timeout_s: float = DEFAULT_TIMEOUT
    gate_timeout_s: float = DEFAULT_GATE_TIMEOUT
    retry_backoff_s: float = DEFAULT_RETRY_BACKOFF
    review_timeout_s: float = 600.0
    allow_paths: list[str] = field(default_factory=list)
    agent: str = DEFAULT_AGENT
    engine: str = DEFAULT_ENGINE
    reviewer: str = DEFAULT_REVIEWER
    no_review: bool = False
    json_mode: bool = False
    dry_run: bool = False
    protected: list[str] = field(default_factory=lambda: list(DEFAULT_PROTECTED))
    forbidden_added: list[str] = field(default_factory=lambda: list(DEFAULT_FORBIDDEN_ADDED))
    deny_write: list[str] = field(default_factory=lambda: ["acceptance/**"])

    @classmethod
    def load(
        cls,
        repo: pathlib.Path,
        goal: str,
        test_cmd: str | None = None,
        max_attempts: int | None = None,
        timeout: float | None = None,
        gate_timeout: float | None = None,
        retry_backoff: float | None = None,
        review_timeout: float | None = None,
        allow_paths: list[str] | None = None,
        agent: str | None = None,
        engine: str | None = None,
        reviewer: str | None = None,
        no_review: bool = False,
        json_mode: bool = False,
        dry_run: bool = False,
    ) -> RunConfig:
        team_toml_path = repo / ".agents" / "team.toml"
        toml_data: dict[str, Any] = {}
        if team_toml_path.is_file():
            try:
                toml_data = tomllib.loads(team_toml_path.read_text(encoding="utf-8"))
            except Exception as exc:
                raise ConfigError(
                    f"Invalid repository configuration in {team_toml_path}: {exc}"
                ) from exc

        unknown_keys = sorted(set(toml_data.keys()) - KNOWN_TEAM_TOML_KEYS)
        if unknown_keys:
            raise ConfigError(
                f"Unknown key(s) in team.toml: {', '.join(unknown_keys)} "
                f"(allowed: {', '.join(sorted(KNOWN_TEAM_TOML_KEYS))})"
            )

        effective_no_review = no_review
        if "review" in toml_data:
            raw_review = toml_data["review"]
            if isinstance(raw_review, bool):
                if not raw_review:
                    effective_no_review = True
            elif isinstance(raw_review, str) and raw_review.strip().lower() in (
                "enabled",
                "disabled",
            ):
                if raw_review.strip().lower() == "disabled":
                    effective_no_review = True
            else:
                raise ConfigError("team.toml 'review' must be 'enabled' or 'disabled'")

        if "test_cmd" in toml_data and not isinstance(toml_data["test_cmd"], str):
            raise ConfigError("team.toml 'test_cmd' must be a string")
        if "agent" in toml_data and not isinstance(toml_data["agent"], str):
            raise ConfigError("team.toml 'agent' must be a string")
        if "engine" in toml_data:
            if not isinstance(toml_data["engine"], str) or toml_data["engine"] not in VALID_ENGINES:
                raise ConfigError(f"team.toml 'engine' must be one of {VALID_ENGINES}")
        if "reviewer" in toml_data:
            if (
                not isinstance(toml_data["reviewer"], str)
                or toml_data["reviewer"] not in VALID_REVIEWERS
            ):
                raise ConfigError(f"team.toml 'reviewer' must be one of {VALID_REVIEWERS}")

        resolved_engine = engine if engine is not None else toml_data.get("engine", DEFAULT_ENGINE)
        if resolved_engine not in VALID_ENGINES:
            raise ConfigError(f"engine must be one of {VALID_ENGINES}, got '{resolved_engine}'")

        resolved_reviewer = (
            reviewer if reviewer is not None else toml_data.get("reviewer", DEFAULT_REVIEWER)
        )
        if resolved_reviewer not in VALID_REVIEWERS:
            raise ConfigError(
                f"reviewer must be one of {VALID_REVIEWERS}, got '{resolved_reviewer}'"
            )

        if (
            resolved_engine == "claude"
            and not effective_no_review
            and resolved_reviewer == "claude"
        ):
            raise ConfigError(
                "Cross-family review required: engine 'claude' cannot use reviewer 'claude' "
                "alone; use --reviewer codex, --reviewer both, or --no-review."
            )

        resolved_test_cmd = test_cmd if test_cmd is not None else toml_data.get("test_cmd")
        toml_max = _parse_int(toml_data, "max_attempts", DEFAULT_MAX_ATTEMPTS, minimum=1)
        resolved_max_attempts = max_attempts if max_attempts is not None else toml_max
        if resolved_max_attempts < 1 or resolved_max_attempts > MAX_ATTEMPTS_LIMIT:
            raise ConfigError(f"max_attempts must be between 1 and {MAX_ATTEMPTS_LIMIT}")

        toml_timeout = _parse_float(toml_data, "timeout", DEFAULT_TIMEOUT, min_val=0.1)
        resolved_timeout = timeout if timeout is not None else toml_timeout
        if resolved_timeout <= 0:
            raise ConfigError("timeout must be > 0")

        toml_gate_timeout = _parse_float(
            toml_data, "gate_timeout", DEFAULT_GATE_TIMEOUT, min_val=0.1
        )
        resolved_gate_timeout = gate_timeout if gate_timeout is not None else toml_gate_timeout
        if resolved_gate_timeout <= 0:
            raise ConfigError("gate_timeout must be > 0")

        toml_backoff = _parse_float(toml_data, "retry_backoff", DEFAULT_RETRY_BACKOFF, min_val=0.0)
        resolved_retry_backoff = retry_backoff if retry_backoff is not None else toml_backoff
        if resolved_retry_backoff < 0:
            raise ConfigError("retry_backoff must be >= 0")

        toml_rev_timeout = _parse_float(toml_data, "review_timeout", 600.0, min_val=0.1)
        resolved_review_timeout = review_timeout if review_timeout is not None else toml_rev_timeout
        if resolved_review_timeout <= 0:
            raise ConfigError("review_timeout must be > 0")

        resolved_agent = agent if agent is not None else toml_data.get("agent", DEFAULT_AGENT)
        protected = _parse_str_list(toml_data, "protected", DEFAULT_PROTECTED)
        forbidden_added = _parse_str_list(toml_data, "forbidden_added", DEFAULT_FORBIDDEN_ADDED)
        deny_write = _parse_str_list(toml_data, "deny_write", ["acceptance/**"])

        return cls(
            repo=repo.resolve(),
            goal=goal,
            test_cmd=resolved_test_cmd,
            max_attempts=resolved_max_attempts,
            timeout_s=resolved_timeout,
            gate_timeout_s=resolved_gate_timeout,
            retry_backoff_s=resolved_retry_backoff,
            review_timeout_s=resolved_review_timeout,
            allow_paths=list(allow_paths or []),
            agent=resolved_agent,
            engine=resolved_engine,
            reviewer=resolved_reviewer,
            no_review=effective_no_review,
            json_mode=json_mode,
            dry_run=dry_run,
            protected=protected,
            forbidden_added=forbidden_added,
            deny_write=deny_write,
        )
