"""0.1.13 -> 0.1.14. Exercise the updater, without launching any installer or UI."""
from hashlib import sha256
import json
from pathlib import Path
from zipfile import ZipFile

import pytest

from app import runtime_update as update
from scripts import verify_function_learning_release_guest as guest


def _facts(files):
    return [{"path": path, "size": len(raw), "sha256": sha256(raw).hexdigest()} for path, raw in files.items()]


def _release(assets, monkeypatch):
    old = {name: b"old" for name in ("app/runtime_update.py", "app/runtime_lifecycle.py",
        "app/runtime_task_ledger.py", "scripts/update_runtime.py", "pyproject.toml", "uv.lock", "requirements/api.txt")}
    new = {**old, "app/runtime_update.py": b"new", "app/extra.py": b"new file"}
    new["execution-installation.json"] = json.dumps({"schema": "execution_installation.v1", "component": "execution",
        "version": "0.1.14", "protocol": "workflow_queue.v1", "capabilities": ["learning_workflow.v1"],
        "runner_entry": "scripts/run_local_step_session.py",
        "files": [{"path": name, "sha256": sha256(raw).hexdigest()} for name, raw in new.items()]}).encode()
    payload = assets / "AgentGUIRuntimeExecution-update.zip"
    with ZipFile(payload, "w") as bundle:
        for name, raw in new.items():
            bundle.writestr(name, raw)
    setup = assets / "AgentGUIRuntimeExecution-Setup.exe"
    setup.write_bytes(b"0.1.14")
    (assets / "Baseline-0.1.13-Setup.exe").write_bytes(b"0.1.13")

    def asset(path):
        return {"url": update._asset_url("0.1.14", path.name), "size": path.stat().st_size, "sha256": guest.digest(path)}

    target = update.validate_target({"version": "0.1.14", "schema": "runtime_update.v1", "component": "execution",
        "python_contract": update.PYTHON_CONTRACT, "installer": asset(setup), "payload": asset(payload), "files": _facts(new)})
    (assets / "runtime-update.json").write_text(json.dumps(target), encoding="utf-8")

    def resources(exe):
        material = {b"0.1.13": old, b"0.1.14": new}[exe]
        manifest = {"format": "component-payload-v1", "component": "execution", "product_id": guest.PRODUCT,
            "entrypoint": "scripts/setup_instant.ps1", "display_name": "Test", "version": exe.decode(),
            "files": _facts(material)}
        return {"payload-manifest.json": json.dumps(manifest).encode(), "payload.zip": payload.read_bytes()}

    monkeypatch.setattr(update, "installer_resources", resources)
    monkeypatch.setattr(guest, "_legacy_module", lambda previous: update)
    return old, new, target


@pytest.mark.parametrize("damage,error", [
    (None, None), ("download", "downloaded_asset_size_or_hash_mismatch"), ("health", "update_failed_rolled_back"),
    ("leftover", "compatible_rollback_unverified"), ("preference", "upgrade_changed_external_user_files"),
    ("manual_identity", "recovery_installer_identity_or_integration_changed"),
    ("cleanup", "recovery_uninstall_incomplete"),
])
def test_public_compatible_update_then_same_root_exe(tmp_path, monkeypatch, damage, error):
    assets = tmp_path / "assets"
    assets.mkdir()
    old, new, target = _release(assets, monkeypatch)
    monkeypatch.setattr(guest.tempfile, "gettempdir", lambda: str(tmp_path))
    if damage == "download":
        (assets / "AgentGUIRuntimeExecution-update.zip").write_bytes(b"wrong")
    if damage == "leftover":
        rollback = update.RuntimeUpdater.rollback

        def broken_rollback(updater, confirmation):
            result = rollback(updater, confirmation)
            (updater.root / "app/extra.py").write_bytes(b"wrong")
            return result

        monkeypatch.setattr(update.RuntimeUpdater, "rollback", broken_rollback)

    calls = []

    def installer(setup, command, parent, *, env):
        assert parent.is_relative_to(tmp_path)
        root = parent / guest.PRODUCT
        marker = root / ".component-install.json"
        version = setup.read_text()
        calls.append((command, version))
        if command == "--check-uninstall":
            for name in new:
                (root / name).unlink()
            marker.write_text(json.dumps({"version": version, "state": "retained"}))
            return json.dumps({"ok": True, "worker_cleanup_complete": damage != "cleanup", "integration_written": False})
        assert command == "--check-install"
        if version == "0.1.14":
            assert all((root / name).read_bytes() == raw for name, raw in old.items())
            assert not (root / "app/extra.py").exists()
        files = {**(old if version == "0.1.13" else new), "Uninstall.exe": setup.read_bytes()}
        for name, raw in files.items():
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_bytes(raw)
        marker.write_text(json.dumps({"format": "component-install-v1", "product_id": guest.PRODUCT,
            "component": "execution", "mode": "check", "user_sid": update._current_sid(), "version": version,
            "root": str(root), "files": _facts(files)}), encoding="utf-8")
        if version == "0.1.14" and damage == "manual_identity":
            (root / "Uninstall.exe").write_bytes(b"wrong")
        return json.dumps({"ok": True, "root": str(root), "integration_written": False,
                           "learning_arguments": "scripts/setup_function_learning.ps1"})

    def health(root, *args):
        calls.append(("health", (root / "Uninstall.exe").read_text()))
        if damage == "preference":
            (root / "data/memory-library/function-memory/automation-settings.json").unlink()
        return damage != "health"

    def launch(root, env):
        calls.append(("launcher", (root / "Uninstall.exe").read_text()))
        return {"input_authorized": False}

    monkeypatch.setattr(guest, "run", installer)
    monkeypatch.setattr(guest, "_entrypoint_health", health)
    monkeypatch.setattr(guest, "_learning_launcher_check", launch)
    result = {}
    if error:
        with pytest.raises((ValueError, update.RuntimeUpdateError), match=error):
            guest.check_exe_recovery_upgrade(tmp_path, assets, target, result)
        assert not result["passed"]
        if damage == "health":
            root = Path(result["root"])
            assert all((root / name).read_bytes() == raw for name, raw in old.items())
        if damage not in {"manual_identity", "cleanup"}:
            assert ("--check-install", "0.1.14") not in calls
        return
    guest.check_exe_recovery_upgrade(tmp_path, assets, target, result)
    guest._check_compatible_evidence(result, target)
    assert result["passed"] and result["function_library_preserved"]
    assert calls == [("--check-install", "0.1.13"), ("health", "0.1.14"), ("launcher", "0.1.14"),
                     ("--check-install", "0.1.14"), ("launcher", "0.1.14"), ("health", "0.1.14"),
                     ("--check-uninstall", "0.1.14")]


@pytest.mark.parametrize("damage", [None, "legacy_only", "release_hash", "rollback", "launcher", "identity", "cleanup"])
def test_interactive_finish_binds_release_and_rollback_before_uninstall(tmp_path, monkeypatch, damage):
    root = tmp_path / "fresh" / guest.PRODUCT
    root.mkdir(parents=True)
    (root / "Uninstall.exe").write_bytes(b"0.1.14")
    (root / ".component-install.json").write_text(json.dumps({"product_id": guest.PRODUCT, "root": str(root),
        "version": "0.1.14", "component": "execution"}))
    target = {"version": "0.1.14", "files": [], "installer": {"sha256": guest.digest(root / "Uninstall.exe")},
              "payload": {"sha256": "a" * 64}}
    directory = tmp_path / "interactive/work"
    directory.mkdir(parents=True)
    (directory / "summary.json").write_text(json.dumps({"passed": True, "input_executed": True,
        "installed_root": str(root), "cleanup": {"runtime_host_stopped": True, "runtime_cleanup_verified": True,
            "service_exited": True, "service_graceful": True, "mcp_delete_http_status": 200}}))
    source = {"passed": True, "discovered_version": "0.1.14", "old_payload_restored": True, "user_data_preserved": True,
        "launcher_check": {"input_authorized": False},
        "staged": {"status": "staged", "version": "0.1.14", "installer_sha256": target["installer"]["sha256"],
                   "payload_sha256": "a" * 64, "target_digest": "b" * 64},
        "applied": {"status": "applied", "version": "0.1.14", "target_digest": "b" * 64,
                    "rollback_target": {"version": "0.1.13", "target_digest": "c" * 64}},
        "rolled_back": {"status": "rolled_back", "version": "0.1.13", "target_digest": "c" * 64}}
    recovery = {"passed": True, "source_update": source, "launcher_check": {"input_authorized": False},
        "baseline_version": "0.1.13", "configuration_preserved": True, "uninstaller_completed": True}
    report = {"expected_version": "0.1.14", "owned_temporary_root": str(tmp_path),
        "retained_installation": {"root": str(root), "uninstalled": False},
        "checks": {"interactive_payload": {"work": str(directory)}, "fresh_install": {"passed": True},
                   "new_updater_deep_path": {"passed": True}, "public_0_1_12_exe_recovery": {"passed": True},
                   "public_0_1_13_exe_recovery": recovery}}
    if damage == "legacy_only":
        del report["checks"]["public_0_1_13_exe_recovery"]
    elif damage == "release_hash":
        source["staged"]["payload_sha256"] = "d" * 64
    elif damage == "rollback":
        source["rolled_back"]["target_digest"] = "d" * 64
    elif damage == "launcher":
        source["launcher_check"]["input_authorized"] = True
    elif damage == "identity":
        (root / "Uninstall.exe").write_bytes(b"other")
    calls = []

    def uninstall(*args, **kwargs):
        calls.append(args)
        return json.dumps({"ok": True, "worker_cleanup_complete": damage != "cleanup",
                           "integration_written": False, "root": str(root)})

    monkeypatch.setattr(guest, "run", uninstall)
    setup = tmp_path / "setup.exe"
    if damage:
        with pytest.raises(ValueError, match="fresh_uninstall_incomplete" if damage == "cleanup" else "interactive_"):
            guest.finish_interactive_acceptance(report, target, setup)
        assert not report["retained_installation"]["uninstalled"]
        assert len(calls) == int(damage == "cleanup")
        return
    guest.finish_interactive_acceptance(report, target, setup)
    assert calls == [(setup, "--check-uninstall", root.parent)]
    assert report["passed"] and report["checks"]["fresh_uninstall"]["version"] == "0.1.14"
