# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased] - 2.0.0.dev0

### Remediation & Architectural Pivot (Path A)

Following an independent panel audit on 2026-09-24 ([docs/remediation/AUDIT-SUMMARY.md](docs/remediation/AUDIT-SUMMARY.md)), the project pivoted to Path A (MultiAgent Kit).

#### Added
- Pre-tool safety guard (`kit/hooks/guard.py`) enforcing secret-path protection, command/AST/PowerShell inspection, control-plane write protection, and test/lint suppression checks across CLI and IDE tools (WS-04).
- Four-specialist Antigravity agent definitions (`conductor`, `researcher`, `builder`, `validator`), working rules (`kit/rules/AGENTS.md`), five validated skills (`kit/skills/`), and anchored Go RE2 permission profile ([docs/PERMISSIONS.md](docs/PERMISSIONS.md)) (WS-05).
- Isolated Git worktree execution harness (`multiagent-kit run`, `multiagent-kit clean`, `multiagent-kit fixture create`), diff integrity gate (`multiagent_kit/gate.py`), and `multiagent-kit/run-record@1` audit trail (WS-06, WS-08).
- Schema-validated cross-family code review (`multiagent-kit review`) supporting OpenAI Codex (`--reviewer codex`), Anthropic Claude Code (`--reviewer claude` with `--tools ""`, `--engine claude`), and unanimous dual review (`--reviewer both`) (WS-07).
- Repository installer (`multiagent-kit install`, `multiagent-kit uninstall`), environment diagnostic checker (`multiagent-kit doctor`), and installation/usage/troubleshooting guides ([docs/INSTALL.md](docs/INSTALL.md), [docs/USAGE.md](docs/USAGE.md), [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md)) (WS-09).
- Standalone `multiagent-kit` wheel packaging `kit/**` data, `multiagent-kit skills validate` / `multiagent-kit docs check` CLI subcommands, universal dev lockfile (`requirements-dev.txt`), SHA-pinned GitHub Actions CI + local parity runners ([scripts/ci-local.ps1](scripts/ci-local.ps1), [scripts/ci-local.sh](scripts/ci-local.sh)), strict `mypy` checking, random-order/isolated `pytest` harness, and automated mutation testing ([scripts/mutation_check.py](scripts/mutation_check.py)) (WS-10).

#### Changed
- Quarantined the legacy Python runtime to `legacy/python_os/` (read-only, unmaintained).
- Redefined project scope as an Antigravity team kit targeting official CLI tooling (`agy`, `codex`).
- Established working agreements and remediation rules governing agent sessions.
- Rewrote documentation to reflect the current state of each component.
- Rewrote the documentation checker and moved `skill_manager.py` and `verify_docs.py` into `multiagent_kit/skills.py` and `multiagent_kit/docs_check.py` (`multiagent-kit skills validate`, `multiagent-kit docs check`) to enforce link validity, ban unevidenced claims, and prohibit hardcoded test counts.

<!-- docs-check: historical -->
Audit 2026-09-24: several features listed below were simulated or not wired; see [docs/remediation/AUDIT-SUMMARY.md](docs/remediation/AUDIT-SUMMARY.md).

## [1.2.0] - 2026-09-18

### Glassmorphic Web Dashboard & Live Swarm Mission Control

#### Added
- **Production Web Dashboard Subsystem (`src/web/`)**:
  - Pure Python FastAPI web application (`src/web/app.py`) hosting REST and Server-Sent Events (SSE) endpoints.
  - Server launcher (`src/web/server.py`) and CLI entry point `multiagent-web` listening on configurable host and port.
  - Interactive single-page web interface (`src/web/static/index.html`) featuring modern dark-mode glassmorphism (`backdrop-filter: blur(16px)`), curated HSL neon accents, Google Fonts typography (Inter, Outfit, JetBrains Mono), and zero compilation overhead.
- **Single-Provider Swarm Live Telemetry**:
  - Real-time visualization for Google Antigravity single-provider swarms (`Gemini 3.8 Flash High`).
  - Interactive Dynamic DAG canvas visualizing hierarchical wave partitions, node completion states, and latency.
  - Specialist Worker Lanes display (Supervisor, Researcher, Builder, Verifier) with single-writer lock status.
  - FinOps Token & Cost Ledger ticker with real-time budget circuit breaker gauge.
  - Cryptographic Context Fabric receipt feed with session-keyed HMAC-SHA256 verification indicators.
  - Interactive Mission Dispatcher allowing arbitrary engineering goals to be submitted and executed live.
- **Pricing Catalog Updates (`src/orchestrator/cost_ledger.py`)**:
  - Registered `gemini-3.8-flash` ($0.075 / $0.30 per 1M tokens) and `gemini-3.8-pro` ($1.25 / $5.00 per 1M tokens) in `DEFAULT_PRICING_CATALOG`.
- **Automated Test Coverage (`tests/test_web_dashboard.py`)**:
  - 7 comprehensive async endpoint tests covering static HTML delivery, `/api/status`, `/api/dag`, `/api/receipts`, `/api/ledger`, `/api/dispatch`, and 400 error handling, bringing overall suite to 179 passing tests.

## [1.1.0] - 2026-09-18

### Pluggable Multi-Provider LLM Clients & FinOps Governance

#### Added
- **Pluggable Native LLM Client Layer (`src/client/`)**:
  - `BaseLLMClient`, `LLMRequest`, `LLMResponse`, `ChatMessage`, and `StreamChunk` standardized protocol with zero heavy C-extension or external SDK dependencies.
  - **Anthropic Claude Client** (`src/client/anthropic.py`): Full native async HTTP Messages API support for `claude-3-7-sonnet`, `claude-3-5-sonnet`, and `claude-3-5-haiku` with dual authentication (developer `x-api-key` or subscription `Authorization: Bearer <token>`).
  - **Claude Code CLI Adapter** (`src/client/claude_cli.py`): Non-interactive subprocess execution leveraging local `claude.exe` to consume flat-rate Claude Pro/Max subscription quotas at $0.00 metered API cost.
  - **OpenAI Client & Local Proxy** (`src/client/openai.py`): Native async HTTP adapter supporting `o3-mini`, `gpt-4o`, `gpt-4o-mini`, `o1`, and local ChatGPT subscription proxy bridges via `OPENAI_BASE_URL`.
  - **Google Gemini Client** (`src/client/gemini.py`): Native async HTTP adapter supporting Gemini 3.8 Flash, 2.5 Pro, and 2.5 Flash with token usage normalization.
  - **Deterministic Mock Client** (`src/client/mock.py`): Zero-network client for deterministic testing, offline execution, and simulated streaming.
  - **Factory & Routing** (`src/client/factory.py`): Automatic model prefix routing, subscription CLI detection (`ANTHROPIC_USE_CLI`), long-lived token resolution (`ANTHROPIC_AUTH_TOKEN`), and proxy routing (`OPENAI_BASE_URL`).
- **Dynamic LLM-Driven DAG Decomposition & Wave Concurrency**:
  - `SupervisorAgent.create_dynamic_plan()`: Synthesizes arbitrary N-step task dependency graphs using any LLM provider, validated with strict `DynamicDAGPlan` Pydantic models and automatic fail-safe fallback to deterministic static plans on malformed output or cycles.
  - `SupervisorAgent.compute_plan_waves()`: Kahn topological wave resolution with single-writer lane collision partitioning.
  - Wave-parallel execution in `SupervisorAgent.execute_plan()` using `asyncio.gather()` for conflict-free tasks.
- **Cryptographic Keyed HMAC in Context Fabric (`src/schemas/context_fabric.py`)**:
  - Upgraded envelope integrity receipts to session-keyed HMAC-SHA256 managed by singleton `FabricKeyManager`.
  - Added timing-attack safe comparison (`hmac.compare_digest`) and key rotation support, eliminating receipt counterfeiting risks.
- **FinOps Automated Budget Circuit Breaker**:
  - `BudgetExceededError` exception with pre-flight headroom estimation (`check_budget_headroom`) and real-time trip detection in `CostLedger`.
  - `SupervisorAgent` graceful budget containment preventing runaway worker spending.
- **AST-Based Command Security Validator (`hooks/guard.py`)**:
  - Upgraded guardrail pipeline to parse Python Abstract Syntax Trees for inline commands (`python -c`), employing recursive constant-folding evaluation (`_eval_constant_str`) to catch obfuscated string additions (`'rm ' + '-rf /'`), subprocess list execution, dynamic reflection (`getattr`), and inline base64 decode execution (`exec(base64.b64decode(...))`).
  - Added unauthorized low-level module import blocking (`ctypes`, `socket`, `pty`) for inline CLI execution.
  - Implemented PowerShell de-obfuscation: normalizes backtick evasion (`` `R`e`m`o`v`e`-`I`t`e`m ``) and decodes base64 `-EncodedCommand` payloads for recursive inspection.
  - Enhanced anti-cheat verification: AST-level test suppression detector discovering aliased or direct skip markers (`@pytest.mark.skip`, `@pytest.mark.xfail`, `@skip_marker`).
- **Interactive Terminal Dashboard & TUI (`src/cli/dashboard.py`)**:
  - Implemented zero-bloat, pure Python ANSI-rendered telemetry console with zero external UI dependencies (`multiagent-dashboard`).
  - Real-time visualization of topological DAG waves, single-writer worker lanes, token spend ($ USD), and KV cache hit ratios.
  - Circuit breaker visual alerts, HMAC context seal status, and live typewriter token streaming buffers with automatic Unicode/ASCII fallback detection.
- **Single-Provider Swarm Execution & Dynamic Role Mapping (`src/client/factory.py`)**:
  - Added `get_active_provider()` auto-detection and `DEFAULT_LLM_PROVIDER` environment variable support.
  - Added `get_model_for_role(role, provider)` to dynamically map specialist agents (Researcher, Builder, Verifier, Supervisor) to appropriate models within a single provider family, enabling Google Antigravity developers to run 100% on Gemini without requiring Claude or ChatGPT accounts.
- **Local Open-Weight Models Integration (`src/client/local.py`)**:
  - Implemented `LocalLLMClient` connecting to standard OpenAI-compatible endpoints (Ollama at `http://localhost:11434/v1`, vLLM, LM Studio, llama.cpp) with zero external dependencies.
  - Added automatic model recognition in `infer_provider()` for `llama*`, `deepseek*`, `qwen*`, `mistral*`, `phi*`, `gemma*`, and `local*`.
  - Configured zero-cost pricing rules ($0.00 / 1M tokens) in `CostLedger` for local inference.
- **Test Suite Expansion**:
  - Expanded test suite to **172 automated tests** across 24 test files, adding complete unit and integration coverage for local model inference, connection diagnostics, single-provider auto-detection, and dynamic role model mapping.

---

## [1.0.0] - 2026-09-18

### Initial Release: MultiAgent OS

#### Added
- **Conductor Kernel & Supervisor Engine**:
  - Hierarchical task decomposition and worker assignment ([`src/orchestrator/supervisor.py`](src/orchestrator/supervisor.py)).
  - Contract-first inter-agent message validation using Pydantic v2 schemas ([`src/schemas/agent_protocol.py`](src/schemas/agent_protocol.py)).
- **Parallel DAG Runner & Concurrency Lanes**:
  - Kahn's algorithm topological wave resolution ([`tools/antigravity/dag_runner.py`](tools/antigravity/dag_runner.py)).
  - Single-writer lane collision partitioning (`.agents/LANES.md`).
  - Compaction-resilient disk ledger for fault-tolerant workflow resume.
- **Cryptographic Context Fabric**:
  - HMAC-SHA256 sealed execution envelopes and tamper verification ([`src/schemas/context_fabric.py`](src/schemas/context_fabric.py)).
  - Fact Proposal lifecycle (`proposed` $\to$ `validated` $\to$ `rejected`).
- **Safety, Governance & Financial Guardrails**:
  - Multi-tier command and path boundary protection ([`hooks/guard.py`](hooks/guard.py)).
  - Fine-grained token cost accounting with USD pricing tables ([`src/orchestrator/cost_ledger.py`](src/orchestrator/cost_ledger.py)).
  - Asynchronous Human-In-The-Loop (HITL) checkpoints with timeout boundaries ([`src/orchestrator/hitl_checkpoint.py`](src/orchestrator/hitl_checkpoint.py)).
  - Loop guard circuit breakers with repeated action thresholds.
- **Prompt Caching & LLM Optimizers**:
  - 3-tier prefix cache alignment for Google Gemini and OpenAI model families ([`src/orchestrator/stream_cache.py`](src/orchestrator/stream_cache.py)).
  - Token-by-token streaming JSON extractor and chunk buffer.
  - Quantitative prompt evaluation test suite with similarity scoring ([`src/orchestrator/prompt_eval.py`](src/orchestrator/prompt_eval.py)).
- **Developer Tools & Knowledge Management**:
  - AST Kahn-wave dependency graph analyzer ([`tools/antigravity/code_analyzer.py`](tools/antigravity/code_analyzer.py)).
  - AgentSkills standard catalog manager with progressive disclosure XML ([`tools/antigravity/skill_manager.py`](tools/antigravity/skill_manager.py)).
  - Hierarchical documentation shelf engine with directory import/export ([`tools/antigravity/doc_shelf.py`](tools/antigravity/doc_shelf.py)).
  - Ground-truth documentation link and metrics verification guard ([`tools/antigravity/verify_docs.py`](tools/antigravity/verify_docs.py)).
- **Testing & Quality Assurance**:
  - 106 automated tests passing in under 1 second across unit, integration, and guard modules.
<!-- /docs-check -->
