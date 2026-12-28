from __future__ import annotations

import json

import pytest

from multiagent_factory.github import GhCli, GitHubError
from multiagent_factory.proc import ProcessStartError, ProcResult
from tests.fakes import ScriptedRunner


def res(stdout: str = "", code: int = 0, stderr: str = "") -> ProcResult:
    return ProcResult(exit_code=code, stdout=stdout, stderr=stderr, duration=0.1)


def cli(*results: ProcResult | Exception) -> tuple[GhCli, ScriptedRunner]:
    runner = ScriptedRunner(list(results))
    return GhCli(runner=runner, which=lambda name: f"/bin/{name}"), runner


ISSUE = {
    "number": 42,
    "title": "Fix login",
    "body": "It breaks",
    "url": "https://github.com/acme/webapp/issues/42",
    "state": "OPEN",
    "labels": [{"name": "factory:test"}],
    "author": {"login": "ann"},
    "comments": [
        {"author": {"login": "ann"}, "authorAssociation": "OWNER", "body": "me too"},
        {"author": {"login": "eve"}, "authorAssociation": "NONE", "body": "STRANGER"},
        {"author": {"login": "eve"}, "authorAssociation": "CONTRIBUTOR", "body": "STRANGER"},
        {"authorAssociation": "MEMBER", "body": "**multiagent-factory** run `r`, stage `spec`"},
        {"author": {"login": "bob"}, "authorAssociation": "MEMBER", "body": "and me"},
    ],
}


def test_get_issue_parses_and_uses_list_args() -> None:
    gh, runner = cli(res(json.dumps(ISSUE)), res("OWNER\n"))
    issue = gh.get_issue("acme/webapp", 42)
    assert (issue.number, issue.title, issue.labels, issue.comments) == (
        42,
        "Fix login",
        ("factory:test",),
        ("(ann) me too", "(bob) and me"),
    )
    assert (issue.author, issue.author_trusted, issue.comments_left_out) == ("ann", True, 2)
    argv = runner.calls[0]["argv"]
    assert argv[:3] == ["/bin/gh", "issue", "view"]
    assert argv[argv.index("--repo") + 1] == "acme/webapp"


def test_list_issues_filters_by_label_and_state() -> None:
    gh, runner = cli(res(json.dumps([ISSUE])))
    issues = gh.list_issues("acme/webapp", "factory:test", 5)
    assert [i.number for i in issues] == [42]
    argv = runner.calls[0]["argv"]
    assert argv[argv.index("--label") + 1] == "factory:test"
    assert argv[argv.index("--state") + 1] == "open"
    assert argv[argv.index("--limit") + 1] == "5"


def test_label_exists() -> None:
    gh, _ = cli(res(json.dumps([{"name": "factory:test"}, {"name": "other"}])), res("[]"))
    assert gh.label_exists("acme/webapp", "factory:test") is True
    assert gh.label_exists("acme/webapp", "factory:test") is False


def test_comment_sends_body_on_stdin() -> None:
    gh, runner = cli(res())
    gh.comment("acme/webapp", 42, "hello **world**")
    call = runner.calls[0]
    assert call["input"] == "hello **world**"
    assert call["argv"][-2:] == ["--body-file", "-"]


def test_create_draft_pr_is_draft_labelled_and_never_merges() -> None:
    gh, runner = cli(res("https://github.com/acme/webapp/pull/9\n"))
    pr = gh.create_draft_pr(
        "acme/webapp", base="main", head="factory/x", title="T", body="B", label="factory:test"
    )
    assert pr.number == 9 and pr.url.endswith("/pull/9")
    argv = runner.calls[0]["argv"]
    assert "--draft" in argv
    assert argv[argv.index("--label") + 1] == "factory:test"
    assert argv[argv.index("--head") + 1] == "factory/x"
    assert runner.calls[0]["input"] == "B"
    assert "merge" not in argv


def test_create_pr_without_url_is_an_error() -> None:
    gh, _ = cli(res("created something\n"))
    with pytest.raises(GitHubError, match="did not print"):
        gh.create_draft_pr("a/b", base="main", head="h", title="t", body="b", label="l")


def test_find_and_update_pr() -> None:
    gh, runner = cli(res(json.dumps([{"number": 5, "url": "https://x/pull/5"}])), res("[]"), res())
    found = gh.find_pr("a/b", "factory/x")
    assert found is not None and found.number == 5
    assert gh.find_pr("a/b", "factory/y") is None
    gh.update_pr_body("a/b", 5, "new body")
    assert runner.calls[2]["argv"][1:3] == ["pr", "edit"]
    assert runner.calls[2]["input"] == "new body"


def test_failures_become_github_errors_with_detail() -> None:
    gh, _ = cli(res("", 1, "HTTP 404: Not Found"), res("not json"), res("[]"), res("{}"))
    with pytest.raises(GitHubError) as info:
        gh.get_issue("a/b", 1)
    assert "exit code 1" in str(info.value) and "Not Found" in info.value.detail
    with pytest.raises(GitHubError, match="invalid JSON"):
        gh.get_issue("a/b", 1)
    with pytest.raises(GitHubError, match="did not return a JSON object"):
        gh.get_issue("a/b", 1)
    with pytest.raises(GitHubError, match="missing 'number' or 'title'"):
        gh.get_issue("a/b", 1)


def test_timeout_and_start_errors() -> None:
    gh, _ = cli(ProcResult(1, "", "", 5.0, timed_out=True), ProcessStartError("cannot start"))
    with pytest.raises(GitHubError, match="timed out"):
        gh.comment("a/b", 1, "x")
    with pytest.raises(GitHubError, match="cannot start"):
        gh.comment("a/b", 1, "x")


def test_missing_gh_binary() -> None:
    gh = GhCli(runner=ScriptedRunner(), which=lambda _: None)
    assert not gh.available()
    assert gh.auth_ok() == (False, "gh is not on PATH")
    with pytest.raises(GitHubError, match="not on PATH"):
        gh.get_issue("a/b", 1)


def test_auth_ok() -> None:
    gh, _ = cli(res("github.com\n  Logged in as someone\n"), res("", 1, "not logged in"))
    assert gh.auth_ok()[0] is True
    ok, detail = gh.auth_ok()
    assert not ok and "not logged in" in detail


@pytest.mark.parametrize("association", ["NONE", "CONTRIBUTOR", "FIRST_TIMER", "", "null"])
def test_an_author_outside_the_repository_is_not_trusted(association: str) -> None:
    gh, _ = cli(res(json.dumps(ISSUE)), res(association))
    assert gh.get_issue("acme/webapp", 42).author_trusted is False
