"""Installed action imports and output storage without a writable CWD or input."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]


@contextmanager
def _read_only_directory(path):
    if os.name == "nt":
        from app.runtime_update import _current_sid
        trustee = "*" + _current_sid()
        # Generic WRITE also denies SYNCHRONIZE/READ_CONTROL, which would make
        # Python imports unreadable. Deny the actual mutation rights instead.
        result = subprocess.run(["icacls", str(path), "/deny", trustee + ":(OI)(CI)(WD,AD,WEA,WA,DE,DC)"],
                                capture_output=True, text=True)
        assert result.returncode == 0, result.stdout + result.stderr
        try:
            yield
        finally:
            result = subprocess.run(["icacls", str(path), "/remove:d", trustee, "/T", "/C", "/Q"],
                                    capture_output=True, text=True)
            assert result.returncode == 0, result.stdout + result.stderr
    else:
        path.chmod(0o555)
        try:
            yield
        finally:
            path.chmod(0o755)


def test_isolated_installed_owner_import_and_action_outputs_use_exact_user_root(tmp_path):
    from scripts.build_component_sources import copy_component_sources
    from scripts.build_execution_component import collect_execution_sources
    installed = tmp_path / "installed runtime"
    entries, resources, _ = collect_execution_sources(ROOT)
    manifest = copy_component_sources(ROOT, installed, entries, resources=resources)
    marker = installed / "user-marker.txt"
    marker.write_bytes(b"original installed bytes")
    originals = {row["path"]: row["sha256"] for row in manifest["files"]}
    data = tmp_path / "exact chosen user data"
    code = r'''
import json, sys
from pathlib import Path
from types import SimpleNamespace
root, data = map(Path, sys.argv[1:])
sys.path.insert(0, str(root))
try:
    Path("must-not-write.txt").write_text("forbidden", encoding="utf-8")
except PermissionError:
    pass
else:
    raise AssertionError("test CWD is not read-only")
import socket
def no_network(*args, **kwargs):
    raise AssertionError("offline storage test attempted a network connection")
socket.socket.connect = socket.socket.connect_ex = socket.create_connection = no_network
from app.execution.single_step_runtime_owner import SerialRuntimeOwner
from app.core.runtime_artifacts import build_verification_image_path, write_trace
from app.trace.transition import TransitionRecord
rows = []
for suffix in ("a", "b"):
    output = data / ("session-" + suffix * 32) / "runtime-output"
    owner = SerialRuntimeOwner(output_root=output, initializer=lambda: None, finalizer=lambda: None)
    def call():
        # This is the maintained native owner's original lazy API import.
        from app.api import action
        from app.api.models.request import ExecuteRecognitionPlanRequest
        def forbidden(**kwargs):
            raise AssertionError("offline storage test attempted desktop input/capture")
        action.input_controller.click_point = forbidden
        action.screenshot_service.capture_window = forbidden
        bound = SimpleNamespace(handle=17, process_id=29, title="Fixture", process_name="fixture.exe",
            rect=SimpleNamespace(left=0, top=0, right=100, bottom=80))
        action.window_manager = SimpleNamespace(get_bound_window=lambda: bound)
        response = action.execute_recognition_plan(ExecuteRecognitionPlanRequest(
            goal="offline storage probe", app_name="notepad", capture_live=True))
        assert response.success is False and response.error.code == "bound_window_mismatch", response.model_dump()
        trace = Path(response.data["trace_path"])
        assert trace.is_relative_to(output) and trace.is_file()
        assert json.loads(trace.read_text(encoding="utf-8"))["failure_reason"] == "bound_window_mismatch"
        approved = action._approved_plan_path("offline-fixture")
        learned = action._learned_instruction_path("offline-fixture")
        assert approved == output / "logs/approved-plans/offline-fixture.json"
        assert learned == output / "artifacts/local-learning/instructions/offline-fixture/learned_instruction.json"
        record = TransitionRecord(transition_id="offline-fixture", from_state_id="start", action_id="storage",
            to_state_id=None, success_type="offline_storage_test", confidence=1, evidence={"input_executed": False})
        transition = Path(action.transition_memory.save(record))
        assert transition == output / "logs/app-transitions/offline-fixture.json"
        assert json.loads(transition.read_text(encoding="utf-8"))["evidence"]["input_executed"] is False
        image = build_verification_image_path(action_name="offline-storage")
        image.write_bytes(b"offline fixture bytes")
        assert image.is_relative_to(output)
        return {"trace": str(trace), "transition": str(transition), "artifact": str(image), "output": str(output)}
    try:
        rows.append(owner.call(call))
    finally:
        owner.close()
assert rows[0]["output"] != rows[1]["output"]
assert not (root / "logs").exists() and not (root / "artifacts").exists()
print(json.dumps({"rows": rows, "input_executed": False}))
'''
    with _read_only_directory(installed):
        result = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", code, str(installed), str(data)],
                                cwd=installed, capture_output=True, text=True, encoding="utf-8", timeout=45)
    assert result.returncode == 0, result.stdout + result.stderr
    report = json.loads(result.stdout)
    assert report["input_executed"] is False
    assert marker.read_bytes() == b"original installed bytes"
    for name, digest in originals.items():
        assert hashlib.sha256((installed / name).read_bytes()).hexdigest() == digest, name
    assert not (installed / "logs").exists() and not (installed / "artifacts").exists()
    assert not (installed / "must-not-write.txt").exists()
    assert all(Path(row["output"]).is_relative_to(data) for row in report["rows"])


def test_legacy_paths_and_explicit_transition_store_remain_compatible(tmp_path, monkeypatch):
    from app.api import action
    from app.core.runtime_artifacts import pinned_runtime_output_root
    from app.core.transition_memory import TransitionMemory
    from app.trace.transition import TransitionRecord
    monkeypatch.chdir(tmp_path)
    assert action._approved_plan_path("legacy") == Path("logs/approved-plans/legacy.json")
    assert action._learned_instruction_path("legacy") == Path("artifacts/local-learning/instructions/legacy/learned_instruction.json")
    assert action.transition_memory.base_dir == Path("logs/app-transitions")
    custom = tmp_path / "explicit-transition-storage"
    memory = TransitionMemory(custom)
    with pinned_runtime_output_root(tmp_path / "another-session"):
        path = memory.save(TransitionRecord("legacy", "start", "fixture", None, "offline", 1, {}))
        assert Path(path) == custom / "legacy.json"
    assert not (tmp_path / "another-session").exists()
