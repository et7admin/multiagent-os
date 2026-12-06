"""Fake `agy` for the acceptance tests.

Reproduces the headless contract captured with agy 1.2.9 in
docs/remediation/evidence/CAPABILITIES.md §2: a JSON object on stdout with
conversation_id, status ("SUCCESS" even on denials/timeouts), response,
duration_seconds, num_turns, usage and optional denied_actions.

Driven by environment variables:
  FAKE_AGY_SCENARIO  JSON list of turns, one per invocation (the last one repeats)
  FAKE_AGY_LOG       JSONL file; each invocation appends {argv, cwd, stdin, pid}
  FAKE_AGY_VERSION   printed for `--version` (default 1.2.9); not logged as a turn

Turn fields (all optional):
  writes      {relative path: text}  written in the working directory
  deletes     [relative path]
  guard_log   [entry]                appended to .multiagent-kit/guard-log.jsonl
  sleep       seconds to wait before answering
  response    the JSON "response" text (default "done")
  denied      list for "denied_actions", e.g. [{"action": "command", "display_name": "RunCommand"}]
  stdout_raw  exact stdout instead of the JSON object
  stderr      text written to stderr
  exit_code   process exit code (default 0)
"""

from __future__ import annotations

import json
import os
import pathlib
import sys
import time
import uuid


def main() -> int:
    if "--version" in sys.argv[1:]:
        print(os.environ.get("FAKE_AGY_VERSION", "1.2.9"))
        return 0

    stdin = sys.stdin.read()
    scenario = os.environ.get("FAKE_AGY_SCENARIO")
    turns = json.loads(pathlib.Path(scenario).read_text(encoding="utf-8")) if scenario else [{}]

    index = 0
    log = os.environ.get("FAKE_AGY_LOG")
    if log:
        log_path = pathlib.Path(log)
        if log_path.exists():
            index = len(log_path.read_text(encoding="utf-8").splitlines())
        with log_path.open("a", encoding="utf-8") as fh:
            record = {"argv": sys.argv[1:], "cwd": os.getcwd(), "stdin": stdin, "pid": os.getpid()}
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
        out = {
            "conversation_id": str(uuid.uuid4()),
            "status": "SUCCESS",
            "response": turn.get("response", "done"),
            "duration_seconds": 1.0,
            "num_turns": 1,
            "usage": {
                "input_tokens": 100,
                "output_tokens": 10,
                "thinking_tokens": 5,
                "cache_read_tokens": 0,
                "total_tokens": 110,
            },
        }
        if turn.get("denied"):
            out["denied_actions"] = turn["denied"]
        sys.stdout.write(json.dumps(out))
    sys.stdout.flush()
    if turn.get("stderr"):
        sys.stderr.write(turn["stderr"])
    return int(turn.get("exit_code", 0))


if __name__ == "__main__":
    sys.exit(main())
