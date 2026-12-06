from __future__ import annotations

from pathlib import Path

import pytest

from multiagent_factory.config import FactoryConfig, load_config
from multiagent_factory.statuses import ConfigError, Status
from tests.helpers import DEFAULT_STAGES, write_factory, write_scorer, write_skill, write_worker


def build(factory_dir: Path, repo: Path, **kwargs: object) -> Path:
    return write_factory(factory_dir, repo, **kwargs)  # type: ignore[arg-type]


def problems(path: Path) -> list[str]:
    with pytest.raises(ConfigError) as info:
        load_config(path)
    assert info.value.status is Status.CONFIG_INVALID
    return info.value.problems


def edit(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    assert old in text, old
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


def test_valid_config_loads(factory_dir: Path, repo: Path) -> None:
    config = load_config(build(factory_dir, repo))
    assert isinstance(config, FactoryConfig)
    assert config.name == "test"
    assert config.label == "factory:test"
    assert set(config.blueprint.stages) == {
        "intake",
        "spec",
        "implement",
        "review",
        "pr",
        "handoff",
    }
    assert config.workers["implementer"].skills == ("coding",)
    assert config.skills["coding"].body.startswith("Skill text")
    assert config.workers["reviewer"].harness == "codex"
    assert config.implementer_harnesses() == {"claude"}
    assert config.used_harnesses() == {"claude", "codex"}
    assert config.runs_dir == factory_dir / ".factory" / "runs"


def test_unknown_top_level_key(factory_dir: Path, repo: Path) -> None:
    path = build(factory_dir, repo)
    edit(path, 'name = "test"', 'name = "test"\nsurprise = 1')
    assert "unknown key 'surprise'" in problems(path)


@pytest.mark.parametrize(
    ("anchor", "line", "expected"),
    [
        ("[repository]", "colour = 'red'", "unknown key 'repository.colour'"),
        ("[defaults]", "speed = 1", "unknown key 'defaults.speed'"),
        ("[implement]", "extra = 1", "unknown key 'implement.extra'"),
        ("[blueprint]\n", "bonus = 1", "unknown key 'blueprint.bonus'"),
        ("[blueprint.stages.intake]\n", "mood = 'x'", "unknown key 'blueprint.stages.intake.mood'"),
    ],
)
def test_unknown_nested_keys_name_the_key(
    factory_dir: Path, repo: Path, anchor: str, line: str, expected: str
) -> None:
    path = build(factory_dir, repo)
    edit(path, anchor, f"{anchor}\n{line}\n" if not anchor.endswith("\n") else f"{anchor}{line}\n")
    assert expected in problems(path)


def test_unknown_key_in_route_and_gate(factory_dir: Path, repo: Path) -> None:
    path = build(factory_dir, repo)
    edit(
        path,
        '{ to = "end", when = "Not for this factory." }',
        '{ to = "end", when = "x", extra = 1 }',
    )
    edit(path, 'gate = { name = "spec-review",', 'gate = { colour = "red", name = "spec-review",')
    found = problems(path)
    assert any("unknown key 'blueprint.stages.intake.routes[0].extra'" in p for p in found)
    assert any("unknown key 'blueprint.stages.spec.gate.colour'" in p for p in found)


def test_route_to_missing_stage(factory_dir: Path, repo: Path) -> None:
    path = build(factory_dir, repo)
    edit(
        path,
        '{ to = "spec", when = "Needs a spec." }',
        '{ to = "nowhere", when = "Needs a spec." }',
    )
    found = problems(path)
    assert "stage 'intake' routes to unknown stage 'nowhere'" in found


def test_unreachable_stage(factory_dir: Path, repo: Path) -> None:
    path = build(factory_dir, repo)
    path.write_text(
        path.read_text(encoding="utf-8")
        + '\n[blueprint.stages.island]\nworker = "foreman"\nroutes = [{ to = "end", when = "x" }]\n',
        encoding="utf-8",
    )
    assert "stage 'island' is unreachable from start 'intake'" in problems(path)


def test_start_must_be_a_stage(factory_dir: Path, repo: Path) -> None:
    path = build(factory_dir, repo)
    edit(path, 'start = "intake"', 'start = "nope"')
    assert any("blueprint.start 'nope' is not a stage" in p for p in problems(path))


def test_missing_worker_file(factory_dir: Path, repo: Path) -> None:
    path = build(factory_dir, repo)
    (factory_dir / "workers" / "spec" / "worker.md").unlink()
    found = problems(path)
    assert any(
        "missing worker file: workers/spec/worker.md" in p and "stage 'spec'" in p for p in found
    )


def test_skill_listed_but_not_found(factory_dir: Path, repo: Path) -> None:
    path = build(factory_dir, repo)
    (factory_dir / "skills" / "coding" / "SKILL.md").unlink()
    found = problems(path)
    assert any("skill 'coding' not found" in p and "worker 'implementer'" in p for p in found)


def test_skill_name_must_match_folder(factory_dir: Path, repo: Path) -> None:
    path = build(factory_dir, repo)
    (factory_dir / "skills" / "coding" / "SKILL.md").write_text(
        "---\nname: other\ndescription: d\n---\nbody\n", encoding="utf-8"
    )
    assert any("must match the folder name" in p for p in problems(path))


def test_builtin_engine_requires_test_cmd(factory_dir: Path, repo: Path) -> None:
    path = build(factory_dir, repo, test_cmd="")
    assert any('engine = "builtin" requires repository.test_cmd' in p for p in problems(path))


def test_kit_engine_does_not_need_test_cmd(factory_dir: Path, repo: Path) -> None:
    config = load_config(build(factory_dir, repo, engine="kit", test_cmd=""))
    assert config.engine == "kit"


def test_cross_family_reviewer_worker(factory_dir: Path, repo: Path) -> None:
    path = build(factory_dir, repo, reviewer_harness="claude")
    found = problems(path)
    assert any(p.startswith("cross-family: reviewer 'reviewer'") for p in found)


def test_cross_family_implement_reviewer_setting(factory_dir: Path, repo: Path) -> None:
    path = build(factory_dir, repo, reviewer="claude")
    assert any(p.startswith("cross-family: implement.reviewer 'claude'") for p in problems(path))


def test_reviewer_defaults_to_the_configured_reviewer_family(factory_dir: Path, repo: Path) -> None:
    path = build(factory_dir, repo)
    (factory_dir / "workers" / "reviewer" / "worker.md").write_text(
        "---\ndescription: r\nrole: review\n---\nbody\n", encoding="utf-8"
    )
    config = load_config(path)
    assert config.workers["reviewer"].harness == "codex"


def test_both_reviewer_is_cross_family_for_kit_only(factory_dir: Path, repo: Path) -> None:
    load_config(build(factory_dir, repo, engine="kit", reviewer="both"))
    path = build(factory_dir / "b", repo, engine="builtin", reviewer="both")
    assert any("'both' is only supported by engine 'kit'" in p for p in problems(path))


def test_kit_engine_rejects_codex_implementer(factory_dir: Path, repo: Path) -> None:
    path = build(
        factory_dir,
        repo,
        engine="kit",
        implementer_harness="codex",
        reviewer_harness="claude",
        reviewer="claude",
    )
    found = problems(path)
    assert any("engine 'kit' cannot run implementer harness 'codex'" in p for p in found)


def test_kit_engine_rejects_agy_reviewer(factory_dir: Path, repo: Path) -> None:
    path = build(factory_dir, repo, engine="kit", reviewer="agy", reviewer_harness="agy")
    assert any("reviewer = 'agy' is not supported by engine 'kit'" in p for p in problems(path))


def test_schema_version_and_required_keys(factory_dir: Path, repo: Path) -> None:
    path = build(factory_dir, repo)
    edit(path, "schema_version = 1", "schema_version = 2")
    edit(path, 'label = "factory:test"\n', "")
    found = problems(path)
    assert any("schema_version must be 1" in p for p in found)
    assert "missing required key 'label'" in found


@pytest.mark.parametrize(
    ("old", "new", "fragment"),
    [
        (
            'harness = "claude"\ntimeout',
            'harness = "gpt"\ntimeout',
            "'defaults.harness' must be one of",
        ),
        ("timeout = 60", "timeout = 0", "'defaults.timeout' must be an integer"),
        ("publish = false", 'publish = "yes"', "'defaults.publish' must be true or false"),
        ('engine = "builtin"', 'engine = "magic"', "'implement.engine' must be one of"),
        ("max_attempts = 3", "max_attempts = 0", "'implement.max_attempts' must be an integer"),
        ('github = "acme/webapp"', 'github = "not a repo"', "'repository.github' must look like"),
    ],
)
def test_value_validation(factory_dir: Path, repo: Path, old: str, new: str, fragment: str) -> None:
    path = build(factory_dir, repo)
    edit(path, old, new)
    assert any(fragment in p for p in problems(path))


def test_stage_structure_rules(factory_dir: Path, repo: Path) -> None:
    path = build(factory_dir, repo)
    edit(path, 'kind = "implement"\nworker = "implementer"', 'kind = "implement"')
    edit(
        path,
        'routes = [{ to = "review", when = "The gate passed." }]',
        'routes = [{ to = "review", when = "a" }, { to = "end", when = "b" }]',
    )
    edit(
        path,
        '{ to = "spec", when = "Changes requested." }',
        '{ to = "spec", when = "x" }, { to = "spec", when = "dup" }',
    )
    found = problems(path)
    assert any("missing required key 'blueprint.stages.implement.worker'" in p for p in found)
    assert any("stage 'implement' of kind 'implement' needs exactly one route" in p for p in found)
    assert any("lists target 'spec' more than once" in p for p in found)


def test_final_gate_routes_must_end(factory_dir: Path, repo: Path) -> None:
    path = build(factory_dir, repo)
    edit(
        path,
        'routes = [{ to = "end", when = "Report written." }]',
        'routes = [{ to = "spec", when = "x" }]',
    )
    assert any("final gate" in p and "'end'" in p for p in problems(path))


def test_gate_on_non_worker_stage_is_rejected(factory_dir: Path, repo: Path) -> None:
    path = build(factory_dir, repo)
    edit(path, 'kind = "pr"', 'kind = "pr"\ngate = { name = "g", prompt = "p" }')
    assert any(
        "'blueprint.stages.pr.gate' is only allowed on worker stages" in p for p in problems(path)
    )


def test_foreman_worker_required_for_gates(factory_dir: Path, repo: Path) -> None:
    path = build(factory_dir, repo)
    edit(
        path,
        'worker = "foreman"\nprompt = "Check the request."',
        'worker = "spec"\nprompt = "Check the request."',
    )
    edit(
        path,
        'worker = "foreman"\nprompt = "Write the handoff."',
        'worker = "spec"\nprompt = "Write the handoff."',
    )
    (factory_dir / "workers" / "foreman" / "worker.md").unlink()
    assert any("blueprint.foreman 'foreman' has no worker file" in p for p in problems(path))


def test_invalid_toml(factory_dir: Path) -> None:
    factory_dir.mkdir(parents=True)
    (factory_dir / "factory.toml").write_text("this is = = not toml", encoding="utf-8")
    assert any("not valid TOML" in p for p in problems(factory_dir / "factory.toml"))


def test_missing_file(tmp_path: Path) -> None:
    assert any("cannot read" in p for p in problems(tmp_path / "factory.toml"))


def test_worker_frontmatter_problems(factory_dir: Path, repo: Path) -> None:
    path = build(factory_dir, repo)
    write_worker(factory_dir, "spec", "wizard", "claude")
    (factory_dir / "workers" / "reviewer" / "worker.md").write_text(
        "---\ndescription: r\nrole: review\nharness: codex\nflavour: x\n---\nbody\n",
        encoding="utf-8",
    )
    (factory_dir / "workers" / "foreman" / "worker.md").write_text(
        "no frontmatter\n", encoding="utf-8"
    )
    found = problems(path)
    assert any("'role' must be one of" in p for p in found)
    assert any("unknown key 'flavour'" in p for p in found)
    assert any("must start with a '---'" in p for p in found)


def test_scorer_validation(factory_dir: Path, repo: Path) -> None:
    path = build(factory_dir, repo, extra_scorers=(("good-one", "review", 50),))
    assert set(load_config(path).scorers) == {"good-one"}
    write_scorer(factory_dir, "ghost", "no-such-stage")
    (factory_dir / "scorers" / "badlabels").mkdir()
    (factory_dir / "scorers" / "badlabels" / "scorer.md").write_text(
        "---\ndescription: d\nstages:\n  - review\nlabels:\n  - value: x\n    description: y\n    score: 7\n"
        "sampling_rate: 500\n---\nbody\n",
        encoding="utf-8",
    )
    found = problems(path)
    assert any(
        "stage 'no-such-stage' is not in the blueprint" in p.replace('"', "'") for p in found
    )
    assert any("needs a numeric 'score' between 0 and 1" in p for p in found)
    assert any("'sampling_rate' must be a number between 0 and 100" in p for p in found)


def test_all_problems_are_reported_together(factory_dir: Path, repo: Path) -> None:
    path = build(factory_dir, repo, test_cmd="", reviewer_harness="claude")
    edit(path, 'name = "test"', 'name = "test"\nbad = 1')
    found = problems(path)
    assert len(found) >= 3


def test_default_stages_constant_is_valid_toml() -> None:
    import tomllib

    assert "intake" in tomllib.loads(DEFAULT_STAGES)["blueprint"]["stages"]


def test_helper_writers_create_files(factory_dir: Path) -> None:
    write_skill(factory_dir, "x")
    assert (factory_dir / "skills" / "x" / "SKILL.md").is_file()
