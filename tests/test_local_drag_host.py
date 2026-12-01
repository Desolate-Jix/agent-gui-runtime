"""Session drag binding travels through the maintained host, without real input."""
from types import SimpleNamespace

import pytest

from app.execution.local_drag_action import SessionDragTarget
from scripts.run_local_step_session import run_step_command


def command():
    return {"kind": "step", "operation": "drag", "request": {
        "start": {"x": 10, "y": 20}, "end": {"x": 50, "y": 60},
        "duration_ms": 400, "source_request_id": "capture-1",
        "source_capture_id": "capture-first", "source_sha256": "a" * 64}}


def test_host_binds_drag_to_original_session_and_execution_request(tmp_path):
    calls = []
    receipt = {"phase": "observed", "action_executed": True}
    coordinator = SimpleNamespace(execute_local_step=lambda **values: calls.append(values) or receipt)
    target = {"handle": 17, "process_id": 29}
    request = command()
    assert run_step_command(coordinator, target, request, execution_request_id="drag-1",
                            session_directory=tmp_path) is receipt
    assert len(calls) == 1
    actual = calls[0]
    assert actual["execution_request_id"] == "drag-1"
    assert actual["target_window_handle"] == 17 and actual["target_process_id"] == 29
    assert actual["operation"] == "drag" and actual["request"] == request["request"]
    assert actual["include_observation"] is True
    bound = actual["drag_target"]
    assert type(bound) is SessionDragTarget
    assert bound.root == tmp_path.resolve() and bound.target == target
    assert bound.execution_request_id == "drag-1" and bound.request == request["request"]


@pytest.mark.parametrize("missing", ["session_directory", "execution_request_id"])
def test_host_rejects_drag_without_session_binding_before_coordinator(tmp_path, missing):
    def forbidden(**_values):
        pytest.fail("missing session ownership must not enter the coordinator")
    arguments = {"session_directory": tmp_path, "execution_request_id": "drag-1"}
    arguments.pop(missing)
    with pytest.raises(ValueError, match="drag_session_source_required"):
        run_step_command(SimpleNamespace(execute_local_step=forbidden),
                         {"handle": 17, "process_id": 29}, command(), **arguments)


def test_non_drag_step_keeps_original_host_call_contract(tmp_path):
    calls = []
    coordinator = SimpleNamespace(execute_local_step=lambda **values: calls.append(values))
    run_step_command(coordinator, {"handle": 17, "process_id": 29},
        {"operation": "press_key", "request": {"key": "Enter", "x": 10, "y": 20}},
        execution_request_id="key-1", session_directory=tmp_path)
    assert calls == [{"target_window_handle": 17, "target_process_id": 29,
        "operation": "press_key", "request": {"key": "Enter", "x": 10, "y": 20},
        "include_observation": True, "observation_wait_ms": None}]
