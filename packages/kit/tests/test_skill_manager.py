"""Unit tests for Agent Skills Specification Manager distilled from AgentSkills open standard."""

from __future__ import annotations

from pathlib import Path

import pytest

from multiagent_kit.skills import (
    activate_skill,
    discover_skills,
    format_discovery_xml,
    parse_frontmatter,
    validate_skill,
)


def test_parse_frontmatter_success():
    raw = """---
name: sample-skill
description: A well-formed sample skill.
version: 1.0.0
---

# Instructions
Do the task properly.
"""
    meta, body = parse_frontmatter(raw)
    assert meta["name"] == "sample-skill"
    assert meta["description"] == "A well-formed sample skill."
    assert meta["version"] == "1.0.0"
    assert body.startswith("# Instructions")
    assert "Do the task properly." in body


def test_parse_frontmatter_failures():
    with pytest.raises(ValueError, match="YAML frontmatter marker"):
        parse_frontmatter("No frontmatter start")

    with pytest.raises(ValueError, match="not closed"):
        parse_frontmatter("---\nname: unclosed")


def test_validate_skill_valid(tmp_path: Path):
    skill_dir = tmp_path / "valid-skill"
    skill_dir.mkdir()
    skill_file = skill_dir / "SKILL.md"
    skill_file.write_text(
        """---
name: valid-skill
description: Valid skill for automated testing.
---

## Execution Guide
Follow these steps.
""",
        encoding="utf-8",
    )

    scripts_dir = skill_dir / "scripts"
    scripts_dir.mkdir()
    (scripts_dir / "helper.py").write_text("print('hello')", encoding="utf-8")

    refs_dir = skill_dir / "references"
    refs_dir.mkdir()
    (refs_dir / "guide.md").write_text("# Reference", encoding="utf-8")

    valid, errors, skill = validate_skill(skill_dir)
    assert valid is True
    assert errors == []
    assert skill is not None
    assert skill.name == "valid-skill"
    assert skill.description == "Valid skill for automated testing."
    assert "helper.py" in skill.scripts
    assert "guide.md" in skill.references

    # Discovery XML
    xml = format_discovery_xml({skill.name: skill})
    assert "<available_skills>" in xml
    assert 'name="valid-skill"' in xml
    assert "</available_skills>" in xml

    # Activation
    activated = activate_skill(skill)
    assert "# Activated Skill: valid-skill" in activated
    assert "helper.py" in activated
    assert "Follow these steps." in activated


def test_validate_skill_invalid_cases(tmp_path: Path):
    # 1. Non-directory
    valid, errors, skill = validate_skill(tmp_path / "non_existent")
    assert valid is False
    assert "is not a directory" in errors[0]

    # 2. Missing SKILL.md
    empty_dir = tmp_path / "empty-skill"
    empty_dir.mkdir()
    valid, errors, _ = validate_skill(empty_dir)
    assert valid is False
    assert "Missing required 'SKILL.md'" in errors[0]

    # 3. Mismatched name & directory
    bad_dir = tmp_path / "dir-a"
    bad_dir.mkdir()
    (bad_dir / "SKILL.md").write_text(
        """---
name: dir-b
description: Mismatched name.
---
Instructions.
""",
        encoding="utf-8",
    )
    valid, errors, _ = validate_skill(bad_dir)
    assert valid is False
    assert any("does not match directory name" in e for e in errors)

    # 4. Invalid name formatting (uppercase / spaces)
    invalid_name_dir = tmp_path / "Bad_Name"
    invalid_name_dir.mkdir()
    (invalid_name_dir / "SKILL.md").write_text(
        """---
name: Bad_Name
description: Invalid kebab-case.
---
Instructions.
""",
        encoding="utf-8",
    )
    valid, errors, _ = validate_skill(invalid_name_dir)
    assert valid is False
    assert any("does not conform to lowercase kebab-case" in e for e in errors)


def test_workspace_skills_compliance():
    repo_root = Path(__file__).resolve().parent.parent
    kit_skills = repo_root / "kit" / "skills"
    assert kit_skills.is_dir()
    skills = discover_skills(kit_skills)
    assert len(skills) == 5
    for expected in (
        "code-review",
        "codex-review",
        "systematic-debugging",
        "team-orchestration",
        "team-run",
    ):
        assert expected in skills
