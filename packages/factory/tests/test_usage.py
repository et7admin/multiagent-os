from __future__ import annotations

import json

import pytest

from multiagent_factory.harness import AgyHarness, ClaudeHarness, CodexHarness
from multiagent_factory.proc import ProcResult
from multiagent_factory.records import Invocation
from multiagent_factory.usage import (
    Usage,
    claude_usage,
    describe_model,
    same_model,
    usage_from_counts,
)

CODEX_STDERR = """WARNING: something first
OpenAI Codex v0.179.0
--------
workdir: C:\\work
model: gpt-6.2-sol
sandbox: read-only
--------
user
model: gpt-99-invented
tokens used
7
codex
done
tokens used
31,292
"""


def done(stdout: str = "", stderr: str = "") -> ProcResult:
    return ProcResult(0, stdout, stderr, 1.0)


def test_codex_reads_only_its_header_and_the_last_total() -> None:
    assert CodexHarness().usage(done(stderr=CODEX_STDERR)) == Usage(
        model="gpt-6.2-sol", total_tokens=31292
    )
    assert CodexHarness().usage(done(stderr=CODEX_STDERR.replace("\n", "\r\n"))).model
    # Without a header, a line an agent printed must not be taken for the model.
    assert CodexHarness().usage(done(stderr="model: gpt-99-invented\n")) == Usage()


def test_claude_reads_models_and_counts_cache_writes_as_input() -> None:
    envelope = {
        "modelUsage": {"claude-opus-5-5": {}, "claude-haiku-5-5": {}},
        "usage": {
            "input_tokens": 10,
            "cache_creation_input_tokens": 90,
            "cache_read_input_tokens": 500,
            "output_tokens": 20,
        },
    }
    assert ClaudeHarness().usage(done(json.dumps(envelope))) == Usage(
        "claude-opus-5-5, claude-haiku-5-5", 100, 500, 20, 120
    )


def test_agy_reports_tokens_but_never_a_model() -> None:
    usage = {
        "input_tokens": 33315,
        "output_tokens": 12884,
        "thinking_tokens": 11421,
        "cache_read_tokens": 90490,
        "total_tokens": 46199,
    }
    assert AgyHarness().usage(done(json.dumps({"usage": usage}))) == Usage(
        None, 33315, 90490, 12884, 46199
    )


@pytest.mark.parametrize("harness", [ClaudeHarness(), CodexHarness(), AgyHarness()])
@pytest.mark.parametrize("text", ["", "not json", "[1]", '{"usage": 3, "modelUsage": []}'])
def test_unreadable_output_is_unknown_not_zero(harness: ClaudeHarness, text: str) -> None:
    assert harness.usage(done(text, text)) == Usage()


def test_bad_counts_are_ignored() -> None:
    assert usage_from_counts({"input_tokens": True, "output_tokens": -4}) == Usage()


@pytest.mark.parametrize(
    ("asked", "reported", "expected"),
    [
        ("gpt-6.2-sol", "gpt-6.2-sol", True),
        ("claude-haiku-4.5", "anthropic/claude-haiku-4-5-20251001", True),
        ("opus", "claude-haiku-5-5, claude-opus-5-5", True),
        ("opus[1m]", "claude-opus-5-5", True),
        ("sonnet", "claude-opus-5-5", False),
        ("claude-opus-5-5", "claude-opus-5", False),
        ("claude-opus-5", "claude-opus-5-5", False),
        ("gemini-3-flash", "gemini-3-flash-lite", False),
        ("default", "claude-opus-5-5", None),
        (None, "gpt-6.2-sol", None),
        ("gemini-4-neon-high", None, None),
    ],
)
def test_same_model(asked: str | None, reported: str | None, expected: bool | None) -> None:
    assert same_model(asked, reported) is expected


def test_describe_model_never_presents_the_request_as_confirmed() -> None:
    call = Invocation(1, "review", "reviewer", "review", "agy", "gemini-4-neon-high")
    assert "not confirmed" in describe_model(call)
    call.model_reported = "gemini-1"
    assert describe_model(call) == "gemini-1 (asked for gemini-4-neon-high)"


@pytest.mark.parametrize("tail", ["tokens used\n,\n", "tokens used\n7\nthen it crashed\n"])
def test_codex_text_that_only_looks_like_the_footer_is_ignored(tail: str) -> None:
    head = CODEX_STDERR.split("user\n")[0]
    assert CodexHarness().usage(done(stderr=head + tail)).total_tokens is None


def test_tools_that_claude_was_refused_are_recorded() -> None:
    refused = [{"tool_name": "Bash"}, {"tool_name": "Write"}, {"tool_name": "Bash"}]
    said = json.dumps({"result": "", "permission_denials": refused})
    assert claude_usage(done(said)).denied == ("Bash", "Write")
    assert claude_usage(done(json.dumps({"permission_denials": None}))).denied == ()
