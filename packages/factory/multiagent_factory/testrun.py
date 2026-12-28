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


#: Prints where Python finds each package that it is given.
_WHERE_ARE = """
import importlib.util, json, sys
found = {}
for name in sys.argv[1:]:
    try:
        spec = importlib.util.find_spec(name)
        found[name] = list(spec.submodule_search_locations)[0]
    except Exception:
        pass
print(json.dumps(found))
"""
_NOT_OURS = frozenset(
    ["node_modules", "vendor", "vendored", "third_party", "site-packages", "tests", "test"]
)


def nested_packages(copy: Path) -> dict[str, Path]:
    """Python packages in subfolders, such as ``packages/a/src/a``. Names used twice are left out."""
    found: dict[str, list[Path]] = {}
    for folder, below, files in os.walk(copy):
        here = Path(folder)
        if here != copy and "__init__.py" in files:
            below.clear()
            if here.parent not in (copy, copy / "src"):  # those are always on PYTHONPATH
                found.setdefault(here.name, []).append(here)
            continue
        below[:] = [b for b in below if b not in _NOT_OURS and not b.startswith((".", "venv"))]
    return {
        name: places[0]
        for name, places in found.items()
        if len(places) == 1 and name not in sys.stdlib_module_names
    }


def _python_behind(repo: Path) -> list[str] | None:
    """The Python that a script such as ``./test.sh`` or ``make test`` most likely starts."""
    found = _project_program(repo, "python") or shutil.which("python") or shutil.which("python3")
    return [found] if found else None


def _python_of(argv: Sequence[str]) -> list[str] | None:
    """The Python that a command is, or that it was installed for (``pytest`` beside it)."""
    program = Path(argv[0])
    if program.stem.lower() == "py":
        return [argv[0], *[a for a in argv[1:2] if re.match(r"-\d", a)]]
    if program.stem.lower().startswith("python"):
        return [argv[0]]
    if program.stem.lower() not in ("pytest", "py.test", "nose2", "ward", "coverage"):
        return None
    found = _existing(program.parent / "python") or _existing(program.parent.parent / "python")
    return [found] if found else None


def _in_the_copy(folder: Path, repo: Path, cwd: Path) -> Path | None:
    """The folder of the copy that stands for ``folder`` of the checkout or of an older run."""
    if folder.is_relative_to(cwd):
        return None
    top = next((p for p in (folder, *folder.parents) if (p / ".git").exists()), None)
    roots = [repo] if folder.is_relative_to(repo) else []
    if top is not None and top != repo and (roots or _belongs_to(top, repo)):
        roots.insert(0, top)
    inside = [cwd / folder.relative_to(root) for root in roots]
    return next((p for p in inside if p.is_dir()), None)


def _belongs_to(top: Path, repo: Path) -> bool:
    """Whether ``top`` is a git worktree of ``repo``."""
    try:
        text = (top / ".git").read_text(encoding="utf-8")
    except OSError:
        return False
    return Path(text.partition(":")[2].strip()).is_relative_to(repo / ".git")


def linked_packages(copy: Path, repo: Path) -> list[str]:
    """Packages that tests in ``copy`` would load from the checkout, through its ``node_modules``.

    Node looks in every parent folder. With workspaces it finds links there that lead to the
    original packages, so the tests would run on the old code and pass.
    """
    found: list[str] = []
    for parent in copy.absolute().parents:
        modules = parent / "node_modules"
        if not modules.is_dir():
            continue
        for entry in sorted(modules.iterdir()):
            for package in sorted(entry.iterdir()) if entry.name.startswith("@") else [entry]:
                name = package.relative_to(modules).as_posix()
                real = package.resolve()
                if (
                    real.is_relative_to(repo.resolve())
                    and "node_modules" not in real.relative_to(repo.resolve()).parts
                    and not (copy / "node_modules" / name).exists()
                    and real.is_dir()
                ):
                    found.append(name)
    return found


def use_the_copy(command: Command, *, repo: Path, cwd: Path, runner: ProcRunner) -> Command:
    """Point every folder of ``repo`` that Python imports from to the same folder in the copy.

    A project with its packages in subfolders is often installed with links to the original
    checkout. Without this, its tests would run on the old code and pass.
    """
    repo, cwd = repo.absolute(), cwd.absolute()
    if repo == cwd:
        return command
    ours = nested_packages(cwd)
    python = _python_of(command.argv) or (_python_behind(repo) if ours else None)
    if python is None:
        return command
    try:
        result = runner([*python, "-c", _IMPORT_FOLDERS], cwd=cwd, timeout=60, env=clean_env())
        folders = json.loads(result.stdout.strip().splitlines()[-1])
    except (ProcessStartError, ValueError, IndexError):
        return command
    moved: list[str] = []
    for folder in folders if isinstance(folders, list) else []:
        inside = _in_the_copy(Path(str(folder)), repo, cwd)
        if inside is not None and str(inside) not in moved:
            moved.append(str(inside))
    env = dict(command.env)
    env["PYTHONPATH"] = os.pathsep.join([*moved, env.get("PYTHONPATH", "")]).strip(os.pathsep)
    if ours:  # packages that were installed as ordinary files, not as links
        try:
            asked = [*python, "-c", _WHERE_ARE, *ours]
            result = runner(asked, cwd=cwd, timeout=60, env=clean_env(extra=env))
            places = json.loads(result.stdout.strip().splitlines()[-1])
        except (ProcessStartError, ValueError, IndexError):
            places = {}
        installed = [
            str(ours[name].parent)
            for name, place in (places.items() if isinstance(places, dict) else ())
            if name in ours and not Path(str(place)).is_relative_to(cwd)
        ]
        env["PYTHONPATH"] = os.pathsep.join([*dict.fromkeys(installed), env["PYTHONPATH"]])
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


#: Options of npm, pnpm and yarn that run a script in other folders.
_ELSEWHERE = frozenset(
    [
        "-w",
        "--workspace",
        "--workspaces",
        "-ws",
        "-r",
        "--recursive",
        "-F",
        "--filter",
        "-C",
        "--dir",
        "--cwd",
        "--prefix",
    ]
)


def _missing_script(argv: Sequence[str], cwd: Path) -> str | None:
    if any(a.split("=")[0] in _ELSEWHERE for a in argv[1:]):
        return None  # the script is in another package.json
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


def set_git_option(env: dict[str, str], key: str, value: str) -> None:
    """Set a git setting for every git command that runs in ``env``."""
    try:
        count = int(env.get("GIT_CONFIG_COUNT", "0"))
    except ValueError:
        count = 0
    env[f"GIT_CONFIG_KEY_{count}"] = key
    env[f"GIT_CONFIG_VALUE_{count}"] = value
    env["GIT_CONFIG_COUNT"] = str(count + 1)


def _no_git_sign_in(env: dict[str, str]) -> None:
    """Make git forget its saved logins: an empty helper clears the ones set elsewhere."""
    set_git_option(env, "credential.helper", "")
    env["GIT_TERMINAL_PROMPT"] = "0"


def _no_gh_sign_in(env: dict[str, str]) -> None:
    """Hide the sign-in of ``gh``. It also looks in the system's keyring, unless it has a token."""
    env["GH_CONFIG_DIR"] = _no_gh_folder()
    env["GH_TOKEN"] = env["GH_ENTERPRISE_TOKEN"] = "hidden-by-the-factory"


def _no_gh_folder() -> str:
    """A folder that does not exist, so ``gh`` finds no saved settings."""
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
    if not kept & {"GH_CONFIG_DIR", *GITHUB_TOKENS}:
        _no_gh_sign_in(env)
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
    _no_gh_sign_in(env)
    env.update(extra or {})
    return env


# --------------------------------------------------------------------------- fresh copy


@contextlib.contextmanager
def fresh_copy(git: Git, repo: Path, commit: str, folder: Path) -> Iterator[Path]:
    """A clean checkout of exactly ``commit``, removed afterwards."""
    drop_worktree(git, repo, folder)
    wanted, number = folder, 1
    while folder.exists():  # something still holds the last copy: use a new folder
        number += 1
        folder = wanted.with_name(f"{wanted.name}-{number}")
    folder.parent.mkdir(parents=True, exist_ok=True)
    git.out(["worktree", "add", "-f", "-f", "-q", "--detach", str(folder), commit], repo)
    try:
        yield folder
    finally:
        drop_worktree(git, repo, folder)


def drop_worktree(git: Git, repo: Path, folder: Path) -> None:
    """Remove a worktree, also one that git was making when it was stopped (git locks those)."""
    git.run(["worktree", "remove", "-f", "-f", str(folder)], repo)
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
    without having run the tests that ran before. A command that tests several packages prints
    several totals, which are added up.
    """
    text = _ANSI.sub("", output)
    found: list[int] = []
    for match in re.finditer(r"^=*\s*(?:\d+ \w+, )*(\d+) passed\b[^\n]* in [\d.:]+", text, re.M):
        found.append(int(match.group(1)))
    for match in re.finditer(r"^\s*Tests:?\s+(?:[^\n]*?\s)?(\d+) passed\b", text, re.M):
        found.append(int(match.group(1)))
    for match in re.finditer(r"^(?:#|\u2139) pass (\d+)\s*$", text, re.M):
        found.append(int(match.group(1)))
    for match in re.finditer(r"^Ran (\d+) tests? in [^\n]*\n+(OK|FAILED)([^\n]*)", text, re.M):
        lost = sum(int(n) for n in re.findall(r"(?:failures|errors|skipped)=(\d+)", match.group(3)))
        found.append(int(match.group(1)) - lost)
    return sum(found) if found else None


def skipped_tests(output: str) -> int:
    """How many tests the output says were skipped."""
    text = _ANSI.sub("", output)
    summary = r"^(?:=*\s*(?:\d+ \w+, )*\d+ \w+.* in [\d.:]+.*|\s*Tests:?\s.*|OK \(.*|FAILED \(.*)$"
    lines = "\n".join(m.group(0) for m in re.finditer(summary, text, re.M))
    counts = re.findall(r"(\d+) skipped|skipped=(\d+)", lines)
    counts += [(n, "") for n in re.findall(r"^(?:#|\u2139) skipped (\d+)\s*$", text, re.M)]
    return sum(int(a or b) for a, b in counts)
