"""Environment checks shared by ``factory doctor`` and the run preflight."""

from __future__ import annotations

import json
import secrets
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from multiagent_factory import contract
from multiagent_factory.config import FactoryConfig, load_config
from multiagent_factory.engine import KIT_BINARY, Git, GitError
from multiagent_factory.github import GitHubClient, GitHubError
from multiagent_factory.harness import Harness, HarnessError, HarnessFactory, OutputInvalid
from multiagent_factory.proc import ProcessStartError, ProcRunner, run_process
from multiagent_factory.statuses import ConfigError, Status, exit_code_for
from multiagent_factory.testrun import CommandNotFound, linked_packages, problem_with, resolve
from multiagent_factory.usage import describe_tokens, same_model

PASS = "PASS"
WARN = "WARN"
FAIL = "FAIL"
PLACEHOLDER_REPO = "owner/name"
BASE_PUSHED = "base branch pushed"
LIVE_TIMEOUT = 180
CodeFactory = Callable[[], str]


def new_code() -> str:
    """A code word an agent cannot guess, so repeating it proves the prompt arrived."""
    return f"factory-{secrets.token_hex(4)}"


@dataclass(frozen=True)
class Check:
    """One diagnostic line."""

    name: str
    status: str
    detail: str
    area: str = "environment"  # "config" failures map to config_invalid, others to preflight_failed

    def as_dict(self) -> dict[str, str]:
        """JSON-friendly form."""
        return {"name": self.name, "status": self.status, "detail": self.detail, "area": self.area}


def environment_checks(
    config: FactoryConfig,
    *,
    harnesses: HarnessFactory,
    github: GitHubClient | None,
    git: Git,
    which: Callable[[str], str | None] = shutil.which,
    runner: ProcRunner = run_process,
    need_repo: bool = True,
    need_github: bool = False,
    need_remote: bool = False,
    check_remote: bool = True,
    remote_severity: str = FAIL,
) -> list[Check]:
    """Check tools, auth, repository state and GitHub access.

    ``check_remote=False`` skips every check that contacts an account or service
    (sign-in status, ``gh`` repository and label lookups).
    """
    checks: list[Check] = []
    if need_repo:
        checks += _repo_checks(config, git, need_remote, remote_severity)
    checks += _harness_checks(config, harnesses, which, check_remote)
    checks += _engine_checks(config, which, runner)
    if need_github:
        checks += _github_checks(config, github, check_remote)
    elif github is not None and config.github == PLACEHOLDER_REPO:
        checks.append(
            Check("github repo", WARN, "repository.github is still the placeholder 'owner/name'")
        )
    return checks


def _repo_checks(
    config: FactoryConfig, git: Git, need_remote: bool, remote_severity: str
) -> list[Check]:
    checks: list[Check] = []
    if not git.available():
        return [Check("git", FAIL, "git is not on PATH")]
    checks.append(Check("git", PASS, "found on PATH"))
    repo = config.repo_path
    if not repo.is_dir():
        return [*checks, Check("repository", FAIL, f"repository.path does not exist: {repo}")]
    if not git.is_repo(repo):
        return [*checks, Check("repository", FAIL, f"{repo} is not a git repository")]
    checks.append(Check("repository", PASS, "git repository found"))
    if git.branch_exists(repo, config.base_branch):
        checks.append(Check("base branch", PASS, f"'{config.base_branch}' exists"))
        checks += _unpushed_checks(config, git)
    else:
        checks.append(Check("base branch", FAIL, f"branch '{config.base_branch}' does not exist"))
    clean, detail = git.is_clean(repo)
    if clean:
        checks.append(Check("working tree", PASS, "clean"))
    else:
        checks.append(
            Check("working tree", FAIL, f"uncommitted changes, commit them first: {detail[:120]!r}")
        )
    hooks = _commit_hooks(git, repo)
    if hooks:
        detail = (
            f"{', '.join(hooks)}: not run for the factory's own commit and push, so CI must check"
        )
        checks.append(Check("git hooks", WARN, detail))
    if need_remote:
        result = git.run(["remote", "get-url", "origin"], repo)
        if result.exit_code == 0:
            checks.append(Check("git remote", PASS, "'origin' is configured"))
        else:
            checks.append(Check("git remote", remote_severity, "no 'origin' remote to push to"))
    return checks


def _commit_hooks(git: Git, repo: Path) -> list[str]:
    """The project's hooks that would run for a commit or a push."""
    result = git.run(["config", "--get", "core.hooksPath"], repo, own_settings=False)
    folder = repo / (result.stdout.strip() or ".git/hooks")
    names = ("pre-commit", "commit-msg", "prepare-commit-msg", "pre-push")
    return [name for name in names if (folder / name).is_file()]


def describe_commits(commits: list[str], limit: int = 5) -> str:
    """A short, one-line list of commits for messages."""
    more = f"; and {len(commits) - limit} more" if len(commits) > limit else ""
    return "; ".join(commits[:limit]) + more


def _unpushed_checks(config: FactoryConfig, git: Git) -> list[Check]:
    """Warn early: publishing refuses a base with commits that origin does not have."""
    base = config.base_branch
    try:
        commits = git.unpushed(config.repo_path, f"refs/heads/{base}", base)
    except GitError as exc:
        return [Check(BASE_PUSHED, WARN, f"cannot compare with origin: {exc}")]
    if commits is None:
        return []
    if not commits:
        return [Check(BASE_PUSHED, PASS, f"no local-only commits on '{base}'")]
    return [
        Check(
            BASE_PUSHED,
            WARN,
            f"{len(commits)} commit(s) on '{base}' are not on origin, so a run cannot be "
            f"published until you push them: {describe_commits(commits)}",
        )
    ]


def _harness_checks(
    config: FactoryConfig,
    harnesses: HarnessFactory,
    which: Callable[[str], str | None],
    remote: bool,
) -> list[Check]:
    checks: list[Check] = []
    for name in sorted(config.used_harnesses()):
        try:
            harness: Harness = harnesses(name)
        except HarnessError as exc:
            checks.append(Check(f"harness {name}", FAIL, str(exc)))
            continue
        path = harness.locate()
        if path is None:
            checks.append(Check(f"harness {name}", FAIL, f"'{name}' is not on PATH"))
            continue
        checks.append(Check(f"harness {name}", PASS, path))
        if not remote:
            continue
        status = harness.auth_status()
        if status is None:
            checks.append(Check(f"auth {name}", WARN, "no status command; sign-in not checked"))
        elif status[0]:
            checks.append(Check(f"auth {name}", PASS, status[1]))
        else:
            checks.append(Check(f"auth {name}", FAIL, f"not signed in: {status[1]}"))
    return checks


def live_checks(
    config: FactoryConfig, harnesses: HarnessFactory, earlier: list[Check], make_code: CodeFactory
) -> list[Check]:
    """Ask every agent and model the blueprint uses to repeat a random code word.

    This is the same read-only call a stage makes, so it proves that the prompt arrives and the
    answer can be read. It costs a few tokens per agent and does not try writing files.
    """
    failed = {c.name for c in earlier if c.status == FAIL}
    if failed & {"git", "repository"}:
        return [Check("live", WARN, "not tried: the repository check failed")]
    checks: list[Check] = []
    for name, model in sorted({(w.harness, w.model or "") for w in config.used_workers()}):
        label = f"live {name}" + (f" ({model})" if model else "")
        if failed & {f"harness {name}", f"auth {name}"}:
            checks.append(Check(label, WARN, "not tried: an earlier check of it failed"))
        else:
            checks.append(_live_check(config, harnesses(name), label, model or None, make_code()))
    return checks


def _live_check(
    config: FactoryConfig, harness: Harness, label: str, model: str | None, code: str
) -> Check:
    prompt = (
        "This is a connection test. Do not read files or run anything. "
        f'The code word is {code}. Set "summary" to exactly that code word, "route" to "", and '
        f'"outputs" and "questions" to [].\n\n# Output contract\n{contract.CONTRACT_TEXT}\n'
    )
    timeout = min(config.timeout, LIVE_TIMEOUT)
    try:
        result = harness.invoke(
            prompt,
            cwd=config.repo_path,
            timeout=timeout,
            schema=contract.load_schema("stage-result"),
            model=model,
        )
        if result.timed_out:
            return Check(label, FAIL, f"no answer within {timeout}s")
        if result.exit_code != 0:
            detail = " ".join(result.stderr.split())[-300:]
            return Check(label, FAIL, f"exited {result.exit_code}: {detail or 'no message'}")
        answer = contract.parse_stage_result(harness.extract(result)).summary
    except (HarnessError, OutputInvalid, ProcessStartError) as exc:
        return Check(label, FAIL, str(exc)[:300])
    if answer.strip(" \n.\"'`") != code:
        return Check(
            label,
            FAIL,
            f"answered without the code word, so it may not see its prompt: {answer[:80]!r}",
        )
    used = harness.usage(result)
    detail = (
        f"repeated the code word in {result.duration:.0f}s; "
        f"model {used.model or 'not reported'}; tokens {describe_tokens(used.total_tokens)}"
    )
    if same_model(model, used.model) is False:
        return Check(label, WARN, f"another model answered: {detail}")
    return Check(label, PASS, detail)


def _is_store_placeholder(exe: str, runner: ProcRunner) -> bool:
    """True for the Windows ``python`` alias that only offers to open the Microsoft Store.

    A Python really installed from the Store lives in the same folder, so ask it to run.
    """
    path = exe.replace("\\", "/").lower()
    if "/microsoft/windowsapps/" not in path or not path.rsplit("/", 1)[1].startswith("python"):
        return False
    try:
        return runner([exe, "--version"], timeout=30).exit_code != 0
    except ProcessStartError:
        return True


def _engine_checks(
    config: FactoryConfig, which: Callable[[str], str | None], runner: ProcRunner
) -> list[Check]:
    if config.engine == "kit":
        found = which(KIT_BINARY)
        if found:
            return [Check("engine kit", PASS, found)]
        return [
            Check("engine kit", FAIL, f"'{KIT_BINARY}' is not on PATH (use engine = \"builtin\")")
        ]
    checks = [_command_check(config, "test command", config.test_cmd, which, runner)]
    if config.setup_cmd.strip():
        checks.append(_command_check(config, "setup command", config.setup_cmd, which, runner))
    elif links := linked_packages(config.runs_dir / "run", config.repo_path):
        checks.append(
            Check(
                "setup command",
                FAIL,
                f"node_modules links to {', '.join(links[:3])} in this repository, so tests would "
                'run on the old code; set repository.setup_cmd, for example "npm ci"',
            )
        )
    elif (needed := _node_setup(config.repo_path)) and not _finds_node_modules(config):
        checks.append(
            Check(
                "setup command",
                WARN,
                "tests run in a fresh copy, which has no node_modules; set "
                f'repository.setup_cmd = "{needed}"',
            )
        )
    return checks


def _node_setup(repo: Path) -> str:
    """The command that installs what ``package.json`` needs, or "" when it needs nothing."""
    try:
        data = json.loads((repo / "package.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    if not isinstance(data, dict) or not (data.get("dependencies") or data.get("devDependencies")):
        return ""
    locks = {
        "package-lock.json": "npm ci",
        "pnpm-lock.yaml": "pnpm install --frozen-lockfile",
        "yarn.lock": "yarn install --frozen-lockfile",
    }
    return next((cmd for lock, cmd in locks.items() if (repo / lock).is_file()), "npm install")


def _finds_node_modules(config: FactoryConfig) -> bool:
    """Node looks in every parent folder, so copies kept inside the repository find its modules."""
    return (
        config.runs_dir.resolve().is_relative_to(config.repo_path)
        and (config.repo_path / "node_modules").is_dir()
    )


def _command_check(
    config: FactoryConfig,
    name: str,
    command: str,
    which: Callable[[str], str | None],
    runner: ProcRunner,
) -> Check:
    """Resolve the command exactly as a run does, then ask whether it can do its job."""
    repo = config.repo_path
    try:
        ready = resolve(command, which=which, repo=repo, cwd=repo)
    except CommandNotFound as exc:
        return Check(name, FAIL, f"{exc} (from {command!r})")
    if _is_store_placeholder(ready.argv[0], runner):
        return Check(
            name,
            FAIL,
            f"{command!r} would start the Microsoft Store placeholder, not a real Python; use the "
            "'py' launcher, a virtual environment in .venv, or a full path to python.exe",
        )
    problem = problem_with(ready, cwd=repo, runner=runner) if repo.is_dir() else None
    if problem:
        return Check(name, FAIL, f"{problem} (from {command!r})")
    where = " (the project's own environment)" if ready.from_project else ""
    return Check(name, PASS, f"starts {ready.argv[0]}{where}")


def _github_checks(config: FactoryConfig, github: GitHubClient | None, remote: bool) -> list[Check]:
    if github is None or not github.available():
        return [Check("gh", FAIL, "gh is not on PATH")]
    checks = [Check("gh", PASS, "found on PATH")]
    if not config.github or config.github == PLACEHOLDER_REPO:
        checks.append(
            Check(
                "github repo",
                FAIL,
                "repository.github is unset or still the placeholder 'owner/name'",
            )
        )
        return checks
    checks.append(Check("github repo", PASS, config.github))
    if not remote:
        return checks
    ok, detail = github.auth_ok()
    if not ok:
        checks.append(Check("gh auth", FAIL, f"gh is not authenticated: {detail}"))
        return checks
    checks.append(Check("gh auth", PASS, detail))
    try:
        exists = github.label_exists(config.github, config.label)
    except GitHubError as exc:
        checks.append(
            Check("label", FAIL, f"cannot look up label '{config.label}': {exc} {exc.detail}")
        )
        return checks
    if exists:
        checks.append(Check("label", PASS, f"'{config.label}' exists in {config.github}"))
    else:
        checks.append(
            Check(
                "label",
                FAIL,
                f"label '{config.label}' does not exist in {config.github}; it is needed for "
                f"issues and for publishing: gh label create {config.label} --repo {config.github}",
            )
        )
    return checks


def run_doctor(
    config_path: Path,
    *,
    harnesses: HarnessFactory,
    github: GitHubClient | None,
    git: Git,
    which: Callable[[str], str | None] = shutil.which,
    runner: ProcRunner = run_process,
    offline: bool = False,
    live: bool = False,
    make_code: CodeFactory = new_code,
) -> list[Check]:
    """Validate the config, then check the environment it needs."""
    try:
        config = load_config(config_path)
    except ConfigError as exc:
        return [Check("config", FAIL, problem, area="config") for problem in exc.problems]
    checks = [
        Check(
            "config",
            PASS,
            f"{config_path.name} is valid ({len(config.blueprint.stages)} stages)",
            "config",
        )
    ]
    checks += environment_checks(
        config,
        harnesses=harnesses,
        github=github,
        git=git,
        which=which,
        runner=runner,
        need_repo=True,
        need_github=True,
        need_remote=True,
        check_remote=not offline,
        remote_severity=WARN,
    )
    if live:
        checks += live_checks(config, harnesses, checks, make_code)
    return checks


def doctor_exit_code(checks: list[Check]) -> int:
    """0 when nothing failed, 20 for config failures, 30 for environment failures."""
    failed = [c for c in checks if c.status == FAIL]
    if not failed:
        return 0
    if any(c.area == "config" for c in failed):
        return exit_code_for(Status.CONFIG_INVALID)
    return exit_code_for(Status.PREFLIGHT_FAILED)
