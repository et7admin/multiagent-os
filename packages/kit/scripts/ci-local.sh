#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
if [[ -x "${REPO_ROOT}/.venv/bin/python" ]]; then
  PYTHON_EXE="${REPO_ROOT}/.venv/bin/python"
elif [[ -x "${REPO_ROOT}/.venv/Scripts/python.exe" ]]; then
  PYTHON_EXE="${REPO_ROOT}/.venv/Scripts/python.exe"
else
  PYTHON_EXE="python3"
fi

TEMP_ROOT="$(mktemp -d 2>/dev/null || mktemp -d -t 'mak-ci-local')"
cleanup() {
  rm -rf "${TEMP_ROOT}"
}
trap cleanup EXIT

cd "${REPO_ROOT}"

echo "=== 1/8 Install from lock file ==="
"${PYTHON_EXE}" -m pip install --no-deps -r requirements-dev.txt
"${PYTHON_EXE}" -m pip install --no-build-isolation --no-deps -e .

echo "=== 2/8 Ruff check and format check ==="
"${PYTHON_EXE}" -m ruff check .
"${PYTHON_EXE}" -m ruff format --check .

echo "=== 3/8 Strict mypy type check ==="
"${PYTHON_EXE}" -m mypy

echo "=== 4/8 Pytest in random order over tests/ and acceptance/ ==="
"${PYTHON_EXE}" -m pytest -q -p randomly tests acceptance

echo "=== 5/8 Documentation integrity check ==="
"${PYTHON_EXE}" -m multiagent_kit.cli docs check

echo "=== 6/8 Build wheel from isolated working-tree snapshot and install into fresh venv ==="
SRC_EXPORT="${TEMP_ROOT}/src"
WHEEL_DIST="${TEMP_ROOT}/dist"
"${PYTHON_EXE}" -c "import pathlib, shutil, subprocess, sys; dst = pathlib.Path(sys.argv[1]); dst.mkdir(parents=True, exist_ok=True); rels = [ln.strip() for ln in subprocess.check_output(['git', 'ls-files', '--cached', '--others', '--exclude-standard', '--', 'pyproject.toml', 'README.md', 'LICENSE', 'multiagent_kit', 'kit'], text=True).splitlines() if ln.strip()]; [((dst / r).parent.mkdir(parents=True, exist_ok=True), shutil.copy2(r, dst / r)) for r in rels if pathlib.Path(r).is_file()]" "${SRC_EXPORT}"
(
  cd "${SRC_EXPORT}"
  "${PYTHON_EXE}" -m build --wheel --no-isolation --outdir "${WHEEL_DIST}"
)
WHEEL_FILE="$(ls -1 "${WHEEL_DIST}"/*.whl | tail -n 1)"
"${PYTHON_EXE}" -c "import subprocess, sys, zipfile; tracked = {ln.strip() for ln in subprocess.check_output(['git', 'ls-files', 'kit'], text=True).splitlines() if ln.strip()}; names = set(zipfile.ZipFile(sys.argv[1]).namelist()); missing = sorted(tracked - names); assert not missing, f'Missing kit files in wheel: {missing}'" "${WHEEL_FILE}"

WHEEL_VENV="${TEMP_ROOT}/mak-wheel-venv"
"${PYTHON_EXE}" -m venv "${WHEEL_VENV}"
if [[ -x "${WHEEL_VENV}/bin/python" ]]; then
  WHEEL_PYTHON="${WHEEL_VENV}/bin/python"
  WHEEL_CLI="${WHEEL_VENV}/bin/multiagent-kit"
else
  WHEEL_PYTHON="${WHEEL_VENV}/Scripts/python.exe"
  WHEEL_CLI="${WHEEL_VENV}/Scripts/multiagent-kit.exe"
fi
"${WHEEL_PYTHON}" -m pip install --no-deps "${WHEEL_FILE}"

echo "=== 7/8 Run installed wheel CLI from neutral directory ==="
DEMO_DIR="${TEMP_ROOT}/mak-ci-demo"
(
  cd "${TEMP_ROOT}"
  "${WHEEL_CLI}" --help
  "${WHEEL_CLI}" fixture create "${DEMO_DIR}" --variant fix
  "${WHEEL_CLI}" install --target "${DEMO_DIR}" --dry-run
)

echo "=== 8/8 Assert doctor --json fails when agy is absent ==="
"${PYTHON_EXE}" - "${WHEEL_CLI}" "${DEMO_DIR}" "${TEMP_ROOT}" <<'PY'
import json
import os
import pathlib
import shutil
import subprocess
import sys

cli = pathlib.Path(sys.argv[1])
demo_dir = pathlib.Path(sys.argv[2])
temp_root = pathlib.Path(sys.argv[3])

env = {
    k: v
    for k, v in os.environ.items()
    if not k.startswith(("MULTIAGENT_KIT_", "AGY_", "CODEX_", "CLAUDE_"))
}
clean_dirs = [
    entry
    for entry in env.get("PATH", "").split(os.pathsep)
    if entry and shutil.which("agy", path=entry) is None
]
env["PATH"] = os.pathsep.join(clean_dirs)
env["MULTIAGENT_KIT_CODEX"] = str(temp_root / "isolated-missing-codex")
env["MULTIAGENT_KIT_CLAUDE"] = str(temp_root / "isolated-missing-claude")
isolated_home = temp_root / "mak-ci-home"
isolated_home.mkdir(parents=True, exist_ok=True)
env["HOME"] = str(isolated_home)
env["USERPROFILE"] = str(isolated_home)

proc = subprocess.run(
    [str(cli), "doctor", "--repo", str(demo_dir), "--json"],
    capture_output=True,
    text=True,
    env=env,
    cwd=str(temp_root),
)
if proc.returncode == 0:
    print(f"ERROR: doctor unexpectedly exited 0:\n{proc.stdout}", file=sys.stderr)
    sys.exit(1)
payload = json.loads(proc.stdout)
if payload.get("ok") is not False:
    print(f"ERROR: expected ok=False, got {payload}", file=sys.stderr)
    sys.exit(1)
agy_fails = [
    c
    for c in payload.get("checks", [])
    if c.get("id") == "agy_version" and c.get("status") == "FAIL"
]
if not agy_fails:
    print(f"ERROR: missing FAIL check for agy_version in {payload}", file=sys.stderr)
    sys.exit(1)
print(f"Verified doctor --json failed as expected (exit={proc.returncode}, agy_version=FAIL).")
PY

echo "All 8 local CI checks passed."
