"""Run records: run ids, ``state.json``, ``events.jsonl`` and stage artifacts, all written atomically."""

from __future__ import annotations

import contextlib
import json
import os
import secrets
import sys
import tempfile
import time
import unicodedata
from collections.abc import Callable, Iterator
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from multiagent_factory.statuses import Status

Clock = Callable[[], datetime]
RunIdFactory = Callable[[], str]
STATE_SCHEMA = "multiagent-factory/run-state@1"


def utc_now() -> datetime:
    """Timezone-aware current time (injectable in tests)."""
    return datetime.now(UTC)


def iso(moment: datetime) -> str:
    """ISO-8601 UTC timestamp with a trailing ``Z``."""
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def new_run_id(clock: Clock = utc_now) -> str:
    """``YYYYMMDD-HHMMSS-<4 hex>``, like the kit's run ids."""
    return f"{clock().astimezone(UTC):%Y%m%d-%H%M%S}-{secrets.token_hex(2)}"


def short_path(path: Path) -> str:
    """``path`` from the current folder when it is inside it, for messages."""
    try:
        return str(path.relative_to(Path.cwd()))
    except ValueError:
        return str(path)


def _patiently[T](action: Callable[[], T], tries: int = 40) -> T:
    """Do ``action``, and again for up to two seconds while Windows says the file is in use."""
    for _ in range(tries - 1):
        try:
            return action()
        except PermissionError:
            time.sleep(0.05)
    return action()


def atomic_write(path: Path, text: str) -> None:
    """Write ``text`` to ``path`` so readers never see a half-written file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())  # or a power cut could leave it empty
        # On Windows this fails for a moment while another command reads the file.
        _patiently(lambda: Path(tmp).replace(path))
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def visible(text: str) -> str:
    """Show characters that a screen hides, such as ``<U+200B>``: they can carry instructions."""
    return "".join(
        f"<U+{ord(c):04X}>"
        if c not in "\n\t\u200c\u200d" and unicodedata.category(c) in ("Cf", "Cc", "Zl", "Zp", "Co")
        else c
        for c in text.replace("\r\n", "\n")
    )


@dataclass
class WorkItem:
    """What the run is about: a GitHub issue or a free-text request."""

    kind: str  # "issue" | "request"
    title: str
    body: str
    number: int | None = None
    url: str = ""
    comments: list[str] = field(default_factory=list)
    author: str = ""
    author_trusted: bool = False  # the author can write to the repository
    comments_left_out: int = 0  # comments by people who cannot

    def render(self) -> str:
        """Plain text for prompts and for the person who decides: both see the same."""
        return visible(self._text())

    def _text(self) -> str:
        if self.kind == "issue":
            head = f"GitHub issue #{self.number}: {self.title}"
            parts = [head, "", self.body.strip() or "(no description)"]
            if self.author:
                parts.insert(1, f"Written by {self.author}.")
            for i, comment in enumerate(self.comments, 1):
                parts += ["", f"--- comment {i} ---", comment.strip()]
            return "\n".join(parts)
        return f"Request: {self.title}\n\n{self.body.strip()}".strip()


@dataclass
class Question:
    """A decision for a human: the choices, the one the worker would pick, and why."""

    question: str
    options: list[str] = field(default_factory=list)
    recommendation: str = ""
    reason: str = ""

    @classmethod
    def parse(cls, raw: object) -> Question:
        """Read a question object, or the plain string that earlier versions recorded."""
        if isinstance(raw, str):
            raw = {"question": raw}
        if not isinstance(raw, dict):
            raise TypeError("a question must be a string or an object")
        text = raw.get("question")
        options = raw.get("options") or []
        recommendation = raw.get("recommendation") or ""
        reason = raw.get("reason") or ""
        if not isinstance(text, str) or not text.strip():
            raise TypeError("a question needs a non-empty 'question' string")
        if not isinstance(options, list) or not all(isinstance(o, str) for o in options):
            raise TypeError("a question's 'options' must be a list of strings")
        if not isinstance(recommendation, str) or not isinstance(reason, str):
            raise TypeError("a question's 'recommendation' and 'reason' must be strings")
        return cls(text.strip(), list(options), recommendation.strip(), reason.strip())


@dataclass
class Invocation:
    """One agent call: what was asked for, what the CLI reported, and what it used."""

    seq: int
    stage: str
    worker: str
    role: str
    harness: str
    model_asked: str | None = None
    model_reported: str | None = None
    input_tokens: int | None = None
    cached_input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None
    duration: float = 0.0
    exit_code: int = 0
    denied: list[str] = field(default_factory=list)  # tools the CLI refused to let it use


@dataclass
class StageEntry:
    """What one finished stage visit produced."""

    seq: int
    stage: str
    visit: int
    route: str
    summary: str
    outputs: dict[str, str] = field(default_factory=dict)
    questions: list[Question] = field(default_factory=list)


@dataclass
class Answer:
    """A human answer given at a gate."""

    stage: str
    gate: str
    text: str
    at: str
    seq: int = 0  # the ``seq`` of the pause it answers


@dataclass
class Pause:
    """Why and where a run is waiting: ``kind`` is ``gate``, ``publish`` or ``request``."""

    kind: str
    stage: str
    gate: str
    prompt: str
    summary: str
    questions: list[Question] = field(default_factory=list)
    seq: int = 0  # the stage run that paused, so an older answer cannot pass a newer gate


@dataclass
class CheckRecord:
    """A check the factory itself ran (not something a worker claimed)."""

    name: str
    command: str
    exit_code: int
    duration: float
    log: str = ""
    note: str = ""  # what the exit code covers, for example how many tests passed


@dataclass
class RunState:
    """Everything needed to show, resume or score a run. Serialised to ``state.json``."""

    run_id: str
    factory: str
    status: str
    work_item: WorkItem
    created_at: str
    updated_at: str
    publish: bool = False
    post: bool = False
    exit_code: int | None = None
    finished_at: str | None = None
    current_stage: str = ""
    transitions: int = 0
    seq: int = 0
    visits: dict[str, int] = field(default_factory=dict)
    stage_log: list[StageEntry] = field(default_factory=list)
    answers: list[Answer] = field(default_factory=list)
    pause: Pause | None = None
    branch: str = ""
    base_branch: str = ""
    base_commit: str = ""
    head_commit: str = ""
    worktree: str = ""
    engine_record: str = ""
    checks: list[CheckRecord] = field(default_factory=list)
    invocations: list[Invocation] = field(default_factory=list)
    builders: list[str] = field(default_factory=list)  # harnesses that were asked to write code
    review_notes: list[str] = field(default_factory=list)
    not_verified: list[str] = field(default_factory=list)
    partial_review: str = ""  # set when the newest review could not see the whole change
    left_out: list[str] = field(default_factory=list)  # machine-made files kept out of the change
    pr_url: str = ""
    retry_note: str = ""
    message: str = ""
    error: str = ""

    def to_json(self) -> str:
        """Serialise with a schema marker."""
        payload = {"schema": STATE_SCHEMA, **asdict(self)}
        return json.dumps(payload, indent=2, sort_keys=False) + "\n"

    @classmethod
    def from_dict(cls, data: dict[str, object]) -> RunState:
        """Rebuild a state from ``state.json`` content; raises ValueError when malformed."""
        try:
            item = data["work_item"]
            if not isinstance(item, dict):
                raise TypeError("work_item must be an object")
            pause_raw = data.get("pause")
            fields = {k: v for k, v in data.items() if k not in {"schema", "work_item", "pause"}}
            stage_log = [StageEntry(**_asked(e)) for e in _dicts(fields.pop("stage_log", []))]  # type: ignore[arg-type]
            answers = [Answer(**a) for a in _dicts(fields.pop("answers", []))]  # type: ignore[arg-type]
            checks = [CheckRecord(**c) for c in _dicts(fields.pop("checks", []))]  # type: ignore[arg-type]
            calls = [Invocation(**c) for c in _dicts(fields.pop("invocations", []))]  # type: ignore[arg-type]
            return cls(
                work_item=WorkItem(**item),
                pause=Pause(**_asked(pause_raw)) if isinstance(pause_raw, dict) else None,  # type: ignore[arg-type]
                stage_log=stage_log,
                answers=answers,
                checks=checks,
                invocations=calls,
                **fields,  # type: ignore[arg-type]
            )
        except (KeyError, TypeError) as exc:
            raise ValueError(f"malformed run state: {exc}") from exc


def _asked(entry: dict[str, object]) -> dict[str, object]:
    """Turn an entry's recorded questions back into :class:`Question` objects."""
    raw = entry.get("questions") or []
    if not isinstance(raw, list):
        raise TypeError("'questions' must be a list")
    return {**entry, "questions": [Question.parse(q) for q in raw if q != ""]}


def _dicts(value: object) -> list[dict[str, object]]:
    if not isinstance(value, list) or not all(isinstance(v, dict) for v in value):
        raise TypeError("expected a list of objects")
    return value


class RunBusy(Exception):
    """Another factory command is working on this run."""


def _try_lock(fd: int) -> bool:
    """Lock an open file without waiting. The system releases it when the process ends."""
    try:
        if sys.platform == "win32":
            import msvcrt

            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    return True


class RunStore:
    """Reads and writes ``<runs_dir>/<run-id>/``."""

    def __init__(self, runs_dir: Path, clock: Clock = utc_now) -> None:
        self.runs_dir = runs_dir
        self.clock = clock

    def run_dir(self, run_id: str) -> Path:
        """Folder of one run. Rejects ids that could escape the runs folder."""
        if not run_id or run_id in {".", ".."} or "/" in run_id or "\\" in run_id:
            raise ValueError(f"invalid run id {run_id!r}")
        return self.runs_dir / run_id

    def exists(self, run_id: str) -> bool:
        """True when a run with this id has a ``state.json``."""
        return (self.run_dir(run_id) / "state.json").is_file()

    def create(self, state: RunState) -> Path:
        """Create the run folder, failing if the id is already used."""
        folder = self.run_dir(state.run_id)
        folder.mkdir(parents=True, exist_ok=False)
        self.save(state)
        return folder

    @contextlib.contextmanager
    def lock(self, run_id: str) -> Iterator[None]:
        """Hold this run so that only one command works on it. Raises :class:`RunBusy`.

        The lock dies with the process, so a run whose computer restarted is free again.
        """
        folder = self.run_dir(run_id)
        if not folder.is_dir():
            yield
            return
        fd = os.open(folder / "lock", os.O_RDWR | os.O_CREAT)
        try:
            if not _try_lock(fd):
                raise RunBusy(f"another factory command is working on run {run_id}")
            yield
        finally:
            os.close(fd)

    def is_busy(self, run_id: str) -> bool:
        """True while another command holds the run."""
        try:
            with self.lock(run_id):
                return False
        except RunBusy:
            return True

    def save(self, state: RunState) -> None:
        """Persist ``state`` atomically, bumping ``updated_at``."""
        state.updated_at = iso(self.clock())
        atomic_write(self.run_dir(state.run_id) / "state.json", state.to_json())

    def load(self, run_id: str) -> RunState:
        """Load a run; raises FileNotFoundError when it does not exist."""
        path = self.run_dir(run_id) / "state.json"
        try:
            data = json.loads(_patiently(lambda: path.read_text(encoding="utf-8")))
        except FileNotFoundError:
            raise FileNotFoundError(f"no run {run_id!r} under {self.runs_dir}") from None
        except json.JSONDecodeError as exc:
            raise ValueError(f"{path} is not valid JSON: {exc}") from exc
        if not isinstance(data, dict):
            raise ValueError(f"{path} must contain a JSON object")
        return RunState.from_dict(data)

    def list_ids(self) -> list[str]:
        """Run ids that have a state file, oldest first."""
        if not self.runs_dir.is_dir():
            return []
        return sorted(d.name for d in self.runs_dir.iterdir() if (d / "state.json").is_file())

    def append_event(self, run_id: str, event: str, **fields: object) -> None:
        """Append one JSON line to ``events.jsonl``."""
        line = json.dumps({"ts": iso(self.clock()), "event": event, **fields}, sort_keys=False)
        path = self.run_dir(run_id) / "events.jsonl"
        with path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(line + "\n")

    def read_events(self, run_id: str) -> list[dict[str, object]]:
        """All events of a run; malformed lines are skipped."""
        path = self.run_dir(run_id) / "events.jsonl"
        if not path.is_file():
            return []
        events: list[dict[str, object]] = []
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                parsed = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, dict):
                events.append(parsed)
        return events

    def stage_dir(self, run_id: str, seq: int, stage: str, suffix: str = "") -> Path:
        """Artifact folder for one stage invocation."""
        folder = self.run_dir(run_id) / "stages" / f"{seq:02d}-{stage}{suffix}"
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def write_text(self, run_id: str, relative: str, text: str) -> Path:
        """Write a text artifact inside the run folder and return its path."""
        path = self.run_dir(run_id) / relative
        atomic_write(path, text)
        return path

    def append_score(self, run_id: str, entry: dict[str, object]) -> None:
        """Append one scorer verdict to ``scores.jsonl``."""
        path = self.run_dir(run_id) / "scores.jsonl"
        with path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(entry) + "\n")

    def read_scores(self, run_id: str) -> list[dict[str, object]]:
        """All scorer verdicts of a run."""
        path = self.run_dir(run_id) / "scores.jsonl"
        if not path.is_file():
            return []
        rows: list[dict[str, object]] = []
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                parsed = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, dict):
                rows.append(parsed)
        return rows


def is_open_status(status: str) -> bool:
    """True for runs that are still in flight or waiting for a human."""
    return status in {Status.RUNNING.value, Status.WAITING_ON_HUMAN.value}
