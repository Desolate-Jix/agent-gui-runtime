"""Release admission without GUI input, network or machine installation."""
from hashlib import sha256
import json
from pathlib import Path

import pytest

from app import runtime_update as update
from scripts import verify_function_learning_release_guest as guest


def _facts(files):
    return [{"path": name, "sha256": sha256(raw).hexdigest(), "size": len(raw)} for name, raw in files.items()]


@pytest.mark.parametrize("damage,error", [
    (None, None),
    ("unchanged", "expected_release_dependency_change_missing"),
    ("different_release", "public_baseline_discovery_mismatch"),
    ("wrong_refusal", "manual_install_required_python_contract_changed"),
    ("staged", "dependency_change_unexpectedly_staged"),
    ("download", "unexpected_validation_download"),
    ("pending", "dependency_rejection_changed_installation"),
    ("config", "upgrade_changed_external_user_files"),
    ("preference", "upgrade_changed_external_user_files"),
    ("uninstall", "recovery_uninstall_incomplete"),
    ("wrong_baseline", "recovery_baseline_identity_invalid"),
    ("wrong_uninstaller", "recovery_installer_identity_or_integration_changed"),
])
def test_exe_follows_only_the_real_dependency_refusal_on_the_same_root(tmp_path, monkeypatch, damage, error):
    assets = tmp_path / "assets"
    assets.mkdir()
    old_setup = assets / "Baseline-0.1.12-Setup.exe"
    new_setup = assets / "AgentGUIRuntimeExecution-Setup.exe"
    old_setup.write_bytes(b"old executable")
    new_setup.write_bytes(b"new executable")
    monkeypatch.setattr(guest.tempfile, "gettempdir", lambda: str(tmp_path))
    old = {name: b"original" for name in ("app/runtime_update.py", "app/runtime_lifecycle.py",
        "app/runtime_task_ledger.py", "scripts/update_runtime.py", "pyproject.toml", "uv.lock", "requirements/api.txt")}
    new = old if damage == "unchanged" else {**old, "requirements/api.txt": b"new OCR dependency"}

    def asset(filename):
        return {"url": update._asset_url("0.1.13", filename), "size": new_setup.stat().st_size,
                "sha256": guest.digest(new_setup)}

    target = {"version": "0.1.13", "schema": "runtime_update.v1", "component": "execution",
        "python_contract": "unknown" if damage == "wrong_refusal" else update.PYTHON_CONTRACT,
        "installer": asset(new_setup.name), "payload": asset("AgentGUIRuntimeExecution-update.zip"), "files": _facts(new)}
    remote = {**target, "files": _facts(old)} if damage == "different_release" else target
    (assets / "runtime-update.json").write_text(json.dumps(remote), encoding="utf-8")
    events = []

    # Replace the two EXEs and their embedded-resource identity only. Exercise the
    # actual release parser, high-water, ownership, dependency and staging code.
    monkeypatch.setattr(guest, "_legacy_module", lambda previous: update)
    monkeypatch.setattr(update.RuntimeUpdater, "_record",
        lambda self: json.loads((self.root / ".component-install.json").read_text(encoding="utf-8")))
    if damage == "staged":
        monkeypatch.setattr(update.RuntimeUpdater, "stage", lambda self, release: {"status": "staged"})
    elif damage == "download":
        monkeypatch.setattr(update.RuntimeUpdater, "stage",
            lambda self, release: self.transport.fetch(release["payload"]["url"], 123))
    elif damage == "pending":
        def leave_pending(updater, release):
            updater._pending_path().write_text("pending")
            raise update.RuntimeUpdateError(guest.DEPENDENCY_CHANGE)
        monkeypatch.setattr(update.RuntimeUpdater, "stage", leave_pending)

    def installer(setup, command, parent, *, env):
        assert env["TEMP"] == str(tmp_path) and parent.is_relative_to(tmp_path)
        events.append((setup, command, parent))
        root = parent / guest.PRODUCT
        marker = root / ".component-install.json"
        if command == "--check-uninstall":
            assert setup == new_setup
            for name in new:
                (root / name).unlink()
            marker.write_text(json.dumps({"version": target["version"], "state": "retained"}))
            return json.dumps({"ok": True, "worker_cleanup_complete": damage != "uninstall", "integration_written": False})
        assert command == "--check-install"
        previous = setup == old_setup
        files = old if previous else new
        for name, raw in files.items():
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_bytes(raw)
        if previous or damage != "wrong_uninstaller":
            (root / "Uninstall.exe").write_bytes(setup.read_bytes())
        marker.write_text(json.dumps({"version": "0.1.12" if previous and damage != "wrong_baseline" else "0.1.13",
            "product_id": guest.PRODUCT, "component": "execution", "mode": "check", "root": str(root),
            "files": _facts({**files, "Uninstall.exe": setup.read_bytes()})}), encoding="utf-8")
        if not previous and damage == "config":
            (root / "mcp-config.local.json").write_bytes(b"new config")
        if not previous and damage == "preference":
            (root / "data/memory-library/function-memory/automation-settings.json").unlink()
        return json.dumps({"ok": True, "root": str(root), "integration_written": False,
                           "learning_arguments": "scripts/setup_function_learning.ps1"})

    monkeypatch.setattr(guest, "run", installer)
    monkeypatch.setattr(guest, "_entrypoint_health", lambda *args: True)
    monkeypatch.setattr(guest, "_learning_launcher_check", lambda *args: {"dependencies_available": True})
    result = {}
    if error:
        with pytest.raises(ValueError, match=error):
            guest.check_exe_recovery_upgrade(tmp_path, assets, target, result)
        assert result["passed"] is False
        assert len(events) == (3 if damage == "uninstall" else 2 if damage in
                               {"config", "preference", "wrong_uninstaller"} else 1)
        return
    guest.check_exe_recovery_upgrade(tmp_path, assets, target, result)
    assert result["passed"] and result["configuration_preserved"]
    assert result["source_update"]["stage_refusal"] == "manual_install_required_dependencies_changed"
    assert result["source_update"]["package_downloaded"] is False
    parent = Path(result["root"]).parent
    assert events == [(old_setup, "--check-install", parent), (new_setup, "--check-install", parent),
                      (new_setup, "--check-uninstall", parent)]


@pytest.mark.parametrize("damage", [None, "legacy_only", "wrong_version", "missing_refusal", "downloaded", "changed_install"])
def test_finish_requires_this_releases_own_upgrade_evidence(tmp_path, monkeypatch, damage):
    root = tmp_path / "fresh" / guest.PRODUCT
    root.mkdir(parents=True)
    directory = tmp_path / "interactive/work"
    directory.mkdir(parents=True)
    gui = {"passed": True, "input_executed": True, "installed_root": str(root), "cleanup": {
        "runtime_host_stopped": True, "runtime_cleanup_verified": True, "service_exited": True,
        "service_graceful": True, "mcp_delete_http_status": 200}}
    (directory / "summary.json").write_text(json.dumps(gui), encoding="utf-8")
    source = {"passed": True, "discovered_version": "0.1.13", "stage_refusal": guest.DEPENDENCY_CHANGE,
              "package_downloaded": False, "installed_files_unchanged": True}
    report = {"expected_version": "0.1.13", "owned_temporary_root": str(tmp_path),
        "retained_installation": {"root": str(root), "uninstalled": False},
        "checks": {"interactive_payload": {"work": str(directory)}, "fresh_install": {"passed": True},
                   "new_updater_deep_path": {"passed": True}, "public_0_1_11_upgrade": {"passed": True},
                   "public_0_1_11_exe_recovery": {"passed": True}}}
    if damage != "legacy_only":
        report["checks"]["public_0_1_12_exe_recovery"] = {"passed": True, "source_update": source}
    if damage == "wrong_version":
        report["expected_version"] = "0.1.12"
    elif damage == "missing_refusal":
        source.pop("stage_refusal")
    elif damage == "downloaded":
        source["package_downloaded"] = True
    elif damage == "changed_install":
        source["installed_files_unchanged"] = False
    calls = []
    monkeypatch.setattr(guest, "run", lambda *args, **kwargs: calls.append(args))
    args = report, {"version": "0.1.13", "files": []}, tmp_path / "setup.exe"
    if damage:
        with pytest.raises(ValueError, match="interactive_"):
            guest.finish_interactive_acceptance(*args)
        assert not calls and not report["retained_installation"]["uninstalled"]
    else:
        guest.finish_interactive_acceptance(*args)
        assert calls == [(args[2], "--check-uninstall", root.parent)]
        assert report["passed"] and report["checks"]["fresh_uninstall"]["version"] == "0.1.13"


@pytest.mark.parametrize("damage,error", [
    (None, None),
    ("previous_baseline", "approved_release_or_baseline_missing"),
    ("mismatched_pin", "approved_release_manifest_mismatch"),
    ("missing_probe", "new_updater_deep_path_probe_assets_required_together"),
    ("missing_dependencies", "installed_learning_permission_contract_invalid"),
    ("wrong_library", "installed_learning_permission_contract_invalid"),
    ("host_started", "installed_learning_permission_contract_invalid"),
])
@pytest.mark.parametrize("baseline,version", [("0.1.12", "0.1.13"), ("0.1.13", "0.1.14")])
def test_guest_selects_current_route_and_stops_on_incomplete_evidence(tmp_path, monkeypatch, damage, error, baseline, version):
    assets = tmp_path / "assets"
    assets.mkdir()
    files = {
        "AgentGUIRuntimeExecution-Setup.exe": b"new",
        "AgentGUIRuntimeExecution-update.zip": b"payload",
        f"Baseline-{baseline}-Setup.exe": b"old",
        "probe_function_learning_updater_deep_path.py": b"probe",
        "DeepPathProbeFixtures.zip": b"fixture",
    }
    target = {"version": version, "component": "execution", "files": [],
        "installer": {"sha256": sha256(b"new").hexdigest()}, "payload": {"sha256": sha256(b"payload").hexdigest()}}
    if damage == "previous_baseline":
        files["Baseline-0.1.11-Setup.exe"] = files.pop(f"Baseline-{baseline}-Setup.exe")
    elif damage == "mismatched_pin":
        files["AgentGUIRuntimeExecution-update.zip"] = b"different"
    elif damage == "missing_probe":
        files.pop("DeepPathProbeFixtures.zip")
        files.pop("probe_function_learning_updater_deep_path.py")
    files["runtime-update.json"] = json.dumps(target).encode()
    for name, raw in files.items():
        (assets / name).write_bytes(raw)
    (assets / "approved-files.json").write_text(json.dumps({name: sha256(raw).hexdigest() for name, raw in files.items()}))
    report = tmp_path / "report.json"
    work = tmp_path / "work"
    work.mkdir()
    installed = work / "fresh" / guest.PRODUCT
    calls = []

    def run(executable, command, *args, **kwargs):
        if executable == "powershell.exe":
            return json.dumps({"Model": "Virtual Machine", "Manufacturer": "Microsoft Corporation"})
        calls.append(command)
        if command == "--check-install":
            installed.mkdir(parents=True)
            (installed / "Uninstall.exe").write_bytes(b"new")
            (installed / ".component-install.json").write_text(json.dumps({
                "version": version, "root": str(installed), "product_id": guest.PRODUCT, "component": "execution"}))
            return json.dumps({"ok": True, "integration_written": False, "root": str(installed)})
        if command == "-NoProfile":
            assert args[-3:] == ("-DataRoot", installed / "data", "-Check")
            return json.dumps({"runtime_root": str(installed), "service_started": False,
                "host_started": damage == "host_started", "input_authorized": False,
                "memory_library": str(tmp_path if damage == "wrong_library" else installed / "data/memory-library"),
                "dependencies_available": damage != "missing_dependencies"})
        if command == "--check-integration-failure":
            return json.dumps({"learning_shortcut_rollback": True})
        assert command == "--check-uninstall"
        return json.dumps({"ok": True, "root": str(installed), "integration_written": False,
                           "worker_cleanup_complete": True})

    monkeypatch.setenv("SystemRoot", str(tmp_path))
    monkeypatch.setattr(guest, "run", run)
    monkeypatch.setattr(guest, "create_test_workspace", lambda: work)
    monkeypatch.setattr(guest, "check_new_updater_deep_path", lambda *args: args[-1].update(passed=True))
    monkeypatch.setattr(guest, "check_public_baseline_upgrade", lambda *args: pytest.fail("old release route"))
    monkeypatch.setattr(guest, "check_exe_recovery_upgrade", lambda *args: args[-1].update(passed=True))
    explicit = ["--expected-version", version] if version == "0.1.13" else []
    status = guest.main(["--assets", str(assets), "--report", str(report), *explicit])
    result = json.loads(report.read_text(encoding="utf-8"))
    assert result["input_executed"] is False and result["expected_version"] == version
    if error:
        assert status == 1 and result["error"] == error and result["passed"] is False
        assert calls == (["--check-install", "-NoProfile"] if error.startswith("installed_learning") else [])
    else:
        assert status == 0 and result["checks"]["public_" + baseline.replace(".", "_") + "_exe_recovery"]["passed"]
        assert calls == ["--check-install", "-NoProfile", "--check-integration-failure", "--check-uninstall"]
