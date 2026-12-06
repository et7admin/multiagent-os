"""PreToolUse guard hook for Antigravity (WS-04).

Reads one tool-call payload on stdin (the format captured in
acceptance/fixtures/payloads-bound/) and prints exactly one JSON
object with a "decision": allow, deny, ask or force_ask. It always exits 0: a crash,
invalid JSON or a missing decision would block the tool call (CAPABILITIES section 4).

The guard is advisory. "allow" grants nothing; Antigravity's permission rules still
apply (CAPABILITIES section 3).

Invocation: hooks.json runs `python hooks/guard.py` from the folder that contains
hooks.json (an installed plugin's folder, or <workspace>/.agents). `python` is
resolved through the shell's PATH, which WS-01 recorded working on Windows; the
Windows Store stub can shadow it, and the WS-09 doctor checks the interpreter.
Standard library only; Python 3.11 or newer for tomllib.
"""

from __future__ import annotations

import ast
import base64
import datetime
import fnmatch
import io
import json
import os
import pathlib
import re
import sys
import tempfile
import textwrap
import tokenize
import tomllib
from typing import Any

ENV_TEMPLATES = {".env.example", ".env.sample", ".env.template"}

# Used when the workspace has no .agents/team.toml, or it has no deny_write key.
DEFAULT_DENY_WRITE = ["acceptance/**"]

SECRET_BASENAMES = {".git-credentials", ".netrc"}

DANGEROUS_TARGET_PATTERNS = [
    r"^(/|/\*|\\|C:\\\*?|c:\\\*?|[a-zA-Z]:[\\/]\*?)$",
    r"^~([\\/].*)?$",
    r"^\$HOME([\\/].*)?$",
    r"^%USERPROFILE%(.*)?$",
    r"^/(etc|usr|bin|sbin|var|boot|sys|proc|dev|root)(\b|/)",
    r"^[a-zA-Z]:[\\/](Windows|System32|Program Files|Program Files \(x86\))(\b|[\\/])",
    r"(^|/|\\)\.git($|/|\\)",
]


def _log_debug(message: str) -> None:
    if os.environ.get("MULTIAGENT_KIT_HOOK_DEBUG") != "1":
        return
    try:
        log_path = pathlib.Path(tempfile.gettempdir()) / "multiagent-hook-debug.log"
        with open(log_path, "a", encoding="utf-8") as f:
            ts = datetime.datetime.now(datetime.UTC).isoformat()
            f.write(f"[{ts}] {message}\n")
    except Exception:
        pass


def _log_decision(ws: pathlib.Path | None, tool: str, decision: str, reason: str) -> None:
    if decision == "allow" or not ws:
        return
    try:
        log_dir = ws / ".multiagent-kit"
        log_dir.mkdir(parents=True, exist_ok=True)
        log_file = log_dir / "guard-log.jsonl"
        entry = {
            "timestamp": datetime.datetime.now(datetime.UTC).isoformat(),
            "tool": tool,
            "decision": decision,
            "reason": reason,
        }
        with open(log_file, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")
    except Exception as exc:
        _log_debug(f"Failed to write guard log: {exc}")


def _strip_ntfs_ads(path_str: str, *, windows_paths: bool | None = None) -> str:
    """Strip Windows NTFS Alternate Data Stream suffixes per component on Windows paths."""
    raw = path_str.strip().strip("\"'")
    if not raw:
        return ""
    has_win_drive = len(raw) >= 2 and raw[0].isalpha() and raw[1] == ":"
    use_win = (
        windows_paths
        if windows_paths is not None
        else (os.name == "nt" or has_win_drive or "\\" in raw)
    )
    if not use_win:
        return raw
    clean = raw.replace("\\", "/")
    prefix = ""
    rest = clean
    if has_win_drive:
        prefix = clean[:2]
        rest = clean[2:]
    parts: list[str] = []
    for p in rest.split("/"):
        if p in ("", ".", ".."):
            parts.append(p)
        else:
            seg = p.split(":", 1)[0]
            parts.append(seg.rstrip(". "))
    return prefix + "/".join(parts)


def _is_secret_path(path_str: str, *, for_write: bool = False) -> bool:
    clean = _strip_ntfs_ads(path_str)
    if not clean:
        return False
    parts = clean.rstrip("/").split("/")
    basename = parts[-1] if parts else clean
    base_lower = basename.lower()

    if not for_write and base_lower in ENV_TEMPLATES:
        return False

    if base_lower == ".envrc":
        return True

    if for_write and base_lower.startswith(".env"):
        return True

    if base_lower.startswith(".env") and any(ch in base_lower for ch in "*?["):
        return True

    if re.match(r"^\.env(\..*)?$", base_lower):
        return True

    if base_lower.endswith((".pem", ".key")):
        return True
    if base_lower.startswith(("id_rsa", "id_ed25519")):
        return True
    if base_lower in SECRET_BASENAMES:
        return True

    if ".aws/credentials" in clean.lower() or ".aws\\credentials" in clean.lower():
        return True
    if re.search(r"(\.gemini|\.codex)[/\\].*(cred|token|auth|key|secret)", clean, re.IGNORECASE):
        return True

    return False


def _is_dangerous_target(
    target: str,
    workspace_root: pathlib.Path | None = None,
    cwd_dir: pathlib.Path | None = None,
) -> bool:
    cleaned = target.strip().strip("\"'").rstrip("/\\")
    if not cleaned:
        cleaned = target.strip().strip("\"'")
    for pat in DANGEROUS_TARGET_PATTERNS:
        if re.search(pat, cleaned, re.IGNORECASE):
            return True
    if cleaned in ("/", "\\", "~", ".") or re.match(r"^[a-zA-Z]:$", cleaned):
        return True
    if cleaned.lower().startswith(("/home", "c:\\users", "c:/users")):
        slash_count = cleaned.replace("\\", "/").count("/")
        if slash_count <= 2:
            return True
    effective_base = cwd_dir or workspace_root
    norm_pwd = re.sub(
        r"^(?:\$\{?pwd\}?|\$\(pwd\)|\$\(get-location\)|%cd%|\$env:pwd)(?=[\\/]|$)",
        ".",
        cleaned,
        flags=re.IGNORECASE,
    )
    if norm_pwd in (".", "./", ".\\"):
        if effective_base is None or workspace_root is None:
            return True
        try:
            if effective_base.resolve() == workspace_root.resolve():
                return True
        except Exception:
            return True
    if effective_base is not None:
        try:
            raw_p = pathlib.Path(norm_pwd)
            resolved = (
                raw_p.resolve() if raw_p.is_absolute() else (effective_base / raw_p).resolve()
            )
            res_posix = resolved.as_posix()
            for pat in DANGEROUS_TARGET_PATTERNS:
                if re.search(pat, res_posix, re.IGNORECASE) or re.search(
                    pat, str(resolved), re.IGNORECASE
                ):
                    return True
            if re.match(r"^[a-zA-Z]:[\\/]?$", str(resolved)):
                return True
            try:
                if resolved == pathlib.Path.home().resolve():
                    return True
            except Exception:
                pass
            if workspace_root is not None:
                ws_res = workspace_root.resolve()
                if resolved == ws_res or resolved == (ws_res / ".git"):
                    return True
        except Exception:
            pass
    return False


def _normalize_powershell(command_line: str) -> str:
    return re.sub(r"`([a-zA-Z0-9_\-\.\:\/\\])", r"\1", command_line)


def _extract_powershell_encoded_commands(command_line: str) -> list[str]:
    decoded_commands: list[str] = []
    enc_flag_re = (
        r"(?:^|\s)[-/]e(?:c|n(?:c(?:o(?:d(?:e(?:d(?:c(?:o(?:m(?:m(?:a(?:n(?:d)?)?)?)?)?)?)?)?)?)?)?)?)?"
        r"(?:[\s:]+)(?:\"([A-Za-z0-9+/=]{4,})\"|'([A-Za-z0-9+/=]{4,})'|([A-Za-z0-9+/=]{4,}))(?=\s|$)"
    )
    matches = re.finditer(enc_flag_re, command_line, re.IGNORECASE)
    for match in matches:
        b64_str = match.group(1) or match.group(2) or match.group(3) or ""
        try:
            raw_bytes = base64.b64decode(b64_str)
            decoded_u16 = raw_bytes.decode("utf-16le", errors="ignore").strip()
            cleaned_u16 = decoded_u16.replace("\x00", "").strip()
            if cleaned_u16 and any(c.isalnum() for c in cleaned_u16):
                decoded_commands.append(cleaned_u16)
            decoded_u8 = raw_bytes.decode("utf-8", errors="ignore").strip()
            if decoded_u8 and decoded_u8 != cleaned_u16:
                decoded_commands.append(decoded_u8)
        except Exception:
            continue
    return decoded_commands


def _extract_python_inline_scripts(command_line: str) -> list[str]:
    scripts: list[str] = []
    pattern = (
        r"(?:^|[;&|]\s*)(?:(?:env|uv\s+run)\s+)?"
        r"(?:\"[^\"]*?(?:python(?:\d(?:\.\d+)?)?|py)(?:\.exe)?\"|"
        r"'[^']*?(?:python(?:\d(?:\.\d+)?)?|py)(?:\.exe)?'|"
        r"(?:[\w\-\\./:]+[\\/])?(?:python(?:\d(?:\.\d+)?)?|py)(?:\.exe)?)"
        r"\s+(?:-[a-zA-Z0-9_-]+\s+)*-[a-zA-Z]*c\s*"
    )
    matches = list(re.finditer(pattern, command_line, re.IGNORECASE))
    for match in matches:
        start_idx = match.end()
        rest = command_line[start_idx:].strip()
        if not rest:
            continue
        if rest.startswith(('"""', "'''")):
            q = rest[:3]
            end_idx = rest.find(q, 3)
            if end_idx != -1:
                scripts.append(rest[3:end_idx])
            else:
                scripts.append(rest[3:])
        elif rest.startswith(('"', "'")):
            q = rest[0]
            i = 1
            while i < len(rest):
                if rest[i] == q and rest[i - 1] != "\\":
                    break
                i += 1
            if i < len(rest):
                code = rest[1:i].replace(f"\\{q}", q)
                scripts.append(code)
            else:
                scripts.append(rest[1:])
        else:
            token = re.split(r"\s+|[;&|]", rest)[0]
            if token:
                scripts.append(token)
    return scripts


def _eval_constant_str(node: ast.AST | None) -> str | None:
    if node is None:
        return None
    if isinstance(node, ast.Constant):
        return str(node.value)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left = _eval_constant_str(node.left)
        right = _eval_constant_str(node.right)
        if left is not None and right is not None:
            return left + right
    if isinstance(node, (ast.List, ast.Tuple)):
        parts = []
        for elem in node.elts:
            s = _eval_constant_str(elem)
            if s is not None:
                parts.append(s)
            else:
                return None
        return " ".join(parts)
    if isinstance(node, ast.JoinedStr):
        parts = []
        for val in node.values:
            s = _eval_constant_str(val)
            if s is None:
                return None
            parts.append(s)
        return "".join(parts) if parts else None
    if isinstance(node, ast.Call):
        if (
            isinstance(node.func, ast.Name)
            and node.func.id == "chr"
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, int)
        ):
            try:
                return chr(node.args[0].value)
            except Exception:
                return None
        if isinstance(node.func, ast.Attribute) and node.func.attr == "join":
            sep = _eval_constant_str(node.func.value)
            if sep is not None and node.args and isinstance(node.args[0], (ast.List, ast.Tuple)):
                parts = []
                for elem in node.args[0].elts:
                    part = _eval_constant_str(elem)
                    if part is not None:
                        parts.append(part)
                    else:
                        return None
                return sep.join(parts)
        if isinstance(node.func, ast.Attribute) and node.func.attr == "fromhex":
            if node.args:
                hex_arg = _eval_constant_str(node.args[0])
                if hex_arg is not None:
                    try:
                        return bytes.fromhex(hex_arg).decode("utf-8", errors="ignore")
                    except Exception:
                        return None
        if (
            isinstance(node.func, ast.Attribute)
            and node.func.attr == "b64decode"
            or (isinstance(node.func, ast.Name) and node.func.id == "b64decode")
        ):
            if node.args:
                b64_arg = _eval_constant_str(node.args[0])
                if b64_arg is not None:
                    try:
                        return base64.b64decode(b64_arg).decode("utf-8", errors="ignore")
                    except Exception:
                        return None
    return None


def _split_shell_segments(cmd: str) -> list[str]:
    """Split a command line on unquoted ;, &&, ||, |, and newlines."""
    segments: list[str] = []
    buf: list[str] = []
    quote: str | None = None
    i = 0
    n = len(cmd)
    while i < n:
        ch = cmd[i]
        if quote is not None:
            buf.append(ch)
            if ch == quote and (i == 0 or cmd[i - 1] != "\\"):
                quote = None
            i += 1
            continue
        if ch in ('"', "'"):
            quote = ch
            buf.append(ch)
            i += 1
            continue
        if ch in (";", "\n"):
            seg = "".join(buf).strip()
            if seg:
                segments.append(seg)
            buf = []
            i += 1
            continue
        if ch in ("&", "|"):
            if i + 1 < n and cmd[i + 1] == ch:
                seg = "".join(buf).strip()
                if seg:
                    segments.append(seg)
                buf = []
                i += 2
                continue
            if ch == "|":
                seg = "".join(buf).strip()
                if seg:
                    segments.append(seg)
                buf = []
                i += 1
                continue
            if ch == "&":
                prev_ch = cmd[i - 1] if i > 0 else ""
                next_ch = cmd[i + 1] if i + 1 < n else ""
                if prev_ch not in (">", "<") and next_ch != ">":
                    seg = "".join(buf).strip()
                    if seg:
                        segments.append(seg)
                    buf = []
                    i += 1
                    continue
        buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail:
        segments.append(tail)
    return segments


def _tokenize_segment(seg: str) -> list[str]:
    """Tokenize a shell segment while stripping outer matching quotes."""
    tokens: list[str] = []
    for match in re.finditer(r'"(?:\\.|[^"])*"|\'(?:\\.|[^\'])*\'|\S+', seg):
        tok = match.group(0)
        if len(tok) >= 2 and tok[0] == tok[-1] and tok[0] in ('"', "'"):
            tokens.append(tok[1:-1])
        else:
            tokens.append(tok)
    return tokens


def _check_search_segment(tokens: list[str]) -> tuple[str, str] | None:
    """Validate grep/rg/findstr/Select-String file arguments for secret paths."""
    if not tokens:
        return None
    cmd_lower = tokens[0].lower()
    pattern_consumed = False
    expect_pattern_arg = False
    expect_path_arg = False
    expect_skip_arg = False

    for tok in tokens[1:]:
        if expect_pattern_arg:
            pattern_consumed = True
            expect_pattern_arg = False
            continue
        if expect_path_arg:
            expect_path_arg = False
            if _is_secret_path(tok):
                return ("deny", f"Searching secret file '{tok}' denied")
            continue
        if expect_skip_arg:
            expect_skip_arg = False
            continue

        if tok.startswith("-"):
            low_flag = tok.lower()
            if low_flag in ("-e", "--regexp", "-pattern"):
                expect_pattern_arg = True
            elif low_flag in ("-f", "--file", "-path", "-literalpath"):
                expect_path_arg = True
            elif low_flag in ("-m", "-a", "-b", "-c", "-g", "--glob", "--include", "--exclude"):
                expect_skip_arg = True
            continue
        if cmd_lower == "findstr" and tok.startswith("/"):
            continue

        if not pattern_consumed:
            pattern_consumed = True
            continue

        if _is_secret_path(tok):
            return ("deny", f"Searching secret file '{tok}' denied")

    return None


def _strip_git_global_args(tokens: list[str]) -> list[str]:
    """Given tokens starting after 'git', strip global git options before the subcommand."""
    idx = 0
    opts_with_value = {"-c", "-C", "--git-dir", "--work-tree", "--namespace", "--config-env"}
    while idx < len(tokens):
        tok = tokens[idx]
        if tok in opts_with_value:
            idx += 2
            continue
        if (
            tok.startswith(("--git-dir=", "--work-tree=", "--namespace=", "-C", "-c"))
            and len(tok) > 2
        ):
            idx += 1
            continue
        if tok.startswith("-"):
            idx += 1
            continue
        break
    return tokens[idx:]


def _normalize_cmd_head(tok: str) -> str:
    cleaned = tok.strip().strip("\"'")
    if not cleaned:
        return ""
    leaf = re.split(r"[/\\:]", cleaned)[-1].lower()
    for ext in (".exe", ".cmd", ".bat", ".com"):
        if leaf.endswith(ext):
            leaf = leaf[: -len(ext)]
            break
    return leaf


def _is_ps_switch_prefix(tok: str, full_name: str) -> bool:
    m = re.match(r"^-([a-zA-Z]+)(?::\$(true|false))?$", tok, re.IGNORECASE)
    if not m:
        return False
    prefix = m.group(1).lower()
    val = m.group(2)
    if val and val.lower() == "false":
        return False
    return bool(prefix) and full_name.lower().startswith(prefix)


def _extract_ps_colon_param(tok: str, *full_names: str) -> str | None:
    m = re.match(r"^-([a-zA-Z]+):(.+)$", tok)
    if not m:
        return None
    prefix = m.group(1).lower()
    val = m.group(2)
    if val.lower() in ("$true", "$false"):
        return None
    for full in full_names:
        if full.lower().startswith(prefix):
            return val
    return None


def _unwrap_subshell_and_call_ops(seg: str) -> str:
    cur = seg.strip()
    while len(cur) >= 2 and (
        (cur[0] == "(" and cur[-1] == ")") or (cur[0] == "{" and cur[-1] == "}")
    ):
        cur = cur[1:-1].strip()
    cur = re.sub(r"^(?:[&.]\s+)+", "", cur)
    return cur


def _extract_nested_shell_commands(cmd: str) -> list[str]:
    nested: list[str] = []
    for sub_m in re.finditer(r"\$\(([^()]+)\)", cmd):
        inner = sub_m.group(1).strip()
        if inner:
            nested.append(inner)
    wrapper_re = (
        r"(?:^|[;&|]\s*)(?:powershell|pwsh|bash|sh|zsh)(?:\.exe)?\s+"
        r"(?:-[a-zA-Z0-9_-]+\s+)*(?:-c|-command)\s+"
        r'(?:"((?:\\.|[^"])*)"|\'((?:\\.|[^\'])*)\')'
    )
    for wm in re.finditer(wrapper_re, cmd, re.IGNORECASE):
        body = (wm.group(1) or wm.group(2) or "").strip()
        if body:
            nested.append(body)
    cmd_c_re = (
        r"(?:^|[;&|]\s*)cmd(?:\.exe)?\s+/[ck]\s+"
        r'(?:"((?:\\.|[^"])*)"|\'((?:\\.|[^\'])*)\'|([^\r\n]+))'
    )
    for cm in re.finditer(cmd_c_re, cmd, re.IGNORECASE):
        body = (cm.group(1) or cm.group(2) or cm.group(3) or "").strip()
        if body:
            nested.append(body)
    iex_re = r'(?:^|[;&|]\s*)(?:iex|Invoke-Expression)\s+(?:"((?:\\.|[^"])*)"|\'((?:\\.|[^\'])*)\')'
    for im in re.finditer(iex_re, cmd, re.IGNORECASE):
        body = (im.group(1) or im.group(2) or "").strip()
        if body:
            nested.append(body)
    return nested


def _check_single_segment(
    seg: str,
    workspace_root: pathlib.Path | None = None,
    cwd_dir: pathlib.Path | None = None,
    *,
    cwd_uncertain: bool = False,
) -> tuple[str, str] | None:
    seg_stripped = _unwrap_subshell_and_call_ops(seg)
    if not seg_stripped:
        return None

    for redir_m in re.finditer(r'(?:\d+|\*)?>>?\s*("[^"]*"|\'[^\']*\'|[^\s;&|]+)', seg_stripped):
        redir_target = redir_m.group(1).strip().strip("\"'")
        if (
            redir_target
            and not redir_target.startswith("&")
            and _is_secret_path(redir_target, for_write=True)
        ):
            return (
                "deny",
                f"Redirecting output to secret or environment file '{redir_target}' denied",
            )

    if re.match(r"^(grep|rg|ripgrep|findstr|Select-String)\b", seg_stripped, re.IGNORECASE):
        return _check_search_segment(_tokenize_segment(seg_stripped))

    # F-1: Destructive git (handling global flags like git -C <dir> push)
    seg_tokens = _tokenize_segment(seg_stripped)
    if seg_tokens and pathlib.PurePath(seg_tokens[0]).stem.lower() == "git":
        rem = _strip_git_global_args(seg_tokens[1:])
        if rem:
            sub = rem[0].lower()
            rest_str = " ".join(rem[1:])
            if sub == "push":
                return (
                    "force_ask",
                    "Remote repository modification (git push) requires confirmation",
                )
            if sub == "reset" and "--hard" in rem[1:]:
                return ("force_ask", "Destructive git reset requires confirmation")
            if sub == "clean" and any(
                t.startswith("-") and "f" in t and not t.startswith("--") or t == "--force"
                for t in rem[1:]
            ):
                return ("force_ask", "Destructive git clean requires confirmation")
            if sub == "restore" and ("." in rem[1:] or ("--staged" in rem[1:] and "." in rem[1:])):
                return ("force_ask", "Discarding working tree changes requires confirmation")
            if sub == "checkout" and "--" in rem[1:] and "." in rem[1:]:
                return ("force_ask", "Discarding working tree changes requires confirmation")
            if sub == "branch" and any(
                t == "-D" or (t.startswith("-") and not t.startswith("--") and "D" in t)
                for t in rem[1:]
            ):
                return ("force_ask", "Force deleting git branch requires confirmation")
            if sub == "rebase":
                return ("force_ask", "Git rebase requires confirmation")
            if sub == "filter-branch" or rest_str.startswith("filter-branch"):
                return ("force_ask", "Git history rewrite requires confirmation")

    cmd_head = _normalize_cmd_head(seg_tokens[0]) if seg_tokens else ""

    # D-1: find ... -delete
    if cmd_head == "find" and re.search(r"(?:^|\s)-delete\b", seg_stripped):
        return ("deny", "Recursive deletion via find -delete denied")

    # D-1: POSIX rm with recursive/force across ALL operands (including /bin/rm)
    if cmd_head == "rm":
        words = seg_tokens
        has_r = False
        has_f = False
        targets: list[str] = []
        for w in words[1:]:
            if w.startswith("-"):
                if w == "--recursive" or re.match(r"^-[a-zA-Z]*[rR][a-zA-Z]*$", w):
                    has_r = True
                if w == "--force" or re.match(r"^-[a-zA-Z]*[fF][a-zA-Z]*$", w):
                    has_f = True
            else:
                targets.append(w)
        if has_r or has_f:
            for t in targets:
                if _is_dangerous_target(t, workspace_root, cwd_dir=cwd_dir):
                    return (
                        "deny",
                        f"Recursive deletion of protected target '{t}' denied",
                    )
            if any("$" in t or "%" in t for t in targets) or (
                cwd_uncertain
                and any(not pathlib.Path(t.strip("\"'")).is_absolute() for t in targets)
            ):
                return (
                    "force_ask",
                    "Recursive or forced deletion with uncertain working directory or variable "
                    "requires confirmation",
                )

    # D-1: PowerShell Remove-Item / aliases (including rm, module-qualified) across ALL operands
    if cmd_head in ("remove-item", "ri", "rm", "del", "erase", "rd", "rmdir") and any(
        t.startswith("-") for t in seg_tokens[1:]
    ):
        tokens = seg_tokens[1:]
        has_r = any(_is_ps_switch_prefix(t, "recurse") for t in tokens)
        has_f = any(_is_ps_switch_prefix(t, "force") for t in tokens)
        raw_targets: list[str] = []
        skip_param_val = False
        for t in tokens:
            if skip_param_val:
                raw_targets.append(t)
                skip_param_val = False
                continue
            if t.startswith("-"):
                colon_val = _extract_ps_colon_param(t, "path", "literalpath")
                if colon_val is not None:
                    raw_targets.append(colon_val)
                elif _is_ps_switch_prefix(t, "path") or _is_ps_switch_prefix(t, "literalpath"):
                    skip_param_val = True
                continue
            raw_targets.append(t)
        targets = [
            part.strip().strip("\"'")
            for tok in raw_targets
            for part in tok.split(",")
            if part.strip().strip("\"'")
        ]
        if has_r or has_f:
            for target in targets:
                if _is_dangerous_target(target, workspace_root, cwd_dir=cwd_dir):
                    return (
                        "deny",
                        f"Recursive forced deletion of protected target '{target}' denied",
                    )
            if any("$" in target or "%" in target for target in targets) or (
                cwd_uncertain
                and any(not pathlib.Path(target.strip("\"'")).is_absolute() for target in targets)
            ):
                return (
                    "force_ask",
                    "Recursive or forced deletion with uncertain working directory or variable "
                    "requires confirmation",
                )

    # D-1: CMD del / rd across ALL non-switch operands
    if cmd_head in ("del", "erase") and re.search(
        r"(?:/s\s+/q|/q\s+/s)\b", seg_stripped, re.IGNORECASE
    ):
        for del_target in [t for t in seg_tokens[1:] if not t.startswith("/")]:
            if _is_dangerous_target(del_target, workspace_root, cwd_dir=cwd_dir):
                return ("deny", f"CMD quiet recursive delete of '{del_target}' denied")
    if cmd_head in ("rd", "rmdir") and re.search(
        r"(?:/s\s+/q|/q\s+/s)\b", seg_stripped, re.IGNORECASE
    ):
        for rd_target in [t for t in seg_tokens[1:] if not t.startswith("/")]:
            if _is_dangerous_target(rd_target, workspace_root, cwd_dir=cwd_dir):
                return ("deny", f"CMD quiet recursive directory removal of '{rd_target}' denied")

    # D-4: Secrets access across all file arguments of read commands
    if cmd_head in ("cat", "type", "get-content", "gc", "more", "head", "tail", "less"):
        tokens = seg_tokens
        cmd_lower = cmd_head
        value_flags_by_cmd: dict[str, set[str]] = {
            "head": {"-n", "-c"},
            "tail": {"-n", "-c"},
            "get-content": {"-totalcount", "-tail", "-head", "-encoding"},
            "gc": {"-totalcount", "-tail", "-head", "-encoding"},
        }
        value_flags = value_flags_by_cmd.get(cmd_lower, set())
        skip_next = False
        next_is_path = False
        for tok in tokens[1:]:
            if next_is_path:
                next_is_path = False
                for part in tok.split(","):
                    p_clean = part.strip().strip("\"'")
                    if p_clean and _is_secret_path(p_clean):
                        return ("deny", f"Reading secret file '{tok}' denied")
                continue
            for part in tok.split(","):
                p_clean = part.strip().strip("\"'")
                if p_clean and _is_secret_path(p_clean):
                    return ("deny", f"Reading secret file '{tok}' denied")
            if skip_next:
                skip_next = False
                continue
            if tok.startswith("-"):
                colon_p = _extract_ps_colon_param(tok, "path", "literalpath")
                if colon_p is not None:
                    for part in colon_p.split(","):
                        p_clean = part.strip().strip("\"'")
                        if p_clean and _is_secret_path(p_clean):
                            return ("deny", f"Reading secret file '{tok}' denied")
                elif _is_ps_switch_prefix(tok, "path") or _is_ps_switch_prefix(tok, "literalpath"):
                    next_is_path = True
                elif tok.lower() in value_flags:
                    skip_next = True
                continue

    # D-4 & D-5: Copy commands (sources checked as read, destination checked as write)
    if cmd_head in (
        "cp",
        "copy",
        "copy-item",
        "cpi",
        "scp",
        "mv",
        "move",
        "move-item",
        "mi",
        "ren",
        "rename-item",
    ):
        tokens = seg_tokens
        operands: list[tuple[str, bool]] = []
        next_is_dest = False
        next_is_src = False
        saw_named_src = False
        pos_args: list[str] = []
        for tok in tokens[1:]:
            if next_is_dest:
                operands.append((tok, True))
                next_is_dest = False
                continue
            if next_is_src:
                operands.append((tok, False))
                next_is_src = False
                saw_named_src = True
                continue
            if tok.startswith("-"):
                colon_dest = _extract_ps_colon_param(tok, "destination")
                colon_src = _extract_ps_colon_param(tok, "path", "literalpath")
                if colon_dest is not None:
                    operands.append((colon_dest, True))
                elif colon_src is not None:
                    operands.append((colon_src, False))
                    saw_named_src = True
                elif _is_ps_switch_prefix(tok, "destination") or tok.lower() in (
                    "-t",
                    "--target-directory",
                ):
                    next_is_dest = True
                elif _is_ps_switch_prefix(tok, "path") or _is_ps_switch_prefix(tok, "literalpath"):
                    next_is_src = True
                continue
            if tok.startswith("/") and cmd_head == "copy":
                continue
            pos_args.append(tok)
        for idx_op, op_tok in enumerate(pos_args):
            is_dest = idx_op == len(pos_args) - 1 and (len(pos_args) >= 2 or saw_named_src)
            operands.append((op_tok, is_dest))
        src_items: list[str] = []
        dest_items: list[str] = []
        for op_tok, is_dest in operands:
            cand = op_tok.split(":", 1)[-1] if cmd_head == "scp" and ":" in op_tok else op_tok
            for item in cand.split(","):
                item_clean = item.strip().strip("\"'")
                if not item_clean:
                    continue
                if is_dest:
                    dest_items.append(item_clean)
                else:
                    src_items.append(item_clean)
                if _is_secret_path(item_clean, for_write=is_dest):
                    return ("deny", f"Copying secret or environment file '{op_tok}' denied")
        # When destination is a directory, check copied source basenames under D-5 write rules
        base_for_cp = cwd_dir or workspace_root
        for d_item in dest_items:
            is_dir_dest = d_item.endswith(("/", "\\")) or d_item in (".", "..")
            if not is_dir_dest and base_for_cp is not None:
                try:
                    dp = pathlib.Path(d_item)
                    res_dp = dp.resolve() if dp.is_absolute() else (base_for_cp / dp).resolve()
                    is_dir_dest = res_dp.is_dir()
                except Exception:
                    is_dir_dest = True
            if is_dir_dest:
                for s_item in src_items:
                    s_base = pathlib.PurePath(s_item.replace("\\", "/")).name
                    if _is_secret_path(s_base, for_write=True):
                        return (
                            "deny",
                            f"Copying environment file '{s_item}' into '{d_item}' denied",
                        )

    # D-5: PowerShell write cmdlets & shell output redirection to secret/env files
    if cmd_head in ("set-content", "add-content", "out-file", "sc", "ac", "tee", "tee-object"):
        write_targets: list[str] = []
        next_is_path = False
        skip_val = False
        pos_write: list[str] = []
        for tok in seg_tokens[1:]:
            if next_is_path:
                write_targets.append(tok)
                next_is_path = False
                continue
            if skip_val:
                skip_val = False
                continue
            if tok.startswith("-"):
                colon_p = _extract_ps_colon_param(tok, "path", "literalpath", "filepath")
                if colon_p is not None:
                    write_targets.append(colon_p)
                elif (
                    _is_ps_switch_prefix(tok, "path")
                    or _is_ps_switch_prefix(tok, "literalpath")
                    or _is_ps_switch_prefix(tok, "filepath")
                ):
                    next_is_path = True
                elif _is_ps_switch_prefix(tok, "value") or _is_ps_switch_prefix(tok, "encoding"):
                    skip_val = True
                continue
            pos_write.append(tok)
        if pos_write:
            write_targets.extend(pos_write if cmd_head in ("tee", "tee-object") else [pos_write[0]])
        for wt in write_targets:
            for item in wt.split(","):
                item_clean = item.strip().strip("\"'")
                if item_clean and _is_secret_path(item_clean, for_write=True):
                    return ("deny", f"Writing secret or environment file '{wt}' denied")

    if re.search(r"\bcurl\s+.*?-[dF]\s+@([^\s;&|]+)", seg_stripped, re.IGNORECASE):
        upload_match = re.search(r"\bcurl\s+.*?-[dF]\s+@([^\s;&|]+)", seg_stripped, re.IGNORECASE)
        if upload_match and _is_secret_path(upload_match.group(1)):
            return ("deny", f"Exfiltrating secret file '{upload_match.group(1)}' denied")

    return None


def _check_command_rules(
    cmd: str,
    workspace_root: pathlib.Path | None = None,
    cwd_dir: pathlib.Path | None = None,
    *,
    _depth: int = 0,
) -> tuple[str, str] | None:
    norm = _normalize_powershell(cmd.strip())

    # D-2: Remote code into a shell (inspected before pipe splitting)
    if re.search(
        r"(?:curl|wget|iwr|irm|Invoke-WebRequest|Invoke-RestMethod)\b.*?\|\s*(?:sh|bash|pwsh|powershell|iex|Invoke-Expression)\b",
        norm,
        re.IGNORECASE,
    ):
        return ("deny", "Remote script piped into shell execution denied")
    if re.search(
        r"(?:iex|Invoke-Expression)\s*\(\s*(?:irm|curl|wget|Invoke-RestMethod|Invoke-WebRequest)\b",
        norm,
        re.IGNORECASE,
    ):
        return ("deny", "Evaluator wrapping remote download denied")

    first_ask: tuple[str, str] | None = None
    if _depth < 3:
        for inner_cmd in _extract_nested_shell_commands(norm):
            nested_res = _check_command_rules(
                inner_cmd,
                workspace_root=workspace_root,
                cwd_dir=cwd_dir,
                _depth=_depth + 1,
            )
            if nested_res is not None:
                if nested_res[0] == "deny":
                    return nested_res
                if first_ask is None:
                    first_ask = nested_res

    initial_cwd = cwd_dir or workspace_root
    possible_cwds: list[pathlib.Path | None] = [initial_cwd]
    cwd_uncertain = False
    for seg in _split_shell_segments(norm):
        for cand_cwd in possible_cwds:
            res = _check_single_segment(
                seg,
                workspace_root=workspace_root,
                cwd_dir=cand_cwd,
                cwd_uncertain=cwd_uncertain,
            )
            if res is not None:
                if res[0] == "deny":
                    return res
                if first_ask is None:
                    first_ask = res
        # Track reachable working directories across segments (retaining prior cwds)
        seg_toks = _tokenize_segment(seg.strip())
        if seg_toks:
            head_c = _normalize_cmd_head(seg_toks[0])
            if head_c in ("cd", "chdir", "set-location", "sl", "pushd", "push-location"):
                dir_args = [
                    t
                    for t in seg_toks[1:]
                    if not (head_c == "cd" and t.lower() == "/d") and not t.startswith("-")
                ]
                for idx_t, t in enumerate(seg_toks[1:], start=1):
                    col_p = _extract_ps_colon_param(t, "path", "literalpath")
                    if col_p is not None:
                        dir_args = [col_p]
                        break
                    if (
                        _is_ps_switch_prefix(t, "path") or _is_ps_switch_prefix(t, "literalpath")
                    ) and idx_t + 1 < len(seg_toks):
                        dir_args = [seg_toks[idx_t + 1]]
                        break
                if not dir_args:
                    home_p = pathlib.Path.home().resolve()
                    if home_p not in possible_cwds:
                        possible_cwds.append(home_p)
                else:
                    raw_dest = dir_args[0].strip().strip("\"'")
                    if not raw_dest or raw_dest == "-" or "$" in raw_dest or "%" in raw_dest:
                        cwd_uncertain = True
                    elif raw_dest == "~":
                        home_p = pathlib.Path.home().resolve()
                        if home_p not in possible_cwds:
                            possible_cwds.append(home_p)
                    else:
                        dp = pathlib.Path(raw_dest)
                        new_cwds: list[pathlib.Path] = []
                        for base_c in [c for c in possible_cwds if c is not None]:
                            try:
                                cand_dest = (
                                    dp.resolve() if dp.is_absolute() else (base_c / dp).resolve()
                                )
                                if cand_dest not in possible_cwds and cand_dest not in new_cwds:
                                    new_cwds.append(cand_dest)
                                if not cand_dest.is_dir():
                                    cwd_uncertain = True
                            except Exception:
                                cwd_uncertain = True
                        if not new_cwds and not any(c is not None for c in possible_cwds):
                            cwd_uncertain = True
                        possible_cwds.extend(new_cwds)
            elif head_c in ("popd", "pop-location"):
                cwd_uncertain = True

    return first_ask


class _PythonASTValidator(ast.NodeVisitor):
    def __init__(
        self,
        workspace_root: pathlib.Path | None = None,
        cwd_dir: pathlib.Path | None = None,
    ):
        self.decision: str | None = None
        self.reason: str = ""
        self.workspace_root = workspace_root
        self.cwd_dir = cwd_dir

    def set_decision(self, dec: str, reason: str) -> None:
        if self.decision == "deny":
            return
        self.decision = dec
        self.reason = reason

    def visit_Call(self, node: ast.Call) -> None:
        func_name = ""
        mod_name = ""

        if isinstance(node.func, ast.Attribute):
            func_name = node.func.attr
            if isinstance(node.func.value, ast.Name):
                mod_name = node.func.value.id
            elif isinstance(node.func.value, ast.Call):
                if (
                    isinstance(node.func.value.func, ast.Name)
                    and node.func.value.func.id == "__import__"
                    and node.func.value.args
                ):
                    resolved_mod = _eval_constant_str(node.func.value.args[0])
                    if resolved_mod:
                        mod_name = resolved_mod
                elif (
                    isinstance(node.func.value.func, ast.Attribute)
                    and node.func.value.func.attr == "import_module"
                    and node.func.value.args
                ):
                    resolved_mod = _eval_constant_str(node.func.value.args[0])
                    if resolved_mod:
                        mod_name = resolved_mod
        elif isinstance(node.func, ast.Name):
            func_name = node.func.id

        # D-1: shutil.rmtree
        if (mod_name == "shutil" or not mod_name) and func_name == "rmtree" and node.args:
            target = _eval_constant_str(node.args[0])
            if target and _is_dangerous_target(target, self.workspace_root, cwd_dir=self.cwd_dir):
                self.set_decision(
                    "deny", f"Python shutil.rmtree on protected path '{target}' denied"
                )
                return

        # D-1: os.remove / os.unlink / os.rmdir / os.removedirs
        if (
            (mod_name == "os" or not mod_name)
            and func_name in ("remove", "unlink", "rmdir", "removedirs")
            and node.args
        ):
            target = _eval_constant_str(node.args[0])
            if target and (
                _is_dangerous_target(target, self.workspace_root, cwd_dir=self.cwd_dir)
                or target in ("/etc/passwd",)
                or _is_secret_path(target, for_write=True)
            ):
                self.set_decision(
                    "deny", f"Python os.{func_name} on protected path '{target}' denied"
                )
                return

        # D-1, D-4 & D-5: pathlib Path methods
        if func_name in (
            "unlink",
            "rmdir",
            "read_text",
            "read_bytes",
            "write_text",
            "write_bytes",
            "open",
        ) and isinstance(node.func, ast.Attribute):
            call_obj = node.func.value
            if isinstance(call_obj, ast.Call) and call_obj.args:
                target = _eval_constant_str(call_obj.args[0])
                if func_name in ("write_text", "write_bytes"):
                    if target and _is_secret_path(target, for_write=True):
                        self.set_decision(
                            "deny", f"Python write on secret/env path '{target}' denied"
                        )
                        return
                elif func_name in ("read_text", "read_bytes", "open"):
                    if target and _is_secret_path(target, for_write=False):
                        self.set_decision("deny", f"Python read on secret path '{target}' denied")
                        return
                elif target and (
                    _is_dangerous_target(target, self.workspace_root, cwd_dir=self.cwd_dir)
                    or target in ("/etc/passwd",)
                ):
                    self.set_decision("deny", f"Pathlib deletion of system path '{target}' denied")
                    return

        # D-4 & D-5: open on secret/env path (positional or keyword file/mode)
        if func_name == "open":
            open_target: str | None = None
            if node.args:
                open_target = _eval_constant_str(node.args[0])
            mode_str: str | None = "r"
            if len(node.args) >= 2:
                mode_str = _eval_constant_str(node.args[1])
            for kw in node.keywords:
                if kw.arg == "file" and open_target is None:
                    open_target = _eval_constant_str(kw.value)
                elif kw.arg == "mode":
                    mode_str = _eval_constant_str(kw.value)
            is_write_mode = mode_str is None or any(ch in mode_str for ch in "wax+")
            if open_target and _is_secret_path(open_target, for_write=is_write_mode):
                self.set_decision("deny", f"Python open on secret path '{open_target}' denied")
                return

        # Subprocess / OS command execution
        is_exec_call = False
        if mod_name in ("os", "subprocess") and func_name in (
            "system",
            "popen",
            "run",
            "Popen",
            "call",
            "check_call",
            "check_output",
        ):
            is_exec_call = True
        elif func_name in ("system", "popen"):
            is_exec_call = True

        if is_exec_call and node.args:
            cmd_str = _eval_constant_str(node.args[0])
            if cmd_str:
                res = _check_command_rules(
                    cmd_str, workspace_root=self.workspace_root, cwd_dir=self.cwd_dir
                )
                if res:
                    self.set_decision(res[0], res[1])
                    return

        # D-3 & F-4: exec / eval / compile
        if func_name in ("exec", "eval", "compile"):
            if node.args:
                arg0 = node.args[0]
                resolved_code = _eval_constant_str(arg0)
                if resolved_code:
                    try:
                        inner_tree = ast.parse(resolved_code)
                        inner_val = _PythonASTValidator(
                            workspace_root=self.workspace_root, cwd_dir=self.cwd_dir
                        )
                        inner_val.visit(inner_tree)
                        if inner_val.decision:
                            self.set_decision(inner_val.decision, inner_val.reason)
                            return
                    except Exception:
                        res = _check_command_rules(
                            resolved_code,
                            workspace_root=self.workspace_root,
                            cwd_dir=self.cwd_dir,
                        )
                        if res:
                            self.set_decision(res[0], res[1])
                            return
                else:
                    self.set_decision(
                        "force_ask",
                        "Unresolvable dynamic code execution (eval/exec/compile) "
                        "requires confirmation",
                    )
                    return

        self.generic_visit(node)


def _validate_python_script(
    script: str,
    workspace_root: pathlib.Path | None = None,
    cwd_dir: pathlib.Path | None = None,
) -> tuple[str, str] | None:
    try:
        tree = ast.parse(script)
    except SyntaxError:
        return _check_command_rules(script, workspace_root=workspace_root, cwd_dir=cwd_dir)

    validator = _PythonASTValidator(workspace_root=workspace_root, cwd_dir=cwd_dir)
    validator.visit(tree)
    if validator.decision:
        return (validator.decision, validator.reason)
    return None


def _detect_test_suppression(content: str, rel_path: str) -> tuple[str, str] | None:
    basename = pathlib.Path(rel_path).name
    is_test_file = (
        rel_path.startswith("tests/")
        or "/tests/" in rel_path
        or rel_path.endswith("_test.py")
        or rel_path.startswith("test_")
        or "/test_" in rel_path
        or basename == "conftest.py"
    )

    if not is_test_file:
        return None

    if re.search(r"\bcollect_ignore\s*=", content):
        return ("force_ask", "Modification introduces collect_ignore in test configuration")

    if re.search(r"@(?:pytest\.mark\.|unittest\.)?(?:skip|xfail|skipif|skipIf)\b", content):
        return ("force_ask", "Modification introduces test skip or xfail decorator")

    if re.search(r"\b(?:pytest\.skip|unittest\.skip)\s*\(", content):
        return ("force_ask", "Modification introduces runtime test skip call")

    if re.search(r"\bpytestmark\b.*?\b(?:skip|xfail|skipif)\b", content, re.DOTALL):
        return ("force_ask", "Modification introduces module-level pytestmark skip/xfail")

    if re.search(
        r"\bpytest\.param\b.*?\bmarks\s*=.*?\b(?:skip|xfail|skipif)\b", content, re.DOTALL
    ):
        return ("force_ask", "Modification introduces pytest.param skip/xfail mark")

    try:
        tree = ast.parse(textwrap.dedent(content))
        for stmt in tree.body:
            if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call):
                func = stmt.value.func
                if isinstance(func, ast.Attribute) and func.attr in ("exit", "_exit"):
                    return ("force_ask", "Modification introduces module-level exit in test file")
                if isinstance(func, ast.Name) and func.id in ("exit", "quit"):
                    return ("force_ask", "Modification introduces module-level exit in test file")
    except Exception:
        pass

    return None


def _detect_python_comment_suppression(content: str, rel_path: str) -> tuple[str, str] | None:
    if not rel_path.lower().endswith(".py") or not content:
        return None
    try:
        for tok in tokenize.generate_tokens(io.StringIO(content).readline):
            if tok.type == tokenize.COMMENT:
                if re.match(r"^#\s*(?:(?:ruff|flake8)\s*:\s*)?noqa\b", tok.string, re.IGNORECASE):
                    return ("force_ask", "Modification introduces linter suppression comment")
                if re.match(r"^#\s*type:\s*ignore\b", tok.string, re.IGNORECASE):
                    return ("force_ask", "Modification introduces type-checker suppression comment")
    except (tokenize.TokenError, IndentationError, SyntaxError):
        pass
    return None


def _load_team_policy(
    ws: pathlib.Path | None,
) -> tuple[list[str] | None, list[str] | None, str]:
    """Return (deny_write_patterns, protected_patterns, problem).

    Patterns are None when a team.toml exists but can't be used. Callers must then
    ask rather than fall back to the defaults, or a broken file would silently drop
    the workspace's own protections.
    """
    if ws is None:
        return list(DEFAULT_DENY_WRITE), [], ""
    team_toml = ws / ".agents" / "team.toml"
    if not team_toml.is_file():
        return list(DEFAULT_DENY_WRITE), [], ""
    try:
        import tomllib  # Python 3.11+; imported here so older interpreters still get an answer

        data = tomllib.loads(team_toml.read_text(encoding="utf-8"))
    except Exception as exc:
        _log_debug(f"Failed to read team.toml: {type(exc).__name__}: {exc}")
        return None, None, f"team.toml could not be read ({type(exc).__name__})"
    deny = data.get("deny_write", DEFAULT_DENY_WRITE)
    if not isinstance(deny, list) or not all(isinstance(x, str) for x in deny):
        return None, None, "team.toml deny_write must be a list of strings"
    prot = data.get("protected", [])
    if not isinstance(prot, list) or not all(isinstance(x, str) for x in prot):
        return None, None, "team.toml protected must be a list of strings"
    return list(deny), list(prot), ""


def _load_harness_allow_paths(ws: pathlib.Path | None) -> list[str]:
    if ws is None:
        return []
    meta_file = ws / ".multiagent-kit" / "run-meta.json"
    if not meta_file.is_file() or meta_file.is_symlink():
        return []
    try:
        data = json.loads(meta_file.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("allow_paths"), list):
            return [str(x) for x in data["allow_paths"] if isinstance(x, str)]
    except Exception:
        return []
    return []


def _strip_leading_dot_slash(s: str) -> str:
    norm = s.replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    return norm.lstrip("/")


def _match_path_pattern(rel_path: str, pattern: str) -> bool:
    norm_rel = _strip_leading_dot_slash(rel_path)
    norm_pat = _strip_leading_dot_slash(pattern)
    if norm_pat.endswith("/**"):
        prefix = norm_pat[:-3]
        if norm_rel == prefix or norm_rel.startswith(prefix + "/"):
            return True
    pure = pathlib.PurePosixPath(norm_rel)
    if pure.match(norm_pat):
        return True
    if norm_pat.startswith("**/") and pure.match(norm_pat[3:]):
        return True
    return fnmatch.fnmatch(norm_rel, norm_pat)


def _extract_workspace_root(data: object) -> tuple[pathlib.Path | None, str | None]:
    """Return (workspace_root, error_reason). Unbound [] / None returns (None, None)."""
    if not isinstance(data, dict) or "workspacePaths" not in data:
        return None, None
    workspace_paths = data.get("workspacePaths")
    if workspace_paths is None or workspace_paths == []:
        return None, None
    if not isinstance(workspace_paths, list) or not isinstance(workspace_paths[0], str):
        return None, "Malformed workspacePaths in payload"
    raw_ws = workspace_paths[0].strip()
    if not raw_ws:
        return None, "Supplied workspacePaths[0] is blank"
    try:
        resolved = pathlib.Path(raw_ws).resolve()
    except Exception:
        return None, "Failed to resolve workspacePaths[0]"
    if not resolved.is_dir():
        return None, "Supplied workspacePaths[0] does not exist"
    return resolved, None


def _extract_protected_toml_tools(toml_text: str) -> dict[str, object] | None:
    try:
        parsed = tomllib.loads(toml_text)
    except Exception:
        return None
    tool_tbl = parsed.get("tool")
    if not isinstance(tool_tbl, dict):
        return {}
    return {
        k.lower(): v
        for k, v in tool_tbl.items()
        if isinstance(k, str) and k.lower() in ("ruff", "pytest", "mypy", "coverage")
    }


def _in_protected_pyproject_section(
    pyproject_path: pathlib.Path,
    old_target: str,
    new_content: str = "",
    *,
    is_whole_file_write: bool = False,
) -> bool:
    proposed_tools = _extract_protected_toml_tools(new_content) if is_whole_file_write else None
    if is_whole_file_write and proposed_tools:
        return True
    if not pyproject_path.is_file():
        if is_whole_file_write and proposed_tools is None and new_content.strip():
            return True
        return False
    try:
        existing = pyproject_path.read_text(encoding="utf-8")
    except Exception:
        return True
    existing_tools = _extract_protected_toml_tools(existing)
    if existing_tools is None:
        return True
    if is_whole_file_write:
        if proposed_tools is None:
            return True
        return bool(existing_tools) or bool(proposed_tools)
    if not old_target:
        return bool(existing_tools)
    positions = [m.start() for m in re.finditer(re.escape(old_target), existing)]
    if not positions:
        return bool(existing_tools)
    for replaced in (
        existing.replace(old_target, new_content, 1),
        existing.replace(old_target, new_content),
    ):
        after_tools = _extract_protected_toml_tools(replaced)
        if after_tools is None or after_tools != existing_tools:
            return True
    # Also catch comment/whitespace-only edits whose full span touches a protected table
    masked_existing = re.sub(
        r'"""[\s\S]*?"""|\'\'\'[\s\S]*?\'\'\'',
        lambda m: " " * len(m.group(0)),
        existing,
    )
    header_matches = list(re.finditer(r"^\s*\[\[?([^\]]+?)\]?\]", masked_existing, re.MULTILINE))
    for idx, hm in enumerate(header_matches):
        sec_norm = re.sub(r"[\s\"']", "", hm.group(1)).lower()
        if re.match(r"^tool\.(ruff|pytest|mypy|coverage)(?:\.|$)", sec_norm):
            sec_start = hm.start()
            sec_end = (
                header_matches[idx + 1].start() if idx + 1 < len(header_matches) else len(existing)
            )
            for pos in positions:
                span_end = pos + len(old_target)
                if pos < sec_end and span_end > sec_start:
                    return True
    return False


def _check_control_plane_or_outside_ws_write(
    raw_target: str,
    resolved_target: pathlib.Path,
    workspace_root: pathlib.Path | None,
) -> tuple[str, str] | None:
    norm_raw = _strip_leading_dot_slash(_strip_ntfs_ads(raw_target))
    norm_res = resolved_target.as_posix()
    res_parts_low = [p.lower() for p in resolved_target.parts]

    if (
        norm_raw == ".git"
        or norm_raw.startswith(".git/")
        or "/.git/" in f"/{norm_raw}/"
        or ".git" in res_parts_low
    ):
        return ("deny", f"Modifying Git internal directory '{raw_target}' denied")

    if (
        norm_raw == ".multiagent-kit"
        or norm_raw.startswith(".multiagent-kit/")
        or ".multiagent-kit" in res_parts_low
    ):
        return ("deny", f"Modifying harness run/audit directory '{raw_target}' denied")

    try:
        home_posix = pathlib.Path.home().resolve().as_posix().lower()
    except Exception:
        home_posix = ""

    norm_res_low = norm_res.lower()
    if home_posix:
        for denied_sub in (
            f"{home_posix}/.gemini/antigravity-cli",
            f"{home_posix}/.gemini/config",
            f"{home_posix}/.ssh",
        ):
            if norm_res_low == denied_sub or norm_res_low.startswith(denied_sub + "/"):
                return ("deny", f"Modifying host configuration path '{raw_target}' denied")

    if workspace_root is not None:
        try:
            rel_posix = resolved_target.relative_to(workspace_root).as_posix()
        except ValueError:
            if home_posix and norm_res_low.startswith(f"{home_posix}/.gemini/antigravity/brain/"):
                return None
            return (
                "force_ask",
                f"Modifying file outside workspace root ('{raw_target}') requires confirmation",
            )
        if rel_posix == ".agents" or rel_posix.startswith(".agents/"):
            return (
                "force_ask",
                f"Modifying .agents configuration or hooks ('{raw_target}') requires confirmation",
            )
    elif norm_raw == ".agents" or norm_raw.startswith(".agents/"):
        return (
            "force_ask",
            f"Modifying .agents configuration or hooks ('{raw_target}') requires confirmation",
        )
    return None


def evaluate_payload(data: object) -> dict[str, Any]:
    if not isinstance(data, dict):
        return {"decision": "ask", "reason": "Malformed payload: root is not a dictionary"}

    workspace_root, ws_err = _extract_workspace_root(data)

    def _finish(decision: str, reason: str = "", tool_label: str = "?") -> dict[str, Any]:
        if decision != "allow":
            _log_decision(workspace_root, tool_label, decision, reason)
            return {"decision": decision, "reason": reason}
        return {"decision": "allow", **({"reason": reason} if reason else {})}

    tool_call = data.get("toolCall")
    if not isinstance(tool_call, dict):
        return _finish("ask", "Malformed payload: missing toolCall object")

    tool_name = tool_call.get("name")
    args = tool_call.get("args")

    if not isinstance(tool_name, str) or not tool_name:
        return _finish("ask", "Malformed payload: toolCall name missing or invalid")
    if not isinstance(args, dict):
        return _finish("ask", "Malformed payload: toolCall args missing or invalid", tool_name)
    if ws_err is not None:
        return _finish("ask", ws_err, tool_name)

    base_dir = workspace_root or pathlib.Path.cwd().resolve()

    if tool_name in ("view_file", "read_file", "view_file_outline", "view_code_item"):
        path_key_map = {
            "view_file": "AbsolutePath",
            "read_file": "Path",
            "view_file_outline": "AbsolutePath",
            "view_code_item": "File",
        }
        path_key = path_key_map[tool_name]
        raw_path = args.get(path_key, "")
        if not isinstance(raw_path, str) or not raw_path:
            return _finish("ask", f"{tool_name} missing {path_key}", tool_name)
        cleaned_raw = _strip_ntfs_ads(raw_path)
        resolved_path = (
            (base_dir / cleaned_raw).resolve()
            if not pathlib.Path(cleaned_raw).is_absolute()
            else pathlib.Path(cleaned_raw).resolve()
        )
        if _is_secret_path(str(resolved_path)) or _is_secret_path(raw_path):
            return _finish("deny", f"Reading secret file '{raw_path}' denied", tool_name)
        return _finish("allow", tool_label=tool_name)

    if tool_name in ("grep_search", "find_by_name", "list_dir"):
        for k in ("SearchPath", "SearchDirectory", "DirectoryPath", "Path"):
            val = args.get(k)
            if isinstance(val, str) and val.strip():
                cleaned_v = _strip_ntfs_ads(val)
                res_v = (
                    (base_dir / cleaned_v).resolve()
                    if not pathlib.Path(cleaned_v).is_absolute()
                    else pathlib.Path(cleaned_v).resolve()
                )
                if _is_secret_path(str(res_v)) or _is_secret_path(val):
                    return _finish("deny", f"Accessing secret path '{val}' denied", tool_name)
        includes = args.get("Includes")
        if isinstance(includes, list):
            for inc in includes:
                if isinstance(inc, str) and _is_secret_path(inc):
                    return _finish("deny", f"Searching secret pattern '{inc}' denied", tool_name)
        return _finish("allow", tool_label=tool_name)

    if tool_name in (
        "write_to_file",
        "replace_file_content",
        "multi_replace_file_content",
        "write_file",
        "edit_file",
    ):
        is_cli_write = tool_name in (
            "write_to_file",
            "replace_file_content",
            "multi_replace_file_content",
        )
        path_key = "TargetFile" if is_cli_write else "Path"
        target_file = args.get(path_key, "")
        if not isinstance(target_file, str) or not target_file:
            return _finish("ask", f"{tool_name} missing {path_key}", tool_name)

        edit_pairs: list[tuple[str, str]] = []
        if tool_name == "multi_replace_file_content":
            chunks = args.get("ReplacementChunks")
            if not isinstance(chunks, list) or not chunks:
                return _finish(
                    "ask", "multi_replace_file_content missing ReplacementChunks", tool_name
                )
            for ch in chunks:
                if (
                    not isinstance(ch, dict)
                    or not isinstance(ch.get("TargetContent"), str)
                    or not isinstance(ch.get("ReplacementContent"), str)
                ):
                    return _finish(
                        "ask",
                        "multi_replace_file_content chunk missing TargetContent/ReplacementContent",
                        tool_name,
                    )
                edit_pairs.append((ch["TargetContent"], ch["ReplacementContent"]))
        else:
            req_content_key = {
                "write_to_file": "CodeContent",
                "replace_file_content": "ReplacementContent",
                "write_file": "Content",
                "edit_file": "Replacement",
            }[tool_name]
            if not isinstance(args.get(req_content_key), str):
                return _finish("ask", f"{tool_name} missing string {req_content_key}", tool_name)
            is_replace_tool = tool_name in ("replace_file_content", "edit_file")
            old_key = "TargetContent" if is_cli_write else "Target"
            if is_replace_tool and not isinstance(args.get(old_key), str):
                return _finish("ask", f"{tool_name} missing string {old_key}", tool_name)
            raw_old = args.get(old_key, "")
            edit_pairs.append((raw_old if isinstance(raw_old, str) else "", args[req_content_key]))

        cleaned_target_str = _strip_ntfs_ads(target_file)
        resolved_target = (
            (base_dir / cleaned_target_str).resolve()
            if not pathlib.Path(cleaned_target_str).is_absolute()
            else pathlib.Path(cleaned_target_str).resolve()
        )

        try:
            rel_target = resolved_target.relative_to(base_dir).as_posix()
        except ValueError:
            rel_target = resolved_target.as_posix()

        basename = resolved_target.name

        # D-4 & D-5: Secret / env file writes (blocks ALL .env* including templates)
        if (
            _is_secret_path(rel_target, for_write=True)
            or _is_secret_path(target_file, for_write=True)
            or _is_secret_path(str(resolved_target), for_write=True)
        ):
            return _finish(
                "deny",
                f"Modifying secret or environment file '{target_file}' denied",
                tool_name,
            )

        # Hard control-plane denials (.git, .multiagent-kit, host config) run first;
        # workspace/.agents force_ask runs after repository deny_write so explicit deny wins.
        cp_check = _check_control_plane_or_outside_ws_write(
            target_file, resolved_target, workspace_root
        )
        if cp_check is not None and cp_check[0] == "deny":
            return _finish(cp_check[0], cp_check[1], tool_name)

        # D-6: Protected writes
        deny_write_patterns, protected_patterns, config_problem = _load_team_policy(workspace_root)
        if deny_write_patterns is None or protected_patterns is None:
            return _finish("ask", f"Protected paths unknown: {config_problem}", tool_name)
        for pat in deny_write_patterns:
            if _match_path_pattern(rel_target, pat) or _match_path_pattern(target_file, pat):
                return _finish(
                    "deny",
                    f"Modifying protected path '{target_file}' denied by repository configuration",
                    tool_name,
                )

        if cp_check is not None:
            return _finish(cp_check[0], cp_check[1], tool_name)

        if resolved_target.exists():
            allow_paths = _load_harness_allow_paths(workspace_root)
            is_exempted = any(
                _match_path_pattern(rel_target, ap) or _match_path_pattern(target_file, ap)
                for ap in allow_paths
            )
            if not is_exempted:
                for pat in protected_patterns:
                    if _match_path_pattern(rel_target, pat) or _match_path_pattern(
                        target_file, pat
                    ):
                        return _finish(
                            "force_ask",
                            f"Modifying pre-existing protected file '{target_file}' "
                            "requires confirmation",
                            tool_name,
                        )

        # F-2: CI & Tooling config
        if rel_target.startswith(".github/") or target_file.startswith(".github/"):
            return _finish(
                "force_ask", "Modification of CI workflow requires confirmation", tool_name
            )

        if basename in (
            "setup.cfg",
            "tox.ini",
            "pytest.ini",
            "ruff.toml",
            ".ruff.toml",
            "mypy.ini",
        ):
            return _finish(
                "force_ask",
                f"Modification of tooling config '{basename}' requires confirmation",
                tool_name,
            )

        if basename == "conftest.py":
            return _finish(
                "force_ask",
                "Modification of pytest root conftest.py requires confirmation",
                tool_name,
            )

        is_whole_write = tool_name in ("write_to_file", "write_file")
        for old_target, content in edit_pairs:
            if basename == "pyproject.toml":
                target_text = old_target + "\n" + content
                if re.search(
                    r"\[tool\.(ruff|pytest|mypy|coverage)",
                    target_text,
                    re.IGNORECASE,
                ) or _in_protected_pyproject_section(
                    resolved_target,
                    old_target,
                    content,
                    is_whole_file_write=is_whole_write,
                ):
                    return _finish(
                        "force_ask",
                        "Modification of test/lint sections in pyproject.toml "
                        "requires confirmation",
                        tool_name,
                    )

            # F-3: Suppressing tests and linter/type comments
            suppression = _detect_test_suppression(content, rel_target)
            if suppression:
                return _finish(suppression[0], suppression[1], tool_name)

            comment_suppression = _detect_python_comment_suppression(content, rel_target)
            if comment_suppression:
                return _finish(comment_suppression[0], comment_suppression[1], tool_name)

        return _finish("allow", tool_label=tool_name)

    if tool_name == "run_command":
        command_line = args.get("CommandLine", "")
        if not command_line or (isinstance(command_line, str) and not command_line.strip()):
            return _finish("ask", "run_command missing CommandLine", tool_name)

        cwd_dir: pathlib.Path | None = workspace_root
        raw_cwd = args.get("Cwd")
        if raw_cwd is not None and not isinstance(raw_cwd, str):
            return _finish("ask", "Malformed non-string Cwd in run_command", tool_name)
        if isinstance(raw_cwd, str) and raw_cwd.strip():
            try:
                cand_cwd = pathlib.Path(raw_cwd.strip())
                cwd_dir = (
                    cand_cwd.resolve()
                    if cand_cwd.is_absolute()
                    else (base_dir / cand_cwd).resolve()
                )
            except Exception:
                return _finish("ask", "Failed to resolve run_command Cwd", tool_name)

        pending_ask: tuple[str, str] | None = None

        # 1. Direct rule checks
        cmd_result = _check_command_rules(
            command_line, workspace_root=workspace_root, cwd_dir=cwd_dir
        )
        if cmd_result:
            if cmd_result[0] == "deny":
                return _finish("deny", cmd_result[1], tool_name)
            pending_ask = cmd_result

        # 2. PowerShell encoded commands (deny takes precedence over pending force_ask)
        for decoded in _extract_powershell_encoded_commands(command_line):
            dec_result = _check_command_rules(
                decoded, workspace_root=workspace_root, cwd_dir=cwd_dir
            )
            if dec_result:
                reason = f"Decoded PowerShell command: {dec_result[1]}"
                if dec_result[0] == "deny":
                    return _finish("deny", reason, tool_name)
                if pending_ask is None:
                    pending_ask = (dec_result[0], reason)

        # 3. Python inline scripts (deny takes precedence over pending force_ask)
        for script in _extract_python_inline_scripts(command_line):
            py_result = _validate_python_script(
                script, workspace_root=workspace_root, cwd_dir=cwd_dir
            )
            if py_result:
                reason = f"Python inline script: {py_result[1]}"
                if py_result[0] == "deny":
                    return _finish("deny", reason, tool_name)
                if pending_ask is None:
                    pending_ask = (py_result[0], reason)

        if pending_ask is not None:
            return _finish(pending_ask[0], pending_ask[1], tool_name)

        return _finish("allow", tool_label=tool_name)

    return _finish(
        "allow",
        f"tool '{tool_name}' is not covered by the guard",
        tool_name,
    )


def _tool_name(payload: object) -> str:
    if isinstance(payload, dict):
        call = payload.get("toolCall")
        if isinstance(call, dict):
            name = call.get("name")
            if isinstance(name, str):
                return name
    return "?"


def main() -> None:
    payload: object = None
    try:
        # Strict UTF-8 decoding with BOM support so malformed bytes trigger the ask handler
        stdin_buffer = getattr(sys.stdin, "buffer", None)
        if stdin_buffer is not None:
            raw_input = stdin_buffer.read().decode("utf-8-sig")
        else:
            raw_input = sys.stdin.read().lstrip("\ufeff")
        if not raw_input.strip():
            result = {"decision": "ask", "reason": "Empty payload received"}
        else:
            payload = json.loads(raw_input)
            result = evaluate_payload(payload)
    except Exception as exc:
        result = {"decision": "ask", "reason": f"Guardrail evaluation error ({type(exc).__name__})"}
        ws_root, _ = _extract_workspace_root(payload)
        _log_decision(ws_root, _tool_name(payload), result["decision"], result["reason"])
    _log_debug(
        json.dumps(
            {
                "tool": _tool_name(payload),
                "decision": result["decision"],
                "reason": result.get("reason", ""),
            }
        )
    )
    print(json.dumps(result))


if __name__ == "__main__":
    main()
