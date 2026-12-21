"""Test doubles injected through constructors. Production code never imports this module."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from multiagent_factory.engine import EngineOutcome, EngineRequest
from multiagent_factory.github import GitHubError, Issue, PullRequest
from multiagent_factory.harness import HarnessError, HarnessResult, OutputInvalid, last_json_object
from multiagent_factory.proc import ProcResult, run_process
from multiagent_factory.usage import Usage


def stage_json(
    route: str = "",
    summary: str = "done",
    outputs: Mapping[str, str] | None = None,
    questions: Sequence[str] = (),
) -> dict[str, object]:
    """A valid stage-result payload."""
    return {
        "route": route,
        "summary": summary,
        "outputs": [{"name": k, "value": v} for k, v in (outputs or {}).items()],
        "questions": list(questions),
    }


@dataclass
class Call:
    """One recorded harness invocation."""

    harness: str
    prompt: str
    cwd: Path
    timeout: int
    schema: dict[str, object] | None
    model: str | None
    writable: bool


ScriptItem = str | dict[str, object] | HarnessResult | Callable[[Call], "ScriptItem"]


def ok(stdout: str) -> HarnessResult:
    """A successful process result."""
    return ProcResult(exit_code=0, stdout=stdout, stderr="", duration=0.01)


class FakeHarness:
    """Returns scripted outputs, in order. Runs callables so a script can edit files in ``cwd``."""

    def __init__(
        self,
        name: str,
        script: list[ScriptItem] | None = None,
        *,
        installed: bool = True,
        signed_in: bool = True,
    ) -> None:
        self.name = name
        self.script: list[ScriptItem] = list(script or [])
        self.installed = installed
        self.signed_in = signed_in
        self.calls: list[Call] = []
        self.reports = Usage()

    def locate(self) -> str | None:
        return f"/fake/bin/{self.name}" if self.installed else None

    def auth_status(self) -> tuple[bool, str] | None:
        return (self.signed_in, "fake sign-in status")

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
        call = Call(self.name, prompt, cwd, timeout, schema, model, writable)
        self.calls.append(call)
        if not self.script:
            raise AssertionError(
                f"FakeHarness({self.name}) has no scripted output for call {len(self.calls)}"
            )
        item: ScriptItem = self.script.pop(0)
        while callable(item) and not isinstance(item, (str, dict, ProcResult)):
            item = item(call)
        if isinstance(item, ProcResult):
            return item
        if isinstance(item, dict):
            return ok(json.dumps(item))
        return ok(str(item))

    def extract(self, result: HarnessResult) -> dict[str, object]:
        if "is_error_marker" in result.stdout:
            raise HarnessError("fake harness reported an error")
        data = last_json_object(result.stdout)
        if data is None:
            raise OutputInvalid("fake output contains no JSON object")
        return data

    def usage(self, result: HarnessResult) -> Usage:
        return self.reports


class FakeHarnesses:
    """A :data:`HarnessFactory` serving one :class:`FakeHarness` per harness name."""

    def __init__(
        self, scripts: Mapping[str, list[ScriptItem]] | None = None, **flags: bool
    ) -> None:
        self._flags = flags
        self.by_name: dict[str, FakeHarness] = {}
        for name, script in (scripts or {}).items():
            self.by_name[name] = FakeHarness(name, script)

    def __call__(self, name: str) -> FakeHarness:
        if name not in self.by_name:
            self.by_name[name] = FakeHarness(name)
        return self.by_name[name]

    def all_calls(self) -> list[Call]:
        return [c for h in self.by_name.values() for c in h.calls]


class FakeEngine:
    """Stands in for the implementation engine so runner tests need no git."""

    def __init__(
        self,
        outcomes: list[EngineOutcome | Exception | Callable[[EngineRequest], EngineOutcome]]
        | None = None,
    ) -> None:
        self.outcomes = list(outcomes or [])
        self.requests: list[EngineRequest] = []

    def implement(self, req: EngineRequest) -> EngineOutcome:
        self.requests.append(req)
        item = self.outcomes.pop(0) if self.outcomes else passing_outcome()
        if isinstance(item, Exception):
            raise item
        if callable(item):
            return item(req)
        return item


def passing_outcome(branch: str = "factory/test-branch", **overrides: object) -> EngineOutcome:
    """An engine outcome that passed its gate."""
    from multiagent_factory.records import CheckRecord

    outcome = EngineOutcome(
        success=True,
        detail="passed on attempt 1",
        summary="implemented",
        branch=branch,
        base_commit="",
        head_commit="",
        checks=[CheckRecord("gate tests (attempt 1)", "pytest", 0, 0.1, "")],
    )
    for key, value in overrides.items():
        setattr(outcome, key, value)
    return outcome


@dataclass
class FakeGitHub:
    """Records every call. ``fail`` names methods that should raise :class:`GitHubError`."""

    issues: dict[int, Issue] = field(default_factory=dict)
    labels: set[str] = field(default_factory=lambda: {"factory:test"})
    existing_pr: PullRequest | None = None
    is_available: bool = True
    authed: bool = True
    fail: set[str] = field(default_factory=set)
    calls: list[tuple[str, tuple[object, ...]]] = field(default_factory=list)

    def _record(self, name: str, *args: object) -> None:
        self.calls.append((name, args))
        if name in self.fail:
            raise GitHubError(f"fake gh failure in {name}", detail="boom")

    def available(self) -> bool:
        return self.is_available

    def auth_ok(self) -> tuple[bool, str]:
        return self.authed, "fake auth"

    def get_issue(self, repo: str, number: int) -> Issue:
        self._record("get_issue", repo, number)
        if number not in self.issues:
            raise GitHubError(f"no issue {number}")
        return self.issues[number]

    def list_issues(self, repo: str, label: str, limit: int) -> list[Issue]:
        self._record("list_issues", repo, label, limit)
        return [i for i in self.issues.values() if label in i.labels and i.state == "OPEN"]

    def label_exists(self, repo: str, label: str) -> bool:
        self._record("label_exists", repo, label)
        return label in self.labels

    def comment(self, repo: str, number: int, body: str) -> None:
        self._record("comment", repo, number, body)

    def find_pr(self, repo: str, head: str) -> PullRequest | None:
        self._record("find_pr", repo, head)
        return self.existing_pr

    def create_draft_pr(
        self, repo: str, *, base: str, head: str, title: str, body: str, label: str
    ) -> PullRequest:
        self._record("create_draft_pr", repo, base, head, title, body, label)
        return PullRequest(number=7, url=f"https://github.com/{repo}/pull/7")

    def update_pr_body(self, repo: str, number: int, body: str) -> None:
        self._record("update_pr_body", repo, number, body)

    def names(self) -> list[str]:
        return [name for name, _ in self.calls]


class ScriptedRunner:
    """A :class:`ProcRunner` that returns scripted results and records argv and stdin."""

    def __init__(self, results: list[ProcResult | Exception] | None = None) -> None:
        self.results = list(results or [])
        self.calls: list[dict[str, object]] = []

    def __call__(
        self,
        argv: Sequence[str],
        *,
        cwd: Path | None = None,
        input_text: str | None = None,
        timeout: float | None = None,
        env: Mapping[str, str] | None = None,
    ) -> ProcResult:
        self.calls.append(
            {"argv": list(argv), "cwd": cwd, "input": input_text, "timeout": timeout, "env": env}
        )
        if not self.results:
            raise AssertionError(f"ScriptedRunner has no result for {list(argv)}")
        item = self.results.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class FastGitRunner:
    """Answers the three cheap preflight git queries without spawning git; runs the rest for real.

    Windows process start-up dominates test time, so tests that are not about git preflight use
    this. Tests that exercise real preflight failures pass ``fast_git=False`` to ``make_rig``.
    With ``fake_push`` the ``origin`` remote lookup and ``git push`` succeed without a remote,
    for tests about the PR step rather than about pushing.
    """

    def __init__(self, fake_push: bool = False) -> None:
        self.fake_push = fake_push
        self.pushes: list[list[str]] = []

    def __call__(
        self,
        argv: Sequence[str],
        *,
        cwd: Path | None = None,
        input_text: str | None = None,
        timeout: float | None = None,
        env: Mapping[str, str] | None = None,
    ) -> ProcResult:
        args = list(argv)[1:]
        if args[:2] == ["rev-parse", "--is-inside-work-tree"]:
            return ProcResult(0, "true\n", "", 0.0)
        if args[:3] == ["rev-parse", "--verify", "--quiet"] and args[3] == "refs/heads/main":
            return ProcResult(0, "", "", 0.0)
        if args[:2] == ["status", "--porcelain"] and "--" in args:
            return ProcResult(0, "", "", 0.0)
        if self.fake_push and args[:3] == ["remote", "get-url", "origin"]:
            return ProcResult(0, "file:///fake-origin" + chr(10), "", 0.0)
        if self.fake_push and args[:1] == ["fetch"]:
            return ProcResult(0, "", "", 0.0)
        if self.fake_push and args[-1:] == ["refs/remotes/origin/main"]:  # known and up to date
            return ProcResult(0, "", "", 0.0)
        if self.fake_push and args[:1] == ["push"]:
            self.pushes.append(args)
            return ProcResult(0, "", "", 0.0)
        return run_process(argv, cwd=cwd, input_text=input_text, timeout=timeout, env=env)
