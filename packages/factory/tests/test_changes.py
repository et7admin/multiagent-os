"""Rules about what a change may contain."""

from __future__ import annotations

from pathlib import Path

import pytest

from multiagent_factory.changes import (
    integrity_violations,
    is_leftover,
    leftover_note,
    private_data,
)
from multiagent_factory.changes import test_setup_violations as setup_violations


def rules(
    *changes: tuple[str, str],
    files: dict[tuple[str, str], str] | None = None,
    allowed: tuple[str, ...] = (),
) -> list[str]:
    return setup_violations(
        list(changes),
        test_cmd="python -m pytest -q tools/check.py",
        base="base",
        head="head",
        read=lambda commit, path: (files or {}).get((commit, path)),
        allowed=allowed,
    )


@pytest.mark.parametrize(
    "path",
    [
        "conftest.py",
        "tests/deep/conftest.py",
        "pytest.ini",
        "tox.ini",
        "web/jest.config.js",
        "vitest.config.ts",
        "sitecustomize.py",
        "pytest.py",
        "src/pytest.py",
        "json.py",
        "random/__init__.py",
        "tools/check.py",
    ],
)
def test_a_change_may_not_decide_how_the_tests_run(path: str) -> None:
    assert rules(("A", path)) and rules(("A", path))[0].startswith("test_setup: " + path)
    assert rules(("A", path), allowed=(path,)) == []


def test_ordinary_files_are_fine() -> None:
    changes = [("A", "app/json.py"), ("M", "app/main.py"), ("A", "tests/test_x.py"), ("A", "a.md")]
    assert rules(*changes) == []


def test_only_the_test_settings_of_a_project_file_are_guarded() -> None:
    def project(base: str, head: str, path: str) -> list[str]:
        return rules(("M", path), files={("base", path): base, ("head", path): head})

    old = '[project]\nname = "a"\n[tool.pytest.ini_options]\naddopts = "-q"\n'
    assert project(old, old.replace('"a"', '"b"'), "pyproject.toml") == []
    assert project(old, old.replace("-q", "--collect-only"), "pyproject.toml")
    assert project(old, "not toml [", "pyproject.toml")
    package = '{"scripts": {"test": "jest"}, "dependencies": {}}'
    assert project(package, package.replace("{}", '{"a": "1"}'), "package.json") == []
    assert project(package, package.replace("jest", "true"), "package.json")


def test_new_ways_to_skip_are_caught() -> None:
    added = [("t.js", "it.only('x')"), ("t.py", "os._exit(0)"), ("notes.md", "say xfail")]
    found = integrity_violations([("A", "t.js")], added, [])
    assert len(found) == 2


def test_leftovers_are_recognised_and_named_once() -> None:
    made = ["a/__pycache__/x.cpython-314.pyc", "__pycache__/y.pyc", "web/node_modules/z/i.js"]
    assert all(is_leftover(p) for p in [*made, ".coverage", "x.egg-info/PKG-INFO", ".env"])
    assert not any(is_leftover(p) for p in ["app.py", "docs/env.md", ".env.example"])
    note = leftover_note([*made, made[0]])
    assert note.count("__pycache__") == 2 and "node_modules/" in note and "x.cpython" not in note


def test_secrets_and_the_home_folder_never_enter_a_change(monkeypatch: pytest.MonkeyPatch) -> None:
    # A named home: build machines have one that names nobody, which is left alone.
    monkeypatch.setattr(Path, "home", lambda: Path("/home/some-person"))
    home = str(Path.home())
    added = [
        ("a.py", "KEY = '" + "AKIA" + "ABCDEFGHIJKLMNOP'"),
        ("b.py", "value = 'local-secret-value-1'"),
        ("c.py", f"path = r'{home}'"),
        ("d.py", "fine = 'postgres://localhost'  # see task-list-item-for-everyone-to-read-2"),
    ]
    found = private_data(added, [("e.bin", home.encode())], ["local-secret-value-1", "postgres"])
    kinds = [row.split(":")[0] for row in found]
    assert kinds == ["secret", "secret", "private_path", "private_path"]
    assert "local-secret-value" not in " ".join(found) and home not in " ".join(found)
