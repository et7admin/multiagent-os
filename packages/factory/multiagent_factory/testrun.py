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
import time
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
    repo, cwd = repo.absolute(), cwd.absolute()
    argv = split_command(command) if command.strip() else []
    if not argv:
        raise CommandNotFound("the command is empty")
    name = argv[0]
    if "/" in name or "\\" in name:
        found = _existing(cwd / name) or _existing(repo / name)
        if found is None:
            raise CommandNotFound(f"'{name}' does not exist in {repo}")
        project = any(part in (".venv", "venv") for part in Path(name).parts)
        return Command([found, *argv[1:]], _python_path(cwd), project)
    launcher_version = name == "py" and len(argv) > 1 and bool(re.match(r"-\d", argv[1]))
    found = None if launcher_version else _project_program(repo, name)
    if found is not None:
        return Command([found, *argv[1:]], _python_path(cwd), True)
    found = which(name)
    if found is None:
        raise CommandNotFound(f"'{name}' is not on PATH")
    return Command([found, *argv[1:]], _python_path(cwd))


def _python_path(cwd: Path) -> dict[str, str]:
    """Make the copy win over an editable install, which points at the original checkout.

    Always set: the environment with that install may be anywhere (conda, a shared one). The path
    must be absolute, because the tests start in another folder.
    """
    sources = [str(p) for p in (cwd / "src", cwd) if p == cwd or p.is_dir()]
    earlier = os.environ.get("PYTHONPATH")
    return {"PYTHONPATH": os.pathsep.join([*sources, *([earlier] if earlier else [])])}


#: Prints every folder that Python imports from, also the ones an editable install hides in a hook.
_IMPORT_FOLDERS = """
import json, os, sys
found = [p for p in sys.path if p]
for name, module in list(sys.modules.items()):
    if name.startswith("__editable__"):
        found += [os.path.dirname(p) for p in getattr(module, "MAPPING", {}).values()]
print(json.dumps(found))
"""


def _python_of(program: Path) -> str | None:
    """The Python that ``program`` is, or that it was installed for (``pytest`` beside it)."""
    if program.stem.lower().startswith("python"):
        return str(program)
    if program.stem.lower() not in ("pytest", "py.test", "nose2", "ward", "coverage"):
        return None
    return _existing(program.parent / "python") or _existing(program.parent.parent / "python")


def use_the_copy(command: Command, *, repo: Path, cwd: Path, runner: ProcRunner) -> Command:
    """Point every folder of ``repo`` that Python imports from to the same folder in the copy.

    A project with its packages in subfolders is often installed with links to the original
    checkout. Without this, its tests would run on the old code and pass.
    """
    python = _python_of(Path(command.argv[0]))
    repo, cwd = repo.absolute(), cwd.absolute()
    if python is None or repo == cwd:
        return command
    try:
        result = runner([python, "-c", _IMPORT_FOLDERS], cwd=cwd, timeout=60, env=clean_env())
        folders = json.loads(result.stdout.strip().splitlines()[-1])
    except (ProcessStartError, ValueError, IndexError):
        return command
    moved: list[str] = []
    for folder in folders if isinstance(folders, list) else []:
        path = Path(str(folder))
        if path.is_relative_to(cwd) or not path.is_relative_to(repo):
            continue
        inside = cwd / path.relative_to(repo)
        if inside.is_dir() and str(inside) not in moved:
            moved.append(str(inside))
    env = dict(command.env)
    env["PYTHONPATH"] = os.pathsep.join([*moved, env.get("PYTHONPATH", "")]).strip(os.pathsep)
    return Command(command.argv, env, command.from_project)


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


def _no_git_sign_in(env: dict[str, str]) -> None:
    """Make git forget its saved logins: an empty helper clears the ones set elsewhere."""
    try:
        count = int(env.get("GIT_CONFIG_COUNT", "0"))
    except ValueError:
        count = 0
    env[f"GIT_CONFIG_KEY_{count}"] = "credential.helper"
    env[f"GIT_CONFIG_VALUE_{count}"] = ""
    env["GIT_CONFIG_COUNT"] = str(count + 1)
    env["GIT_TERMINAL_PROMPT"] = "0"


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
    _no_git_sign_in(env)
    if "GH_CONFIG_DIR" not in kept:
        env["GH_CONFIG_DIR"] = _no_gh_folder()
    env.update(extra or {})
    return env


def agent_env(extra: Mapping[str, str] | None = None) -> dict[str, str]:
    """The environment for an agent CLI: its own keys stay, the GitHub sign-in does not."""
    env = {
        k: v
        for k, v in os.environ.items()
        if k.upper() not in GITHUB_TOKENS and "ASKPASS" not in k.upper()
    }
    _no_git_sign_in(env)
    env["GH_CONFIG_DIR"] = _no_gh_folder()
    env.update(extra or {})
    return env


# --------------------------------------------------------------------------- fresh copy


@contextlib.contextmanager
def fresh_copy(git: Git, repo: Path, commit: str, folder: Path) -> Iterator[Path]:
    """A clean checkout of exactly ``commit``, removed afterwards."""
    _drop_copy(git, repo, folder)
    wanted, number = folder, 1
    while folder.exists():  # something still holds the last copy: use a new folder
        number += 1
        folder = wanted.with_name(f"{wanted.name}-{number}")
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
        for _ in range(10):  # Windows lets go of a killed program's files a moment later
            shutil.rmtree(folder, ignore_errors=True)
            if not folder.exists():
                break
            time.sleep(0.2)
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
