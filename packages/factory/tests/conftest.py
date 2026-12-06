from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from tests.helpers import git, init_repo


@pytest.fixture(scope="session")
def seed_repo(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """One initialised repo per session; tests copy it instead of re-running git init."""
    path = tmp_path_factory.mktemp("seed") / "repo"
    init_repo(path)
    return path


@pytest.fixture(scope="session")
def seed_origin(tmp_path_factory: pytest.TempPathFactory, seed_repo: Path) -> Path:
    """A bare repository holding the seed's main branch, copied per test instead of re-created."""
    path = tmp_path_factory.mktemp("seed-origin") / "origin.git"
    git(path.parent, "init", "--bare", "-q", str(path))
    git(seed_repo, "push", "-q", str(path), "main")
    return path


@pytest.fixture
def fresh_repo(seed_repo: Path, tmp_path: Path) -> Path:
    """A private, mutable copy of the seed repo (clean tree, branch main)."""
    target = tmp_path / "repo"
    shutil.copytree(seed_repo, target)
    return target


@pytest.fixture
def repo(seed_repo: Path) -> Path:
    """The repo a test works in: the shared, read-only seed. Mutating tests use ``fresh_repo``."""
    return seed_repo


@pytest.fixture
def factory_dir(tmp_path: Path) -> Path:
    """Folder for factory.toml (kept outside the repo so the repo tree stays clean)."""
    return tmp_path / "factory"
