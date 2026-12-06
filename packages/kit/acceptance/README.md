# Acceptance Tests (protected)

The verifier (Claude) wrote these at Checkpoint A of the [remediation plan](../docs/remediation/README.md). They define "done" for the workstreams that build the kit.

**Executors must make them pass without changing them** (rules R3 and R7 in [00-EXECUTOR-RULES.md](../docs/remediation/00-EXECUTOR-RULES.md)). If a test contradicts the spec or the evidence, stop and report it; don't edit the test.

| Path | Guards | Expected state today |
|---|---|---|
| `test_selfcheck.py` | The fakes, the fixture repo and the payload fixtures | **Passes** |
| `hooks/test_guard_contract.py` | WS-04: `kit/hooks/guard.py` decisions, built from real captured payloads | Fails: guard not built |
| `harness/test_run_contract.py` | WS-06: `multiagent-kit run` statuses, exit codes, records, the `agy` invocation contract | Fails: `multiagent_kit` not built |
| `review/test_review_contract.py` | WS-07: the Codex review policy and invocation contract | Fails: `multiagent_kit` not built |
| `fakes/` | Fake `agy` and `codex` that reproduce the behaviour captured in `docs/remediation/evidence/CAPABILITIES.md` §2 and §7 | Used by the tests above |

**Run them:**

```powershell
.venv\Scripts\python -m pytest acceptance -q
```

Plain `pytest` collects only `tests/`, so these don't affect the normal suite.

**No real tools, no quota.** The tests never call the real `agy` or `codex`. They substitute the fakes through the `MULTIAGENT_KIT_AGY` and `MULTIAGENT_KIT_CODEX` overrides. Those overrides are exclusive: a missing target must fail preflight, never fall back to the real tools.
