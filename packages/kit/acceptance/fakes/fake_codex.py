"""Fake `codex` for the acceptance tests.

Reproduces the contract captured in docs/remediation/evidence/CAPABILITIES.md §7:
`codex exec -` reads the prompt from stdin, `-o/--output-last-message <file>`
receives the final message, and the exit code is not meaningful (0 even when
tools fail).

Driven by environment variables:
  FAKE_CODEX_SCENARIO    JSON list of rounds, one per `exec` invocation (the last repeats)
  FAKE_CODEX_LOG         JSONL file; each `exec` appends {argv, cwd, stdin, pid}
  FAKE_CODEX_LOGGED_OUT  "1" makes `login status` report not logged in (exit 1)

Round fields (all optional):
  verdict    object written as JSON to the -o file
  raw        text written to the -o file instead of a verdict
  no_output  true: write nothing to the -o file
  sleep      seconds to wait before answering
  exit_code  process exit code (default 0)

`--version` and `login status` answer without consuming a round.
"""

from __future__ import annotations

import json
import os
import pathlib
import sys
import time


def main() -> int:
    args = sys.argv[1:]
    if "--version" in args:
        print("codex-cli 0.155.0-fake")
        return 0
    if args[:2] == ["login", "status"]:
        if os.environ.get("FAKE_CODEX_LOGGED_OUT") == "1":
            print("Not logged in")
            return 1
        print("Logged in using ChatGPT")
        return 0

    stdin = sys.stdin.read()
    scenario = os.environ.get("FAKE_CODEX_SCENARIO")
    rounds = json.loads(pathlib.Path(scenario).read_text(encoding="utf-8")) if scenario else [{}]

    index = 0
    log = os.environ.get("FAKE_CODEX_LOG")
    if log:
        log_path = pathlib.Path(log)
        if log_path.exists():
            index = len(log_path.read_text(encoding="utf-8").splitlines())
        with log_path.open("a", encoding="utf-8") as fh:
            record = {"argv": args, "cwd": os.getcwd(), "stdin": stdin, "pid": os.getpid()}
            fh.write(json.dumps(record) + "\n")
    rnd = rounds[min(index, len(rounds) - 1)]

    out_file = None
    for flag in ("-o", "--output-last-message"):
        if flag in args and args.index(flag) + 1 < len(args):
            out_file = pathlib.Path(args[args.index(flag) + 1])

    time.sleep(float(rnd.get("sleep", 0)))
    if out_file is not None and not rnd.get("no_output"):
        out_file.parent.mkdir(parents=True, exist_ok=True)
        text = rnd["raw"] if "raw" in rnd else json.dumps(rnd.get("verdict", {}))
        out_file.write_text(text, encoding="utf-8")
    print('{"type":"turn.completed"}')
    return int(rnd.get("exit_code", 0))


if __name__ == "__main__":
    sys.exit(main())
