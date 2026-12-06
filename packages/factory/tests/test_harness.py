from __future__ import annotations

import json
from pathlib import Path

import pytest

from multiagent_factory.harness import (
    AgyHarness,
    ClaudeHarness,
    CodexHarness,
    HarnessError,
    OutputInvalid,
    default_harness_factory,
    last_json_object,
)
from multiagent_factory.proc import ProcResult
from tests.fakes import ScriptedRunner


def result(stdout: str, code: int = 0) -> ProcResult:
    return ProcResult(exit_code=code, stdout=stdout, stderr="", duration=0.1)


def which_for(*names: str):  # type: ignore[no-untyped-def]
    return lambda name: f"/bin/{name}" if name in names else None


SCHEMA = {"type": "object", "properties": {"route": {"type": "string"}}}


def test_last_json_object_cases() -> None:
    assert last_json_object('noise {"a": 1} more {"b": {"c": 2}} tail') == {"b": {"c": 2}}
    assert last_json_object('```json\n{"a": 1}\n```') == {"a": 1}
    assert last_json_object("no json here") is None
    assert last_json_object("{broken") is None
    assert last_json_object('[1, 2] {"x": 1}') == {"x": 1}


def test_claude_read_only_argv(tmp_path: Path) -> None:
    runner = ScriptedRunner([result("{}")])
    harness = ClaudeHarness(runner=runner, which=which_for("claude"))
    harness.invoke("PROMPT", cwd=tmp_path, timeout=30, schema=SCHEMA, model="haiku")
    call = runner.calls[0]
    argv = call["argv"]
    assert argv[0] == "/bin/claude"
    assert argv[1:4] == ["-p", "--output-format", "json"]
    assert argv[argv.index("--json-schema") + 1] == json.dumps(SCHEMA, separators=(",", ":"))
    assert argv[argv.index("--permission-mode") + 1] == "acceptEdits"
    assert "--no-session-persistence" in argv
    assert argv[argv.index("--model") + 1] == "haiku"
    assert argv[argv.index("--tools") + 1] == "Read,Glob,Grep"
    assert call["input"] == "PROMPT"
    assert call["cwd"] == tmp_path and call["timeout"] == 30
    assert "PROMPT" not in argv


def test_claude_writable_has_no_tool_restriction(tmp_path: Path) -> None:
    runner = ScriptedRunner([result("{}")])
    ClaudeHarness(runner=runner, which=which_for("claude")).invoke(
        "p", cwd=tmp_path, timeout=5, schema=None, model=None, writable=True
    )
    argv = runner.calls[0]["argv"]
    assert "--tools" not in argv and "--json-schema" not in argv and "--model" not in argv


def test_claude_extract_envelope_variants() -> None:
    h = ClaudeHarness(which=which_for("claude"))
    assert h.extract(
        result(json.dumps({"is_error": False, "structured_output": {"route": "x"}}))
    ) == {"route": "x"}
    assert h.extract(result(json.dumps({"result": 'Here: {"route": "y"}'}))) == {"route": "y"}
    with pytest.raises(HarnessError, match="boom"):
        h.extract(result(json.dumps({"is_error": True, "result": "boom"})))
    with pytest.raises(OutputInvalid, match="not a JSON envelope"):
        h.extract(result("plain text"))
    with pytest.raises(OutputInvalid, match="not a JSON object"):
        h.extract(result("[1]"))
    with pytest.raises(OutputInvalid, match="no structured_output"):
        h.extract(result(json.dumps({"result": "no json inside"})))


def test_codex_argv_and_schema_file(tmp_path: Path) -> None:
    seen: dict[str, object] = {}

    def runner(argv, **kwargs):  # type: ignore[no-untyped-def]
        schema_path = Path(argv[argv.index("--output-schema") + 1])
        seen["schema"] = json.loads(schema_path.read_text(encoding="utf-8"))
        seen["path"] = schema_path
        seen["argv"] = list(argv)
        seen["input"] = kwargs["input_text"]
        return result('{"route": "r"}')

    harness = CodexHarness(runner=runner, which=which_for("codex"))
    harness.invoke("P", cwd=tmp_path, timeout=9, schema=SCHEMA, model="m1")
    argv = seen["argv"]
    assert isinstance(argv, list)
    assert argv[:3] == ["/bin/codex", "exec", "-"]
    assert argv[argv.index("--sandbox") + 1] == "read-only"
    assert "--ephemeral" in argv
    assert argv[argv.index("-m") + 1] == "m1"
    assert seen["schema"] == SCHEMA and seen["input"] == "P"
    assert not Path(str(seen["path"])).exists(), "schema temp file must be cleaned up"
    assert harness.extract(result('final answer {"route": "r"}')) == {"route": "r"}


def test_codex_writable_uses_workspace_write(tmp_path: Path) -> None:
    runner = ScriptedRunner([result("{}")])
    CodexHarness(runner=runner, which=which_for("codex")).invoke(
        "p", cwd=tmp_path, timeout=5, schema=None, model=None, writable=True
    )
    argv = runner.calls[0]["argv"]
    assert argv[argv.index("--sandbox") + 1] == "workspace-write"
    assert "--output-schema" not in argv


def test_agy_argv_and_extract(tmp_path: Path) -> None:
    runner = ScriptedRunner([result("{}"), result("{}")])
    harness = AgyHarness(runner=runner, which=which_for("agy"))
    harness.invoke("p", cwd=tmp_path, timeout=5, schema=SCHEMA, model="gem")
    harness.invoke("p", cwd=tmp_path, timeout=5, schema=None, model=None, writable=True)
    assert runner.calls[0]["argv"] == ["/bin/agy", "-p", "--model", "gem"]
    assert runner.calls[1]["argv"] == ["/bin/agy", "-p", "--mode", "accept-edits"]
    assert harness.extract(result('chatter {"route": "z"}')) == {"route": "z"}
    with pytest.raises(OutputInvalid):
        harness.extract(result("nothing"))


def test_missing_binary_is_a_harness_error(tmp_path: Path) -> None:
    harness = ClaudeHarness(runner=ScriptedRunner(), which=which_for())
    assert harness.locate() is None
    with pytest.raises(HarnessError, match="not on PATH"):
        harness.invoke("p", cwd=tmp_path, timeout=1, schema=None, model=None)


def test_auth_status_commands() -> None:
    runner = ScriptedRunner(
        [result("Logged in as someone\n"), result("not logged in", 1), result("Logged in\n")]
    )
    claude = ClaudeHarness(runner=runner, which=which_for("claude", "codex"))
    assert claude.auth_status() == (True, "Logged in as someone")
    assert claude.auth_status() == (False, "not logged in")
    codex = CodexHarness(runner=runner, which=which_for("claude", "codex"))
    assert codex.auth_status() == (True, "Logged in")
    assert runner.calls[0]["argv"] == ["/bin/claude", "auth", "status"]
    assert runner.calls[2]["argv"] == ["/bin/codex", "login", "status"]
    assert AgyHarness(which=which_for("agy")).auth_status() is None


def test_default_factory_knows_three_harnesses() -> None:
    factory = default_harness_factory(which=which_for("claude"))
    assert factory("claude").name == "claude"
    assert factory("codex").locate() is None
    with pytest.raises(HarnessError, match="unknown harness"):
        factory("gpt")
