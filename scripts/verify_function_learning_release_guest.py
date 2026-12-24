"""Pinned installation checks and same-installation interactive acceptance handoff."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import traceback
import stat
from zipfile import ZipFile


PRODUCT = "AgentGUIRuntimeExecutionPreview"
BASELINES = {"0.1.12": "0.1.11", "0.1.13": "0.1.12", "0.1.14": "0.1.13"}
DEPENDENCY_CHANGE = "manual_install_required_dependencies_changed"
PARTIAL_COPY_ERROR = "Only part of a ReadProcessMemory or WriteProcessMemory request was completed"


def digest(path):
    return sha256(Path(path).read_bytes()).hexdigest()


def verify_release_identity(target, expected_version):
    if (not isinstance(expected_version, str)
            or re.fullmatch(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)", expected_version) is None
            or target.get("version") != expected_version or target.get("component") != "execution"):
        raise ValueError("formal_release_identity_invalid")


def run(*arguments, env=None):
    result = subprocess.run([str(value) for value in arguments], capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=600 if "--check-uninstall" in arguments else 180, env=env,
        creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:
        raise RuntimeError("Validation child failed: "+str(arguments[0])+"\n"+result.stderr[-4000:]+result.stdout[-1000:])
    return result.stdout


def _plain_directory(path):
    path = Path(path)
    for part in (path, *path.parents):
        if part.exists() or part.is_symlink():
            fact = part.lstat()
            if (stat.S_ISLNK(fact.st_mode)
                    or getattr(fact, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                raise ValueError("test_temporary_directory_is_linked")
    return path.resolve(strict=True)


def create_test_workspace(drive_root=None):
    """Reserve a short guest-only TEMP without changing the machine environment."""
    if drive_root is None:
        if os.name != "nt":
            raise ValueError("windows_guest_test_workspace_required")
        drive_root = Path(os.environ["SystemDrive"] + "\\")
    base = _plain_directory(drive_root)
    temporary = _plain_directory(tempfile.mkdtemp(prefix="f", dir=base))
    if temporary.parent != base:
        raise ValueError("test_temporary_directory_owner_changed")
    work = temporary / "w"
    work.mkdir()
    return work.resolve(strict=True)


def test_environment(work):
    work = _plain_directory(work)
    return dict(os.environ, TEMP=str(work.parent), TMP=str(work.parent))


def verify_release_installation(root, target):
    root = _plain_directory(root)
    record = json.loads((root / ".component-install.json").read_text(encoding="utf-8-sig"))
    if (record.get("product_id") != PRODUCT or record.get("component") != "execution"
            or record.get("version") != target["version"] or record.get("state", "installed") != "installed"
            or Path(record.get("root", "")).resolve() != root):
        raise ValueError("release_installation_identity_changed")
    for row in target["files"]:
        if digest(root / row["path"]) != row["sha256"]:
            raise ValueError("installed_file_differs_from_release")
    return {"root": str(root), "version": record["version"], "file_count": len(target["files"])}


def _user_markers(root):
    expected = {"user-private.txt": b"keep existing user data",
        ".venv-agent/preserve.txt": b"keep existing environment",
        "mcp-config.local.json": b'{"mcpServers":{}}\n',
        "data/memory-library/function-memory/automation-settings.json":
            b'{"schema_version":"function_memory_automation.v1","learning_enabled":true}\n',
        "data/memory-library/user-function.json": b'{"user_owned":"preserve original function library"}\n'}
    for name, raw in expected.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as output:
            output.write(raw)
    return expected


def _assert_user_markers(root, expected):
    if any(not (root / name).is_file() or (root / name).read_bytes() != raw for name, raw in expected.items()):
        raise ValueError("upgrade_changed_external_user_files")
    return {name: sha256(raw).hexdigest() for name, raw in expected.items()}


def _entrypoint_health(root, work, environment):
    health_report = work / (root.parent.name + "-entrypoint-check.json")
    run(sys.executable, "-I", "-B", "-X", "utf8", root / "scripts/check_execution_component.py",
        "--root", root, "--report", health_report, env=environment)
    return json.loads(health_report.read_text(encoding="utf-8"))["passed"] is True


def _learning_launcher_check(root, environment):
    """Use only the test data directory and the existing validation interpreter."""
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    paths = json.loads(run(shell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
        root / "scripts/start_function_learning.ps1", "-DataRoot", root / "data", "-Check",
        env=dict(environment, AGENT_GUI_PYTHON=sys.executable)))
    if (paths.get("input_authorized") is not False or paths.get("dependencies_available") is not True
            or paths.get("service_started") is not False or paths.get("host_started") is not False
            or Path(paths.get("runtime_root", "")).resolve() != root.resolve()
            or Path(paths.get("memory_library", "")).resolve() != (root / "data/memory-library").resolve()):
        raise ValueError("installed_learning_permission_contract_invalid")
    return paths


def _legacy_module(previous):
    # This process has not imported Runtime. Do not substitute the new checkout
    # or an already imported version for the public installation's own updater.
    sys.path.insert(0, str(previous))
    import app.runtime_update as legacy
    source = previous / "app/runtime_update.py"
    if Path(legacy.__file__).resolve() != source.resolve():
        raise ValueError("public_baseline_updater_source_changed")
    return legacy


def _legacy_updater(previous, transport):
    legacy = _legacy_module(previous)
    return legacy.RuntimeUpdater(previous, transport=transport), digest(previous / "app/runtime_update.py")


def _observe_legacy_uninstall(setup, parent, environment, original_uninstaller_sha):
    """Observe one immutable old wrapper and its own children; never retry/kill."""
    import psutil
    temporary = _plain_directory(environment["TEMP"])
    if environment.get("TMP") != str(temporary) or parent.parent != temporary or list(temporary.glob("component-*")):
        raise ValueError("legacy_uninstall_temporary_scope_not_fresh")
    identity = temporary.stat()
    output, errors = temporary / "legacy-uninstall.stdout.txt", temporary / "legacy-uninstall.stderr.txt"
    observed, conflicts = {}, set()
    wrapper = None
    with output.open("xb") as stdout, errors.open("xb") as stderr:
        wrapper = subprocess.Popen([str(setup), "--check-uninstall", str(parent)],
            stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr, env=environment,
            creationflags=subprocess.CREATE_NO_WINDOW)
        wrapper_identity = psutil.Process(wrapper.pid).create_time()
        known = {wrapper.pid}
        deadline, terminal_samples = time.monotonic() + 180, 0
        while time.monotonic() < deadline:
            facts = {}
            for process in psutil.process_iter(("pid", "ppid", "create_time", "exe"), ad_value=None):
                facts[process.pid] = process.info
            for pid, fact in facts.items():
                if fact.get("exe") and Path(fact["exe"]).is_relative_to(temporary):
                    known.add(pid)
            # Include descendants after their parent exits, using identities
            # observed while that parent belonged to this exact wrapper.
            changed = True
            while changed:
                changed = False
                for pid, fact in facts.items():
                    if pid == wrapper.pid or fact.get("ppid") not in known or pid in known:
                        continue
                    known.add(pid)
                    changed = True
            for pid in known - {wrapper.pid}:
                fact = facts.get(pid)
                if fact is None:
                    continue
                executable, created = fact.get("exe"), fact.get("create_time")
                if not executable or not created:
                    conflicts.add("child_identity_unavailable:" + str(pid))
                    continue
                path = Path(executable).resolve()
                role = None
                if path.parent == temporary and re.fullmatch(r"component-uninstaller-[0-9a-f]{32}\.exe", path.name):
                    role = "worker"
                elif path == (Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe").resolve():
                    role = "cleanup_helper"
                elif (path == (Path(os.environ["SystemRoot"]) / "System32/conhost.exe").resolve()
                        and fact.get("ppid") in known):
                    role = "console_host"
                else:
                    conflicts.add("unexpected_child_image:" + str(path))
                current = {"pid": pid, "ppid": fact.get("ppid"), "create_time": created, "exe": str(path), "role": role}
                prior = observed.setdefault(pid, current)
                if any(prior[key] != current[key] for key in ("create_time", "exe", "role")):
                    conflicts.add("child_identity_changed:" + str(pid))
                if role == "worker" and "sha256" not in prior:
                    try:
                        prior["sha256"] = digest(path)
                    except FileNotFoundError:
                        pass
                    if prior.get("sha256") not in (None, original_uninstaller_sha):
                        conflicts.add("worker_bytes_changed:" + str(pid))
            running = [pid for pid in known if pid in facts and
                (pid == wrapper.pid and facts[pid].get("create_time") == wrapper_identity
                 or pid in observed and facts[pid].get("create_time") == observed[pid]["create_time"])]
            remaining = list(temporary.glob("component-*"))
            if wrapper.poll() is not None and not running and not remaining:
                terminal_samples += 1
                if terminal_samples >= 3:
                    break
            else:
                terminal_samples = 0
            # A failed cleanup has durable evidence. Retain it and finish the
            # bounded observation once all observed processes have exited.
            if wrapper.poll() is not None and not running and remaining and time.monotonic() > deadline - 165:
                break
            time.sleep(.05)
    after = temporary.stat()
    if (identity.st_dev, identity.st_ino) != (after.st_dev, after.st_ino) or _plain_directory(temporary) != temporary:
        conflicts.add("temporary_root_identity_changed")
    logs = []
    for path in sorted(temporary.glob("component-*.cleanup-error.txt")):
        logs.append({"path": str(path), "sha256": digest(path), "tail": path.read_text(encoding="utf-8-sig", errors="replace")[-4000:]})
    return {"wrapper_exit_code": wrapper.poll(), "wrapper_pid": wrapper.pid, "wrapper_create_time": wrapper_identity,
        "stdout": output.read_text(encoding="utf-8", errors="replace")[-32000:],
        "stderr": errors.read_text(encoding="utf-8", errors="replace")[-8000:],
        "stdout_bytes": output.stat().st_size, "stderr_bytes": errors.stat().st_size,
        "observed_children": list(observed.values()), "remaining_process_ids": running,
        "remaining_temporary_entries": [str(path) for path in remaining], "cleanup_error_logs": logs,
        "terminal_zero_samples": terminal_samples, "conflicts": sorted(conflicts), "temporary_root": str(temporary),
        "isolation_verified": not conflicts}


def verify_legacy_uninstall(previous, baseline, expected, observation):
    """Accept only the designed retained-content state, with independent cleanup."""
    observation["accepted_as_completed"] = False
    temporary = _plain_directory(previous.parent.parent)
    scope_matches = (observation.get("isolation_verified") is True
        and Path(observation.get("temporary_root", "")).resolve() == temporary)
    live_temporary_entries = [str(path) for path in temporary.glob("component-*")]
    original = {row["path"]: row["sha256"] for row in baseline["files"]}
    if "Uninstall.exe" not in original:
        raise ValueError("legacy_uninstall_original_uninstaller_missing")
    remaining_owned = [name for name in original if name != "Uninstall.exe" and (previous / name).exists()]
    marker_path = previous / ".component-install.json"
    marker = json.loads(marker_path.read_text(encoding="utf-8-sig")) if marker_path.is_file() else None
    retained = (isinstance(marker, dict) and marker.get("state") == "retained"
        and {key: value for key, value in marker.items() if key != "state"} ==
            {key: value for key, value in baseline.items() if key != "state"}
        and (previous / "Uninstall.exe").is_file() and digest(previous / "Uninstall.exe") == original["Uninstall.exe"])
    allowed = set(expected) | {"Uninstall.exe", ".component-install.json"}
    extra = []
    for path in previous.rglob("*"):
        fact = path.lstat()
        if stat.S_ISLNK(fact.st_mode) or getattr(fact, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            extra.append(str(path))
        elif path.is_file() and path.relative_to(previous).as_posix() not in allowed:
            extra.append(str(path))
    workers = [row for row in observation.get("observed_children", []) if row.get("role") == "worker"]
    cleanup = (scope_matches and observation.get("terminal_zero_samples", 0) >= 3 and not live_temporary_entries
        and all(row.get("sha256") in (None, original["Uninstall.exe"]) for row in workers)
        and not any(observation.get(key) for key in
            ("remaining_process_ids", "remaining_temporary_entries", "cleanup_error_logs", "conflicts")))
    partial_copy = (observation.get("wrapper_exit_code") == 1
        and observation.get("stdout_bytes", len(observation.get("stdout", "").encode())) == 0
        and observation.get("stderr", "").strip() == PARTIAL_COPY_ERROR)
    wrapper_ok = observation.get("wrapper_exit_code") == 0 and not observation.get("stderr", "").strip()
    observation.update(remaining_owned_paths=remaining_owned, retained_marker_verified=bool(retained),
        unexpected_retained_paths=extra, final_temporary_entries=live_temporary_entries,
        observed_uninstall_complete=False,
        recognized_old_wrapper_partial_copy=partial_copy)
    observation["user_file_sha256"] = _assert_user_markers(previous, expected)
    observation["observed_uninstall_complete"] = bool(not remaining_owned and retained and not extra and cleanup)
    if not (wrapper_ok or partial_copy) or not observation["observed_uninstall_complete"]:
        raise ValueError("legacy_uninstall_independent_verification_failed")
    observation["accepted_as_completed"] = True
    observation["completion_basis"] = "independent_retained_content_and_process_proof" if partial_copy else "wrapper_and_independent_proof"


def check_public_baseline_upgrade(work, assets, target, result):
    """Exercise unmodified 0.1.11 only within its measured short-path support."""
    temporary = work / "l"
    environment = dict(test_environment(work), TEMP=str(temporary), TMP=str(temporary))
    parent = temporary / "u"
    previous = parent / PRODUCT
    state = parent / ("." + PRODUCT + ".runtime-updates")
    longest = max(len(str(state / "staged" / ("f" * 64) / "files" / row["path"])) for row in target["files"])
    result.update(passed=False, phase="baseline_install", root=str(previous),
        path_scope="short canonical guest-only TEMP; the observed 0.1.11 deep-TEMP WinError206 is not repaired",
        maximum_staged_payload_path_chars=longest, process_temporary_directory=environment["TEMP"])
    if longest >= 260:
        raise ValueError("public_baseline_supported_short_path_exceeded")
    temporary.mkdir()
    old_setup = assets / "Baseline-0.1.11-Setup.exe"
    run(old_setup, "--check-install", parent, env=environment)
    baseline = json.loads((previous / ".component-install.json").read_text(encoding="utf-8-sig"))
    if baseline.get("version") != "0.1.11" or baseline.get("product_id") != PRODUCT:
        raise ValueError("public_baseline_identity_invalid")
    original_files = {row["path"]: digest(previous / row["path"]) for row in baseline["files"]}
    expected = _user_markers(previous)

    class PinnedTransport:
        def fetch(self, url, max_bytes):
            choices = {target["payload"]["url"]: assets / "AgentGUIRuntimeExecution-update.zip",
                target["installer"]["url"]: assets / "AgentGUIRuntimeExecution-Setup.exe"}
            if url not in choices:
                raise ValueError("unexpected_validation_download")
            raw = choices[url].read_bytes()
            if len(raw) > max_bytes:
                raise ValueError("validation_download_size_limit")
            return raw

    updater, source_sha = _legacy_updater(previous, PinnedTransport())
    result.update(phase="stage", updater_source="unmodified published 0.1.11 installation", updater_source_sha256=source_sha)
    staged = updater.stage(target)
    if any(digest(previous / name) != value for name, value in original_files.items()):
        raise ValueError("public_baseline_stage_changed_installed_files")
    _assert_user_markers(previous, expected)
    result.update(staged=staged, phase="apply")
    applied = updater.apply(staged["target_digest"],
        health_check=lambda root: _entrypoint_health(root, work, environment))
    if applied["status"] != "applied" or applied["version"] != target["version"]:
        raise ValueError("public_baseline_upgrade_failed")
    verify_release_installation(previous, target)
    _assert_user_markers(previous, expected)
    result.update(applied=applied, phase="rollback")
    rolled = updater.rollback(applied["rollback_target"]["target_digest"])
    if (rolled["status"] != "rolled_back" or updater._record() != baseline
            or any(digest(previous / name) != value for name, value in original_files.items())):
        raise ValueError("release_rollback_failed")
    _assert_user_markers(previous, expected)
    result.update(rolled_back=rolled, old_payload_restored=True, phase="uninstall")
    observation = result["uninstall_observation"] = _observe_legacy_uninstall(old_setup, parent, environment, original_files["Uninstall.exe"])
    result["old_wrapper_exit_succeeded"] = observation["wrapper_exit_code"] == 0
    verify_legacy_uninstall(previous, baseline, expected, observation)
    preserved = _assert_user_markers(previous, expected)
    result.update(passed=True, phase="completed", user_data_preserved=True, environment_preserved=True,
        function_library_preserved=True, user_file_sha256=preserved, old_uninstaller_completed=True)


def _pinned_updater(previous, assets, target, *, allow_packages=False):
    """Use the published updater with offline discovery and only the pinned assets."""
    legacy = _legacy_module(previous)
    target = legacy.validate_target(target)
    raw = (assets / "runtime-update.json").read_bytes()
    url = target["installer"]["url"].rsplit("/", 1)[0] + "/runtime-update.json"
    listing = json.dumps([{"draft": False, "prerelease": False, "tag_name": "instant-v" + target["version"],
        "assets": [{"name": "runtime-update.json", "browser_download_url": url,
                    "size": len(raw), "digest": "sha256:" + sha256(raw).hexdigest()}]}]).encode()
    requests = []

    packages = {target["payload"]["url"]: assets / "AgentGUIRuntimeExecution-update.zip",
                target["installer"]["url"]: assets / "AgentGUIRuntimeExecution-Setup.exe"}

    class PinnedTransport:
        def fetch(self, address, max_bytes):
            requests.append(address)
            data = {legacy.RELEASES_URL: listing, url: raw}.get(address)
            if allow_packages and address in packages:
                data = packages[address].read_bytes()
            if data is None or len(data) > max_bytes:
                raise ValueError("unexpected_validation_download")
            return data

    updater = legacy.RuntimeUpdater(previous, transport=PinnedTransport())
    return legacy, updater, target, requests, url


def check_dependency_boundary(previous, assets, target, baseline, expected, result):
    """Exercise discovery and refusal on the installed updater, without network or package downloads."""
    legacy, updater, target, requests, url = _pinned_updater(previous, assets, target)
    marker = previous / ".component-install.json"
    original = digest(marker)
    old_files = [row for row in baseline["files"] if row["path"] != "Uninstall.exe"]
    if legacy.dependency_fingerprint(old_files) == legacy.dependency_fingerprint(target["files"]):
        raise ValueError("expected_release_dependency_change_missing")
    discovered = updater.check()
    if discovered != target:
        raise ValueError("public_baseline_discovery_mismatch")
    try:
        updater.stage(discovered)
    except legacy.RuntimeUpdateError as error:
        if str(error) != DEPENDENCY_CHANGE:
            raise
    else:
        raise ValueError("dependency_change_unexpectedly_staged")
    if (requests != [legacy.RELEASES_URL, url] or digest(marker) != original or updater._record() != baseline
            or any(item.name not in {"highwater.json", "operation.lock"} for item in updater.state.iterdir())
            or updater._pending_path().exists()):
        raise ValueError("dependency_rejection_changed_installation_or_staged_payload")
    updater._owned_unchanged(baseline)
    _assert_user_markers(previous, expected)
    result.update(passed=True, discovered_version=discovered["version"], stage_refusal=DEPENDENCY_CHANGE,
        package_downloaded=False, installed_files_unchanged=True, transport="offline pinned release metadata",
        updater_source_sha256=digest(previous / "app/runtime_update.py"))


def check_compatible_upgrade(previous, assets, target, baseline, expected, result, work, environment):
    """Exercise the published updater before testing the EXE on the restored installation."""
    legacy, updater, target, requests, url = _pinned_updater(previous, assets, target, allow_packages=True)
    original = digest(previous / ".component-install.json")
    source = digest(previous / "app/runtime_update.py")
    discovered = updater.check()
    if discovered != target or requests != [legacy.RELEASES_URL, url]:
        raise ValueError("public_baseline_discovery_mismatch")
    staged = updater.stage(discovered)
    confirmation = legacy.target_digest(target)
    if (staged.get("status") != "staged" or staged.get("target_digest") != confirmation
            or requests[2:] != [target["payload"]["url"], target["installer"]["url"]]
            or digest(previous / ".component-install.json") != original or updater._record() != baseline):
        raise ValueError("compatible_stage_unverified")
    updater._owned_unchanged(baseline)
    _assert_user_markers(previous, expected)
    result.update(discovered_version=discovered["version"], staged=staged, updater_source_sha256=source,
                  transport="offline pinned release assets")
    applied = updater.apply(confirmation, health_check=lambda root: _entrypoint_health(root, work, environment))
    rollback = applied.get("rollback_target") or {}
    if (applied.get("status") != "applied" or applied.get("version") != target["version"]
            or applied.get("target_digest") != confirmation or rollback.get("version") != baseline["version"]
            or digest(previous / "Uninstall.exe") != target["installer"]["sha256"]):
        raise ValueError("compatible_upgrade_unverified")
    verify_release_installation(previous, target)
    _assert_user_markers(previous, expected)
    result.update(applied=applied, launcher_check=_learning_launcher_check(previous, environment))
    rolled = updater.rollback(rollback["target_digest"])
    originals = {item["path"] for item in baseline["files"]}
    if (rolled.get("status") != "rolled_back" or rolled.get("version") != baseline["version"]
            or rolled.get("target_digest") != rollback["target_digest"] or updater._record() != baseline
            or digest(previous / ".component-install.json") != original or updater._pending_path().exists()
            or any((previous / row["path"]).exists() for row in target["files"] if row["path"] not in originals)):
        raise ValueError("compatible_rollback_unverified")
    updater._owned_unchanged(baseline)
    _assert_user_markers(previous, expected)
    result.update(passed=True, rolled_back=rolled, old_payload_restored=True, user_data_preserved=True)


def check_exe_recovery_upgrade(work, assets, target, result):
    """The formal installer upgrades a genuine old installation in the same root."""
    original_temp = _plain_directory(tempfile.gettempdir())
    original_work = _plain_directory(tempfile.mkdtemp(prefix="afr-", dir=original_temp))
    parent = original_work / "upgrade"
    environment = dict(os.environ, TEMP=str(original_temp), TMP=str(original_temp))
    previous = parent / PRODUCT
    setup = assets / "AgentGUIRuntimeExecution-Setup.exe"
    state = parent / ("." + PRODUCT + ".runtime-updates")
    legacy_length = max(len(str(state / "staged" / ("f" * 64) / "files" / row["path"])) for row in target["files"])
    baseline_version = BASELINES[target["version"]]
    result.update(passed=False, phase="baseline_install", root=str(previous), baseline_version=baseline_version,
        route=f"formal {target['version']} EXE in-place upgrade of {baseline_version} in check mode",
        original_temporary_directory=str(original_temp), maximum_legacy_staged_payload_path_chars=legacy_length)
    if baseline_version == "0.1.11" and legacy_length <= 259:
        raise ValueError("recovery_case_does_not_cover_legacy_deep_path_limit")
    baseline_setup = assets / f"Baseline-{baseline_version}-Setup.exe"
    run(baseline_setup, "--check-install", parent, env=environment)
    old = json.loads((previous / ".component-install.json").read_text(encoding="utf-8-sig"))
    if old.get("version") != baseline_version or old.get("product_id") != PRODUCT:
        raise ValueError("recovery_baseline_identity_invalid")
    expected = _user_markers(previous)
    if baseline_version in {"0.1.12", "0.1.13"}:
        if old.get("mode") != "check" or digest(previous / "Uninstall.exe") != digest(baseline_setup):
            raise ValueError("recovery_baseline_check_mode_unverified")
    if baseline_version == "0.1.12":
        result.update(phase="dependency_change", source_update={"passed": False})
        check_dependency_boundary(previous, assets, target, old, expected, result["source_update"])
    elif baseline_version == "0.1.13":
        result.update(phase="compatible_upgrade", source_update={"passed": False})
        check_compatible_upgrade(previous, assets, target, old, expected, result["source_update"], work, environment)
    result.update(phase="exe_upgrade")
    contract = json.loads(run(setup, "--check-install", parent, env=environment))
    if (contract.get("ok") is not True or Path(contract.get("root", "")).resolve() != previous.resolve()
            or not contract.get("learning_arguments") or "setup_function_learning.ps1" not in contract["learning_arguments"]):
        raise ValueError("recovery_upgrade_root_or_learning_entry_changed")
    result.update(contract=contract, installation=verify_release_installation(previous, target), phase="health_check")
    if baseline_version in {"0.1.12", "0.1.13"} and (contract.get("integration_written") is not False
            or digest(previous / "Uninstall.exe") != target["installer"]["sha256"]):
        raise ValueError("recovery_installer_identity_or_integration_changed")
    _assert_user_markers(previous, expected)
    if baseline_version in {"0.1.12", "0.1.13"}:
        result["launcher_check"] = _learning_launcher_check(previous, environment)
    if not _entrypoint_health(previous, work, environment):
        raise ValueError("recovery_upgrade_health_failed")
    _assert_user_markers(previous, expected)
    result.update(phase="uninstall")
    uninstall = run(setup, "--check-uninstall", parent, env=environment)
    if baseline_version in {"0.1.12", "0.1.13"}:
        cleanup = json.loads(uninstall)
        retained = json.loads((previous / ".component-install.json").read_text(encoding="utf-8-sig"))
        if (cleanup.get("ok") is not True or cleanup.get("worker_cleanup_complete") is not True
                or cleanup.get("integration_written") is not False or retained.get("state") != "retained"
                or retained.get("version") != target["version"]
                or any((previous / row["path"]).exists() for row in target["files"])):
            raise ValueError("recovery_uninstall_incomplete")
    preserved = _assert_user_markers(previous, expected)
    result.update(passed=True, phase="completed", user_data_preserved=True, environment_preserved=True,
        function_library_preserved=True, configuration_preserved=True, user_file_sha256=preserved, uninstaller_completed=True)


def check_new_updater_deep_path(work, installed, assets, target, result):
    """Run the new installed updater in a separate process at the original TEMP depth."""
    probe = assets / "probe_function_learning_updater_deep_path.py"
    deep_parent = _plain_directory(tempfile.mkdtemp(prefix="afr-deep-"))
    deep_work = deep_parent / "probe"
    output = work / "updater-deep-path-result.json"
    result.update(passed=False, phase="probe", work=str(deep_work), report=str(output))
    try:
        run(sys.executable, "-I", "-B", "-X", "utf8", probe, "--installed-root", installed,
            "--assets", assets, "--work", deep_work, "--report", output)
    finally:
        if output.is_file():
            result.update(json.loads(output.read_text(encoding="utf-8-sig")))
    source = result.get("updater_source") or {}
    staged, applied, rolled = (result.get(name) or {} for name in ("staged", "applied", "rolled_back"))
    expected_source = next(row["sha256"] for row in target["files"] if row["path"] == "app/runtime_update.py")
    if (result.get("schema") != "runtime_updater_deep_path_probe.v1" or result.get("passed") is not True
            or Path(source.get("path", "")).resolve() != (installed / "app/runtime_update.py").resolve()
            or source.get("sha256") != expected_source or source.get("version") != target["version"]
            or type(result.get("max_path_chars")) is not int or result["max_path_chars"] <= 260
            or any(result.get(name) is not True for name in
                ("stage_left_owned_files_unchanged", "independent_health_check_passed", "owned_file_updated",
                 "user_data_preserved_after_apply", "user_data_preserved", "environment_preserved", "owned_files_restored"))
            or result.get("recovery_required") is not False or result.get("input_executed") is not False
            or staged.get("status") != "staged" or applied.get("status") != "applied"
            or rolled.get("status") != "rolled_back" or not staged.get("target_digest")
            or applied.get("target_digest") != staged["target_digest"]
            or not (applied.get("rollback_target") or {}).get("target_digest")
            or rolled.get("target_digest") != applied["rollback_target"]["target_digest"]):
        result["passed"] = False
        raise ValueError("new_updater_deep_path_probe_unverified")
    result["phase"] = "completed"


def stage_interactive_payload(archive_path, directory):
    """Expand one pinned test payload into a fresh owned directory, never the installation."""
    directory = Path(directory).resolve()
    if directory.exists():
        raise ValueError("interactive_payload_destination_must_be_fresh")
    with ZipFile(archive_path) as archive:
        names, total = set(), 0
        for entry in archive.infolist():
            # ZipInfo normalizes Windows separators and truncates embedded NULs.
            # Validate the archive spelling before using its normalized name.
            name = entry.orig_filename
            parts = name.split("/")
            if (name != entry.filename or not name or "\\" in name or name.startswith("/") or ":" in name
                    or any(part in {".", ".."} or part.endswith((".", " ")) for part in parts if part)
                    or any(ord(character) < 32 or character in '<>"|?*' for character in name)
                    or len(name) > 200 or stat.S_ISLNK(entry.external_attr >> 16)):
                raise ValueError("interactive_payload_path_invalid")
            if entry.is_dir():
                continue
            if name.casefold() in names or Path(name).suffix.casefold() not in {".py", ".json", ".txt", ".md", ".png", ".html", ".css", ".js"}:
                raise ValueError("interactive_payload_entry_invalid")
            names.add(name.casefold())
            total += entry.file_size
            if len(names) > 1000 or entry.file_size > 50 * 1024 * 1024 or total > 100 * 1024 * 1024:
                raise ValueError("interactive_payload_size_invalid")
        if "run_cases.py" not in names:
            raise ValueError("interactive_payload_entrypoint_missing")
        directory.mkdir(parents=True)
        for entry in archive.infolist():
            destination = directory / entry.filename
            if entry.is_dir():
                destination.mkdir(parents=True, exist_ok=True)
                continue
            destination.parent.mkdir(parents=True, exist_ok=True)
            with destination.open("xb") as output:
                output.write(archive.read(entry))
    return {"payload_root": str(directory), "work": str(directory.parent / "work"),
            "entrypoint": str(directory / "run_cases.py"), "sha256": digest(archive_path), "file_count": len(names)}


def _check_compatible_evidence(recovery, target):
    source = recovery.get("source_update", {})
    staged, applied, rolled = (source.get(name, {}) for name in ("staged", "applied", "rolled_back"))
    rollback = applied.get("rollback_target", {})
    version = target["version"]
    baseline = BASELINES[version]
    if (recovery.get("baseline_version") != baseline or recovery.get("configuration_preserved") is not True
            or recovery.get("uninstaller_completed") is not True or source.get("passed") is not True
            or source.get("discovered_version") != version or source.get("old_payload_restored") is not True
            or source.get("user_data_preserved") is not True
            or any(check.get("launcher_check", {}).get("input_authorized") is not False
                   for check in (source, recovery))
            or staged.get("status") != "staged" or staged.get("version") != version
            or staged.get("installer_sha256") != target["installer"]["sha256"]
            or staged.get("payload_sha256") != target["payload"]["sha256"]
            or not staged.get("target_digest") or staged.get("target_digest") != applied.get("target_digest")
            or applied.get("status") != "applied" or applied.get("version") != version
            or not rollback.get("target_digest") or rolled.get("target_digest") != rollback.get("target_digest")
            or rolled.get("status") != "rolled_back" or rolled.get("version") != baseline
            or rollback.get("version") != baseline):
        raise ValueError("interactive_compatible_upgrade_unverified")


def _uninstall_fresh(setup, installed, environment, target):
    output = run(setup, "--check-uninstall", installed.parent, env=environment)
    if target.get("version") == "0.1.14":
        cleanup = json.loads(output)
        if (cleanup.get("ok") is not True or cleanup.get("worker_cleanup_complete") is not True
                or cleanup.get("integration_written") is not False
                or Path(cleanup.get("root", "")).resolve() != installed.resolve()
                or any((installed / row["path"]).exists() for row in target["files"])):
            raise ValueError("fresh_uninstall_incomplete")


def finish_interactive_acceptance(report, target, setup):
    """Use the same retained installation; uncertainty preserves its diagnostic state."""
    version = target.get("version", "0.1.12")
    if report.get("expected_version", version) != version:
        raise ValueError("interactive_release_version_changed")
    baseline_key = "public_" + BASELINES[version].replace(".", "_")
    recovery = report["checks"].get(baseline_key + "_exe_recovery", {})
    if any(report["checks"].get(name, {}).get("passed") is not True for name in
            ("fresh_install", "new_updater_deep_path", baseline_key + "_exe_recovery")):
        raise ValueError("interactive_prerequisite_upgrade_checks_unverified")
    if version == "0.1.14":
        _check_compatible_evidence(recovery, target)
        upgrade = recovery
    elif version == "0.1.13":
        source = recovery.get("source_update", {})
        if (source.get("passed") is not True or source.get("stage_refusal") != DEPENDENCY_CHANGE
                or source.get("discovered_version") != version or source.get("package_downloaded") is not False
                or source.get("installed_files_unchanged") is not True):
            raise ValueError("interactive_dependency_boundary_unverified")
        upgrade = recovery
    else:
        upgrade = report["checks"].get("public_0_1_11_upgrade", {})
        if upgrade.get("passed") is not True and upgrade.get("failure_isolated") is not True:
            raise ValueError("interactive_legacy_failure_not_isolated")
    work = Path(report["owned_temporary_root"]).resolve(strict=True)
    installed = Path(report["retained_installation"]["root"]).resolve(strict=True)
    if installed != work / "fresh" / "AgentGUIRuntimeExecutionPreview":
        raise ValueError("interactive_installed_root_changed")
    directory = Path(report["checks"]["interactive_payload"]["work"]).resolve(strict=True)
    if directory != work / "interactive" / "work":
        raise ValueError("interactive_result_root_changed")
    gui = json.loads((directory / "summary.json").read_text(encoding="utf-8"))
    report["checks"]["interactive_appweb"] = gui
    report["input_executed"] = gui.get("input_executed")
    cleanup = gui.get("cleanup") or {}
    if (gui.get("passed") is not True or gui.get("input_executed") is not True
            or Path(gui.get("installed_root", "")).resolve() != installed
            or any(cleanup.get(field) is not True for field in
                ("runtime_host_stopped", "runtime_cleanup_verified", "service_exited", "service_graceful"))
            or cleanup.get("mcp_delete_http_status") != 200):
        raise ValueError("interactive_acceptance_or_cleanup_unverified")
    for row in target["files"]:
        if digest(installed / row["path"]) != row["sha256"]:
            raise ValueError("interactive_changed_installed_release_file")
    report["checks"]["installed_files_after_gui"] = {"file_count": len(target["files"]), "unchanged": True}
    if version == "0.1.14":
        verify_release_installation(installed, target)
        if digest(installed / "Uninstall.exe") != target["installer"]["sha256"]:
            raise ValueError("interactive_installer_identity_changed")
    _uninstall_fresh(setup, installed, test_environment(work), target)
    report["retained_installation"].update(uninstalled=True)
    upgrade["fresh_uninstaller_completed"] = True
    report["checks"]["fresh_uninstall"] = {"passed": True, "version": version, "root": str(installed)}
    report["new_release_passed"] = True
    report["passed"] = upgrade.get("passed") is True
    report["scope"] = "installed_gui_and_upgrade"


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--assets",type=Path,required=True)
    parser.add_argument("--report",type=Path,required=True)
    parser.add_argument("--expected-version",choices=BASELINES,default="0.1.14")
    parser.add_argument("--keep-installed",action="store_true")
    parser.add_argument("--interactive-payload",type=Path)
    parser.add_argument("--finish-interactive",action="store_true")
    args=parser.parse_args(argv)
    report={"schema":"function_learning_installed_acceptance.v1","passed":False,"input_executed":False,
            "scope":"installation_and_upgrade_only","normal_windows_integration_written":False,"checks":{}}
    try:
        machine=json.loads(run("powershell.exe","-NoProfile","-NonInteractive","-Command",
            "Get-CimInstance Win32_ComputerSystem | Select-Object Model,Manufacturer | ConvertTo-Json -Compress"))
        if machine!={"Model":"Virtual Machine","Manufacturer":"Microsoft Corporation"}:
            raise ValueError("dedicated_hyperv_guest_required")
        assets=args.assets.resolve(strict=True)
        approved=json.loads((assets/"approved-files.json").read_text(encoding="utf-8-sig"))
        for name,expected in approved.items():
            if Path(name).name!=name or digest(assets/name)!=expected:
                raise ValueError("approved_release_bytes_changed")
        setup=assets/"AgentGUIRuntimeExecution-Setup.exe"
        target=json.loads((assets/"runtime-update.json").read_text(encoding="utf-8-sig"))
        verify_release_identity(target,args.expected_version)
        report["expected_version"]=args.expected_version
        baseline=BASELINES[args.expected_version]
        if not {"runtime-update.json", setup.name, "AgentGUIRuntimeExecution-update.zip",
                f"Baseline-{baseline}-Setup.exe"}.issubset(approved):
            raise ValueError("approved_release_or_baseline_missing")
        if (target.get("installer", {}).get("sha256") != approved[setup.name]
                or target.get("payload", {}).get("sha256") != approved["AgentGUIRuntimeExecution-update.zip"]):
            raise ValueError("approved_release_manifest_mismatch")
        probe_assets={"probe_function_learning_updater_deep_path.py", "DeepPathProbeFixtures.zip"}
        if (bool(probe_assets.intersection(approved)) != probe_assets.issubset(approved)
                or (args.interactive_payload is not None or baseline != "0.1.11") and not probe_assets.issubset(approved)):
            raise ValueError("new_updater_deep_path_probe_assets_required_together")
        if args.finish_interactive:
            report=json.loads(args.report.read_text(encoding="utf-8"))
            report["passed"]=False
            if report.get("expected_version") != args.expected_version or report.get("approved_files") != approved:
                raise ValueError("interactive_original_release_pins_changed")
            finish_interactive_acceptance(report,target,setup)
            args.report.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
            return 0 if report["passed"] else 1
        report.update(guest=machine,python=sys.version,approved_files=approved)
        # The public 0.1.11 updater has a retained failure at the default profile
        # TEMP depth. Test its supported path separately from the new updater's
        # independent >260-character probe; neither changes machine policy.
        report["original_temporary_directory"]=str(Path(tempfile.gettempdir()).resolve(strict=True))
        work=create_test_workspace()
        report["owned_temporary_root"]=str(work)
        temporary_environment=test_environment(work)
        report["test_temporary_directory"]=temporary_environment["TEMP"]
        fresh=work/"fresh"
        contract=json.loads(run(setup,"--check-install",fresh,env=temporary_environment))
        installed=fresh/"AgentGUIRuntimeExecutionPreview"
        if (contract.get("ok") is not True or contract.get("integration_written") is not False
                or Path(contract.get("root", "")).resolve()!=installed.resolve()):
            raise ValueError("fresh_installer_contract_invalid")
        verify_release_installation(installed,target)
        if baseline == "0.1.13" and digest(installed / "Uninstall.exe") != target["installer"]["sha256"]:
            raise ValueError("fresh_installer_identity_changed")
        paths=_learning_launcher_check(installed,temporary_environment)
        rollback=json.loads(run(setup,"--check-integration-failure",fresh,env=temporary_environment))
        if rollback.get("learning_shortcut_rollback") is not True:raise ValueError("learning_shortcut_rollback_unverified")
        report["checks"]["fresh_install"]={"passed":True,"file_count":len(target["files"]),"contract":contract,
            "launcher_check":paths,"integration_transaction":rollback}

        if probe_assets.issubset(approved):
            deep_probe=report["checks"]["new_updater_deep_path"]={}
            check_new_updater_deep_path(work,installed,assets,target,deep_probe)
        if baseline == "0.1.11":
            legacy=report["checks"]["public_0_1_11_upgrade"]={}
            try:
                check_public_baseline_upgrade(work,assets,target,legacy)
            except Exception as error:
                legacy.update(passed=False,error_type=type(error).__name__,error=str(error),traceback=traceback.format_exc()[-5000:])
                observation=legacy.get("uninstall_observation") or {}
                if (legacy.get("phase")!="uninstall" or observation.get("wrapper_exit_code")!=1
                        or observation.get("stderr", "").strip()!=PARTIAL_COPY_ERROR
                        or observation.get("isolation_verified") is not True):
                    raise
                legacy["failure_isolated"]=True
        recovery=report["checks"]["public_"+baseline.replace(".", "_")+"_exe_recovery"]={}
        check_exe_recovery_upgrade(work,assets,target,recovery)
        upgrade = legacy if baseline == "0.1.11" else recovery
        if not args.keep_installed:
            _uninstall_fresh(setup, installed, temporary_environment, target)
        else:
            report["retained_installation"]={"root":str(installed),"uninstalled":False}
            if args.interactive_payload is not None:
                if args.interactive_payload.resolve()!=assets/"InteractivePayload.zip" or "InteractivePayload.zip" not in approved:
                    raise ValueError("interactive_payload_not_approved")
                report["checks"]["interactive_payload"]=stage_interactive_payload(args.interactive_payload,work/"interactive"/"payload")
        upgrade["fresh_uninstaller_completed"]=not args.keep_installed
        report["interactive_ready"]=bool(args.keep_installed and args.interactive_payload is not None)
        report["new_release_install_checks_passed"]=True
        report["passed"]=upgrade.get("passed") is True
    except Exception as error:
        report.update(error_type=type(error).__name__,error=str(error),traceback=traceback.format_exc()[-8000:])
    args.report.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    return 0 if report["passed"] else 1


if __name__=="__main__":raise SystemExit(main())
