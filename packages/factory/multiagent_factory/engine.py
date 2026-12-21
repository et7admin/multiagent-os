"""Implementation engines: the ``multiagent-kit`` adapter and the builtin gated engine.

The builtin engine is a lighter gate for people who do not have the kit. It is NOT a
security sandbox: the agent runs with your user's permissions inside a git worktree.
"""

from __future__ import annotations

import json
import re
import shutil
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from multiagent_factory import contract
from multiagent_factory.blueprint import Stage
from multiagent_factory.config import FactoryConfig, Skill, Worker
from multiagent_factory.harness import Harness, HarnessError, OutputInvalid
from multiagent_factory.proc import (
    ProcessStartError,
    ProcResult,
    ProcRunner,
    run_process,
    split_command,
)
from multiagent_factory.records import Answer, CheckRecord, Invocation, StageEntry, WorkItem
from multiagent_factory.statuses import FactoryError, Status
from multiagent_factory.usage import make_invocation, usage_from_counts

FORBIDDEN_ADDED: tuple[str, ...] = (
    "pytest.mark.skip",
    "xfail",
    "unittest.skip",
    "# noqa",
    "# type: ignore",
)
FEEDBACK_BYTES = 8 * 1024
GATE_TIMEOUT = 600
GIT_TIMEOUT = 120
KIT_BINARY = "multiagent-kit"
KIT_GOAL_LIMIT = 20_000
KIT_SUCCESS = frozenset({"passed", "passed_unreviewed"})


# --------------------------------------------------------------------------- git helpers


class GitError(Exception):
    """A git command failed."""

    def __init__(self, message: str, detail: str = "") -> None:
        super().__init__(message)
        self.detail = detail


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

    def run(self, args: Sequence[str], cwd: Path, *, timeout: int = GIT_TIMEOUT) -> ProcResult:
        """Run git and return the raw result."""
        exe = self._which("git")
        if exe is None:
            raise GitError("git is not on PATH")
        try:
            return self._runner([exe, *args], cwd=cwd, timeout=timeout)
        except ProcessStartError as exc:
            raise GitError(str(exc)) from exc

    def out(self, args: Sequence[str], cwd: Path, *, timeout: int = GIT_TIMEOUT) -> str:
        """Run git and return stdout; raise :class:`GitError` on a non-zero exit."""
        result = self.run(args, cwd, timeout=timeout)
        if result.timed_out or result.exit_code != 0:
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
        """``(clean, detail)``; ignores the factory's own ``.factory/`` folder."""
        out = self.out(["status", "--porcelain", "--", ".", ":(exclude).factory"], path)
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


# --------------------------------------------------------------------------- integrity


def glob_to_regex(pattern: str) -> re.Pattern[str]:
    """Translate a path glob (``*``, ``**``, ``?``) to a regex over ``/``-separated paths."""
    out: list[str] = []
    i = 0
    while i < len(pattern):
        ch = pattern[i]
        if ch == "*":
            if pattern.startswith("**/", i):
                out.append("(?:.*/)?")
                i += 3
                continue
            if pattern.startswith("**", i):
                out.append(".*")
                i += 2
                continue
            out.append("[^/]*")
        elif ch == "?":
            out.append("[^/]")
        else:
            out.append(re.escape(ch))
        i += 1
    return re.compile("^" + "".join(out) + "$")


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


def is_protected(path: str, patterns: Sequence[str]) -> bool:
    """True when ``path`` (repo-relative) matches any protected glob."""
    normal = path.replace("\\", "/")
    return any(glob_to_regex(p).match(normal) for p in patterns)


def parse_name_status(raw: str) -> list[tuple[str, str]]:
    """Parse ``git diff --name-status -z`` output into ``(status, path)`` pairs."""
    tokens = [t for t in raw.split("\0") if t != ""]
    return [(tokens[i], tokens[i + 1]) for i in range(0, len(tokens) - 1, 2)]


def added_lines(diff_text: str) -> list[tuple[str, str]]:
    """``(file, line)`` for each added line of a unified diff."""
    rows: list[tuple[str, str]] = []
    current = ""
    for line in diff_text.splitlines():
        if line.startswith("+++ "):
            target = line[4:]
            current = target[2:] if target.startswith("b/") else target
        elif line.startswith("+") and not line.startswith("+++"):
            rows.append((current, line[1:]))
    return rows


def integrity_violations(
    changes: Sequence[tuple[str, str]],
    added: Sequence[tuple[str, str]],
    protected: Sequence[str],
) -> list[str]:
    """Rules of the gate: no empty diff, no edits to pre-existing protected files, no skip markers."""
    problems: list[str] = []
    if not changes:
        return ["empty_diff: the attempt changed nothing"]
    for status, path in changes:
        if status != "A" and is_protected(path, protected):
            problems.append(f"protected_path: {path} already existed and matches a protected glob")
    for file, text in added:
        for marker in FORBIDDEN_ADDED:
            if marker in text:
                problems.append(f"skip_marker: {file} adds a line containing {marker!r}")
    return problems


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
    return BuiltinEngine(git=Git(runner, which), runner=runner)


# --------------------------------------------------------------------------- kit adapter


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
            result = self._runner(argv, cwd=cfg.repo_path, timeout=outer)
        except ProcessStartError as exc:
            raise FactoryError(Status.PREFLIGHT_FAILED, str(exc)) from exc
        base = f"stages/{req.seq:02d}-{req.stage.name}"
        folder = req.run_dir / base
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "kit-stdout.txt").write_text(result.stdout, encoding="utf-8", newline="\n")
        (folder / "kit-stderr.txt").write_text(result.stderr, encoding="utf-8", newline="\n")
        if result.timed_out:
            raise FactoryError(Status.WORKER_FAILED, f"multiagent-kit timed out after {outer}s")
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
            outcome.summary = f"multiagent-kit finished with status {summary.status}"
            return outcome
        outcome.success = True
        outcome.detail = f"kit:{summary.status}"
        outcome.summary = f"multiagent-kit finished with status {summary.status}"
        if summary.status == "passed_unreviewed":
            outcome.not_verified.append(
                "The kit skipped its independent review (passed_unreviewed)."
            )
        return outcome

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
    """Worktree + baseline + implementer + integrity checks + test gate + bounded retries."""

    def __init__(self, git: Git, runner: ProcRunner = run_process) -> None:
        self._git = git
        self._runner = runner

    def _run_tests(self, cwd: Path, test_cmd: str, label: str, log: Path) -> CheckRecord:
        argv = split_command(test_cmd)
        if not argv:
            raise FactoryError(Status.PREFLIGHT_FAILED, "repository.test_cmd is empty")
        try:
            result = self._runner(argv, cwd=cwd, timeout=GATE_TIMEOUT)
        except ProcessStartError as exc:
            raise FactoryError(
                Status.PREFLIGHT_FAILED, f"test command cannot be started: {exc}"
            ) from exc
        text = result.stdout + (("\n" + result.stderr) if result.stderr else "")
        if result.timed_out:
            text += f"\n[factory] test command timed out after {GATE_TIMEOUT}s and was killed\n"
        log.write_text(text, encoding="utf-8", newline="\n")
        code = -1 if result.timed_out else result.exit_code
        return CheckRecord(label, test_cmd, code, result.duration, log.name)

    def _commit(self, wt: Path, message: str) -> None:
        """Stage everything and commit it. Uses the repo's identity, or a neutral one if unset."""
        self._git.out(["add", "-A"], wt)
        if not self._git.out(["status", "--porcelain"], wt).strip():
            return
        result = self._git.run(["commit", "-q", "-m", message], wt)
        if result.exit_code != 0 and _identity_missing(result.stderr + result.stdout):
            result = self._git.run([*NEUTRAL_IDENTITY, "commit", "-q", "-m", message], wt)
        if result.exit_code != 0:
            raise GitError("git commit failed", detail=(result.stderr or result.stdout).strip())

    def implement(self, req: EngineRequest) -> EngineOutcome:
        cfg = req.config
        repo = cfg.repo_path
        git = self._git
        artifacts = req.run_dir / "implement"
        artifacts.mkdir(parents=True, exist_ok=True)
        try:
            if req.previous and Path(req.previous.worktree).is_dir():
                wt = Path(req.previous.worktree)
                branch, base_commit = req.previous.branch, req.previous.base_commit
                fresh = False
            else:
                base_commit = git.commit_sha(repo, cfg.base_branch)
                branch = f"factory/{req.run_id}"
                wt = req.run_dir / "worktree"
                git.out(["worktree", "add", "-q", "-b", branch, str(wt), base_commit], repo)
                fresh = True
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
            return self._attempts(req, outcome, wt, artifacts, fresh=fresh)
        except FactoryError as exc:
            raise EngineStopped(exc.status, exc.message, outcome) from exc
        except (HarnessError, ProcessStartError) as exc:
            raise EngineStopped(
                Status.WORKER_FAILED, f"implementer could not run: {exc}", outcome
            ) from exc

    def _attempts(
        self, req: EngineRequest, outcome: EngineOutcome, wt: Path, artifacts: Path, *, fresh: bool
    ) -> EngineOutcome:
        """Attempt, check and retry with feedback, filling in ``outcome`` as evidence arrives."""
        cfg = req.config
        git = self._git
        base_commit = outcome.base_commit
        checks = outcome.checks
        visit = req.seq
        if fresh:
            checks.append(
                self._run_tests(
                    wt, cfg.test_cmd, "baseline tests", artifacts / f"{visit:02d}-baseline.txt"
                )
            )
        feedback = req.notice
        last_detail = "gate_failed"
        summary = ""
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
                    f"implementer ({req.harness.name}) timed out after {cfg.timeout}s",
                )
            if result.exit_code != 0:
                raise FactoryError(
                    Status.WORKER_FAILED,
                    f"implementer ({req.harness.name}) exited {result.exit_code}: "
                    f"{result.stderr.strip()[:300]}",
                )
            try:
                summary = contract.parse_stage_result(req.harness.extract(result)).summary
            except OutputInvalid:
                summary = f"(implementer output was not parseable; raw tail) {result.stdout.strip()[-300:]}"
            try:
                self._commit(wt, f"factory: {req.run_id} attempt {visit}.{attempt}")
                changes = parse_name_status(
                    git.out(
                        ["diff", "--name-status", "--no-renames", "-z", base_commit, "HEAD"], wt
                    )
                )
                added = (
                    added_lines(
                        git.out(
                            ["diff", "-U0", "--no-color", "--no-ext-diff", base_commit, "HEAD"], wt
                        )
                    )
                    if changes
                    else []
                )
            except GitError as exc:
                raise FactoryError(
                    Status.IMPLEMENT_FAILED,
                    f"git failed while committing the attempt: {exc} {exc.detail}",
                ) from exc
            violations = integrity_violations(changes, added, cfg.protected)
            if violations:
                last_detail = violations[0].split(":", 1)[0]
                feedback = (
                    "# Previous attempt was rejected by the factory\n"
                    + "\n".join(f"- {v}" for v in violations)
                    + "\nFix this. Do not edit protected files, do not add skip markers, "
                    "and make a real change."
                )
                checks.append(
                    CheckRecord(
                        f"integrity (attempt {attempt})",
                        "diff rules",
                        1,
                        time.monotonic() - started,
                        "",
                    )
                )
                continue
            try:
                head = git.commit_sha(wt, "HEAD")
            except GitError as exc:
                raise FactoryError(Status.IMPLEMENT_FAILED, f"cannot resolve HEAD: {exc}") from exc
            gate = self._run_tests(
                wt, cfg.test_cmd, f"gate tests (attempt {attempt})", artifacts / f"{tag}-gate.txt"
            )
            checks.append(gate)
            if gate.exit_code == 0:
                outcome.success = True
                outcome.detail = f"passed on attempt {attempt}"
                outcome.summary = summary
                outcome.head_commit = head
                return outcome
            last_detail = "gate_failed"
            log = (artifacts / f"{tag}-gate.txt").read_text(encoding="utf-8", errors="replace")
            feedback = (
                "# Previous attempt failed the test gate\n"
                f"Command `{cfg.test_cmd}` exited {gate.exit_code}. Last output:\n"
                + contract.untrusted("test-output", contract.tail_bytes(log, FEEDBACK_BYTES))
            )
        outcome.detail = f"{last_detail} after {cfg.max_attempts} attempts"
        outcome.summary = summary
        return outcome
