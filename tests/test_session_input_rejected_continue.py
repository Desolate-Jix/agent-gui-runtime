"""A late grounding continue after a failed visual step must never replay input."""
import pytest

from app.core.json_snapshot import read_json_snapshot
from app.vision.agent_command_jobs import AgentCommandError
from tests.test_agent_command_jobs import env, _found, _wait
from tests.test_session_input_terminal import inspect, save
from tests.test_task_plan_contract import plan
from tests.test_task_plan_runner import scene


def rejected_continue(root, monkeypatch, env, status="absent"):
    jobs, coordinator, store = env
    monkeypatch.setattr("tests.test_task_plan_runner.TARGET",
                        {"handle": 100, "process_id": 200, "process_create_time": 1.5})
    source = plan(count=1)
    source["schema_version"] = "task_plan.v2"
    s = scene(root, monkeypatch, source=source)
    start = {"kind": "task_plan", "request": {"action": "start", "plan": source}}
    save(root, "commands", "plan-start", start)
    save(root, "responses", "plan-start", {"status": "returned", "command": start, "result": s.first})
    eid = s.first["pending"]["execution_request_id"]
    command = read_json_snapshot(root / "commands" / (eid + ".json"))
    accepted = jobs.start(eid, command, s.target, {"image_transport": "supported", "current_vision": "supported"})
    save(root, "responses", eid, {"status": "returned", "command": command, "result": accepted})
    pending = _wait(jobs, eid, "awaiting_grounding")["pending_grounding"]
    gid = pending["request_id"]
    payload = _found(pending)
    candidates = payload["candidates"]
    payload.update(status=status, selected_candidate_id=None, candidates=(
        [*candidates, {**candidates[0], "id": "second"}] if status == "ambiguous" else []))
    store.resolve(gid, payload)
    _wait(jobs, eid, "failed")
    assert s.runtime.tick(force=True)["status"] == "failed"
    control = {"kind": "agent_command_continue", "request": {"command_id": eid, "grounding_request_id": gid}}
    save(root, "commands", "continue", control)
    with pytest.raises(AgentCommandError, match="command_not_awaiting_grounding") as error:
        jobs.resume(eid, gid, "continue")
    save(root, "responses", "continue", {"status": "failed", "command": control,
        "error_type": type(error.value).__name__, "error": str(error.value), "automatic_retry_allowed": False})
    assert coordinator.calls == []
    return eid, gid


@pytest.mark.parametrize("status", ["absent", "ambiguous", "unsupported", "error"])
def test_late_rejected_continue_preserves_failed_plan_and_zero_input(tmp_path, monkeypatch, env, status):
    eid, _ = rejected_continue(tmp_path, monkeypatch, env, status)
    before = {path: path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()}
    commands = inspect(tmp_path)["commands"]
    assert commands["continue"] == {"kind": "agent_command_continue", "terminal_status": "not_dispatched",
                                    "action_executed": False, "referenced_command_id": eid}
    for name in (eid, "plan-start"):
        assert commands[name]["terminal_status"] == "failed" and commands[name]["action_executed"] is False
    assert before == {path: path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()}
    assert env[1].calls == []


@pytest.mark.parametrize("change", ["error", "retry", "response", "handoff", "claim", "unknown", "attempt",
                                     "partial", "pending", "receipt", "capture", "candidate", "original"])
def test_rejected_continue_needs_original_unclaimed_zero_input_proof(tmp_path, monkeypatch, env, change):
    eid, gid = rejected_continue(tmp_path, monkeypatch, env)
    reply = read_json_snapshot(tmp_path / "responses/continue.json")
    worker = read_json_snapshot(tmp_path / "agent-commands" / (eid + ".json"))
    grounding = read_json_snapshot(tmp_path / "grounding" / (gid + ".json"))
    if change == "error": reply["error"] = "command_unknown"
    if change == "retry": reply["automatic_retry_allowed"] = True
    if change == "response": reply["result"] = {"action_executed": True}
    if change == "handoff": worker["recognition_handoffs"][0]["request_id"] = "other"
    if change == "claim": grounding["execution_id"] = "continue"
    if change == "unknown": grounding["input_dispatched"] = None
    if change == "attempt": grounding["input_attempted"] = True
    if change == "partial": worker["progress"] = {"action_executed": True}
    if change == "pending": worker["dispatch_in_progress"] = True
    if change == "receipt": worker["last_execution"] = {"action_executed": True}
    if change == "capture": grounding["result"]["capture_id"] = "other"
    if change == "candidate": grounding["result"]["selected_candidate_id"] = "candidate"
    if change == "original": worker["action_executed"] = None
    save(tmp_path, "responses", "continue", reply)
    save(tmp_path, "agent-commands", eid, worker)
    save(tmp_path, "grounding", gid, grounding)
    with pytest.raises(ValueError, match="session_input_"):
        inspect(tmp_path)
    assert env[1].calls == []
