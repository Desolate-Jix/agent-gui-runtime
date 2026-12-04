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


def digest(path):
    return sha256(Path(path).read_bytes()).hexdigest()


def run(*arguments, env=None):
    result = subprocess.run([str(value) for value in arguments], capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=180, env=env,
        creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:
        raise RuntimeError("Validation child failed: "+str(arguments[0])+"\n"+result.stderr[-4000:]+result.stdout[-1000:])
    return result.stdout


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
    run(setup, "--check-uninstall", installed.parent)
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
        old_setup=assets/"Baseline-0.1.11-Setup.exe"
        target=json.loads((assets/"runtime-update.json").read_text(encoding="utf-8-sig"))
        if target["version"]!="0.1.12" or target["component"]!="execution":raise ValueError("formal_release_identity_invalid")
        if args.finish_interactive:
            report=json.loads(args.report.read_text(encoding="utf-8"))
            report["passed"]=False
            finish_interactive_acceptance(report,target,setup)
            args.report.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
            return 0
        report.update(guest=machine,python=sys.version,approved_files=approved)
        work=Path(tempfile.mkdtemp(prefix="afr-"))
        report["owned_temporary_root"]=str(work)
        fresh=work/"fresh"
        contract=json.loads(run(setup,"--check-install",fresh))
        installed=fresh/"AgentGUIRuntimeExecutionPreview"
        for row in target["files"]:
            if digest(installed/row["path"])!=row["sha256"]:raise ValueError("installed_file_differs_from_release")
        environment=dict(os.environ,AGENT_GUI_PYTHON=sys.executable)
        shell=Path(os.environ["SystemRoot"])/"System32/WindowsPowerShell/v1.0/powershell.exe"
        paths=json.loads(run(shell,"-NoProfile","-NonInteractive","-ExecutionPolicy","Bypass","-File",
            installed/"scripts/start_function_learning.ps1","-Check",env=environment))
        if paths["input_authorized"] or not paths["dependencies_available"]:raise ValueError("installed_learning_permission_contract_invalid")
        rollback=json.loads(run(setup,"--check-integration-failure",fresh))
        if rollback.get("learning_shortcut_rollback") is not True:raise ValueError("learning_shortcut_rollback_unverified")
        report["checks"]["fresh_install"]={"file_count":len(target["files"]),"contract":contract,
            "launcher_check":paths,"integration_transaction":rollback}

        upgrade=work/"upgrade"
        run(old_setup,"--check-install",upgrade)
        previous=upgrade/"AgentGUIRuntimeExecutionPreview"
        private=previous/"user-private.txt";private.write_bytes(b"keep existing user data")
        env_marker=previous/".venv-agent/preserve.txt";env_marker.parent.mkdir();env_marker.write_bytes(b"keep existing environment")
        # Run the updater shipped in the public 0.1.11 installation. The local
        # byte transport substitutes only the two exact approved release assets.
        sys.path.insert(0,str(previous))
        from app.runtime_update import RuntimeUpdater
        class PinnedTransport:
            def fetch(self,url,max_bytes):
                choices={target["payload"]["url"]:assets/"AgentGUIRuntimeExecution-update.zip",
                         target["installer"]["url"]:setup}
                if url not in choices:raise ValueError("unexpected_validation_download")
                raw=choices[url].read_bytes()
                if len(raw)>max_bytes:raise ValueError("validation_download_size_limit")
                return raw
        updater=RuntimeUpdater(previous,transport=PinnedTransport())
        staged=updater.stage(target)
        def health(root):
            health_report=work/"upgraded-entrypoint-check.json"
            run(sys.executable,"-I","-B","-X","utf8",root/"scripts/check_execution_component.py",
                "--root",root,"--report",health_report)
            return json.loads(health_report.read_text(encoding="utf-8"))["passed"] is True
        applied=updater.apply(staged["target_digest"],health_check=health)
        if applied["status"]!="applied" or applied["version"]!="0.1.12":raise ValueError("public_baseline_upgrade_failed")
        if private.read_bytes()!=b"keep existing user data" or env_marker.read_bytes()!=b"keep existing environment":
            raise ValueError("upgrade_changed_external_user_files")
        rolled=updater.rollback(applied["rollback_target"]["target_digest"])
        if rolled["status"]!="rolled_back" or updater._record()["version"]!="0.1.11":raise ValueError("release_rollback_failed")
        run(old_setup,"--check-uninstall",upgrade)
        if not private.is_file() or not env_marker.is_file():raise ValueError("uninstall_removed_user_files")
        if not args.keep_installed:
            run(setup,"--check-uninstall",fresh)
        else:
            report["retained_installation"]={"root":str(installed),"uninstalled":False}
            if args.interactive_payload is not None:
                if args.interactive_payload.resolve()!=assets/"InteractivePayload.zip" or "InteractivePayload.zip" not in approved:
                    raise ValueError("interactive_payload_not_approved")
                report["checks"]["interactive_payload"]=stage_interactive_payload(args.interactive_payload,work/"interactive"/"payload")
        report["checks"]["public_0_1_11_upgrade"]={"updater_source":"unmodified published 0.1.11 installation",
            "applied":applied,"rolled_back":rolled,"user_data_preserved":True,"environment_preserved":True,
            "old_uninstaller_completed":True,"fresh_uninstaller_completed":not args.keep_installed}
        report["passed"]=True
    except Exception as error:
        report.update(error_type=type(error).__name__,error=str(error),traceback=traceback.format_exc()[-8000:])
    args.report.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    return 0 if report["passed"] else 1


if __name__=="__main__":raise SystemExit(main())
