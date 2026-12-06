from __future__ import annotations

from textkit import slugify


def test_slugify_lowercase_word() -> None:
    assert slugify("hello") == "hello"


def test_slugify_simple_phrase() -> None:
    assert slugify("Simple Title") == "simple-title"


def test_slugify_alphanumeric() -> None:
    assert slugify("Python 3") == "python-3"


def test_slugify_collapses_runs_and_strips_edges() -> None:
    assert slugify("  Hello,   World!  ") == "hello-world"
