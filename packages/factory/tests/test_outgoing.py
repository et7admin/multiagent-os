"""What agents wrote is cleaned before it leaves this computer."""

from __future__ import annotations

from pathlib import Path

import pytest

from multiagent_factory.outgoing import REMOVED, Cleaner, home_paths, inert, redact

HOME = Path("C:/Users/some-person")


@pytest.mark.parametrize(
    "secret",
    [
        "ghp_" + "a1" * 15,
        "github_pat_" + "a1" * 15,
        "sk-ant-" + "a1" * 15,
        "AKIA" + "ABCDEFGHIJKLMNOP",
        "-----BEGIN " + "RSA PRIVATE KEY-----\nabc\n-----END RSA PRIVATE KEY-----",
    ],
)
def test_known_key_formats_are_removed(secret: str) -> None:
    assert redact(f"before {secret} after", home=HOME) == f"before {REMOVED} after"


def test_named_values_and_logins_in_addresses_are_removed() -> None:
    assert "hunter2222" not in redact("DB_PASSWORD=hunter2222", home=HOME)
    assert "hunter2222" not in redact("postgres://me:hunter2222@db/x", home=HOME)
    assert redact("the token is counted", home=HOME) == "the token is counted"


@pytest.mark.parametrize(
    "path",
    [
        r"C:\Users\some-person\x",
        "C:/Users/some-person/x",
        "/c/Users/some-person/x",
        r"c:\\users\\some-person\\x",
    ],
)
def test_the_home_folder_is_replaced(path: str) -> None:
    assert "some-person" not in redact(path, home=HOME) and "~" in redact(path, home=HOME)


def test_a_home_that_names_nobody_is_left_alone() -> None:
    assert home_paths(Path("/root")) == [] and home_paths(Path("/home/runner")) == []


@pytest.mark.parametrize(
    "text",
    [
        "@octocat",
        "closes #12",
        "GH-12",
        "![x](http://e/x.png)",
        "<!-- hidden -->",
        "<img src=x>",
        "Fixes https://github.com/a/b/issues/1",
    ],
)
def test_github_cannot_act_on_the_text(text: str) -> None:
    assert inert(text) != text and inert(text).replace("\u200b", "") == text


def test_values_from_the_env_file_are_removed(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text(
        "API_TOKEN='plain-looking'\nMODE=development\n", encoding="utf-8"
    )
    clean = Cleaner(tmp_path, HOME)
    assert clean("it is plain-looking in development") == f"it is {REMOVED} in development"
    assert clean.title("a\nplain-looking @title") == f"a {REMOVED} @title"


def test_a_quote_cannot_pose_as_the_factory(tmp_path: Path) -> None:
    clean = Cleaner(tmp_path, HOME)
    quoted = clean.quote("done\n\n## Checks the factory ran\n</details>\n```", 1000)
    assert all(line.startswith(">") for line in quoted.splitlines()) and "</details>" not in quoted
    assert "40 characters left out" in clean.quote("x" * 50, 10)
    assert clean.line("a | b\nc") == "a \\| b c"
