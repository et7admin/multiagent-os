"""Agent harnesses: how the factory talks to ``claude``, ``codex`` and ``agy``.

Every harness takes the prompt on stdin, runs without a shell and is killed (whole
process tree) on timeout. Tests inject a fake harness through :data:`HarnessFactory`;
production code never imports test doubles.
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Protocol

from multiagent_factory.proc import ProcResult, ProcRunner, run_process
from multiagent_factory.testrun import agent_env
from multiagent_factory.usage import Usage, agy_usage, claude_usage, codex_usage

HarnessResult = ProcResult
READ_ONLY_TOOLS = "Read,Glob,Grep"


class HarnessError(Exception):
    """The harness ran but reported an error. Maps to ``worker_failed``."""


class OutputInvalid(Exception):
    """The harness finished but its output is not the expected JSON. Maps to ``worker_output_invalid``."""


class Harness(Protocol):
    """One agent CLI."""

    name: str

    def locate(self) -> str | None:
        """Absolute path of the executable, or None when it is not installed."""

    def auth_status(self) -> tuple[bool, str] | None:
        """``(signed_in, detail)`` or None when the CLI offers no status command."""

    def invoke(
        self,
        prompt: str,
        *,
        cwd: Path,
        timeout: int,
        schema: dict[str, object] | None,
        model: str | None,
        writable: bool = False,
    ) -> HarnessResult:
        """Run one prompt. ``writable`` is only true for the builtin implement engine."""

    def extract(self, result: HarnessResult) -> dict[str, object]:
        """Pull the JSON object out of a finished invocation."""

    def usage(self, result: HarnessResult) -> Usage:
        """What the CLI reported about the model and tokens. Never raises."""


HarnessFactory = Callable[[str], Harness]


def last_json_object(text: str) -> dict[str, object] | None:
    """Return the last top-level JSON object found in ``text`` (prose around it is ignored)."""
    decoder = json.JSONDecoder()
    found: dict[str, object] | None = None
    pos = 0
    while True:
        idx = text.find("{", pos)
        if idx == -1:
            return found
        try:
            value, end = decoder.raw_decode(text, idx)
        except json.JSONDecodeError:
            pos = idx + 1
            continue
        if isinstance(value, dict):
            found = value
        pos = end


def _compact(schema: dict[str, object]) -> str:
    """The schema for a command line. ``claude`` refuses one that names its JSON Schema version."""
    plain = {key: value for key, value in schema.items() if key != "$schema"}
    return json.dumps(plain, separators=(",", ":"))


class _BaseHarness:
    name = ""
    binary = ""

    def __init__(
        self,
        runner: ProcRunner = run_process,
        which: Callable[[str], str | None] = shutil.which,
    ) -> None:
        self._runner = runner
        self._which = which

    def locate(self) -> str | None:
        return self._which(self.binary)

    def _exe(self) -> str:
        found = self.locate()
        if found is None:
            raise HarnessError(f"{self.binary!r} is not on PATH")
        return found

    def auth_status(self) -> tuple[bool, str] | None:
        return None

    def _status_command(self, argv_tail: list[str], login: str) -> tuple[bool, str]:
        """Run a sign-in status command; ``login`` is the command that fixes a failure."""
        exe = self._exe()
        result = self._runner([exe, *argv_tail], timeout=60)
        signed_in = result.exit_code == 0 and not result.timed_out
        text = (result.stdout or result.stderr).strip()
        if text.startswith("{"):  # a JSON status can hold account details: do not repeat it
            detail = "signed in" if signed_in else f"exit {result.exit_code}"
        else:
            detail = text.splitlines()[0] if text else f"exit {result.exit_code}"
        return signed_in, detail if signed_in else f"{detail}; run '{login}' in a terminal"

    def extract(self, result: HarnessResult) -> dict[str, object]:
        data = last_json_object(result.stdout)
        if data is None:
            raise OutputInvalid(f"{self.name} output contains no JSON object")
        return data

    def usage(self, result: HarnessResult) -> Usage:
        return Usage()


class ClaudeHarness(_BaseHarness):
    """``claude -p`` with a JSON schema and an envelope parser."""

    name = "claude"
    binary = "claude"

    def auth_status(self) -> tuple[bool, str] | None:
        return self._status_command(["auth", "status"], "claude auth login")

    def build_argv(
        self, exe: str, *, schema: dict[str, object] | None, model: str | None, writable: bool
    ) -> list[str]:
        """The exact argv used for an invocation (exposed for tests)."""
        argv = [exe, "-p", "--output-format", "json"]
        if schema is not None:
            argv += ["--json-schema", _compact(schema)]
        argv += ["--permission-mode", "acceptEdits", "--no-session-persistence"]
        argv += ["--strict-mcp-config"]  # no mail, chat or other service connected to the account
        if model:
            argv += ["--model", model]
        if not writable:
            argv += ["--tools", READ_ONLY_TOOLS]
        return argv

    def invoke(
        self,
        prompt: str,
        *,
        cwd: Path,
        timeout: int,
        schema: dict[str, object] | None,
        model: str | None,
        writable: bool = False,
    ) -> HarnessResult:
        argv = self.build_argv(self._exe(), schema=schema, model=model, writable=writable)
        return self._runner(argv, cwd=cwd, input_text=prompt, timeout=timeout, env=agent_env())

    def extract(self, result: HarnessResult) -> dict[str, object]:
        try:
            envelope = json.loads(result.stdout)
        except json.JSONDecodeError as exc:
            raise OutputInvalid(f"claude output is not a JSON envelope: {exc}") from exc
        if not isinstance(envelope, dict):
            raise OutputInvalid("claude output envelope is not a JSON object")
        if envelope.get("is_error") is True:
            raise HarnessError(f"claude reported an error: {envelope.get('result', 'no detail')}")
        ended = envelope.get("subtype")
        if isinstance(ended, str) and ended.startswith("error"):
            raise HarnessError(f"claude stopped before it finished: {ended}")
        structured = envelope.get("structured_output")
        if isinstance(structured, dict):
            return structured
        text = envelope.get("result")
        if isinstance(text, str):
            data = last_json_object(text)
            if data is not None:
                return data
        raise OutputInvalid("claude envelope has no structured_output and no JSON in 'result'")

    def usage(self, result: HarnessResult) -> Usage:
        return claude_usage(result)


class CodexHarness(_BaseHarness):
    """``codex exec`` reading the prompt from stdin."""

    name = "codex"
    binary = "codex"

    def auth_status(self) -> tuple[bool, str] | None:
        return self._status_command(["login", "status"], "codex login")

    def build_argv(
        self, exe: str, *, schema_file: Path | None, model: str | None, writable: bool
    ) -> list[str]:
        """The exact argv used for an invocation (exposed for tests)."""
        sandbox = "workspace-write" if writable else "read-only"
        argv = [exe, "exec", "-", "--sandbox", sandbox, "--ephemeral"]
        if schema_file is not None:
            argv += ["--output-schema", str(schema_file)]
        if model:
            argv += ["-m", model]
        return argv

    def invoke(
        self,
        prompt: str,
        *,
        cwd: Path,
        timeout: int,
        schema: dict[str, object] | None,
        model: str | None,
        writable: bool = False,
    ) -> HarnessResult:
        exe = self._exe()
        with tempfile.TemporaryDirectory(prefix="factory-", ignore_cleanup_errors=True) as tmp:
            schema_file: Path | None = None
            if schema is not None:
                schema_file = Path(tmp) / "schema.json"
                schema_file.write_text(json.dumps(schema), encoding="utf-8")
            argv = self.build_argv(exe, schema_file=schema_file, model=model, writable=writable)
            env = agent_env()
            if sys.platform == "win32":
                # Codex's Windows sandbox goes through the whole temporary folder before each
                # command. With a full one that takes minutes, so it gets a folder of its own.
                private = Path(tmp) / "temp"
                private.mkdir()
                env = agent_env({"TEMP": str(private), "TMP": str(private)})
            return self._runner(argv, cwd=cwd, input_text=prompt, timeout=timeout, env=env)

    def usage(self, result: HarnessResult) -> Usage:
        return codex_usage(result)


class AgyHarness(_BaseHarness):
    """``agy`` in text-input, JSON-output mode, reading the prompt from stdin.

    ``-p`` is deliberately absent: it takes the prompt as its own value, and in that mode
    ``agy`` ignores stdin, so a piped prompt would be dropped.
    """

    name = "agy"
    binary = "agy"

    def build_argv(
        self, exe: str, *, schema: dict[str, object] | None, model: str | None, writable: bool
    ) -> list[str]:
        """The exact argv used for an invocation (exposed for tests)."""
        argv = [exe, "--input-format", "text", "--output-format", "json"]
        if schema is not None:
            argv += ["--json-schema", _compact(schema)]
        if model:
            argv += ["--model", model]
        if writable:
            argv += ["--mode", "accept-edits"]
        return argv

    def invoke(
        self,
        prompt: str,
        *,
        cwd: Path,
        timeout: int,
        schema: dict[str, object] | None,
        model: str | None,
        writable: bool = False,
    ) -> HarnessResult:
        argv = self.build_argv(self._exe(), schema=schema, model=model, writable=writable)
        return self._runner(argv, cwd=cwd, input_text=prompt, timeout=timeout, env=agent_env())

    def extract(self, result: HarnessResult) -> dict[str, object]:
        try:
            envelope = json.loads(result.stdout)
        except json.JSONDecodeError as exc:
            raise OutputInvalid(f"agy output is not a JSON envelope: {exc}") from exc
        if not isinstance(envelope, dict):
            raise OutputInvalid("agy output envelope is not a JSON object")
        if envelope.get("status") != "SUCCESS":
            detail = envelope.get("error") or "no detail"
            raise HarnessError(f"agy reported status {envelope.get('status')!r}: {detail}")
        if envelope.get("denied_actions"):
            raise HarnessError(f"agy was denied an action: {envelope['denied_actions']}")
        structured = envelope.get("structured_output")
        if isinstance(structured, dict):
            return structured
        text = envelope.get("response")
        if isinstance(text, str):
            data = last_json_object(text)
            if data is not None:
                return data
        raise OutputInvalid("agy envelope has no structured_output and no JSON in 'response'")

    def usage(self, result: HarnessResult) -> Usage:
        return agy_usage(result)


_HARNESS_CLASSES: Mapping[str, type[ClaudeHarness] | type[CodexHarness] | type[AgyHarness]] = {
    "claude": ClaudeHarness,
    "codex": CodexHarness,
    "agy": AgyHarness,
}


def default_harness_factory(
    runner: ProcRunner = run_process,
    which: Callable[[str], str | None] = shutil.which,
) -> HarnessFactory:
    """Build the production :data:`HarnessFactory`."""

    def make(name: str) -> Harness:
        try:
            cls = _HARNESS_CLASSES[name]
        except KeyError:
            raise HarnessError(f"unknown harness {name!r}") from None
        return cls(runner=runner, which=which)

    return make
