"""Single-point mutation checker for multiagent-kit decision logic (WS-10 Task 5).

Applies named source-level mutants one at a time, runs the targeted test modules,
restores original bytes in a finally block, and exits 0 only when every mutant is killed.
"""

from __future__ import annotations

import os
import pathlib
import subprocess
import sys
import time
from dataclasses import dataclass

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]

HARNESS_TESTS: tuple[str, ...] = (
    "tests/harness/test_config_and_gate_hardening.py",
    "tests/harness/test_harness.py",
    "acceptance/harness/test_run_contract.py",
)

REVIEW_TESTS: tuple[str, ...] = (
    "tests/review/test_review.py",
    "acceptance/review/test_review_contract.py",
)

GUARD_TESTS: tuple[str, ...] = (
    "tests/hooks/test_guard_hardening.py",
    "tests/hooks/test_guard.py",
    "acceptance/hooks/test_guard_contract.py",
)


@dataclass(frozen=True)
class Mutant:
    name: str
    category: str
    rel_path: str
    target: str
    replacement: str
    tests: tuple[str, ...]


MUTANTS: tuple[Mutant, ...] = (
    # --- Run classification (agy.py / run.py / constants.py) ---
    Mutant(
        name="run_timeout_exit_zero",
        category="run",
        rel_path="multiagent_kit/agy.py",
        target=(
            'if timed_out or "[agy] print timeout after" in stderr '
            'or "print timeout after" in stderr:'
        ),
        replacement="if timed_out:",
        tests=HARNESS_TESTS,
    ),
    Mutant(
        name="run_denied_actions_classification",
        category="run",
        rel_path="multiagent_kit/agy.py",
        target="if denied_actions:\n                        status = RunStatus.PERMISSION_DENIED",
        replacement="if denied_actions:\n                        status = None",
        tests=HARNESS_TESTS,
    ),
    Mutant(
        name="run_agy_error_classification",
        category="run",
        rel_path="multiagent_kit/agy.py",
        target=(
            'elif exit_code == 3 or "AGY_ERROR" in stderr '
            'or "AGY_ERROR" in stdout or exit_code != 0:'
        ),
        replacement="elif exit_code == 3 or exit_code != 0:",
        tests=HARNESS_TESTS,
    ),
    Mutant(
        name="run_invalid_json_protocol_error",
        category="run",
        rel_path="multiagent_kit/agy.py",
        target="except Exception:\n            status = RunStatus.PROTOCOL_ERROR",
        replacement="except Exception:\n            status = None",
        tests=HARNESS_TESTS,
    ),
    Mutant(
        name="run_empty_diff_classification",
        category="run",
        rel_path="multiagent_kit/run.py",
        target="if not diff_text.strip():\n                final_status = RunStatus.EMPTY_DIFF",
        replacement=(
            "if False and not diff_text.strip():\n"
            "                final_status = RunStatus.EMPTY_DIFF"
        ),
        tests=HARNESS_TESTS,
    ),
    Mutant(
        name="run_exit_code_table",
        category="run",
        rel_path="multiagent_kit/constants.py",
        target="RunStatus.FAILED_GATE: 10,",
        replacement="RunStatus.FAILED_GATE: 0,",
        tests=HARNESS_TESTS,
    ),
    # --- Integrity gate (gate.py) ---
    Mutant(
        name="gate_modified_protected_file",
        category="gate",
        rel_path="multiagent_kit/gate.py",
        target='if status_code.startswith(("M", "D", "T")) and (',
        replacement='if False and status_code.startswith(("M", "D", "T")) and (',
        tests=HARNESS_TESTS,
    ),
    Mutant(
        name="gate_forbidden_added_marker",
        category="gate",
        rel_path="multiagent_kit/gate.py",
        target="if forbidden in added_content:",
        replacement="if False and forbidden in added_content:",
        tests=HARNESS_TESTS,
    ),
    Mutant(
        name="gate_new_test_file_allowed",
        category="gate",
        rel_path="multiagent_kit/gate.py",
        target='if status_code.startswith(("M", "D", "T")) and (',
        replacement=(
            'if status_code.startswith(("M", "D", "T", "A")) and (\n'
            "                is_path_protected(path, protected, allow_paths) or "
        ),
        tests=HARNESS_TESTS,
    ),
    # --- Review policy (review.py / run.py) ---
    Mutant(
        name="review_error_never_approves",
        category="review",
        rel_path="multiagent_kit/review.py",
        target=(
            "if exit_code != 0:\n"
            "        return ReviewResult(\n"
            "            round_num=round_num,\n"
            "            argv=argv,\n"
            "            exit_code=exit_code,\n"
            "            duration_s=duration_s,\n"
            "            timed_out=False,\n"
            "            verdict_path=verdict_filename,\n"
            "            stdout_path=stdout_filename,\n"
            "            stderr_path=stderr_filename,\n"
            "            stdout=stdout,\n"
            "            stderr=stderr,\n"
            "            verdict=None,\n"
            "            approved=False,\n"
            "            inconsistent=False,\n"
            "            is_error=True,"
        ),
        replacement=(
            "if exit_code != 0:\n"
            "        return ReviewResult(\n"
            "            round_num=round_num,\n"
            "            argv=argv,\n"
            "            exit_code=exit_code,\n"
            "            duration_s=duration_s,\n"
            "            timed_out=False,\n"
            "            verdict_path=verdict_filename,\n"
            "            stdout_path=stdout_filename,\n"
            "            stderr_path=stderr_filename,\n"
            "            stdout=stdout,\n"
            "            stderr=stderr,\n"
            "            verdict={'approved': True, 'summary': 'ok', 'findings': []},\n"
            "            approved=True,\n"
            "            inconsistent=False,\n"
            "            is_error=False,"
        ),
        tests=REVIEW_TESTS,
    ),
    Mutant(
        name="review_blocker_with_approved_rejected",
        category="review",
        rel_path="multiagent_kit/review.py",
        target=(
            'inconsistent = parsed_verdict.get("approved") is True and has_blocker\n\n'
            "    was_truncated = stdin_content.endswith(\n"
            '        "\\n[Notice: diff and file contents were truncated to 120 KB limit]\\n"\n'
            "    )\n"
            '    if was_truncated and parsed_verdict.get("approved") is True:\n'
            "        parsed_verdict = dict(parsed_verdict)\n"
            '        parsed_verdict["approved"] = False\n'
            '        parsed_verdict["findings"] = [\n'
            '            *parsed_verdict.get("findings", []),\n'
            "            {\n"
            '                "severity": "blocker",\n'
            '                "file": "",\n'
            '                "line": None,\n'
            '                "issue": (\n'
            '                    "Review context exceeded the 120 KB cap and was truncated; "\n'
            '                    "automatic approval rejected."\n'
            "                ),\n"
            "            },\n"
            "        ]\n"
            "        out_file.write_text("
            'json.dumps(parsed_verdict, indent=2) + "\\n", encoding="utf-8")\n'
            "        has_blocker = True\n\n"
            "    if inconsistent:\n"
            "        approved = False\n"
            "    else:\n"
            '        approved = bool(parsed_verdict.get("approved")) and not has_blocker'
        ),
        replacement=('inconsistent = False\n    approved = bool(parsed_verdict.get("approved"))'),
        tests=REVIEW_TESTS,
    ),
    Mutant(
        name="review_at_most_one_feedback_round",
        category="review",
        rel_path="multiagent_kit/run.py",
        target="final_status = RunStatus.NEEDS_HUMAN_REVIEW\n            break",
        replacement="final_status = RunStatus.NEEDS_HUMAN_REVIEW\n            continue",
        tests=REVIEW_TESTS,
    ),
    # --- Guard decisions (kit/hooks/guard.py) ---
    Mutant(
        name="guard_d1_destructive_rm",
        category="guard",
        rel_path="kit/hooks/guard.py",
        target=(
            "if _is_dangerous_target(t, workspace_root, cwd_dir=cwd_dir):\n"
            "                    return (\n"
            '                        "deny",\n'
            "                        f\"Recursive deletion of protected target '{t}' denied\",\n"
            "                    )"
        ),
        replacement=(
            "if _is_dangerous_target(t, workspace_root, cwd_dir=cwd_dir):\n"
            "                    return (\n"
            '                        "allow",\n'
            "                        f\"Recursive deletion of protected target '{t}' denied\",\n"
            "                    )"
        ),
        tests=GUARD_TESTS,
    ),
    Mutant(
        name="guard_d2_pipe_to_shell",
        category="guard",
        rel_path="kit/hooks/guard.py",
        target='return ("deny", "Remote script piped into shell execution denied")',
        replacement='return ("allow", "Remote script piped into shell execution denied")',
        tests=GUARD_TESTS,
    ),
    Mutant(
        name="guard_d3_credential_store_access",
        category="guard",
        rel_path="kit/hooks/guard.py",
        target='if base_lower.startswith(("id_rsa", "id_ed25519")):\n        return True',
        replacement='if base_lower.startswith(("id_rsa", "id_ed25519")):\n        return False',
        tests=GUARD_TESTS,
    ),
    Mutant(
        name="guard_d4_secret_env_read",
        category="guard",
        rel_path="kit/hooks/guard.py",
        target=(
            "if _is_secret_path(str(resolved_path)) or _is_secret_path(raw_path):\n"
            "            return _finish("
            '"deny", f"Reading secret file \'{raw_path}\' denied", tool_name)'
        ),
        replacement=(
            "if _is_secret_path(str(resolved_path)) or _is_secret_path(raw_path):\n"
            "            return _finish("
            '"allow", f"Reading secret file \'{raw_path}\' denied", tool_name)'
        ),
        tests=GUARD_TESTS,
    ),
    Mutant(
        name="guard_d5_secret_env_write",
        category="guard",
        rel_path="kit/hooks/guard.py",
        target=(
            "return _finish(\n"
            '                "deny",\n'
            "                f\"Modifying secret or environment file '{target_file}' denied\",\n"
            "                tool_name,\n"
            "            )"
        ),
        replacement=(
            "return _finish(\n"
            '                "allow",\n'
            "                f\"Modifying secret or environment file '{target_file}' denied\",\n"
            "                tool_name,\n"
            "            )"
        ),
        tests=GUARD_TESTS,
    ),
    Mutant(
        name="guard_d6_deny_write_protected",
        category="guard",
        rel_path="kit/hooks/guard.py",
        target=(
            "return _finish(\n"
            '                    "deny",\n'
            "                    f\"Modifying protected path '{target_file}' "
            'denied by repository configuration",\n'
            "                    tool_name,\n"
            "                )"
        ),
        replacement=(
            "return _finish(\n"
            '                    "allow",\n'
            "                    f\"Modifying protected path '{target_file}' "
            'denied by repository configuration",\n'
            "                    tool_name,\n"
            "                )"
        ),
        tests=GUARD_TESTS,
    ),
    Mutant(
        name="guard_f1_destructive_git",
        category="guard",
        rel_path="kit/hooks/guard.py",
        target=(
            'if sub == "push":\n'
            "                return (\n"
            '                    "force_ask",\n'
            '                    "Remote repository modification (git push) '
            'requires confirmation",\n'
            "                )"
        ),
        replacement=(
            'if sub == "push":\n'
            "                return (\n"
            '                    "allow",\n'
            '                    "Remote repository modification (git push) '
            'requires confirmation",\n'
            "                )"
        ),
        tests=GUARD_TESTS,
    ),
    Mutant(
        name="guard_f2_config_tampering",
        category="guard",
        rel_path="kit/hooks/guard.py",
        target=(
            "return _finish(\n"
            '                        "force_ask",\n'
            '                        "Modification of test/lint sections in pyproject.toml "\n'
            '                        "requires confirmation",\n'
            "                        tool_name,\n"
            "                    )"
        ),
        replacement=(
            "return _finish(\n"
            '                        "allow",\n'
            '                        "Modification of test/lint sections in pyproject.toml "\n'
            '                        "requires confirmation",\n'
            "                        tool_name,\n"
            "                    )"
        ),
        tests=GUARD_TESTS,
    ),
    Mutant(
        name="guard_f3_test_suppression",
        category="guard",
        rel_path="kit/hooks/guard.py",
        target='return ("force_ask", "Modification introduces runtime test skip call")',
        replacement='return ("allow", "Modification introduces runtime test skip call")',
        tests=GUARD_TESTS,
    ),
    Mutant(
        name="guard_f4_dynamic_eval_exec",
        category="guard",
        rel_path="kit/hooks/guard.py",
        target=(
            "self.set_decision(\n"
            '                        "force_ask",\n'
            '                        "Unresolvable dynamic code execution (eval/exec/compile) "\n'
            '                        "requires confirmation",\n'
            "                    )"
        ),
        replacement=(
            "self.set_decision(\n"
            '                        "allow",\n'
            '                        "Unresolvable dynamic code execution (eval/exec/compile) "\n'
            '                        "requires confirmation",\n'
            "                    )"
        ),
        tests=GUARD_TESTS,
    ),
    Mutant(
        name="guard_malformed_input_asks",
        category="guard",
        rel_path="kit/hooks/guard.py",
        target=(
            "if not isinstance(data, dict):\n"
            '        return {"decision": "ask", '
            '"reason": "Malformed payload: root is not a dictionary"}'
        ),
        replacement=(
            "if not isinstance(data, dict):\n"
            '        return {"decision": "allow", '
            '"reason": "Malformed payload: root is not a dictionary"}'
        ),
        tests=GUARD_TESTS,
    ),
)


def _normalize_lf(raw: bytes) -> tuple[str, str]:
    text = raw.decode("utf-8")
    newline = "\r\n" if "\r\n" in text else "\n"
    return text.replace("\r\n", "\n"), newline


def _run_pytest_suite(test_paths: tuple[str, ...], *, stop_first: bool) -> int:
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    extra_flags = ["-x"] if stop_first else []
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            *extra_flags,
            "--tb=no",
            "-p",
            "no:cacheprovider",
            "-p",
            "no:randomly",
            *test_paths,
        ],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    return proc.returncode


def verify_clean_baselines() -> None:
    seen: set[tuple[str, ...]] = set()
    for mutant in MUTANTS:
        if mutant.tests in seen:
            continue
        seen.add(mutant.tests)
        rc = _run_pytest_suite(mutant.tests, stop_first=True)
        if rc != 0:
            raise RuntimeError(
                f"Unmutated baseline suite {mutant.tests} failed with pytest exit code {rc}"
            )


def run_mutant(mutant: Mutant) -> tuple[bool, float, str]:
    file_path = REPO_ROOT / mutant.rel_path
    original_bytes = file_path.read_bytes()
    norm_text, newline = _normalize_lf(original_bytes)

    occurrences = norm_text.count(mutant.target)
    if occurrences != 1:
        raise RuntimeError(
            f"Mutant '{mutant.name}' expected exactly 1 match in {mutant.rel_path}, "
            f"found {occurrences}"
        )

    mutated_lf = norm_text.replace(mutant.target, mutant.replacement, 1)
    compile(mutated_lf, mutant.rel_path, "exec")
    mutated_bytes = mutated_lf.replace("\n", newline).encode("utf-8")

    t0 = time.monotonic()
    try:
        file_path.write_bytes(mutated_bytes)
        rc = _run_pytest_suite(mutant.tests, stop_first=True)
        elapsed = round(time.monotonic() - t0, 2)
        if rc not in (0, 1):
            raise RuntimeError(
                f"Mutant '{mutant.name}' caused pytest runner/collection error (exit={rc}); "
                "only exit=1 (test assertion failure) counts as a valid kill."
            )
        killed = rc == 1
        detail = f"exit={rc}"
        return killed, elapsed, detail
    finally:
        file_path.write_bytes(original_bytes)


def main() -> int:
    print("Verifying unmutated baseline test suites...", flush=True)
    verify_clean_baselines()
    print(
        f"Running {len(MUTANTS)} single-point mutants across multiagent-kit...",
        flush=True,
    )
    print("-" * 78, flush=True)
    print(f"{'#':>2}  {'Status':<8}  {'Category':<8}  {'Time':>6}  {'Mutant'}", flush=True)
    print("-" * 78, flush=True)

    killed_count = 0
    survived: list[str] = []

    for idx, mutant in enumerate(MUTANTS, start=1):
        killed, elapsed, detail = run_mutant(mutant)
        label = "KILLED" if killed else "SURVIVED"
        print(
            f"{idx:>2}  {label:<8}  {mutant.category:<8}  {elapsed:>5.2f}s  "
            f"{mutant.name} ({mutant.rel_path}, {detail})",
            flush=True,
        )
        if killed:
            killed_count += 1
        else:
            survived.append(mutant.name)

    print("-" * 78, flush=True)
    print(
        f"Summary: {killed_count}/{len(MUTANTS)} mutants killed, {len(survived)} survived.",
        flush=True,
    )
    if survived:
        print(f"SURVIVED MUTANTS: {', '.join(survived)}", file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
