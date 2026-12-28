"""Run the project's own tests: find the command, clean the environment, use a fresh copy.

``factory doctor`` and the engines both resolve the command here, so the setup check cannot
pass a command that the run then fails to start.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import sys
import tempfile
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from multiagent_factory.outgoing import SECRET_NAME, looks_secret
from multiagent_factory.proc import ProcessStartError, ProcRunner, split_command

if TYPE_CHECKING:
    from multiagent_factory.engine import Git

Which = Callable[[str], str | None]
GITHUB_TOKENS = ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN")
_PYTHON_NAMES = frozenset({"python", "python3", "py"})
_NODE_RUNNERS = frozenset({"npm", "pnpm", "yarn"})
_WINDOWS_SUFFIXES = ("", ".exe", ".cmd", ".bat")
_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


class CommandNotFound(Exception):
    """The command names a program that is not there."""


@dataclass(frozen=True)
class Command:
    """A command ready to start: absolute program, arguments and extra environment."""

    argv: list[str]
    env: dict[str, str]
    from_project: bool = False  # the program comes from the project's own virtual environment


# --------------------------------------------------------------------------- finding the program


def _existing(path: Path) -> str | None:
    for suffix in _WINDOWS_SUFFIXES if sys.platform == "win32" else ("",):
        candidate = path.with_name(path.name + suffix)
        if candidate.is_file():
            return str(candidate)
    return None


def _project_program(repo: Path, name: str) -> str | None:
    """``name`` from the project's ``.venv`` or ``venv``, when it has one."""
    folder = "Scripts" if sys.platform == "win32" else "bin"
    for env in (".venv", "venv"):
        if not (repo / env / "pyvenv.cfg").is_file():
            continue
        found = _existing(repo / env / folder / name)
        if found is None and name in _PYTHON_NAMES:
            found = _existing(repo / env / folder / "python")
        if found is not None:
            return found
    return None


def resolve(command: str, *, which: Which, repo: Path, cwd: Path) -> Command:
    """Turn a configured command into something that starts. Raises :class:`CommandNotFound`.

    A path is looked up in ``cwd`` first (a script that belongs to the change), then in ``repo``
    (for example ``.venv/Scripts/python``, which no fresh copy has). A plain name is looked up in
    the project's virtual environment first, then on PATH. The full path also makes Windows
    ``.cmd`` programs such as ``npm`` start without a shell.
    """
    argv = split_command(command) if command.strip() else []
    if not argv:
        raise CommandNotFound("the command is empty")
    name = argv[0]
    if "/" in name or "\\" in name:
        found = _existing(cwd / name) or _existing(repo / name)
        if found is None:
            raise CommandNotFound(f"'{name}' does not exist in {repo}")
        project = any(part in (".venv", "venv") for part in Path(name).parts)
        return Command([found, *argv[1:]], _python_path(cwd) if project else {}, project)
    launcher_version = name == "py" and len(argv) > 1 and bool(re.match(r"-\d", argv[1]))
    found = None if launcher_version else _project_program(repo, name)
    if found is not None:
        return Command([found, *argv[1:]], _python_path(cwd), True)
    found = which(name)
    if found is None:
        raise CommandNotFound(f"'{name}' is not on PATH")
    return Command([found, *argv[1:]], {})


def _python_path(cwd: Path) -> dict[str, str]:
    """Make the copy win over an editable install, which points at the original checkout."""
    source = cwd / "src" if (cwd / "src").is_dir() else cwd
    earlier = os.environ.get("PYTHONPATH")
    return {"PYTHONPATH": os.pathsep.join([str(source), *([earlier] if earlier else [])])}


def _module_of(argv: Sequence[str]) -> str | None:
    """``pytest`` in ``python -m pytest -q``."""
    for position, arg in enumerate(argv[1:-1], 1):
        if arg == "-m":
            return argv[position + 1].split(".")[0]
        if not arg.startswith("-"):
            return None
    return None


def problem_with(command: Command, *, cwd: Path, runner: ProcRunner) -> str | None:
    """Why the program would not do its job, or None. Runs no tests."""
    program = Path(command.argv[0]).stem.lower()
    module = _module_of(command.argv)
    if module and (program in _PYTHON_NAMES or program.startswith("python")):
        flags = [a for a in command.argv[1 : command.argv.index("-m")] if a != "-"]
        probe = (
            "import importlib.util, sys; sys.exit(importlib.util.find_spec(sys.argv[1]) is None)"
        )
        try:
            result = runner(
                [command.argv[0], *flags, "-c", probe, module],
                cwd=cwd,
                timeout=60,
                env=clean_env(extra=command.env),
            )
        except ProcessStartError as exc:
            return str(exc)
        if result.exit_code != 0:
            return f"{command.argv[0]} cannot import '{module}'; install it for that Python"
    if program in _NODE_RUNNERS:
        return _missing_script(command.argv, cwd)
    return None


def _missing_script(argv: Sequence[str], cwd: Path) -> str | None:
    words = [a for a in argv[1:] if not a.startswith("-")]
    script = words[1] if len(words) > 1 and words[0] in ("run", "run-script") else None
    if script is None and words and words[0] in ("test", "t"):
        script = "test"
    if script is None:
        return None
    try:
        data = json.loads((cwd / "package.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "there is no readable package.json"
    scripts = data.get("scripts") if isinstance(data, dict) else None
    if not isinstance(scripts, dict) or script not in scripts:
        return f"package.json has no '{script}' script"
    return None


# --------------------------------------------------------------------------- environment


def _no_gh_folder() -> str:
    """A folder that does not exist, so ``gh`` finds no saved sign-in."""
    return str(Path(tempfile.gettempdir()) / "multiagent-factory-no-gh-sign-in")


def clean_env(keep: Sequence[str] = (), extra: Mapping[str, str] | None = None) -> dict[str, str]:
    """The environment for code an AI may have written: no tokens, keys or passwords.

    This removes the easy way to take a secret. It is not a sandbox: the code still runs as
    your user and can read files that you can read.
    """
    kept = {name.upper() for name in keep}
    env = {
        name: value
        for name, value in os.environ.items()
        if name.upper() in kept or not (SECRET_NAME.search(name) or looks_secret(value))
    }
    env["GIT_TERMINAL_PROMPT"] = "0"
    if "GH_CONFIG_DIR" not in kept:
        env["GH_CONFIG_DIR"] = _no_gh_folder()
    env.update(extra or {})
    return env


def agent_env(extra: Mapping[str, str] | None = None) -> dict[str, str]:
    """The environment for an agent CLI: its own keys stay, the GitHub sign-in does not."""
    env = {k: v for k, v in os.environ.items() if k.upper() not in GITHUB_TOKENS}
    env["GH_CONFIG_DIR"] = _no_gh_folder()
    env.update(extra or {})
    return env


# --------------------------------------------------------------------------- fresh copy


@contextlib.contextmanager
def fresh_copy(git: Git, repo: Path, commit: str, folder: Path) -> Iterator[Path]:
    """A clean checkout of exactly ``commit``, removed afterwards."""
    _drop_copy(git, repo, folder)
    folder.parent.mkdir(parents=True, exist_ok=True)
    git.out(["worktree", "add", "-q", "--detach", str(folder), commit], repo)
    try:
        yield folder
    finally:
        _drop_copy(git, repo, folder)


def _drop_copy(git: Git, repo: Path, folder: Path) -> None:
    if not folder.exists():
        return
    git.run(["worktree", "remove", "-f", str(folder)], repo)
    if folder.exists():  # a program still holds a file open: leave it, but forget the worktree
        shutil.rmtree(folder, ignore_errors=True)
        git.run(["worktree", "prune"], repo)


# --------------------------------------------------------------------------- counting tests


def passed_tests(output: str) -> int | None:
    """How many tests the output says passed, or None when it does not say.

    Knows pytest, unittest, jest, vitest and ``node --test``. Used to notice a run that exits 0
    without having run the tests that ran before.
    """
    text = _ANSI.sub("", output)
    found: list[tuple[int, int]] = []
    for match in re.finditer(r"^=*\s*(?:\d+ \w+, )*(\d+) passed\b[^\n]* in [\d.:]+", text, re.M):
        found.append((match.start(), int(match.group(1))))
    for match in re.finditer(r"^\s*Tests:?\s+(?:[^\n]*?\s)?(\d+) passed\b", text, re.M):
        found.append((match.start(), int(match.group(1))))
    for match in re.finditer(r"^(?:#|\u2139) pass (\d+)\s*$", text, re.M):
        found.append((match.start(), int(match.group(1))))
    for match in re.finditer(r"^Ran (\d+) tests? in [^\n]*\n+(OK|FAILED)([^\n]*)", text, re.M):
        lost = sum(int(n) for n in re.findall(r"(?:failures|errors|skipped)=(\d+)", match.group(3)))
        found.append((match.start(), int(match.group(1)) - lost))
    return max(found)[1] if found else None
