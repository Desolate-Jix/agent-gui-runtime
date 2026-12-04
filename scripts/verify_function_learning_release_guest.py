"""Pinned installation checks and same-installation interactive acceptance handoff."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import traceback
import stat
from zipfile import ZipFile


PRODUCT = "AgentGUIRuntimeExecutionPreview"


def digest(path):
    return sha256(Path(path).read_bytes()).hexdigest()


def run(*arguments, env=None):
    result = subprocess.run([str(value) for value in arguments], capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=180, env=env,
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


def _legacy_updater(previous, transport):
    # This process has not imported Runtime. Do not substitute the new checkout
    # or an already imported version for the public installation's own updater.
    sys.path.insert(0, str(previous))
    import app.runtime_update as legacy
    source = previous / "app/runtime_update.py"
    if Path(legacy.__file__).resolve() != source.resolve():
        raise ValueError("public_baseline_updater_source_changed")
    return legacy.RuntimeUpdater(previous, transport=transport), digest(source)


def check_public_baseline_upgrade(work, assets, target, result):
    """Exercise unmodified 0.1.11 only within its measured short-path support."""
    environment = test_environment(work)
    parent = work / "u"
    previous = parent / PRODUCT
    state = parent / ("." + PRODUCT + ".runtime-updates")
    longest = max(len(str(state / "staged" / ("f" * 64) / "files" / row["path"])) for row in target["files"])
    result.update(passed=False, phase="baseline_install", root=str(previous),
        path_scope="short canonical guest-only TEMP; the observed 0.1.11 deep-TEMP WinError206 is not repaired",
        maximum_staged_payload_path_chars=longest, process_temporary_directory=environment["TEMP"])
    if longest >= 260:
        raise ValueError("public_baseline_supported_short_path_exceeded")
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
    run(old_setup, "--check-uninstall", parent, env=environment)
    preserved = _assert_user_markers(previous, expected)
    result.update(passed=True, phase="completed", user_data_preserved=True, environment_preserved=True,
        function_library_preserved=True, user_file_sha256=preserved, old_uninstaller_completed=True)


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
    result.update(passed=False, phase="baseline_install", root=str(previous),
        route="formal 0.1.12 EXE in-place recovery at the original deep user-TEMP installation",
        original_temporary_directory=str(original_temp), maximum_legacy_staged_payload_path_chars=legacy_length)
    if legacy_length <= 259:
        raise ValueError("recovery_case_does_not_cover_legacy_deep_path_limit")
    run(assets / "Baseline-0.1.11-Setup.exe", "--check-install", parent, env=environment)
    old = json.loads((previous / ".component-install.json").read_text(encoding="utf-8-sig"))
    if old.get("version") != "0.1.11" or old.get("product_id") != PRODUCT:
        raise ValueError("recovery_baseline_identity_invalid")
    expected = _user_markers(previous)
    result.update(phase="exe_upgrade")
    contract = json.loads(run(setup, "--check-install", parent, env=environment))
    if (contract.get("ok") is not True or Path(contract.get("root", "")).resolve() != previous.resolve()
            or not contract.get("learning_arguments") or "setup_function_learning.ps1" not in contract["learning_arguments"]):
        raise ValueError("recovery_upgrade_root_or_learning_entry_changed")
    result.update(contract=contract, installation=verify_release_installation(previous, target), phase="health_check")
    if not _entrypoint_health(previous, work, environment):
        raise ValueError("recovery_upgrade_health_failed")
    _assert_user_markers(previous, expected)
    result.update(phase="uninstall")
    run(setup, "--check-uninstall", parent, env=environment)
    preserved = _assert_user_markers(previous, expected)
    result.update(passed=True, phase="completed", user_data_preserved=True, environment_preserved=True,
        function_library_preserved=True, user_file_sha256=preserved, uninstaller_completed=True)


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


def finish_interactive_acceptance(report, target, setup):
    """Use the same retained installation; uncertainty preserves its diagnostic state."""
    if any(report["checks"].get(name, {}).get("passed") is not True for name in
            ("new_updater_deep_path", "public_0_1_11_upgrade", "public_0_1_11_exe_recovery")):
        raise ValueError("interactive_prerequisite_upgrade_checks_unverified")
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
    run(setup, "--check-uninstall", installed.parent, env=test_environment(work))
    report["retained_installation"].update(uninstalled=True)
    report["checks"]["public_0_1_11_upgrade"]["fresh_uninstaller_completed"] = True
    report["passed"] = True
    report["scope"] = "installed_gui_and_upgrade"


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--assets",type=Path,required=True)
    parser.add_argument("--report",type=Path,required=True)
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
        if target["version"]!="0.1.12" or target["component"]!="execution":raise ValueError("formal_release_identity_invalid")
        probe_assets={"probe_function_learning_updater_deep_path.py", "DeepPathProbeFixtures.zip"}
        if (bool(probe_assets.intersection(approved)) != probe_assets.issubset(approved)
                or args.interactive_payload is not None and not probe_assets.issubset(approved)):
            raise ValueError("new_updater_deep_path_probe_assets_required_together")
        if args.finish_interactive:
            report=json.loads(args.report.read_text(encoding="utf-8"))
            report["passed"]=False
            finish_interactive_acceptance(report,target,setup)
            args.report.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
            return 0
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
        verify_release_installation(installed,target)
        environment=dict(temporary_environment,AGENT_GUI_PYTHON=sys.executable)
        shell=Path(os.environ["SystemRoot"])/"System32/WindowsPowerShell/v1.0/powershell.exe"
        paths=json.loads(run(shell,"-NoProfile","-NonInteractive","-ExecutionPolicy","Bypass","-File",
            installed/"scripts/start_function_learning.ps1","-Check",env=environment))
        if paths["input_authorized"] or not paths["dependencies_available"]:raise ValueError("installed_learning_permission_contract_invalid")
        rollback=json.loads(run(setup,"--check-integration-failure",fresh,env=temporary_environment))
        if rollback.get("learning_shortcut_rollback") is not True:raise ValueError("learning_shortcut_rollback_unverified")
        report["checks"]["fresh_install"]={"file_count":len(target["files"]),"contract":contract,
            "launcher_check":paths,"integration_transaction":rollback}

        if probe_assets.issubset(approved):
            deep_probe=report["checks"]["new_updater_deep_path"]={}
            check_new_updater_deep_path(work,installed,assets,target,deep_probe)
        legacy=report["checks"]["public_0_1_11_upgrade"]={}
        check_public_baseline_upgrade(work,assets,target,legacy)
        recovery=report["checks"]["public_0_1_11_exe_recovery"]={}
        check_exe_recovery_upgrade(work,assets,target,recovery)
        if not args.keep_installed:
            run(setup,"--check-uninstall",fresh,env=temporary_environment)
        else:
            report["retained_installation"]={"root":str(installed),"uninstalled":False}
            if args.interactive_payload is not None:
                if args.interactive_payload.resolve()!=assets/"InteractivePayload.zip" or "InteractivePayload.zip" not in approved:
                    raise ValueError("interactive_payload_not_approved")
                report["checks"]["interactive_payload"]=stage_interactive_payload(args.interactive_payload,work/"interactive"/"payload")
        legacy["fresh_uninstaller_completed"]=not args.keep_installed
        report["passed"]=True
    except Exception as error:
        report.update(error_type=type(error).__name__,error=str(error),traceback=traceback.format_exc()[-8000:])
    args.report.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    return 0 if report["passed"] else 1


if __name__=="__main__":raise SystemExit(main())
