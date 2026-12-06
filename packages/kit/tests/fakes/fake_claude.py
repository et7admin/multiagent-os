"""Fake `claude` CLI reproducing empirical contracts from Claude Code 2.1.331.

Supports both headless engine turns (`-p --permission-mode acceptEdits ...`) and
structured-output reviewer rounds (`-p --restricted --json-schema ...`).

Driven by environment variables:
  FAKE_CLAUDE_SCENARIO    JSON file path containing a list of turns/rounds (last repeats)
  FAKE_CLAUDE_LOG         JSONL file; each `-p` call appends {argv, cwd, stdin, pid}
  FAKE_CLAUDE_VERSION     printed for `--version` (default "2.1.331 (Claude Code)")
  FAKE_CLAUDE_LOGGED_OUT  "1" makes `auth status` report loggedIn=false and exit 1

Turn/round fields (all optional):
  writes                  {relative_path: text} written in cwd
  deletes                 [relative_path] deleted in cwd
  guard_log               [entry] appended to .multiagent-kit/guard-log.jsonl
  sleep                   float seconds to sleep before answering
  verdict                 JSON value placed in `structured_output` (and `result` string)
  omit_structured_output  true: omit `structured_output` key even if verdict is given
  response                text for `result` when `verdict` is not set (default "done")
  permission_denials      list of denial objects for `permission_denials`
  is_error                boolean `is_error` envelope flag (default false)
  stdout_raw              exact stdout text instead of JSON envelope
  stderr                  text written to stderr
  exit_code               process exit code (default 0)
"""

from __future__ import annotations

import json
import os
import pathlib
import sys
import time
import uuid
from typing import Any


def main() -> int:
    args = sys.argv[1:]
    if "--version" in args:
        print(os.environ.get("FAKE_CLAUDE_VERSION", "2.1.331 (Claude Code)"))
        return 0

    if args[:2] == ["auth", "status"]:
        if os.environ.get("FAKE_CLAUDE_LOGGED_OUT") == "1":
            print(json.dumps({"loggedIn": False, "authMethod": "none"}))
            return 1
        print(
            json.dumps(
                {
                    "loggedIn": True,
                    "authMethod": "claude.ai",
                    "apiProvider": "firstParty",
                    "email": "fake-user@example.invalid",
                    "subscriptionType": "max",
                }
            )
        )
        return 0

    stdin = sys.stdin.read()
    scenario_path = os.environ.get("FAKE_CLAUDE_SCENARIO")
    turns: list[dict[str, Any]] = (
        json.loads(pathlib.Path(scenario_path).read_text(encoding="utf-8"))
        if scenario_path
        else [{}]
    )

    index = 0
    log = os.environ.get("FAKE_CLAUDE_LOG")
    if log:
        log_path = pathlib.Path(log)
        if log_path.exists():
            index = len(log_path.read_text(encoding="utf-8").splitlines())
        with log_path.open("a", encoding="utf-8") as fh:
            record = {
                "argv": args,
                "cwd": os.getcwd(),
                "stdin": stdin,
                "pid": os.getpid(),
            }
            fh.write(json.dumps(record) + "\n")

    turn = turns[min(index, len(turns) - 1)]

    cwd = pathlib.Path.cwd()
    for rel, text in turn.get("writes", {}).items():
        target = cwd / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8", newline="\n")
    for rel in turn.get("deletes", []):
        (cwd / rel).unlink(missing_ok=True)
    if turn.get("guard_log"):
        guard_log = cwd / ".multiagent-kit" / "guard-log.jsonl"
        guard_log.parent.mkdir(parents=True, exist_ok=True)
        with guard_log.open("a", encoding="utf-8") as fh:
            for entry in turn["guard_log"]:
                fh.write(json.dumps(entry) + "\n")

    time.sleep(float(turn.get("sleep", 0)))

    if "stdout_raw" in turn:
        sys.stdout.write(turn["stdout_raw"])
    else:
        is_error = bool(turn.get("is_error", False))
        has_verdict = "verdict" in turn
        result_text = (
            json.dumps(turn["verdict"])
            if has_verdict and not isinstance(turn["verdict"], str)
            else str(turn.get("verdict", turn.get("response", "done")))
        )
        envelope: dict[str, Any] = {
            "type": "result",
            "subtype": "error_during_execution" if is_error else "success",
            "is_error": is_error,
            "session_id": str(uuid.uuid4()),
            "duration_ms": 1250,
            "duration_api_ms": 1100,
            "num_turns": 2,
            "result": result_text,
            "permission_denials": turn.get("permission_denials", []),
            "total_cost_usd": 0.1960973,
            "usage": {
                "input_tokens": 120,
                "cache_creation_input_tokens": 480,
                "cache_read_input_tokens": 960,
                "output_tokens": 45,
                "output_tokens_details": {"thinking_tokens": 12},
            },
        }
        if has_verdict and not turn.get("omit_structured_output", False):
            envelope["structured_output"] = turn["verdict"]
        sys.stdout.write(json.dumps(envelope) + "\n")

    sys.stdout.flush()
    if turn.get("stderr"):
        sys.stderr.write(turn["stderr"])
        sys.stderr.flush()
    return int(turn.get("exit_code", 0))


if __name__ == "__main__":
    sys.exit(main())
