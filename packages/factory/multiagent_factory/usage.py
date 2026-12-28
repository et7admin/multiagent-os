"""What an agent CLI says it ran: the model and the tokens, or an honest "not reported".

Nothing here guesses. A CLI that does not name its model leaves ``model`` as None, and a missing
count stays None instead of becoming zero.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, replace

from multiagent_factory.proc import ProcResult
from multiagent_factory.records import Invocation

_CODEX_RULE = "--------"
_CODEX_TOKENS = re.compile(r"(?:^|\n)tokens used[ \t]*\n[ \t]*(\d[\d,]*)\s*\Z")
_VERSION_SUFFIX = re.compile(r"-(\d{3,}|v\d+|latest)")
_CLAUDE_FAMILIES = frozenset({"fable", "opus", "sonnet", "haiku"})


@dataclass(frozen=True)
class Usage:
    """One call's own account of itself. ``input_tokens`` leaves out cached reads."""

    model: str | None = None
    input_tokens: int | None = None
    cached_input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None
    denied: tuple[str, ...] = ()


def _count(data: Mapping[str, object], *names: str) -> int | None:
    for name in names:
        value = data.get(name)
        if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
            return value
    return None


def usage_from_counts(raw: object, model: str | None = None) -> Usage:
    """Read a token block as ``claude``, ``agy`` or the kit writes it."""
    if not isinstance(raw, dict):
        return Usage(model=model)
    fresh = _count(raw, "input_tokens")
    output = _count(raw, "output_tokens")
    written = _count(raw, "cache_creation_input_tokens")
    if fresh is not None and written is not None:
        fresh += written  # sent and paid for in this call, unlike a cached read
    total = fresh + output if fresh is not None and output is not None else None
    return Usage(
        model=model,
        input_tokens=fresh,
        cached_input_tokens=_count(raw, "cache_read_input_tokens", "cache_read_tokens"),
        output_tokens=output,
        total_tokens=total if total is not None else _count(raw, "total_tokens"),
    )


def _envelope(stdout: str) -> dict[str, object]:
    try:
        data = json.loads(stdout)
    except (json.JSONDecodeError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}


def claude_usage(result: ProcResult) -> Usage:
    """Models come from the envelope's ``modelUsage`` keys (one call can use several)."""
    data = _envelope(result.stdout)
    models = data.get("modelUsage")
    names = ", ".join(str(m) for m in models) if isinstance(models, dict) else ""
    refused = data.get("permission_denials")
    tools = (
        [str(d.get("tool_name", "an action")) for d in refused if isinstance(d, dict)]
        if isinstance(refused, list)
        else []
    )
    usage = usage_from_counts(data.get("usage"), names or None)
    return replace(usage, denied=tuple(dict.fromkeys(tools)))


def agy_usage(result: ProcResult) -> Usage:
    """``agy`` counts tokens but does not name the model it ran."""
    return usage_from_counts(_envelope(result.stdout).get("usage"))


def codex_usage(result: ProcResult) -> Usage:
    """``codex exec`` prints its settings in a header and one total at the end, on stderr."""
    text = result.stderr.replace("\r\n", "\n")
    parts = text.split(f"{_CODEX_RULE}\n", 2)
    # Only the header and the last lines are codex's own words: the rest is agent output.
    _, header, body = parts if len(parts) == 3 else ("", "", "")
    model = next(
        (ln.split(":", 1)[1].strip() for ln in header.splitlines() if ln.startswith("model:")), ""
    )
    footer = _CODEX_TOKENS.search(body)
    total = int(footer.group(1).replace(",", "")) if footer else None
    return Usage(model=model or None, total_tokens=total)


def _plain(model: str) -> str:
    return model.strip().lower().rsplit("/", 1)[-1].split("[", 1)[0].replace(".", "-")


def same_model(asked: str | None, reported: str | None) -> bool | None:
    """Whether a reported model is the one asked for. None means it cannot be told.

    A vendor prefix and a dated or versioned suffix are the same model; another family, number or
    tier is not. ``reported`` may list several models: one match is enough.
    """
    if not asked or not reported:
        return None
    want = _plain(asked)
    got = [_plain(name) for name in reported.split(",")]
    if want in _CLAUDE_FAMILIES:
        return any(want in name.split("-") for name in got)
    if any(name.startswith("claude-") for name in got) and not want.startswith("claude-"):
        return None if "-" not in want else False  # another alias, such as "default"
    return any(
        name == want
        or (name.startswith(want) and _VERSION_SUFFIX.fullmatch(name[len(want) :]) is not None)
        for name in got
    )


def make_invocation(
    usage: Usage,
    *,
    seq: int,
    stage: str,
    worker: str,
    role: str,
    harness: str,
    asked: str | None,
    duration: float,
    exit_code: int,
) -> Invocation:
    """The record of one agent call."""
    return Invocation(
        seq=seq,
        stage=stage,
        worker=worker,
        role=role,
        harness=harness,
        model_asked=asked,
        model_reported=usage.model,
        input_tokens=usage.input_tokens,
        cached_input_tokens=usage.cached_input_tokens,
        output_tokens=usage.output_tokens,
        total_tokens=usage.total_tokens,
        duration=round(duration, 3),
        exit_code=exit_code,
        denied=list(usage.denied),
    )


def wrong_model(call: Invocation) -> bool:
    """True when the CLI named a model that is not the one asked for."""
    return same_model(call.model_asked, call.model_reported) is False


def describe_model(call: Invocation) -> str:
    """The model in words, never presenting the request as a confirmation."""
    asked = call.model_asked
    if call.model_reported is None:
        return f"{asked} (asked for; not confirmed by the CLI)" if asked else "not reported"
    if wrong_model(call):
        return f"{call.model_reported} (asked for {asked})"
    return call.model_reported


def describe_tokens(count: int | None) -> str:
    """``12,345`` or ``not reported``."""
    return f"{count:,}" if count is not None else "not reported"
