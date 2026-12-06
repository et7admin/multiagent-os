"""A ready-to-use Runner wired to fakes, shared by runner, PR and CLI tests."""

from __future__ import annotations

import itertools
from dataclasses import dataclass
from pathlib import Path

from multiagent_factory.config import FactoryConfig, load_config
from multiagent_factory.engine import Engine
from multiagent_factory.proc import run_process
from multiagent_factory.records import RunStore
from multiagent_factory.runner import Runner
from tests.fakes import FakeEngine, FakeGitHub, FakeHarnesses, FastGitRunner, ScriptItem
from tests.helpers import (
    DEFAULT_STAGES,
    WORK_BRANCH,
    WORK_FILES,
    git,
    work_branch_sha,
    write_factory,
)

#: intake -> implement -> review -> handoff (no pr stage, so no git push is involved)
NO_PR_STAGES = """\
[blueprint.stages.intake]
worker = "foreman"
prompt = "Check the request."
routes = [
  { to = "end", when = "Not for this factory." },
  { to = "spec", when = "Needs a spec." },
  { to = "implement", when = "Small and clear." },
]

[blueprint.stages.spec]
worker = "spec"
prompt = "Write the spec."
gate = { name = "spec-review", prompt = "Ask the requester to approve the spec." }
routes = [
  { to = "spec", when = "Changes requested." },
  { to = "implement", when = "Approved." },
  { to = "end", when = "Cancelled." },
]

[blueprint.stages.implement]
kind = "implement"
worker = "implementer"
prompt = "Implement it."
routes = [{ to = "review", when = "The gate passed." }]

[blueprint.stages.review]
worker = "reviewer"
prompt = "Review the diff."
routes = [
  { to = "implement", when = "Findings must be fixed." },
  { to = "handoff", when = "No findings." },
]

[blueprint.stages.handoff]
worker = "foreman"
prompt = "Write the handoff."
gate = { name = "handoff-decision", prompt = "Hand to a human.", final = true }
routes = [{ to = "end", when = "Report written." }]
"""

assert DEFAULT_STAGES  # keep the import honest: the pr-bearing blueprint lives in helpers


@dataclass
class Rig:
    runner: Runner
    harnesses: FakeHarnesses
    engine: FakeEngine
    gh: FakeGitHub
    config: FactoryConfig
    repo: Path
    git_runner: FastGitRunner | None = None

    @property
    def store(self) -> RunStore:
        return self.runner.store


def commit_branch(repo: Path, branch: str, files: dict[str, str]) -> str:
    """Create ``branch`` off main with one commit (without leaving main checked out).

    The default work branch already exists in every seeded repo, so asking for it costs nothing.
    """
    if branch == WORK_BRANCH and files == WORK_FILES:
        return work_branch_sha(repo)
    git(repo, "checkout", "-q", "-b", branch, "main")
    for name, text in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text, encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", f"work on {branch}")
    sha = git(repo, "rev-parse", "HEAD").strip()
    git(repo, "checkout", "-q", "main")
    return sha


def make_rig(
    factory_dir: Path,
    repo: Path,
    *,
    claude: list[ScriptItem] | None = None,
    codex: list[ScriptItem] | None = None,
    engine: Engine | None = None,
    stages: str = NO_PR_STAGES,
    gh: FakeGitHub | None = None,
    config_engine: str = "builtin",
    fast_git: bool = True,
    fake_push: bool = False,
    **factory_kwargs: object,
) -> Rig:
    config = load_config(
        write_factory(factory_dir, repo, stages=stages, engine=config_engine, **factory_kwargs)
    )  # type: ignore[arg-type]
    harnesses = FakeHarnesses({"claude": claude or [], "codex": codex or []})
    fake_engine = engine if isinstance(engine, FakeEngine) else FakeEngine()
    github = gh or FakeGitHub()
    counter = itertools.count(1)
    fast = FastGitRunner(fake_push) if fast_git else None
    runner = Runner(
        config,
        harnesses=harnesses,
        github=github,
        engine=engine or fake_engine,
        run_id_factory=lambda: f"run-{next(counter)}",
        runner=fast or run_process,
    )
    return Rig(runner, harnesses, fake_engine, github, config, repo, fast)
