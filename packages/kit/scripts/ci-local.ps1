$ErrorActionPreference = "Stop"

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$VenvPython = Join-Path $RepoRoot ".venv\Scripts\python.exe"
$PythonExe = if (Test-Path $VenvPython) { $VenvPython } else { (Get-Command python).Source }

function Invoke-Step {
    param(
        [Parameter(Mandatory = $true)][string]$Title,
        [Parameter(Mandatory = $true)][scriptblock]$Action
    )
    Write-Host "`n=== $Title ==="
    & $Action
    if ($LASTEXITCODE -ne 0) {
        throw "Step '$Title' failed with exit code $LASTEXITCODE"
    }
}

$TempRoot = Join-Path ([System.IO.Path]::GetTempPath()) ("mak-ci-local-" + [System.Guid]::NewGuid().ToString("N").Substring(0, 8))
New-Item -ItemType Directory -Path $TempRoot -Force | Out-Null

Push-Location $RepoRoot
try {
    Invoke-Step "1/8 Install from lock file" {
        & $PythonExe -m pip install --no-deps -r requirements-dev.txt
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
        & $PythonExe -m pip install --no-build-isolation --no-deps -e .
    }

    Invoke-Step "2/8 Ruff check and format check" {
        & $PythonExe -m ruff check .
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
        & $PythonExe -m ruff format --check .
    }

    Invoke-Step "3/8 Strict mypy type check" {
        & $PythonExe -m mypy
    }

    Invoke-Step "4/8 Pytest in random order over tests/ and acceptance/" {
        & $PythonExe -m pytest -q -p randomly tests acceptance
    }

    Invoke-Step "5/8 Documentation integrity check" {
        & $PythonExe -m multiagent_kit.cli docs check
    }

    $SrcExport = Join-Path $TempRoot "src"
    $WheelDist = Join-Path $TempRoot "dist"
    $WheelVenv = Join-Path $TempRoot "mak-wheel-venv"
    $WheelPython = Join-Path $WheelVenv "Scripts\python.exe"
    $WheelCli = Join-Path $WheelVenv "Scripts\multiagent-kit.exe"
    $DemoDir = Join-Path $TempRoot "mak-ci-demo"

    Invoke-Step "6/8 Build wheel from isolated working-tree snapshot and install into fresh venv" {
        & $PythonExe -c "import pathlib, shutil, subprocess, sys; dst = pathlib.Path(sys.argv[1]); dst.mkdir(parents=True, exist_ok=True); rels = [ln.strip() for ln in subprocess.check_output(['git', 'ls-files', '--cached', '--others', '--exclude-standard', '--', 'pyproject.toml', 'README.md', 'LICENSE', 'multiagent_kit', 'kit'], text=True).splitlines() if ln.strip()]; [((dst / r).parent.mkdir(parents=True, exist_ok=True), shutil.copy2(r, dst / r)) for r in rels if pathlib.Path(r).is_file()]" $SrcExport
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

        Push-Location $SrcExport
        try {
            & $PythonExe -m build --wheel --no-isolation --outdir $WheelDist
            if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
        } finally {
            Pop-Location
        }

        $WheelFile = Get-ChildItem (Join-Path $WheelDist "*.whl") | Sort-Object Name | Select-Object -Last 1
        if (-not $WheelFile) {
            Write-Error "No wheel file found in $WheelDist"
            exit 1
        }

        & $PythonExe -c "import subprocess, sys, zipfile; tracked = {ln.strip() for ln in subprocess.check_output(['git', 'ls-files', 'kit'], text=True).splitlines() if ln.strip()}; names = set(zipfile.ZipFile(sys.argv[1]).namelist()); missing = sorted(tracked - names); assert not missing, f'Missing kit files in wheel: {missing}'" $WheelFile.FullName
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

        & $PythonExe -m venv $WheelVenv
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

        & $WheelPython -m pip install --no-deps $WheelFile.FullName
    }

    Invoke-Step "7/8 Run installed wheel CLI from neutral directory" {
        Push-Location $TempRoot
        try {
            & $WheelCli --help
            if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
            & $WheelCli fixture create $DemoDir --variant fix
            if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
            & $WheelCli install --target $DemoDir --dry-run
        } finally {
            Pop-Location
        }
    }

    Write-Host "`n=== 8/8 Assert doctor --json fails when agy is absent ==="
    $Step8Script = @'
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
'@
    $Step8Script | & $PythonExe - $WheelCli $DemoDir $TempRoot
    if ($LASTEXITCODE -ne 0) {
        throw "Step '8/8 Assert doctor --json fails when agy is absent' failed with exit code $LASTEXITCODE"
    }

    Write-Host "`nAll 8 local CI checks passed."
} finally {
    Pop-Location
    if (Test-Path $TempRoot) { Remove-Item -Recurse -Force $TempRoot -ErrorAction SilentlyContinue }
}
