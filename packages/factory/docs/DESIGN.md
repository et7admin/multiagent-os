# multiagent-factory: design (v0.1)

A local-first, open-source **software factory**. GitHub issues go in. Draft pull requests come out, each one triaged, optionally specified, implemented inside a test gate, reviewed by a different AI family, and handed to a human. **The factory never merges.**

Its shape follows Warp Factories: a foreman, stage workers, blueprint routes, human gates and scorers. Those ideas come from Warp's MIT-licensed `warp-factory-examples` and `common-skills`. The two differences: it runs on your own machine with the agent CLIs you already pay for (`claude`, `codex`, `agy`), and it needs no hosted service.

## Principles (non-negotiable)

1. **Failures look like failures.** A missing tool, an auth failure, a timeout, invalid worker output or a failed test stops the run with a **named status and exit code**. A denied action stops it with `agy` and the kit; with `claude`, which is often refused something harmless, the draft lists it; `codex` does not report it. The factory never falls back to simulated output.
2. **Verify by running, not by trusting.** A worker saying "tests pass" is not evidence. Only the gate's own test run is evidence.
3. **Cross-family review.** The family that implemented a change may not be its only reviewer.
4. **Humans own decisions.** Spec approval, judgment calls and merging belong to people. Gates pause the run and persist state.
5. **Everything is recorded.** Every stage writes its prompt, raw output, parsed result and timing to the run folder.
6. **Small and dependency-free.** The runtime uses the Python 3.12+ standard library only (`tomllib`, `subprocess`, `json`, `argparse`). Dev-only: `pytest`, `ruff`, `mypy`.

## Concepts

| Concept | File | Meaning |
|---|---|---|
| Factory | `factory.toml` | Name, repositories, defaults, intake rules and the blueprint (stages + routes + gates). |
| Worker | `workers/<name>/worker.md` | Markdown with frontmatter (`description`, `role`, `harness`, `model`, `skills`). The body is the worker's standing instructions. |
| Skill | `skills/<name>/SKILL.md` | Agent Skills format (`name`, `description` frontmatter). A worker lists the skills it uses; their text is appended to its prompt. |
| Scorer | `scorers/<name>/scorer.md` | Frontmatter: `description`, `stages`, `labels` (value / description / score), `passing_score`, `sampling_rate`, `harness`. The body is the judging instruction. |
| Run | `.factory/runs/<run-id>/` | One work item's journey through the blueprint. |

### `factory.toml` (schema v1)

```toml
schema_version = 1
name = "example"
label = "factory:example"          # issues need this label to be picked up; PRs get it too

[repository]
path = "."                          # local checkout the factory works in
github = "owner/name"               # used by gh for issues and PRs
base_branch = "main"
test_cmd = "python -m pytest -q"
protected = ["tests/**", ".github/**", "**/conftest.py"]   # builtin engine only

[defaults]
harness = "claude"                  # claude | codex | agy
timeout = 1800                      # seconds per worker invocation

[implement]
engine = "builtin"                  # builtin | kit (multiagent-kit run, experimental)
reviewer = "codex"                  # passed to the kit, or used by the builtin engine's review stage
max_attempts = 3

[blueprint]
start = "intake"

[blueprint.stages.intake]
worker = "foreman"
prompt = "..."
routes = [
  { to = "end",       when = "The request is not for this factory." },
  { to = "triage",    when = "Cause or scope is unknown." },
  { to = "spec",      when = "The work is large or ambiguous." },
  { to = "implement", when = "Scope is clear and small." },
]

[blueprint.stages.spec]
worker = "spec"
prompt = "..."
gate = { name = "spec-review", prompt = "Ask the requester to approve, change or cancel the spec." }
routes = [ ... ]

[blueprint.stages.implement]
kind = "implement"                  # special: runs the implementation engine, not a plain worker
routes = [ { to = "review", when = "The gate passed." } ]
```

Stage kinds: `worker` (default), `implement`, `pr` (open/update the draft PR) and the terminal pseudo-stage `end`.

Validation at load time is strict. Each of these is a `config_invalid` error naming the key:
- an unknown key;
- a route to a stage that doesn't exist;
- a stage that can't be reached from `start`;
- a missing worker file;
- a skill listed but not found;
- `engine = "builtin"` without a `test_cmd`.

## Run lifecycle

```
factory run --issue 42      (or --request "text")
  preflight -> load config -> create run record -> stage loop -> final status
```

**Stage loop.** For the current stage:

1. **Build the prompt:**
   - the worker body;
   - the skill texts;
   - the stage prompt;
   - the work item (issue title, body and comments via `gh`, or the request text);
   - prior stage outputs;
   - any human answer;
   - the allowed routes, each as `to` + `when`;
   - the output contract.
2. **Invoke the harness** (see Harnesses) with the prompt on stdin, a timeout, and no shell.
3. **Parse the result.** The worker must return JSON matching `stage-result.schema.json`: `{"route": "<to>", "summary": "...", "outputs": {...}, "questions": [{"question", "options", "recommendation", "reason"}]}`. The route must be one of this stage's allowed `to` values; anything else is `worker_output_invalid`.
4. **If the stage has a gate**, then once the worker finishes, the run stops with status `waiting_on_human`:
   - The gate question, the summary and the worker's `questions` are written to the record.
   - With `--post`, they are also posted as an issue comment through `gh`.
   - Each question carries the known choices, the one the worker recommends, and why. `--accept-recommended` answers the gate with every recommendation; it is refused if any question lacks one.
   - `factory resume <run-id> --answer "..."` continues the run. The foreman re-runs routing for that stage, with the answer included, to pick the route.
5. **Append the event** to `events.jsonl` and update `state.json`.
6. **Record the call:** the model asked for, the model the CLI reported, and its tokens go to `state.json`, the stage's `meta.json`, `factory status` and the PR body. `factory report` adds up the tokens per harness. What a CLI does not report stays unknown.
7. **Cap the loop:** at most `max_stage_visits` per stage (default 3) and 20 transitions per run. Exceeding either is `loop_limit`.

**Implement stage:**
- **`engine = "kit"`:** shell-free call to `multiagent-kit run --repo <path> --goal <goal> --engine <claude|agy> --reviewer <reviewer> --json`.
  - The goal is the issue plus the approved spec plus prior review findings.
  - Parse the last stdout line as JSON: `status`, `exit_code`, `record_path`, `run_id`.
  - Map kit statuses to routes: `passed` or `passed_unreviewed` → success; everything else → `implement_failed`, with the kit status recorded.
  - The kit's branch `team/<id>` becomes the PR branch.
- **`engine = "builtin"`** (a lighter gate for people without the kit):
  - Create a git worktree on branch `factory/<run-id>` from `base_branch`.
  - Run `setup_cmd` (if set) and the test command once as a baseline, and note how many tests passed.
  - Invoke the implementer worker's harness inside the worktree.
  - Commit the change without machine-made files, then reject the attempt if:
    - the diff is empty;
    - it touches a protected path that already existed;
    - added lines contain skip markers (`changes.FORBIDDEN_ADDED`);
    - it changes a file that decides how tests run (`changes.TEST_SETUP` and the rules beside it);
    - it contains a key or a path in the home folder;
    - the builder's answer is unreadable or does not choose the finished route.
  - Check out the commit in a fresh worktree, run `setup_cmd` and `test_cmd` there, and require exit code 0 and no fewer passing tests than the baseline.
  - On failure, retry with the last 8 KB of output, up to `max_attempts`.
  - The README must state that the builtin engine is not a security sandbox.

**Review stage:** a normal worker stage whose worker uses a **different harness family** from the implementer. Config validation enforces this; a violation is `config_invalid: cross-family`. It reviews the diff (`git diff base...branch`, passed on stdin) and returns routes such as `implement` (with findings) or `handoff`.

**PR stage:**
- Fetch `origin/<base_branch>` and refuse (`publish_failed`, resumable) if the run started from commits that origin does not have.
- `git push -u origin <branch>`. Never push the base branch, and never force-push.
- `gh pr create --draft --label <label>`, with a body that holds:
  - the summary;
  - the checks that actually ran, with their exit codes;
  - the review verdict;
  - a "Not verified" section.
- If the PR exists, update its body instead.
- The push is the only remote write besides issue comments. It runs only if `--publish` is passed (or `publish = true` is set in config); otherwise the stage stops with `waiting_on_human`, saying the branch is ready locally.

**Retry:** `factory retry <run-id>` runs the failed stage again after `worker_failed`, `worker_output_invalid`, `implement_failed` or `interrupted`, or when the record still says `running` and no command holds it.
- Finished stages are kept, and the failed visit does not count towards `max_stage_visits`.
- The worker is told why the last try failed. The builtin engine continues in the same worktree; the kit engine starts a fresh kit run.
- If only the routing after a human answer failed, the recorded answer is routed again. A gate nobody answered is never passed.
- It is refused, like `resume`, if the configured reviewer now uses a harness that wrote code in this run.

**Handoff:** a worker stage with a gate. The final status is `handed_off`.

## Statuses and exit codes

| Status | Exit | When |
|---|---|---|
| `handed_off` | 0 | Draft PR exists (or branch ready) and the handoff gate is open. |
| `ended` | 0 | Routed to `end` (not for this factory, or cancelled). |
| `waiting_on_human` | 10 | Paused at a gate. |
| `config_invalid` | 20 | Bad `factory.toml` / worker / skill / scorer. |
| `preflight_failed` | 30 | Missing tool, not signed in, dirty repo, missing label, gh not authenticated. |
| `worker_failed` | 40 | Harness non-zero exit, timeout or crash. |
| `worker_output_invalid` | 41 | Output isn't valid JSON or has an illegal route. |
| `implement_failed` | 50 | The engine didn't pass the gate. |
| `publish_failed` | 60 | Push or PR creation failed. |
| `loop_limit` | 70 | Visit or transition cap hit. |
| `interrupted` | 130 | Stopped by the user. |
| `internal_error` | 99 | Unexpected exception (traceback recorded). |

## Harnesses

Interface: `invoke(prompt: str, *, cwd: Path, timeout: int, schema: dict | None, model: str | None) -> HarnessResult(exit_code, stdout, stderr, duration, timed_out)`.

| Harness | Command (list form, no shell, prompt on stdin) |
|---|---|
| `claude` | `claude -p --output-format json --json-schema <schema> --permission-mode acceptEdits --no-session-persistence [--model M]`. Read-only stages (anything other than implement) add `--tools "Read,Glob,Grep"`. Parse the JSON envelope's `structured_output` (falling back to `result`); `is_error: true` means `worker_failed`. |
| `codex` | `codex exec - --sandbox read-only --ephemeral --output-schema <file> [-m M]` for read-only stages. Use `--sandbox workspace-write` only for the builtin implement engine. Take the final message from stdout. |
| `agy` | `agy --input-format text --output-format json --json-schema <schema>` with the prompt on stdin. Never `-p`: it makes `agy` ignore stdin. Parse the envelope: `structured_output`, else JSON in `response`. |

Harness lookup uses `shutil.which`, and a missing binary is `preflight_failed`. Kill the whole process tree on timeout: on Windows, start the process with `CREATE_NEW_PROCESS_GROUP` and run `taskkill /T /F`. Tests use a `FakeHarness` that returns scripted outputs; production code never imports it.

## Scoring (self-improvement loop, v0.1 = measurement only)

- **`factory score <run-id>`:**
  - For each scorer whose `stages` include a stage this run visited, a sampling roll decides whether it runs: `sampling_rate`, seeded by the run ID so it's reproducible.
  - It invokes the scorer's harness with the scorer body, the work item, the stage outputs and the diff.
  - Output is `{"label": "...", "reason": "..."}`, and the label must be one the scorer defines.
  - The result goes to `scores.jsonl`.
- **`factory report`:** pass rate per scorer, statuses per stage and mean durations across `.factory/runs/`. Output is plain text or `--json`.
- Changing prompts from scores is **not** automatic in v0.1. The report says which scorers fail most, and humans edit workers and skills.

## CLI

```
factory init [--path DIR] [--example single-repo|issue-to-pr]   # writes factory.toml, workers/, skills/, scorers/
factory doctor [--json] [--offline | --live]                      # config validation + tool/auth checks
factory intake [--limit N] [--json]                               # open issues with the label and no open factory run
factory run (--issue N | --request TEXT) [--publish] [--post] [--json] [--dry-run]
factory resume RUN_ID (--answer TEXT | --accept-recommended) [--publish] [--post] [--json]
factory retry RUN_ID [--publish] [--post] [--json]                # run the failed stage again
factory status [RUN_ID] [--json]
factory score RUN_ID [--json]
factory report [--json]
```

With `--json`, the last stdout line is `{"run_id", "status", "exit_code", "record_path"}`. `--dry-run` prints the resolved blueprint and the first stage's prompt, and writes nothing.

## Package layout

```
multiagent_factory/
  __init__.py  __main__.py  cli.py
  config.py        # factory.toml + worker/skill/scorer loading + validation
  frontmatter.py   # tiny strict YAML-subset frontmatter parser (scalars, lists, list of maps)
  blueprint.py     # stage graph, reachability, route validation
  harness.py       # Harness protocol, Claude/Codex/Agy implementations, process-tree kill
  github.py        # gh wrapper: issue fetch, comment, PR create/update, label check
  engine.py        # kit adapter + builtin gated engine + the shared test gate
  changes.py       # what a change may contain
  testrun.py       # finding the test command, its environment, fresh copies
  outgoing.py      # cleaning text before it is posted
  runner.py        # stage loop, gates, resume, records
  records.py       # run id, state.json, events.jsonl, atomic writes
  usage.py         # models and tokens, as each CLI reports them
  scoring.py       # scorers, sampling, report
  doctor.py
  schemas/stage-result.schema.json  schemas/score.schema.json
  templates/       # what `factory init` writes (packaged data)
examples/single-repo/   examples/issue-to-pr/   (complete factories, copied from templates)
skills/                 # adapted MIT skills from warpdotdev/common-skills (see NOTICE)
tests/                  # fast, hermetic: FakeHarness, fake gh, temp git repos; no network, no real agents
```

## Out of scope for v0.1 (documented as roadmap)

- Slack and Linear intake.
- Webhooks and an always-on daemon (use a scheduled task or GitHub Action that calls `factory intake` + `factory run`).
- Cloud runners and multi-repo work items.
- Automatic prompt self-improvement.
- A web dashboard.

## Deviations

Where the real CLIs, or building the thing, showed that this document needed adjusting for v0.1. Each item says what the code does instead.

### Contract changes

1. **`outputs` wire format.** The stage-result schema (`schemas/stage-result.schema.json`) asks for `outputs` as a list of `{"name", "value"}` string pairs, not a free-form object. Strict structured-output validators (as used by `codex exec --output-schema`) reject free-form objects. A plain object is still accepted when parsing, and in memory `outputs` is a `dict[str, str]`. This matches design intent, but the byte-level shape differs from the example in "Run lifecycle".
2. **Final gates.** "Handoff: a worker stage with a gate. The final status is `handed_off`" needed a way to say which gate ends the run instead of pausing it. A gate may set `final = true`: the worker runs, the gate text is recorded (and posted with `--post`), and the run ends as `handed_off` (exit 0). A final gate's routes may only go to `end`. A handed-off run cannot be resumed.
3. **Gated worker output.** On a stage with a gate the worker is told to return `"route": ""`. An empty route, or any legal route, is accepted and ignored; the route is chosen after the human answers, by the foreman. An illegal non-empty route is `worker_output_invalid`.
4. **Extra config keys** (all optional): `defaults.publish` (the `publish = true` of the push rule), `blueprint.max_stage_visits` (default 3), `blueprint.max_transitions` (default 20) and `blueprint.foreman` (default `foreman`, the worker that routes after a gate).
5. **Stage rules the loader enforces**: `implement` and `pr` stages have exactly one route; `gate` is only allowed on worker stages; every stage needs at least one route; route targets are unique per stage.
6. **Statuses.** `dry_run` (exit 0) is reported by `--dry-run --json`. `running` exists in `state.json` while a run is in flight and has no exit code. Usage errors exit 2 (`argparse`).
7. **Paused and resumable.** `waiting_on_human` covers both a gate and the PR stage stopping because `--publish` was not passed. `resume` also retries a run that ended `publish_failed`; the retry re-runs only the PR stage.
8. **Preflight failures create no run record.** The lifecycle runs preflight before it creates the record, so a `preflight_failed` result has `run_id` and `record_path` set to `null` in the `--json` line.

### Harnesses

9. **`invoke` gains `writable`.** `invoke(prompt, *, cwd, timeout, schema, model, writable=False)`. `writable=True` is used only by the builtin implement engine (`codex --sandbox workspace-write`, `claude` without the `--tools` limit, `agy --mode accept-edits`). Harnesses also expose `locate`, `auth_status` and `extract` (turn a finished invocation into the JSON object).
10. **`agy`.** `agy --help` shows no read-only mode, so read-only stages for `agy` rest on the prompt, not on the CLI. The adapter passes the JSON schema inline and reads the JSON envelope; a non-`SUCCESS` status or a denied action is `worker_failed`.
11. **`claude`.** The JSON schema is passed inline (`--json-schema <string>`), as `claude --help` documents; `agy` documents a file option but `claude` does not.
12. **Sign-in checks.** Preflight and `factory doctor` run `claude auth status` and `codex login status`; `agy` has no status command, so its sign-in is reported as not checked (`WARN`). `factory doctor --offline` skips every check that contacts an account.

13. **What "reported" means.** `claude` names the models in its result. `codex` prints the model it is configured to use, which is not proof of what the provider served. `agy` reports tokens but no model. The kit records tokens but no models. `claude`, `agy` and kit counts leave out cached input; `codex` prints one total and does not say how it treats cached input. A reported model that differs from the one asked for is logged, recorded as a `model_mismatch` event and listed under "Not verified" in the PR; it does not stop the run.
14. **Live check.** `factory doctor --live` sends each harness and model a random code word through the same read-only call a stage uses. It uses some tokens and does not test writing files.

### Engines

15. **Kit engine limits.** The kit's `--engine` accepts only `claude` or `agy`, and `--reviewer` only `claude`, `codex` or `both`. Config validation rejects other combinations as `config_invalid`. The goal passed to `--goal` is clipped to 20,000 characters (command-line length) and the full text is saved as `kit-goal.md`. A process exit code that disagrees with the JSON `exit_code` is treated as a failure. Each implement visit starts a fresh kit run from the base branch.
16. **`implement.reviewer`.** For `builtin` there is no engine-internal review; the review stage is a blueprint stage. `reviewer` is validated for cross-family, and it is the default harness for workers with `role: review` that do not set one. `reviewer = "both"` is kit-only.
17. **Builtin continues on one worktree.** A second visit to the implement stage (after review findings) continues on the same branch and worktree and skips the baseline run. The protected-path and skip-marker checks compare against the base commit cumulatively, so a later attempt can repair an earlier violation.
18. **Push refspec.** The push is `git push -u origin refs/heads/<branch>:refs/heads/<branch>`. No force flag exists in the code.

### Stages and scoring

19. **Read-only spec stage.** Because non-implement stages are read-only, the spec worker returns its spec in `outputs` (name `spec`) instead of writing `specs/<id>/PRODUCT.md`. The factory shows it at the gate and passes the approved text to the implementer. The adapted skills say so.
20. **Scorers.** `sampling_rate` is a percentage from 0 to 100. A scorer is skipped when none of its `stages` ran, when it already scored the run, or when the sampling roll says no. If the diff cannot be computed (for example the branch was deleted after merge) the score is still recorded, with `diff_available: false`.
21. **Intake.** `factory intake` skips issues that already have a run record, except runs that ended `config_invalid` or `preflight_failed` (no agent work happened), so a scheduled intake does not loop on a failing issue.
22. **Extra modules.** `statuses.py` (status table and error types), `proc.py` (process runner and tree kill) and `contract.py` (prompt assembly and result parsing) sit beside the layout above, so `harness.py`, `github.py` and `engine.py` do not import each other for basics.

### After the audit of 2026-12-27

23. **Pause kind `request`.** Before the first implement stage, an issue whose author GitHub does not call `OWNER`, `MEMBER` or `COLLABORATOR` pauses the run unless the newest answer is a plain go-ahead (`build`, `approved` and similar). Code compares the word; no foreman is asked, because a foreman has read the stranger's text. `gh issue view` does not give the author's association, so a second call to the API reads it; if it cannot be read, the author counts as a stranger.
24. **Run lock.** `.factory/runs/<id>/lock` is held with an operating-system lock while a command works on the run. The lock ends with the process, so a run that still says `running` without a lock was cut off and may be retried.
25. **A changed read-only stage.** If a read-only worker leaves files or commits in the run's worktree, they are put back and a warning is logged. Publishing also compares the branch with the commit that was tested.
26. **Same test gate for both engines.** After the kit reports success, the factory applies its rules about test setup and private data, and repeats `test_cmd` on a fresh copy when it is set.

### Not verified

- `codex`, `agy` and `gh` were first used for real on 2026-12-21; two small changes have been made since. No real `claude` worker or `multiagent-kit` run has been made; their flags come from `--help` output and the kit's usage guide.
- `codex exec --output-schema` may apply stricter schema rules than documented; the stage-result schema was accepted in the first real run.
- The first real run (2026-12-21) showed that `agy -p` ignores stdin. The adapter now uses `--input-format text`, checked against `agy` 1.6.1.
- On Windows, `codex` resolves to a `.CMD` shim. Arguments pass through `cmd.exe`; the codex argument list contains no shell metacharacters and the prompt goes on stdin, but a path with unusual characters has not been tried.
- The suite was run on Python 3.14 on Windows. 3.12, 3.13 and Linux are exercised by CI, not locally.
27. **One commit.** The builtin engine resets softly to the base commit and commits once, after every attempt. That removes rejected attempts from what is pushed and takes in commits the agent made itself, on whatever branch. The rules about keys also read every commit in the range, for the kit's branches.
28. **Imports from the copy.** `PYTHONPATH` always names the copy. For Python test commands the factory also asks that Python which folders it imports from (including the hooks of editable installs) and points each one inside the checkout, or inside an older run, to the same folder in the copy. Node has no such switch, so a run stops when `node_modules` links to packages of the checkout and `setup_cmd` is not set.
29. **Nothing outlives its command.** On Windows each command runs in a job object that ends everything in it when the factory closes it or dies (`winjob.py`). Elsewhere the process group is killed after the command. `SIGTERM`, `SIGHUP` and a closed console window count as Ctrl+C.
