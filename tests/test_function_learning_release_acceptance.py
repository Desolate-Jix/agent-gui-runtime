from hashlib import sha256
import json
from pathlib import Path
import os
from zipfile import ZipFile, ZipInfo

import pytest

from scripts import verify_function_learning_release_guest as checker


def test_pinned_gui_payload_expands_only_into_a_fresh_owned_directory(tmp_path):
    archive = tmp_path / "payload.zip"
    with ZipFile(archive, "w") as bundle:
        bundle.writestr("run_cases.py", "print('fixture')\n")
        bundle.writestr("nested/fixture.json", "{}")
    output = tmp_path / "interactive" / "payload"
    result = checker.stage_interactive_payload(archive, output)
    assert result["sha256"] == sha256(archive.read_bytes()).hexdigest()
    assert result["work"] == str(output.parent / "work")
    assert (output / "run_cases.py").read_text() == "print('fixture')\n"
    with pytest.raises(ValueError, match="must_be_fresh"):
        checker.stage_interactive_payload(archive, output)


@pytest.mark.parametrize("name", ["../escape.py", "/escape.py", "C:/escape.py", "folder\\escape.py", "nul\x00.py",
    "linked/../escape.py", "run_cases.ps1", "duplicate./fixture.py"])
def test_unsafe_gui_payload_never_creates_the_output_root(tmp_path, name):
    archive = tmp_path / "payload.zip"
    with ZipFile(archive, "w") as bundle:
        bundle.writestr("run_cases.py", "")
        entry = ZipInfo("raw-name.py")
        entry.filename = name  # ZipInfo otherwise normalizes backslashes on Windows.
        bundle.writestr(entry, "")
    output = tmp_path / "interactive" / "payload"
    with pytest.raises(ValueError, match="interactive_payload_"):
        checker.stage_interactive_payload(archive, output)
    assert not output.exists()


@pytest.mark.parametrize("damage", [None, "cleanup_unknown", "wrong_root", "changed_payload", "upgrade_unknown"])
def test_formal_uninstall_waits_for_same_installation_gui_and_verified_cleanup(tmp_path, monkeypatch, damage):
    work = tmp_path / "work"
    installed = work / "fresh" / "AgentGUIRuntimeExecutionPreview"
    installed.mkdir(parents=True)
    payload = installed / "original.py"
    payload.write_bytes(b"exact release bytes")
    target = {"files": [{"path": "original.py", "sha256": sha256(payload.read_bytes()).hexdigest()}]}
    directory = work / "interactive" / "work"
    directory.mkdir(parents=True)
    summary = {"passed": True, "input_executed": True, "installed_root": str(installed), "cleanup": {
        "runtime_host_stopped": True, "runtime_cleanup_verified": True, "service_exited": True,
        "service_graceful": True, "mcp_delete_http_status": 200}}
    if damage == "cleanup_unknown": summary["cleanup"]["runtime_cleanup_verified"] = False
    elif damage == "wrong_root": summary["installed_root"] = str(tmp_path / "another installation")
    elif damage == "changed_payload": payload.write_bytes(b"unexpected overlay")
    (directory / "summary.json").write_text(json.dumps(summary), encoding="utf-8")
    report = {"owned_temporary_root": str(work), "retained_installation": {"root": str(installed), "uninstalled": False},
        "checks": {"interactive_payload": {"work": str(directory)}, "public_0_1_11_upgrade": {"passed": True},
            "new_updater_deep_path": {"passed": True}, "public_0_1_11_exe_recovery": {"passed": True}}, "passed": False}
    if damage == "upgrade_unknown": report["checks"]["new_updater_deep_path"]["passed"] = False
    calls = []
    monkeypatch.setattr(checker, "run", lambda *args, **kwargs: calls.append((args, kwargs)))
    if damage is None:
        checker.finish_interactive_acceptance(report, target, tmp_path / "approved-setup.exe")
        assert [args for args, kwargs in calls] == [(tmp_path / "approved-setup.exe", "--check-uninstall", installed.parent)]
        assert calls[0][1]["env"]["TEMP"] == str(work.parent)
        assert report["passed"] is True and report["scope"] == "installed_gui_and_upgrade"
        assert report["retained_installation"]["uninstalled"] is True
    else:
        with pytest.raises(ValueError, match="interactive_"):
            checker.finish_interactive_acceptance(report, target, tmp_path / "approved-setup.exe")
        assert calls == [] and report["retained_installation"]["uninstalled"] is False
        assert installed.is_dir()


def test_short_guest_workspace_is_canonical_and_only_changes_child_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("TEMP", "original-profile-temp")
    monkeypatch.setenv("TMP", "original-profile-tmp")
    work = checker.create_test_workspace(tmp_path)
    environment = checker.test_environment(work)
    assert work.parent.parent == tmp_path.resolve() and work.name == "w"
    assert work == work.resolve(strict=True)
    assert environment["TEMP"] == environment["TMP"] == str(work.parent)
    assert os.environ["TEMP"] == "original-profile-temp" and os.environ["TMP"] == "original-profile-tmp"


def test_legacy_updater_path_budget_rejects_before_installing_anything(tmp_path, monkeypatch):
    work = tmp_path / "work"
    work.mkdir()
    calls = []
    monkeypatch.setattr(checker, "run", lambda *args, **kwargs: calls.append(args))
    result = {}
    with pytest.raises(ValueError, match="supported_short_path_exceeded"):
        checker.check_public_baseline_upgrade(work, tmp_path / "assets", {"files": [{"path": "x" * 300}]}, result)
    assert not calls and not (work / "u").exists() and result["passed"] is False


@pytest.mark.parametrize("damage", [None, "stage_changed_source", "apply_lost_library", "rollback_changed_owned"])
def test_legacy_upgrade_rechecks_original_files_and_restores_the_same_public_revision(tmp_path_factory, monkeypatch, damage):
    work = tmp_path_factory.mktemp("u")
    assets = work / "assets"
    assets.mkdir()
    (assets / "AgentGUIRuntimeExecution-update.zip").write_bytes(b"pinned payload")
    (assets / "AgentGUIRuntimeExecution-Setup.exe").write_bytes(b"pinned installer")
    root = work / "u" / checker.PRODUCT
    old_files = {"a": b"old owned bytes", "app/runtime_update.py": b"unmodified public updater", "Uninstall.exe": b"old uninstaller"}
    new_files = {"a": b"new owned bytes", "app/runtime_update.py": b"new updater"}
    target = {"version": "0.1.12", "files": [{"path": name, "sha256": sha256(raw).hexdigest()} for name, raw in new_files.items()],
        "payload": {"url": "fixture-payload"}, "installer": {"url": "fixture-installer"}}
    baseline = {"version": "0.1.11", "product_id": checker.PRODUCT, "component": "execution", "root": str(root),
        "files": [{"path": name, "sha256": sha256(raw).hexdigest()} for name, raw in old_files.items()]}
    events = []

    def write_files(files):
        for name, raw in files.items():
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_bytes(raw)

    def install(setup, command, parent, *, env):
        assert setup.name == "Baseline-0.1.11-Setup.exe" and parent == root.parent
        assert env["TEMP"] == env["TMP"] == str(work.parent)
        events.append(command)
        if command == "--check-install":
            write_files(old_files)
            (root / ".component-install.json").write_text(json.dumps(baseline))
        else:
            assert command == "--check-uninstall"
            for name in old_files: (root / name).unlink()
            (root / ".component-install.json").unlink()
        return "{}"

    class PublicUpdater:
        def stage(self, supplied):
            assert supplied is target
            events.append("stage")
            if damage == "stage_changed_source": (root / "app/runtime_update.py").write_bytes(b"wrong source")
            return {"status": "staged", "target_digest": "next"}

        def apply(self, confirmed, *, health_check):
            assert confirmed == "next"
            events.append("apply")
            write_files(new_files)
            (root / ".component-install.json").write_text(json.dumps({**baseline, "version": "0.1.12"}))
            assert health_check(root)
            if damage == "apply_lost_library": (root / "data/memory-library/user-function.json").write_bytes(b"lost")
            return {"status": "applied", "version": "0.1.12", "rollback_target": {"target_digest": "old"}}

        def rollback(self, confirmed):
            assert confirmed == "old"
            events.append("rollback")
            write_files(old_files)
            (root / ".component-install.json").write_text(json.dumps(baseline))
            if damage == "rollback_changed_owned": (root / "a").write_bytes(b"wrong old bytes")
            return {"status": "rolled_back"}

        def _record(self):
            return json.loads((root / ".component-install.json").read_text())

    def updater(previous, transport):
        assert previous == root and (previous / "app/runtime_update.py").read_bytes() == old_files["app/runtime_update.py"]
        assert transport.fetch("fixture-payload", 100) == b"pinned payload"
        assert transport.fetch("fixture-installer", 100) == b"pinned installer"
        with pytest.raises(ValueError, match="unexpected_validation_download"):
            transport.fetch("unapproved asset", 100)
        return PublicUpdater(), sha256(old_files["app/runtime_update.py"]).hexdigest()

    monkeypatch.setattr(checker, "run", install)
    monkeypatch.setattr(checker, "_legacy_updater", updater)
    monkeypatch.setattr(checker, "_entrypoint_health", lambda *args: True)
    result = {}
    if damage is None:
        checker.check_public_baseline_upgrade(work, assets, target, result)
        assert result["passed"] is True and result["old_payload_restored"] is True
        assert events == ["--check-install", "stage", "apply", "rollback", "--check-uninstall"]
    else:
        with pytest.raises(ValueError):
            checker.check_public_baseline_upgrade(work, assets, target, result)
        assert result["passed"] is False and "--check-uninstall" not in events


@pytest.mark.parametrize("damage", [None, "user_data", "payload", "root", "health", "uninstall_data"])
def test_exe_recovery_upgrades_original_root_and_preserves_user_state(tmp_path, monkeypatch, damage):
    work = tmp_path / "work"
    work.mkdir()
    assets = tmp_path / "assets"
    old_setup, new_setup = (assets / name for name in ("Baseline-0.1.11-Setup.exe", "AgentGUIRuntimeExecution-Setup.exe"))
    original_temp = tmp_path / "original-profile-TEMP"
    original_work = original_temp / "afr-abcdefgh"
    original_work.mkdir(parents=True)
    monkeypatch.setattr(checker.tempfile, "gettempdir", lambda: str(original_temp))
    monkeypatch.setattr(checker.tempfile, "mkdtemp", lambda **kwargs: str(original_work))
    root = original_work / "upgrade" / checker.PRODUCT
    new_payload = b"new formal updater"
    target = {"version": "0.1.12", "files": [{"path": "app/runtime_update.py", "sha256": sha256(new_payload).hexdigest()}]}
    calls = []

    def installer(setup, command, parent, *, env):
        calls.append((setup, command, parent))
        assert env["TEMP"] == env["TMP"] == str(original_temp)
        assert parent == root.parent
        if command == "--check-install":
            root.mkdir(parents=True, exist_ok=True)
            (root / "app").mkdir(exist_ok=True)
            (root / "app/runtime_update.py").write_bytes(b"original public updater" if setup == old_setup else new_payload)
            marker = {"product_id": checker.PRODUCT, "component": "execution", "root": str(root),
                "version": "0.1.11" if setup == old_setup else "0.1.12"}
            (root / ".component-install.json").write_text(json.dumps(marker))
            if setup == new_setup:
                if damage == "user_data": (root / "data/memory-library/user-function.json").write_bytes(b"lost library")
                if damage == "payload": (root / "app/runtime_update.py").write_bytes(b"unexpected overlay")
                return json.dumps({"ok": True, "root": str(root if damage != "root" else tmp_path / "different"),
                    "learning_arguments": "scripts/setup_function_learning.ps1"})
            return "{}"
        assert setup == new_setup and command == "--check-uninstall"
        (root / "app/runtime_update.py").unlink()
        (root / ".component-install.json").unlink()
        if damage == "uninstall_data": (root / ".venv-agent/preserve.txt").unlink()
        return "{}"

    monkeypatch.setattr(checker, "run", installer)
    monkeypatch.setattr(checker, "_entrypoint_health", lambda *args: damage != "health")
    result = {}
    if damage is None:
        checker.check_exe_recovery_upgrade(work, assets, target, result)
        assert result["passed"] is True and result["root"] == str(root)
        assert result["maximum_legacy_staged_payload_path_chars"] > 259
        assert result["user_data_preserved"] and result["environment_preserved"] and result["function_library_preserved"]
        assert [command for _, command, _ in calls] == ["--check-install", "--check-install", "--check-uninstall"]
    else:
        with pytest.raises(ValueError):
            checker.check_exe_recovery_upgrade(work, assets, target, result)
        assert result["passed"] is False
        assert len(calls) == (3 if damage == "uninstall_data" else 2)


@pytest.mark.parametrize("damage", [None, "source_path", "source_sha", "short_path", "apply", "rollback", "recovery", "user_data", "child_error"])
def test_new_updater_deep_probe_is_original_installed_source_and_complete(tmp_path, monkeypatch, damage):
    work, installed, assets, deep = (tmp_path / name for name in ("work", "installed", "assets", "deep"))
    work.mkdir()
    deep.mkdir()
    (installed / "app").mkdir(parents=True)
    source = installed / "app/runtime_update.py"
    source.write_bytes(b"formal installed updater")
    source_sha = sha256(source.read_bytes()).hexdigest()
    target = {"version": "0.1.12", "files": [{"path": "app/runtime_update.py", "sha256": source_sha}]}
    monkeypatch.setattr(checker.tempfile, "mkdtemp", lambda **kwargs: str(deep))
    calls = []

    def probe(*arguments):
        calls.append(arguments)
        assert arguments[arguments.index("--installed-root") + 1] == installed
        assert arguments[arguments.index("--work") + 1] == deep / "probe"
        assert arguments[arguments.index("--assets") + 1] == assets
        result = {"schema": "runtime_updater_deep_path_probe.v1", "passed": True,
            "updater_source": {"path": str(source), "sha256": source_sha, "version": "0.1.12"},
            "max_path_chars": 310, "staged": {"status": "staged", "target_digest": "current"},
            "applied": {"status": "applied", "target_digest": "current", "rollback_target": {"target_digest": "old"}},
            "rolled_back": {"status": "rolled_back", "target_digest": "old"},
            "user_data_preserved": True, "environment_preserved": True, "owned_files_restored": True,
            "stage_left_owned_files_unchanged": True, "independent_health_check_passed": True, "owned_file_updated": True,
            "user_data_preserved_after_apply": True, "input_executed": False, "recovery_required": False}
        if damage == "source_path": result["updater_source"]["path"] = str(tmp_path / "other.py")
        elif damage == "source_sha": result["updater_source"]["sha256"] = "wrong"
        elif damage == "short_path": result["max_path_chars"] = 260
        elif damage == "apply": result["applied"]["status"] = "failed"
        elif damage == "rollback": result["rolled_back"]["target_digest"] = "other"
        elif damage == "recovery": result["recovery_required"] = True
        elif damage == "user_data": result["user_data_preserved"] = False
        elif damage == "child_error": result.update(passed=False, error="original child failed")
        (work / "updater-deep-path-result.json").write_text(json.dumps(result))
        if damage == "child_error": raise RuntimeError("original child failed")
        return ""

    monkeypatch.setattr(checker, "run", probe)
    result = {}
    if damage is None:
        checker.check_new_updater_deep_path(work, installed, assets, target, result)
        assert result["passed"] is True and result["phase"] == "completed"
    else:
        with pytest.raises((ValueError, RuntimeError)):
            checker.check_new_updater_deep_path(work, installed, assets, target, result)
        assert result["passed"] is False
    assert len(calls) == 1
