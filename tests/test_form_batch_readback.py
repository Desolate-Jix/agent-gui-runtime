"""虚构表单。只替换本地桌面和 UIA 边界，不访问浏览器、账号或文件对话框。"""
from hashlib import sha256
from time import perf_counter
from types import SimpleNamespace as NS

import pytest

from app.agent import windows_text_field_reader
from app.agent.native_identity import validate_native_identity_fact
from app.agent.text_field_evidence import TextFieldIdentity, TextFieldSnapshot
from app.core.typing_dispatch import create_typing_dispatch
from app.core.json_snapshot import write_json_snapshot
from app.execution import input_sequence
from app.execution.form_fill import run_form_fill
from app.instant_receipt import compact_receipt
from test_agent_command_jobs import env, _found, _wait
from test_input_sequence import Coordinator
from test_windows_form_control_reader import (
    Array, IDENTITY, Node, TARGET, compare_elements_boundary, rect, setup,
)


FIELDS = [{"kind": "text", "field_goal": label, "label": label, "text": value}
          for label, value in (("First name", "Sample"), ("Last name", "Example"),
                               ("Contact", "sample@example.invalid"))]
REQUEST = {"text_navigation": "tab_sequence", "fields": FIELDS}


def simulated_text_form(monkeypatch, coordinator, *, second="normal", after_type=None):
    """The second field can publish its old value once after a completed paste."""
    coordinator._owner = NS(call=lambda fn: fn())
    coordinator._windows = lambda: None
    coordinator.calls = []
    index, read_id = 0, 0
    values, reads = ["", "", ""], []

    def binding():
        return {"runtime_id": [index + 1], "control_type": "Edit", "bbox": [1, 1, 80, 40],
                "window_handle": 10, "process_id": 20, "process_create_time": 123.0,
                "window_rect": [0, 0, 100, 80]}

    def probe(manager, handle, pid, label, previous, *, require_plain=False):
        assert (handle, pid, label) == (10, 20, FIELDS[index]["label"])
        assert not require_plain or previous is not None
        return binding()

    def snapshot(field_id, capture):
        nonlocal read_id
        read_id += 1
        value, rid = values[index], index + 1
        if index == 1 and value:
            if second == "unchanged" or (second in ("stale", "replaced", "partial") and reads.count(index) == 1):
                value = ""
            elif second == "slow" and reads.count(index) <= 6:
                value = ""
            elif second == "wrong":
                value = "Other"
            elif second == "replaced":
                rid = 99
        reads.append(index)
        identity = TextFieldIdentity(field_id, 10, 20, 123.0, (rid,), (0, 0, 100, 80), (1, 1, 80, 40))
        return TextFieldSnapshot(identity, capture["sha256"], str(read_id), read_id, "uia_value", value, None)

    def execute(**kwargs):
        nonlocal index
        result = Coordinator.execute_local_step(coordinator, **kwargs)
        operation, payload = kwargs["operation"], kwargs["request"]
        result.update(operation=operation, step_id=f"step-{len(coordinator.calls)}",
                      target_identity=IDENTITY, local_input_scope_closed=True)
        result["observation"]["capture"]["window_size"] = {"width": 100, "height": 80}
        if "grounding_target" in kwargs:
            candidate = kwargs["grounding_target"]
            plan = candidate.plan(image_path=coordinator.frame, goal=payload["goal"], identity=IDENTITY)
            point = plan["pre_click_decision"]["selected_click_point"]
            candidate.before_dispatch(point, IDENTITY)
            result["response"]["data"]["result"]["selected_click_point"] = point
        if operation == "press_key":
            assert payload["key"] == "Tab"
            index += 1
        if operation == "type_text":
            assert payload["text"] == FIELDS[index]["text"]
            values[index] = payload["text"]
            typed = {"text_length": len(payload["text"]), "clear_existing": True,
                     "click_before_typing": False, "submit": False}
            result["request"] = {**typed, "text_sha256": sha256(payload["text"].encode()).hexdigest()}
            dispatch = create_typing_dispatch()
            for part in ("selection", "text"):
                dispatch.record(part, "started")
                if not (index == 1 and second == "partial" and part == "text"):
                    dispatch.record(part, "completed")
            result["response"]["data"]["result"]["type_result"] = {
                **typed, "typed": True, "window_handle": 10, "typing_dispatch": dispatch.reference()}
            if after_type is not None:
                after_type()
        return result

    coordinator.failure = coordinator.missing_image = None
    coordinator.execute_local_step = execute
    monkeypatch.setattr(windows_text_field_reader, "probe_tab_focus_target", probe)
    monkeypatch.setattr(input_sequence, "_focus_field_binding", lambda *args: binding())
    monkeypatch.setattr(input_sequence, "_read_field",
        lambda co, target, point, capture, field_id, expected, **kw: snapshot(field_id, capture))
    monkeypatch.setattr(input_sequence, "_read_local_focus",
        lambda co, target, capture, field_id, bound, expected: snapshot(field_id, capture))
    return reads


def first_handoff(env, monkeypatch, request, second="normal", *, after_type=None):
    jobs, coordinator, store = env
    reads = simulated_text_form(monkeypatch, coordinator, second=second, after_type=after_type)
    capture = jobs.capture_current()
    coordinator.frame = capture["image_path"]
    jobs.capture_current = lambda: {
        **capture, "window_identity": {"handle": 10, "process_id": 20, "process_create_time": 123.0}}
    command = {"kind": "form_fill", "request": request}
    accepted = jobs.start("form", command, TARGET,
                          {"image_transport": "supported", "current_vision": "supported"})
    pending = _wait(jobs, "form", "awaiting_grounding")["pending_grounding"]
    found = _found(pending)
    found["candidates"][0]["label"] = "First name"
    store.resolve(pending["request_id"], found)
    continued = jobs.resume("form", pending["request_id"], "first-field")
    resume = {"kind": "agent_command_continue", "request": {
        "command_id": "form", "grounding_request_id": pending["request_id"]}}
    for folder in ("commands", "responses"):
        (store.session_root / folder).mkdir()
    for key, original, result in (("form", command, accepted), ("first-field", resume, continued)):
        write_json_snapshot(store.session_root / "commands" / (key + ".json"), original)
        write_json_snapshot(store.session_root / "responses" / (key + ".json"),
                            {"status": "returned", "command": original, "result": result})
    return reads


@pytest.mark.parametrize("second", ["normal", "stale"])
def test_agent_current_group_reads_back_before_next_tab(env, monkeypatch, second):
    jobs, coordinator, store = env
    from app.vision import agent_command_jobs
    writes = 0
    write_snapshot = agent_command_jobs.write_json_snapshot

    def counted_snapshot(path, state):
        nonlocal writes
        if path.parent.name == "agent-commands":
            writes += 1
        return write_snapshot(path, state)

    monkeypatch.setattr(agent_command_jobs, "write_json_snapshot", counted_snapshot)
    started = perf_counter()
    reads = first_handoff(env, monkeypatch, REQUEST, second)
    jobs._jobs["form"].thread.join(5)
    state = jobs.get("form")
    elapsed = (perf_counter() - started) * 1000
    result = state["result"]
    print(f"form={second} worker_wall_ms={elapsed:.3f} form_ms={result['total_ms']} snapshots={writes}")
    assert result["status"] == "completed", (result["phase"], result["error"])
    assert state["status"] == "completed" and len(state["recognition_handoffs"]) == 1
    assert reads == [0, 0] + [1] * (3 if second == "stale" else 2) + [2, 2]
    assert [call["operation"] for call in coordinator.calls] == [
        "execute_recognition_plan", "type_text", "press_key", "type_text", "press_key", "type_text"]
    assert all(field["check"]["status"] == "matched" for field in result["fields"])
    assert result["completed_fields"] == [0, 1, 2]
    if second == "stale":
        from app.core.input_sequence_partial import _complete_readback_comparison
        assert result["fields"][1]["check"]["unchanged_reads"] == 1
        original = result["fields"][1]["input_sequence"]
        assert _complete_readback_comparison(original, original["input_check"], FIELDS[1]) is not None
    assert jobs.get("form") == state and len(coordinator.calls) == 6


def test_cancel_between_fields_preserves_completed_receipts_for_release(env, monkeypatch):
    from app.core.session_input_terminal import inspect_session_input_terminal
    jobs, coordinator, store = env
    first_handoff(env, monkeypatch, {"fields": FIELDS})
    second = _wait(jobs, "form", "awaiting_grounding")
    assert second["progress"]["completed_fields"] == [0]
    jobs.cancel("form")
    jobs._jobs["form"].thread.join(5)
    state = jobs.get("form")
    assert state["status"] == "cancelled"
    assert store.get(second["pending_grounding"]["request_id"])["phase"] == "cancelled"
    assert [call["operation"] for call in coordinator.calls] == ["execute_recognition_plan", "type_text"]
    proof = inspect_session_input_terminal(store.session_root, store.session_root.parent / "memory-library")
    assert proof["commands"]["form"]["action_executed"] is True
    assert state["result"]["status"] == "interrupted" and state["result"]["completed_fields"] == [0]
    assert state["result"]["interrupted_at"] == 1 and state["result"]["unattempted_fields"] == [2]
    assert state["result"]["fields"][1]["action_executed"] is False
    assert state["result"]["automatic_retry_allowed"] is False


def test_cancel_after_dispatch_start_cannot_settle_an_unknown_receipt(env, monkeypatch):
    from app.core.session_input_terminal import inspect_session_input_terminal
    from app.vision import agent_command_jobs
    jobs, coordinator, store = env
    def missing_receipt():
        jobs.cancel("form")
        raise agent_command_jobs._Cancelled("agent_command_cancelled")

    first_handoff(env, monkeypatch, REQUEST, after_type=missing_receipt)
    jobs._jobs["form"].thread.join(5)
    state = jobs.get("form")
    assert state["status"] == "cancelled" and state["result"] is None
    assert state["dispatch_attempts"][-1]["status"] == "unknown"
    assert [call["operation"] for call in coordinator.calls] == ["execute_recognition_plan", "type_text"]
    with pytest.raises(ValueError, match="session_input_dispatch_unknown"):
        inspect_session_input_terminal(store.session_root, store.session_root.parent / "memory-library")


@pytest.mark.parametrize("second,reason", [("wrong", "input_value_mismatch"),
    ("unchanged", "input_value_mismatch"), ("partial", "input_value_mismatch"),
    ("replaced", "input_field_changed")])
def test_second_field_partial_never_writes_again_or_advances(monkeypatch, second, reason):
    coordinator = Coordinator()
    reads = simulated_text_form(monkeypatch, coordinator, second=second)
    result = run_form_fill(coordinator, TARGET, REQUEST)
    summary = compact_receipt({"result": result})["form"]
    assert summary["status"] == "interrupted" and summary["error"]["code"] == reason
    assert summary["phase"] == "check_input" and summary["completed_fields"] == [0]
    assert summary["interrupted_at"] == 1 and summary["remaining_fields"] == [1, 2]
    assert summary["unattempted_fields"] == [2] and summary["automatic_retry_allowed"] is False
    assert summary["fields"][1]["action_executed"] is True
    assert [call["operation"] for call in coordinator.calls] == [
        "execute_recognition_plan", "type_text", "press_key", "type_text"]
    if second == "unchanged":
        assert 4 <= reads.count(1) <= 14
    else:
        assert reads.count(1) == (3 if second == "replaced" else 2)
    assert "Example" not in str(summary) and "Other" not in str(summary)


def simulated_choices(setup, failure=None):
    item = Node("Example North", "ListItem", (1, 4))
    item.element_info.rectangle = rect(120, 262, 100, 24)
    item.iface_selection_item = NS(CurrentIsSelected=False)
    items = Node("Regions", "List", (1, 3), children=[item])
    combo = Node("Region", "ComboBox", (1, 2))
    combo.CurrentAriaRole, combo.CurrentAriaProperties = "combobox", "expanded=false"
    combo.CurrentControllerFor = Array(items)
    combo.iface_value = NS(CurrentValue="Example South")
    radio = Node("Email updates", "RadioButton", (1, 5))
    radio.element_info.rectangle = rect(120, 300, 100, 24)
    radio.iface_selection_item = NS(CurrentIsSelected=False)
    page = NS(handle=10, process_id=20, rect=rect())
    dialog = NS(handle=11, process_id=20, rect=rect())
    # Seven reads through dropdown confirmation. Each takes two window snapshots.
    co = setup(combo, items, radio, identities=[IDENTITY] * 32,
               bounds=[page] * 14 + ([dialog] if failure == "dialog" else [page] * 18))
    co.calls, co.failure, co.missing_image = [], None, None

    def execute(**kwargs):
        receipt = Coordinator.execute_local_step(co, **kwargs)
        receipt["local_input_scope_closed"] = True
        receipt["target_identity"] = validate_native_identity_fact(
            IDENTITY, target_window_handle=10, expected_process_id=20)
        step = len(co.calls)
        point = {"x": 45, "y": {1: 44, 2: 73, 3: 111}[step]}
        assert kwargs["control_target"](point)["status"] == "matched"
        receipt["response"]["data"]["result"]["selected_click_point"] = point
        if step == 1:
            combo.CurrentAriaProperties = "expanded=true"
        elif step == 2:
            item.iface_selection_item.CurrentIsSelected = True
            if failure != "conflict":
                combo.iface_value.CurrentValue = "Example North"
                combo.CurrentAriaProperties = "expanded=false"
        elif failure == "occluded":
            receipt["response"] = {"success": False, "error": {"code": "target_point_occluded"}}
        else:
            radio.iface_selection_item.CurrentIsSelected = True
        return receipt

    co.execute_local_step = execute
    fields = [{"kind": "dropdown", "label": "Region", "option": "Example North"},
              {"kind": "radio", "label": "Email updates"}]
    return co, fields


@pytest.mark.parametrize("failure", [None, "conflict", "dialog", "occluded"])
def test_custom_dropdown_radio_and_dialog_boundary(monkeypatch, setup, compare_elements_boundary, failure):
    co, fields = simulated_choices(setup, failure)
    result = run_form_fill(co, TARGET, {"fields": fields})
    assert result["fields"][0]["reads"][1]["expansion_source"] == "uia_aria_expanded"
    assert all(call["target_window_handle"] == 10 for call in co.calls)
    assert len(co.calls) == (2 if failure in {"conflict", "dialog"} else 3), result["error"]
    if failure is None:
        assert result["completed_fields"] == [0, 1]
        assert [check["samples"] for row in result["fields"] for check in row["result_checks"]] == [1, 3, 3]
        assert all(row["check"]["status"] == "matched" for row in result["fields"])
    elif failure == "conflict":
        assert result["error"]["code"] == "form_control_selection_conflict"
        assert result["completed_fields"] == []
    else:
        assert result["status"] == "interrupted" and result["completed_fields"] == [0]
        assert result["error"]["code"] == ("form_control_window_mismatch" if failure == "dialog"
                                            else "target_point_occluded")
        assert result["next_action"] == "discover_and_verify_current_window_before_explicit_selection"
    assert result["automatic_retry_allowed"] is False
