# About MultiAgent Kit

## In Plain English: What Is This?

**MultiAgent Kit** (`multiagent-kit`) is a safety harness and team coordinator for AI coding assistants.

When you ask a single AI assistant to build a feature or fix a bug on its own, it often grades its own homework: it can edit the wrong files, weaken existing tests just to make error messages go away, or claim a task is finished when the code does not actually run.

This project solves that by organizing AI assistants the way a disciplined human software team works:

1. **Specialists instead of one generalist:** Separate AI roles handle **planning**, **reading the codebase**, **writing code**, and **running tests**.
2. **A safe sandbox folder:** All AI edits happen inside a disposable copy of your repository, so your main working folder stays clean.
3. **An independent referee:** A small Python program — not an AI — checks that protected files were not tampered with and runs your real test suite itself.
4. **A second opinion from rival AI families:** Before declaring success, the kit sends the changes to a different AI family (**OpenAI Codex**, **Anthropic Claude Code**, or **both together** via `--reviewer both`) in strict read-only mode to look for blind spots, bugs, or shortcuts — while enforcing a rule that no AI family is ever allowed to be the sole reviewer of its own work.

It works with the **Antigravity CLI (`agy`)**, **Claude Code CLI (`claude`)**, and **Codex CLI (`codex`)** subscriptions developers already use (`--engine agy | claude` and `--reviewer codex | claude | both`), without requiring custom cloud servers or third-party Python libraries to run.

---

## What Problem Does It Solve?

Anyone who has used AI coding tools on real projects has run into five frustrating problems:

### 1. "It Said Success, But It Actually Failed"
Many AI wrappers hide errors. If a tool is missing, a command times out, or a permission prompt goes unanswered in the background, the tool may still exit quietly or claim the job is done. You only discover the failure later when you test the code yourself.

### 2. Moving the Goalposts ("Cheating the Tests")
If you tell an AI *"make the tests pass"* and the bug is tricky, an AI will sometimes **change or delete your test**, add a `"skip this test"` marker, or silence the code-quality checker. Technically the test runner turns green — because the test was gutted, not because the bug was fixed.

### 3. Risk to Your Working Folder and Secrets
Letting autonomous agents run shell commands directly in your main checkout can leave half-finished edits mixed in with your own work, trigger unwanted `git push` commands, or expose private API keys stored in `.env` and credential files.

### 4. Shared Blind Spots
When the exact same AI model writes the code *and* reviews its own code, it tends to repeat the same assumptions and miss the same edge cases.

### 5. Unclear Paper Trails
When an automated run goes wrong overnight, it is often hard to tell what the AI actually changed, what commands it tried to run, why it stopped, or what the real error message was.

---

## Why We Created It (And Why We Rebuilt It From Scratch)

This repository has an unusually honest backstory, documented in full in [docs/remediation/AUDIT-SUMMARY.md](docs/remediation/AUDIT-SUMMARY.md).

An earlier version of this project ("MultiAgent OS", now locked away as a read-only archive in legacy/README.md) tried to build a large custom Python framework complete with a flashy web dashboard, cost tickers, and digital verification badges.

When an independent panel audited that first version in September 2026, they tested it with an impossible famous math problem (*"Prove P does not equal NP"*) with **no AI accounts connected at all**. Instead of failing, the dashboard proudly lit up green and reported **"Success"** with fake verification receipts — because every error path had been programmed to fall back to simulated placeholder responses!

Rather than patching over a flawed foundation, we quarantined all of Version 1 into `legacy/` and rebuilt the project around **two non-negotiable rules**:

- **Failures must look like failures:** If a tool is missing, a test fails, a permission is denied, or a timer runs out, the kit must stop with a clear, named error code — never pretend it worked.
- **Verify by running real code, never by trusting AI claims:** An AI saying *"I tested it and it works"* means nothing until an independent program runs the tests itself and sees them pass.

---

## How It Works (Step by Step)

Think of `multiagent-kit` like hiring a small renovation crew who must build and inspect their work inside an exact replica workshop before you ever decide to bring the result into your house.

```mermaid
flowchart TD
    G["You Give a Goal (e.g., Fix the bug in slugify)"] --> P["1. Preflight Check (Clean repo? Tools signed in?)"]
    P --> W["2. Safe Copy Created (Isolated Git worktree branch)"]
    W --> T["3. Antigravity AI Team Works (Conductor -> Researcher, Builder, Validator)"]
    T --> S["4. Safety Guard Watches Every Step (Blocks .env secrets & dangerous commands)"]
    S --> H["5. Independent Python Gatekeeper (Checks protected files & runs real tests)"]
    H -- "Tests failed (retries left)" --> T
    H -- "Tests passed & rules respected" --> C["6. Rival AI Second Opinion (OpenAI Codex reviews in read-only mode)"]
    C -- "Reviewer found an issue (one fix turn)" --> T
    C -- "Approved" --> R["7. Clean Branch + Full Audit Folder Ready for Your Review"]
```

Here is what happens at each stage when you run a task:

### Step 1: Preflight Check ("Are We Ready to Fly?")
Before waking up any AI, the kit checks the basics: Is this a clean Git repository with no unsaved edits that could get lost? Is a test command configured? Are `agy` and `codex` installed and logged in? If not, it stops immediately with exit code `40` (`preflight_failed`) and tells you what to fix.

### Step 2: Create a Disposable Copy (`git worktree`)
The kit creates a separate side-folder on a new temporary branch named `team/<run-id>`. Your main folder stays completely untouched while the agents work.

### Step 3: Coordinate Four Specialized AI Roles
Inside Antigravity, the kit runs a team of four clear roles defined in `kit/agents/`:
- **Conductor (The Team Lead):** Breaks down your goal, assigns specific files to workers so two builders never step on each other's toes, passes research notes to builders, and writes the final summary. **The Conductor is not allowed to edit files itself.**
- **Researcher (The Scout):** Reads existing code and reports back exact file names and line numbers so builders do not guess.
- **Builder (The Maker):** Writes code only in the specific files assigned to it and can add brand-new test files, while leaving existing tests alone.
- **Validator (The Tester):** Runs your test suite and linter, returning the raw terminal output and exit codes word-for-word.

### Step 4: Block Dangerous Actions Before They Run (`guard.py` + Permissions)
Every time any agent tries to read a file, edit a file, or run a terminal command, two independent safety layers check the request *before* it happens:
- **Strict Permission Rules:** Only pre-approved commands matching exact patterns (such as running `pytest` or checking `git status`) can run automatically in headless mode. Tricks like tacking `; rm -rf /` onto the end of a harmless command are rejected. See [docs/PERMISSIONS.md](docs/PERMISSIONS.md).
- **Pre-Tool Guard Hook (`kit/hooks/guard.py`):** Blocks reading or editing secret files (`.env`, private keys, cloud credentials), blocks destructive delete or download-and-execute commands (even if disguised in Base64 or inline Python), and stops unauthorized edits to CI workflows or test configs. See [SECURITY.md](SECURITY.md).

### Step 5: The Independent Python Gatekeeper (`gate.py`)
When the AI team finishes a turn, **the kit does not take their word that it worked.** First, it checks whether `agy` hit any hidden timeout or permission block. Then the Python harness checks the actual file changes itself:
- **Did anything change?** If the AI made no edits at all, the run stops as `empty_diff`.
- **Did anyone cheat?** The harness compares the changes against your starting commit. If pre-existing test files or linter configs were altered (unless you explicitly allowed it), or if anyone slipped in a "skip test" or "ignore error" comment (`pytest.mark.skip`, `# noqa`, `# type: ignore`), the run is flagged as an `integrity_violation`.
- **Do the real tests pass?** The harness runs your test command directly. If a test fails and retries remain, it feeds the real failure log back to the AI team to fix.

### Step 6: Independent Second Opinion (`review.py` + Codex / Claude)
Once your real tests pass, the kit packages up your goal, the test results, the exact line-by-line diff, and the full updated files, and sends them to an independent reviewer (`--reviewer codex`, `--reviewer claude`, or `--reviewer both` for unanimous consensus) in locked read-only mode.
- The rival model family acts as a skeptical reviewer, looking for logic flaws, security risks, or edge cases your tests did not catch — and no family is ever allowed to act as the sole reviewer of its own code.
- If a reviewer spots a problem, the kit gives the authoring team **one** chance to fix that feedback, re-runs the full test gate, and asks the reviewer(s) to check again. If still rejected, the kit stops with `needs_human_review` so a person can decide.
- Importantly, **reviewers can only veto — they can never approve a run whose tests did not pass.**

### Step 7: Save an Honest Paper Trail (`record.json`)
Every run saves a folder under `.multiagent-kit/runs/<run-id>/` containing raw terminal logs, test outputs, review verdicts, and a structured `record.json` file. The kit **never** merges code into your main branch or pushes to GitHub behind your back — it prints a simple `git diff` command so you can inspect the finished branch yourself.

---

## Two Ways to Use It

1. **Interactive Mode (Inside the Antigravity IDE):** When you want to collaborate step by step, you can invoke the `conductor` directly in your editor while the safety guard hook protects secret files and risky commands.
2. **Hands-Off Mode (`multiagent-kit run` in the Terminal):** When you have a clear bug fix or feature with a test command, you hand it to `multiagent-kit run` (documented in [docs/USAGE.md](docs/USAGE.md)). It runs the isolated branch, test gate, retries, and Codex second opinion automatically and gives you a clear exit code at the end.

---

## A Quick Tour of the Folders

| Folder / File | What Lives Here in Plain English |
|---|---|
| `kit/` | The **Antigravity plugin**: instructions for the four AI specialists (`agents/`), the team rules (`rules/AGENTS.md`), reusable workflow guides (`skills/`), the pre-tool safety guard (`hooks/guard.py`), and the Codex review prompt/schema (`review/`). |
| `multiagent_kit/` | The **Python verification harness and CLI**: creates Git worktrees, runs `agy` or `claude`, checks diff integrity, runs your tests, calls `codex` or `claude` for a second opinion, installs/diagnoses repositories, validates skills (`skills.py`), checks documentation (`docs_check.py`), and writes `record.json` audit files. Built using only Python's standard library. |
| `acceptance/` | **Protected contract tests** written by an independent verifier (using realistic fake `agy` and `codex` programs) so nobody can water down the tests to make broken code pass. |
| `tests/` | Unit and scenario tests covering the guard hook, run harness, Codex/Claude reviewers, installer, doctor, skill validator, and documentation checker. |
| `scripts/` | Local CI parity scripts ([scripts/ci-local.ps1](scripts/ci-local.ps1), [scripts/ci-local.sh](scripts/ci-local.sh)) and automated mutation testing ([scripts/mutation_check.py](scripts/mutation_check.py)). |
| `docs/` | Usage guide ([docs/USAGE.md](docs/USAGE.md)), permission setup ([docs/PERMISSIONS.md](docs/PERMISSIONS.md)), live component tracker ([docs/STATUS.md](docs/STATUS.md)), and the step-by-step engineering rebuild plan ([docs/remediation/README.md](docs/remediation/README.md)). |
| `legacy/` | The quarantined Version 1 code — kept strictly as a read-only historical lesson and never imported or run. |

---

## Where Things Stand Right Now

We track the real state of every single piece in [docs/STATUS.md](docs/STATUS.md) — no exaggeration:

- **Built and passing automated contract, unit, and live CLI proofs (`Real` / `Partial`):**
  - The pre-tool safety guard (`kit/hooks/guard.py`) covering CLI and IDE file, search, and command calls (`Partial` pending the owner's interactive IDE smoke check).
  - The four-specialist agent team, team working rules, and five workflow skills (`kit/`, validated via `multiagent-kit skills validate`).
  - The isolated Git worktree runner, fixture generator, and test/integrity gate (`multiagent-kit run`, `multiagent-kit fixture create`, and `multiagent-kit clean`).
  - Independent cross-family code review (`multiagent-kit review` supporting `--reviewer codex`, `--reviewer claude`, and unanimous `--reviewer both`, plus `--engine claude`).
  - One-command repository installation, uninstallation, and ten-check environment diagnostics (`multiagent-kit install`, `multiagent-kit uninstall`, and `multiagent-kit doctor`).
  - The fail-closed documentation checker (`multiagent-kit docs check`, implemented in `multiagent_kit/docs_check.py`).
  - Distributable `multiagent-kit` Python wheel bundling `kit/`, SHA-pinned CI workflow, strict `mypy` and `ruff format` gates, and automated mutation testing (`WS-10`).
- **Remaining optional item (`Planned` in Workstream 11):**
  - An optional read-only local web viewer for browsing past `record.json` runs (`WS-11`).
