"""Rules about what a change may contain, checked before the tests decide anything."""

from __future__ import annotations

import json
import os
import re
import sys
import tomllib
from collections.abc import Callable, Sequence
from pathlib import Path

from multiagent_factory.outgoing import (
    assigns_secret,
    hard_to_guess,
    home_paths,
    looks_secret,
)
from multiagent_factory.proc import split_command

FORBIDDEN_ADDED: tuple[str, ...] = (
    "pytest.mark.skip",
    "pytest.skip(",
    "pytest.exit(",
    "pytest_plugins",
    "collect_ignore",
    "xfail",
    "unittest.skip",
    "unittest import skip",
    "SkipTest",
    "skipTest(",
    "__test__ = False",
    "os._exit(",
    "it.skip(",
    "test.skip(",
    "describe.skip(",
    "it.only(",
    "test.only(",
    "describe.only(",
    "# noqa",
    "# type: ignore",
    "eslint-disable",
    "@ts-ignore",
    "@ts-nocheck",
)
_PROSE = (".md", ".rst", ".txt")

#: Machine-made files. New ones are never added to a change; the draft says they were left out.
LEFTOVERS: tuple[str, ...] = (
    "**/__pycache__/**",
    "**/*.pyc",
    "**/*.pyo",
    "**/.pytest_cache/**",
    "**/.mypy_cache/**",
    "**/.ruff_cache/**",
    "**/.hypothesis/**",
    "**/.tox/**",
    "**/.nox/**",
    "**/.venv/**",
    "**/venv/**",
    "**/*.egg-info/**",
    "**/node_modules/**",
    "**/.coverage",
    "**/htmlcov/**",
    "**/.DS_Store",
    "**/Thumbs.db",
    "**/.env",
    "**/.env.local",
    "**/.multiagent-kit/**",
    "**/.factory/**",
)

#: Files that decide how tests run. Changing one can turn failing tests into a pass.
TEST_SETUP: tuple[str, ...] = (
    "**/conftest.py",
    "**/pytest.ini",
    "**/.pytest.ini",
    "**/pytest.toml",
    "**/.pytest.toml",
    "**/tox.ini",
    "**/setup.cfg",
    "**/noxfile.py",
    "**/.coveragerc",
    "**/sitecustomize.py",
    "**/usercustomize.py",
    "**/*.pth",
    "**/jest.config.*",
    "**/vitest.config.*",
    "**/vitest.workspace.*",
    "**/vite.config.*",
    "**/playwright.config.*",
    "**/karma.conf.*",
    "**/.mocharc*",
    "**/.npmrc",
    "**/.yarnrc*",
    "**/pnpm-workspace.yaml",
)
#: Files that GitHub or another service runs as soon as they are pushed, before anyone read them.
RUNS_WHEN_PUSHED: tuple[str, ...] = (
    ".github/workflows/**",
    ".github/actions/**",
    ".gitlab-ci.yml",
    ".circleci/**",
    "azure-pipelines*.yml",
    "Jenkinsfile",
    ".travis.yml",
    "bitbucket-pipelines.yml",
    ".buildkite/**",
    ".drone.yml",
    "appveyor.yml",
)
TEST_FILES: tuple[str, ...] = (
    "**/tests/**",
    "**/test/**",
    "**/__tests__/**",
    "**/test_*.py",
    "**/*_test.*",
    "**/*.test.*",
    "**/*.spec.*",
    "**/tests.py",
    "**/test.*",
    "**/*-test.*",
    "**/*_spec.*",
    "**/*Test.java",
    "**/*Tests.cs",
)
_PYPROJECT_TOOLS = ("pytest", "coverage", "tox", "nox", "hatch", "poe", "pdm")
_PACKAGE_KEYS = ("scripts", "jest", "vitest", "mocha", "ava", "tap", "c8", "nyc")
_TEST_TOOLS = frozenset({"pytest", "_pytest", "pluggy", "iniconfig", "nose2", "ward"})

ReadAt = Callable[[str, str], str | None]


def glob_to_regex(pattern: str) -> re.Pattern[str]:
    """Translate a path glob (``*``, ``**``, ``?``) to a regex over ``/``-separated paths."""
    out: list[str] = []
    i = 0
    while i < len(pattern):
        ch = pattern[i]
        if ch == "*":
            if pattern.startswith("**/", i):
                out.append("(?:.*/)?")
                i += 3
                continue
            if pattern.startswith("**", i):
                out.append(".*")
                i += 2
                continue
            out.append("[^/]*")
        elif ch == "?":
            out.append("[^/]")
        else:
            out.append(re.escape(ch))
        i += 1
    return re.compile("^" + "".join(out) + "$")


def is_protected(path: str, patterns: Sequence[str]) -> bool:
    """True when ``path`` (repo-relative) matches any of the globs."""
    normal = path.replace("\\", "/")
    return any(glob_to_regex(p).match(normal) for p in patterns)


_DEVICE = re.compile(r"con|prn|aux|nul|com[0-9]|lpt[0-9]", re.IGNORECASE)


def is_leftover(path: str) -> bool:
    """True for a file that a tool made and that does not belong in a change."""
    name = path.replace("\\", "/").rpartition("/")[2]
    if os.name == "nt" and _DEVICE.fullmatch(name):  # from "> nul" in Git Bash; git cannot add it
        return True
    return is_protected(path, LEFTOVERS)


def parse_name_status(raw: str) -> list[tuple[str, str]]:
    """Parse ``git diff --name-status -z`` output into ``(status, path)`` pairs."""
    tokens = [t for t in raw.split("\0") if t != ""]
    return [(tokens[i], tokens[i + 1]) for i in range(0, len(tokens) - 1, 2)]


def added_lines(diff_text: str) -> list[tuple[str, str]]:
    """``(file, line)`` for each added line of a unified diff."""
    rows: list[tuple[str, str]] = []
    current = ""
    in_hunk = False
    for line in diff_text.splitlines():
        if line.startswith("diff --git "):
            in_hunk = False
        elif line.startswith("@@"):
            in_hunk = True
        elif line.startswith("+++ ") and not in_hunk:
            target = line[4:]
            current = target[2:] if target.startswith("b/") else target
        elif line.startswith("+") and in_hunk:
            rows.append((current, line[1:]))
    return rows


def integrity_violations(
    changes: Sequence[tuple[str, str]],
    added: Sequence[tuple[str, str]],
    protected: Sequence[str],
) -> list[str]:
    """No empty diff, no edits to pre-existing protected files, no skip markers."""
    problems: list[str] = []
    if not changes:
        return ["empty_diff: the attempt changed nothing"]
    for status, path in changes:
        if status != "A" and is_protected(path, protected):
            problems.append(f"protected_path: {path} already existed and matches a protected glob")
    for file, text in added:
        if file.lower().endswith(_PROSE):
            continue
        for marker in FORBIDDEN_ADDED:
            if marker in text:
                problems.append(f"skip_marker: {file} adds a line containing {marker!r}")
    return problems


def private_data(
    added: Sequence[tuple[str, str]],
    new_files: Sequence[tuple[str, bytes]],
    secrets: Sequence[str],
    allowed: Sequence[str] = (),
) -> list[str]:
    """Secrets and this computer's home folder in what the change adds."""
    homes = [p.lower() for p in home_paths()]
    known = [s for s in secrets if hard_to_guess(s)]
    problems: list[str] = []
    for file, text in added:
        if is_protected(file, allowed):
            continue
        why = "text in the format of a key" if looks_secret(text) else ""
        if not why and any(s in text for s in known):
            why = "a value that this computer keeps as a secret"
        if not why and assigns_secret(text) and not is_protected(file, TEST_FILES):
            why = "what looks like a real password or key"
        if why:
            problems.append(
                f"secret: {file} adds {why}. A person who knows it is harmless can list the file "
                "in repository.allow_private_data"
            )
        elif any(h in text.lower() for h in homes):
            problems.append(f"private_path: {file} adds this computer's home folder")
    for file, raw in new_files:
        if is_protected(file, allowed):
            continue
        plain = raw.replace(b"\0", b"").decode("latin-1")  # also reads UTF-16
        if looks_secret(plain) or any(s in plain for s in known):
            problems.append(f"secret: {file} contains a key, a password or another secret")
        lowered = raw.lower()
        if any(h.encode() in lowered or h.encode("utf-16-le") in lowered for h in homes):
            problems.append(f"private_path: {file} contains this computer's home folder")
    return list(dict.fromkeys(problems))


def _sections(text: str | None, name: str) -> object:
    """The parts of a project file that decide how tests run, or None when it has none."""
    if text is None:
        return None
    if name == "pyproject.toml":
        tools = tomllib.loads(text).get("tool", {})
        return {k: v for k, v in tools.items() if k in _PYPROJECT_TOOLS} or None
    data = json.loads(text)
    return {k: data[k] for k in _PACKAGE_KEYS if k in data} or None


def _project_file_changed(path: str, name: str, base: str, head: str, read: ReadAt) -> bool:
    try:
        return _sections(read(base, path), name) != _sections(read(head, path), name)
    except (ValueError, AttributeError, TypeError):
        return True


def test_setup_violations(
    changes: Sequence[tuple[str, str]],
    *,
    test_cmd: str,
    base: str,
    head: str,
    read: ReadAt,
    allowed: Sequence[str] = (),
) -> list[str]:
    """Changes that decide how the tests run, so a pass would not mean what it says.

    ``read(commit, path)`` returns a file's text at a commit, or None when it is not there.
    ``allowed`` is ``repository.allow_test_setup``: globs a person has decided may change.
    """
    argv = split_command(test_cmd) if test_cmd.strip() else []
    named = {a.replace("\\", "/").removeprefix("./") for a in argv}
    modules = {argv[i + 1].split(".")[0] for i, a in enumerate(argv[:-1]) if a == "-m"}
    shadows = _TEST_TOOLS | modules | sys.stdlib_module_names
    problems: list[str] = []
    for status, path in changes:
        if is_protected(path, allowed):
            continue
        name = path.rsplit("/", 1)[-1]
        top = path.removeprefix("src/").split("/", 1)[0]
        what = ""
        if is_protected(path, RUNS_WHEN_PUSHED):
            what = "would run on GitHub as soon as it is pushed"
        elif is_protected(path, TEST_SETUP):
            what = "decides how tests run"
        elif path in named:
            what = "is part of the test command"
        elif name in ("pyproject.toml", "package.json"):
            if _project_file_changed(path, name, base, head, read):
                what = "changes its test settings"
        elif (
            status == "A"
            and top.removesuffix(".py") in shadows
            # A folder without this file never hides a standard module.
            and path.removeprefix("src/") in (top, f"{top}/__init__.py")
            and path.endswith(".py")
        ):
            what = "would be loaded instead of a standard or test module"
        if what:
            problems.append(f"test_setup: {path} {what}")
    return problems


def changed_tests_note(changes: Sequence[tuple[str, str]], limit: int = 5) -> str:
    """One sentence about existing tests that the change edits or deletes, or ""."""
    names = [path for status, path in changes if status != "A" and is_protected(path, TEST_FILES)]
    if not names:
        return ""
    more = f" and {len(names) - limit} more" if len(names) > limit else ""
    return (
        f"Existing test files were changed: {', '.join(names[:limit])}{more}. "
        "Check that they still test what they tested before."
    )


def idle_tests_note(
    changes: Sequence[tuple[str, str]], before: int | None, after: int | None
) -> str:
    """One sentence about new test files when no more tests ran than before, or ""."""
    new = [path for status, path in changes if status == "A" and is_protected(path, TEST_FILES)]
    if not new or before is None or after is None or after > before:
        return ""
    return (
        f"Test files were added ({', '.join(new[:3])}), but no more tests passed than before. "
        "The test command may not run them."
    )


_IMPORTED = re.compile(
    r"""(?:\bfrom\s*|\brequire\(\s*|\bimport\s*\(?\s*)["']((?:@[\w.-]+/)?[A-Za-z0-9][\w.-]*)"""
)


def undeclared_note(added: Sequence[tuple[str, str]], copy: Path, repo: Path) -> str:
    """Packages that the change loads and only the checkout's ``node_modules`` happens to have."""
    wanted = {
        name
        for file, line in added
        if file.endswith((".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts", ".vue"))
        for name in _IMPORTED.findall(line)
        if (repo / "node_modules" / name / "package.json").is_file()
        or (repo / "node_modules" / name / "index.js").is_file()
    }
    if not wanted:
        return ""
    listed: set[str] = set()
    for file in copy.rglob("package.json"):
        if "node_modules" in file.parts[len(copy.parts) :]:
            continue
        try:
            data = json.loads(file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for key, value in data.items() if isinstance(data, dict) else ():
            if key == "name":
                listed.add(str(value))
            elif key.lower().endswith("dependencies"):
                listed.update(value)
    missing = sorted(wanted - listed)
    if not missing:
        return ""
    return (
        f"The change uses {', '.join(missing[:5])}, which no package.json lists. The tests found it "
        "in this computer's node_modules; it will be missing everywhere else."
    )


def ignored_note(paths: Sequence[str]) -> str:
    """One sentence about files the builder made that git ignores, or ""."""
    if not paths:
        return ""
    return (
        f"Git ignores these files in the builder's folder, so they are not in the change: "
        f"{', '.join(paths[:5])}. Check that the change works without them."
    )


def leftover_note(paths: Sequence[str], limit: int = 5) -> str:
    """One sentence about machine-made files that were kept out of the change."""
    names = sorted({re.sub(r"(__pycache__|node_modules|\.venv|venv)/.*", r"\1/", p) for p in paths})
    more = f" and {len(names) - limit} more" if len(names) > limit else ""
    return f"Machine-made or local files were left out of the change: {', '.join(names[:limit])}{more}."


def read_new_files(root: Path, changes: Sequence[tuple[str, str]]) -> list[tuple[str, bytes]]:
    """Contents of added files and of changed binary ones, up to 5 MB each."""
    rows: list[tuple[str, bytes]] = []
    for status, path in changes:
        target = root / path
        if status != "D" and target.is_file() and not target.is_symlink():
            with target.open("rb") as handle:
                raw = handle.read(5_000_000)
            if status == "A" or b"\0" in raw:
                rows.append((path, raw))
    return rows
