"""Shared test helpers: temp git repos and factory files."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from multiagent_factory.config import FactoryConfig, load_config

GIT_ENV_ARGS = [
    "-c",
    "user.name=Test",
    "-c",
    "user.email=test@example.invalid",
    "-c",
    "commit.gpgsign=false",
]

#: The gate used by builtin-engine tests: passes only when feature.txt says "ok".
RUN_TESTS_PY = """\
import sys

try:
    with open("feature.txt") as handle:
        text = handle.read().strip()
except OSError:
    text = "missing"
if text == "ok":
    print("all good")
    sys.exit(0)
print("FAIL: feature.txt says " + text)
sys.exit(1)
"""


def git(cwd: Path, *args: str) -> str:
    """Run git in ``cwd`` and return stdout; raise on failure."""
    proc = subprocess.run(
        ["git", *GIT_ENV_ARGS, *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if proc.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed: {proc.stderr}")
    return proc.stdout


#: Branch (with one commit adding f.txt = "hello") that every seeded test repo already has.
WORK_BRANCH = "factory/work"
WORK_FILES = {"f.txt": "hello\n"}


def init_repo(path: Path) -> None:
    """A tiny repo on branch main with a gate script, a protected test file and a work branch."""
    path.mkdir(parents=True, exist_ok=True)
    empty_template = path.parent / "empty-git-template"
    empty_template.mkdir(exist_ok=True)
    git(path, "init", "-q", "-b", "main", f"--template={empty_template}")
    (path / "run_tests.py").write_text(RUN_TESTS_PY, encoding="utf-8")
    (path / "app.py").write_text("print('hello')\n", encoding="utf-8")
    (path / "tests").mkdir()
    (path / "tests" / "test_basic.py").write_text(
        "def test_ok():\n    assert True\n", encoding="utf-8"
    )
    git(path, "add", "-A")
    git(path, "commit", "-q", "-m", "initial")
    git(path, "checkout", "-q", "-b", WORK_BRANCH)
    for name, text in WORK_FILES.items():
        (path / name).write_text(text, encoding="utf-8")
    git(path, "add", "-A")
    git(path, "commit", "-q", "-m", "work on the work branch")
    git(path, "checkout", "-q", "main")


def work_branch_sha(repo: Path) -> str:
    """Commit id of the seeded work branch, read from the loose ref without spawning git."""
    return (
        (repo / ".git" / "refs" / "heads" / "factory" / "work").read_text(encoding="utf-8").strip()
    )


def gate_cmd() -> str:
    """Command string that runs the gate script with the base interpreter (fast to start)."""
    return f'"{sys._base_executable}" -I -S run_tests.py'


WORKER_TEMPLATE = """\
---
description: {name} test worker
role: {role}
harness: {harness}
{skills}---
# {name}
You are the {name}.
"""


def write_worker(
    root: Path, name: str, role: str, harness: str, skills: tuple[str, ...] = ()
) -> None:
    folder = root / "workers" / name
    folder.mkdir(parents=True, exist_ok=True)
    skills_block = "skills:\n" + "".join(f"  - {s}\n" for s in skills) if skills else ""
    (folder / "worker.md").write_text(
        WORKER_TEMPLATE.format(name=name, role=role, harness=harness, skills=skills_block),
        encoding="utf-8",
    )


def write_skill(root: Path, name: str) -> None:
    folder = root / "skills" / name
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: test skill {name}\n---\nSkill text for {name}.\n",
        encoding="utf-8",
    )


SCORER_TEXT = """\
---
description: {name} scorer
stages:
  - {stage}
labels:
  - value: good
    description: good result
    score: 1
  - value: bad
    description: bad result
    score: 0
passing_score: 1
sampling_rate: {rate}
harness: claude
---
Judge {name}.
"""


def write_scorer(root: Path, name: str, stage: str, rate: float = 100) -> None:
    folder = root / "scorers" / name
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "scorer.md").write_text(
        SCORER_TEXT.format(name=name, stage=stage, rate=rate), encoding="utf-8"
    )


DEFAULT_STAGES = """\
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
  { to = "pr", when = "No findings." },
]

[blueprint.stages.pr]
kind = "pr"
routes = [{ to = "handoff", when = "PR exists or branch is ready." }]

[blueprint.stages.handoff]
worker = "foreman"
prompt = "Write the handoff."
gate = { name = "handoff-decision", prompt = "Hand to a human.", final = true }
routes = [{ to = "end", when = "Report written." }]
"""

HEADER = """\
schema_version = 1
name = "test"
label = "factory:test"

[repository]
path = "{repo}"
github = "acme/webapp"
base_branch = "main"
test_cmd = {test_cmd}
protected = ["tests/**", ".github/**", "**/conftest.py"]

[defaults]
harness = "claude"
timeout = 60
publish = {publish}

[implement]
engine = "{engine}"
reviewer = "{reviewer}"
max_attempts = {max_attempts}

[blueprint]
start = "intake"
max_stage_visits = {max_visits}
max_transitions = {max_transitions}

"""


def write_factory(
    root: Path,
    repo: Path,
    *,
    engine: str = "builtin",
    stages: str = DEFAULT_STAGES,
    reviewer: str = "codex",
    reviewer_harness: str = "codex",
    implementer_harness: str = "claude",
    max_attempts: int = 3,
    max_visits: int = 3,
    max_transitions: int = 20,
    publish: bool = False,
    test_cmd: str | None = None,
    extra_scorers: tuple[tuple[str, str, float], ...] = (),
) -> Path:
    """Write a complete factory into ``root`` (outside the repo) and return factory.toml's path."""
    root.mkdir(parents=True, exist_ok=True)
    cmd = test_cmd if test_cmd is not None else gate_cmd()
    header = HEADER.format(
        repo=str(repo).replace("\\", "/"),
        test_cmd='"' + cmd.replace("\\", "\\\\").replace('"', '\\"') + '"',
        publish="true" if publish else "false",
        engine=engine,
        reviewer=reviewer,
        max_attempts=max_attempts,
        max_visits=max_visits,
        max_transitions=max_transitions,
    )
    (root / "factory.toml").write_text(header + stages, encoding="utf-8")
    write_worker(root, "foreman", "foreman", "claude")
    write_worker(root, "spec", "spec", "claude")
    write_worker(root, "implementer", "implement", implementer_harness, skills=("coding",))
    write_worker(root, "reviewer", "review", reviewer_harness)
    write_skill(root, "coding")
    for name, stage, rate in extra_scorers:
        write_scorer(root, name, stage, rate)
    return root / "factory.toml"


def load(root: Path, repo: Path, **kwargs: object) -> FactoryConfig:
    """Write a factory and load it."""
    return load_config(write_factory(root, repo, **kwargs))  # type: ignore[arg-type]
