"""The stage loop: run a work item through the blueprint, pause at gates, resume, record.

Every exit from this module is a named status. There is no fallback path that pretends
a stage succeeded.
"""

from __future__ import annotations

import contextlib
import json
import shutil
import time
import traceback
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path

from multiagent_factory import contract
from multiagent_factory.blueprint import END, RouteError, Stage
from multiagent_factory.config import FactoryConfig, Skill, Worker, family
from multiagent_factory.doctor import (
    BASE_PUSHED,
    FAIL,
    WARN,
    Check,
    describe_commits,
    environment_checks,
)
from multiagent_factory.engine import (
    Engine,
    EngineOutcome,
    EngineRequest,
    EngineStopped,
    Git,
    GitError,
    PreviousWork,
    make_engine,
)
from multiagent_factory.github import GitHubClient, GitHubError, Issue
from multiagent_factory.harness import (
    Harness,
    HarnessError,
    HarnessFactory,
    HarnessResult,
    OutputInvalid,
)
from multiagent_factory.proc import ProcessStartError, ProcRunner, run_process
from multiagent_factory.records import (
    Answer,
    Clock,
    Invocation,
    Pause,
    Question,
    RunIdFactory,
    RunState,
    RunStore,
    StageEntry,
    WorkItem,
    iso,
    new_run_id,
    utc_now,
)
from multiagent_factory.statuses import (
    SETUP_FAILURES,
    FactoryError,
    Status,
    exit_code_for,
)
from multiagent_factory.usage import (
    describe_model,
    describe_tokens,
    make_invocation,
    wrong_model,
)

Log = Callable[[str], None]
MAX_COMMENT_CHARS = 60_000
MAX_OUTPUT_IN_COMMENT = 12_000

#: Failures of one stage's agent or test gate. Everything before that stage is still good, so
#: `factory retry` may run it again. Gates and failed publishes go through `factory resume`.
RETRYABLE = frozenset({Status.WORKER_FAILED, Status.WORKER_OUTPUT_INVALID, Status.IMPLEMENT_FAILED})


@dataclass(frozen=True)
class WorkRequest:
    """What to run: an issue number or free text."""

    issue: int | None = None
    request: str | None = None


@dataclass(frozen=True)
class RunOptions:
    """Per-invocation switches. Remote writes happen only when these allow them."""

    publish: bool = False
    post: bool = False


@dataclass(frozen=True)
class RunOutcome:
    """The result of ``run`` or ``resume``."""

    run_id: str | None
    status: Status
    exit_code: int
    record_path: Path | None
    message: str
    questions: list[Question] = field(default_factory=list)


def _noop(_: str) -> None:
    return None


class Runner:
    """Drives one factory. All collaborators are injected."""

    def __init__(
        self,
        config: FactoryConfig,
        *,
        harnesses: HarnessFactory,
        github: GitHubClient | None,
        engine: Engine | None = None,
        runner: ProcRunner = run_process,
        which: Callable[[str], str | None] = shutil.which,
        clock: Clock = utc_now,
        run_id_factory: RunIdFactory | None = None,
        log: Log = _noop,
    ) -> None:
        self.config = config
        self.harnesses = harnesses
        self.github = github
        self.git = Git(runner, which)
        self.engine: Engine = engine or make_engine(config, runner=runner, which=which)
        self.which = which
        self.proc_runner = runner
        self.clock = clock
        self.new_id: RunIdFactory = run_id_factory or (lambda: new_run_id(clock))
        self.log = log
        self.store = RunStore(config.runs_dir, clock)

    # ------------------------------------------------------------------ public API

    def preflight(
        self, request: WorkRequest, options: RunOptions, *, existing_issue: bool = False
    ) -> None:
        """Raise ``preflight_failed`` (listing every problem) if the environment cannot run this."""
        cfg = self.config
        problems: list[str] = []
        is_issue = request.issue is not None or existing_issue
        publishing = options.publish or cfg.publish
        if options.post and not is_issue:
            problems.append("--post needs a GitHub issue to comment on (use --issue N)")
        stages = [cfg.blueprint.stages[n] for n in cfg.blueprint.reachable()]
        needs_repo = any(s.kind in ("implement", "pr") for s in stages)
        checks: list[Check] = environment_checks(
            cfg,
            harnesses=self.harnesses,
            github=self.github,
            git=self.git,
            which=self.which,
            runner=self.proc_runner,
            need_repo=needs_repo,
            need_github=is_issue or options.post or publishing,
            need_remote=publishing and any(s.kind == "pr" for s in stages),
        )
        problems += [f"{c.name}: {c.detail}" for c in checks if c.status == FAIL]
        if problems:
            raise FactoryError(Status.PREFLIGHT_FAILED, "; ".join(problems))
        for check in checks:
            if check.name == BASE_PUSHED and check.status == WARN:
                self.log(f"warning: {check.detail}")

    def fetch_item(self, request: WorkRequest) -> WorkItem:
        """Build the work item (fetching the issue through ``gh`` when needed)."""
        if request.issue is not None:
            if self.github is None:
                raise FactoryError(Status.PREFLIGHT_FAILED, "gh is required to read an issue")
            try:
                issue = self.github.get_issue(self.config.github, request.issue)
            except GitHubError as exc:
                raise FactoryError(
                    Status.PREFLIGHT_FAILED,
                    f"cannot read issue #{request.issue}: {exc} {exc.detail}".strip(),
                ) from exc
            if issue.state.upper() != "OPEN":
                raise FactoryError(
                    Status.PREFLIGHT_FAILED, f"issue #{issue.number} is {issue.state}, not open"
                )
            return _item_from_issue(issue)
        text = (request.request or "").strip()
        if not text:
            raise FactoryError(Status.PREFLIGHT_FAILED, "an empty --request cannot be run")
        first = text.splitlines()[0][:100]
        return WorkItem(kind="request", title=first, body=text)

    def dry_run_text(self, request: WorkRequest) -> str:
        """The resolved blueprint and the first stage's prompt. Writes nothing."""
        cfg = self.config
        item = self.fetch_item(request)
        stage = cfg.blueprint.stages[cfg.blueprint.start]
        lines = [
            f"factory: {cfg.name}  (engine {cfg.engine}, label {cfg.label})",
            "",
            cfg.blueprint.describe(),
            "",
            f"first stage: {stage.name} [{stage.kind}]",
        ]
        if stage.kind != "worker" or stage.worker is None:
            lines.append(f"(stage kind {stage.kind!r} runs no prompt)")
        else:
            worker = cfg.workers[stage.worker]
            prompt = contract.build_worker_prompt(
                worker=worker,
                skills=[cfg.skills[s] for s in worker.skills],
                stage=stage,
                item=item,
                prior=[],
                answers=[],
            )
            lines += [
                f"harness: {worker.harness}" + (f"  model: {worker.model}" if worker.model else ""),
                "----- prompt -----",
                prompt.rstrip(),
                "----- end prompt -----",
            ]
        lines.append("dry run: nothing was written and no agent was invoked.")
        return "\n".join(lines)

    def start(self, request: WorkRequest, options: RunOptions) -> RunOutcome:
        """Preflight, create the run record and run until the first pause or end."""
        try:
            self.preflight(request, options)
            item = self.fetch_item(request)
        except FactoryError as exc:
            return RunOutcome(None, exc.status, exit_code_for(exc.status), None, exc.message)
        now = iso(self.clock())
        state = RunState(
            run_id=self.new_id(),
            factory=self.config.name,
            status=Status.RUNNING.value,
            work_item=item,
            created_at=now,
            updated_at=now,
            publish=options.publish,
            post=options.post,
            current_stage=self.config.blueprint.start,
            base_branch=self.config.base_branch,
        )
        self.store.create(state)
        self.store.append_event(
            state.run_id,
            "run_started",
            factory=self.config.name,
            work_item=item.title,
            issue=item.number,
        )
        self.log(f"run {state.run_id} started")
        return self._drive(state, options)

    def _refused(self, run_id: str | None, status: Status, message: str) -> RunOutcome:
        """An outcome for a request that left the run exactly as it was."""
        record = self.store.run_dir(run_id) if run_id is not None else None
        return RunOutcome(run_id, status, exit_code_for(status), record, message)

    def _recheck(self, state: RunState, options: RunOptions) -> None:
        """Preflight for a run that already did some work, before anything in it changes."""
        self.preflight(
            WorkRequest(issue=state.work_item.number),
            options,
            existing_issue=state.work_item.kind == "issue",
        )
        stage = self.config.blueprint.stages.get(state.current_stage)
        if state.branch and not state.builders and (stage is None or stage.kind != "pr"):
            raise FactoryError(
                Status.PREFLIGHT_FAILED,
                "cross-family: this run was recorded by an earlier version, which did not note "
                "who wrote the code, so its review cannot be trusted to be independent; "
                "start a new run",
            )
        builders = {family(name) for name in state.builders}
        for worker in self.config.used_workers():
            if worker.role == "review" and family(worker.harness) in builders:
                raise FactoryError(
                    Status.PREFLIGHT_FAILED,
                    f"cross-family: the family of '{worker.harness}' wrote code in this run, so the reviewer "
                    f"'{worker.name}' cannot use it; put the reviewer back or start a new run",
                )

    def retry(self, run_id: str, options: RunOptions) -> RunOutcome:
        """Run the stage that failed again, keeping every stage that finished before it."""
        try:
            state = self.store.load(run_id)
        except (FileNotFoundError, ValueError) as exc:
            return self._refused(None, Status.PREFLIGHT_FAILED, str(exc))
        if state.status not in {s.value for s in RETRYABLE}:
            hint = (
                "; it is waiting for an answer, so use 'factory resume'"
                if state.pause is not None
                else ""
            )
            return self._refused(
                run_id,
                Status.PREFLIGHT_FAILED,
                f"run {run_id} has status {state.status!r}, which is not a failed step that can "
                f"be retried{hint}",
            )
        stage = state.current_stage
        if stage not in self.config.blueprint.stages:
            return self._refused(
                run_id, Status.PREFLIGHT_FAILED, f"stage {stage!r} is no longer in the blueprint"
            )
        pause = state.pause
        if pause is not None and not _answered(state, pause):
            return self._refused(
                run_id,
                Status.PREFLIGHT_FAILED,
                f"gate {pause.gate!r} has no recorded answer; use 'factory resume'",
            )
        try:
            self._recheck(state, options)
        except FactoryError as exc:
            return self._refused(run_id, exc.status, exc.message)
        failed_as = state.status
        state.retry_note = state.message
        self._reopen(state, options)
        self.store.append_event(run_id, "retried", stage=stage, failed_as=failed_as)
        self.log(f"run {run_id} retries {stage}")
        try:
            if pause is not None:  # the answer is known; only the routing after it failed
                self._route_after_gate(state, pause)
                state.pause = None
                state.retry_note = ""
            else:  # undo the failed visit so the retry is not counted twice
                state.visits[stage] = max(0, state.visits.get(stage, 1) - 1)
            self.store.save(state)
        except FactoryError as exc:
            return self._finish(state, exc.status, exc.message)
        except Exception as exc:
            return self._internal_error(state, exc)
        return self._drive(state, options)

    def _reopen(self, state: RunState, options: RunOptions) -> None:
        state.status = Status.RUNNING.value
        state.exit_code = None
        state.finished_at = None
        state.message = ""
        state.publish = options.publish
        state.post = options.post
        self.store.save(state)

    def resume(self, run_id: str, answer: str | None, options: RunOptions) -> RunOutcome:
        """Continue a run that is waiting at a gate (or retry a failed publish).

        ``answer`` None accepts the recommended answer to every question at the gate.
        """
        try:
            state = self.store.load(run_id)
        except (FileNotFoundError, ValueError) as exc:
            return self._refused(None, Status.PREFLIGHT_FAILED, str(exc))
        resumable = state.pause is not None and state.status in (
            Status.WAITING_ON_HUMAN.value,
            Status.PUBLISH_FAILED.value,
        )
        if not resumable or state.pause is None:
            hint = (
                f"; 'factory retry {run_id}' runs the failed step again"
                if state.status in {s.value for s in RETRYABLE}
                else ""
            )
            return self._refused(
                run_id,
                Status.PREFLIGHT_FAILED,
                f"run {run_id} has status {state.status!r} and cannot be resumed{hint}",
            )
        pause = state.pause
        try:
            if answer is None:
                answer = _accept_recommended(pause)
            self._recheck(state, options)
        except FactoryError as exc:
            return self._refused(run_id, exc.status, exc.message)
        state.answers.append(
            Answer(
                stage=pause.stage, gate=pause.gate, text=answer, at=iso(self.clock()), seq=pause.seq
            )
        )
        self._reopen(state, options)
        self.store.append_event(run_id, "resumed", stage=pause.stage, kind=pause.kind)
        self.log(f"run {run_id} resumed at {pause.stage}")
        try:
            if pause.kind == "gate":
                self._route_after_gate(state, pause)
            else:
                # Re-enter the paused stage; undo its visit so the retry is not counted twice.
                state.visits[pause.stage] = max(0, state.visits.get(pause.stage, 1) - 1)
                state.current_stage = pause.stage
            state.pause = None
            self.store.save(state)
        except FactoryError as exc:
            return self._finish(state, exc.status, exc.message)
        except Exception as exc:
            return self._internal_error(state, exc)
        return self._drive(state, options)

    # ------------------------------------------------------------------ loop

    def _drive(self, state: RunState, options: RunOptions) -> RunOutcome:
        try:
            status, message = self._loop(state, options)
        except FactoryError as exc:
            return self._finish(state, exc.status, exc.message)
        except Exception as exc:
            return self._internal_error(state, exc)
        return self._finish(state, status, message)

    def _internal_error(self, state: RunState, exc: Exception) -> RunOutcome:
        trace = traceback.format_exc()
        state.error = trace
        with contextlib.suppress(OSError):
            self.store.write_text(state.run_id, "error.txt", trace)
        return self._finish(state, Status.INTERNAL_ERROR, f"{type(exc).__name__}: {exc}")

    def _finish(self, state: RunState, status: Status, message: str) -> RunOutcome:
        state.status = status.value
        state.exit_code = exit_code_for(status)
        state.message = message
        if status is not Status.WAITING_ON_HUMAN:
            state.finished_at = iso(self.clock())
        self.store.save(state)
        self.store.append_event(state.run_id, "run_finished", status=status.value, message=message)
        self.log(f"run {state.run_id}: {status.value} - {message}")
        # A gate comment that could not be posted still leaves its questions to answer.
        asking = status in (Status.WAITING_ON_HUMAN, Status.PUBLISH_FAILED)
        waiting = state.pause if asking else None
        return RunOutcome(
            state.run_id,
            status,
            exit_code_for(status),
            self.store.run_dir(state.run_id),
            message,
            list(waiting.questions) if waiting is not None else [],
        )

    def _loop(self, state: RunState, options: RunOptions) -> tuple[Status, str]:
        cfg = self.config
        bp = cfg.blueprint
        while True:
            name = state.current_stage
            if name == END:
                return Status.ENDED, "routed to end"
            stage = bp.stages[name]
            visit = state.visits.get(name, 0) + 1
            if visit > cfg.max_stage_visits:
                return Status.LOOP_LIMIT, (
                    f"stage {name!r} would run a {visit}th time (max_stage_visits = {cfg.max_stage_visits})"
                )
            state.visits[name] = visit
            state.seq += 1
            self.store.save(state)
            self.store.append_event(
                state.run_id, "stage_started", stage=name, visit=visit, kind=stage.kind
            )
            self.log(f"stage {name} (visit {visit})")
            started = time.monotonic()
            try:
                step = self._run_stage(state, stage, visit, options)
            except FactoryError as exc:
                self.store.append_event(
                    state.run_id,
                    "stage_finished",
                    stage=name,
                    visit=visit,
                    status=exc.status.value,
                    duration=round(time.monotonic() - started, 3),
                    message=exc.message[:500],
                )
                raise
            state.retry_note = ""
            duration = round(time.monotonic() - started, 3)
            if step.pause is not None:
                step.pause.seq = state.seq
                state.pause = step.pause
                self.store.save(state)
                self.store.append_event(
                    state.run_id,
                    "stage_finished",
                    stage=name,
                    visit=visit,
                    status="paused",
                    duration=duration,
                    gate=step.pause.gate,
                )
                self._post_pause(state, step.pause, options)
                return Status.WAITING_ON_HUMAN, (
                    f"waiting at gate {step.pause.gate!r} of stage {name!r}: {step.pause.prompt}"
                )
            if step.final:
                self.store.append_event(
                    state.run_id,
                    "stage_finished",
                    stage=name,
                    visit=visit,
                    status="handed_off",
                    duration=duration,
                )
                if stage.gate is not None:
                    self._post_pause(
                        state,
                        _gate_pause(stage, step.summary, step.questions),
                        options,
                        final=True,
                    )
                return Status.HANDED_OFF, step.summary or "handed off"
            self.store.append_event(
                state.run_id,
                "stage_finished",
                stage=name,
                visit=visit,
                status="ok",
                duration=duration,
                route=step.route,
            )
            self._transition(state, step.route)

    def _transition(self, state: RunState, target: str) -> None:
        cfg = self.config
        if state.transitions + 1 > cfg.max_transitions:
            raise FactoryError(
                Status.LOOP_LIMIT,
                f"run would make transition {state.transitions + 1} (max_transitions = {cfg.max_transitions})",
            )
        state.transitions += 1
        state.current_stage = target
        self.store.save(state)

    # ------------------------------------------------------------------ stages

    def _run_stage(self, state: RunState, stage: Stage, visit: int, options: RunOptions) -> _Step:
        if stage.kind == "implement":
            return self._run_implement(state, stage, visit)
        if stage.kind == "pr":
            return self._run_pr(state, stage, visit, options)
        return self._run_worker(state, stage, visit)

    def _worker(self, name: str | None) -> tuple[Worker, list[Skill]]:
        if name is None or name not in self.config.workers:
            raise FactoryError(Status.CONFIG_INVALID, f"worker {name!r} is not loaded")
        worker = self.config.workers[name]
        return worker, [self.config.skills[s] for s in worker.skills]

    def _cwd(self, state: RunState) -> Path:
        if state.worktree and Path(state.worktree).is_dir():
            return Path(state.worktree)
        return self.config.repo_path

    def _review_diff(self, state: RunState) -> str:
        if not state.branch:
            return ""
        base = state.base_commit or self.config.base_branch
        try:
            return self.git.diff(self.config.repo_path, base, state.branch)
        except GitError as exc:
            raise FactoryError(
                Status.IMPLEMENT_FAILED,
                f"cannot compute the diff for review: {exc} {exc.detail}".strip(),
            ) from exc

    def _invoke(
        self,
        state: RunState,
        stage: Stage,
        worker: Worker,
        prompt: str,
        *,
        suffix: str = "",
        cwd: Path | None = None,
    ) -> contract.StageResult:
        """Invoke a worker's harness, record everything and parse the stage result."""
        cfg = self.config
        folder = self.store.stage_dir(state.run_id, state.seq, stage.name, suffix)
        (folder / "prompt.md").write_text(prompt, encoding="utf-8", newline="\n")
        try:
            harness: Harness = self.harnesses(worker.harness)
        except HarnessError as exc:
            raise FactoryError(Status.WORKER_FAILED, str(exc)) from exc
        run_cwd = cwd or self._cwd(state)
        try:
            result: HarnessResult = harness.invoke(
                prompt,
                cwd=run_cwd,
                timeout=cfg.timeout,
                schema=contract.load_schema("stage-result"),
                model=worker.model,
                writable=False,
            )
        except (HarnessError, ProcessStartError) as exc:
            raise FactoryError(
                Status.WORKER_FAILED, f"{worker.harness} could not run: {exc}"
            ) from exc
        (folder / "stdout.txt").write_text(result.stdout, encoding="utf-8", newline="\n")
        (folder / "stderr.txt").write_text(result.stderr, encoding="utf-8", newline="\n")
        call = make_invocation(
            harness.usage(result),
            seq=state.seq,
            stage=stage.name + suffix,
            worker=worker.name,
            role=worker.role,
            harness=worker.harness,
            asked=worker.model,
            duration=result.duration,
            exit_code=result.exit_code,
        )
        self._record_calls(state, [call])
        meta = _json(
            {
                "worker": worker.name,
                "harness": worker.harness,
                "model": worker.model,
                "model_reported": call.model_reported,
                "input_tokens": call.input_tokens,
                "cached_input_tokens": call.cached_input_tokens,
                "output_tokens": call.output_tokens,
                "total_tokens": call.total_tokens,
                "exit_code": result.exit_code,
                "duration": round(result.duration, 3),
                "timed_out": result.timed_out,
                "cwd": str(run_cwd).replace("\\", "/"),
            }
        )
        (folder / "meta.json").write_text(meta, encoding="utf-8", newline="\n")
        if result.timed_out:
            raise FactoryError(
                Status.WORKER_FAILED,
                f"worker '{worker.name}' ({worker.harness}) timed out after {cfg.timeout}s and was killed",
            )
        if result.exit_code != 0:
            raise FactoryError(
                Status.WORKER_FAILED,
                f"worker '{worker.name}' ({worker.harness}) exited {result.exit_code}: "
                f"{result.stderr.strip()[:300]}",
            )
        try:
            parsed = contract.parse_stage_result(harness.extract(result))
        except HarnessError as exc:
            raise FactoryError(Status.WORKER_FAILED, f"worker '{worker.name}': {exc}") from exc
        except OutputInvalid as exc:
            raise FactoryError(
                Status.WORKER_OUTPUT_INVALID,
                f"worker '{worker.name}' returned invalid output: {exc}",
            ) from exc
        (folder / "result.json").write_text(
            _json(
                {
                    "route": parsed.route,
                    "summary": parsed.summary,
                    "outputs": parsed.outputs,
                    "questions": [asdict(q) for q in parsed.questions],
                }
            ),
            encoding="utf-8",
            newline="\n",
        )
        return parsed

    def _record_calls(self, state: RunState, calls: list[Invocation]) -> None:
        """Keep each agent call, and say so at once when a CLI ran another model."""
        state.invocations.extend(calls)
        for call in calls:
            if wrong_model(call):
                self.log(f"warning: {call.harness} in {call.stage} ran {describe_model(call)}")
                self.store.append_event(
                    state.run_id,
                    "model_mismatch",
                    stage=call.stage,
                    harness=call.harness,
                    asked=call.model_asked,
                    reported=call.model_reported,
                )

    def _check_route(self, stage: Stage, route: str, *, gated: bool) -> None:
        if gated and route == "":
            return
        try:
            self.config.blueprint.validate_route(stage.name, route)
        except RouteError as exc:
            raise FactoryError(Status.WORKER_OUTPUT_INVALID, str(exc)) from exc

    def _last_check_output(self, state: RunState) -> str:
        """The recorded output of the newest check, or "" when it kept no readable log."""
        log = state.checks[-1].log if state.checks else ""
        if not log:
            return ""
        path = self.store.run_dir(state.run_id) / "implement" / Path(log).name
        try:
            return path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""

    def _run_worker(self, state: RunState, stage: Stage, visit: int) -> _Step:
        worker, skills = self._worker(stage.worker)
        diff = self._review_diff(state) if worker.role == "review" else None
        prompt = contract.build_worker_prompt(
            worker=worker,
            skills=skills,
            stage=stage,
            item=state.work_item,
            prior=state.stage_log,
            answers=state.answers,
            diff=diff,
            extra="\n\n".join(
                part
                for part in (
                    contract.render_checks(state.checks, self._last_check_output(state)),
                    contract.render_retry(state.retry_note, same_tree=False),
                )
                if part
            ),
        )
        parsed = self._invoke(state, stage, worker, prompt)
        gate = stage.gate
        self._check_route(stage, parsed.route, gated=gate is not None)
        state.stage_log.append(
            StageEntry(
                state.seq,
                stage.name,
                visit,
                parsed.route,
                parsed.summary,
                parsed.outputs,
                parsed.questions,
            )
        )
        if worker.role == "review":
            state.review_notes.append(
                f"{stage.name} ({worker.harness}) -> {parsed.route or '(gate)'}: {parsed.summary.strip()}"
            )
        self.store.save(state)
        if gate is not None and gate.final:
            return _Step(route=END, final=True, summary=parsed.summary, questions=parsed.questions)
        if gate is not None:
            return _Step(pause=_gate_pause(stage, parsed.summary, parsed.questions))
        return _Step(route=parsed.route)

    def _route_after_gate(self, state: RunState, pause: Pause) -> None:
        """Ask the foreman to pick the route that matches the human's answer."""
        cfg = self.config
        stage = cfg.blueprint.stages[pause.stage]
        foreman, _ = self._worker(cfg.foreman)
        state.seq += 1
        prompt = contract.build_routing_prompt(
            foreman=foreman,
            stage=stage,
            item=state.work_item,
            prior=state.stage_log,
            answers=state.answers,
            extra=contract.render_retry(state.retry_note, same_tree=False),
        )
        parsed = self._invoke(state, stage, foreman, prompt, suffix="-route")
        try:
            cfg.blueprint.validate_route(stage.name, parsed.route)
        except RouteError as exc:
            raise FactoryError(Status.WORKER_OUTPUT_INVALID, f"foreman routing: {exc}") from exc
        state.stage_log.append(
            StageEntry(
                state.seq,
                f"{stage.name}/routing",
                1,
                parsed.route,
                parsed.summary,
                parsed.outputs,
                parsed.questions,
            )
        )
        self.store.append_event(
            state.run_id, "routed_after_gate", stage=stage.name, route=parsed.route
        )
        self._transition(state, parsed.route)

    def _compose_goal(self, state: RunState) -> str:
        parts = [
            "# Goal\n" + state.work_item.render(),
            "# Prior stage outputs (including any approved spec and review findings)\n"
            + contract.render_prior(state.stage_log),
        ]
        answers = contract.render_answers(state.answers)
        if answers:
            parts.append(f"# Human answers\n{answers}")
        parts.append(
            "# Rules\nMake the smallest change that satisfies the goal. Do not edit existing tests "
            "to make them pass and do not add skip markers."
        )
        return "\n\n".join(parts)

    def _run_implement(self, state: RunState, stage: Stage, visit: int) -> _Step:
        cfg = self.config
        worker, skills = self._worker(stage.worker)
        try:
            harness = self.harnesses(worker.harness)
        except HarnessError as exc:
            raise FactoryError(Status.WORKER_FAILED, str(exc)) from exc
        previous = (
            PreviousWork(state.branch, state.worktree, state.base_commit)
            if state.worktree and cfg.engine == "builtin" and Path(state.worktree).is_dir()
            else None
        )
        request = EngineRequest(
            run_id=state.run_id,
            run_dir=self.store.run_dir(state.run_id),
            seq=state.seq,
            config=cfg,
            stage=stage,
            worker=worker,
            skills=skills,
            harness=harness,
            item=state.work_item,
            prior=list(state.stage_log),
            answers=list(state.answers),
            goal=self._compose_goal(state),
            previous=previous,
            notice=self._retry_notice(state, same_tree=previous is not None),
        )
        if worker.harness not in state.builders:
            state.builders.append(worker.harness)
            self.store.save(state)
        try:
            outcome = self.engine.implement(request)
        except EngineStopped as exc:
            self._absorb(state, exc.outcome)
            raise
        except (HarnessError, ProcessStartError) as exc:
            raise FactoryError(Status.WORKER_FAILED, f"implementer could not run: {exc}") from exc
        self._absorb(state, outcome)
        if not outcome.success:
            raise FactoryError(
                Status.IMPLEMENT_FAILED,
                f"engine '{cfg.engine}' did not pass the gate: {outcome.detail}"
                + (f" ({outcome.summary})" if outcome.summary else ""),
            )
        outputs = {"branch": state.branch, "head_commit": state.head_commit}
        try:
            outputs["diffstat"] = self.git.diff_stat(
                cfg.repo_path, state.base_commit or cfg.base_branch, state.branch
            )
        except GitError:
            outputs["diffstat"] = "(unavailable)"
        route = stage.routes[0].to
        state.stage_log.append(
            StageEntry(
                state.seq,
                stage.name,
                visit,
                route,
                f"{outcome.detail}. {outcome.summary}".strip(),
                outputs,
                [],
            )
        )
        self.store.save(state)
        return _Step(route=route)

    def _absorb(self, state: RunState, outcome: EngineOutcome) -> None:
        """Keep the branch, checks and notes of an implement visit, finished or not."""
        if outcome.branch and state.branch and outcome.branch != state.branch:
            # A fresh branch: nothing recorded about the discarded one describes this code.
            state.base_commit = state.head_commit = state.worktree = ""
            state.checks, state.review_notes, state.not_verified = [], [], []
        state.checks.extend(outcome.checks)
        state.review_notes.extend(outcome.review_notes)
        state.not_verified.extend(outcome.not_verified)
        self._record_calls(state, outcome.invocations)
        if outcome.branch:
            state.branch = outcome.branch
            state.base_commit = outcome.base_commit or state.base_commit
            state.head_commit = outcome.head_commit or state.head_commit
            state.worktree = outcome.worktree or state.worktree
        state.engine_record = outcome.record or state.engine_record
        self.store.save(state)

    def _retry_notice(self, state: RunState, *, same_tree: bool) -> str:
        """What a retried implementer needs to know: why the last try ended, and its checks."""
        note = contract.render_retry(state.retry_note, same_tree=same_tree)
        if not note:
            return ""
        checks = contract.render_checks(state.checks, self._last_check_output(state))
        return f"{note}\n\n{checks}".strip()

    # ------------------------------------------------------------------ pull request

    def _run_pr(self, state: RunState, stage: Stage, visit: int, options: RunOptions) -> _Step:
        cfg = self.config
        route = stage.routes[0].to
        if not state.branch:
            raise FactoryError(
                Status.PUBLISH_FAILED,
                "no implemented branch to publish (run an implement stage first)",
            )
        if state.branch == cfg.base_branch:
            raise FactoryError(
                Status.PUBLISH_FAILED, f"refusing to publish the base branch {cfg.base_branch!r}"
            )
        body = build_pr_body(state, cfg)
        self.store.write_text(state.run_id, "pr-body.md", body)
        if not (options.publish or cfg.publish):
            note = (
                f"Branch '{state.branch}' is ready locally. Nothing was pushed. To push it and open "
                f'a draft PR: factory resume {state.run_id} --answer "publish" --publish'
            )
            return _Step(pause=Pause("publish", stage.name, "publish", note, note))
        try:
            pr_url = self._publish(state, body)
        except FactoryError as exc:
            state.pause = Pause("publish", stage.name, "publish", exc.message, exc.message)
            self.store.save(state)
            raise
        state.pr_url = pr_url
        state.stage_log.append(
            StageEntry(
                state.seq, stage.name, visit, route, f"draft PR: {pr_url}", {"pr_url": pr_url}, []
            )
        )
        self.store.save(state)
        return _Step(route=route)

    def _refuse_unpushed_base(self, state: RunState) -> None:
        """Stop if the PR would also carry base-branch commits that nobody reviewed.

        The run branches from the local base branch. Commits there that origin does not have
        would be pushed with the work and appear in the PR, though the review never saw them.
        """
        cfg = self.config
        try:
            self.git.fetch_base(cfg.repo_path, cfg.base_branch)
            commits = self.git.unpushed(
                cfg.repo_path, state.base_commit or cfg.base_branch, cfg.base_branch
            )
        except GitError as exc:
            raise FactoryError(
                Status.PUBLISH_FAILED,
                f"cannot compare '{cfg.base_branch}' with origin: {exc} {exc.detail}".strip(),
            ) from exc
        if commits is None:
            raise FactoryError(
                Status.PUBLISH_FAILED, f"cannot find 'origin/{cfg.base_branch}' after fetching it"
            )
        if commits:
            raise FactoryError(
                Status.PUBLISH_FAILED,
                f"nothing was pushed: this run started from {len(commits)} commit(s) on "
                f"'{cfg.base_branch}' that are not on origin and were not reviewed, and the pull "
                f"request would include them: {describe_commits(commits)}. Push "
                f"'{cfg.base_branch}' first and resume, or start a new run without them",
            )

    def _publish(self, state: RunState, body: str) -> str:
        """Push the branch (never forced) and create or update the draft PR."""
        cfg = self.config
        if self.github is None:
            raise FactoryError(Status.PUBLISH_FAILED, "gh is not available")
        self._refuse_unpushed_base(state)
        try:
            result = self.git.run(push_argv(state.branch), cfg.repo_path, timeout=300)
        except GitError as exc:
            raise FactoryError(Status.PUBLISH_FAILED, f"git push failed: {exc}") from exc
        if result.exit_code != 0 or result.timed_out:
            raise FactoryError(
                Status.PUBLISH_FAILED,
                f"git push failed (exit {result.exit_code}): {(result.stderr or result.stdout).strip()[:400]}",
            )
        self.store.append_event(state.run_id, "pushed", branch=state.branch)
        title = (
            state.work_item.title if state.work_item.kind == "issue" else state.work_item.title[:72]
        )
        try:
            existing = self.github.find_pr(cfg.github, state.branch)
            if existing is not None:
                self.github.update_pr_body(cfg.github, existing.number, body)
                return existing.url
            created = self.github.create_draft_pr(
                cfg.github,
                base=cfg.base_branch,
                head=state.branch,
                title=title,
                body=body,
                label=cfg.label,
            )
        except GitHubError as exc:
            raise FactoryError(
                Status.PUBLISH_FAILED,
                f"the branch was pushed but the PR step failed: {exc} {exc.detail}".strip(),
            ) from exc
        return created.url

    # ------------------------------------------------------------------ gate comments

    def _post_pause(
        self, state: RunState, pause: Pause, options: RunOptions, *, final: bool = False
    ) -> None:
        if not options.post or state.work_item.number is None:
            return
        if self.github is None:
            raise FactoryError(
                Status.PUBLISH_FAILED, "gh is not available to post the gate comment"
            )
        body = _gate_comment(state, pause, resumable=not final)
        try:
            self.github.comment(self.config.github, state.work_item.number, body)
        except GitHubError as exc:
            raise FactoryError(
                Status.PUBLISH_FAILED,
                f"could not post the gate comment: {exc} {exc.detail}".strip(),
            ) from exc
        self.store.append_event(state.run_id, "comment_posted", gate=pause.gate)


# --------------------------------------------------------------------------- helpers


@dataclass
class _Step:
    route: str = ""
    pause: Pause | None = None
    final: bool = False
    summary: str = ""
    questions: list[Question] = field(default_factory=list)


def _json(data: object) -> str:
    return json.dumps(data, indent=2) + "\n"


def _item_from_issue(issue: Issue) -> WorkItem:
    return WorkItem(
        kind="issue",
        title=issue.title,
        body=issue.body,
        number=issue.number,
        url=issue.url,
        comments=list(issue.comments),
    )


def _answered(state: RunState, pause: Pause) -> bool:
    """True when the newest human answer belongs to this gate."""
    last = state.answers[-1] if state.answers else None
    return (
        pause.kind == "gate"
        and last is not None
        and (last.stage, last.gate, last.seq) == (pause.stage, pause.gate, pause.seq)
    )


def _accept_recommended(pause: Pause) -> str:
    if pause.kind != "gate":
        raise FactoryError(Status.PREFLIGHT_FAILED, "this run is not waiting on questions")
    try:
        return contract.recommended_answer(pause.questions)
    except ValueError as exc:
        raise FactoryError(Status.PREFLIGHT_FAILED, f"{exc}; use --answer") from exc


def _gate_pause(stage: Stage, summary: str, questions: list[Question] | None) -> Pause:
    gate = stage.gate
    assert gate is not None  # callers only build gate pauses for gated stages
    return Pause("gate", stage.name, gate.name, gate.prompt, summary, list(questions or []))


def push_argv(branch: str) -> list[str]:
    """The only push the factory ever runs: no force flags, upstream set, explicit refspec."""
    return ["push", "-u", "origin", f"refs/heads/{branch}:refs/heads/{branch}"]


def _gate_comment(state: RunState, pause: Pause, *, resumable: bool = True) -> str:
    lines = [
        f"**multiagent-factory** run `{state.run_id}`, stage `{pause.stage}`, gate **{pause.gate}**",
        "",
        pause.prompt,
        "",
        pause.summary.strip(),
    ]
    entry = next((e for e in reversed(state.stage_log) if e.stage == pause.stage), None)
    if entry is not None:
        for name, value in entry.outputs.items():
            lines += [
                "",
                f"<details><summary>{name}</summary>",
                "",
                contract.clip(value, MAX_OUTPUT_IN_COMMENT),
                "",
                "</details>",
            ]
    if pause.questions:
        lines += ["", "Questions:", "", *contract.render_questions(pause.questions)]
    if pause.kind == "gate" and resumable:
        lines += ["", f'To continue, run: `factory resume {state.run_id} --answer "..."`']
        if pause.questions and all(q.recommendation for q in pause.questions):
            lines.append(
                "To take every recommendation: "
                f"`factory resume {state.run_id} --accept-recommended`"
            )
    return contract.clip("\n".join(lines), MAX_COMMENT_CHARS)


def build_pr_body(state: RunState, config: FactoryConfig) -> str:
    """The PR description: summary, checks that ran, review verdict, and what is not verified."""
    item = state.work_item
    impl = [
        e
        for e in state.stage_log
        if e.stage in config.blueprint.stages
        and config.blueprint.stages[e.stage].kind == "implement"
    ]
    summary = impl[-1].summary if impl else "(no implementation summary recorded)"
    lines = ["## Summary", "", f"Work item: {item.title}", "", summary.strip()]
    if item.number is not None:
        lines += ["", f"Refs #{item.number}"]
    lines += ["", "## Checks the factory ran", ""]
    if state.checks:
        lines += ["| Check | Command | Exit code |", "|---|---|---|"]
        lines += [f"| {c.name} | `{c.command}` | {c.exit_code} |" for c in state.checks]
    else:
        lines.append("No checks were recorded.")
    if state.invocations:
        lines += ["", "## Agents that ran", ""]
        lines += ["| Stage | Agent | Model | Tokens |", "|---|---|---|---|"]
        lines += [
            f"| {c.stage} | {c.harness} | {describe_model(c)} | {describe_tokens(c.total_tokens)} |"
            for c in state.invocations
        ]
        lines += ["", "Token counts are what each CLI reported."]
    lines += ["", "## Review verdict", ""]
    if state.review_notes:
        lines += [f"- {note}" for note in state.review_notes]
    else:
        lines.append("No independent review result is recorded for this branch.")
    lines += ["", "## Not verified", ""]
    unverified = list(state.not_verified)
    unverified += [
        f"{c.harness} in stage '{c.stage}' ran {describe_model(c)}."
        for c in state.invocations
        if wrong_model(c)
    ]
    gates = [c for c in state.checks if "baseline" not in c.name]
    if gates and gates[-1].exit_code != 0:  # an earlier attempt that failed was superseded
        unverified.append(f"The last check had a non-zero exit code: {gates[-1].name}.")
    if not state.review_notes:
        unverified.append("No independent review ran.")
    unverified += [
        "Anything the test command does not cover.",
        "CI on GitHub: nothing here reflects a CI run.",
        "Whether the change meets the intent of the work item. A human must read the diff.",
    ]
    lines += [f"- {u}" for u in unverified]
    lines += [
        "",
        "---",
        f"Opened as a draft by multiagent-factory run `{state.run_id}`. "
        "The factory never merges: a human reviews and merges.",
    ]
    return "\n".join(lines) + "\n"


def eligible_issues(
    config: FactoryConfig, github: GitHubClient, store: RunStore, limit: int
) -> list[Issue]:
    """Open issues with the factory label that have no earlier run (setup failures may retry)."""
    issues = github.list_issues(config.github, config.label, limit * 3 + 10)
    blocked: set[int] = set()
    for run_id in store.list_ids():
        try:
            state = store.load(run_id)
        except (ValueError, FileNotFoundError):
            continue
        number = state.work_item.number
        if number is not None and Status(state.status) not in SETUP_FAILURES:
            blocked.add(number)
    return [i for i in issues if i.number not in blocked][:limit]
