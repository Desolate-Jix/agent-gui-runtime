"""Read-only recovery before session dispatch. No native input or desktop."""
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.core import json_snapshot
from scripts import run_local_step_session as runner
from tests.test_execution_session_learning_retirement import execution_session
from tests.test_json_snapshot import exclusive_windows_file


@pytest.mark.parametrize("case", ["brief_lock", "close_marker", "persistent_lock", "disk_error"])
def test_session_reads_original_command_before_at_most_one_dispatch(case, tmp_path, monkeypatch, request):
    # The fixture starts the actual command loop. Its execution boundary is a spy.
    monkeypatch.setenv("AGENT_GUI_STATUS_BAR", "off")
    monkeypatch.setattr(runner, "ROOT", tmp_path / "runtime")
    folder = tmp_path / "session"
    original_open = Path.open
    original_write = runner.write
    if case == "close_marker":
        target = folder / "closing.json"

        def publish(path, data):
            if path.name == "99-close.json":
                original_write(target, {"request_id": "99-close"})
            original_write(path, data)

        monkeypatch.setattr(runner, "write", publish)
    else:
        target = folder / "commands/10-step.json"
    if os.name != "nt":
        monkeypatch.setattr(json_snapshot, "os", SimpleNamespace(name="nt"))
    reads = []

    def opened(path, mode="r", *args, **kwargs):
        if path == target and mode.startswith("r"):
            reads.append(path)
            if case == "disk_error":
                raise OSError(5, "unrelated disk error")
            if len(reads) == 1 or case == "persistent_lock":
                if os.name != "nt":
                    raise PermissionError(13, "simulated Windows sharing violation")
                # A real deny-share handle is held for exactly this read attempt.
                with exclusive_windows_file(path):
                    return original_open(path, mode, *args, **kwargs)
        return original_open(path, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", opened)
    out, calls, reports, _ = request.getfixturevalue("execution_session")
    assert reports[-1]["phase"] == "stopped"
    assert json_snapshot.read_json_snapshot(out / "responses/99-close.json")["status"] == "returned"
    receipt = json_snapshot.read_json_snapshot(out / "responses/10-step.json")
    executions = [c[1]["execution_request_id"] for c in calls if isinstance(c, tuple) and c[0] == "step"]
    if case in {"brief_lock", "close_marker"}:
        assert len(reads) == 2
        assert receipt["status"] == "returned"
        assert executions == ["10-step"]
    else:
        assert receipt["status"] == "failed" and receipt["command"] == {}
        assert receipt["automatic_retry_allowed"] is False
        assert executions == []
        if case == "persistent_lock":
            assert len(reads) > 1 and receipt["error_type"] == "PermissionError"
            assert 450 <= receipt["command_wall_ms"] < 2000
        else:
            assert len(reads) == 1 and receipt["error_type"] == "OSError"


def test_permission_error_after_dispatch_does_not_replay_step(tmp_path, monkeypatch, request):
    monkeypatch.setenv("AGENT_GUI_STATUS_BAR", "off")
    monkeypatch.setattr(runner, "ROOT", tmp_path / "runtime")
    original_step = runner.run_step_command

    def lose_receipt(*args, **kwargs):
        original_step(*args, **kwargs)
        raise PermissionError(13, "already dispatched")

    monkeypatch.setattr(runner, "run_step_command", lose_receipt)
    out, calls, reports, _ = request.getfixturevalue("execution_session")
    receipt = json_snapshot.read_json_snapshot(out / "responses/10-step.json")
    assert receipt["status"] == "failed" and receipt["error_type"] == "PermissionError"
    assert receipt["automatic_retry_allowed"] is False
    assert [c[1]["execution_request_id"] for c in calls if isinstance(c, tuple) and c[0] == "step"] == ["10-step"]
    assert reports[-1]["phase"] == "stopped"
