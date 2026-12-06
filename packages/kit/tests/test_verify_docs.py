"""Tests for documentation integrity checker (multiagent-kit docs check)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
FIXTURES_DIR = REPO_ROOT / "tests" / "fixtures" / "docs_check"

R5_BANNED_WORDS = [
    "production-ready",
    "production-grade",
    "enterprise-grade",
    "A+",
    "100%",
    "fully verified",
    "bulletproof",
    "guaranteed",
    "tamper-proof",
    "kernel-level",
    "military-grade",
    "zero-bloat",
    "seamless",
    "mathematical determinism",
]


def run_verify_docs(*args: str) -> subprocess.CompletedProcess[str]:
    cmd = [sys.executable, "-m", "multiagent_kit.cli", "docs", "check", *args]
    return subprocess.run(cmd, capture_output=True, text=True, cwd=REPO_ROOT)


def test_clean_fixture_passes():
    """Clean fixture directory passes without violations."""
    clean_dir = FIXTURES_DIR / "clean"
    res = run_verify_docs("--root", str(clean_dir))
    err_msg = f"Expected 0, got {res.returncode}. Output:\n{res.stdout}\n{res.stderr}"
    assert res.returncode == 0, err_msg
    assert "broken" not in res.stdout.lower()
    assert "error" not in res.stdout.lower()


@pytest.mark.parametrize("word", R5_BANNED_WORDS)
def test_banned_word_detected(tmp_path: Path, word: str):
    """Each banned word from R5 is reported under the 'banned-word' rule."""
    sample = tmp_path / f"test_{word.replace('*', 'wildcard').replace('+', 'plus')}.md"
    if word == "100%":
        content = "We have 100% test coverage and it is 100%."
    elif word == "A+":
        content = "This receives an A+ rating."
    else:
        content = f"This architecture is {word} in operation."
    sample.write_text(content, encoding="utf-8")

    res = run_verify_docs("--root", str(tmp_path))
    assert res.returncode == 1, f"Expected 1 for '{word}'. Output:\n{res.stdout}"
    assert "banned-word" in res.stdout
    assert word.lower() in res.stdout.lower() or "zero-*" in res.stdout.lower()


def test_broken_relative_link(tmp_path: Path):
    """Rule: broken-link is reported when relative target does not exist."""
    sample = tmp_path / "broken.md"
    sample.write_text("Here is a [broken link](does_not_exist.md).", encoding="utf-8")
    res = run_verify_docs("--root", str(tmp_path))
    assert res.returncode == 1
    assert "broken-link" in res.stdout


def test_relative_link_no_repo_root_fallback(tmp_path: Path):
    """Relative links must resolve against the file's directory, not repo root."""
    sub = tmp_path / "sub"
    sub.mkdir()
    sample = sub / "doc.md"
    # Even if AGENTS.md exists at repo root, sub/AGENTS.md does not
    sample.write_text("See [agents](AGENTS.md).", encoding="utf-8")
    res = run_verify_docs("--root", str(tmp_path))
    assert res.returncode == 1
    assert "broken-link" in res.stdout


def test_broken_anchor(tmp_path: Path):
    """Rule: broken-anchor is reported when anchor does not exist."""
    sample = tmp_path / "anchor.md"
    sample.write_text("# Title\n\nSee [here](#missing-anchor).", encoding="utf-8")
    res = run_verify_docs("--root", str(tmp_path))
    assert res.returncode == 1
    assert "broken-anchor" in res.stdout


def test_file_url(tmp_path: Path):
    """Rule: file-url is reported for file:/// links."""
    sample = tmp_path / "file_url.md"
    sample.write_text("See [local](file:///C:/test.txt).", encoding="utf-8")
    res = run_verify_docs("--root", str(tmp_path))
    assert res.returncode == 1
    assert "file-url" in res.stdout


def test_absolute_path_drive(tmp_path: Path):
    """Rule: absolute-path is reported for Windows drive paths."""
    sample = tmp_path / "abs_win.md"
    sample.write_text("See [local](C:/path/file.txt).", encoding="utf-8")
    res = run_verify_docs("--root", str(tmp_path))
    assert res.returncode == 1
    assert "absolute-path" in res.stdout


def test_absolute_path_slash(tmp_path: Path):
    """Rule: absolute-path is reported for leading slash paths."""
    sample = tmp_path / "abs_slash.md"
    sample.write_text("See [posix](/etc/passwd).", encoding="utf-8")
    res = run_verify_docs("--root", str(tmp_path))
    assert res.returncode == 1
    assert "absolute-path" in res.stdout


def test_broken_image_link(tmp_path: Path):
    """Rule: broken-link is reported for missing image targets."""
    sample = tmp_path / "image.md"
    sample.write_text("![Diagram](missing_image.png)", encoding="utf-8")
    res = run_verify_docs("--root", str(tmp_path))
    assert res.returncode == 1
    assert "broken-link" in res.stdout


def test_broken_reference_link(tmp_path: Path):
    """Rule: broken-link is reported for missing reference-style link targets."""
    sample = tmp_path / "ref.md"
    sample.write_text("[ref]: missing_target.md\n\nSee [link][ref].", encoding="utf-8")
    res = run_verify_docs("--root", str(tmp_path))
    assert res.returncode == 1
    assert "broken-link" in res.stdout


def test_hardcoded_test_count_n_tests(tmp_path: Path):
    """Rule: test-count is reported for 'N tests'."""
    sample = tmp_path / "count1.md"
    sample.write_text("We have 179 tests in the suite.", encoding="utf-8")
    res = run_verify_docs("--root", str(tmp_path))
    assert res.returncode == 1
    assert "test-count" in res.stdout


def test_hardcoded_test_count_n_of_n_passing(tmp_path: Path):
    """Rule: test-count is reported for 'N/N passing'."""
    sample = tmp_path / "count2.md"
    sample.write_text("Results: 182/182 passing.", encoding="utf-8")
    res = run_verify_docs("--root", str(tmp_path))
    assert res.returncode == 1
    assert "test-count" in res.stdout


def test_hardcoded_test_count_n_passed(tmp_path: Path):
    """Rule: test-count is reported for pytest-style 'N passed'."""
    sample = tmp_path / "count3.md"
    sample.write_text("Output shows 39 passed in 1.05s.", encoding="utf-8")
    res = run_verify_docs("--root", str(tmp_path))
    assert res.returncode == 1
    assert "test-count" in res.stdout


def test_missing_root_exits_2():
    """F1: A non-existent --root prints error to stderr and exits 2."""
    res = run_verify_docs("--root", "path/that/does/not/exist")
    assert res.returncode == 2
    assert "does not exist" in res.stderr.lower() or "error" in res.stderr.lower()


def test_empty_folder_exits_2(tmp_path: Path):
    """F1: A folder containing zero Markdown files prints message and exits 2."""
    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    res = run_verify_docs("--root", str(empty_dir))
    assert res.returncode == 2
    combined = (res.stdout + res.stderr).lower()
    assert "no markdown files" in combined or "0 files" in combined or "error" in combined


def test_unclosed_historical_block(tmp_path: Path):
    """F1: Unclosed historical block reports 'unclosed-historical-block' and exits 1."""
    sample = tmp_path / "unclosed_hist.md"
    sample.write_text(
        "# Header\n\n<!-- docs-check: historical -->\nUnclosed historical content\n",
        encoding="utf-8",
    )
    res = run_verify_docs("--root", str(tmp_path))
    assert res.returncode == 1
    assert "unclosed-historical-block" in res.stdout


def test_unclosed_code_fence(tmp_path: Path):
    """F1: Unclosed code fence reports 'unclosed-code-fence' and exits 1."""
    sample = tmp_path / "unclosed_fence.md"
    sample.write_text(
        "# Header\n\n```python\ndef foo(): pass\n",
        encoding="utf-8",
    )
    res = run_verify_docs("--root", str(tmp_path))
    assert res.returncode == 1
    assert "unclosed-code-fence" in res.stdout


def test_historical_block_is_skipped(tmp_path: Path):
    """Closed historical comment blocks <!-- docs-check: historical --> are skipped."""
    sample = tmp_path / "historical_sample.md"
    sample.write_text(
        "# Title\n\n"
        "<!-- docs-check: historical -->\n"
        "Legacy claims: production-ready, 182 passing tests, and [broken](missing.md).\n"
        "<!-- /docs-check -->\n",
        encoding="utf-8",
    )
    res = run_verify_docs("--root", str(tmp_path))
    err_msg = f"Expected 0, got {res.returncode}. Output:\n{res.stdout}\n{res.stderr}"
    assert res.returncode == 0, err_msg


def test_banned_words_in_code_span_not_flagged(tmp_path: Path):
    """Banned words inside code spans or code blocks are mentions, not claims."""
    sample = tmp_path / "mentions_sample.md"
    sample.write_text(
        "# Title\n\n"
        "We disallow `production-ready` and `zero-bloat`.\n\n"
        "```text\n"
        "bulletproof enterprise-grade 179 tests\n"
        "```\n",
        encoding="utf-8",
    )
    res = run_verify_docs("--root", str(tmp_path))
    err_msg = f"Expected 0, got {res.returncode}. Output:\n{res.stdout}\n{res.stderr}"
    assert res.returncode == 0, err_msg


def test_repository_mode_with_temp_repo(tmp_path: Path):
    """F3: Repository mode scans tracked files, ignoring legacy/, docs/remediation/,

    tests/fixtures/docs_check/, and untracked files.
    """
    repo_dir = tmp_path / "test_repo"
    repo_dir.mkdir()

    # Initialize git repo
    subprocess.run(["git", "init"], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.name", "TestUser"], cwd=repo_dir, check=True, capture_output=True
    )
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"],
        cwd=repo_dir,
        check=True,
        capture_output=True,
    )

    # 1. Clean tracked doc
    clean_doc = repo_dir / "README.md"
    clean_doc.write_text("# Clean Readme\n\nValid document.", encoding="utf-8")

    # 2. Tracked docs with violations under excluded directories
    legacy_dir = repo_dir / "legacy"
    legacy_dir.mkdir(parents=True)
    (legacy_dir / "old.md").write_text("production-ready 182 passing tests", encoding="utf-8")

    remed_dir = repo_dir / "docs" / "remediation"
    remed_dir.mkdir(parents=True)
    (remed_dir / "plan.md").write_text("bulletproof system", encoding="utf-8")

    fixtures_dir = repo_dir / "tests" / "fixtures" / "docs_check"
    fixtures_dir.mkdir(parents=True)
    (fixtures_dir / "bad.md").write_text("zero-bloat enterprise-grade", encoding="utf-8")

    # Add and commit all of the above
    subprocess.run(["git", "add", "."], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "Initial commit"], cwd=repo_dir, check=True, capture_output=True
    )

    # 3. Untracked doc with violations (must be ignored)
    untracked_doc = repo_dir / "scratch.md"
    untracked_doc.write_text("production-ready untracked doc", encoding="utf-8")

    # With only clean doc and excluded docs tracked, checker should pass
    res_pass = run_verify_docs("--repo", str(repo_dir))
    assert res_pass.returncode == 0, f"Expected pass, got:\n{res_pass.stdout}\n{res_pass.stderr}"

    # 4. Now add a tracked doc with a violation outside exclusions -> must fail
    bad_tracked = repo_dir / "docs" / "bad_guide.md"
    bad_tracked.write_text("This guide is production-ready.", encoding="utf-8")
    subprocess.run(
        ["git", "add", "docs/bad_guide.md"], cwd=repo_dir, check=True, capture_output=True
    )
    subprocess.run(
        ["git", "commit", "-m", "Add bad doc"], cwd=repo_dir, check=True, capture_output=True
    )

    res_fail = run_verify_docs("--repo", str(repo_dir))
    assert res_fail.returncode == 1
    assert "bad_guide.md" in res_fail.stdout
    assert "banned-word" in res_fail.stdout
