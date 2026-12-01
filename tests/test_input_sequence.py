"""组合编排的契约回归；替换桌面边界，真实执行参数、分支和回执代码。"""
from copy import deepcopy
import pytest

from app.agent.text_field_evidence import TextFieldIdentity, TextFieldSnapshot
from app.desktop_review import input_sequence as module
from app.instant_mcp import InstantCommand


class Coordinator:
    def __init__(self, *, failure=None, missing_image=None):
        self.calls = []
        self.failure = failure
        self.missing_image = missing_image

    def execute_local_step(self, **kwargs):
        self.calls.append(kwargs)
        operation = kwargs["operation"]
        if self.failure == operation:
            raise RuntimeError("test dispatch failure")
        data = {"execution_path": {"action_executed": True}, "pressed": True,
            "selected_click_point": {"x": 10, "y": 20},
            "selected_click_point_coordinate_space": "capture_image_pixels"}
        frame = {"image_path": operation + ".png", "sha256": "a" * 64,
                 "window_size": {"width": 800, "height": 600}}
        return {"contract_version": "local_direct_step_v1", "phase": "returned",
            "capture": {"image_path": "before.png", "sha256": "b" * 64},
            "target_identity": {"target_window_handle": 1, "process_id": 2},
            "response": {"success": True, "data": data if operation == "press_key" else {"result": data}},
            "observation": {"status": "captured", "capture": frame} if operation != self.missing_image
                else {"status": "unavailable"}}


def snapshots(monkeypatch, values, *, selection=None, changed_identity=False):
    pending = iter(values)
    reads = []

    def read(coordinator, target, point, capture, field_id, expected_identity, **kwargs):
        reads.append(point)
        value = next(pending)
        if isinstance(value, Exception):
            raise value
        identity = TextFieldIdentity(field_id, 1, 2, 100.0,
            (1 if not changed_identity or len(reads) == 1 else 2,), (0, 0, 800, 600), (1, 1, 300, 40))
        return TextFieldSnapshot(identity, capture["sha256"], str(len(reads)), len(reads),
            "uia_value", value, selection)

    monkeypatch.setattr(module, "_read_field", read)
    monkeypatch.setattr(module, "_focus_field_binding", lambda located, receipt, target: {
        "control_type": "Edit", "runtime_id": [1], "bbox": {"x": 1, "y": 1, "w": 300, "h": 40}})
    return reads


def run(coordinator, **overrides):
    request = {"field_goal": "Search input", "text": "maps", "submit_search": True, **overrides}
    return module.run_input_sequence(coordinator, {"handle": 1, "process_id": 2}, request)


def test_capture_visibility_reason_survives_without_replaying_input():
    from app.core.screenshot import CaptureVisibilityError
    class Blocked(Coordinator):
        def execute_local_step(self, **kwargs):
            self.calls.append(kwargs)
            raise CaptureVisibilityError("capture_window_occluded")
    co = Blocked()
    result = run(co, submit_search=False)
    assert result["error"] == {"code": "capture_window_occluded", "type": "CaptureVisibilityError"}
    assert result["completed_steps"] == []
    assert len(co.calls) == 1
    assert result["action_executed"] is None
    assert result["automatic_retry_allowed"] is False


def test_sequence_dispatches_once_in_order_and_preserves_first_and_last_frames(monkeypatch):
    co = Coordinator()
    snapshots(monkeypatch, ["old", "maps"])
    result = run(co)
    assert [x["operation"] for x in co.calls] == ["execute_recognition_plan", "type_text", "press_key"]
    assert co.calls[1]["request"]["click_before_typing"] is False
    assert co.calls[2]["request"] == {"key": "Enter", "x": 10, "y": 20}
    assert result["completed_steps"] == ["focus", "type", "check_input", "search"]
    assert result["status"] == "completed" and result["task_effect_verified"] is None
    assert result["capture"]["image_path"] == "before.png"
    assert result["observation"]["capture"]["image_path"] == "press_key.png"


def test_fill_only_never_dispatches_enter(monkeypatch):
    co = Coordinator()
    snapshots(monkeypatch, ["", "maps"])
    assert run(co, submit_search=False)["status"] == "completed"
    assert len(co.calls) == 2


def test_focus_reuses_plain_click_semantics_instead_of_strict_fill_route(monkeypatch):
    co = Coordinator()
    snapshots(monkeypatch, ["", "maps"])
    run(co)
    assert co.calls[0]["request"] == {"goal": "Search input", "click_kind": "single"}


def test_structured_field_target_reaches_focus_with_exact_current_label(monkeypatch):
    co = Coordinator()
    snapshots(monkeypatch, ["", "maps"])
    target = {"name": "Query", "control_type": "Edit", "container": {"name": "Search", "control_type": "Pane"}}
    result = run(co, target=target, submit_search=False)
    assert result["status"] == "completed"
    assert co.calls[0]["request"]["metadata"]["task_plan_target"] == target
    assert co.calls[0]["focus_target"].expected_label == "Query"
    assert all("metadata" not in call["request"] for call in co.calls[1:])


@pytest.mark.parametrize("target", [{"name": "Find", "control_type": "Button"},
    {"name": "Query", "control_type": "Edit", "runtime_id": [1]}])
def test_structured_field_target_rejects_nonfield_or_caller_identity_before_input(target):
    co = Coordinator()
    with pytest.raises(ValueError, match="task_plan_target"):
        run(co, target=target)
    assert co.calls == []


def test_memory_reference_and_original_semantics_reach_only_focus_step(monkeypatch):
    co = Coordinator()
    snapshots(monkeypatch, ["", "maps"])
    reference = {"recipe_id": "target-recipe-" + "a" * 64, "interface_key": "search", "state_key": "home"}
    result = run(co, target_memory=reference)
    assert result["status"] == "completed"
    assert co.calls[0]["request"]["target_memory"] == reference
    assert co.calls[0]["memory_action"] == {"kind": "input_sequence", "field_goal": "Search input", "submit_search": True}
    assert all("target_memory" not in call["request"] and "memory_action" not in call for call in co.calls[1:])


def test_trial_bindings_reach_only_memory_focus_and_text_must_match(monkeypatch):
    co = Coordinator()
    snapshots(monkeypatch, ["", "maps"])
    reference = {"recipe_id": "target-recipe-" + "a" * 64, "interface_key": "search", "state_key": "home"}
    bindings = {"run_id": "trial-now", "step_id": "search", "execution_request_id": "ticket-now",
        "command_sha256": "a" * 64, "action": {"kind": "input_sequence", "field_goal": "Search input",
            "text": {"source": "input", "name": "query"}, "clear_existing": True,
            "submit_search": True, "target_memory": reference},
        "inputs": {"query": "maps"}, "outputs": {}}
    result = module.run_input_sequence(co, {"handle": 1, "process_id": 2},
        {"field_goal": "Search input", "text": "maps", "submit_search": True,
         "target_memory": reference}, memory_bindings=bindings)
    assert result["status"] == "completed"
    assert co.calls[0]["memory_bindings"] == bindings
    assert all("memory_bindings" not in row for row in co.calls[1:])
    with pytest.raises(ValueError, match="workflow_target_input_mismatch"):
        module.run_input_sequence(Coordinator(), {"handle": 1, "process_id": 2},
            {"field_goal": "Search input", "text": "other", "submit_search": True,
             "target_memory": reference}, memory_bindings=bindings)


def test_nested_false_without_pre_dispatch_proof_remains_unknown(monkeypatch):
    co = Coordinator()
    co.execute_local_step = lambda **kwargs: {"phase": "result_unknown",
        "capture": {"sha256": "a" * 64}, "response": {"success": False,
            "data": {"action_executed": False}, "error": {"code": "local_recognition_invalid"}},
        "observation": {"status": "captured", "capture": {"sha256": "b" * 64}}}
    result = run(co)
    assert result["action_executed"] is None
    assert result["steps"][0]["action_executed"] is None


def test_focus_read_waits_for_uia_publication_without_reclick(monkeypatch):
    from app.agent.windows_text_field_reader import TextFieldReadError
    answers = iter([TextFieldReadError("text_field_keyboard_focus_unavailable"), "snapshot"])
    def read():
        value = next(answers)
        if isinstance(value, Exception):
            raise value
        return value
    monkeypatch.setattr(module, "sleep", lambda seconds: None, raising=False)
    assert module._wait_for_focused_field(read) == "snapshot"


def test_focus_read_does_not_retry_identity_failure(monkeypatch):
    from app.agent.windows_text_field_reader import TextFieldReadError
    calls = []
    def read():
        calls.append(1)
        raise TextFieldReadError("text_field_process_identity_changed")
    with pytest.raises(TextFieldReadError, match="identity_changed"):
        module._wait_for_focused_field(read)
    assert len(calls) == 1


@pytest.mark.parametrize("value,changed_identity,reason", [
    ("wrong", False, "input_value_mismatch"),
    ("maps", True, "input_field_changed"),
])
def test_failed_content_check_preserves_partial_input_and_does_not_submit(monkeypatch, value, changed_identity, reason):
    co = Coordinator()
    snapshots(monkeypatch, ["old", value], changed_identity=changed_identity)
    result = run(co)
    assert result["status"] == "interrupted" and result["error"]["code"] == reason
    assert result["interrupted_at"] == "check_input"
    assert result["action_executed"] is True and len(co.calls) == 2


def test_unreadable_focus_returns_click_evidence_without_typing(monkeypatch):
    co = Coordinator()
    snapshots(monkeypatch, [ValueError("unreadable")])
    result = run(co)
    assert result["input_check"]["status"] == "unavailable"
    assert result["completed_steps"] == ["focus"] and len(co.calls) == 1


def test_reader_stage_diagnostic_survives_without_private_exception_data(monkeypatch):
    from app.agent.windows_text_field_reader import TextFieldReadError
    error = TextFieldReadError("text_field_target_not_writable", diagnostic={
        "phase": "describe_target", "read_index": 1, "check": "password", "attribute_state": 1})
    error.diagnostic["name"] = "PRIVATE_SENTINEL"
    co = Coordinator()
    snapshots(monkeypatch, [error])
    result = run(co)
    assert result["error"] == {"code": "text_field_target_not_writable", "type": "TextFieldReadError",
        "diagnostic": {"phase": "describe_target", "read_index": 1, "check": "password", "attribute_state": 1}}
    assert len(co.calls) == 1


def test_arbitrary_exception_diagnostic_is_not_exported(monkeypatch):
    error = ValueError("PRIVATE_SENTINEL")
    error.diagnostic = {"phase": "read_text", "name": "PRIVATE_SENTINEL"}
    snapshots(monkeypatch, [error])
    assert "diagnostic" not in run(Coordinator())["error"]


def test_insert_uses_observed_selection_not_whole_field_assumption(monkeypatch):
    co = Coordinator()
    snapshots(monkeypatch, ["old query", "maps query"], selection=(0, 3))
    result = run(co, clear_existing=False)
    assert result["status"] == "completed"
    assert co.calls[1]["request"]["clear_existing"] is False


def test_unknown_insert_selection_stops_before_typing(monkeypatch):
    co = Coordinator()
    snapshots(monkeypatch, ["old query"])
    result = run(co, clear_existing=False)
    assert result["error"] == {"code": "text_field_selection_unavailable", "type": "TextFieldReadError"}
    assert result["input_check"]["phase"] == "check_focus" and len(co.calls) == 1


@pytest.mark.parametrize("expected,actual,matched", [
    ("Shipping summary B\nOrders: 23\n\nReady for review.", "Shipping summary B\r\nOrders: 23\r\n\r\nReady for review.", True),
    ("first\r\n\r\nlast\r\n", "first\n\nlast\n", True),
    ("a\nb\r\n\nc", "a\r\nb\n\r\nc", True),
    ("single line", "single line", True),
    ("a\nb", "a\r\nwrong", False),
    ("a\nb", "a\r\nb ", False),
    ("a\n\nb", "a\r\nb", False),
    ("a\nb", "a\r\n\r\nb", False),
    ("a\nb", "a\rb", False),
    ("a\r\nb", "a\rb", False),
    ("a\nb", "a\r\r\nb", False),
    (" a\nb ", "a\r\nb", False),
    ("a\nb\n", "a\r\nb", False),
])
def test_complete_field_comparison_only_equates_crlf_and_lf(monkeypatch, expected, actual, matched):
    from hashlib import sha256
    co = Coordinator()
    snapshots(monkeypatch, ["old", actual])
    result = run(co, text=expected, submit_search=False)
    assert result["status"] == ("completed" if matched else "interrupted")
    assert result["action_executed"] is True and len(co.calls) == 2
    assert co.calls[1]["request"]["text"] == expected
    check = result["input_check"]
    assert check["status"] == ("matched" if matched else "mismatch")
    assert check["expected_sha256"] == sha256(expected.encode("utf-8")).hexdigest()
    assert check["actual_sha256"] == sha256(actual.encode("utf-8")).hexdigest()
    assert check["comparison"]["policy"] == "crlf_lf_equivalent_v1"
    assert check["comparison"]["matched"] is matched
    assert result["field_reads"][-1]["value_length"] == len(actual)
    assert result["field_reads"][-1]["value_sha256"] == check["actual_sha256"]


def test_newline_comparison_does_not_normalize_before_applying_original_selection_offsets(monkeypatch):
    from hashlib import sha256
    before, selected, inserted = "a\r\nb\r\nc", (3, 4), "X\nY"
    expected = before[:selected[0]] + inserted + before[selected[1]:]
    actual = "a\r\nX\r\nY\r\nc"
    co = Coordinator()
    snapshots(monkeypatch, [before, actual], selection=selected)
    result = run(co, text=inserted, clear_existing=False, submit_search=False)
    assert result["status"] == "completed" and result["action_executed"] is True
    assert result["field_reads"][0]["selection"] == list(selected)
    assert result["field_reads"][0]["value_length"] == len(before)
    assert result["input_check"]["expected_sha256"] == sha256(expected.encode()).hexdigest()
    assert co.calls[1]["request"]["text"] == inserted and co.calls[1]["request"]["clear_existing"] is False


def test_dispatch_exception_keeps_progress_and_never_reuses_previous_after(monkeypatch):
    co = Coordinator(failure="type_text")
    snapshots(monkeypatch, [""])
    progress = []
    result = module.run_input_sequence(co, {"handle": 1, "process_id": 2},
        {"field_goal": "Search", "text": "maps", "submit_search": True},
        persist=lambda x: progress.append(deepcopy(x)))
    assert result["status"] == "interrupted" and result["action_executed"] is True
    assert result["observation"].get("capture") is None
    assert result["steps"][-1]["status"] == "result_unknown"
    assert any(x["steps"][-1]["status"] == "dispatching" for x in progress if x["steps"])
    assert len(co.calls) == 2


def test_missing_final_image_is_not_complete(monkeypatch):
    co = Coordinator(missing_image="press_key")
    snapshots(monkeypatch, ["", "maps"])
    result = run(co)
    assert result["status"] == "interrupted"
    assert result["completed_steps"][-1] == "search"
    assert result["error"]["code"] == "search_observation_unavailable"


@pytest.mark.parametrize("payload", [
    {"field_goal": "Search", "text": "maps"},
    {"field_goal": "Search", "text": "maps", "submit_search": True, "invented": 1},
    {"field_goal": "", "text": "maps", "submit_search": False},
])
def test_invalid_sequence_cannot_be_queued(payload):
    with pytest.raises(ValueError):
        InstantCommand(kind="input_sequence", request=payload).command()
