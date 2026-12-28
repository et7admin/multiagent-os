"""Load and strictly validate ``factory.toml`` plus its worker, skill and scorer files."""

from __future__ import annotations

import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from multiagent_factory import frontmatter
from multiagent_factory.blueprint import END, STAGE_KINDS, Blueprint, Gate, Route, Stage
from multiagent_factory.statuses import ConfigError

SCHEMA_VERSION = 1
HARNESS_NAMES: tuple[str, ...] = ("claude", "codex", "agy")
HARNESS_FAMILY: dict[str, str] = {"claude": "anthropic", "codex": "openai", "agy": "google"}
WORKER_ROLES: tuple[str, ...] = ("foreman", "triage", "spec", "implement", "review", "custom")
ENGINES: tuple[str, ...] = ("kit", "builtin")
REVIEWERS: tuple[str, ...] = ("claude", "codex", "agy", "both")
KIT_ENGINE_HARNESSES: tuple[str, ...] = ("claude", "agy")
KIT_REVIEWERS: tuple[str, ...] = ("claude", "codex", "both")
DEFAULT_MAX_STAGE_VISITS = 3
DEFAULT_MAX_TRANSITIONS = 20

_NAME_RE = re.compile(r"^[a-z][a-z0-9_-]*$")
_GITHUB_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")

_TOP_KEYS = {"schema_version", "name", "label", "repository", "defaults", "implement", "blueprint"}
_REPO_KEYS = {
    "path",
    "github",
    "base_branch",
    "test_cmd",
    "setup_cmd",
    "test_timeout",
    "test_env",
    "protected",
    "allow_test_setup",
    "allow_private_data",
}
_DEFAULT_KEYS = {"harness", "timeout", "publish"}
_IMPLEMENT_KEYS = {"engine", "reviewer", "max_attempts"}
_BLUEPRINT_KEYS = {"start", "foreman", "max_stage_visits", "max_transitions", "stages"}
_STAGE_KEYS = {"kind", "worker", "prompt", "routes", "gate"}
_ROUTE_KEYS = {"to", "when"}
_GATE_KEYS = {"name", "prompt", "final"}
_WORKER_KEYS = {"description", "role", "harness", "model", "skills"}
_SCORER_KEYS = {
    "description",
    "stages",
    "labels",
    "passing_score",
    "sampling_rate",
    "harness",
    "model",
}
_LABEL_KEYS = {"value", "description", "score"}


@dataclass(frozen=True)
class Worker:
    """A stage worker: standing instructions plus the harness that runs them."""

    name: str
    description: str
    role: str
    harness: str
    model: str | None
    skills: tuple[str, ...]
    body: str
    path: Path


@dataclass(frozen=True)
class Skill:
    """An Agent Skill whose text is appended to the prompts of workers that list it."""

    name: str
    description: str
    body: str
    path: Path


@dataclass(frozen=True)
class ScorerLabel:
    """One allowed verdict of a scorer."""

    value: str
    description: str
    score: float


@dataclass(frozen=True)
class Scorer:
    """A sampled judge that grades stage outputs after a run."""

    name: str
    description: str
    stages: tuple[str, ...]
    labels: tuple[ScorerLabel, ...]
    passing_score: float
    sampling_rate: float
    harness: str
    model: str | None
    body: str
    path: Path


@dataclass(frozen=True)
class FactoryConfig:
    """A fully validated factory."""

    path: Path
    name: str
    label: str
    repo_path: Path
    github: str
    base_branch: str
    test_cmd: str
    protected: tuple[str, ...]
    harness: str
    timeout: int
    publish: bool
    engine: str
    reviewer: str
    max_attempts: int
    blueprint: Blueprint
    foreman: str
    max_stage_visits: int
    max_transitions: int
    workers: Mapping[str, Worker]
    skills: Mapping[str, Skill]
    scorers: Mapping[str, Scorer]
    setup_cmd: str = ""
    test_timeout: int = 600
    test_env: tuple[str, ...] = ()
    allow_test_setup: tuple[str, ...] = ()
    allow_private_data: tuple[str, ...] = ()

    @property
    def root(self) -> Path:
        """Directory holding ``factory.toml``, ``workers/``, ``skills/`` and ``.factory/``."""
        return self.path.parent

    @property
    def runs_dir(self) -> Path:
        """Where run records live."""
        return self.root / ".factory" / "runs"

    def stage_worker(self, stage: Stage) -> Worker | None:
        """The loaded worker of a stage, if it has one."""
        return _worker_of(self.workers, stage)

    def implementer_harnesses(self) -> set[str]:
        """Harness names used by the workers of reachable ``implement`` stages."""
        reach = self.blueprint.reachable()
        found: set[str] = set()
        for name, stage in self.blueprint.stages.items():
            worker = self.stage_worker(stage)
            if stage.kind == "implement" and worker is not None and name in reach:
                found.add(worker.harness)
        return found

    def used_harnesses(self) -> set[str]:
        """Every harness a run of this blueprint can invoke (including the foreman's)."""
        return {worker.harness for worker in self.used_workers()}

    def used_workers(self) -> list[Worker]:
        """Every worker a run of this blueprint can invoke, by name."""
        reach = self.blueprint.reachable()
        used: dict[str, Worker] = {}
        for name, stage in self.blueprint.stages.items():
            worker = self.stage_worker(stage)
            if worker is not None and name in reach:
                used[worker.name] = worker
        foreman = self.workers.get(self.foreman)
        if foreman is not None and any(
            s.gate is not None and not s.gate.final
            for n, s in self.blueprint.stages.items()
            if n in reach
        ):
            used[foreman.name] = foreman
        return [used[name] for name in sorted(used)]


def _worker_of(workers: Mapping[str, Worker], stage: Stage) -> Worker | None:
    if stage.worker is None:
        return None
    return workers.get(stage.worker)


class _Problems:
    def __init__(self) -> None:
        self.items: list[str] = []

    def add(self, message: str) -> None:
        self.items.append(message)


def family(harness: str) -> str:
    """Model family of a harness, used for the cross-family rule."""
    return HARNESS_FAMILY.get(harness, harness)


def load_config(path: Path) -> FactoryConfig:
    """Load ``path`` (a ``factory.toml``). Raises :class:`ConfigError` listing every problem."""
    problems = _Problems()
    # Absolute, because records and test copies are used from other folders.
    path = path.absolute()
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigError([f"cannot read {path.name}: {exc}"]) from exc
    try:
        data = tomllib.loads(raw)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError([f"{path.name} is not valid TOML: {exc}"]) from exc
    config = _build(path, data, problems)
    if problems.items or config is None:
        raise ConfigError(problems.items or [f"{path.name} could not be loaded"])
    return config


# --------------------------------------------------------------------------- typed getters


def _unknown(
    table: Mapping[str, object], allowed: set[str], path: str, p: _Problems, where: str = ""
) -> None:
    for key in table:
        if key not in allowed:
            p.add(f"unknown key '{path}{key}'" + (f" in {where}" if where else ""))


def _sub(
    table: Mapping[str, object], key: str, path: str, p: _Problems
) -> Mapping[str, object] | None:
    value = table.get(key)
    if value is None:
        return None
    if not isinstance(value, dict):
        p.add(f"'{path}{key}' must be a table")
        return None
    return value


def _str(
    table: Mapping[str, object],
    key: str,
    path: str,
    p: _Problems,
    *,
    default: str | None = None,
    required: bool = False,
) -> str | None:
    if key not in table:
        if required:
            p.add(f"missing required key '{path}{key}'")
        return default
    value = table[key]
    if not isinstance(value, str) or (required and not value.strip()):
        p.add(
            f"'{path}{key}' must be a non-empty string"
            if required
            else f"'{path}{key}' must be a string"
        )
        return default
    return value


def _int(
    table: Mapping[str, object],
    key: str,
    path: str,
    p: _Problems,
    *,
    default: int,
    minimum: int = 1,
) -> int:
    if key not in table:
        return default
    value = table[key]
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        p.add(f"'{path}{key}' must be an integer >= {minimum}")
        return default
    return value


def _bool(table: Mapping[str, object], key: str, path: str, p: _Problems, *, default: bool) -> bool:
    if key not in table:
        return default
    value = table[key]
    if not isinstance(value, bool):
        p.add(f"'{path}{key}' must be true or false")
        return default
    return value


def _str_list(table: Mapping[str, object], key: str, path: str, p: _Problems) -> tuple[str, ...]:
    if key not in table:
        return ()
    value = table[key]
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        p.add(f"'{path}{key}' must be a list of strings")
        return ()
    return tuple(str(v) for v in value)


# --------------------------------------------------------------------------- builders


def _build(path: Path, data: dict[str, object], p: _Problems) -> FactoryConfig | None:
    root = path.parent
    _unknown(data, _TOP_KEYS, "", p)
    version = data.get("schema_version")
    if version != SCHEMA_VERSION:
        p.add(f"schema_version must be {SCHEMA_VERSION} (found {version!r})")
    name = _str(data, "name", "", p, required=True) or "factory"
    label = _str(data, "label", "", p, required=True) or ""

    repo = _sub(data, "repository", "", p) or {}
    _unknown(repo, _REPO_KEYS, "repository.", p)
    repo_rel = _str(repo, "path", "repository.", p, default=".") or "."
    github = _str(repo, "github", "repository.", p, default="") or ""
    if github and not _GITHUB_RE.match(github):
        p.add("'repository.github' must look like 'owner/name'")
    base_branch = _str(repo, "base_branch", "repository.", p, default="main") or "main"
    test_cmd = _str(repo, "test_cmd", "repository.", p, default="") or ""
    protected = _str_list(repo, "protected", "repository.", p)
    setup_cmd = _str(repo, "setup_cmd", "repository.", p, default="") or ""
    test_timeout = _int(repo, "test_timeout", "repository.", p, default=600)
    test_env = _str_list(repo, "test_env", "repository.", p)
    allow_test_setup = _str_list(repo, "allow_test_setup", "repository.", p)
    allow_private_data = _str_list(repo, "allow_private_data", "repository.", p)

    defaults = _sub(data, "defaults", "", p) or {}
    _unknown(defaults, _DEFAULT_KEYS, "defaults.", p)
    harness = _str(defaults, "harness", "defaults.", p, default="claude") or "claude"
    if harness not in HARNESS_NAMES:
        p.add(f"'defaults.harness' must be one of {', '.join(HARNESS_NAMES)} (found {harness!r})")
    timeout = _int(defaults, "timeout", "defaults.", p, default=1800)
    publish = _bool(defaults, "publish", "defaults.", p, default=False)

    impl = _sub(data, "implement", "", p) or {}
    _unknown(impl, _IMPLEMENT_KEYS, "implement.", p)
    engine = _str(impl, "engine", "implement.", p, default="builtin") or "builtin"
    if engine not in ENGINES:
        p.add(f"'implement.engine' must be one of {', '.join(ENGINES)} (found {engine!r})")
    reviewer = _str(impl, "reviewer", "implement.", p, default="codex") or "codex"
    if reviewer not in REVIEWERS:
        p.add(f"'implement.reviewer' must be one of {', '.join(REVIEWERS)} (found {reviewer!r})")
    max_attempts = _int(impl, "max_attempts", "implement.", p, default=3)
    if engine == "builtin" and not test_cmd.strip():
        p.add('implement.engine = "builtin" requires repository.test_cmd')
    if engine == "kit" and reviewer not in KIT_REVIEWERS:
        p.add(
            f"implement.reviewer = {reviewer!r} is not supported by engine 'kit' "
            f"(use one of {', '.join(KIT_REVIEWERS)})"
        )
    if engine == "builtin" and reviewer == "both":
        p.add("implement.reviewer = 'both' is only supported by engine 'kit'")

    bp = _sub(data, "blueprint", "", p)
    if bp is None:
        p.add("missing required table 'blueprint'")
        return None
    _unknown(bp, _BLUEPRINT_KEYS, "blueprint.", p)
    start = _str(bp, "start", "blueprint.", p, required=True) or ""
    foreman = _str(bp, "foreman", "blueprint.", p, default="foreman") or "foreman"
    max_visits = _int(bp, "max_stage_visits", "blueprint.", p, default=DEFAULT_MAX_STAGE_VISITS)
    max_trans = _int(bp, "max_transitions", "blueprint.", p, default=DEFAULT_MAX_TRANSITIONS)
    stages = _build_stages(bp, p)
    blueprint = Blueprint(start=start, stages=stages)
    _check_graph(blueprint, p)

    workers = _load_workers(root, stages, foreman, harness, reviewer, p)
    skills = _load_skills(root, workers, p)
    _check_workers(blueprint, workers, foreman, p)
    _check_cross_family(blueprint, workers, engine, reviewer, p)
    scorers = _load_scorers(root, blueprint, harness, p)

    return FactoryConfig(
        path=path,
        name=name,
        label=label,
        repo_path=(root / repo_rel).resolve(),
        github=github,
        base_branch=base_branch,
        test_cmd=test_cmd,
        protected=protected,
        harness=harness,
        timeout=timeout,
        publish=publish,
        engine=engine,
        reviewer=reviewer,
        max_attempts=max_attempts,
        blueprint=blueprint,
        foreman=foreman,
        max_stage_visits=max_visits,
        max_transitions=max_trans,
        workers=workers,
        skills=skills,
        scorers=scorers,
        setup_cmd=setup_cmd,
        test_timeout=test_timeout,
        test_env=test_env,
        allow_test_setup=allow_test_setup,
        allow_private_data=allow_private_data,
    )


def _build_stages(bp: Mapping[str, object], p: _Problems) -> dict[str, Stage]:
    raw_stages = bp.get("stages")
    if raw_stages is None:
        p.add("missing required table 'blueprint.stages'")
        return {}
    if not isinstance(raw_stages, dict) or not raw_stages:
        p.add("'blueprint.stages' must be a non-empty table of stages")
        return {}
    stages: dict[str, Stage] = {}
    for stage_name, raw in raw_stages.items():
        path = f"blueprint.stages.{stage_name}."
        if not _NAME_RE.match(stage_name) or stage_name == END:
            p.add(
                f"invalid stage name '{stage_name}' (lowercase letters, digits, '-', '_'; not 'end')"
            )
            continue
        if not isinstance(raw, dict):
            p.add(f"'blueprint.stages.{stage_name}' must be a table")
            continue
        _unknown(raw, _STAGE_KEYS, path, p)
        kind = _str(raw, "kind", path, p, default="worker") or "worker"
        if kind not in STAGE_KINDS:
            p.add(f"'{path}kind' must be one of {', '.join(STAGE_KINDS)} (found {kind!r})")
            kind = "worker"
        worker = _str(raw, "worker", path, p)
        if kind in ("worker", "implement") and not worker:
            p.add(f"missing required key '{path}worker' (stage kind {kind!r} needs a worker)")
        if kind == "pr" and worker:
            p.add(f"'{path}worker' is not allowed on a 'pr' stage")
        prompt = _str(raw, "prompt", path, p, default="") or ""
        routes = _build_routes(raw, path, p)
        gate = _build_gate(raw, path, p)
        if gate is not None and kind != "worker":
            p.add(f"'{path}gate' is only allowed on worker stages")
        if kind in ("implement", "pr") and len(routes) != 1:
            p.add(f"stage '{stage_name}' of kind {kind!r} needs exactly one route")
        if gate is not None and gate.final and any(r.to != END for r in routes):
            p.add(f"stage '{stage_name}' has a final gate, so its routes may only go to 'end'")
        stages[stage_name] = Stage(
            name=stage_name,
            kind=kind,  # type: ignore[arg-type]
            worker=worker,
            prompt=prompt,
            routes=routes,
            gate=gate,
        )
    return stages


def _build_routes(raw: Mapping[str, object], path: str, p: _Problems) -> tuple[Route, ...]:
    routes_raw = raw.get("routes")
    if routes_raw is None:
        p.add(f"missing required key '{path}routes'")
        return ()
    if not isinstance(routes_raw, list) or not routes_raw:
        p.add(f"'{path}routes' must be a non-empty list of {{ to, when }} tables")
        return ()
    routes: list[Route] = []
    for i, item in enumerate(routes_raw):
        rpath = f"{path}routes[{i}]."
        if not isinstance(item, dict):
            p.add(f"'{path}routes[{i}]' must be a table with 'to' and 'when'")
            continue
        _unknown(item, _ROUTE_KEYS, rpath, p)
        to = _str(item, "to", rpath, p, required=True)
        when = _str(item, "when", rpath, p, required=True)
        if to and when:
            if any(r.to == to for r in routes):
                p.add(f"'{path}routes' lists target '{to}' more than once")
            routes.append(Route(to=to, when=when))
    return tuple(routes)


def _build_gate(raw: Mapping[str, object], path: str, p: _Problems) -> Gate | None:
    if "gate" not in raw:
        return None
    gate_raw = raw["gate"]
    gpath = f"{path}gate."
    if not isinstance(gate_raw, dict):
        p.add(f"'{path}gate' must be a table with 'name' and 'prompt'")
        return None
    _unknown(gate_raw, _GATE_KEYS, gpath, p)
    name = _str(gate_raw, "name", gpath, p, required=True)
    prompt = _str(gate_raw, "prompt", gpath, p, required=True)
    final = _bool(gate_raw, "final", gpath, p, default=False)
    if name and prompt:
        return Gate(name=name, prompt=prompt, final=final)
    return None


def _check_graph(blueprint: Blueprint, p: _Problems) -> None:
    if not blueprint.stages:
        return
    if blueprint.start not in blueprint.stages:
        if blueprint.start:
            p.add(f"blueprint.start {blueprint.start!r} is not a stage")
        return
    for stage, target in blueprint.unknown_targets():
        p.add(f"stage '{stage}' routes to unknown stage '{target}'")
    reach = blueprint.reachable()
    for name in blueprint.stages:
        if name not in reach:
            p.add(f"stage '{name}' is unreachable from start '{blueprint.start}'")


# --------------------------------------------------------------------------- files


def _read_doc(path: Path, p: _Problems, rel: str) -> frontmatter.Document | None:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        p.add(f"cannot read {rel}: {exc}")
        return None
    try:
        return frontmatter.parse(text)
    except frontmatter.FrontmatterError as exc:
        p.add(f"{rel}: {exc}")
        return None


def _meta_str(
    meta: Mapping[str, frontmatter.Value], key: str, rel: str, p: _Problems
) -> str | None:
    value = meta.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        p.add(f"{rel}: '{key}' must be a string")
        return None
    return value


def _load_workers(
    root: Path,
    stages: Mapping[str, Stage],
    foreman: str,
    default_harness: str,
    reviewer: str,
    p: _Problems,
) -> dict[str, Worker]:
    names: list[str] = []
    workers_dir = root / "workers"
    if workers_dir.is_dir():
        names.extend(sorted(d.name for d in workers_dir.iterdir() if (d / "worker.md").is_file()))
    needed = [s.worker for s in stages.values() if s.worker]
    if any(s.gate and not s.gate.final for s in stages.values()):
        needed.append(foreman)
    for worker_name in needed:
        if worker_name not in names:
            names.append(worker_name)
    workers: dict[str, Worker] = {}
    for name in names:
        rel = f"workers/{name}/worker.md"
        file = root / "workers" / name / "worker.md"
        if not file.is_file():
            referenced_by = [s.name for s in stages.values() if s.worker == name]
            who = (
                f"stage {', '.join(repr(s) for s in referenced_by)}"
                if referenced_by
                else "the foreman"
            )
            p.add(f"missing worker file: {rel} (needed by {who})")
            continue
        doc = _read_doc(file, p, rel)
        if doc is None:
            continue
        _unknown(doc.meta, _WORKER_KEYS, "", p, rel)
        description = _meta_str(doc.meta, "description", rel, p)
        if not description:
            p.add(f"{rel}: missing required key 'description'")
        role = _meta_str(doc.meta, "role", rel, p) or "custom"
        if role not in WORKER_ROLES:
            p.add(f"{rel}: 'role' must be one of {', '.join(WORKER_ROLES)} (found {role!r})")
        harness = _meta_str(doc.meta, "harness", rel, p)
        if harness is None:
            harness = (
                reviewer if role == "review" and reviewer in HARNESS_NAMES else default_harness
            )
        if harness not in HARNESS_NAMES:
            p.add(f"{rel}: 'harness' must be one of {', '.join(HARNESS_NAMES)} (found {harness!r})")
        model = _meta_str(doc.meta, "model", rel, p)
        skills_raw = doc.meta.get("skills", [])
        if skills_raw is None:
            skills_raw = []
        if not isinstance(skills_raw, list) or not all(isinstance(s, str) for s in skills_raw):
            p.add(f"{rel}: 'skills' must be a list of skill names")
            skills_raw = []
        workers[name] = Worker(
            name=name,
            description=description or "",
            role=role,
            harness=harness,
            model=model,
            skills=tuple(str(s) for s in skills_raw),
            body=doc.body.strip(),
            path=file,
        )
    return workers


def _load_skills(root: Path, workers: Mapping[str, Worker], p: _Problems) -> dict[str, Skill]:
    skills: dict[str, Skill] = {}
    for worker in workers.values():
        for skill_name in worker.skills:
            if skill_name in skills:
                continue
            rel = f"skills/{skill_name}/SKILL.md"
            file = root / "skills" / skill_name / "SKILL.md"
            if not file.is_file():
                p.add(f"skill '{skill_name}' not found: {rel} (listed by worker '{worker.name}')")
                continue
            doc = _read_doc(file, p, rel)
            if doc is None:
                continue
            name = _meta_str(doc.meta, "name", rel, p)
            description = _meta_str(doc.meta, "description", rel, p)
            if not name or not description:
                p.add(f"{rel}: frontmatter needs 'name' and 'description'")
                continue
            if name != skill_name:
                p.add(f"{rel}: frontmatter name {name!r} must match the folder name {skill_name!r}")
                continue
            skills[skill_name] = Skill(
                name=name, description=description, body=doc.body.strip(), path=file
            )
    return skills


def _check_workers(
    blueprint: Blueprint, workers: Mapping[str, Worker], foreman: str, p: _Problems
) -> None:
    gated = [s for s in blueprint.stages.values() if s.gate and not s.gate.final]
    if gated and foreman not in workers:
        p.add(f"blueprint.foreman {foreman!r} has no worker file (needed to route after a gate)")
    for stage in blueprint.stages.values():
        worker = _worker_of(workers, stage)
        if stage.kind == "implement" and worker is not None and worker.role != "implement":
            p.add(
                f"stage '{stage.name}' is an implement stage but worker "
                f"'{worker.name}' has role {worker.role!r} (expected 'implement')"
            )


def _check_cross_family(
    blueprint: Blueprint,
    workers: Mapping[str, Worker],
    engine: str,
    reviewer: str,
    p: _Problems,
) -> None:
    implementers: dict[str, Worker] = {}
    for stage in blueprint.stages.values():
        found = _worker_of(workers, stage)
        if stage.kind == "implement" and found is not None:
            implementers[found.name] = found
    for impl in implementers.values():
        if engine == "kit" and impl.harness not in KIT_ENGINE_HARNESSES:
            p.add(
                f"engine 'kit' cannot run implementer harness {impl.harness!r} "
                f"(worker '{impl.name}'); use one of {', '.join(KIT_ENGINE_HARNESSES)}"
            )
        if reviewer in HARNESS_NAMES and family(reviewer) == family(impl.harness):
            p.add(
                f"cross-family: implement.reviewer {reviewer!r} is the same model family "
                f"({family(reviewer)}) as implementer '{impl.name}' (harness {impl.harness!r})"
            )
    for worker in workers.values():
        if worker.role != "review":
            continue
        for impl in implementers.values():
            if family(worker.harness) == family(impl.harness):
                p.add(
                    f"cross-family: reviewer '{worker.name}' (harness {worker.harness!r}) is the "
                    f"same model family ({family(worker.harness)}) as implementer "
                    f"'{impl.name}' (harness {impl.harness!r})"
                )


def _load_scorers(
    root: Path, blueprint: Blueprint, default_harness: str, p: _Problems
) -> dict[str, Scorer]:
    scorers: dict[str, Scorer] = {}
    sdir = root / "scorers"
    if not sdir.is_dir():
        return scorers
    for folder in sorted(d for d in sdir.iterdir() if d.is_dir()):
        rel = f"scorers/{folder.name}/scorer.md"
        file = folder / "scorer.md"
        if not file.is_file():
            p.add(f"missing scorer file: {rel}")
            continue
        doc = _read_doc(file, p, rel)
        if doc is None:
            continue
        _unknown(doc.meta, _SCORER_KEYS, "", p, rel)
        description = _meta_str(doc.meta, "description", rel, p)
        if not description:
            p.add(f"{rel}: missing required key 'description'")
        stage_names = doc.meta.get("stages")
        if (
            not isinstance(stage_names, list)
            or not stage_names
            or not all(isinstance(s, str) for s in stage_names)
        ):
            p.add(f"{rel}: 'stages' must be a non-empty list of stage names")
            stage_names = []
        for s in stage_names:
            if s not in blueprint.stages:
                p.add(f"{rel}: stage {s!r} is not in the blueprint")
        labels = _scorer_labels(doc.meta.get("labels"), rel, p)
        passing = _scorer_number(doc.meta, "passing_score", rel, p, default=1.0, low=0.0, high=1.0)
        rate = _scorer_number(doc.meta, "sampling_rate", rel, p, default=100.0, low=0.0, high=100.0)
        harness = _meta_str(doc.meta, "harness", rel, p) or default_harness
        if harness not in HARNESS_NAMES:
            p.add(f"{rel}: 'harness' must be one of {', '.join(HARNESS_NAMES)} (found {harness!r})")
        scorers[folder.name] = Scorer(
            name=folder.name,
            description=description or "",
            stages=tuple(str(s) for s in stage_names),
            labels=labels,
            passing_score=passing,
            sampling_rate=rate,
            harness=harness,
            model=_meta_str(doc.meta, "model", rel, p),
            body=doc.body.strip(),
            path=file,
        )
    return scorers


def _scorer_number(
    meta: Mapping[str, frontmatter.Value],
    key: str,
    rel: str,
    p: _Problems,
    *,
    default: float,
    low: float,
    high: float,
) -> float:
    value = meta.get(key)
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int | float) or not low <= value <= high:
        p.add(f"{rel}: '{key}' must be a number between {low:g} and {high:g}")
        return default
    return float(value)


def _scorer_labels(raw: frontmatter.Value, rel: str, p: _Problems) -> tuple[ScorerLabel, ...]:
    if not isinstance(raw, list) or not raw:
        p.add(f"{rel}: 'labels' must be a non-empty list of value/description/score entries")
        return ()
    labels: list[ScorerLabel] = []
    for i, item in enumerate(raw):
        if not isinstance(item, dict):
            p.add(f"{rel}: labels[{i}] must be a mapping")
            continue
        _unknown(item, _LABEL_KEYS, f"labels[{i}].", p, rel)
        value, desc, score = item.get("value"), item.get("description"), item.get("score")
        if not isinstance(value, str) or not value:
            p.add(f"{rel}: labels[{i}] needs a string 'value'")
            continue
        if not isinstance(desc, str):
            p.add(f"{rel}: label {value!r} needs a string 'description'")
            continue
        if isinstance(score, bool) or not isinstance(score, int | float) or not 0 <= score <= 1:
            p.add(f"{rel}: label {value!r} needs a numeric 'score' between 0 and 1")
            continue
        if any(label.value == value for label in labels):
            p.add(f"{rel}: duplicate label {value!r}")
            continue
        labels.append(ScorerLabel(value=value, description=desc, score=float(score)))
    return tuple(labels)
