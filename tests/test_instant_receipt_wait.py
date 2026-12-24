"""Only fake owners and isolated queues. A read never submits or cancels input."""
import asyncio
import json
import os
from threading import Event

from mcp.server.mcpserver.exceptions import ToolError
import pytest

from app.core.instant_command_queue import CommandQueueBusy, enqueue_command
from app.instant_mcp import build_server, write_json
from tests.test_instant_run import completed, session
from tests.test_learning_benchmark_client import FakeSDK, ToolResult, client


def test_result_wait_reuses_one_snapshot_for_both_images(session, monkeypatch):
    _, frames = completed(session)
    response = session._path("one", "responses")
    saved = response.read_bytes()
    response.unlink()
    original = session.result
    probes = []

    async def scenario():
        server = build_server(session)
        pending = asyncio.Event()

        def read(request_id):
            receipt = original(request_id)
            probes.append((request_id, receipt["status"]))
            pending.set()
            return receipt

        monkeypatch.setattr(session, "result", read)
        monkeypatch.setattr(session, "submit", lambda *_: pytest.fail("no second submission"))
        monkeypatch.setattr(session, "status", lambda: pytest.fail("do not scan the session on each read"))
        task = asyncio.create_task(server.call_tool("instant_result", {
            "request_id": "one", "wait_ms": 2000, "images": "both", "detail": "compact"}))
        await asyncio.wait_for(pending.wait(), 1)
        response.write_bytes(saved)
        return await task

    result = asyncio.run(scenario())
    assert probes == [("one", "pending"), ("one", "returned")]
    value = json.loads(result.content[0].text)
    assert value["status"] == "returned" and value["receipt_detail"] == "compact"
    assert [row["sha256"] for row in value["image_delivery"]] == [frame["sha256"] for frame in frames]
    assert len(result.content) == 3 and response.read_bytes() == saved


def test_pending_timeout_preserves_partial_facts_and_never_opens_the_queue(session):
    server = build_server(session)
    command = {"kind": "capture"}
    session.submit("original", command)
    progress = session._path("original", "sequence-progress")
    progress.parent.mkdir()
    write_json(progress, {"completed_fields": [0], "phase": "typing", "action_executed": None})

    async def scenario():
        args = {"request_id": "original", "detail": "compact", "images": "after"}
        immediate = (await server.call_tool("instant_result", args)).structured_content
        assert immediate["status"] == "pending" and "wait_expired" not in immediate
        expired = (await server.call_tool("instant_result", {**args, "wait_ms": 1})).structured_content
        assert expired["status"] == "pending" and expired["wait_expired"]
        assert expired["command_cancelled"] is False and expired["automatic_retry_allowed"] is False
        assert expired["partial_execution"]["completed_fields"] == [0]
        assert expired["partial_execution"]["action_executed"] is None
        assert expired["next"] == {"tool": "instant_result", "arguments": {**args, "wait_ms": 1}}
        blocked = await server.call_tool("instant_submit", {"request_id": "different", "command": command})
        assert blocked.is_error and blocked.structured_content["error"]["code"] == "command_pending"
        session.process = None
        result = await server.call_tool("instant_result", expired["next"]["arguments"])
        assert result.structured_content["status"] == "result_unknown"
        assert result.structured_content["partial_execution"] == expired["partial_execution"]
        missing = await server.call_tool("instant_result", {"request_id": "never", "wait_ms": 2000})
        assert missing.structured_content["status"] == "not_found"

    asyncio.run(scenario())
    assert session.status()["pending_ids"] == ["original"]
    assert not (session.session / "closing.json").exists()


@pytest.mark.parametrize("event", ["cancel_wait", "replace_session"])
def test_cancel_or_change_owner_does_not_consume_a_different_receipt(session, monkeypatch, event):
    original_dir = session.session
    session.submit("original", {"kind": "capture"})
    original = session.result

    async def scenario():
        pending = asyncio.Event()

        def read(request_id):
            assert session.session == original_dir
            pending.set()
            return original(request_id)

        monkeypatch.setattr(session, "result", read)
        server = build_server(session)
        task = asyncio.create_task(server.call_tool("instant_result", {"request_id": "original", "wait_ms": 2000}))
        await asyncio.wait_for(pending.wait(), 1)
        if event == "cancel_wait":
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        else:
            session.session = original_dir.parent / "replacement"
            assert (await task).structured_content["status"] == "result_unknown"

    asyncio.run(scenario())
    assert [path.stem for path in (original_dir / "commands").glob("*.json")] == ["original"]
    assert not (original_dir / "closing.json").exists()
    assert not list((original_dir / "responses").iterdir())


@pytest.mark.skipif(os.name != "nt", reason="Windows directory notifications")
@pytest.mark.parametrize("event", ["publish", "exit", "missing", "cancel"])
def test_directory_watch_only_wakes_for_the_bound_file_and_releases_handle(session, monkeypatch, event):
    import win32file
    import win32event

    session.submit("original", {"kind": "capture"})
    original = session._path("original", "responses")
    ready, rearmed, released = Event(), Event(), Event()
    waits, probes = [], []
    wait = win32event.WaitForSingleObject
    rearm = win32file.FindNextChangeNotification
    close = win32file.FindCloseChangeNotification
    read = session.result

    def observe_wait(handle, milliseconds):
        waits.append(milliseconds)
        ready.set()
        return wait(handle, milliseconds)

    def next_change(handle):
        rearm(handle)
        rearmed.set()

    def release(handle):
        close(handle)
        released.set()

    def result(rid):
        value = read(rid)
        probes.append((rid, value["status"]))
        return value

    monkeypatch.setattr(win32event, "WaitForSingleObject", observe_wait)
    monkeypatch.setattr(win32file, "FindNextChangeNotification", next_change)
    monkeypatch.setattr(win32file, "FindCloseChangeNotification", release)
    monkeypatch.setattr(session, "result", result)

    async def scenario():
        server = build_server(session)
        task = asyncio.create_task(server.call_tool("instant_result", {
            "request_id": "original", "wait_ms": 4000}))
        assert await asyncio.to_thread(ready.wait, 1)
        write_json(original.with_name("unrelated.json"), {"status": "returned"})
        assert await asyncio.to_thread(rearmed.wait, 1)
        assert not task.done()
        if event == "publish":
            # Span multiple owner checks without repeatedly projecting the receipt.
            await asyncio.sleep(.23)
            write_json(original, {"status": "returned", "result": {"fixture": "same-id"}})
            value = (await asyncio.wait_for(task, 1)).structured_content
            assert value["result"]["fixture"] == "same-id"
        elif event == "exit":
            session.process = None
            assert (await asyncio.wait_for(task, 1)).structured_content["status"] == "result_unknown"
        elif event == "missing":
            session._path("original", "commands").unlink()
            assert (await asyncio.wait_for(task, 1)).structured_content["status"] == "not_found"
        else:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        assert await asyncio.to_thread(released.wait, 1)

    asyncio.run(scenario())
    assert probes == [("original", "pending")] + {
        "cancel": [], "publish": [("original", "returned")], "exit": [("original", "result_unknown")],
        "missing": [("original", "not_found")]}[event]
    assert waits and all(0 < wait <= 100 for wait in waits)
    assert [path.stem for path in (session.session / "commands").glob("*.json")] == (
        [] if event == "missing" else ["original"])


@pytest.mark.skipif(os.name != "nt", reason="Windows directory notifications")
@pytest.mark.parametrize("case", ["registration_race", "unsupported", "noisy"])
def test_notification_race_and_fallback_do_not_replace_input(session, monkeypatch, case):
    import win32file
    import win32event

    session.submit("queued", {"kind": "capture"})
    path = session._path("queued", "responses")
    armed, fallback = [], []
    register = win32file.FindFirstChangeNotification

    def start(*args):
        armed.append(args)
        if case == "unsupported":
            raise OSError("notifications unavailable")
        if case == "registration_race":
            write_json(path, {"status": "returned"})
        return register(*args)

    def noisy(*args):
        fallback.append("signal")
        assert len(fallback) <= 10
        return win32event.WAIT_OBJECT_0

    async def sleep(seconds):
        assert 0 < seconds <= .1
        fallback.append("sleep")
        write_json(path, {"status": "returned"})

    monkeypatch.setattr(win32file, "FindFirstChangeNotification", start)
    monkeypatch.setattr(win32event, "WaitForSingleObject", noisy)
    monkeypatch.setattr(win32file, "FindNextChangeNotification", lambda *_: None)
    monkeypatch.setattr(asyncio, "sleep", sleep)
    response = asyncio.run(build_server(session).call_tool("instant_result", {"request_id": "queued", "wait_ms": 2000}))
    assert response.structured_content["status"] == "returned" and len(armed) == 1
    if case == "registration_race":
        assert not fallback
    else:
        assert fallback[-1] == "sleep"
        assert ("signal" in fallback) == (case == "noisy")
    assert [p.stem for p in (session.session / "commands").glob("*.json")] == ["queued"]


@pytest.mark.parametrize("wait_ms", [-1, 120001, True, 1.5, "20", None])
def test_invalid_wait_does_not_touch_receipts(wait_ms):
    with pytest.raises(ToolError, match="wait_ms"):
        asyncio.run(build_server(None).call_tool("instant_result", {"request_id": "original", "wait_ms": wait_ms}))


def test_queue_scans_published_files_afresh_and_blocks_incomplete_responses(session):
    completed(session)
    session.submit("two", {"kind": "capture"})
    path = session._path("two", "responses")
    path.mkdir()
    path.with_suffix(".json.tmp").write_text("{}", encoding="utf-8")
    assert session.status()["pending_ids"] == ["two"]
    with pytest.raises(CommandQueueBusy) as blocked:
        enqueue_command(session.session, "three", {"kind": "capture"})
    assert blocked.value.pending_ids == ["two"]
    path.rmdir()
    write_json(path, {"status": "returned"})
    assert session.status()["pending_ids"] == []
    assert enqueue_command(session.session, "three", {"kind": "capture"})
    assert session.status()["pending_ids"] == ["three"]


@pytest.mark.parametrize("next_id", ["form", "unrelated"])
@pytest.mark.parametrize("seconds, budget", [(60, 45000), (30, 29900)])
def test_caller_adopts_only_matching_read_hint_without_forwarding_arguments(tmp_path, next_id, seconds, budget):
    sdk = FakeSDK()
    factory = sdk.client

    def hinted(*streams):
        session = factory(*streams)
        original = session.call_tool

        async def call(name, args):
            response = await original(name, args)
            if name == "instant_run":
                response.structuredContent["next"] = {"tool": "instant_result", "arguments": {
                    "request_id": next_id, "wait_ms": 1000, "images": "both", "command": {"kind": "capture"}}}
            return response
        session.call_tool = call
        return session

    sdk.client = hinted

    async def scenario():
        async with client(tmp_path, sdk, allow_actions=True) as opened:
            return await opened.run("form", {"kind": "form_fill", "request": {"fields": [
                {"kind": "text", "field_goal": "Example", "text": "Trial"}]}}, total_timeout=seconds)

    result = asyncio.run(scenario())
    assert result["status"] == "returned"
    assert [args["wait_ms"] for name, args in sdk.calls if name == "instant_run"] == [budget]
    expected = {"request_id": "form", "detail": "full", "images": "none"}
    if next_id == "form":
        expected["wait_ms"] = 1000
    assert [args for name, args in sdk.calls if name == "instant_result"] == [expected]


@pytest.mark.parametrize("route", ["original", "worker_status", "explicit_control"])
@pytest.mark.parametrize("status, expired, expected", [
    ("result_unknown", False, "result_unknown"),
    ("not_found", False, "result_unknown"),
    ("result_unknown", True, "pending"),
    ("returned", False, "terminal"),
])
def test_missing_outer_receipt_preserves_actual_id_and_stops(tmp_path, route, status, expired, expected):
    opened = client(tmp_path, FakeSDK(), allow_actions=True)
    calls = []
    command = {"kind": "step", "operation": "execute_recognition_plan", "request": {"goal": "Example"}}
    if route == "explicit_control":
        command = {"kind": "agent_command_continue", "request": {
            "command_id": "worker", "grounding_request_id": "grounding"}}

    async def call(tool, args):
        calls.append((tool, args))
        rid = args["request_id"]
        if route == "worker_status" and len(calls) == 1:
            return ToolResult(FakeSDK.agent_receipt(rid, rid, "running"))
        if route == "explicit_control" and len(calls) == 1:
            return ToolResult({"request_id": rid, "status": "pending"})
        if status == "returned" and route != "original":
            worker = "worker" if route == "explicit_control" else "original"
            return ToolResult(FakeSDK.agent_receipt(rid, worker, "completed"))
        value = {"request_id": rid, "status": status}
        if expired:
            value.update(wait_expired=True, command_cancelled=False)
        if status != "returned":
            value["partial_execution"] = {"completed_fields": [0], "action_executed": None}
        return ToolResult(value)

    opened._session = FakeSDK().client("read", "write")
    opened._session.call_tool = call
    result = asyncio.run(opened.run("original", command, total_timeout=2, images="after"))
    assert result["status"] == status and result["client_state"] == expected
    assert result["original_request_id"] == "original"
    assert calls[0][1]["command"] == command
    current = "original"
    if route == "worker_status":
        current = calls[1][1]["request_id"]
        assert current.startswith("agent-status-") and result["command_id"] == "original"
        assert calls[1][1]["command"] == {"kind": "agent_command_status", "request": {"command_id": "original"}}
    elif route == "explicit_control":
        assert result["command_id"] == "worker"
    assert [name for name, _ in calls] == {
        "original": ["instant_run"], "worker_status": ["instant_run", "instant_run"],
        "explicit_control": ["instant_run", "instant_result"]}[route]
    assert result["request_id"] == calls[-1][1]["request_id"] == current
    assert result["current_status_request_id"] == (None if route == "original" else current)
    if status == "returned":
        assert "next" not in result
    else:
        assert result["no_replay"] is True and result["automatic_retry_allowed"] is False
        assert "operation_succeeded" not in result and "action_executed" not in result
        assert result["partial_execution"] == {"completed_fields": [0], "action_executed": None}
        assert result["next"] == {"tool": "instant_result", "arguments": {
            "request_id": current, "detail": "full", "images": "after"}}
        assert result.get("wait_expired", False) is expired
        if expired:
            assert result["command_cancelled"] is False
