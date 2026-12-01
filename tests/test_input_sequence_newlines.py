"""Real local/API typing and original-prefix verification; OS boundaries mocked."""
from copy import deepcopy
from hashlib import sha256

import pytest

from app.agent.text_field_evidence import TextFieldIdentity, TextFieldSnapshot
from app.core.input_sequence_partial import original_input_status, search_not_dispatched_verified
from app.execution import input_sequence, local_direct_step
from tests.test_key_no_dispatch import key_route
from tests.test_recognition_dispatch_boundary import route as recognition_route
from tests.test_type_text_no_dispatch import route, _POST_ACTION
from tests.test_local_step_timings import timed_scene


TARGET = {"handle": 321, "process_id": 12, "process_create_time": 123.5}
TEXT = "Shipping summary B\nOrders: 23\n\nReady for review."


@pytest.fixture
def produced(key_route, recognition_route, monkeypatch):
    from app.api import action
    response = recognition_route.run("success")
    monkeypatch.setattr(action, "window_manager", key_route.route.coordinator._windows())
    monkeypatch.setattr(action, "input_controller", key_route.controller)
    def post(operation, request, manager):
        if operation == "execute_recognition_plan":
            return deepcopy(response)
        key_route.state.failure = "before" if operation == "press_key" else "none"
        return _POST_ACTION(operation, request, manager)
    monkeypatch.setattr(local_direct_step, "_post_action", post)
    monkeypatch.setattr(input_sequence, "_focus_field_binding", lambda *args: {
        "runtime_id": [42, 1], "control_type": "Edit", "bbox": {"x": 0, "y": 0, "w": 800, "h": 600}})
    def run(*, text=TEXT, actual=None, submit=True, before="old", clear=True):
        actual = text.replace("\n", "\r\n") if actual is None else actual
        pending, count = iter((before, actual)), []
        def read(coordinator, target, point, capture, field_id, expected_identity, **kwargs):
            count.append(1)
            value = next(pending)
            identity = TextFieldIdentity(field_id, 321, 12, 123.5, (42, 1), (0, 0, 800, 600), (0, 0, 800, 600))
            return TextFieldSnapshot(identity, capture["sha256"], "read-"+str(len(count)), len(count),
                "uia_value", value, None if clear else (len(before), len(before)))
        monkeypatch.setattr(input_sequence, "_read_field", read)
        request = {"field_goal": "Current editable note", "text": text, "clear_existing": clear, "submit_search": submit}
        result = input_sequence.run_input_sequence(key_route.route.coordinator, {"handle": 321, "process_id": 12}, request)
        return {"status": "returned", "command": {"kind": "input_sequence", "request": request}, "result": result}
    return run


def test_normal_api_typing_keeps_original_lf_binding_and_crlf_readback(produced):
    receipt = produced(submit=False)
    result = receipt["result"]
    assert result["status"] == "completed" and result["action_executed"] is True, result.get("error")
    typed = result["steps"][1]["receipt"]
    assert typed["phase"] == "returned" and typed["response"]["success"] is True
    assert typed["request"]["text_sha256"] == sha256(TEXT.encode()).hexdigest()
    assert result["input_check"]["actual_sha256"] != result["input_check"]["expected_sha256"]
    assert result["field_reads"][-1]["value_length"] == 51
    assert original_input_status(receipt, receipt["command"], succeeded=True,
        action_executed=True, target_identity=TARGET) == "completed"


def test_newline_matched_prefix_and_authentic_zero_enter_are_known_failure_without_retyping(produced):
    receipt = produced()
    assert receipt["result"]["error"]["code"] == "search_input_not_confirmed"
    assert receipt["result"]["action_executed"] is True
    assert search_not_dispatched_verified(receipt, receipt["command"], target_identity=TARGET) is True
    assert original_input_status(receipt, receipt["command"], succeeded=False,
        action_executed=True, target_identity=TARGET) == "failed"


@pytest.mark.parametrize("damage", ["logical_hash", "offset_bool", "offset_order", "offset_non_newline", "expected_raw",
    "actual_raw", "read_missing", "read_duplicate", "read_id", "read_identity", "read_length", "read_hash", "capture", "context",
    "read_runtime", "focus_missing", "focus_source", "reused_read", "stale_read", "binding_shape", "focus_observation"])
def test_newline_prefix_never_trusts_unbound_or_contradictory_comparison_metadata(produced, damage):
    receipt = produced()
    result, request = receipt["result"], receipt["command"]["request"]
    check, reading = result["input_check"], result["field_reads"][-1]
    if damage == "logical_hash": check["comparison"]["actual_lf"]["sha256"] = "0" * 64
    elif damage == "offset_bool": check["comparison"]["actual_crlf_offsets"] = [True]
    elif damage == "offset_order": check["comparison"]["actual_crlf_offsets"].reverse()
    elif damage == "offset_non_newline": check["comparison"]["actual_crlf_offsets"] = [0]
    elif damage == "expected_raw": check["comparison"]["expected"]["sha256"] = "0" * 64
    elif damage == "actual_raw": check["comparison"]["actual"]["sha256"] = "0" * 64
    elif damage == "read_missing": result["field_reads"].pop()
    elif damage == "read_duplicate": result["field_reads"].append(deepcopy(reading))
    elif damage == "read_id": check["read_id"] = "other"
    elif damage == "read_identity": reading["identity"]["process_create_time"] += 1
    elif damage == "read_length": reading["value_length"] += 1
    elif damage == "read_hash": reading["value_sha256"] = "0" * 64
    elif damage == "capture": reading["capture_id"] = "other-capture"
    elif damage == "read_runtime": reading["identity"]["runtime_id"] = [42, 999]
    elif damage == "focus_missing": result["field_reads"].pop(0)
    elif damage == "focus_source": result["field_reads"][0]["source"] = "uia_text"
    elif damage == "reused_read": check["read_id"] = reading["read_id"] = result["field_reads"][0]["read_id"]
    elif damage == "stale_read": reading["observed_at_ns"] = result["field_reads"][0]["observed_at_ns"]
    elif damage == "binding_shape": result["field_binding"] = ["not a mapping"]
    elif damage == "focus_observation": result["steps"][0]["receipt"]["observation"] = ["not a mapping"]
    else: request["clear_existing"] = False
    assert search_not_dispatched_verified(receipt, receipt["command"], target_identity=TARGET) is False
    assert original_input_status(receipt, receipt["command"], succeeded=False,
        action_executed=True, target_identity=TARGET) == "unknown"


def test_appended_context_cannot_be_dropped_by_normalizing_only_the_request(produced):
    receipt = produced(text="a\nb", actual="prefixa\r\nb", before="prefix", clear=False)
    assert receipt["result"]["input_check"]["status"] == "matched"
    assert search_not_dispatched_verified(receipt, receipt["command"], target_identity=TARGET) is False


def test_same_native_field_can_reflow_after_input_without_becoming_a_different_field(produced):
    receipt = produced()
    receipt["result"]["field_reads"][-1]["identity"]["control_bbox"][2] -= 1
    assert search_not_dispatched_verified(receipt, receipt["command"], target_identity=TARGET) is True
