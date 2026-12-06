"""Documentation Integrity and Ground-Truth Checker.

Verifies:
1. Relative link and anchor integrity (all relative links and anchors must resolve).
2. Prohibits file:/// URLs and absolute machine paths.
3. Prohibits unevidenced marketing claims and banned words from R5 (outside code spans/blocks).
4. Prohibits hardcoded test counts (e.g., '179 tests', '182/182 passing', '39 passed').
5. Skips text inside <!-- docs-check: historical --> ... <!-- /docs-check --> blocks.
6. Fails closed on missing roots, empty folders, and unclosed markers/fences.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
import urllib.parse
from dataclasses import dataclass
from pathlib import Path


@dataclass
class DocViolation:
    file_path: Path
    line_number: int
    rule: str
    detail: str

    def format(self, root: Path) -> str:
        try:
            rel = self.file_path.relative_to(root).as_posix()
        except ValueError:
            rel = self.file_path.as_posix()
        return f"{rel}:{self.line_number}: {self.rule}: {self.detail}"


# Banned words and claims from R5
BANNED_WORD_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bproduction-ready\b", re.IGNORECASE), "production-ready"),
    (re.compile(r"\bproduction-grade\b", re.IGNORECASE), "production-grade"),
    (re.compile(r"\benterprise-grade\b", re.IGNORECASE), "enterprise-grade"),
    (re.compile(r"\bGrade\s+A\+\b|\bA\+(?!\+)", re.IGNORECASE), "A+"),
    (re.compile(r"\b100%", re.IGNORECASE), "100%"),
    (re.compile(r"\bfully\s+verified\b", re.IGNORECASE), "fully verified"),
    (re.compile(r"\bbulletproof\b", re.IGNORECASE), "bulletproof"),
    (re.compile(r"\bguaranteed\b", re.IGNORECASE), "guaranteed"),
    (re.compile(r"\btamper-proof\b", re.IGNORECASE), "tamper-proof"),
    (re.compile(r"\bkernel-level\b", re.IGNORECASE), "kernel-level"),
    (re.compile(r"\bmilitary-grade\b", re.IGNORECASE), "military-grade"),
    (re.compile(r"\bzero-[a-zA-Z0-9_-]+\b", re.IGNORECASE), "zero-*"),
    (re.compile(r"\bseamless\b", re.IGNORECASE), "seamless"),
    (re.compile(r"\bmathematical\s+determinism\b", re.IGNORECASE), "mathematical determinism"),
]

# Claims of specific test counts
TEST_COUNT_PATTERNS: list[re.Pattern[str]] = [
    re.compile(
        r"\b\d+\s+(?:passing\s+|automated\s+|unit\s+|comprehensive\s+|async\s+)?tests?\b",
        re.IGNORECASE,
    ),
    re.compile(r"\b\d+/\d+\s+passing\b", re.IGNORECASE),
    re.compile(r"\b\d+\s+tests?\s+passing\b", re.IGNORECASE),
    re.compile(r"\b\d+\s+passed\b", re.IGNORECASE),
]

INLINE_LINK_PATTERN = re.compile(r"\[.*?\]\((.*?)\)")
REF_LINK_PATTERN = re.compile(r"^[ ]{0,3}\[[^\]]+\]:\s*(\S+)")
INLINE_CODE_PATTERN = re.compile(r"(`+)(.*?)\1")


def heading_to_slug(heading_text: str) -> str:
    """Converts a markdown heading text into GitHub-style anchor slug."""
    # Remove markdown link markup if present [text](target) -> text
    text = re.sub(r"\[(.*?)\]\(.*?\)", r"\1", heading_text)
    # Remove formatting characters like backticks, asterisks, underscores
    text = re.sub(r"[`*_~]", "", text)
    text = text.lower().strip()
    # Remove punctuation except whitespace and hyphens
    text = re.sub(r"[^\w\s-]", "", text)
    # Replace spaces with hyphens
    text = re.sub(r"\s+", "-", text)
    return text


def extract_anchors_from_file(target_file: Path) -> set[str]:
    """Extracts all anchor slugs and HTML anchor names/IDs from a markdown file."""
    if not target_file.exists() or target_file.is_dir():
        return set()

    anchors: set[str] = set()
    try:
        content = target_file.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return set()

    for line in content.splitlines():
        line_stripped = line.strip()
        # Headings
        if line_stripped.startswith("#"):
            match = re.match(r"^#{1,6}\s+(.*?)(?:\s+#+)?$", line_stripped)
            if match:
                heading_text = match.group(1)
                # Check for explicit anchor {#anchor-id}
                explicit_match = re.search(r"\{#([\w-]+)\}", heading_text)
                if explicit_match:
                    anchors.add(explicit_match.group(1).lower())
                    heading_text = heading_text[: explicit_match.start()].strip()
                slug = heading_to_slug(heading_text)
                if slug:
                    anchors.add(slug)

        # HTML anchors <a name="..."> or <a id="...">
        for a_match in re.finditer(r'<a\s+[^>]*(?:id|name)=["\'](.*?)["\']', line, re.IGNORECASE):
            anchors.add(a_match.group(1).lower())

    return anchors


def strip_inline_code(line: str) -> str:
    """Replaces inline code spans with whitespace to preserve text outside backticks."""
    return INLINE_CODE_PATTERN.sub(lambda m: " " * len(m.group(0)), line)


def check_target(
    raw_target: str,
    doc_path: Path,
    line_number: int,
    anchor_cache: dict[Path, set[str]],
) -> list[DocViolation]:
    """Validates a link or reference target according to link rules."""
    violations: list[DocViolation] = []
    # Strip optional link title: [text](path "title")
    target = raw_target.split()[0].strip("\"'")

    # Skip allowed web protocols and mailto
    if target.startswith(("http://", "https://", "mailto:")):
        return violations

    # Check forbidden file:/// URLs
    if target.startswith("file://"):
        violations.append(
            DocViolation(
                file_path=doc_path,
                line_number=line_number,
                rule="file-url",
                detail=f"file:/// links are forbidden: '{target}'",
            )
        )
        return violations

    # Check forbidden absolute machine paths
    if re.match(r"^[a-zA-Z]:[/\\]", target) or target.startswith("/"):
        violations.append(
            DocViolation(
                file_path=doc_path,
                line_number=line_number,
                rule="absolute-path",
                detail=f"absolute machine paths are forbidden: '{target}'",
            )
        )
        return violations

    # Parse path and optional anchor
    if "#" in target:
        path_part, anchor_part = target.split("#", 1)
        clean_path = path_part.strip()
        anchor = anchor_part.strip()
    else:
        clean_path = target
        anchor = None

    # Resolve target file relative to the linking file's directory only
    target_file: Path | None = None
    if not clean_path:
        target_file = doc_path
    else:
        cand_doc = (doc_path.parent / clean_path).resolve()
        if cand_doc.exists():
            target_file = cand_doc
        else:
            violations.append(
                DocViolation(
                    file_path=doc_path,
                    line_number=line_number,
                    rule="broken-link",
                    detail=f"target does not exist: '{target}'",
                )
            )
            return violations

    # If anchor is present, verify anchor resolves
    if anchor and target_file and target_file.suffix.lower() == ".md":
        if target_file not in anchor_cache:
            anchor_cache[target_file] = extract_anchors_from_file(target_file)
        available_anchors = anchor_cache[target_file]

        unquoted = urllib.parse.unquote(anchor).lower()
        clean_anchor = anchor.lower()
        if clean_anchor not in available_anchors and unquoted not in available_anchors:
            violations.append(
                DocViolation(
                    file_path=doc_path,
                    line_number=line_number,
                    rule="broken-anchor",
                    detail=f"anchor '#{anchor}' not found in '{target_file.name}'",
                )
            )

    return violations


def check_file(
    doc_path: Path,
    anchor_cache: dict[Path, set[str]],
) -> list[DocViolation]:
    """Scans a single markdown file for documentation rule violations."""
    violations: list[DocViolation] = []

    try:
        content = doc_path.read_text(encoding="utf-8", errors="replace")
    except OSError as err:
        return [DocViolation(doc_path, 1, "read-error", str(err))]

    open_historical_line: int | None = None
    open_fence_line: int | None = None

    lines = content.splitlines()

    for idx, line in enumerate(lines, start=1):
        # Check historical block markers
        if "<!-- docs-check: historical -->" in line:
            open_historical_line = idx
        if open_historical_line is not None:
            if "<!-- /docs-check -->" in line:
                open_historical_line = None
            continue

        # Check fenced code block toggles (``` or ~~~)
        stripped = line.strip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            if open_fence_line is None:
                open_fence_line = idx
            else:
                open_fence_line = None
            continue

        if open_fence_line is not None:
            continue

        # Text outside fenced code: strip inline code spans for banned words / test counts
        text_without_code = strip_inline_code(line)

        # 1. Banned words check
        for pattern, word_name in BANNED_WORD_PATTERNS:
            match = pattern.search(text_without_code)
            if match:
                matched_val = match.group(0)
                violations.append(
                    DocViolation(
                        file_path=doc_path,
                        line_number=idx,
                        rule="banned-word",
                        detail=f"unevidenced claim '{matched_val}' (rule: {word_name})",
                    )
                )

        # 2. Hardcoded test counts check
        for pattern in TEST_COUNT_PATTERNS:
            match = pattern.search(text_without_code)
            if match:
                matched_val = match.group(0)
                violations.append(
                    DocViolation(
                        file_path=doc_path,
                        line_number=idx,
                        rule="test-count",
                        detail=f"hardcoded test count '{matched_val}'",
                    )
                )

        # 3. Inline / image links check: [text](target) and ![alt](target)
        for match in INLINE_LINK_PATTERN.finditer(line):
            raw_target = match.group(1).strip()
            if raw_target:
                violations.extend(check_target(raw_target, doc_path, idx, anchor_cache))

        # 4. Reference-style definitions: [ref]: path
        ref_match = REF_LINK_PATTERN.match(line)
        if ref_match:
            raw_ref_target = ref_match.group(1).strip()
            if raw_ref_target:
                violations.extend(check_target(raw_ref_target, doc_path, idx, anchor_cache))

    # Fail closed on unclosed historical blocks or unclosed code fences
    if open_historical_line is not None:
        violations.append(
            DocViolation(
                file_path=doc_path,
                line_number=open_historical_line,
                rule="unclosed-historical-block",
                detail="unclosed historical block marker <!-- docs-check: historical -->",
            )
        )

    if open_fence_line is not None:
        violations.append(
            DocViolation(
                file_path=doc_path,
                line_number=open_fence_line,
                rule="unclosed-code-fence",
                detail="unclosed code fence",
            )
        )

    return violations


def find_markdown_files(root: Path | None, workspace_root: Path) -> list[Path]:
    """Finds markdown files to scan based on root and workspace boundaries."""
    # If no root specified, scan tracked markdown files in workspace_root (repository mode)
    if root is None:
        tracked: list[Path] = []
        try:
            cmd = ["git", "ls-files", "*.md"]
            output = subprocess.check_output(
                cmd,
                cwd=workspace_root,
                text=True,
                stderr=subprocess.PIPE,
                timeout=60,
            )
            for line in output.splitlines():
                p = (workspace_root / line.strip()).resolve()
                if p.exists() and p.is_file():
                    tracked.append(p)
        except (subprocess.SubprocessError, FileNotFoundError) as err:
            sys.stderr.write(
                f"Warning: 'git ls-files' failed in repository mode ({err}); "
                "falling back to directory scan.\n"
            )
            tracked = list(workspace_root.rglob("*.md"))

        filtered = []
        for p in tracked:
            rel = p.relative_to(workspace_root).as_posix()
            if (
                rel.startswith("legacy/")
                or rel.startswith("docs/remediation/")
                or rel.startswith("tests/fixtures/docs_check/")
                or rel.startswith(".git/")
                or rel.startswith(".venv/")
            ):
                continue
            filtered.append(p)
        return sorted(filtered)

    # Specific root directory scan
    files: list[Path] = []
    for p in root.rglob("*.md"):
        rel = p.as_posix()
        if "/.git/" in rel or "/.venv/" in rel or "/legacy/" in rel or "/docs/remediation/" in rel:
            continue
        files.append(p.resolve())
    return sorted(files)


def run_verification(
    root: Path | None,
    workspace_root: Path,
) -> tuple[list[DocViolation], list[Path]]:
    """Runs documentation verification over all discovered markdown files."""
    files = find_markdown_files(root, workspace_root)
    anchor_cache: dict[Path, set[str]] = {}
    all_violations: list[DocViolation] = []

    for file_path in files:
        all_violations.extend(check_file(file_path, anchor_cache))

    return all_violations, files


def run_docs_check(root: Path | None = None, repo: Path | None = None) -> int:
    default_repo = Path.cwd().resolve()
    workspace_root = repo.resolve() if repo is not None else default_repo

    if repo is not None and (not workspace_root.exists() or not workspace_root.is_dir()):
        sys.stderr.write(
            "Error: repository directory does not exist or is not a directory: "
            f"'{workspace_root}'\n"
        )
        return 2

    scan_root: Path | None = None
    if root is not None:
        scan_root = root.resolve()
        if not scan_root.exists() or not scan_root.is_dir():
            sys.stderr.write(
                f"Error: root directory does not exist or is not a directory: '{scan_root}'\n"
            )
            return 2

    violations, files = run_verification(scan_root, workspace_root)

    if not files:
        target_name = scan_root if scan_root else workspace_root
        sys.stderr.write(f"Error: no markdown files found to check in '{target_name}'.\n")
        return 2

    display_root = scan_root if scan_root else workspace_root
    if violations:
        for v in violations:
            print(v.format(display_root))
        return 1

    print(f"[PASS] {len(files)} files checked, 0 violations.")
    return 0


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Documentation Integrity and Ground-Truth Checker")
    parser.add_argument(
        "--root",
        type=Path,
        default=None,
        help="Root directory to scan as a directory tree",
    )
    parser.add_argument(
        "--repo",
        type=Path,
        default=None,
        help="Repository root to scan in repository mode (tracked files only)",
    )
    args = parser.parse_args(argv)
    sys.exit(run_docs_check(root=args.root, repo=args.repo))


if __name__ == "__main__":
    main()
