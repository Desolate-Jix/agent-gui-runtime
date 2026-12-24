"""Transport-independent status waiting. No desktop or external service."""
import asyncio
import json

import pytest

from app.core.worker_wait import WorkerMarker, wait_running
from app.instant_mcp import build_server, write_json
from tests.test_instant_run import session
from scripts.execution_client import ExecutionClient


def running(session):
    path = session._path("original", "agent-commands")
    path.parent.mkdir(exist_ok=True)
    row = dict(contract_version="agent_command.v1", status="running",
               command_id="original", cancel_requested=False)
    write_json(path, row)
    return path, row


@pytest.mark.parametrize("event", ["ready", "cancel", "changed", "immediate", "duplicate"])
def test_shared_status_wait_wakes_only_for_worker_transition(session, monkeypatch, event):
    path, worker = running(session)
    calls = []
    sleeps = []
    original = session.session
    if event == "duplicate":
        write_json(session._path("poll", "commands"), {})

    async def wake(seconds):
        sleeps.append(seconds)
        assert len(sleeps) <= 2 and seconds <= .025
        if len(sleeps) == 1:
            write_json(path, {**worker, "progress": {"phase": "more"}})
        elif event == "changed":
            session.session = original.parent / "replacement"
        elif event == "cancel":
            write_json(path, {**worker, "cancel_requested": True})
        else:
            write_json(path, {**worker, "status": "completed"})

    def submit(rid, command):
        calls.append((rid, command))
        return {"request_id": rid, "status": "pending"}

    def result(rid):
        # Deliberately different from the marker. Only the authoritative
        # receipt may supply an outcome, even if the marker says completed.
        return {"request_id": rid, "status": "returned", "result": {**worker, "status": "failed"}}

    monkeypatch.setattr(session, "submit", submit)
    monkeypatch.setattr(session, "result", result)
    monkeypatch.setattr("app.core.worker_wait.asyncio.sleep", wake)
    cmd = {"kind": "agent_command_status", "request": {"command_id": "original"}}
    response = asyncio.run(build_server(session).call_tool("instant_run",
        {"command": cmd, "request_id": "poll", "images": "none", "detail": "full",
         "wait_ms": 0 if event == "immediate" else 5000}))
    data = response.structured_content
    assert data == json.loads(response.content[0].text)
    assert len(sleeps) == (0 if event in ("immediate", "duplicate") else 2)
    if event == "changed":
        assert not calls and data["status"] == "result_unknown"
        return
    assert calls == [("poll", cmd)]
    assert data["result"]["status"] == "failed"
    assert all(n >= 0 for n in data["server_timing"].values())


def test_bad_identity_missing_marker_and_bad_snapshot_do_not_delay(session):
    path, worker = running(session)
    probe = WorkerMarker()
    for bad in (None, {}, "../original", "missing"):
        assert probe.read(session.session, bad) is None
    for raw in ("not json", json.dumps({**worker, "command_id": "another"}),
                json.dumps({**worker, "cancel_requested": True})):
        path.write_text(raw, encoding="utf-8")
        assert probe.read(session.session, "original")[1] != "running"


def test_cancel_status_wait_does_not_queue_or_change_original(session):
    path, _ = running(session)
    before = path.read_bytes()

    async def cancel():
        task = asyncio.create_task(wait_running(session, "poll", "original", float("inf")))
        await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(cancel())
    assert path.read_bytes() == before
    assert not session._path("poll", "commands").exists()


@pytest.mark.parametrize("state,check,summary", [
    ("completed", "matched", "read_back"), ("completed", "mismatch", "unverified"),
    ("running", "matched", "running"), ("cancelled", "matched", "cancelled")])
def test_shared_auto_progress_survives_client_projection(session, monkeypatch, state, check, summary):
    form = dict(contract_version="form_fill_v1", status="completed", text_navigation="auto",
        requested_fields=1, completed_fields=[0], fields=[{"index": 0, "kind": "text",
        "status": "completed", "text": "private", "check": {"status": check}}])
    receipt = {"request_id": "poll", "status": "returned", "result": {
        "contract_version": "agent_command.v1", "command_id": "original", "status": state, "result": form}}
    monkeypatch.setattr(session, "result", lambda rid: receipt)
    response = asyncio.run(build_server(session).call_tool("instant_result", {"request_id": "poll"}))
    projection = ExecutionClient._compact_response(response.structured_content)
    data = projection["text_batch_progress"]
    assert data["status"] == summary and data["command_id"] == "original"
    assert "private" not in json.dumps(data)
    assert data["task_effect_verified"] is None and not data["automatic_retry_allowed"]
    assert "text_batch_progress" not in receipt



@pytest.mark.parametrize("cause", ["closing", "dead"])
def test_old_marker_does_not_delay_closed_session(session, monkeypatch, cause):
    running(session)
    if cause == "closing":
        write_json(session.session / "closing.json", {})
    else:
        monkeypatch.setattr(session, "_host_alive", lambda: False)
    monkeypatch.setattr("app.core.worker_wait.asyncio.sleep", lambda _: pytest.fail("unexpected wait"))
    assert asyncio.run(wait_running(session, "poll", "original", float("inf")))


@pytest.mark.parametrize("other_visible", [False, True])
def test_mixed_form_does_not_claim_text_progress(other_visible):
    from app.execution.form_progress import summarize_text_batch
    fields = [dict(index=0, kind="text", status="completed", check={"status": "matched"})]
    if other_visible:
        fields.append(dict(index=1, kind="checkbox", status="completed"))
    form = dict(contract_version="form_fill_v1", text_navigation="auto", requested_fields=2,
                text_only=False, fields=fields, completed_fields=list(range(len(fields))))
    value = summarize_text_batch({"status": "returned", "result": {
        "contract_version": "agent_command.v1", "command_id": "batch", "status": "running", "progress": form}})
    assert "requested_fields" not in value and not value["completed_fields"]
