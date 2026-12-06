from __future__ import annotations

import contextlib
import hashlib
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from typing import Any

from multiagent_kit.agy import resolve_agy
from multiagent_kit.constants import DEFAULT_FORBIDDEN_ADDED, DEFAULT_PROTECTED
from multiagent_kit.worktree import is_git_repo, is_repo_clean, run_git

MANIFEST_SCHEMA = "multiagent-kit/install-manifest@1"
MANIFEST_REL_PATH = ".agents/.multiagent-kit-manifest.json"
PLUGIN_NAME = "multiagent-kit"
VALID_INSTALL_MODES: tuple[str, ...] = ("workspace", "plugin")
_PREEXISTING_UNKNOWN_OWNER = "__preexisting_unknown_owner__"

D3_PERMISSIONS: dict[str, list[str]] = {
    "allow": [
        r"command(regex:^git (status|diff)([ \t]+[\w./-]+)*$)",
        (
            r"command(regex:^(?:\.venv[/\\](?:Scripts|bin)[/\\])?"
            r"python(?:\.exe)? -m pytest([ \t]+[\w./:=-]+)*$)"
        ),
        (
            r"command(regex:^(?:\.venv[/\\](?:Scripts|bin)[/\\])?"
            r"ruff(?:\.exe)? check([ \t]+[\w./:=-]+)*$)"
        ),
    ],
    "deny": [
        r"command(regex:(?m)^git (push|reset|clean).*)",
        r"command(regex:(?m).*\.\..*)",
        (
            r"command(regex:(?m).*--(debug|output|no-index|deselect|collect-only|"
            r"collectonly|co|ignore|ignore-glob|rootdir|confcutdir|noconftest|"
            r"override-ini|basetemp|junitxml|log-file|pastebin|select|exclude|"
            r"extend-exclude|per-file-ignores|add-noqa|fix|unsafe-fixes|config|"
            r"exit-zero)\b.*)"
        ),
        r"command(regex:(?m).*(pytest|ruff).*[ \t]-[a-zA-Z]*(k|p|c|o|e)([ \t=:\w./-]|$).*)",
        r"command(regex:(?m).*pytest.*[ \t]-[a-zA-Z]*m([ \t=:\w./-]|$).*)",
    ],
}


class InstallError(Exception):
    """Raised when installation or uninstallation fails safety or validation checks."""


class ConfigProtectionError(InstallError):
    """Terminal error raised when config.json cannot be safely restored after a plugin command."""


def is_reparse_or_symlink(path: pathlib.Path) -> bool:
    if path.is_symlink():
        return True
    is_junc = getattr(path, "is_junction", None)
    if callable(is_junc):
        try:
            return bool(is_junc())
        except OSError:
            return False
    return False


def validate_safe_target_subpath(
    root: pathlib.Path,
    rel_path: str,
    *,
    require_dot_agents: bool = False,
    allow_leaf_file_symlink: bool = False,
) -> pathlib.Path:
    rel_obj = pathlib.Path(rel_path)
    if rel_obj.is_absolute() or not rel_obj.parts:
        raise InstallError(f"Unsafe absolute or empty path: '{rel_path}'")
    if any(part in ("..", ".") for part in rel_obj.parts):
        raise InstallError(f"Unsafe traversal path: '{rel_path}'")
    if require_dot_agents and (len(rel_obj.parts) < 2 or rel_obj.parts[0] != ".agents"):
        raise InstallError(f"Manifest path must reside under '.agents/': '{rel_path}'")

    cur = root
    for idx, part in enumerate(rel_obj.parts):
        cur = cur / part
        is_leaf = idx == len(rel_obj.parts) - 1
        if is_reparse_or_symlink(cur):
            if is_leaf and allow_leaf_file_symlink and cur.is_symlink() and not cur.is_dir():
                return cur
            raise InstallError(f"Refusing to traverse symlink or junction at '{cur}'")
    return cur


def default_settings_path() -> pathlib.Path:
    override = os.environ.get("MULTIAGENT_KIT_SETTINGS_PATH")
    if override and override.strip():
        return pathlib.Path(override.strip())
    return pathlib.Path.home() / ".gemini" / "antigravity-cli" / "settings.json"


def default_config_json_path() -> pathlib.Path:
    override = os.environ.get("MULTIAGENT_KIT_CONFIG_JSON_PATH")
    if override and override.strip():
        return pathlib.Path(override.strip())
    return pathlib.Path.home() / ".gemini" / "config" / "config.json"


def default_plugins_dir() -> pathlib.Path:
    override = os.environ.get("MULTIAGENT_KIT_PLUGINS_DIR")
    if override and override.strip():
        return pathlib.Path(override.strip())
    return pathlib.Path.home() / ".gemini" / "config" / "plugins"


def find_kit_dir() -> pathlib.Path:
    override = os.environ.get("MULTIAGENT_KIT_SOURCE_DIR")
    if override and override.strip():
        base = pathlib.Path(override.strip()).resolve()
        for cand in (base, base / "kit"):
            if (cand / "plugin.json").is_file() and (cand / "hooks.json").is_file():
                return cand
        raise InstallError(
            f"MULTIAGENT_KIT_SOURCE_DIR '{override}' does not contain plugin.json and hooks.json"
        )

    pkg_dir = pathlib.Path(__file__).resolve().parent
    candidates = [
        pkg_dir / "kit",
        pkg_dir.parent / "kit",
    ]
    for candidate in candidates:
        if (candidate / "plugin.json").is_file() and (candidate / "hooks.json").is_file():
            return candidate
    raise InstallError("Packaged kit directory not found (expected plugin.json and hooks.json)")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def collect_kit_files(kit_dir: pathlib.Path) -> list[tuple[pathlib.Path, str, str]]:
    """Return sorted list of (source_path, workspace_rel_posix, plugin_rel_posix)."""
    entries: list[tuple[pathlib.Path, str, str]] = []
    subdirs = ("agents", "rules", "skills", "hooks")
    for sub in subdirs:
        folder = kit_dir / sub
        if is_reparse_or_symlink(folder) or not folder.is_dir():
            raise InstallError(f"Kit directory missing or unsafe required folder: {folder}")
        for p in sorted(folder.rglob("*")):
            if is_reparse_or_symlink(p):
                raise InstallError(f"Refusing symlink or junction inside kit source: {p}")
            if not p.is_file():
                continue
            if "__pycache__" in p.parts or p.suffix == ".pyc":
                continue
            rel_in_kit = p.relative_to(kit_dir).as_posix()
            entries.append((p, f".agents/{rel_in_kit}", rel_in_kit))

    hooks_json = kit_dir / "hooks.json"
    if is_reparse_or_symlink(hooks_json) or not hooks_json.is_file():
        raise InstallError(f"Kit directory missing hooks.json: {hooks_json}")
    entries.append((hooks_json, ".agents/hooks.json", "hooks.json"))
    entries.sort(key=lambda item: item[1])
    return entries


def collect_plugin_kit_files(kit_dir: pathlib.Path) -> list[tuple[pathlib.Path, str]]:
    """Return sorted list of (source_path, plugin_rel_posix) covering the entire staged plugin."""
    if is_reparse_or_symlink(kit_dir) or not kit_dir.is_dir():
        raise InstallError(f"Kit directory missing or unsafe: {kit_dir}")
    collect_kit_files(kit_dir)
    plugin_json = kit_dir / "plugin.json"
    if is_reparse_or_symlink(plugin_json) or not plugin_json.is_file():
        raise InstallError(f"Kit directory missing plugin.json: {plugin_json}")

    entries: list[tuple[pathlib.Path, str]] = []
    for p in sorted(kit_dir.rglob("*")):
        if is_reparse_or_symlink(p):
            raise InstallError(f"Refusing symlink or junction inside kit source: {p}")
        if not p.is_file():
            continue
        if "__pycache__" in p.parts or p.suffix == ".pyc":
            continue
        rel_in_kit = p.relative_to(kit_dir).as_posix()
        entries.append((p, rel_in_kit))
    entries.sort(key=lambda item: item[1])
    return entries


def resolve_verified_host_python() -> str:
    if sys.version_info >= (3, 11) and pathlib.Path(sys.executable).is_file():
        return pathlib.Path(sys.executable).resolve().as_posix()

    clean_env = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")}
    candidates: list[str] = []
    for name in ("python3", "python"):
        found = shutil.which(name)
        if found and found not in candidates:
            candidates.append(found)

    for cand in candidates:
        if not cand:
            continue
        try:
            proc = subprocess.run(
                [
                    cand,
                    "-I",
                    "-S",
                    "-c",
                    "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)",
                ],
                cwd=tempfile.gettempdir(),
                env=clean_env,
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            if proc.returncode == 0:
                return pathlib.Path(cand).resolve().as_posix()
        except Exception:
            continue
    raise InstallError("Could not locate a working Python >= 3.11 interpreter on this host")


def render_plugin_hooks_json(raw_hooks_bytes: bytes, python_posix: str) -> bytes:
    data = json.loads(raw_hooks_bytes.decode("utf-8"))
    for events in data.values():
        if not isinstance(events, dict):
            continue
        for matchers in events.values():
            if not isinstance(matchers, list):
                continue
            for entry in matchers:
                if not isinstance(entry, dict):
                    continue
                hooks_list = entry.get("hooks")
                if not isinstance(hooks_list, list):
                    continue
                for h in hooks_list:
                    if isinstance(h, dict) and h.get("command") == "python hooks/guard.py":
                        h["command"] = f'"{python_posix}" hooks/guard.py'
    return (json.dumps(data, indent=2) + "\n").encode("utf-8")


def detect_test_cmd(target_dir: pathlib.Path) -> str | None:
    pyproject = target_dir / "pyproject.toml"
    if pyproject.is_file():
        try:
            data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
            if "pytest" in data.get("tool", {}):
                return "python -m pytest -q"
        except Exception:
            pass

    for marker in ("pytest.ini", "conftest.py"):
        if (target_dir / marker).is_file():
            return "python -m pytest -q"

    for cfg_name, header in (("tox.ini", "[pytest]"), ("setup.cfg", "[tool:pytest]")):
        cfg_file = target_dir / cfg_name
        if cfg_file.is_file():
            text = cfg_file.read_text(encoding="utf-8", errors="replace")
            if header in text:
                return "python -m pytest -q"

    tests_dir = target_dir / "tests"
    if tests_dir.is_dir() and (
        any(tests_dir.rglob("test_*.py")) or any(tests_dir.rglob("*_test.py"))
    ):
        return "python -m pytest -q"

    if any(target_dir.glob("test_*.py")) or any(target_dir.glob("*_test.py")):
        return "python -m pytest -q"

    return None


def _format_toml_value(val: Any) -> str:
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, int):
        return str(val)
    if isinstance(val, float):
        return repr(val)
    if isinstance(val, str):
        return json.dumps(val)
    if isinstance(val, list):
        if not val:
            return "[]"
        inner = ",\n".join(f"    {_format_toml_value(item)}" for item in val)
        return f"[\n{inner},\n]"
    raise InstallError(f"Unsupported value type in team.toml for '{val!r}'")


def format_team_toml(
    test_cmd: str,
    protected: list[str],
    forbidden_added: list[str],
    extra_data: dict[str, Any] | None = None,
) -> str:
    lines = [
        f"test_cmd = {_format_toml_value(test_cmd)}",
        f"protected = {_format_toml_value(protected)}",
        f"forbidden_added = {_format_toml_value(forbidden_added)}",
    ]
    if extra_data:
        for k, v in extra_data.items():
            if k in ("test_cmd", "protected", "forbidden_added"):
                continue
            lines.append(f"{k} = {_format_toml_value(v)}")
    rendered = "\n".join(lines) + "\n"
    tomllib.loads(rendered)
    return rendered


def _read_valid_json_object_file(path: pathlib.Path) -> dict[str, Any] | None:
    try:
        if not path.is_file():
            return None
        raw = path.read_bytes()
        if not raw.strip():
            return None
        parsed = json.loads(raw.decode("utf-8"))
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        return None


def _atomic_write_bytes(path: pathlib.Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_str = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp_path = pathlib.Path(tmp_str)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def _config_state_intact(
    config_path: pathlib.Path,
    *,
    existed_before: bool,
    non_plugin_before: dict[str, Any],
    other_plugins_dict_before: dict[str, Any],
    other_plugins_list_before: list[Any],
) -> tuple[bool, str]:
    if not existed_before:
        try:
            exists_now = config_path.exists()
        except OSError as exc:
            return False, f"Cannot inspect {config_path} after agy plugin command ({exc})."
        if not exists_now:
            return True, ""
        parsed_new = _read_valid_json_object_file(config_path)
        if parsed_new is None:
            return False, f"Newly created {config_path} did not parse as a JSON object."
        return True, ""

    parsed_after = _read_valid_json_object_file(config_path)
    if parsed_after is None:
        return (
            False,
            f"{config_path} became unreadable, empty, or invalid after agy plugin command.",
        )
    for key, expected_val in non_plugin_before.items():
        if key not in parsed_after or parsed_after[key] != expected_val:
            return (
                False,
                f"{config_path} lost pre-existing owner key '{key}' after agy plugin command.",
            )
    if other_plugins_dict_before:
        plugins_after = parsed_after.get("plugins")
        if not isinstance(plugins_after, dict):
            return False, f"{config_path} lost 'plugins' object after agy plugin command."
        for pkey, pval in other_plugins_dict_before.items():
            if pkey not in plugins_after or plugins_after[pkey] != pval:
                return (
                    False,
                    f"{config_path} lost unrelated plugin entry '{pkey}' after agy plugin command.",
                )
    if other_plugins_list_before:
        plugins_list_after = parsed_after.get("plugins")
        if not isinstance(plugins_list_after, list):
            return False, f"{config_path} lost 'plugins' list after agy plugin command."
        for entry in other_plugins_list_before:
            if entry not in plugins_list_after:
                return (
                    False,
                    f"{config_path} lost unrelated plugin entry '{entry}' "
                    "after agy plugin command.",
                )
    return True, ""


def protect_config_json[T](config_path: pathlib.Path, fn: Callable[[], T]) -> T:
    existed_before = config_path.is_file()
    backup_bytes: bytes | None = None
    non_plugin_before: dict[str, Any] = {}
    other_plugins_dict_before: dict[str, Any] = {}
    other_plugins_list_before: list[Any] = []
    disk_bak: pathlib.Path | None = None
    # Fail-safe default: retain on-disk backup until post-check or restoration positively succeeds
    retain_disk_bak = existed_before

    if existed_before:
        backup_bytes = config_path.read_bytes()
        try:
            parsed_before = json.loads(backup_bytes.decode("utf-8"))
            if not isinstance(parsed_before, dict):
                raise ValueError("top-level JSON value is not an object")
            non_plugin_before = {k: v for k, v in parsed_before.items() if k != "plugins"}
            raw_plugins = parsed_before.get("plugins")
            if isinstance(raw_plugins, dict):
                other_plugins_dict_before = {
                    pk: pv for pk, pv in raw_plugins.items() if pk != PLUGIN_NAME
                }
            elif isinstance(raw_plugins, list):
                other_plugins_list_before = [
                    p
                    for p in raw_plugins
                    if p != PLUGIN_NAME
                    and not (isinstance(p, dict) and p.get("name") == PLUGIN_NAME)
                ]
        except Exception as exc:
            raise InstallError(
                f"Refusing to run agy plugin command because existing {config_path} "
                f"does not parse as a JSON object: {exc}"
            ) from exc

        config_path.parent.mkdir(parents=True, exist_ok=True)
        bak_fd, bak_str = tempfile.mkstemp(
            prefix=f".{config_path.name}.mak-bak.",
            suffix=".json",
            dir=str(config_path.parent),
        )
        os.close(bak_fd)
        disk_bak = pathlib.Path(bak_str)
        _atomic_write_bytes(disk_bak, backup_bytes)

    def _restore_or_retain_backup(primary_reason: str) -> None:
        nonlocal retain_disk_bak
        if existed_before and backup_bytes is not None:
            try:
                _atomic_write_bytes(config_path, backup_bytes)
                retain_disk_bak = False
            except OSError as restore_exc:
                retain_disk_bak = True
                raise ConfigProtectionError(
                    f"{primary_reason} Failed to restore '{config_path}' ({restore_exc}); "
                    f"original backup retained at '{disk_bak}'."
                ) from restore_exc
        else:
            with contextlib.suppress(OSError):
                if config_path.is_file():
                    config_path.unlink(missing_ok=True)
            retain_disk_bak = False

    try:
        try:
            result = fn()
        except BaseException as call_exc:
            ok, reason = _config_state_intact(
                config_path,
                existed_before=existed_before,
                non_plugin_before=non_plugin_before,
                other_plugins_dict_before=other_plugins_dict_before,
                other_plugins_list_before=other_plugins_list_before,
            )
            if ok:
                retain_disk_bak = False
            else:
                _restore_or_retain_backup(f"{call_exc}; {reason}")
            raise

        ok, reason = _config_state_intact(
            config_path,
            existed_before=existed_before,
            non_plugin_before=non_plugin_before,
            other_plugins_dict_before=other_plugins_dict_before,
            other_plugins_list_before=other_plugins_list_before,
        )
        if not ok:
            _restore_or_retain_backup(reason)
            if existed_before and backup_bytes is not None:
                raise InstallError(f"{reason} Restored backup.")
            raise InstallError(reason)

        retain_disk_bak = False
        return result
    finally:
        if disk_bak is not None and not retain_disk_bak:
            disk_bak.unlink(missing_ok=True)


def _plugin_owners_registry_path() -> pathlib.Path:
    return default_plugins_dir() / ".multiagent-kit-plugin-owners.json"


@contextlib.contextmanager
def _plugin_owners_lock() -> Iterator[None]:
    lock_dir = default_plugins_dir()
    lock_dir.mkdir(parents=True, exist_ok=True)
    lock_path = lock_dir / ".multiagent-kit-plugin-owners.lock"
    deadline = time.monotonic() + 10.0
    fh = open(lock_path, "a+b")
    locked = False
    try:
        while not locked:
            try:
                if sys.platform == "win32":
                    import msvcrt

                    fh.seek(0, os.SEEK_END)
                    if fh.tell() == 0:
                        fh.write(b"0")
                        fh.flush()
                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                locked = True
            except OSError as exc:
                if time.monotonic() >= deadline:
                    raise InstallError(
                        f"Timed out waiting for shared plugin owner lock '{lock_path}'"
                    ) from exc
                time.sleep(0.05)
        yield
    finally:
        if locked:
            with contextlib.suppress(OSError):
                if sys.platform == "win32":
                    import msvcrt

                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        with contextlib.suppress(OSError):
            fh.close()


def _read_plugin_owners_strict(*, require_exists: bool = False) -> list[str]:
    reg_path = _plugin_owners_registry_path()
    if not reg_path.exists():
        if require_exists:
            raise InstallError(
                f"Shared plugin owner registry '{reg_path}' is missing; refusing global plugin "
                "uninstall because sole ownership cannot be verified."
            )
        return []
    if not reg_path.is_file() or is_reparse_or_symlink(reg_path):
        raise InstallError(f"Unsafe or invalid shared plugin owner registry at '{reg_path}'")
    try:
        raw = json.loads(reg_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise InstallError(
            f"Shared plugin owner registry '{reg_path}' is unreadable or corrupted: {exc}"
        ) from exc
    if not isinstance(raw, list) or any(
        not isinstance(item, str) or not item.strip() for item in raw
    ):
        raise InstallError(
            f"Shared plugin owner registry '{reg_path}' must be a JSON array of repository paths."
        )

    active: list[str] = []
    for item in raw:
        stripped = item.strip()
        if stripped == _PREEXISTING_UNKNOWN_OWNER:
            if _PREEXISTING_UNKNOWN_OWNER not in active:
                active.append(_PREEXISTING_UNKNOWN_OWNER)
            continue
        repo_p = pathlib.Path(stripped)
        try:
            norm = str(repo_p.resolve()) if repo_p.exists() else stripped
        except OSError:
            norm = stripped
        if norm not in active:
            active.append(norm)
    return active


def _write_plugin_owners_atomic(owners: list[str]) -> None:
    reg_path = _plugin_owners_registry_path()
    unique_sorted = sorted(set(owners))
    if not unique_sorted:
        reg_path.unlink(missing_ok=True)
        return
    payload = (json.dumps(unique_sorted, indent=2) + "\n").encode("utf-8")
    _atomic_write_bytes(reg_path, payload)


def _has_git_head(repo_dir: pathlib.Path) -> bool:
    res = run_git(repo_dir, "rev-parse", "--verify", "--quiet", "HEAD", check=False)
    return res.returncode == 0


def _print_permissions_guidance(settings_path: pathlib.Path) -> None:
    snippet = json.dumps({"permissions": D3_PERMISSIONS}, indent=2)
    print(f"\nPlatform permission profile target: {settings_path}")
    print("Recommended D3 anchored-regex rules (never applied without --apply-permissions):")
    print(snippet)


def _merge_permissions(existing_perms: Any) -> dict[str, Any]:
    merged: dict[str, Any] = dict(existing_perms) if isinstance(existing_perms, dict) else {}
    for bucket in ("allow", "deny"):
        cur = merged.get(bucket)
        out_list: list[str] = (
            [x for x in cur if isinstance(x, str)] if isinstance(cur, list) else []
        )
        for rule in D3_PERMISSIONS[bucket]:
            if rule not in out_list:
                out_list.append(rule)
        merged[bucket] = out_list
    return merged


def _ensure_interactive_tty_for_permissions() -> None:
    if not sys.stdin.isatty():
        raise InstallError(
            "--apply-permissions requires an interactive terminal (TTY); "
            "redirected or non-interactive stdin is not permitted."
        )


def _apply_permissions_interactively(settings_path: pathlib.Path) -> bool:
    _ensure_interactive_tty_for_permissions()
    prompt = f"\nApply D3 permission rules to '{settings_path}'? [y/N]: "
    sys.stdout.write(prompt)
    sys.stdout.flush()
    line = sys.stdin.readline()
    if line.strip().lower() not in ("y", "yes"):
        print("Skipped applying permission rules.")
        return False

    existing_obj: dict[str, Any] = {}
    if settings_path.is_file():
        raw_bytes = settings_path.read_bytes()
        try:
            loaded = json.loads(raw_bytes.decode("utf-8"))
            if not isinstance(loaded, dict):
                raise ValueError("settings.json top-level value must be a JSON object")
            existing_obj = dict(loaded)
        except Exception as exc:
            raise InstallError(f"Cannot parse existing '{settings_path}': {exc}") from exc
        ts = datetime.now(UTC).strftime("%Y%m%d-%H%M%S-%f")
        backup_path = settings_path.with_name(f"{settings_path.name}.bak.{ts}")
        _atomic_write_bytes(backup_path, raw_bytes)
        print(f"Backed up existing settings to '{backup_path}'.")

    existing_obj["permissions"] = _merge_permissions(existing_obj.get("permissions"))
    _atomic_write_bytes(settings_path, (json.dumps(existing_obj, indent=2) + "\n").encode("utf-8"))
    print(f"Applied D3 permission rules to '{settings_path}'.")
    return True


def _verify_installed_plugin_bundle(
    plugin_target: pathlib.Path,
    plugin_entries: list[tuple[pathlib.Path, str]],
    expected_hashes: dict[str, str],
) -> None:
    if not plugin_target.is_dir() or is_reparse_or_symlink(plugin_target):
        raise InstallError(
            f"agy plugin install exited 0, but plugin directory is missing or unsafe at "
            f"'{plugin_target}'."
        )
    bad: list[str] = []
    for _src, plug_rel in plugin_entries:
        pf = plugin_target / plug_rel
        if (
            is_reparse_or_symlink(pf)
            or not pf.is_file()
            or sha256_bytes(pf.read_bytes()) != expected_hashes[plug_rel]
        ):
            bad.append(plug_rel)
    if bad:
        raise InstallError(
            f"Post-install verification failed for global plugin at '{plugin_target}' "
            f"(missing or hash mismatch: {bad})."
        )


def install_kit(
    target: pathlib.Path,
    *,
    mode: str = "workspace",
    test_cmd: str | None = None,
    force: bool = False,
    dry_run: bool = False,
    apply_permissions: bool = False,
    no_commit: bool = False,
) -> int:
    if mode not in VALID_INSTALL_MODES:
        raise InstallError(f"Unsupported install mode '{mode}'; choose from {VALID_INSTALL_MODES}")

    if is_reparse_or_symlink(target):
        raise InstallError(f"Refusing symlink or junction target repository: {target}")
    target_dir = target.resolve()
    if not target_dir.exists() or not target_dir.is_dir():
        raise InstallError(f"Target repository directory does not exist: {target_dir}")

    if apply_permissions and not dry_run:
        _ensure_interactive_tty_for_permissions()

    try:
        git_repo = is_git_repo(target_dir)
    except FileNotFoundError as exc:
        if not dry_run and not no_commit:
            raise InstallError(
                f"Target '{target_dir}' resides inside a Git repository, but 'git' executable "
                "was not found on PATH; install Git or pass --no-commit."
            ) from exc
        git_repo = False

    kit_dir = find_kit_dir()
    kit_entries = collect_kit_files(kit_dir)
    plugin_entries = collect_plugin_kit_files(kit_dir) if mode == "plugin" else []
    settings_path = default_settings_path()
    config_json_path = default_config_json_path()

    manifest_path = validate_safe_target_subpath(
        target_dir, MANIFEST_REL_PATH, require_dot_agents=True
    )
    team_toml_path = validate_safe_target_subpath(
        target_dir, ".agents/team.toml", require_dot_agents=True
    )
    gitignore_path = validate_safe_target_subpath(target_dir, ".gitignore")

    old_manifest: dict[str, Any] | None = None
    if manifest_path.is_file():
        try:
            loaded_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            if not isinstance(loaded_manifest, dict):
                raise ValueError("manifest root must be an object")
            old_manifest = loaded_manifest
        except Exception as exc:
            if not force:
                raise InstallError(
                    f"Existing manifest '{manifest_path}' is invalid JSON ({exc}); "
                    "pass --force to replace it."
                ) from exc

    if old_manifest is not None:
        old_mode = old_manifest.get("mode")
        if old_mode in VALID_INSTALL_MODES and old_mode != mode:
            raise InstallError(
                f"Repository already has multiagent-kit installed in '{old_mode}' mode; "
                f"run 'multiagent-kit uninstall --target \"{target_dir}\"' before "
                f"installing in '{mode}' mode."
            )

    # Resolve team.toml plan
    planned_team_toml: str | None = None
    if team_toml_path.is_file():
        try:
            existing_toml_text = team_toml_path.read_text(encoding="utf-8")
            existing_toml = tomllib.loads(existing_toml_text)
        except Exception as exc:
            raise InstallError(f"Existing '{team_toml_path}' is invalid TOML: {exc}") from exc

        existing_test_cmd = existing_toml.get("test_cmd")
        if test_cmd is not None:
            new_toml = format_team_toml(
                test_cmd,
                list(existing_toml.get("protected", DEFAULT_PROTECTED)),
                list(existing_toml.get("forbidden_added", DEFAULT_FORBIDDEN_ADDED)),
                extra_data=existing_toml,
            )
            if new_toml != existing_toml_text:
                planned_team_toml = new_toml
        else:
            if not isinstance(existing_test_cmd, str) or not existing_test_cmd.strip():
                detected = detect_test_cmd(target_dir)
                if not detected:
                    raise InstallError(
                        "Existing .agents/team.toml has no 'test_cmd' and pytest could not be "
                        "auto-detected; pass --test-cmd explicitly."
                    )
                planned_team_toml = format_team_toml(
                    detected,
                    list(existing_toml.get("protected", DEFAULT_PROTECTED)),
                    list(existing_toml.get("forbidden_added", DEFAULT_FORBIDDEN_ADDED)),
                    extra_data=existing_toml,
                )
            elif old_manifest is None and "forbidden_added" not in existing_toml:
                planned_team_toml = format_team_toml(
                    existing_test_cmd,
                    list(existing_toml.get("protected", DEFAULT_PROTECTED)),
                    list(DEFAULT_FORBIDDEN_ADDED),
                    extra_data=existing_toml,
                )
    else:
        effective_test_cmd = test_cmd if test_cmd is not None else detect_test_cmd(target_dir)
        if not effective_test_cmd or not effective_test_cmd.strip():
            raise InstallError(
                f"Could not auto-detect test command in '{target_dir}'; "
                "pass --test-cmd '<command>' explicitly."
            )
        planned_team_toml = format_team_toml(
            effective_test_cmd,
            list(DEFAULT_PROTECTED),
            list(DEFAULT_FORBIDDEN_ADDED),
        )

    # Resolve .gitignore plan
    planned_gitignore: str | None = None
    if gitignore_path.is_file():
        existing_gi = gitignore_path.read_text(encoding="utf-8")
        gi_lines = [ln.strip() for ln in existing_gi.splitlines()]
        if ".multiagent-kit/" not in gi_lines and ".multiagent-kit" not in gi_lines:
            sep = "" if (not existing_gi or existing_gi.endswith("\n")) else "\n"
            planned_gitignore = f"{existing_gi}{sep}.multiagent-kit/\n"
    else:
        planned_gitignore = ".multiagent-kit/\n"

    # Check kit files and build manifest plan
    new_manifest_files: dict[str, str] = {}
    new_plugin_files: dict[str, str] = {}
    files_to_copy: list[tuple[pathlib.Path, pathlib.Path, str]] = []
    rendered_plugin_hooks: bytes | None = None

    if mode == "workspace":
        old_files = (
            old_manifest.get("files", {})
            if isinstance(old_manifest, dict) and isinstance(old_manifest.get("files"), dict)
            else {}
        )
        for src_file, ws_rel, _plug_rel in kit_entries:
            dst_file = validate_safe_target_subpath(target_dir, ws_rel, require_dot_agents=True)
            src_sha = sha256_bytes(src_file.read_bytes())
            new_manifest_files[ws_rel] = src_sha
            if dst_file.exists():
                if not dst_file.is_file():
                    raise InstallError(f"Destination path exists and is not a file: {dst_file}")
                dst_sha = sha256_bytes(dst_file.read_bytes())
                if dst_sha == src_sha:
                    continue
                recorded_sha = old_files.get(ws_rel)
                if not force:
                    reason = (
                        "modified since installation (SHA-256 mismatch)"
                        if recorded_sha is not None
                        else "already exists with different contents"
                    )
                    raise InstallError(
                        f"Refusing to overwrite '{ws_rel}' ({reason}); pass --force to overwrite."
                    )
            files_to_copy.append((src_file, dst_file, ws_rel))
    else:
        verified_python = resolve_verified_host_python()
        for src_file, plug_rel in plugin_entries:
            raw_b = src_file.read_bytes()
            if plug_rel == "hooks.json":
                rendered_plugin_hooks = render_plugin_hooks_json(raw_b, verified_python)
                new_plugin_files[plug_rel] = sha256_bytes(rendered_plugin_hooks)
            else:
                new_plugin_files[plug_rel] = sha256_bytes(raw_b)

    new_manifest_obj: dict[str, Any] = {
        "schema": MANIFEST_SCHEMA,
        "mode": mode,
        "files": new_manifest_files,
    }
    if mode == "plugin":
        new_manifest_obj["plugin_name"] = PLUGIN_NAME
        new_manifest_obj["plugin_files"] = new_plugin_files

    rendered_manifest = json.dumps(new_manifest_obj, indent=2, sort_keys=True) + "\n"
    manifest_needs_write = (
        not manifest_path.is_file()
        or manifest_path.read_text(encoding="utf-8") != rendered_manifest
    )

    git_clean_before = git_repo and _has_git_head(target_dir) and is_repo_clean(target_dir)

    if dry_run:
        print(f"Target repository: {target_dir}")
        print(f"Install mode: {mode}")
        if mode == "workspace":
            for _src, _dst, ws_rel in files_to_copy:
                print(f"  Would write {ws_rel}")
            if not files_to_copy:
                print("  Workspace kit files already match expected SHA-256 hashes")
        else:
            print(f"  Would run 'agy plugin validate {kit_dir}' and 'agy plugin install {kit_dir}'")
        if planned_team_toml is not None:
            print("  Would write .agents/team.toml")
        if planned_gitignore is not None:
            print("  Would add '.multiagent-kit/' to .gitignore")
        if manifest_needs_write:
            print(f"  Would write {MANIFEST_REL_PATH}")
        if (
            git_clean_before
            and not no_commit
            and (
                files_to_copy
                or planned_team_toml is not None
                or planned_gitignore is not None
                or manifest_needs_write
            )
        ):
            print("  Would stage and commit installed kit files (--no-commit to skip)")
        if apply_permissions:
            print(f"  Would prompt to apply D3 permission rules to {settings_path}")
        _print_permissions_guidance(settings_path)
        print("DRY RUN — nothing changed")
        return 0

    lock_ctx: contextlib.AbstractContextManager[None] = (
        _plugin_owners_lock() if mode == "plugin" else contextlib.nullcontext()
    )
    touched_rel_paths: list[str] = []

    with lock_ctx:
        plugin_already_ok = True
        untracked_preexisting = False
        owners: list[str] = []
        if mode == "plugin":
            reg_path = _plugin_owners_registry_path()
            reg_existed = reg_path.exists()
            owners = _read_plugin_owners_strict(require_exists=False)
            plugin_target = default_plugins_dir() / PLUGIN_NAME
            if plugin_target.exists() and not reg_existed:
                if not force:
                    raise InstallError(
                        f"Global plugin '{PLUGIN_NAME}' already exists at '{plugin_target}' "
                        f"without shared owner registry '{reg_path}'; pass --force to reinstall "
                        "while preserving shared-plugin protection."
                    )
                untracked_preexisting = True

            if not plugin_target.is_dir():
                plugin_already_ok = False
            else:
                mismatched_plugin_files: list[str] = []
                for _src, plug_rel in plugin_entries:
                    pf = plugin_target / plug_rel
                    if (
                        not pf.is_file()
                        or sha256_bytes(pf.read_bytes()) != new_plugin_files[plug_rel]
                    ):
                        mismatched_plugin_files.append(plug_rel)
                if mismatched_plugin_files:
                    if not force:
                        raise InstallError(
                            f"Refusing to overwrite modified global plugin file(s) "
                            f"{mismatched_plugin_files} in '{plugin_target}'; "
                            "pass --force to overwrite."
                        )
                    plugin_already_ok = False
                elif force:
                    plugin_already_ok = False

        nothing_to_write = (
            not files_to_copy
            and plugin_already_ok
            and planned_team_toml is None
            and planned_gitignore is None
            and not manifest_needs_write
        )
        if nothing_to_write:
            if mode == "plugin":
                norm_target = str(target_dir)
                changed_owners = False
                if untracked_preexisting and _PREEXISTING_UNKNOWN_OWNER not in owners:
                    owners.append(_PREEXISTING_UNKNOWN_OWNER)
                    changed_owners = True
                if norm_target not in owners:
                    owners.append(norm_target)
                    changed_owners = True
                if changed_owners:
                    _write_plugin_owners_atomic(owners)
            print(
                f"multiagent-kit ({mode}) is already installed at '{target_dir}'; nothing changed."
            )
            _print_permissions_guidance(settings_path)
            if apply_permissions:
                _apply_permissions_interactively(settings_path)
            return 0

        if mode == "plugin" and not plugin_already_ok:
            agy_tool = resolve_agy()
            assert rendered_plugin_hooks is not None
            plugin_target = default_plugins_dir() / PLUGIN_NAME

            with tempfile.TemporaryDirectory(prefix="mak-plugin-stage-") as stage_root:
                stage_kit = pathlib.Path(stage_root) / "kit"
                shutil.copytree(kit_dir, stage_kit, symlinks=False)
                (stage_kit / "hooks.json").write_bytes(rendered_plugin_hooks)

                def _run_plugin_validate() -> None:
                    val_proc = subprocess.run(
                        [*agy_tool.cmd_prefix, "plugin", "validate", str(stage_kit)],
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        timeout=30,
                        check=False,
                    )
                    if val_proc.returncode != 0:
                        raise InstallError(
                            f"agy plugin validate failed (exit {val_proc.returncode}): "
                            f"{(val_proc.stdout + val_proc.stderr).strip()}"
                        )

                protect_config_json(config_json_path, _run_plugin_validate)

                last_install_err: InstallError | None = None
                for attempt_idx in range(5):
                    try:

                        def _run_single_plugin_install() -> None:
                            inst_proc = subprocess.run(
                                [*agy_tool.cmd_prefix, "plugin", "install", str(stage_kit)],
                                capture_output=True,
                                text=True,
                                encoding="utf-8",
                                errors="replace",
                                timeout=30,
                                check=False,
                            )
                            if inst_proc.returncode != 0:
                                raise InstallError(
                                    f"agy plugin install failed (exit {inst_proc.returncode}): "
                                    f"{(inst_proc.stdout + inst_proc.stderr).strip()}"
                                )

                        protect_config_json(config_json_path, _run_single_plugin_install)
                        last_install_err = None
                        break
                    except ConfigProtectionError:
                        raise
                    except InstallError as exc:
                        last_install_err = exc
                        if attempt_idx < 4:
                            time.sleep(0.5)
                if last_install_err is not None:
                    raise last_install_err

                _verify_installed_plugin_bundle(plugin_target, plugin_entries, new_plugin_files)

        for src_file, dst_file, ws_rel in files_to_copy:
            dst_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_file, dst_file, follow_symlinks=False)
            touched_rel_paths.append(ws_rel)

        if planned_team_toml is not None:
            team_toml_path.parent.mkdir(parents=True, exist_ok=True)
            team_toml_path.write_text(planned_team_toml, encoding="utf-8", newline="\n")
            touched_rel_paths.append(".agents/team.toml")

        if planned_gitignore is not None:
            gitignore_path.write_text(planned_gitignore, encoding="utf-8", newline="\n")
            touched_rel_paths.append(".gitignore")

        if manifest_needs_write:
            manifest_path.parent.mkdir(parents=True, exist_ok=True)
            manifest_path.write_text(rendered_manifest, encoding="utf-8", newline="\n")
            touched_rel_paths.append(MANIFEST_REL_PATH)

        if mode == "plugin":
            norm_target = str(target_dir)
            if untracked_preexisting and _PREEXISTING_UNKNOWN_OWNER not in owners:
                owners.append(_PREEXISTING_UNKNOWN_OWNER)
            if norm_target not in owners:
                owners.append(norm_target)
            _write_plugin_owners_atomic(owners)

    committed_sha = ""
    if git_clean_before and not no_commit and touched_rel_paths:
        add_res = run_git(target_dir, "add", "--", *touched_rel_paths, check=False)
        if add_res.returncode != 0:
            raise InstallError(
                f"Failed to stage installed kit files {touched_rel_paths} "
                f"(exit {add_res.returncode}): "
                f"{(add_res.stdout + add_res.stderr).strip()}. "
                f"Files were written to '{target_dir}' and remain uncommitted."
            )
        staged_diff = run_git(
            target_dir, "diff", "--cached", "--quiet", "--", *touched_rel_paths, check=False
        )
        if staged_diff.returncode not in (0, 1):
            raise InstallError(
                f"Failed to inspect staged installation diff (exit {staged_diff.returncode}): "
                f"{(staged_diff.stdout + staged_diff.stderr).strip()}"
            )
        if staged_diff.returncode == 1:
            commit_res = run_git(
                target_dir,
                "-c",
                "user.name=MultiAgent Kit",
                "-c",
                "user.email=installer@multiagent-kit.invalid",
                "commit",
                "-qm",
                "chore(multiagent-kit): install team kit",
                "--only",
                "--",
                *touched_rel_paths,
                check=False,
            )
            if commit_res.returncode != 0:
                raise InstallError(
                    f"Repository Git policy rejected automatic install commit "
                    f"(exit {commit_res.returncode}): "
                    f"{(commit_res.stdout + commit_res.stderr).strip()}. "
                    "Installed files are written and staged in the index; "
                    "commit them manually after satisfying repository hook/signing requirements."
                )
            head_res = run_git(target_dir, "rev-parse", "--short", "HEAD", check=False)
            committed_sha = head_res.stdout.strip()
    elif git_repo and not git_clean_before and touched_rel_paths:
        print(
            "Note: repository had uncommitted changes before install; commit the installed "
            ".agents/ and .gitignore files before running 'multiagent-kit run'."
        )

    commit_note = f" (committed at {committed_sha})" if committed_sha else ""
    print(f"Installed multiagent-kit ({mode}) into '{target_dir}'{commit_note}.")
    _print_permissions_guidance(settings_path)
    if apply_permissions:
        _apply_permissions_interactively(settings_path)
    return 0


def _prune_empty_parents(start: pathlib.Path, stop_at: pathlib.Path) -> None:
    cur = start
    stop_resolved = stop_at.resolve()
    while (
        not is_reparse_or_symlink(cur)
        and cur.resolve() != stop_resolved
        and stop_resolved in cur.resolve().parents
    ):
        try:
            if cur.is_dir() and not any(cur.iterdir()):
                cur.rmdir()
            else:
                break
        except OSError:
            break
        cur = cur.parent


def uninstall_kit(target: pathlib.Path, *, remove_all: bool = False) -> int:
    if is_reparse_or_symlink(target):
        raise InstallError(f"Refusing symlink or junction target repository: {target}")
    target_dir = target.resolve()
    if not target_dir.exists() or not target_dir.is_dir():
        raise InstallError(f"Target repository directory does not exist: {target_dir}")

    manifest_path = validate_safe_target_subpath(
        target_dir, MANIFEST_REL_PATH, require_dot_agents=True
    )
    if not manifest_path.is_file():
        raise InstallError(f"No multiagent-kit manifest found at '{manifest_path}'")

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if not isinstance(manifest, dict) or not isinstance(manifest.get("files"), dict):
            raise ValueError("manifest missing 'files' object")
    except Exception as exc:
        raise InstallError(f"Invalid manifest at '{manifest_path}': {exc}") from exc

    mode = str(manifest.get("mode", "workspace"))
    if mode not in VALID_INSTALL_MODES:
        raise InstallError(f"Invalid install mode '{mode}' in '{manifest_path}'")

    agents_root = target_dir / ".agents"
    if is_reparse_or_symlink(agents_root):
        raise InstallError(f"Refusing to traverse symlink or junction at '{agents_root}'")

    team_toml_for_all: pathlib.Path | None = None
    runs_root_for_all: pathlib.Path | None = None
    if remove_all:
        team_toml_for_all = validate_safe_target_subpath(
            target_dir,
            ".agents/team.toml",
            require_dot_agents=True,
            allow_leaf_file_symlink=True,
        )
        runs_root_for_all = target_dir / ".multiagent-kit"
        if is_reparse_or_symlink(runs_root_for_all):
            raise InstallError(f"Refusing to remove symlink or junction at '{runs_root_for_all}'")

    known_ws_rels = {ws_rel for _src, ws_rel, _plug in collect_kit_files(find_kit_dir())}
    if mode == "plugin" and manifest["files"]:
        raise InstallError(
            f"Refusing corrupted plugin-mode manifest at '{manifest_path}': "
            f"unexpected workspace file entries {sorted(manifest['files'].keys())}."
        )

    reserved_rel_lower = {".agents/team.toml", MANIFEST_REL_PATH.lower()}
    reserved_team_resolved = str((target_dir / ".agents" / "team.toml").resolve()).lower()
    raw_candidates: list[pathlib.Path] = []
    for rel_path in sorted(manifest["files"].keys()):
        slash_rel = str(rel_path).replace("\\", "/")
        norm_rel_lower = slash_rel.lstrip("./").lower()
        if slash_rel.lower() in reserved_rel_lower or norm_rel_lower == "agents/team.toml":
            raise InstallError(
                f"Refusing corrupted manifest at '{manifest_path}': reserved file "
                f"'{rel_path}' must not appear in manifest 'files'."
            )
        raw_cand = validate_safe_target_subpath(
            target_dir,
            str(rel_path),
            require_dot_agents=True,
            allow_leaf_file_symlink=True,
        )
        if str(raw_cand.resolve()).lower() == reserved_team_resolved:
            raise InstallError(
                f"Refusing corrupted manifest at '{manifest_path}': '.agents/team.toml' "
                "is reserved and only removed with --all."
            )
        if slash_rel not in known_ws_rels:
            raise InstallError(
                f"Refusing damaged manifest at '{manifest_path}': '{rel_path}' is not a "
                "known multiagent-kit workspace file."
            )
        raw_candidates.append(raw_cand)

    uninst_lock_ctx: contextlib.AbstractContextManager[None] = (
        _plugin_owners_lock() if mode == "plugin" else contextlib.nullcontext()
    )
    removed_count = 0

    with uninst_lock_ctx:
        remaining_owners: list[str] = []
        if mode == "plugin":
            plugin_name = str(manifest.get("plugin_name", PLUGIN_NAME))
            if plugin_name != PLUGIN_NAME:
                raise InstallError(
                    f"Refusing unexpected plugin_name '{plugin_name}' in '{manifest_path}'"
                )
            owners = _read_plugin_owners_strict(require_exists=True)
            norm_target = str(target_dir)
            if norm_target not in owners:
                raise InstallError(
                    f"Target repository '{norm_target}' is not recorded as an owner in "
                    f"'{_plugin_owners_registry_path()}'; refusing global plugin uninstall."
                )
            remaining_owners = [o for o in owners if o != norm_target]
            if not remaining_owners:
                plugin_target = default_plugins_dir() / plugin_name
                if plugin_target.exists() or is_reparse_or_symlink(plugin_target):
                    agy_tool = resolve_agy()
                    config_json_path = default_config_json_path()

                    def _do_plugin_uninstall() -> None:
                        proc = subprocess.run(
                            [*agy_tool.cmd_prefix, "plugin", "uninstall", plugin_name],
                            capture_output=True,
                            text=True,
                            encoding="utf-8",
                            errors="replace",
                            timeout=30,
                            check=False,
                        )
                        if proc.returncode != 0:
                            raise InstallError(
                                f"agy plugin uninstall failed (exit {proc.returncode}): "
                                f"{(proc.stdout + proc.stderr).strip()}"
                            )

                    protect_config_json(config_json_path, _do_plugin_uninstall)
                    if plugin_target.exists() or is_reparse_or_symlink(plugin_target):
                        raise InstallError(
                            f"agy plugin uninstall exited 0, but global plugin directory "
                            f"'{plugin_target}' still exists on disk; preserving ownership records."
                        )
            else:
                print(
                    f"Keeping shared global plugin '{plugin_name}' "
                    f"(still referenced by {len(remaining_owners)} repository/repositories)."
                )

        for raw_candidate in raw_candidates:
            if raw_candidate.is_symlink() or raw_candidate.is_file():
                parent_dir = raw_candidate.parent
                raw_candidate.unlink()
                removed_count += 1
                if agents_root.exists() and not is_reparse_or_symlink(agents_root):
                    _prune_empty_parents(parent_dir, agents_root)

        if manifest_path.exists() or manifest_path.is_symlink():
            manifest_path.unlink()

        if remove_all:
            assert team_toml_for_all is not None and runs_root_for_all is not None
            if team_toml_for_all.is_symlink() or team_toml_for_all.is_file():
                team_toml_for_all.unlink()
            if is_reparse_or_symlink(runs_root_for_all):
                raise InstallError(
                    f"Refusing to remove symlink or junction at '{runs_root_for_all}'"
                )
            if runs_root_for_all.is_dir():
                shutil.rmtree(runs_root_for_all)

        if mode == "plugin":
            _write_plugin_owners_atomic(remaining_owners)

    if (
        agents_root.is_dir()
        and not is_reparse_or_symlink(agents_root)
        and not any(agents_root.iterdir())
    ):
        agents_root.rmdir()

    print(f"Uninstalled multiagent-kit from '{target_dir}' ({removed_count} files removed).")
    return 0
