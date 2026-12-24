"""Offline client/worker handoffs. Runtime fixture replaces MCP and desktop only."""
import asyncio
from copy import deepcopy
import json
from pathlib import Path

import pytest

from scripts.execution_client import ExecutionClient
from scripts.form_workflow_client import GroundedWorkflowError, run_grounded
from tests.test_agent_command_cancel_client import CAPS, runtime
from tests.test_agent_command_jobs import _found


STEP = {"kind": "step", "operation": "execute_recognition_plan",
        "request": {"goal": "Private goal"}, "vision_capabilities": CAPS}
FORM = {"kind": "form_fill", "vision_capabilities": CAPS, "request": {"fields": [
    {"kind": "text", "field_goal": "First", "text": "private"},
    {"kind": "text", "field_goal": "Second", "text": "example"}]}}


@pytest.fixture
def client(runtime):
    base, sdk, _ = runtime
    api = ExecutionClient(root=base.root, data_root=base.data_root, allow_actions=True,
                          recognition_source="agent_current", poll_interval=.002)
    api._session = base._session
    return api


async def locate(pending):
    return _found(pending)


def run(execute, cmd=STEP, callback=locate, **kwargs):
    return asyncio.run(run_grounded(execute, cmd, callback, request_id="batch-1", **kwargs))


def test_single_step_real_worker_and_unmodified_final_receipt(client, runtime):
    events, receipts = [], []

    async def send(payload):
        assert payload["images"] == "none" and payload["detail"] == "full"
        value = await client.execute(payload)
        receipts.append(value)
        return value

    result = run(send, checkpoint=events.append)
    assert result is receipts[-1]
    assert result["client_state"] == "terminal" and result["result"]["status"] == "completed"
    assert len(runtime[2].calls) == 1
    assert [x["status"] for x in events] == ["awaiting_grounding", "found", "terminal", "terminal"]
    assert events[-1]["current_request_id"] == result["request_id"]
    assert all(e["elapsed_ms"] >= 0 and e["command_id"] == "batch-1" for e in events)
    assert not any(text in json.dumps(events) for text in ("Private", "Search", "before.png", "candidate", "sha256"))


def test_form_multiple_fresh_originals_single_dispatch(client, runtime, monkeypatch):
    def two_fields(proxy, target, request, *, persist):
        for field in request["fields"]:
            proxy.execute_local_step(target_window_handle=100, target_process_id=200,
                operation="execute_recognition_plan", request={"goal": field["field_goal"]})
            persist({"status": "running", "phase": "field", "action_executed": True})
        return {"status": "completed", "action_executed": True}

    monkeypatch.setattr("app.vision.agent_command_jobs.run_form_fill", two_fields)
    pending, sent = [], []

    async def send(payload):
        sent.append(payload)
        return await client.execute(payload)

    async def read(frame):
        assert Path(frame["capture"]["image_path"]).is_file()
        pending.append(frame)
        return _found(frame)

    value = run(send, FORM, read)
    assert value["result"]["status"] == "completed"
    assert [p["goal"] for p in pending] == ["First", "Second"]
    assert len({p["capture"]["capture_id"] for p in pending}) == 2
    assert [p["command"]["kind"] for p in sent] == [
        "form_fill", "grounding_resolve", "agent_command_continue", "grounding_resolve", "agent_command_continue"]
    assert len({p["request_id"] for p in sent}) == 5
    for index, p in enumerate(pending):
        request = sent[index * 2 + 2]["command"]["request"]
        assert request == {"command_id": "batch-1", "grounding_request_id": p["request_id"]}
    assert len(runtime[2].calls) == 2


@pytest.mark.parametrize("fault", ["request_id", "capture_id", "pixel", "source", "none", "absent"])
def test_unverified_detection_never_continues(client, runtime, fault):
    async def wrong(pending):
        answer = _found(pending)
        if fault in ("request_id", "capture_id"):
            answer[fault] = "stale"
        elif fault == "pixel":
            answer["candidates"][0]["click_point"]["x"] = 99
        elif fault == "source":
            answer["candidates"][0]["evidence_source"] = "api_visual"
        elif fault == "none":
            return None
        elif fault == "absent":
            answer.update(status="absent", candidates=[], selected_candidate_id=None)
        return answer

    if fault == "none":
        assert run(client.execute, callback=wrong)["client_state"] == "awaiting_grounding"
    elif fault == "absent":
        assert run(client.execute, callback=wrong)["result"]["phase"] == "absent"
    else:
        with pytest.raises(GroundedWorkflowError, match="grounding_invalid") as error:
            run(client.execute, callback=wrong)
        assert error.value.receipt["result"]["command_id"] == "batch-1"
    assert not runtime[2].calls
    assert all(a["command"]["kind"] != "agent_command_continue" for _, a in runtime[1].calls)


@pytest.mark.parametrize("fault", ["original", "current", "worker", "inner", "capture", "digest", "origin",
                                    "resolve-id", "resolve-capture", "resolve-answer", "resolve-claimed"])
def test_conflicting_binding_stops_before_input(client, runtime, fault):
    responses = []

    async def send(payload):
        receipt = await client.execute(payload)
        responses.append(receipt)
        job = receipt["result"]
        if fault == "original":
            receipt["original_request_id"] = "other"
        elif fault == "current":
            receipt["request_id"] = "other"
        elif fault == "worker":
            receipt["command_id"] = "other"
        elif fault == "inner":
            job["command_id"] = "other"
        elif fault == "capture":
            job["grounding_wait"]["capture_id"] = "old"
        elif fault == "digest":
            job["pending_grounding"]["capture"]["sha256"] = "0" * 64
        elif fault == "origin":
            job["pending_grounding"]["configuration"]["source"] = "agent_delegate"
        elif payload["command"]["kind"] == "grounding_resolve":
            if fault == "resolve-id":
                job["request_id"] = "other"
            elif fault == "resolve-capture":
                job["capture"]["capture_id"] = "other"
            elif fault == "resolve-answer":
                job["result"]["candidates"][0]["click_point"]["x"] += 1
            elif fault == "resolve-claimed":
                job["execution_id"] = "old"
        return receipt

    with pytest.raises(GroundedWorkflowError) as error:
        run(send)
    assert error.value.receipt is responses[-1]
    assert not runtime[2].calls


@pytest.mark.parametrize("fault", ["pending", "result_unknown", "needs_review", "dead", "cancel",
                                    "unsettled", "failed", "resolve_timeout", "resolve_rejected"])
def test_stops_are_not_task_success_or_permission_to_retry(client, runtime, fault):
    responses = []

    async def send(payload):
        receipt = await client.execute(payload)
        responses.append(receipt)
        if fault in ("pending", "result_unknown"):
            receipt.update(client_state=fault)
        elif fault == "needs_review":
            receipt.update(client_state="review_required")
            receipt["result"]["status"] = "awaiting_field_review"
        elif fault == "dead":
            receipt["worker_status"] = "result_unknown"
        elif fault == "cancel":
            receipt["result"]["cancel_requested"] = True
        elif fault == "unsettled":
            receipt["result"]["dispatch_attempts"] = [{"status": "unknown"}]
        elif fault == "failed":
            receipt.update(status="failed", client_state="terminal")
        elif payload["command"]["kind"] == "grounding_resolve":
            if fault == "resolve_timeout":
                receipt.update(status="pending", client_state="pending")
            elif fault == "resolve_rejected":
                receipt.update(operation_succeeded=False)
        return receipt

    assert run(send) is responses[-1]
    assert len(responses) == (2 if fault.startswith("resolve") else 1)
    assert not runtime[2].calls


def test_duplicate_pending_does_not_replay(client, runtime):
    sent = []
    receipts = []

    async def send(payload):
        sent.append(payload["command"]["kind"])
        if sent[-1] == "agent_command_continue":
            # Simulate a duplicate worker snapshot under a fresh outer ID.
            return {**deepcopy(receipts[0]), "original_request_id": payload["request_id"],
                    "current_status_request_id": payload["request_id"], "request_id": payload["request_id"]}
        receipt = await client.execute(payload)
        receipts.append(receipt)
        return receipt

    with pytest.raises(GroundedWorkflowError, match="pending_identity"):
        run(send)
    assert sent == ["step", "grounding_resolve", "agent_command_continue"]
    assert not runtime[2].calls


def test_continue_transport_loss_never_resends(client, runtime):
    sent, events = [], []

    async def send(payload):
        sent.append(payload)
        receipt = await client.execute(payload)
        if payload["command"]["kind"] == "agent_command_continue":
            raise TimeoutError
        return receipt

    async def log(event):
        events.append(event)

    with pytest.raises(TimeoutError):
        run(send, checkpoint=log)
    assert len(runtime[2].calls) == 1
    assert [row["command"]["kind"] for row in sent] == ["step", "grounding_resolve", "agent_command_continue"]
    assert events[-1]["status"] == "execute_error"
    assert events[-1]["request_id"] == sent[-1]["request_id"]
    assert events[-1]["grounding_request_id"] == sent[-1]["command"]["request"]["grounding_request_id"]


@pytest.mark.parametrize("command", [
    {"kind": "grounding_execute", "request": {"grounding_request_id": "old"}},
    {**FORM, "request": {"fields": []}}, {**STEP, "vision_capabilities": {}},
    {**STEP, "operation": "press_key"}])
def test_rejects_other_commands_before_dispatch(command):
    with pytest.raises(ValueError):
        run(lambda _: pytest.fail("unexpected dispatch"), cmd=command)
