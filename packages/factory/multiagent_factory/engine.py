"""Implementation engines: the ``multiagent-kit`` adapter and the builtin gated engine.

The builtin engine is a lighter gate for people who do not have the kit. It is NOT a
security sandbox: the agent runs with your user's permissions inside a git worktree.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from multiagent_factory import contract
from multiagent_factory.blueprint import Stage
from multiagent_factory.changes import (
    added_lines,
    changed_tests_note,
    idle_tests_note,
    ignored_note,
    integrity_violations,
    is_leftover,
    parse_name_status,
    private_data,
    read_new_files,
    test_setup_violations,
    undeclared_note,
)
from multiagent_factory.config import FactoryConfig, Skill, Worker
from multiagent_factory.harness import Harness, HarnessError, OutputInvalid, last_json_object
from multiagent_factory.outgoing import Cleaner, local_secrets
from multiagent_factory.proc import ProcessStartError, ProcResult, ProcRunner, run_process
from multiagent_factory.records import (
    Answer,
    CheckRecord,
    Invocation,
    Question,
    StageEntry,
    WorkItem,
)
from multiagent_factory.statuses import FactoryError, Status
from multiagent_factory.testrun import (
    CommandNotFound,
    agent_env,
    clean_env,
    drop_worktree,
    fresh_copy,
    linked_packages,
    passed_tests,
    resolve,
    set_git_option,
    skipped_tests,
    use_the_copy,
)
from multiagent_factory.usage import make_invocation, usage_from_counts

FEEDBACK_BYTES = 8 * 1024
GIT_TIMEOUT = 600  # a large repository on a slow disk takes minutes
KIT_BINARY = "multiagent-kit"
KIT_GOAL_LIMIT = 20_000
KIT_SUCCESS = frozenset({"passed", "passed_unreviewed"})


# --------------------------------------------------------------------------- git helpers


class GitError(Exception):
    """A git command failed."""

    def __init__(self, message: str, detail: str = "") -> None:
        super().__init__(message)
        self.detail = detail


_REMOTE = ("fetch", "push")
NO_HOOKS = os.devnull  # nobody can put a hook in there


def _git_folder(worktree: Path) -> Path | None:
    """Where git keeps its notes about ``worktree``, or None when that is not a worktree."""
    try:
        text = (worktree / ".git").read_text(encoding="utf-8")
    except OSError:
        return None
    folder = Path(text.partition(":")[2].strip())
    return folder if folder.is_dir() else None


def ready_worktree(worktree: Path) -> bool:
    """Whether git finished making ``worktree``. It holds a lock until every file is there."""
    notes = _git_folder(worktree)
    if notes is None or (notes / "locked").exists():
        return False
    (notes / "index.lock").unlink(missing_ok=True)  # of a git that was stopped: the run is ours
    return True


class Git:
    """Shell-free git calls through an injectable process runner."""

    def __init__(
        self,
        runner: ProcRunner = run_process,
        which: Callable[[str], str | None] = shutil.which,
    ) -> None:
        self._runner = runner
        self._which = which

    def available(self) -> bool:
        """True when ``git`` is on PATH."""
        return self._which("git") is not None

    def run(
        self,
        args: Sequence[str],
        cwd: Path,
        *,
        timeout: int = GIT_TIMEOUT,
        input_text: str | None = None,
        own_settings: bool = True,
    ) -> ProcResult:
        """Run git and return the raw result."""
        exe = self._which("git")
        if exe is None:
            raise GitError("git is not on PATH")
        try:
            env = dict(os.environ) if args[0] in _REMOTE else clean_env()
            # A project's hooks could run code from the change, or refuse the factory's commit.
            if own_settings:
                set_git_option(env, "core.hooksPath", NO_HOOKS)
            set_git_option(env, "commit.gpgsign", "false")  # it would wait for a passphrase
            return self._runner(
                [exe, *args], cwd=cwd, timeout=timeout, input_text=input_text, env=env
            )
        except ProcessStartError as exc:
            raise GitError(str(exc)) from exc

    def out(self, args: Sequence[str], cwd: Path, *, timeout: int = GIT_TIMEOUT) -> str:
        """Run git and return stdout; raise :class:`GitError` on a non-zero exit."""
        result = self.run(args, cwd, timeout=timeout)
        if result.timed_out:
            raise GitError(f"git {' '.join(args[:2])} was stopped after {timeout} seconds")
        if result.exit_code != 0:
            raise GitError(
                f"git {' '.join(args[:2])} failed (exit {result.exit_code})",
                detail=(result.stderr or result.stdout).strip(),
            )
        return result.stdout

    def is_repo(self, path: Path) -> bool:
        """True when ``path`` is inside a git work tree."""
        try:
            return self.out(["rev-parse", "--is-inside-work-tree"], path).strip() == "true"
        except GitError:
            return False

    def is_clean(self, path: Path) -> tuple[bool, str]:
        """``(clean, detail)``; ignores the run records of the factory and the kit."""
        ours = [":(exclude).factory", ":(exclude).multiagent-kit"]
        out = self.out(["status", "--porcelain", "--", ".", *ours], path)
        return (not out.strip(), out.strip()[:500])

    def commit_sha(self, path: Path, rev: str) -> str:
        """Resolve a revision to a full commit id."""
        return self.out(["rev-parse", "--verify", f"{rev}^{{commit}}"], path).strip()

    def branch_exists(self, path: Path, branch: str) -> bool:
        """True when ``refs/heads/<branch>`` exists."""
        result = self.run(["rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"], path)
        return result.exit_code == 0

    def fetch_base(self, path: Path, branch: str) -> None:
        """Refresh ``origin/<branch>``; raise :class:`GitError` if origin does not have it."""
        spec = f"+refs/heads/{branch}:refs/remotes/origin/{branch}"
        self.out(["fetch", "--quiet", "--no-tags", "origin", spec], path, timeout=300)

    def unpushed(self, path: Path, rev: str, branch: str) -> list[str] | None:
        """Commits of ``rev`` missing from the last known ``origin/<branch>``, newest first.

        None when ``origin/<branch>`` has never been fetched. Does not contact the remote.
        """
        ref = f"refs/remotes/origin/{branch}"
        if self.run(["rev-parse", "--verify", "--quiet", ref], path).exit_code != 0:
            return None
        return self.out(["log", "--format=%h %s", rev, "--not", ref], path).splitlines()

    def diff(self, path: Path, base: str, head: str) -> str:
        """``git diff base...head`` (what the head adds on top of the merge base)."""
        return self.out(["diff", "--no-color", "--no-ext-diff", f"{base}...{head}"], path)

    def diff_stat(self, path: Path, base: str, head: str) -> str:
        """Short diff stat."""
        return self.out(["diff", "--stat", "--no-color", f"{base}...{head}"], path).strip()


# --------------------------------------------------------------------------- commits


NEUTRAL_IDENTITY: tuple[str, ...] = (
    "-c",
    "user.name=multiagent-factory",
    "-c",
    "user.email=factory@example.invalid",
)


def _identity_missing(text: str) -> bool:
    lowered = text.lower()
    return any(
        marker in lowered
        for marker in ("author identity unknown", "unable to auto-detect email", "empty ident name")
    )


#: Also shows files that .gitattributes keeps out of a diff.
_EVERY_LINE = ("-U0", "--no-color", "--no-ext-diff", "--no-textconv", "--text")


def change_problems(
    git: Git, path: Path, base: str, head: str, config: FactoryConfig, *, setup_only: bool = False
) -> tuple[list[tuple[str, str]], list[str]]:
    """What a commit range changes, and every rule it breaks.

    ``setup_only`` leaves out the rules that the kit enforces itself.
    """
    span = [base, head]
    changes = parse_name_status(
        git.out(["diff", "--name-status", "--no-renames", "-z", *span], path)
    )
    added = added_lines(git.out(["diff", *_EVERY_LINE, *span], path)) if changes else []

    commits = git.out(["rev-list", "--count", f"{base}..{head}"], path).strip()
    if commits not in ("0", "1"):  # a key removed later is still in the history that gets pushed
        added += added_lines(
            git.out(
                ["log", "-p", *_EVERY_LINE, "--format=", f"{base}..{head}"],
                path,
            )
        )

    def read(commit: str, name: str) -> str | None:
        result = git.run(["show", f"{commit}:{name}"], path)
        return result.stdout if result.exit_code == 0 else None

    problems = [] if setup_only else integrity_violations(changes, added, config.protected)
    problems += test_setup_violations(
        changes,
        test_cmd=config.test_cmd,
        base=base,
        head=head,
        read=read,
        allowed=config.allow_test_setup,
    )
    problems += private_data(
        added,
        read_new_files(path, changes),
        local_secrets(config.repo_path),
        config.allow_private_data,
    )
    return changes, problems


# --------------------------------------------------------------------------- engine API


@dataclass
class PreviousWork:
    """Work left by an earlier implement visit (builtin engine continues on it)."""

    branch: str
    worktree: str
    base_commit: str


@dataclass
class EngineRequest:
    """Everything an engine needs for one implement-stage visit."""

    run_id: str
    run_dir: Path
    seq: int
    config: FactoryConfig
    stage: Stage
    worker: Worker
    skills: list[Skill]
    harness: Harness
    item: WorkItem
    prior: list[StageEntry]
    answers: list[Answer]
    goal: str
    previous: PreviousWork | None = None
    notice: str = ""  # added to the first attempt, for example why the last try failed


@dataclass
class EngineOutcome:
    """What an engine reports. ``success`` is only true when the gate passed."""

    success: bool
    detail: str
    summary: str = ""
    branch: str = ""
    base_commit: str = ""
    head_commit: str = ""
    worktree: str = ""
    record: str = ""
    checks: list[CheckRecord] = field(default_factory=list)
    review_notes: list[str] = field(default_factory=list)
    not_verified: list[str] = field(default_factory=list)
    questions: list[Question] = field(default_factory=list)  # asked by the builder
    left_out: list[str] = field(default_factory=list)  # machine-made files kept out
    invocations: list[Invocation] = field(default_factory=list)


class EngineStopped(FactoryError):
    """The engine could not finish. ``outcome`` holds the work and evidence so far, for a retry."""

    def __init__(self, status: Status, message: str, outcome: EngineOutcome) -> None:
        super().__init__(status, message)
        self.outcome = outcome


class Engine(Protocol):
    """An implementation engine."""

    def implement(self, req: EngineRequest) -> EngineOutcome: ...


def make_engine(
    config: FactoryConfig,
    *,
    runner: ProcRunner = run_process,
    which: Callable[[str], str | None] = shutil.which,
) -> Engine:
    """Build the engine named by ``implement.engine``."""
    if config.engine == "kit":
        return KitEngine(runner=runner, which=which)
    return BuiltinEngine(git=Git(runner, which), runner=runner, which=which)


# --------------------------------------------------------------------------- the test gate

#: "Not executable" and "not found", from a shell and from Windows' cmd.
CANNOT_START = frozenset({126, 127, 9009})


class TestGate:
    """Runs the project's tests the same way for every engine."""

    def __init__(self, git: Git, runner: ProcRunner, which: Callable[[str], str | None]) -> None:
        self._git = git
        self._runner = runner
        self._which = which

    def _start(self, command: str, cwd: Path, cfg: FactoryConfig) -> ProcResult:
        try:
            ready = resolve(command, which=self._which, repo=cfg.repo_path, cwd=cwd)
            ready = use_the_copy(ready, repo=cfg.repo_path, cwd=cwd, runner=self._runner)
            return self._runner(
                ready.argv,
                cwd=cwd,
                timeout=cfg.test_timeout,
                env=clean_env(cfg.test_env, ready.env),
            )
        except (CommandNotFound, ProcessStartError) as exc:
            raise FactoryError(
                Status.PREFLIGHT_FAILED, f"command {command!r} cannot be started: {exc}"
            ) from exc

    def setup(self, cwd: Path, cfg: FactoryConfig, log: Path) -> CheckRecord | None:
        """Run ``repository.setup_cmd``, for example ``npm ci``. None when there is none."""
        if not cfg.setup_cmd.strip():
            return None
        return self._record("setup", cfg.setup_cmd, self._start(cfg.setup_cmd, cwd, cfg), cfg, log)

    def tests(self, cwd: Path, cfg: FactoryConfig, label: str, log: Path) -> CheckRecord:
        """Run ``repository.test_cmd`` in ``cwd``."""
        return self._record(label, cfg.test_cmd, self._start(cfg.test_cmd, cwd, cfg), cfg, log)

    @staticmethod
    def _record(
        label: str, command: str, result: ProcResult, cfg: FactoryConfig, log: Path
    ) -> CheckRecord:
        text = result.stdout + (("\n" + result.stderr) if result.stderr else "")
        if result.timed_out:
            text += f"\n[factory] the command timed out after {cfg.test_timeout}s and was killed\n"
        log.write_text(text, encoding="utf-8", newline="\n")
        code = -1 if result.timed_out else result.exit_code
        return CheckRecord(label, command, code, result.duration, log.name)

    def on_fresh_copy(
        self, cfg: FactoryConfig, commit: str, label: str, log: Path, before: int | None
    ) -> CheckRecord:
        """Test a clean checkout of exactly ``commit``: what is delivered, and nothing else.

        ``before`` is how many tests passed on the untouched code. Fewer now means that the exit
        code does not cover the tests it used to, so the check fails even when it is 0.
        """
        folder = log.parent / "fresh"
        try:
            with fresh_copy(self._git, cfg.repo_path, commit, folder) as copy:
                ready = self.setup(copy, cfg, log.with_name(log.stem + "-setup.txt"))
                if ready is not None and ready.exit_code != 0:
                    ready.note = f"fresh copy of {commit[:8]}"
                    return ready
                links = linked_packages(copy, cfg.repo_path)
                if links:
                    raise FactoryError(
                        Status.PREFLIGHT_FAILED,
                        f"the tests would use the original {', '.join(links[:3])} instead of the "
                        "changed code, because node_modules links to it. Set repository.setup_cmd, "
                        'for example "npm ci", so that each copy gets its own node_modules',
                    )
                record = self.tests(copy, cfg, label, log)
        except GitError as exc:
            raise FactoryError(
                Status.IMPLEMENT_FAILED,
                f"cannot make a fresh copy to test: {exc} {exc.detail}".strip(),
            ) from exc
        output = log.read_text(encoding="utf-8", errors="replace")
        after, skipped = passed_tests(output), skipped_tests(output)
        record.note = f"fresh copy of {commit[:8]}"
        if after is not None:
            record.note += f", {after} passed" + (f", {skipped} skipped" if skipped else "")
            record.note += f" ({before} before)" if before is not None else ""
        if record.exit_code == 0 and before and (after is None or after < before):
            seen = "no count of passed tests" if after is None else f"only {after} passed"
            record.exit_code = 1
            record.note += "; the command exited 0 without running every earlier test"
            with log.open("a", encoding="utf-8", newline="\n") as handle:
                handle.write(
                    f"\n[factory] {before} tests passed before this change, but this run shows "
                    f"{seen}. Exit code 0 is not accepted.\n"
                )
        return record


_FAILED_TEST = re.compile(r"^\s*(?:FAILED|ERROR|FAIL:?|not ok|✖|●|\u00d7)\s+(?!tests?:?\s*$)\S.*")


def failed_tests(log: str) -> list[str]:
    """The lines of a log that name a failed test."""
    lines = (line.strip()[:160] for line in log.splitlines())
    return list(dict.fromkeys(line for line in lines if _FAILED_TEST.match(line)))


def test_failures(log: str, most: int = 3) -> str:
    """The tests a log names as failed, or else its last line."""
    lines = [line.strip() for line in log.splitlines() if line.strip()]
    named = failed_tests(log)
    if named:
        more = f" and {len(named) - most} more" if len(named) > most else ""
        return "failed: " + " | ".join(named[:most]) + more
    return f"the tests ended with: {lines[-1][:200] if lines else 'no output'}"


def failure_reason(result: ProcResult, limit: int = 300) -> str:
    """Why a program stopped: its own error in JSON output, or else the last thing it said."""
    report = last_json_object(result.stdout) or {}
    error = report.get("error")
    for said in (report.get("result"), error, report.get("message")):
        if isinstance(said, dict):
            said = said.get("message")
        if isinstance(said, str) and said.strip():
            return " ".join(said.split())[:limit]
    said = result.stderr.strip() or result.stdout.strip()
    return " ".join(said.split())[-limit:] or "it said nothing"


# --------------------------------------------------------------------------- kit adapter


_NOT_THE_BUILDERS = "made-by-setup.json"


def own_edits(git: Git, worktree: Path, artifacts: Path) -> list[str]:
    """Files in the run's folder that somebody changed after the factory made its commit."""
    if not (worktree / ".git").exists():
        return []
    changed = git.out(["diff", "--name-only", "-z", "HEAD"], worktree).split("\0")
    if (artifacts / _NOT_THE_BUILDERS).is_file():
        made = _read_made(artifacts / _NOT_THE_BUILDERS)
        listed = git.out(["ls-files", "--others", "--exclude-standard", "-z"], worktree)
        changed += [p for p in listed.split("\0") if p not in made and not is_leftover(p)]
    return [p for p in changed if p]


def _read_made(path: Path) -> dict[str, list[int]]:
    try:
        return dict(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return {}


def _name_of(failure: str) -> str:
    """A failed test without its message: ``FAILED tests/test_a.py::test_b - assert ...``."""
    return re.sub(r"\s+(?:- .*|\([\d.]+ ?m?s\))$", "", failure)


class KitOutputError(ValueError):
    """The kit's last stdout line was not the documented JSON summary."""


@dataclass(frozen=True)
class KitSummary:
    """The kit's ``--json`` summary line."""

    run_id: str
    status: str
    exit_code: int
    record_path: str


def parse_kit_summary(stdout: str) -> KitSummary:
    """Parse the last non-empty stdout line as the kit's JSON summary."""
    lines = [ln for ln in stdout.splitlines() if ln.strip()]
    if not lines:
        raise KitOutputError("the kit printed nothing on stdout")
    try:
        data = json.loads(lines[-1])
    except json.JSONDecodeError as exc:
        raise KitOutputError(f"last stdout line is not JSON: {lines[-1][:120]!r}") from exc
    if not isinstance(data, dict):
        raise KitOutputError("last stdout line is not a JSON object")
    run_id, status = data.get("run_id"), data.get("status")
    exit_code, record = data.get("exit_code"), data.get("record_path")
    if not isinstance(run_id, str) or not isinstance(status, str):
        raise KitOutputError("summary lacks string 'run_id' or 'status'")
    if isinstance(exit_code, bool) or not isinstance(exit_code, int):
        raise KitOutputError("summary lacks an integer 'exit_code'")
    if not isinstance(record, str):
        raise KitOutputError("summary lacks a string 'record_path'")
    return KitSummary(run_id=run_id, status=status, exit_code=exit_code, record_path=record)


def _as_dict(value: object) -> dict[str, object]:
    return value if isinstance(value, dict) else {}


def _read_kit_record(repo: Path, record_path: str) -> dict[str, object] | None:
    path = Path(record_path)
    if not path.is_absolute():
        path = repo / path
    if path.is_dir():
        path = path / "record.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _kit_goal(req: EngineRequest) -> str:
    """The goal within the kit's limit, with any retry notice kept at the end."""
    if not req.notice:
        return contract.clip(req.goal, KIT_GOAL_LIMIT)
    notice = "\n\n" + contract.clip(req.notice, KIT_GOAL_LIMIT // 4)
    return contract.clip(req.goal, KIT_GOAL_LIMIT - len(notice)) + notice


def _number(value: object, default: float = 0.0) -> float:
    if isinstance(value, int | float) and not isinstance(value, bool):
        return float(value)
    return default


def _kit_reason(record: dict[str, object]) -> str:
    """Why the kit stopped, from its record."""
    attempts = record.get("attempts")
    last = _as_dict(attempts[-1]) if isinstance(attempts, list) and attempts else {}
    gate = _as_dict(last.get("gate"))
    violations = gate.get("integrity_violations")
    if isinstance(violations, list) and violations:
        return "; ".join(str(v) for v in violations[:3])
    if isinstance(gate.get("exit_code"), int) and gate["exit_code"] != 0:
        return f"the tests exited {gate['exit_code']}"
    for turn in last.values():
        denied = _as_dict(turn).get("denied_actions")
        if isinstance(denied, list) and denied:
            return f"the agent was denied: {str(denied[0])[:200]}"
    return ""


def _kit_invocations(record: dict[str, object], req: EngineRequest) -> list[Invocation]:
    """The kit's own agent calls. The kit records tokens but no model names."""
    calls: list[tuple[str, str, str, dict[str, object]]] = []
    engine = req.worker.harness
    attempts = record.get("attempts")
    for attempt in attempts if isinstance(attempts, list) else []:
        turn = _as_dict(_as_dict(attempt).get(engine))
        if turn:
            calls.append((req.worker.name, req.worker.role, engine, turn))
    rounds = _as_dict(record.get("review")).get("rounds")
    for item in rounds if isinstance(rounds, list) else []:
        turn = _as_dict(item)
        if turn:
            reviewer = str(turn.get("reviewer") or req.config.reviewer)
            calls.append(("kit review", "review", reviewer, turn))
    return [
        make_invocation(
            usage_from_counts(turn.get("usage")),
            seq=req.seq,
            stage=req.stage.name,
            worker=worker,
            role=role,
            harness=harness,
            asked=None,
            duration=_number(turn.get("duration_s")),
            exit_code=int(_number(turn.get("exit_code"), -1)),
        )
        for worker, role, harness, turn in calls
    ]


class KitEngine:
    """Runs ``multiagent-kit run`` and maps its statuses onto factory outcomes."""

    def __init__(
        self,
        runner: ProcRunner = run_process,
        which: Callable[[str], str | None] = shutil.which,
        binary: str = KIT_BINARY,
    ) -> None:
        self._runner = runner
        self._which = which
        self._binary = binary
        self._git = Git(runner, which)
        self._gate = TestGate(self._git, runner, which)

    def build_argv(self, exe: str, req: EngineRequest) -> list[str]:
        """The exact kit command line (exposed for tests)."""
        cfg = req.config
        goal = _kit_goal(req)
        argv = [
            exe,
            "run",
            "--repo",
            str(cfg.repo_path),
            "--goal",
            goal,
            "--engine",
            req.worker.harness,
            "--reviewer",
            cfg.reviewer,
            "--timeout",
            str(cfg.timeout),
            "--max-attempts",
            str(cfg.max_attempts),
            "--json",
        ]
        if cfg.test_cmd.strip():
            argv += ["--test-cmd", cfg.test_cmd]
        return argv

    def implement(self, req: EngineRequest) -> EngineOutcome:
        exe = self._which(self._binary)
        if exe is None:
            raise FactoryError(
                Status.PREFLIGHT_FAILED,
                f"engine 'kit' needs '{self._binary}' on PATH (or set implement.engine = \"builtin\")",
            )
        cfg = req.config
        argv = self.build_argv(exe, req)
        (req.run_dir / "kit-goal.md").write_text(_kit_goal(req), encoding="utf-8", newline="\n")
        outer = cfg.timeout * cfg.max_attempts + 900
        try:
            result = self._runner(argv, cwd=cfg.repo_path, timeout=outer, env=agent_env())
        except ProcessStartError as exc:
            raise FactoryError(Status.PREFLIGHT_FAILED, str(exc)) from exc
        base = f"stages/{req.seq:02d}-{req.stage.name}"
        folder = req.run_dir / base
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "kit-stdout.txt").write_text(result.stdout, encoding="utf-8", newline="\n")
        (folder / "kit-stderr.txt").write_text(result.stderr, encoding="utf-8", newline="\n")
        if result.timed_out:
            raise FactoryError(
                Status.WORKER_FAILED,
                f"multiagent-kit timed out after {outer}s; its last words: {failure_reason(result)}",
            )
        try:
            summary = parse_kit_summary(result.stdout)
        except KitOutputError as exc:
            return EngineOutcome(False, f"kit_output_invalid: {exc}", summary=str(exc))
        if summary.exit_code != result.exit_code:
            return EngineOutcome(
                False,
                f"kit_exit_mismatch: process exited {result.exit_code} but reported "
                f"{summary.exit_code} (status {summary.status})",
                record=summary.record_path,
            )
        record = _read_kit_record(cfg.repo_path, summary.record_path)
        outcome = self._outcome_from_record(summary, record, cfg)
        outcome.invocations = _kit_invocations(record or {}, req)
        if summary.status not in KIT_SUCCESS:
            outcome.success = False
            outcome.detail = f"kit:{summary.status}"
            outcome.summary = f"multiagent-kit finished with status {summary.status}: " + (
                _kit_reason(record or {}) or failure_reason(result)
            )
            return outcome
        outcome.success = True
        outcome.detail = f"kit:{summary.status}"
        outcome.summary = f"multiagent-kit finished with status {summary.status}"
        if summary.status == "passed_unreviewed":
            outcome.not_verified.append(
                "The kit skipped its independent review (passed_unreviewed)."
            )
        self._confirm(req, outcome)
        return outcome

    def _confirm(self, req: EngineRequest, outcome: EngineOutcome) -> None:
        """Check the kit's branch the way the factory checks its own: rules, then a fresh copy."""
        cfg = req.config
        try:
            head = self._git.commit_sha(cfg.repo_path, f"refs/heads/{outcome.branch}")
            base = outcome.base_commit or self._git.commit_sha(cfg.repo_path, cfg.base_branch)
            changed, problems = change_problems(
                self._git, cfg.repo_path, base, head, cfg, setup_only=True
            )
        except GitError as exc:
            outcome.success = False
            outcome.detail = f"kit_branch_unreadable: {exc}"
            return
        outcome.head_commit, outcome.base_commit = head, base
        if problems:
            outcome.success = False
            outcome.detail = problems[0]
            return
        if note := changed_tests_note(changed):
            outcome.not_verified.append(note)
        if not cfg.test_cmd.strip():
            outcome.not_verified.append(
                "The factory did not repeat the tests: repository.test_cmd is not set."
            )
            return
        folder = req.run_dir / "implement"
        folder.mkdir(parents=True, exist_ok=True)
        check = self._gate.on_fresh_copy(
            cfg, head, "gate tests (factory)", folder / f"{req.seq:02d}-kit-gate.txt", None
        )
        outcome.checks.append(check)
        if check.exit_code != 0:
            outcome.success = False
            outcome.detail = "the kit passed, but the tests fail on a fresh copy of its branch"

    @staticmethod
    def _outcome_from_record(
        summary: KitSummary, record: dict[str, object] | None, cfg: FactoryConfig
    ) -> EngineOutcome:
        outcome = EngineOutcome(False, "", record=summary.record_path)
        if record is None:
            outcome.branch = f"team/{summary.run_id}"
            outcome.not_verified.append(
                f"The kit record at {summary.record_path!r} could not be read, so the branch name "
                f"'team/{summary.run_id}' comes from the kit's documented naming, not its record."
            )
            return outcome
        outcome.branch = str(record.get("branch") or f"team/{summary.run_id}")
        outcome.base_commit = str(record.get("base_commit") or "")
        outcome.worktree = str(record.get("worktree") or "")
        baseline = _as_dict(record.get("baseline"))
        if isinstance(baseline.get("exit_code"), int):
            outcome.checks.append(
                CheckRecord(
                    "baseline tests (kit)",
                    cfg.test_cmd or "(kit team.toml test_cmd)",
                    int(str(baseline["exit_code"])),
                    float(str(baseline.get("duration_s", 0))),
                    str(baseline.get("output_path", "")),
                )
            )
        attempts = record.get("attempts")
        if isinstance(attempts, list) and attempts:
            last = _as_dict(attempts[-1])
            gate = _as_dict(last.get("gate"))
            outcome.head_commit = str(gate.get("head_commit") or "")
            if isinstance(gate.get("exit_code"), int):
                outcome.checks.append(
                    CheckRecord(
                        f"gate tests (kit attempt {len(attempts)})",
                        cfg.test_cmd or "(kit team.toml test_cmd)",
                        int(str(gate["exit_code"])),
                        float(str(last.get("duration_s", 0))),
                        "",
                    )
                )
        review = _as_dict(record.get("review"))
        rounds = review.get("rounds")
        if isinstance(rounds, list) and rounds:
            last_round = _as_dict(rounds[-1])
            verdict = _as_dict(last_round.get("verdict"))
            approved = verdict.get("approved")
            text = str(verdict.get("summary") or "").strip()
            outcome.review_notes.append(
                f"kit review ({cfg.reviewer}), round {len(rounds)}: "
                f"{'approved' if approved is True else 'not approved'}"
                + (f" - {text}" if text else "")
            )
        return outcome


# --------------------------------------------------------------------------- builtin engine


class BuiltinEngine:
    """Worktree + baseline + implementer + change rules + fresh-copy test gate + retries."""

    def __init__(
        self,
        git: Git,
        runner: ProcRunner = run_process,
        which: Callable[[str], str | None] = shutil.which,
    ) -> None:
        self._git = git
        self._gate = TestGate(git, runner, which)

    def _added(self, wt: Path, base: str, head: str) -> list[tuple[str, str]]:
        return added_lines(self._git.out(["diff", *_EVERY_LINE, base, head], wt))

    def _untracked(self, wt: Path) -> dict[str, list[int]]:
        """New files that git would take in, each with its size and time of change."""
        found: dict[str, list[int]] = {}
        listed = self._git.out(["ls-files", "--others", "--exclude-standard", "-z"], wt)
        for path in filter(None, listed.split("\0")):
            try:
                info = (wt / path).lstat()
                found[path] = [info.st_size, info.st_mtime_ns]
            except OSError:
                found[path] = []
        return found

    def _ignored(self, wt: Path) -> list[str]:
        """Files that git ignores in the worktree, without the ones that tools always make."""
        ignored = self._git.out(
            ["ls-files", "--others", "--ignored", "--exclude-standard", "--directory", "-z"], wt
        ).split("\0")
        return [p for p in ignored if p and not is_leftover(p + "x" if p.endswith("/") else p)]

    def _commit(
        self,
        wt: Path,
        message: str,
        branch: str,
        base: str,
        made_earlier: Mapping[str, list[int]] | None = None,
    ) -> tuple[list[str], list[str]]:
        """Make the change one commit on ``branch``. Returns (left out, ignored by git).

        One commit, because an earlier attempt may hold a key that was rejected, and a push sends
        every commit. This also takes in commits that the builder made itself, wherever it made
        them. Uses the repo's identity, or a neutral one if unset.
        """
        git = self._git
        if not (wt / ".git").exists():  # git would use the repository around it: the user's own
            raise GitError(f"{wt} is no longer a worktree")
        if git.run(["symbolic-ref", "-q", "--short", "HEAD"], wt).stdout.strip() != branch:
            git.out(["checkout", "-q", "-B", branch], wt)
        git.out(["reset", "-q", "--soft", base], wt)
        staged = git.out(["diff", "--cached", "--name-only", "--diff-filter=A", "-z"], wt)
        made = [p for p in staged.split("\0") if p and is_leftover(p)]
        if made:
            git.out(["--literal-pathspecs", "rm", "-q", "--cached", "--", *made], wt)
        git.out(["add", "-u"], wt)
        new = self._untracked(wt)
        ours = made_earlier or {}  # by setup_cmd or the first tests, and not touched since
        wanted = [p for p in new if not is_leftover(p) and ours.get(p) != new[p]]
        if wanted:
            added = git.run(
                ["--literal-pathspecs", "add", "--pathspec-from-file=-", "--pathspec-file-nul"],
                wt,
                input_text="\0".join(wanted),
            )
            if added.exit_code != 0:
                raise GitError("git add failed", detail=added.stderr.strip())
        hidden = self._ignored(wt)
        left_out = [p for p in new if is_leftover(p)]
        if git.run(["diff", "--cached", "--quiet"], wt).exit_code == 0:
            return left_out, hidden
        result = git.run(["commit", "-q", "-m", message], wt)
        if result.exit_code != 0 and _identity_missing(result.stderr + result.stdout):
            result = git.run([*NEUTRAL_IDENTITY, "commit", "-q", "-m", message], wt)
        if result.exit_code != 0:
            raise GitError("git commit failed", detail=(result.stderr or result.stdout).strip())
        return left_out, hidden

    def _open_worktree(self, req: EngineRequest) -> tuple[Path, str, str, bool]:
        """``(worktree, branch, base commit, untouched)``, reusing what an interrupted try left."""
        git, repo = self._git, req.config.repo_path
        if req.previous and ready_worktree(Path(req.previous.worktree)):
            return Path(req.previous.worktree), req.previous.branch, req.previous.base_commit, False
        base = git.commit_sha(repo, req.config.base_branch)
        branch = f"factory/{req.run_id}"
        wt = req.run_dir / "worktree"
        if git.branch_exists(repo, branch):
            base = git.out(["merge-base", base, branch], repo).strip()
            if not ready_worktree(wt):
                drop_worktree(git, repo, wt)
                git.run(["worktree", "prune"], repo)
                number = 1
                while wt.exists():  # the rest of a folder that something still holds
                    number += 1
                    wt = req.run_dir / f"worktree-{number}"
                git.out(["worktree", "add", "-q", str(wt), branch], repo)
            return wt, branch, base, False
        git.out(["worktree", "add", "-q", "-b", branch, str(wt), base], repo)
        return wt, branch, base, True

    def implement(self, req: EngineRequest) -> EngineOutcome:
        artifacts = req.run_dir / "implement"
        artifacts.mkdir(parents=True, exist_ok=True)
        try:
            wt, branch, base_commit, untouched = self._open_worktree(req)
        except GitError as exc:
            raise FactoryError(
                Status.PREFLIGHT_FAILED, f"cannot create the worktree: {exc} {exc.detail}".strip()
            ) from exc

        outcome = EngineOutcome(
            success=False,
            detail="",
            branch=branch,
            base_commit=base_commit,
            worktree=str(wt),
            record=str(artifacts),
        )
        try:
            return self._attempts(req, outcome, wt, artifacts, untouched=untouched)
        except FactoryError as exc:
            raise EngineStopped(exc.status, exc.message, outcome) from exc
        except KeyboardInterrupt as exc:
            raise EngineStopped(Status.INTERRUPTED, "stopped by the user", outcome) from exc
        except (HarnessError, ProcessStartError) as exc:
            raise EngineStopped(
                Status.WORKER_FAILED, f"implementer could not run: {exc}", outcome
            ) from exc

    def _attempts(
        self,
        req: EngineRequest,
        outcome: EngineOutcome,
        wt: Path,
        artifacts: Path,
        *,
        untouched: bool,
    ) -> EngineOutcome:
        """Attempt, check and retry with feedback, filling in ``outcome`` as evidence arrives."""
        cfg = req.config
        git = self._git
        base_commit = outcome.base_commit
        checks = outcome.checks
        visit = req.seq
        baseline = artifacts / "baseline.txt"
        if req.previous is None or not baseline.is_file():
            earlier = self._untracked(wt)
            ready = self._gate.setup(wt, cfg, artifacts / f"{visit:02d}-setup.txt")
            if ready is not None:
                checks.append(ready)
                if ready.exit_code != 0:
                    raise FactoryError(
                        Status.PREFLIGHT_FAILED,
                        f"repository.setup_cmd exited {ready.exit_code} on the untouched code; "
                        f"see {ready.log}",
                    )
            first = (
                self._gate.tests(wt, cfg, "baseline tests", baseline)
                if untouched
                else self._gate.on_fresh_copy(cfg, base_commit, "baseline tests", baseline, None)
            )
            checks.append(first)
            if first.exit_code in CANNOT_START:
                raise FactoryError(
                    Status.PREFLIGHT_FAILED,
                    f"repository.test_cmd exited {first.exit_code} on the untouched code, which "
                    f"means a program was not found; see {first.log}",
                )
            if untouched:  # such as a lock file that an install rewrote
                git.run(["checkout", "-q", "--", "."], wt)
            made = {k: v for k, v in self._untracked(wt).items() if earlier.get(k) != v}
            (artifacts / _NOT_THE_BUILDERS).write_text(json.dumps(made), encoding="utf-8")
        before = None
        before_known = baseline.is_file()
        if before_known:
            before = passed_tests(baseline.read_text(encoding="utf-8", errors="replace"))
        old_log = baseline.read_text(encoding="utf-8", errors="replace") if before_known else ""
        old_failures = {_name_of(f) for f in failed_tests(old_log)}
        feedback = req.notice
        red = bool(old_failures) or any(
            c.name == "baseline tests" and c.exit_code != 0 for c in checks
        )
        if red:
            feedback = (
                f"{feedback}\n\n# The tests already failed before your change\n"
                "The factory accepts a change only when every test passes. "
                + contract.untrusted("baseline", test_failures(old_log, most=10))
            ).strip()
        subject = Cleaner(cfg.repo_path)(req.item.title)[:72].strip() or "Change by the factory"
        last_detail = "gate_failed"
        summary = ""
        ignored_before = self._ignored(wt)
        for attempt in range(1, cfg.max_attempts + 1):
            prompt = contract.build_worker_prompt(
                worker=req.worker,
                skills=req.skills,
                stage=req.stage,
                item=req.item,
                prior=req.prior,
                answers=req.answers,
                extra=feedback,
            )
            tag = f"{visit:02d}-attempt-{attempt}"
            (artifacts / f"{tag}-prompt.md").write_text(prompt, encoding="utf-8", newline="\n")
            started = time.monotonic()
            result = req.harness.invoke(
                prompt,
                cwd=wt,
                timeout=cfg.timeout,
                schema=contract.load_schema("stage-result"),
                model=req.worker.model,
                writable=True,
            )
            (artifacts / f"{tag}-stdout.txt").write_text(
                result.stdout, encoding="utf-8", newline="\n"
            )
            (artifacts / f"{tag}-stderr.txt").write_text(
                result.stderr, encoding="utf-8", newline="\n"
            )
            outcome.invocations.append(
                make_invocation(
                    req.harness.usage(result),
                    seq=visit,
                    stage=req.stage.name,
                    worker=req.worker.name,
                    role=req.worker.role,
                    harness=req.worker.harness,
                    asked=req.worker.model,
                    duration=result.duration,
                    exit_code=result.exit_code,
                )
            )
            if result.timed_out:
                raise FactoryError(
                    Status.WORKER_FAILED,
                    f"implementer ({req.harness.name}) timed out after {cfg.timeout}s "
                    f"(defaults.timeout); its last words: {failure_reason(result)}",
                )
            if result.exit_code != 0:
                raise FactoryError(
                    Status.WORKER_FAILED,
                    f"implementer ({req.harness.name}) exited {result.exit_code}: "
                    f"{failure_reason(result)}",
                )
            unfinished = ""
            try:
                answer = contract.parse_stage_result(req.harness.extract(result))
                summary, outcome.questions = answer.summary, answer.questions
                if answer.route not in {r.to for r in req.stage.routes}:
                    unfinished = "you did not choose the route that means the work is finished"
            except OutputInvalid as exc:
                summary = "(the implementer's answer could not be read)"
                unfinished = f"your answer could not be read: {exc}"
            try:
                left_out, hidden = self._commit(
                    wt,
                    f"{subject}\n\nMade by multiagent-factory in run {req.run_id}.",
                    outcome.branch,
                    base_commit,
                    _read_made(artifacts / _NOT_THE_BUILDERS),
                )
                head = git.commit_sha(wt, "HEAD")
                changed, violations = change_problems(git, wt, base_commit, head, cfg)
            except GitError as exc:
                raise FactoryError(
                    Status.IMPLEMENT_FAILED,
                    f"git failed while committing the attempt: {exc} {exc.detail}",
                ) from exc
            outcome.left_out = left_out
            outcome.head_commit = head
            if violations or unfinished:
                rejected = list(violations)
                if unfinished:
                    rejected.append(f"unfinished: {unfinished}")
                last_detail = rejected[0].split(":", 1)[0]
                outcome.detail = rejected[0]
                feedback = (
                    "# Previous attempt was rejected by the factory\n"
                    + "\n".join(f"- {v}" for v in rejected)
                    + "\nFix this. Do not edit protected files or files that decide how tests run, "
                    "do not add skip markers, and make a real change. Your earlier edits are still "
                    "in the working tree. If the work cannot be done within these rules, set "
                    '"route" to "" and say why in "questions".'
                )
                checks.append(
                    CheckRecord(
                        f"change rules (attempt {attempt})",
                        "diff rules",
                        1,
                        time.monotonic() - started,
                        "",
                        "; ".join(rejected)[:300],
                    )
                )
                continue
            gate = self._gate.on_fresh_copy(
                cfg,
                head,
                f"gate tests (attempt {attempt})",
                artifacts / f"{tag}-gate.txt",
                before,
            )
            checks.append(gate)
            if gate.exit_code == 0:
                outcome.success = True
                outcome.detail = f"passed on attempt {attempt}"
                after = passed_tests((artifacts / gate.log).read_text("utf-8", errors="replace"))
                notes = (
                    changed_tests_note(changed),
                    idle_tests_note(changed, before, after),
                    undeclared_note(self._added(wt, base_commit, head), wt, cfg.repo_path),
                    ignored_note([p for p in hidden if p not in ignored_before]),
                )
                outcome.not_verified += [note for note in notes if note]
                outcome.summary = summary
                return outcome
            last_detail = "gate_failed"
            log = (artifacts / gate.log).read_text(encoding="utf-8", errors="replace")
            outcome.detail = f"gate_failed: {gate.note}; {test_failures(log)}"
            failures = {_name_of(f) for f in failed_tests(log)}
            if (
                red and failures <= old_failures and bool(failures) == bool(old_failures)
            ):  # more tries would only cost more
                last_detail = (
                    "gate_failed: the tests failed before the change too, so no change is "
                    f"accepted until they pass; fix that first, or ask for it in a request. {test_failures(log)}"
                )
                outcome.detail = last_detail
                outcome.summary = summary
                return outcome
            feedback = (
                "# Previous attempt failed the test gate\n"
                f"The factory ran `{gate.command}` on a fresh copy of the files you changed. It "
                f"exited {gate.exit_code}."
                + (
                    " Git ignores these files in your folder, so they are not part of the change: "
                    + ", ".join(hidden[:10])
                    + "."
                    if hidden
                    else ""
                )
                + " Last output:\n"
                + contract.untrusted("test-output", contract.tail_bytes(log, FEEDBACK_BYTES))
            )
        reason = outcome.detail.partition(": ")[2]
        why = f" ({reason})" if reason else ""
        outcome.detail = f"{last_detail} after {cfg.max_attempts} attempts{why}"
        outcome.summary = summary
        return outcome
