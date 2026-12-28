"""Command line interface: ``factory init|doctor|intake|run|resume|retry|status|score|report``."""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import io
import json
import os
import re
import shutil
import signal
import sys
import threading
import traceback
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from importlib import resources
from importlib.resources.abc import Traversable
from pathlib import Path

from multiagent_factory import __version__, contract
from multiagent_factory.config import HARNESS_NAMES, FactoryConfig, load_config
from multiagent_factory.doctor import PASS, WARN, doctor_exit_code, run_doctor
from multiagent_factory.engine import Engine, Git
from multiagent_factory.github import GhCli, GitHubClient, GitHubError
from multiagent_factory.harness import HarnessFactory, default_harness_factory
from multiagent_factory.proc import ProcRunner, run_process
from multiagent_factory.records import Clock, RunIdFactory, RunStore, short_path, utc_now
from multiagent_factory.runner import (
    Runner,
    RunOptions,
    RunOutcome,
    WorkRequest,
    eligible_issues,
    is_asking,
    next_steps,
    pause_details,
)
from multiagent_factory.scoring import build_report, format_report, report_json, score_run
from multiagent_factory.statuses import ConfigError, FactoryError, Status, exit_code_for
from multiagent_factory.usage import describe_model, describe_tokens

EXAMPLES = ("single-repo", "issue-to-pr")
DEFAULT_CONFIG = "factory.toml"


@dataclass
class Deps:
    """Everything the CLI talks to. Tests replace these; production uses the defaults."""

    harnesses: HarnessFactory | None = None
    github: GitHubClient | None = None
    runner: ProcRunner = run_process
    which: Callable[[str], str | None] = shutil.which
    clock: Clock = utc_now
    run_id_factory: RunIdFactory | None = None
    engine: Engine | None = None


class _Out:
    """Thin wrapper so output goes through the current sys streams (capsys-friendly)."""

    @staticmethod
    def out(text: str = "") -> None:
        _Out._write("stdout", text)

    @staticmethod
    def err(text: str) -> None:
        _Out._write("stderr", text)

    @staticmethod
    def _write(name: str, text: str) -> None:
        """Print. A reader that has gone away (``| head``) must not stop the run."""
        try:
            print(text, file=getattr(sys, name), flush=True)
        except (OSError, ValueError):
            setattr(sys, name, io.StringIO())


def _write_any_text() -> None:
    """Agents use arrows and every alphabet; a redirected Windows stream only takes a few letters."""
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            chosen = stream.isatty() or os.environ.get("PYTHONIOENCODING")
            stream.reconfigure(encoding=stream.encoding if chosen else "utf-8", errors="replace")


@contextlib.contextmanager
def _stop_politely() -> Iterator[None]:
    """Treat a request to end (from a service, CI or a closed window) like Ctrl+C."""

    def stop(number: int, frame: object) -> None:
        raise KeyboardInterrupt

    earlier = {}
    if threading.current_thread() is threading.main_thread():
        for name in ("SIGTERM", "SIGHUP", "SIGBREAK"):
            number = getattr(signal, name, None)
            if number is not None:
                earlier[number] = signal.signal(number, stop)
    try:
        yield
    finally:
        for number, handler in earlier.items():
            signal.signal(number, handler)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="factory",
        description="A local-first software factory: issues in, gated draft PRs out, humans merge.",
    )
    parser.add_argument("--version", action="version", version=f"factory {__version__}")
    sub = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    def common(p: argparse.ArgumentParser, *, json_flag: bool = True) -> None:
        p.add_argument(
            "--config",
            default=DEFAULT_CONFIG,
            help="path to factory.toml (default: ./factory.toml)",
        )
        if json_flag:
            p.add_argument("--json", action="store_true", help="machine-readable output")

    init = sub.add_parser("init", help="write a complete working example factory")
    init.add_argument("--path", default=".", help="directory to write into (default: .)")
    init.add_argument("--example", choices=EXAMPLES, default="single-repo")
    init.add_argument(
        "--builder", choices=HARNESS_NAMES, default="claude", help="the AI that plans and builds"
    )
    init.add_argument(
        "--reviewer",
        choices=HARNESS_NAMES,
        default="codex",
        help="the AI that reviews; it must be another one than the builder",
    )

    doctor = sub.add_parser("doctor", help="validate the config and check tools and sign-in")
    common(doctor)
    reach = doctor.add_mutually_exclusive_group()
    reach.add_argument(
        "--offline",
        action="store_true",
        help="skip every check that contacts an account (sign-in, gh repo and label)",
    )
    reach.add_argument(
        "--live",
        action="store_true",
        help="also send every agent a small real prompt (uses some tokens)",
    )

    intake = sub.add_parser("intake", help="list open labelled issues that have no factory run yet")
    common(intake)
    intake.add_argument("--limit", type=int, default=10)

    run = sub.add_parser("run", help="run one work item through the blueprint")
    common(run)
    target = run.add_mutually_exclusive_group(required=True)
    target.add_argument("--issue", type=int, help="GitHub issue number")
    target.add_argument("--request", help="free-text request")
    run.add_argument(
        "--publish", action="store_true", help="allow pushing the branch and opening a draft PR"
    )
    run.add_argument("--post", action="store_true", help="post gate questions as issue comments")
    run.add_argument(
        "--dry-run", action="store_true", help="print the blueprint and first prompt; write nothing"
    )

    resume = sub.add_parser("resume", help="continue a run that is waiting at a gate")
    common(resume)
    resume.add_argument("run_id")
    reply = resume.add_mutually_exclusive_group(required=True)
    reply.add_argument("--answer", help="the human answer for the gate")
    reply.add_argument(
        "--accept-recommended",
        action="store_true",
        help="go ahead with the recommended answer to every question at the gate",
    )
    resume.add_argument("--publish", action="store_true")
    resume.add_argument("--post", action="store_true")

    retry = sub.add_parser("retry", help="run the step that failed again, keeping earlier steps")
    common(retry)
    retry.add_argument("run_id")
    retry.add_argument("--publish", action="store_true")
    retry.add_argument("--post", action="store_true")

    status = sub.add_parser("status", help="show one run or list all runs")
    common(status)
    status.add_argument("run_id", nargs="?")

    score = sub.add_parser("score", help="run the sampled scorers against a run")
    common(score)
    score.add_argument("run_id")

    report = sub.add_parser("report", help="aggregate statuses, durations and scorer pass rates")
    common(report)
    return parser


def main(argv: Sequence[str] | None = None, *, deps: Deps | None = None) -> int:
    """Entry point. Returns the process exit code (see the status table in docs/DESIGN.md)."""
    _write_any_text()
    args = _parser().parse_args(argv)
    deps = deps or Deps()
    try:
        with _stop_politely():
            return _dispatch(args, deps)
    except KeyboardInterrupt:
        _Out.err("interrupted")
        return 130
    except Exception:
        _Out.err(traceback.format_exc())
        _Out.err("internal_error: unexpected exception (traceback above)")
        return exit_code_for(Status.INTERNAL_ERROR)


def _dispatch(args: argparse.Namespace, deps: Deps) -> int:
    if args.command == "init":
        return _cmd_init(args)
    config_path = Path(args.config)
    wants_json = bool(getattr(args, "json", False))
    try:
        config = None if args.command == "doctor" else load_config(config_path)
    except ConfigError as exc:
        return _config_failure(args.command, exc, wants_json)
    harnesses = deps.harnesses or default_harness_factory(deps.runner, deps.which)
    github: GitHubClient = deps.github or GhCli(deps.runner, deps.which)
    git = Git(deps.runner, deps.which)
    if args.command == "doctor":
        return _cmd_doctor(args, config_path, harnesses, github, git, deps)
    assert config is not None
    store = RunStore(config.runs_dir, deps.clock)
    if args.command == "intake":
        return _cmd_intake(args, config, github, store)
    if args.command == "status":
        return _cmd_status(args, store)
    if args.command == "report":
        return _cmd_report(args, store)
    if args.command == "score":
        return _cmd_score(args, config, store, harnesses, git)
    runner = Runner(
        config,
        harnesses=harnesses,
        github=github,
        engine=deps.engine,
        runner=deps.runner,
        which=deps.which,
        clock=deps.clock,
        run_id_factory=deps.run_id_factory,
        log=_Out.err,
    )
    if args.command == "run":
        return _cmd_run(args, runner)
    if args.command == "retry":
        return _cmd_retry(args, runner)
    return _cmd_resume(args, runner)


def _config_failure(command: str, exc: ConfigError, wants_json: bool) -> int:
    _Out.err("config_invalid: " + "; ".join(exc.problems))
    for problem in exc.problems:
        _Out.err(f"  - {problem}")
    code = exit_code_for(Status.CONFIG_INVALID)
    if command in ("run", "resume", "retry") and wants_json:
        _Out.out(_summary_json(None, Status.CONFIG_INVALID, None))
    return code


def _summary_json(run_id: str | None, status: Status, record: Path | None) -> str:
    return json.dumps(
        {
            "run_id": run_id,
            "status": status.value,
            "exit_code": exit_code_for(status),
            "record_path": str(record) if record is not None else None,
        }
    )


# --------------------------------------------------------------------------- init


def _choose_agents(text: str, builder: str, reviewer: str) -> str:
    """Put the chosen CLIs where the templates name claude (builder) and codex (reviewer)."""
    swap = {"claude": builder, "codex": reviewer}
    return re.sub(
        r"^((?:harness|reviewer)(?::| =) \"?)(claude|codex)\b",
        lambda m: m.group(1) + swap[m.group(2)],
        text,
        flags=re.MULTILINE,
    )


def _copy_tree(
    src: Traversable, dest: Path, written: list[Path], builder: str, reviewer: str
) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    for child in src.iterdir():
        target = dest / child.name
        if child.is_dir():
            _copy_tree(child, target, written, builder, reviewer)
        else:
            text = child.read_text(encoding="utf-8")
            target.write_text(
                _choose_agents(text, builder, reviewer), encoding="utf-8", newline="\n"
            )
            written.append(target)


def _cmd_init(args: argparse.Namespace) -> int:
    dest = Path(args.path)
    if args.builder == args.reviewer:
        _Out.err("config_invalid: the reviewer must be a different AI than the builder")
        return exit_code_for(Status.CONFIG_INVALID)
    if (dest / DEFAULT_CONFIG).exists():
        _Out.err(f"preflight_failed: {dest / DEFAULT_CONFIG} already exists; refusing to overwrite")
        return exit_code_for(Status.PREFLIGHT_FAILED)
    source = resources.files("multiagent_factory") / "templates" / args.example
    if not source.is_dir():
        _Out.err(f"internal_error: packaged template {args.example!r} is missing")
        return exit_code_for(Status.INTERNAL_ERROR)
    collisions = [name for name in ("workers", "skills", "scorers") if (dest / name).exists()]
    if collisions:
        _Out.err(
            f"preflight_failed: {', '.join(collisions)} already exist in {dest}; refusing to overwrite. "
            "Put the factory in a folder of its own: factory init --path factory (with your other "
            "options), then cd factory"
        )
        return exit_code_for(Status.PREFLIGHT_FAILED)
    written: list[Path] = []
    _copy_tree(source, dest, written, args.builder, args.reviewer)
    ignored = _ensure_gitignore(dest)
    top = _point_at_repository(dest)
    npm = _use_npm_test(dest, dest / top)
    for path in sorted(written):
        _Out.out(f"wrote {path}")
    if ignored:
        _Out.out(f"added .factory/ to {dest / '.gitignore'}")
    if top:
        _Out.out(f'set repository.path = "{top}", because the project starts there')
    if npm:
        _Out.out('set repository.test_cmd = "npm test", because the project has a package.json')
    _Out.out("")
    _Out.out(f"Example '{args.example}' written to {dest.resolve()}. Next:")
    _Out.out("  1. Edit factory.toml: set repository.github, and check repository.test_cmd.")
    _Out.out("  2. Commit and push the new files and .gitignore.")
    _Out.out("  3. factory doctor")
    _Out.out('  4. factory run --request "describe a small change" --dry-run')
    return 0


def _point_at_repository(dest: Path) -> str:
    """Set ``repository.path`` when the factory sits in a folder inside the repository."""
    here = dest.resolve()
    top = next((p for p in (here, *here.parents) if (p / ".git").exists()), here)
    if top == here:
        return ""
    up = "/".join([".."] * len(here.relative_to(top).parts))
    path = dest / DEFAULT_CONFIG
    text = path.read_text(encoding="utf-8")
    text = re.sub(r'^path = "\."', f'path = "{up}"', text, count=1, flags=re.MULTILINE)
    path.write_text(text, encoding="utf-8", newline="\n")
    return up


def _use_npm_test(dest: Path, project: Path) -> bool:
    """Set ``npm test`` for a project that has a package.json and is not a Python project."""
    python = ("pyproject.toml", "setup.py", "setup.cfg", "requirements.txt")
    if not (project / "package.json").is_file() or any((project / p).is_file() for p in python):
        return False
    path = dest / DEFAULT_CONFIG
    text = path.read_text(encoding="utf-8")
    text = re.sub(r'^test_cmd = "[^"]*"', 'test_cmd = "npm test"', text, count=1, flags=re.M)
    path.write_text(text, encoding="utf-8", newline="\n")
    return True


def _ensure_gitignore(dest: Path) -> bool:
    """Keep run records out of git; True when the file changed."""
    path = dest / ".gitignore"
    existing = path.read_text(encoding="utf-8") if path.exists() else ""
    if ".factory/" in existing.splitlines():
        return False
    prefix = "" if not existing or existing.endswith("\n") else "\n"
    path.write_text(f"{existing}{prefix}.factory/\n", encoding="utf-8", newline="\n")
    return True


# --------------------------------------------------------------------------- doctor / intake


def _cmd_doctor(
    args: argparse.Namespace,
    config_path: Path,
    harnesses: HarnessFactory,
    github: GitHubClient,
    git: Git,
    deps: Deps,
) -> int:
    checks = run_doctor(
        config_path,
        harnesses=harnesses,
        github=github,
        git=git,
        which=deps.which,
        runner=deps.runner,
        offline=args.offline,
        live=args.live,
    )
    code = doctor_exit_code(checks)
    if args.json:
        _Out.out(
            json.dumps(
                {"ok": code == 0, "exit_code": code, "checks": [c.as_dict() for c in checks]}
            )
        )
        return code
    for check in checks:
        _Out.out(f"[{check.status}] {check.name}: {check.detail}")
    fails = sum(1 for c in checks if c.status not in (PASS, WARN))
    _Out.out(
        f"{len(checks)} checks, {fails} failed"
        + (" (offline: account checks skipped)" if args.offline else "")
    )
    return code


def _cmd_intake(
    args: argparse.Namespace, config: FactoryConfig, github: GitHubClient, store: RunStore
) -> int:
    if not config.github or config.github == "owner/name":
        _Out.err(
            "preflight_failed: repository.github is unset or still the placeholder 'owner/name'"
        )
        return exit_code_for(Status.PREFLIGHT_FAILED)
    try:
        issues = eligible_issues(config, github, store, args.limit)
    except GitHubError as exc:
        _Out.err(f"preflight_failed: cannot list issues: {exc} {exc.detail}".strip())
        return exit_code_for(Status.PREFLIGHT_FAILED)
    if args.json:
        _Out.out(
            json.dumps(
                {
                    "label": config.label,
                    "issues": [
                        {"number": i.number, "title": i.title, "url": i.url} for i in issues
                    ],
                }
            )
        )
        return 0
    if not issues:
        _Out.out(f"no open issues labelled '{config.label}' without a factory run")
    for issue in issues:
        _Out.out(f"#{issue.number}\t{issue.title}\t{issue.url}")
    return 0


# --------------------------------------------------------------------------- run / resume


def _print_next(steps: list[str]) -> None:
    if steps:
        _Out.out("")
        _Out.out("Next:")
        for step in steps:
            _Out.out(f"  {step}")


def _report_outcome(outcome: RunOutcome, wants_json: bool) -> int:
    _Out.out(f"{outcome.status.value} (exit {outcome.exit_code}): {outcome.message}")
    if outcome.details:
        _Out.out("")
        _Out.out(outcome.details)
        _Out.out("")
    for line in contract.render_questions(outcome.questions):
        _Out.out(line)
    if outcome.pr_url:
        _Out.out(f"draft pull request: {outcome.pr_url}")
    if outcome.record_path is not None:
        _Out.out(f"record: {short_path(outcome.record_path)}")
    _print_next(outcome.next_steps)
    if wants_json:
        _Out.out(_summary_json(outcome.run_id, outcome.status, outcome.record_path))
    return outcome.exit_code


def _cmd_run(args: argparse.Namespace, runner: Runner) -> int:
    request = WorkRequest(issue=args.issue, request=args.request)
    if args.dry_run:
        try:
            text = runner.dry_run_text(request)
        except FactoryError as exc:
            _Out.err(f"{exc.status.value}: {exc.message}")
            if args.json:
                _Out.out(_summary_json(None, exc.status, None))
            return exit_code_for(exc.status)
        _Out.out(text)
        if args.json:
            _Out.out(_summary_json(None, Status.DRY_RUN, None))
        return 0
    outcome = runner.start(request, RunOptions(publish=args.publish, post=args.post))
    return _report_outcome(outcome, args.json)


def _cmd_resume(args: argparse.Namespace, runner: Runner) -> int:
    outcome = runner.resume(
        args.run_id,
        None if args.accept_recommended else args.answer,
        RunOptions(publish=args.publish, post=args.post),
    )
    return _report_outcome(outcome, args.json)


def _cmd_retry(args: argparse.Namespace, runner: Runner) -> int:
    outcome = runner.retry(args.run_id, RunOptions(publish=args.publish, post=args.post))
    return _report_outcome(outcome, args.json)


# --------------------------------------------------------------------------- status / score / report


def _cmd_status(args: argparse.Namespace, store: RunStore) -> int:
    if args.run_id is None:
        rows = []
        for run_id in store.list_ids():
            try:
                state = store.load(run_id)
            except (ValueError, FileNotFoundError) as exc:
                rows.append({"run_id": run_id, "status": "unreadable", "title": str(exc)})
                continue
            rows.append(
                {
                    "run_id": run_id,
                    "status": state.status,
                    "stage": state.current_stage,
                    "title": state.work_item.title,
                }
            )
        if args.json:
            _Out.out(json.dumps({"runs": rows}))
        elif not rows:
            _Out.out("no runs yet")
        for row in [] if args.json else rows:
            _Out.out(f"{row['run_id']}\t{row['status']}\t{row.get('stage', '')}\t{row['title']}")
        return 0
    try:
        state = store.load(args.run_id)
    except (FileNotFoundError, ValueError) as exc:
        _Out.err(f"preflight_failed: {exc}")
        return exit_code_for(Status.PREFLIGHT_FAILED)
    if args.json:
        _Out.out(json.dumps(dataclasses.asdict(state)))
        return 0
    cut_off = state.status == Status.RUNNING.value and not store.is_busy(state.run_id)
    _Out.out(
        f"run {state.run_id}: {state.status}"
        + (f" (exit {state.exit_code})" if state.exit_code is not None else "")
        + ("; it was cut off" if cut_off else "")
    )
    _Out.out(f"work item: {state.work_item.title}")
    _Out.out(
        f"stage: {state.current_stage}  transitions: {state.transitions}  visits: {state.visits}"
    )
    if state.branch:
        _Out.out(f"branch: {state.branch}")
    if state.pr_url:
        _Out.out(f"pr: {state.pr_url}")
    if state.message:
        _Out.out(f"message: {state.message}")
    if state.pause and is_asking(state):
        _Out.out(f"waiting at {state.pause.gate!r} ({state.pause.stage}): {state.pause.prompt}")
        _Out.out(pause_details(state, store))
        for line in contract.render_questions(state.pause.questions):
            _Out.out(f"  {line}")
    for check in state.checks:
        _Out.out(
            f"check: {check.name} exit {check.exit_code}"
            + (f" ({check.note})" if check.note else "")
        )
    for call in state.invocations:
        _Out.out(
            f"agent: {call.stage} {call.harness}, model {describe_model(call)}, "
            f"tokens {describe_tokens(call.total_tokens)}"
        )
    if not store.is_busy(state.run_id):
        _print_next(next_steps(state, store))
    return 0


def _cmd_score(
    args: argparse.Namespace,
    config: FactoryConfig,
    store: RunStore,
    harnesses: HarnessFactory,
    git: Git,
) -> int:
    try:
        result = score_run(config, store, harnesses, git, args.run_id)
    except FileNotFoundError as exc:
        _Out.err(f"preflight_failed: {exc}")
        return exit_code_for(Status.PREFLIGHT_FAILED)
    except ValueError as exc:
        _Out.err(f"preflight_failed: {exc}")
        return exit_code_for(Status.PREFLIGHT_FAILED)
    except FactoryError as exc:
        _Out.err(f"{exc.status.value}: {exc.message}")
        return exit_code_for(exc.status)
    if args.json:
        _Out.out(
            json.dumps(
                {
                    "run_id": result.run_id,
                    "results": [dataclasses.asdict(r) for r in result.results],
                    "skipped": [{"scorer": n, "reason": r} for n, r in result.skipped],
                }
            )
        )
        return 0
    for r in result.results:
        _Out.out(
            f"{r.scorer}: {r.label} (score {r.score:g}, {'pass' if r.passed else 'FAIL'}) - {r.reason}"
        )
    for name, reason in result.skipped:
        _Out.out(f"{name}: skipped, {reason}")
    return 0


def _cmd_report(args: argparse.Namespace, store: RunStore) -> int:
    report = build_report(store)
    _Out.out(report_json(report) if args.json else format_report(report))
    return 0
