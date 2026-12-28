"""Clean text before it leaves this computer in a pull request or an issue comment.

Agents read untrusted text and local files, so what they write is checked like any other input:
secrets and local paths are removed, and nothing in it can notify people, close issues, load
images or hide text.
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterable
from pathlib import Path

REMOVED = "[removed]"
_GAP = "\u200b"  # zero-width space: invisible, but it stops GitHub from acting on the text

#: Names of environment variables whose value should stay on this computer.
SECRET_NAME = re.compile(
    r"TOKEN|SECRET|PASSW|PASSPHRASE|API_?KEY|ACCESS_?KEY|PRIVATE_?KEY|CREDENTIAL|_PAT$|_AUTH$"
    r"|_KEY$|_PASS$|_PWD$|^SSH_AUTH_SOCK$|ASKPASS|CONNECTION_?STRING",
    re.IGNORECASE,
)
_SECRET_VALUE = re.compile(
    r"gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}"
    r"|(?<![A-Za-z0-9_-])sk-(?=[A-Za-z_-]*[0-9])[A-Za-z0-9_-]{20,}"
    r"|(?<![A-Za-z0-9])[sr]k_live_[A-Za-z0-9]{16,}"
    r"|(?<![A-Za-z0-9])(?:[sr]k_test_|whsec_|npm_|hf_|GOCSPX-)[A-Za-z0-9_-]{24,}"
    r"|(?<![A-Za-z0-9])SG\.[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]{16,}|pypi-AgE[A-Za-z0-9_-]{40,}"
    r"|hooks\.slack\.com/services/T[A-Z0-9]+/B[A-Z0-9]+/[A-Za-z0-9]{16,}"
    r"|AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{30,}|xox[abprs]-[A-Za-z0-9-]{10,}|glpat-[A-Za-z0-9_-]{16,}"
    r"|eyJ[A-Za-z0-9_-]{15,}\.eyJ[A-Za-z0-9_-]{15,}\.[A-Za-z0-9_-]{10,}"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----(?:.*?-----END [A-Z ]*PRIVATE KEY-----)?",
    re.DOTALL,
)
_URL_LOGIN = re.compile(
    r"(?<=://)[^/\s:@]*:[^/\s@]+(?=@(?!(?:localhost|127\.0\.0\.1|(?:[\w-]+\.)*example\.\w+)\b))"
)
_RANDOM = re.compile(r"(?=.*[0-9])(?=.*[A-Za-z])[A-Za-z0-9_+/=.-]{16,}")
_SKIP_FOLDERS = frozenset({".git", ".factory", "node_modules", ".venv", "venv", "__pycache__"})
_ASSIGNED = re.compile(
    r"(?P<name>[A-Za-z0-9_]*(?:password|passwd|secret|api_?key|access_?key|auth_token|_token)"
    r"[A-Za-z0-9_]*\s*[=:]\s*)(?P<value>[\"']?[^\s\"'`,;(){}<>]{8,}[\"']?)",
    re.IGNORECASE,
)
_LITERAL = re.compile(  # password = "...", also in JSON and YAML
    r"(?:password|passwd|secret|api_?key|access_?key|auth_?token|_token)[A-Za-z0-9_]*[\"']?"
    r"\s*(?::\s*str\s*)?[=:]\s*(?P<q>[\"'])(?P<value>[^\"'\s]{8,})(?P=q)",
    re.IGNORECASE,
)
_MADE_UP = re.compile(
    r"example|change_?me|your|dummy|placeholder|sample|fake|redacted|x{4}|\*{3}|1234|[<>{}$%]"
    r"|^(?:https?:|[./])",
    re.IGNORECASE,
)
_CLOSES = re.compile(r"\b(clos|fix|resolv)(\w*:?\s+)(?=https?://)", re.IGNORECASE)


def looks_secret(value: str) -> bool:
    """True for a value in the format of a known key, or a URL with a password in it."""
    return bool(_SECRET_VALUE.search(value) or _URL_LOGIN.search(value))


def assigns_secret(line: str) -> bool:
    """True for code such as ``password = "..."`` with a value that does not look made up."""
    return any(
        re.search(r"[0-9]", m["value"])
        and re.search(r"[A-Za-z]", m["value"])
        and not _MADE_UP.search(m["value"])
        for m in _LITERAL.finditer(line)
    )


def hard_to_guess(value: str) -> bool:
    """False for values such as ``postgres``, which also occur in ordinary text."""
    return len(value) >= 8 and not (len(value) < 12 and re.fullmatch(r"[a-z]+|[A-Z]+", value))


def _env_value(raw: str) -> str:
    """The value of a line in a ``.env`` file, without its quotes and without a comment."""
    raw = raw.strip()
    if raw[:1] in ("'", '"') and (end := raw.find(raw[0], 1)) > 0:
        return raw[1:end]
    return re.split(r"\s#", raw, maxsplit=1)[0].strip()


def _env_files(repo: Path, depth: int = 4) -> list[Path]:
    """Every ``.env*`` file with real values, also in subfolders."""
    found: list[Path] = []
    for folder, below, files in os.walk(repo):
        here = Path(folder)
        below[:] = [b for b in below if b not in _SKIP_FOLDERS]
        if len(here.relative_to(repo).parts) >= depth:
            below.clear()
        found += [
            here / f
            for f in files
            if f.startswith(".env") and not f.endswith((".example", ".sample", ".template"))
        ]
    return sorted(found)


def local_secrets(repo: Path) -> list[str]:
    """Secret values this computer holds: named environment variables and the repo's .env files."""
    values = {v for k, v in os.environ.items() if SECRET_NAME.search(k)}
    for path in _env_files(repo):
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            name, sep, value = line.partition("=")
            value = _env_value(value)
            random = _RANDOM.fullmatch(value) and (len(value) >= 24 or value.lower() != value)
            if sep and (SECRET_NAME.search(name.strip()) or random):
                values.add(value)
    return sorted((v for v in values if len(v) >= 8), key=len, reverse=True)


def home_paths(home: Path | None = None) -> list[str]:
    """The ways this computer's home folder is written. Empty for a home that names nobody."""
    try:
        text = str(home or Path.home())
    except RuntimeError:
        return []
    if len(Path(text).parts) < 3 or Path(text).name.lower() in {"runner", "user", "app"}:
        return []
    forward = text.replace("\\", "/")
    forms = {text, forward, text.replace("\\", "\\\\")}
    if re.match(r"^[A-Za-z]:/", forward):
        back = forward.replace("/", "\\")
        forms |= {back, back.replace("\\", "\\\\")}
        forms.add(f"/{forward[0].lower()}{forward[2:]}")
    return sorted(forms, key=len, reverse=True)


def redact(text: str, secrets: Iterable[str] = (), home: Path | None = None) -> str:
    """Remove secrets, and replace the home folder (it holds the user name) with ``~``."""
    for value in secrets:
        text = text.replace(value, REMOVED)
    text = _SECRET_VALUE.sub(REMOVED, text)
    text = _URL_LOGIN.sub(REMOVED, text)
    text = _ASSIGNED.sub(lambda m: m.group("name") + REMOVED, text)
    for path in home_paths(home):
        text = re.sub(re.escape(path), "~", text, flags=re.IGNORECASE)
    return text


def inert(text: str) -> str:
    """Stop GitHub from acting on ``text``: mentions, issue references, HTML and images."""
    text = re.sub(r"&(?=#|[A-Za-z]+;)", "&" + _GAP, text)  # "&#64;name" is a mention too
    text = re.sub(r"<(?=[A-Za-z/!?])", "<" + _GAP, text)
    text = re.sub(r"@(?=[A-Za-z0-9])", "@" + _GAP, text)
    text = re.sub(r"#(?=\d)", "#" + _GAP, text)
    text = re.sub(r"\b(GH-)(?=\d)", r"\1" + _GAP, text, flags=re.IGNORECASE)
    text = text.replace("![", "!" + _GAP + "[")
    return _CLOSES.sub(lambda m: m.group(1) + _GAP + m.group(2), text)


class Cleaner:
    """Cleans everything an agent or a request wrote before the factory posts it."""

    def __init__(self, repo: Path, home: Path | None = None) -> None:
        self._secrets = local_secrets(repo)
        self._home = home

    def __call__(self, text: str) -> str:
        return inert(redact(text, self._secrets, self._home))

    def title(self, text: str) -> str:
        """A pull request title. GitHub shows titles as plain text, so only secrets matter."""
        return " ".join(redact(text, self._secrets, self._home).split())[:120]

    def quote(self, text: str, limit: int) -> str:
        """A block quote, so nothing in the text can pose as a part the factory wrote."""
        text = text.strip()
        if len(text) > limit:
            text = f"{text[:limit]}\n[... {len(text) - limit} characters left out ...]"
        return "\n".join(f"> {line}".rstrip() for line in self(text).splitlines())

    def line(self, text: str) -> str:
        """One line, safe inside a table or a list."""
        return self(" ".join(text.split())).replace("|", "\\|")
