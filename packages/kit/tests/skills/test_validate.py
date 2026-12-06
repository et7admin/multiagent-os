"""Unit tests for the skill validator in multiagent_kit.skills."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from multiagent_kit.skills import validate_skill


def test_validate_valid_skill(tmp_path: Path):
    skill_dir = tmp_path / "valid-test-skill"
    skill_dir.mkdir()
    skill_file = skill_dir / "SKILL.md"
    skill_file.write_text(
        """---
name: valid-test-skill
description: A well-formed valid skill for testing.
---

# Instructions
Follow these steps carefully.
""",
        encoding="utf-8",
    )
    valid, errors, skill = validate_skill(skill_dir)
    assert valid is True
    assert errors == []
    assert skill is not None
    assert skill.name == "valid-test-skill"
    assert skill.description == "A well-formed valid skill for testing."


def test_validate_missing_name(tmp_path: Path):
    skill_dir = tmp_path / "missing-name"
    skill_dir.mkdir()
    skill_file = skill_dir / "SKILL.md"
    skill_file.write_text(
        """---
description: Missing name field here.
---

# Instructions
Do something.
""",
        encoding="utf-8",
    )
    valid, errors, skill = validate_skill(skill_dir)
    assert valid is False
    assert skill is None
    assert any("Missing required 'name' field" in err for err in errors)


def test_validate_missing_description(tmp_path: Path):
    skill_dir = tmp_path / "missing-desc"
    skill_dir.mkdir()
    skill_file = skill_dir / "SKILL.md"
    skill_file.write_text(
        """---
name: missing-desc
---

# Instructions
Do something.
""",
        encoding="utf-8",
    )
    valid, errors, skill = validate_skill(skill_dir)
    assert valid is False
    assert skill is None
    assert any("Missing required 'description' field" in err for err in errors)


def test_validate_malformed_frontmatter_no_start(tmp_path: Path):
    skill_dir = tmp_path / "no-start-marker"
    skill_dir.mkdir()
    skill_file = skill_dir / "SKILL.md"
    skill_file.write_text(
        """name: no-start-marker
description: Missing starting dashes.
---

# Instructions
Do something.
""",
        encoding="utf-8",
    )
    valid, errors, skill = validate_skill(skill_dir)
    assert valid is False
    assert skill is None
    assert any("Frontmatter parse error" in err for err in errors)


def test_validate_malformed_frontmatter_unclosed(tmp_path: Path):
    skill_dir = tmp_path / "unclosed-marker"
    skill_dir.mkdir()
    skill_file = skill_dir / "SKILL.md"
    skill_file.write_text(
        """---
name: unclosed-marker
description: Missing closing dashes.

# Instructions
Do something.
""",
        encoding="utf-8",
    )
    valid, errors, skill = validate_skill(skill_dir)
    assert valid is False
    assert skill is None
    assert any("Frontmatter parse error" in err for err in errors)


def test_validate_malformed_frontmatter_invalid_line(tmp_path: Path):
    skill_dir = tmp_path / "invalid-line"
    skill_dir.mkdir()
    skill_file = skill_dir / "SKILL.md"
    skill_file.write_text(
        """---
name: invalid-line
description: Has invalid line
this is not valid yaml frontmatter
---

# Instructions
Do something.
""",
        encoding="utf-8",
    )
    valid, errors, skill = validate_skill(skill_dir)
    assert valid is False
    assert skill is None
    assert any("Frontmatter parse error" in err for err in errors)


def _run_skills_validate(*args: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    cmd = [sys.executable, "-m", "multiagent_kit.cli", "skills", "validate", *args]
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        cwd=str(cwd) if cwd is not None else None,
    )


def test_cli_validate_success(tmp_path: Path):
    skills_root = tmp_path / "skills"
    skills_root.mkdir()
    skill_dir = skills_root / "my-skill"
    skill_dir.mkdir()
    (skill_dir / "SKILL.md").write_text(
        """---
name: my-skill
description: Working skill description.
---

# Instructions
Body content.
""",
        encoding="utf-8",
    )

    res = _run_skills_validate(str(skills_root), cwd=tmp_path)
    assert res.returncode == 0
    assert "[PASS] my-skill" in res.stdout


def test_cli_validate_error_prints_path_problem_and_exits_1(tmp_path: Path):
    skills_root = tmp_path / "skills"
    skills_root.mkdir()
    bad_skill = skills_root / "broken-skill"
    bad_skill.mkdir()
    (bad_skill / "SKILL.md").write_text(
        """---
description: Missing name
---

# Instructions
Body content.
""",
        encoding="utf-8",
    )

    res = _run_skills_validate(str(skills_root), cwd=tmp_path)
    assert res.returncode == 1
    # Check that error output contains path: problem
    output = res.stdout + res.stderr
    assert f"{bad_skill}:" in output
    assert "Missing required 'name' field" in output


def test_cli_validate_nonexistent_directory(tmp_path: Path):
    nonexistent = tmp_path / "nonexistent-skills-dir"
    res = _run_skills_validate(str(nonexistent), cwd=tmp_path)
    assert res.returncode == 1
    output = res.stdout + res.stderr
    assert f"{nonexistent}:" in output


def test_validate_kit_skills():
    kit_skills = Path(__file__).resolve().parents[2] / "kit" / "skills"
    assert kit_skills.is_dir()
    res = _run_skills_validate(str(kit_skills))
    assert res.returncode == 0
    assert "Valid Skills Found: 5" in res.stdout


def test_kit_skills_match_ground_truth_schemas():
    repo_root = Path(__file__).resolve().parents[2]
    team_run_text = (repo_root / "kit" / "skills" / "team-run" / "SKILL.md").read_text(
        encoding="utf-8"
    )
    for stale_token in (
        "started_utc",
        "test_output",
        "review_verdict",
        "TEST_FAILED",
        "INTEGRITY_FAILED",
        "REVIEW_REJECTED",
    ):
        assert stale_token not in team_run_text, f"Stale token '{stale_token}' in team-run/SKILL.md"

    for real_token in (
        "started_at",
        "finished_at",
        "passed",
        "passed_unreviewed",
        "failed_gate",
        "integrity_violation",
        "empty_diff",
        "permission_denied",
        "timeout",
        "needs_human_review",
        "preflight_failed",
    ):
        assert real_token in team_run_text, f"Missing '{real_token}' in team-run/SKILL.md"

    codex_skill_text = (repo_root / "kit" / "skills" / "codex-review" / "SKILL.md").read_text(
        encoding="utf-8"
    )
    assert "approve` or `reject" not in codex_skill_text
    assert "`approved`" in codex_skill_text
