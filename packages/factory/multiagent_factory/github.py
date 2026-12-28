"""A thin ``gh`` wrapper: read issues, comment, and create or update draft PRs.

Deliberately absent: merging, closing, force-pushing. The factory never merges.
"""

from __future__ import annotations

import dataclasses
import json
import shutil
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol

from multiagent_factory.proc import ProcessStartError, ProcRunner, run_process

GH_TIMEOUT = 120
#: People GitHub says belong to the repository. Anyone at all can write to a public issue, and
#: what they write would reach agents that run as you.
TRUSTED = frozenset({"OWNER", "MEMBER", "COLLABORATOR"})
OWN_COMMENT = "**multiagent-factory** run"


class GitHubError(Exception):
    """A ``gh`` call failed. ``detail`` carries stderr for the run record."""

    def __init__(self, message: str, detail: str = "") -> None:
        super().__init__(message)
        self.detail = detail


@dataclass(frozen=True)
class Issue:
    """An issue as the factory needs it."""

    number: int
    title: str
    body: str
    url: str = ""
    state: str = "OPEN"
    labels: tuple[str, ...] = ()
    comments: tuple[str, ...] = field(default_factory=tuple)
    author: str = ""
    author_trusted: bool = False
    comments_left_out: int = 0


@dataclass(frozen=True)
class PullRequest:
    """A pull request reference."""

    number: int
    url: str


class GitHubClient(Protocol):
    """Everything the factory does on GitHub. Tests inject a fake."""

    def available(self) -> bool:
        """True when the ``gh`` executable exists."""

    def auth_ok(self) -> tuple[bool, str]:
        """``(authenticated, detail)``."""

    def get_issue(self, repo: str, number: int) -> Issue: ...

    def list_issues(self, repo: str, label: str, limit: int) -> list[Issue]: ...

    def label_exists(self, repo: str, label: str) -> bool: ...

    def comment(self, repo: str, number: int, body: str) -> None: ...

    def find_pr(self, repo: str, head: str) -> PullRequest | None: ...

    def create_draft_pr(
        self, repo: str, *, base: str, head: str, title: str, body: str, label: str
    ) -> PullRequest: ...

    def update_pr_body(self, repo: str, number: int, body: str) -> None: ...


class GhCli:
    """:class:`GitHubClient` backed by the ``gh`` command line tool."""

    def __init__(
        self,
        runner: ProcRunner = run_process,
        which: Callable[[str], str | None] = shutil.which,
    ) -> None:
        self._runner = runner
        self._which = which

    def available(self) -> bool:
        return self._which("gh") is not None

    def _run(self, args: list[str], *, input_text: str | None = None) -> str:
        exe = self._which("gh")
        if exe is None:
            raise GitHubError("gh is not on PATH")
        try:
            result = self._runner([exe, *args], input_text=input_text, timeout=GH_TIMEOUT)
        except ProcessStartError as exc:
            raise GitHubError(str(exc)) from exc
        if result.timed_out:
            raise GitHubError(f"gh {args[0]} {args[1]} timed out after {GH_TIMEOUT}s")
        if result.exit_code != 0:
            raise GitHubError(
                f"gh {' '.join(args[:2])} failed with exit code {result.exit_code}",
                detail=result.stderr.strip() or result.stdout.strip(),
            )
        return result.stdout

    def auth_ok(self) -> tuple[bool, str]:
        exe = self._which("gh")
        if exe is None:
            return False, "gh is not on PATH"
        try:
            result = self._runner([exe, "auth", "status"], timeout=GH_TIMEOUT)
        except ProcessStartError as exc:
            return False, str(exc)
        text = (result.stdout + result.stderr).strip().splitlines()
        detail = text[0] if text else f"exit {result.exit_code}"
        return result.exit_code == 0 and not result.timed_out, detail

    def get_issue(self, repo: str, number: int) -> Issue:
        out = self._run(
            [
                "issue",
                "view",
                str(number),
                "--repo",
                repo,
                "--json",
                "number,title,body,url,state,labels,comments,author",
            ]
        )
        issue = _parse_issue(_json_object(out, "gh issue view"))
        # `gh issue view` gives this for comments but not for the issue itself.
        association = self._run(
            ["api", f"repos/{repo}/issues/{number}", "--jq", ".author_association"]
        )
        return dataclasses.replace(issue, author_trusted=association.strip() in TRUSTED)

    def list_issues(self, repo: str, label: str, limit: int) -> list[Issue]:
        out = self._run(
            [
                "issue",
                "list",
                "--repo",
                repo,
                "--label",
                label,
                "--state",
                "open",
                "--limit",
                str(limit),
                "--json",
                "number,title,body,url,state,labels",
            ]
        )
        try:
            rows = json.loads(out)
        except json.JSONDecodeError as exc:
            raise GitHubError(f"gh issue list returned invalid JSON: {exc}") from exc
        if not isinstance(rows, list):
            raise GitHubError("gh issue list did not return a JSON list")
        return [_parse_issue(row) for row in rows if isinstance(row, dict)]

    def label_exists(self, repo: str, label: str) -> bool:
        out = self._run(
            ["label", "list", "--repo", repo, "--search", label, "--limit", "100", "--json", "name"]
        )
        try:
            rows = json.loads(out or "[]")  # it prints nothing when there are no labels
        except json.JSONDecodeError as exc:
            raise GitHubError(f"gh label list returned invalid JSON: {exc}") from exc
        names = (
            {r.get("name") for r in rows if isinstance(r, dict)}
            if isinstance(rows, list)
            else set()
        )
        return label in names

    def comment(self, repo: str, number: int, body: str) -> None:
        self._run(
            ["issue", "comment", str(number), "--repo", repo, "--body-file", "-"], input_text=body
        )

    def find_pr(self, repo: str, head: str) -> PullRequest | None:
        out = self._run(
            [
                "pr",
                "list",
                "--repo",
                repo,
                "--head",
                head,
                "--state",
                "open",
                "--json",
                "number,url",
            ]
        )
        try:
            rows = json.loads(out)
        except json.JSONDecodeError as exc:
            raise GitHubError(f"gh pr list returned invalid JSON: {exc}") from exc
        if isinstance(rows, list) and rows and isinstance(rows[0], dict):
            number, url = rows[0].get("number"), rows[0].get("url")
            if isinstance(number, int) and isinstance(url, str):
                return PullRequest(number=number, url=url)
        return None

    def create_draft_pr(
        self, repo: str, *, base: str, head: str, title: str, body: str, label: str
    ) -> PullRequest:
        out = self._run(
            [
                "pr",
                "create",
                "--repo",
                repo,
                "--draft",
                "--base",
                base,
                "--head",
                head,
                "--title",
                title,
                "--label",
                label,
                "--body-file",
                "-",
            ],
            input_text=body,
        )
        url = next((ln.strip() for ln in reversed(out.splitlines()) if ln.strip()), "")
        if not url.startswith("http"):
            raise GitHubError("gh pr create did not print a pull request URL", detail=out.strip())
        tail = url.rstrip("/").rsplit("/", 1)[-1]
        number = int(tail) if tail.isdigit() else 0
        return PullRequest(number=number, url=url)

    def update_pr_body(self, repo: str, number: int, body: str) -> None:
        self._run(["pr", "edit", str(number), "--repo", repo, "--body-file", "-"], input_text=body)


def _json_object(text: str, what: str) -> dict[str, object]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise GitHubError(f"{what} returned invalid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise GitHubError(f"{what} did not return a JSON object")
    return data


def _login(row: dict[str, object]) -> str:
    author = row.get("author")
    return str(author.get("login") or "unknown") if isinstance(author, dict) else "unknown"


def _parse_issue(row: dict[str, object]) -> Issue:
    number = row.get("number")
    title = row.get("title")
    if not isinstance(number, int) or not isinstance(title, str):
        raise GitHubError("issue JSON is missing 'number' or 'title'")
    labels_raw = row.get("labels")
    labels = tuple(
        str(item["name"])
        for item in (labels_raw if isinstance(labels_raw, list) else [])
        if isinstance(item, dict) and "name" in item
    )
    comments_raw = row.get("comments")
    comments: list[str] = []
    left_out = 0
    for item in comments_raw if isinstance(comments_raw, list) else []:
        if not isinstance(item, dict):
            continue
        body = str(item.get("body", ""))
        if item.get("authorAssociation") not in TRUSTED:
            left_out += 1
        elif not body.startswith(OWN_COMMENT):
            comments.append(f"({_login(item)}) {body}")
    return Issue(
        number=number,
        title=title,
        body=str(row.get("body") or ""),
        url=str(row.get("url") or ""),
        state=str(row.get("state") or "OPEN"),
        labels=labels,
        comments=tuple(comments),
        author=_login(row),
        comments_left_out=left_out,
    )
