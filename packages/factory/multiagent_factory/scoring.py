"""Scorers and reports. v0.1 measures; it never edits prompts by itself."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from multiagent_factory import contract
from multiagent_factory.config import FactoryConfig, Scorer
from multiagent_factory.engine import Git, GitError
from multiagent_factory.harness import HarnessError, HarnessFactory, OutputInvalid
from multiagent_factory.proc import ProcessStartError
from multiagent_factory.records import RunState, RunStore, iso, utc_now
from multiagent_factory.statuses import FactoryError, Status


def sampled(run_id: str, scorer: str, rate: float) -> bool:
    """Deterministic sampling: the same run and scorer always give the same answer.

    ``rate`` is a percentage from 0 to 100. The roll is the first 8 bytes of
    ``sha256("<run_id>:<scorer>")`` mapped to [0, 100).
    """
    if rate >= 100:
        return True
    if rate <= 0:
        return False
    digest = hashlib.sha256(f"{run_id}:{scorer}".encode()).digest()
    roll = int.from_bytes(digest[:8], "big") / 2**64 * 100
    return roll < rate


@dataclass(frozen=True)
class ScoreResult:
    """One scorer's verdict."""

    scorer: str
    label: str
    score: float
    passed: bool
    reason: str


@dataclass(frozen=True)
class ScoreRun:
    """What ``factory score`` did for a run."""

    run_id: str
    results: list[ScoreResult]
    skipped: list[tuple[str, str]]


def _diff_for(config: FactoryConfig, state: RunState, git: Git) -> tuple[str, bool]:
    if not (state.branch or state.head_commit):
        return "", False
    base = state.base_commit or config.base_branch
    for head in (state.head_commit, state.branch):
        if not head:
            continue
        try:
            return git.diff(config.repo_path, base, head), True
        except GitError:
            continue
    return "", False


def score_run(
    config: FactoryConfig,
    store: RunStore,
    harnesses: HarnessFactory,
    git: Git,
    run_id: str,
) -> ScoreRun:
    """Run every applicable, sampled scorer against a finished (or paused) run."""
    state = store.load(run_id)
    visited = {name for name, count in state.visits.items() if count > 0}
    existing = {str(row.get("scorer")) for row in store.read_scores(run_id)}
    diff, diff_ok = _diff_for(config, state, git)
    results: list[ScoreResult] = []
    skipped: list[tuple[str, str]] = []
    for scorer in config.scorers.values():
        if not visited.intersection(scorer.stages):
            skipped.append((scorer.name, "none of its stages ran"))
            continue
        if scorer.name in existing:
            skipped.append((scorer.name, "already scored"))
            continue
        if not sampled(run_id, scorer.name, scorer.sampling_rate):
            skipped.append((scorer.name, f"not sampled (rate {scorer.sampling_rate:g}%)"))
            continue
        result = _run_scorer(config, harnesses, scorer, state, diff)
        store.append_score(
            run_id,
            {
                "ts": iso(utc_now()),
                "run_id": run_id,
                "scorer": scorer.name,
                "label": result.label,
                "score": result.score,
                "passed": result.passed,
                "reason": result.reason,
                "harness": scorer.harness,
                "model": scorer.model,
                "stages": [s for s in scorer.stages if s in visited],
                "diff_available": diff_ok,
            },
        )
        results.append(result)
    return ScoreRun(run_id, results, skipped)


def _run_scorer(
    config: FactoryConfig,
    harnesses: HarnessFactory,
    scorer: Scorer,
    state: RunState,
    diff: str,
) -> ScoreResult:
    entries = [e for e in state.stage_log if e.stage in scorer.stages]
    prompt = contract.build_scorer_prompt(
        scorer=scorer, item=state.work_item, entries=entries, diff=diff
    )
    try:
        harness = harnesses(scorer.harness)
        cwd = (
            Path(state.worktree)
            if state.worktree and Path(state.worktree).is_dir()
            else config.repo_path
        )
        result = harness.invoke(
            prompt,
            cwd=cwd,
            timeout=config.timeout,
            schema=contract.score_schema([label.value for label in scorer.labels]),
            model=scorer.model,
            writable=False,
        )
    except (HarnessError, ProcessStartError) as exc:
        raise FactoryError(
            Status.WORKER_FAILED, f"scorer '{scorer.name}' could not run: {exc}"
        ) from exc
    if result.timed_out or result.exit_code != 0:
        why = "timed out" if result.timed_out else f"exited {result.exit_code}"
        raise FactoryError(
            Status.WORKER_FAILED,
            f"scorer '{scorer.name}' ({scorer.harness}) {why}: {result.stderr.strip()[:300]}",
        )
    try:
        data = harness.extract(result)
    except HarnessError as exc:
        raise FactoryError(Status.WORKER_FAILED, f"scorer '{scorer.name}': {exc}") from exc
    except OutputInvalid as exc:
        raise FactoryError(
            Status.WORKER_OUTPUT_INVALID, f"scorer '{scorer.name}' returned invalid output: {exc}"
        ) from exc
    label, reason = data.get("label"), data.get("reason")
    if not isinstance(label, str) or not isinstance(reason, str):
        raise FactoryError(
            Status.WORKER_OUTPUT_INVALID,
            f"scorer '{scorer.name}' must return string 'label' and 'reason'",
        )
    match = next((lb for lb in scorer.labels if lb.value == label), None)
    if match is None:
        allowed = ", ".join(lb.value for lb in scorer.labels)
        raise FactoryError(
            Status.WORKER_OUTPUT_INVALID,
            f"scorer '{scorer.name}' returned label {label!r}, which it does not define (allowed: {allowed})",
        )
    return ScoreResult(
        scorer=scorer.name,
        label=label,
        score=match.score,
        passed=match.score >= scorer.passing_score,
        reason=reason,
    )


# --------------------------------------------------------------------------- report


def build_report(store: RunStore) -> dict[str, object]:
    """Aggregate every run under the store: statuses, per-stage outcomes and scorer pass rates."""
    run_ids = store.list_ids()
    by_status: dict[str, int] = {}
    stage_stats: dict[str, dict[str, object]] = {}
    durations: dict[str, list[float]] = {}
    scorer_rows: dict[str, list[dict[str, object]]] = {}
    agents: dict[str, dict[str, int]] = {}
    for run_id in run_ids:
        try:
            state = store.load(run_id)
        except (ValueError, FileNotFoundError):
            by_status["unreadable"] = by_status.get("unreadable", 0) + 1
            continue
        by_status[state.status] = by_status.get(state.status, 0) + 1
        for call in state.invocations:
            seen = agents.setdefault(call.harness, {"calls": 0, "tokens": 0, "not_reported": 0})
            seen["calls"] += 1
            seen["tokens"] += call.total_tokens or 0
            seen["not_reported"] += int(call.total_tokens is None)
        for event in store.read_events(run_id):
            if event.get("event") != "stage_finished":
                continue
            stage, status = str(event.get("stage")), str(event.get("status"))
            entry = stage_stats.setdefault(stage, {"count": 0, "statuses": {}})
            entry["count"] = int(str(entry["count"])) + 1
            statuses = entry["statuses"]
            assert isinstance(statuses, dict)
            statuses[status] = int(statuses.get(status, 0)) + 1
            duration = event.get("duration")
            if isinstance(duration, int | float):
                durations.setdefault(stage, []).append(float(duration))
        for row in store.read_scores(run_id):
            scorer_rows.setdefault(str(row.get("scorer")), []).append(row)
    for stage, entry in stage_stats.items():
        values = durations.get(stage, [])
        entry["mean_duration_s"] = round(sum(values) / len(values), 3) if values else None
    scorers: dict[str, dict[str, object]] = {}
    for name, rows in scorer_rows.items():
        passed = sum(1 for r in rows if r.get("passed") is True)
        labels: dict[str, int] = {}
        for r in rows:
            label = str(r.get("label"))
            labels[label] = labels.get(label, 0) + 1
        scorers[name] = {
            "scored": len(rows),
            "passed": passed,
            "pass_rate": round(passed / len(rows), 3),
            "labels": labels,
        }
    failing = sorted(
        (n for n, s in scorers.items() if int(str(s["passed"])) < int(str(s["scored"]))),
        key=lambda n: (float(str(scorers[n]["pass_rate"])), n),
    )
    return {
        "runs": {"total": len(run_ids), "by_status": by_status},
        "stages": stage_stats,
        "agents": agents,
        "scorers": scorers,
        "failing_scorers": failing,
    }


def format_report(report: dict[str, object]) -> str:
    """Plain-text rendering of :func:`build_report`."""
    runs = report["runs"]
    assert isinstance(runs, dict)
    lines = [f"runs: {runs['total']}"]
    by_status = runs["by_status"]
    assert isinstance(by_status, dict)
    lines += [f"  {status}: {count}" for status, count in sorted(by_status.items())]
    lines.append("stages:")
    stages = report["stages"]
    assert isinstance(stages, dict)
    if not stages:
        lines.append("  (no stage events yet)")
    for stage, entry in sorted(stages.items()):
        assert isinstance(entry, dict)
        statuses = ", ".join(f"{k}={v}" for k, v in sorted(dict(entry["statuses"]).items()))
        mean = entry.get("mean_duration_s")
        lines.append(
            f"  {stage}: {entry['count']} visits ({statuses}); mean {mean if mean is not None else '-'}s"
        )
    agents = report["agents"]
    assert isinstance(agents, dict)
    if agents:
        lines.append("agents (tokens as each CLI reported them, without scorers):")
    for name, seen in sorted(agents.items()):
        gap = f" ({seen['not_reported']} calls reported none)" if seen["not_reported"] else ""
        lines.append(f"  {name}: {seen['calls']} calls, {seen['tokens']:,} tokens{gap}")
    lines.append("scorers:")
    scorers = report["scorers"]
    assert isinstance(scorers, dict)
    if not scorers:
        lines.append("  (no scores yet; run `factory score RUN_ID`)")
    for name, entry in sorted(scorers.items()):
        assert isinstance(entry, dict)
        labels = ", ".join(f"{k}={v}" for k, v in sorted(dict(entry["labels"]).items()))
        lines.append(
            f"  {name}: pass rate {float(str(entry['pass_rate'])):.0%} "
            f"({entry['passed']}/{entry['scored']}; {labels})"
        )
    failing = report["failing_scorers"]
    assert isinstance(failing, list)
    if failing:
        lines.append(
            "scorers failing most (edit those workers and skills by hand): "
            + ", ".join(map(str, failing))
        )
    return "\n".join(lines)


def report_json(report: dict[str, object]) -> str:
    """One-line JSON of the report."""
    return json.dumps(report, sort_keys=True)
