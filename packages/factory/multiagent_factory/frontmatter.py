"""A tiny, strict YAML-subset frontmatter parser.

Supported inside the ``---`` fences:

* ``key: value`` with plain, ``"double"`` or ``'single'`` quoted scalars,
  integers, floats, ``true``/``false`` and ``null``/``~``;
* nested mappings by indentation (spaces only);
* block lists (``- item``), lists of mappings, and inline lists (``[a, b]``);
* full-line ``#`` comments and trailing `` #`` comments on plain scalars.

Everything else (anchors, tags, block scalars, flow mappings, tabs, duplicate
keys) is rejected with a line number rather than guessed at.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

type Scalar = str | int | float | bool | None
type Value = Scalar | list[Value] | dict[str, Value]

_KEY_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_-]*)[ ]*:(?:[ ]+(.*))?$")
_INT_RE = re.compile(r"^-?\d+$")
_FLOAT_RE = re.compile(r"^-?\d+\.\d+$")
_FORBIDDEN_START = "&*!|>%@`"
_ESCAPES = {"n": "\n", "t": "\t", '"': '"', "\\": "\\", "/": "/", "r": "\r", "0": "\0"}


class FrontmatterError(ValueError):
    """The frontmatter is malformed. ``line`` is 1-based within the whole file."""

    def __init__(self, message: str, line: int | None = None) -> None:
        super().__init__(f"line {line}: {message}" if line is not None else message)
        self.line = line


@dataclass(frozen=True)
class Document:
    """A parsed Markdown file: frontmatter mapping plus body text."""

    meta: dict[str, Value]
    body: str


@dataclass
class _Line:
    indent: int
    text: str
    no: int


def parse(text: str) -> Document:
    """Parse ``text`` (which must start with a ``---`` fence) into meta and body."""
    text = text.removeprefix("﻿").replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")
    if not lines or lines[0].rstrip() != "---":
        raise FrontmatterError("file must start with a '---' frontmatter fence", 1)
    end = next((i for i in range(1, len(lines)) if lines[i].rstrip() == "---"), None)
    if end is None:
        raise FrontmatterError("frontmatter is not closed by a '---' fence", 1)
    tokens = _tokenise(lines[1:end], first_no=2)
    parser = _Parser(tokens)
    meta: dict[str, Value] = {}
    if tokens:
        if tokens[0].text.startswith("-"):
            raise FrontmatterError("frontmatter must be a mapping, not a list", tokens[0].no)
        meta = parser.mapping(tokens[0].indent)
        if parser.i < len(tokens):
            bad = tokens[parser.i]
            raise FrontmatterError("unexpected indentation or content", bad.no)
    body = "\n".join(lines[end + 1 :]).lstrip("\n")
    return Document(meta=meta, body=body)


def _tokenise(raw_lines: list[str], first_no: int) -> list[_Line]:
    tokens: list[_Line] = []
    for offset, raw in enumerate(raw_lines):
        no = first_no + offset
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        lead = raw[: len(raw) - len(raw.lstrip(" \t"))]
        if "\t" in lead:
            raise FrontmatterError("tabs are not allowed for indentation", no)
        tokens.append(_Line(indent=len(lead), text=raw.rstrip()[len(lead) :], no=no))
    return tokens


class _Parser:
    def __init__(self, lines: list[_Line]) -> None:
        self.lines = lines
        self.i = 0

    def mapping(self, indent: int) -> dict[str, Value]:
        result: dict[str, Value] = {}
        while self.i < len(self.lines):
            line = self.lines[self.i]
            if line.indent < indent:
                break
            if line.indent > indent:
                raise FrontmatterError("unexpected indentation", line.no)
            if line.text.startswith("- ") or line.text == "-":
                raise FrontmatterError("list item where a 'key: value' line was expected", line.no)
            match = _KEY_RE.match(line.text)
            if match is None:
                raise FrontmatterError("expected 'key: value'", line.no)
            key, rest = match.group(1), match.group(2)
            if key in result:
                raise FrontmatterError(f"duplicate key '{key}'", line.no)
            self.i += 1
            if rest is None or rest.strip() == "" or rest.strip().startswith("#"):
                result[key] = self._nested(indent)
            else:
                result[key] = _inline(rest.strip(), line.no)
        return result

    def _nested(self, parent_indent: int) -> Value:
        if self.i >= len(self.lines):
            return None
        nxt = self.lines[self.i]
        is_item = nxt.text.startswith("- ") or nxt.text == "-"
        if nxt.indent > parent_indent:
            return self.list_(nxt.indent) if is_item else self.mapping(nxt.indent)
        if nxt.indent == parent_indent and is_item:
            return self.list_(nxt.indent)
        return None

    def list_(self, indent: int) -> list[Value]:
        items: list[Value] = []
        while self.i < len(self.lines):
            line = self.lines[self.i]
            if line.indent < indent:
                break
            if line.indent > indent:
                raise FrontmatterError("unexpected indentation", line.no)
            if not (line.text.startswith("- ") or line.text == "-"):
                break
            content = line.text[1:].lstrip(" ")
            child_indent = indent + (len(line.text) - len(content))
            if content == "" or content.startswith("#"):
                self.i += 1
                nested = self._nested(indent)
                items.append(nested)
            elif _looks_like_key(content):
                self.lines[self.i] = _Line(child_indent, content, line.no)
                items.append(self.mapping(child_indent))
            else:
                self.i += 1
                items.append(_inline(content, line.no))
        return items


def _looks_like_key(content: str) -> bool:
    return content[0] not in "\"'[{" and _KEY_RE.match(content) is not None


def _inline(text: str, no: int) -> Value:
    if text[0] in "\"'":
        value, rest = _quoted(text, no)
        rest = rest.strip()
        if rest and not rest.startswith("#"):
            raise FrontmatterError(f"unexpected text after quoted string: {rest!r}", no)
        return value
    if text[0] == "[":
        return _flow_list(text, no)
    if text[0] == "{":
        raise FrontmatterError("inline mappings '{...}' are not supported; use nested lines", no)
    if text[0] in _FORBIDDEN_START:
        hint = " (block scalars are not supported; use a quoted string)" if text[0] in "|>" else ""
        raise FrontmatterError(f"unsupported YAML syntax starting with {text[0]!r}{hint}", no)
    plain = _strip_comment(text)
    return _resolve_plain(plain)


def _strip_comment(text: str) -> str:
    idx = text.find(" #")
    return text[:idx].rstrip() if idx != -1 else text


def _resolve_plain(text: str) -> Scalar:
    if text in ("null", "~"):
        return None
    if text == "true":
        return True
    if text == "false":
        return False
    if _INT_RE.match(text):
        return int(text)
    if _FLOAT_RE.match(text):
        return float(text)
    return text


def _quoted(text: str, no: int) -> tuple[str, str]:
    quote = text[0]
    out: list[str] = []
    i = 1
    while i < len(text):
        ch = text[i]
        if quote == '"' and ch == "\\":
            if i + 1 >= len(text):
                break
            esc = text[i + 1]
            if esc not in _ESCAPES:
                raise FrontmatterError(f"unsupported escape '\\{esc}'", no)
            out.append(_ESCAPES[esc])
            i += 2
            continue
        if ch == quote:
            if quote == "'" and i + 1 < len(text) and text[i + 1] == "'":
                out.append("'")
                i += 2
                continue
            return "".join(out), text[i + 1 :]
        out.append(ch)
        i += 1
    raise FrontmatterError("unterminated quoted string", no)


def _flow_list(text: str, no: int) -> list[Value]:
    if not text.endswith("]"):
        # allow a trailing comment after the closing bracket
        close = text.rfind("]")
        if close == -1 or not text[close + 1 :].strip().startswith("#"):
            raise FrontmatterError("inline list is not closed by ']'", no)
        text = text[: close + 1]
    inner = text[1:-1].strip()
    if not inner:
        return []
    parts: list[str] = []
    current: list[str] = []
    quote: str | None = None
    for ch in inner:
        if quote:
            current.append(ch)
            if ch == quote:
                quote = None
        elif ch in "\"'":
            quote = ch
            current.append(ch)
        elif ch == "[":
            raise FrontmatterError("nested inline lists are not supported", no)
        elif ch == ",":
            parts.append("".join(current).strip())
            current = []
        else:
            current.append(ch)
    if quote:
        raise FrontmatterError("unterminated quoted string in inline list", no)
    parts.append("".join(current).strip())
    if any(p == "" for p in parts):
        raise FrontmatterError("empty element in inline list", no)
    return [_inline(p, no) for p in parts]
