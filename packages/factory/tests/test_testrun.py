"""Finding the test command, its environment, and reading how many tests passed."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from multiagent_factory.proc import run_process
from multiagent_factory.testrun import (
    CommandNotFound,
    agent_env,
    clean_env,
    passed_tests,
    problem_with,
    resolve,
)

SCRIPTS = "Scripts" if sys.platform == "win32" else "bin"
EXE = ".exe" if sys.platform == "win32" else ""


def program(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("", encoding="utf-8")
    return path


def test_a_plain_name_comes_from_path_with_its_full_name(tmp_path: Path) -> None:
    ready = resolve(
        "npm test", which=lambda n: f"C:/node/{n}.cmd", repo=tmp_path, cwd=tmp_path / "copy"
    )
    assert ready.argv == ["C:/node/npm.cmd", "test"]
    with pytest.raises(CommandNotFound, match="not on PATH"):
        resolve("npm test", which=lambda n: None, repo=tmp_path, cwd=tmp_path)
    with pytest.raises(CommandNotFound):
        resolve("  ", which=lambda n: "x", repo=tmp_path, cwd=tmp_path)


def test_the_projects_own_python_wins_and_tests_the_copy(tmp_path: Path) -> None:
    python = program(tmp_path / ".venv" / SCRIPTS / f"python{EXE}")
    copy = tmp_path / "copy"
    (copy / "src").mkdir(parents=True)

    def find(command: str) -> str:
        return resolve(command, which=lambda n: f"/usr/bin/{n}", repo=tmp_path, cwd=copy).argv[0]

    assert find("python -m pytest") == "/usr/bin/python"  # no pyvenv.cfg: not an environment
    program(tmp_path / ".venv" / "pyvenv.cfg")
    for command in ("python -m pytest", "python3 -m pytest", "py -m pytest"):
        assert find(command) == str(python)
    assert find("py -3.12 -m pytest") == "/usr/bin/py"  # an exact version was asked for
    assert find(f".venv/{SCRIPTS}/python -m pytest") == str(python)
    ready = resolve("python -m pytest", which=lambda n: None, repo=tmp_path, cwd=copy)
    assert ready.env["PYTHONPATH"].startswith(str(copy / "src"))


def test_a_script_belongs_to_the_change_and_never_to_the_callers_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    here, repo, copy = tmp_path / "here", tmp_path / "repo", tmp_path / "copy"
    program(here / "run.sh")
    repo.mkdir()
    monkeypatch.chdir(here)
    with pytest.raises(CommandNotFound, match="does not exist"):
        resolve("./run.sh", which=lambda n: None, repo=repo, cwd=copy)
    program(repo / "run.sh")
    in_repo = resolve("./run.sh", which=lambda n: None, repo=repo, cwd=copy).argv[0]
    assert Path(in_repo) == repo / "run.sh"
    program(copy / "run.sh")
    in_copy = resolve("./run.sh", which=lambda n: None, repo=repo, cwd=copy).argv[0]
    assert Path(in_copy) == copy / "run.sh"


def test_a_missing_module_or_script_is_found_before_a_run(tmp_path: Path) -> None:
    def problem(command: str) -> str | None:
        ready = resolve(command, which=lambda n: n, repo=tmp_path, cwd=tmp_path)
        return problem_with(ready, cwd=tmp_path, runner=run_process)

    python = f'"{sys._base_executable}" -S'.replace(chr(92), "/")
    assert "cannot import 'no_such_module_xyz'" in str(
        problem(f"{python} -m no_such_module_xyz -q")
    )
    assert problem(f"{python} -m unittest") is None
    assert "no readable package.json" in str(problem("npm test"))
    (tmp_path / "package.json").write_text('{"scripts": {"test": "x"}}', encoding="utf-8")
    assert problem("npm test") is None and problem("npm run test") is None
    assert "no 'check' script" in str(problem("npm run check"))


def test_code_under_test_gets_no_tokens(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GH_TOKEN", "a")
    monkeypatch.setenv("MY_API_KEY", "b")
    monkeypatch.setenv("DATABASE_URL", "postgres://user:hunter22@db/x")
    monkeypatch.setenv("HARMLESS", "ghp_" + "x" * 30)
    monkeypatch.setenv("APP_MODE", "test")
    env = clean_env()
    assert not {"MY_API_KEY", "DATABASE_URL", "HARMLESS"} & set(env)
    assert env["GH_TOKEN"] == "hidden-by-the-factory"  # stops gh from asking the keyring
    assert (
        env["APP_MODE"] == "test"
        and env["GIT_TERMINAL_PROMPT"] == "0"
        and "PATH" in {k.upper() for k in env}
    )
    assert not Path(env["GH_CONFIG_DIR"]).exists()
    assert clean_env(keep=["DATABASE_URL"])["DATABASE_URL"].startswith("postgres")
    agent = agent_env()
    assert agent["GH_TOKEN"] != "a" and agent["MY_API_KEY"] == "b"


@pytest.mark.parametrize(
    ("output", "count"),
    [
        ("....\n4 passed in 0.02s\n", 4),
        ("=== 1 failed, 12 passed, 3 skipped in 1.20s ===\n", 12),
        ("collected 3 items\n\n3 tests collected in 0.01s\n", None),
        ("no tests ran in 0.01s\n", None),
        ("....\n----\nRan 4 tests in 0.001s\n\nOK\n", 4),
        ("Ran 5 tests in 0.1s\n\nFAILED (failures=1, errors=1)\n", 3),
        ("Test Suites: 1 passed, 1 total\nTests:       1 failed, 7 passed, 8 total\n", 7),
        (" Test Files  2 passed (2)\n      Tests  9 passed (9)\n", 9),
        ("# tests 6\n# pass 5\n# fail 1\n", 5),
        ("\x1b[32m2 passed\x1b[0m in 0.1s\n", 2),
        ("all good\n", None),
    ],
)
def test_reading_how_many_tests_passed(output: str, count: int | None) -> None:
    assert passed_tests(output) == count
