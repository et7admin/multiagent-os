from __future__ import annotations

from importlib import resources
from pathlib import Path

import pytest

from multiagent_factory.config import load_config
from multiagent_factory.statuses import ConfigError

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "multiagent_factory" / "templates"
EXAMPLES = ROOT / "examples"
NAMES = ["single-repo", "issue-to-pr"]


def files(base: Path) -> dict[str, bytes]:
    return {
        p.relative_to(base).as_posix(): p.read_bytes()
        for p in sorted(base.rglob("*"))
        if p.is_file()
    }


@pytest.mark.parametrize("name", NAMES)
def test_examples_are_identical_to_the_packaged_templates(name: str) -> None:
    template, example = files(TEMPLATES / name), files(EXAMPLES / name)
    assert set(template) == set(example), set(template) ^ set(example)
    for rel, data in template.items():
        assert example[rel] == data, f"examples/{name}/{rel} differs from the template"


@pytest.mark.parametrize("name", NAMES)
def test_examples_load_and_validate(name: str) -> None:
    config = load_config(EXAMPLES / name / "factory.toml")
    assert config.name == name and config.engine == "builtin"
    assert config.blueprint.start == "intake"
    assert config.workers["implementer"].harness == "claude"
    assert config.workers["reviewer"].harness == "codex"
    assert config.reviewer == "codex"
    assert config.blueprint.stages["review"].worker == "reviewer"
    assert set(config.scorers) == {"task-compliance", "review-quality"}


def test_blueprints_match_the_design() -> None:
    single = load_config(EXAMPLES / "single-repo" / "factory.toml").blueprint
    assert list(single.stages) == ["intake", "implement", "review", "pr", "handoff"]
    full = load_config(EXAMPLES / "issue-to-pr" / "factory.toml").blueprint
    assert list(full.stages) == ["intake", "triage", "spec", "implement", "review", "pr", "handoff"]
    gate = full.stages["spec"].gate
    assert gate is not None and gate.name == "spec-review" and not gate.final
    assert full.stages["implement"].kind == "implement" and full.stages["pr"].kind == "pr"
    final = full.stages["handoff"].gate
    assert final is not None and final.final


def test_the_issue_to_pr_example_uses_the_adapted_skills() -> None:
    config = load_config(EXAMPLES / "issue-to-pr" / "factory.toml")
    assert set(config.skills) == {
        "write-product-spec",
        "write-tech-spec",
        "spec-driven-implementation",
        "check-impl-against-spec",
        "merge-risk",
    }
    assert config.workers["spec"].skills == ("write-product-spec", "write-tech-spec")


def test_shipped_skills_match_the_repository_skills_folder() -> None:
    root_skills = {p.parent.name: p.read_bytes() for p in (ROOT / "skills").glob("*/SKILL.md")}
    assert set(root_skills) == {
        "write-product-spec",
        "write-tech-spec",
        "spec-driven-implementation",
        "check-impl-against-spec",
        "merge-risk",
        "cross-critique",
    }
    for name in NAMES:
        for skill in (TEMPLATES / name / "skills").glob("*/SKILL.md"):
            assert skill.read_bytes() == root_skills[skill.parent.name], skill


def test_adapted_skills_are_neutral_and_credited() -> None:
    forbidden = [
        "Oz",
        "Warp Drive",
        "ask_user_question",
        "run_agents",
        "Linear",
        "warp/",
        "app/src",
        "Figma",
        "specs/APP-",
    ]
    for skill in (ROOT / "skills").glob("*/SKILL.md"):
        text = skill.read_text(encoding="utf-8")
        assert text.startswith("---\nname: " + skill.parent.name + "\ndescription: "), skill
        assert (
            text.rstrip().endswith("See NOTICE. -->")
            and "Adapted from warpdotdev/common-skills (MIT)" in text.splitlines()[-1]
        )
        for word in forbidden:
            assert word not in text, f"{skill.parent.name} still mentions {word!r}"
        assert " Warp" not in text


def test_notice_credits_both_upstreams_with_their_copyright_line() -> None:
    notice = (ROOT / "NOTICE").read_text(encoding="utf-8")
    assert "warpdotdev/common-skills" in notice and "warpdotdev/warp-factory-examples" in notice
    assert "Copyright (c) 2026 Denver Technologies, Inc." in notice
    assert "Copyright (C) 2026 Denver Technologies, Inc." in notice


def test_cross_family_is_enforced_on_the_shipped_examples(tmp_path: Path) -> None:
    import shutil

    for name in NAMES:
        copy = tmp_path / name
        shutil.copytree(EXAMPLES / name, copy)
        reviewer = copy / "workers" / "reviewer" / "worker.md"
        reviewer.write_text(
            reviewer.read_text(encoding="utf-8").replace("harness: codex", "harness: claude"),
            encoding="utf-8",
        )
        with pytest.raises(ConfigError) as info:
            load_config(copy / "factory.toml")
        assert any(p.startswith("cross-family:") for p in info.value.problems)


def test_packaged_templates_are_reachable_through_importlib_resources() -> None:
    base = resources.files("multiagent_factory") / "templates"
    assert {p.name for p in base.iterdir() if p.is_dir()} == set(NAMES)
    assert (
        resources.files("multiagent_factory") / "schemas" / "stage-result.schema.json"
    ).is_file()
    assert (resources.files("multiagent_factory") / "schemas" / "score.schema.json").is_file()
