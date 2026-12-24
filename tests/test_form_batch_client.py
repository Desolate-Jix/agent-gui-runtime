"""Current-Agent text batches using only the simulated UIA and dispatch boundary."""
from copy import deepcopy

import pytest

from app.instant_mcp import InstantCommand
from app.instant_receipt import compact_receipt
from scripts.form_batch_client import build_text_batch, next_text_batch, summarize_text_batch
from test_agent_command_jobs import env
from test_form_batch_readback import FIELDS, first_handoff


CAPABILITIES = {"image_transport": "supported", "current_vision": "supported"}


@pytest.mark.parametrize("boundary", [
    {"kind": "dropdown"}, {"kind": "radio"}, {"kind": "file"},
    {"kind": "autocomplete"}, {"kind": "text", "label": "Search", "text": "Example"},
])
def test_explicit_runs_never_capture_or_skip_a_manual_boundary(boundary):
    group = [{**f, "tab_group": "details"} for f in FIELDS]
    fields = [*group, boundary, *group]
    original = deepcopy(fields)
    command = next_text_batch(fields, vision_capabilities=CAPABILITIES)
    assert fields == original
    assert InstantCommand.model_validate(command).command() == command
    assert command["kind"] == "form_fill" and command["vision_capabilities"] == CAPABILITIES
    request = command["request"]
    assert request["text_navigation"] == "tab_groups"
    assert request["fields"] == [{**f, "clear_existing": True} for f in group]
    assert next_text_batch(fields[3:], vision_capabilities=CAPABILITIES) is None


def test_changed_group_forces_new_page_check():
    fields = [{**f, "tab_group": "visible" if i < 2 else "later"} for i, f in enumerate(FIELDS)]
    assert len(next_text_batch(fields, vision_capabilities=CAPABILITIES)["request"]["fields"]) == 2
    with pytest.raises(ValueError, match="boundary"):
        build_text_batch(fields, vision_capabilities=CAPABILITIES)


@pytest.mark.parametrize("change", [
    {"kind": "dropdown"}, {"kind": "file"}, {"submit_search": True}, {"clear_existing": False},
    {"x": 70}, {"label": ""}, {"label": "  FIRST   Name "}, {"text": " "}, {"tab_group": None},
])
def test_mixed_unconfirmed_or_ambiguous_input_never_builds_a_command(change):
    private = "sample-only@example.invalid"
    fields = [FIELDS[0], {**FIELDS[1], "text": private, **change}]
    with pytest.raises(ValueError) as error:
        build_text_batch(fields, vision_capabilities=CAPABILITIES)
    assert private not in str(error.value)


@pytest.mark.parametrize("capabilities", [{}, {"current_vision": "supported"},
                                          {**CAPABILITIES, "current_vision": "unsupported"}])
def test_cannot_claim_missing_image_capabilities(capabilities):
    with pytest.raises(ValueError, match="current_vision_required"):
        build_text_batch(FIELDS, vision_capabilities=capabilities)


@pytest.mark.parametrize("second,expected", [
    ("normal", "read_back"), ("stale", "read_back"), ("wrong", "failed"), ("replaced", "failed")
])
def test_one_handoff_checks_each_value_and_stops_on_partial_result(env, monkeypatch, second, expected):
    jobs, coordinator, _ = env
    fields = [{"label": f["label"], "text": f["text"]} for f in FIELDS]
    command = build_text_batch(fields, vision_capabilities=CAPABILITIES)
    reads = first_handoff(env, monkeypatch, command["request"], second)
    jobs._jobs["form"].thread.join(5)
    state = jobs.get("form")
    assert len(state["recognition_handoffs"]) == 1
    receipt = {"status": "returned", "request_id": "status-last", "command_id": "form",
               "result": state, "command": command}
    raw = deepcopy(receipt)
    summary = summarize_text_batch(receipt)
    assert summarize_text_batch(compact_receipt(receipt)) == summary
    assert receipt == raw
    assert summary["status"] == expected
    assert summary["automatic_retry_allowed"] is False and summary["task_effect_verified"] is None
    assert summary["request_id"] == "status-last" and summary["command_id"] == "form"
    assert all(f["text"] not in str(summary) and f["label"] not in str(summary) for f in FIELDS)
    assert summary["requested_fields"] == 3
    actions = [call["operation"] for call in coordinator.calls]
    if expected == "read_back":
        assert summary["completed_fields"] == [0, 1, 2] and summary["unattempted_fields"] == []
        assert actions == ["execute_recognition_plan", "type_text", "press_key",
                           "type_text", "press_key", "type_text"]
        assert reads == [0, 0] + [1] * (3 if second == "stale" else 2) + [2, 2]
        state["result"]["fields"][1]["check"]["status"] = "mismatch"
        assert summarize_text_batch(receipt)["status"] == "unverified"
    else:
        assert summary["completed_fields"] == [0] and summary["interrupted_at"] == 1
        assert summary["unattempted_fields"] == [2]
        assert actions == ["execute_recognition_plan", "type_text", "press_key", "type_text"]


def test_pending_and_unknown_states_are_not_work_or_replay_instructions():
    receipt = {"status": "returned", "request_id": "ticket-1", "result": {
        "contract_version": "agent_command.v1", "command_id": "form", "status": "awaiting_grounding",
        "pending_grounding": {"capture": {"image_path": "private.png"}}}}
    summary = summarize_text_batch(receipt)
    assert summary["status"] == "awaiting_grounding" and "private" not in str(summary)
    for status in ("pending", "result_unknown", "not_found"):
        result = summarize_text_batch({**receipt, "status": status})
        assert result["status"] == status and not result["automatic_retry_allowed"]
    assert summarize_text_batch({**receipt, "command_id": "other"})["status"] == "unverified"


def test_cancelled_dispatch_keeps_uncertain_progress_out_of_the_retry_list(env, monkeypatch):
    from app.vision import agent_command_jobs

    jobs, coordinator, _ = env
    def cancel_second_write():
        if sum(c["operation"] == "type_text" for c in coordinator.calls) == 2:
            jobs.cancel("form")
            raise agent_command_jobs._Cancelled("agent_command_cancelled")

    command = build_text_batch(FIELDS, vision_capabilities=CAPABILITIES)
    first_handoff(env, monkeypatch, command["request"], after_type=cancel_second_write)
    jobs._jobs["form"].thread.join(5)
    state = jobs.get("form")
    assert state["result"] is None and state["dispatch_attempts"][-1]["status"] == "unknown"
    receipt = {"status": "returned", "request_id": "status-2", "result": state}
    summary = summarize_text_batch(receipt)
    assert summary == summarize_text_batch(compact_receipt(receipt))
    assert summary["status"] == "cancelled" and summary["completed_fields"] == [0]
    assert summary["automatic_retry_allowed"] is False and "unattempted_fields" not in summary
    assert [c["operation"] for c in coordinator.calls] == [
        "execute_recognition_plan", "type_text", "press_key", "type_text"]
