"""Recovery accepts finished historical keys, never a bare pressed flag."""
from copy import deepcopy

import pytest

from app.core.json_snapshot import write_json_snapshot
from app.core.key_dispatch import create_key_dispatch
from tests.test_point_visibility_no_dispatch import visibility_route
from tests.test_task_plan_pre_dispatch_review import TARGET, intervention, recover, reject


def key_receipt(s):
    request = {"key": "Ctrl+Z", "x": 20, "y": 30}
    command = {"kind": "step", "operation": "press_key", "request": deepcopy(request)}
    dispatch = create_key_dispatch("Ctrl+Z", 20, 30)
    dispatch.record("started")
    dispatch.record("completed")
    result = {"contract_version": "local_direct_step_v1", "operation": "press_key", "phase": "returned",
        "request": {**request, "capture_roi": None}, "local_input_scope_closed": True,
        "finished_at": "2026-11-12T00:00:00+00:00",
        "target_identity": {"contract_version": "windows_native_identity_observation_v1",
            "provider": "windows_native_identity", "status": "observed",
            "target_window_handle": TARGET["handle"], "process_id": TARGET["process_id"],
            "process_create_time": TARGET["process_create_time"], "executable_path": r"C:\Windows\synthetic.exe"},
        "target_window_geometry": {"coordinate_space": "screen_pixels", "rect_format": "ltrb", "rect": [0, 0, 100, 80]},
        "response": {"success": True, "data": {"pressed": True, "key": "Ctrl+Z",
            "window_handle": TARGET["handle"], "text_retyped": False, "key_dispatch": dispatch.reference()}}}
    receipt = {"status": "returned", "command": deepcopy(command), "result": result}
    return command, receipt


def save_key(s, command, receipt):
    write_json_snapshot(s.session / "commands" / "history-reset-key.json", command)
    write_json_snapshot(s.session / "responses" / "history-reset-key.json", receipt)


def test_completed_historical_key_dispatch_does_not_block_explicit_recovery(intervention):
    s = intervention.create()
    original, _, _ = reject(s, intervention)
    waiting = s.runtime.tick(force=True)
    command, receipt = key_receipt(s)
    save_key(s, command, receipt)
    result, _ = recover(s, waiting)
    assert result["pending"]["execution_request_id"] == original["execution_request_id"]
    assert result["intervention_recovery"]["recovery_request_id"] == "recovery-click"
    assert len(list(s.session.glob("commands/*.json"))) == 3


@pytest.mark.parametrize("fault", ["started", "generic_success_started", "missing_dispatch", "unknown_phase", "failed_response",
    "explicit_unknown", "conflicting_action", "key", "point", "window", "events", "scope_open", "original_command"])
def test_partial_unknown_conflicting_or_forged_pressed_key_still_blocks_recovery(intervention, fault):
    s = intervention.create()
    original, _, _ = reject(s, intervention)
    waiting = s.runtime.tick(force=True)
    command, receipt = key_receipt(s)
    result, data = receipt["result"], receipt["result"]["response"]["data"]
    dispatch = data["key_dispatch"]
    if fault in {"started", "generic_success_started"}:
        dispatch.update(dispatch="started", action_executed=None)
        dispatch["events"] = dispatch["events"][:1]
        if fault == "generic_success_started":
            data["execution_path"] = {"action_executed": True}
    elif fault == "missing_dispatch":
        data.pop("key_dispatch")
    elif fault == "unknown_phase":
        result["phase"] = "result_unknown"
    elif fault == "failed_response":
        result["response"]["success"] = False
    elif fault == "explicit_unknown":
        result["action_executed"] = None
    elif fault == "conflicting_action":
        result["action_executed"] = False
    elif fault == "key":
        data["key"] = "Enter"
    elif fault == "point":
        dispatch["point"]["x"] += 1
    elif fault == "window":
        data["window_handle"] += 1
    elif fault == "events":
        dispatch["events"][-1]["elapsed_ms"] = -1
    elif fault == "scope_open":
        result["local_input_scope_closed"] = False
    else:
        receipt["command"]["request"]["key"] = "Enter"
    save_key(s, command, receipt)
    with pytest.raises(ValueError):
        recover(s, waiting)
    assert s.runtime.backend.status(s.run_id)["pending"]["execution_request_id"] == original["execution_request_id"]
    assert len(list(s.session.glob("commands/*.json"))) == 2
