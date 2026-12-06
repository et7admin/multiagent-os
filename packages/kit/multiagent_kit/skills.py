"""Agent Skills Specification Manager distilled from Anthropic AgentSkills open standard.

Provides frontmatter parsing, specification validation, progressive disclosure catalog generation,
and on-demand instruction activation for workspace and kit skills.
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from multiagent_kit.install import InstallError, find_kit_dir

# AgentSkills standard naming regex: lower-case alphanumeric with hyphens, 1-64 chars
SKILL_NAME_PATTERN = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
MAX_NAME_LENGTH = 64
MAX_DESC_LENGTH = 1024


@dataclass
class Skill:
    """Parsed Agent Skill representation following the official standard."""

    name: str
    description: str
    dir_path: str
    instructions: str
    metadata: dict[str, Any] = field(default_factory=dict)
    scripts: list[str] = field(default_factory=list)
    references: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def parse_frontmatter(content: str) -> tuple[dict[str, Any], str]:
    """Extracts YAML frontmatter key-value pairs and markdown body without external dependencies."""
    stripped = content.strip()
    if not stripped.startswith("---"):
        raise ValueError("Skill file must start with '---' YAML frontmatter marker")

    parts = stripped.split("---", 2)
    if len(parts) < 3:
        raise ValueError("Skill file frontmatter is not closed with '---'")

    frontmatter_raw = parts[1].strip()
    body = parts[2].strip()

    metadata: dict[str, Any] = {}
    for line in frontmatter_raw.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if ":" in line:
            key, val = line.split(":", 1)
            clean_key = key.strip()
            clean_val = val.strip().strip("\"'")
            metadata[clean_key] = clean_val
        else:
            raise ValueError(f"Malformed frontmatter line: '{line}'")

    return metadata, body


def validate_skill(skill_dir: Path) -> tuple[bool, list[str], Skill | None]:
    """Validates that a directory complies with the Agent Skills standard."""
    errors: list[str] = []
    if not skill_dir.is_dir():
        return False, [f"'{skill_dir}' is not a directory"], None

    skill_file = skill_dir / "SKILL.md"
    if not skill_file.exists():
        skill_file = skill_dir / "skill.md"
    if not skill_file.exists():
        return False, [f"Missing required 'SKILL.md' file in '{skill_dir.name}'"], None

    try:
        content = skill_file.read_text(encoding="utf-8")
        metadata, body = parse_frontmatter(content)
    except Exception as err:
        return False, [f"Frontmatter parse error in '{skill_dir.name}': {err}"], None

    name = str(metadata.get("name", "")).strip()
    if not name:
        errors.append("Missing required 'name' field in frontmatter")
    else:
        if len(name) > MAX_NAME_LENGTH:
            errors.append(f"Skill name exceeds max length {MAX_NAME_LENGTH}: '{name}'")
        if not SKILL_NAME_PATTERN.match(name):
            errors.append(f"Skill name '{name}' does not conform to lowercase kebab-case")
        if name != skill_dir.name:
            errors.append(f"Skill name '{name}' does not match directory name '{skill_dir.name}'")

    desc = str(metadata.get("description", "")).strip()
    if not desc:
        errors.append("Missing required 'description' field in frontmatter")
    elif len(desc) > MAX_DESC_LENGTH:
        errors.append(f"Description exceeds max length {MAX_DESC_LENGTH} characters")

    if not body:
        errors.append("Skill body contains no instructions")

    if errors:
        return False, errors, None

    scripts_dir = skill_dir / "scripts"
    scripts = [p.name for p in scripts_dir.glob("*") if p.is_file()] if scripts_dir.exists() else []

    refs_dir = skill_dir / "references"
    references = [p.name for p in refs_dir.glob("*") if p.is_file()] if refs_dir.exists() else []

    skill_obj = Skill(
        name=name,
        description=desc,
        dir_path=str(skill_dir),
        instructions=body,
        metadata=metadata,
        scripts=scripts,
        references=references,
    )

    return True, [], skill_obj


def discover_skills(skills_root: Path) -> dict[str, Skill]:
    """Scans and validates all skills within a directory."""
    if not skills_root.exists():
        return {}

    skills: dict[str, Skill] = {}
    if (skills_root / "SKILL.md").exists() or (skills_root / "skill.md").exists():
        valid, _, skill = validate_skill(skills_root)
        if valid and skill:
            skills[skill.name] = skill
        return skills

    for item in sorted(skills_root.iterdir()):
        if item.is_dir() and not item.name.startswith("."):
            valid, _, skill = validate_skill(item)
            if valid and skill:
                skills[skill.name] = skill
    return skills


def format_discovery_xml(skills: dict[str, Skill]) -> str:
    """Generates lean XML discovery block for agent system prompt."""
    lines = ["<available_skills>"]
    for s in skills.values():
        lines.append(f'  <skill name="{s.name}" description="{s.description}"/>')
    lines.append("</available_skills>")
    return "\n".join(lines)


def activate_skill(skill: Skill) -> str:
    """Returns full instruction context for an activated skill."""
    parts = [
        f"# Activated Skill: {skill.name}",
        f"Description: {skill.description}",
        f"Directory: {skill.dir_path}",
    ]
    if skill.scripts:
        parts.append(f"Bundled Scripts: {', '.join(skill.scripts)}")
    if skill.references:
        parts.append(f"Bundled References: {', '.join(skill.references)}")
    parts.append("\n## Instructions:\n" + skill.instructions)
    return "\n".join(parts)


def default_skills_dir() -> Path:
    """Finds default skills directory based on workspace or packaged kit layout."""
    kit_skills = Path("kit/skills")
    if kit_skills.exists():
        return kit_skills
    agents_skills = Path(".agents/skills")
    if agents_skills.exists():
        return agents_skills
    try:
        packaged = find_kit_dir() / "skills"
        if packaged.is_dir():
            return packaged
    except InstallError:
        pass
    return kit_skills


def run_skills_validate(target: Path) -> int:
    if not target.exists():
        print(f"{target}: directory does not exist", file=sys.stderr)
        return 1
    if not target.is_dir():
        print(f"{target}: is not a directory", file=sys.stderr)
        return 1

    is_single = (target / "SKILL.md").exists() or (target / "skill.md").exists()
    candidates = (
        [target]
        if is_single
        else [p for p in sorted(target.iterdir()) if p.is_dir() and not p.name.startswith(".")]
    )

    if not candidates:
        print(f"{target}: no skills found", file=sys.stderr)
        return 1

    has_errors = False
    valid_skills: list[Skill] = []
    for candidate in candidates:
        valid, errors, skill = validate_skill(candidate)
        if not valid:
            has_errors = True
            for err in errors:
                print(f"{candidate}: {err}")
        elif skill:
            valid_skills.append(skill)

    if has_errors:
        return 1

    print("=================================================================")
    print("  AGENT SKILLS SPECIFICATION VALIDATION REPORT                   ")
    print("=================================================================")
    print(f"  Scanned Directory: {target}")
    print(f"  Valid Skills Found: {len(valid_skills)}")
    for s in valid_skills:
        print(f"    - [PASS] {s.name}: {s.description[:65]}...")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Agent Skills Manager (agentskills standard)")
    subparsers = parser.add_subparsers(dest="command", required=True)

    val_parser = subparsers.add_parser("validate", help="Validate skills in a directory")
    val_parser.add_argument(
        "dir",
        type=Path,
        nargs="?",
        default=None,
        help="Path to skills directory (defaults to kit/skills or .agents/skills)",
    )

    cat_parser = subparsers.add_parser("catalog", help="Print progressive disclosure discovery XML")
    cat_parser.add_argument(
        "dir",
        type=Path,
        nargs="?",
        default=None,
        help="Path to skills directory",
    )

    act_parser = subparsers.add_parser(
        "activate", help="Activate and print full skill instructions"
    )
    act_parser.add_argument("skill_name", type=str, help="Name of skill to activate")
    act_parser.add_argument(
        "--dir",
        type=Path,
        default=None,
        help="Path to skills directory",
    )

    args = parser.parse_args(argv)
    skills_dir = args.dir if args.dir is not None else default_skills_dir()

    if args.command == "validate":
        return run_skills_validate(skills_dir)

    if args.command == "catalog":
        skills = discover_skills(skills_dir)
        print(format_discovery_xml(skills))
        return 0

    if args.command == "activate":
        skills = discover_skills(skills_dir)
        if args.skill_name not in skills:
            print(f"Skill '{args.skill_name}' not found.", file=sys.stderr)
            return 1
        print(activate_skill(skills[args.skill_name]))
        return 0

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
