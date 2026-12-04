from hashlib import sha256
import json
from pathlib import Path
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


@pytest.mark.parametrize("damage", [None, "cleanup_unknown", "wrong_root", "changed_payload"])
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
        "checks": {"interactive_payload": {"work": str(directory)}, "public_0_1_11_upgrade": {}}, "passed": False}
    calls = []
    monkeypatch.setattr(checker, "run", lambda *args: calls.append(args))
    if damage is None:
        checker.finish_interactive_acceptance(report, target, tmp_path / "approved-setup.exe")
        assert calls == [(tmp_path / "approved-setup.exe", "--check-uninstall", installed.parent)]
        assert report["passed"] is True and report["scope"] == "installed_gui_and_upgrade"
        assert report["retained_installation"]["uninstalled"] is True
    else:
        with pytest.raises(ValueError, match="interactive_"):
            checker.finish_interactive_acceptance(report, target, tmp_path / "approved-setup.exe")
        assert calls == [] and report["retained_installation"]["uninstalled"] is False
        assert installed.is_dir()
