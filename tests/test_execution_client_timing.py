"""Exercise the real client with a virtual clock and an in-process MCP stub."""
import asyncio
import json
from types import SimpleNamespace

import pytest

from scripts import learning_benchmark_client as benchmark
from scripts.execution_client import ExecutionClient


@pytest.fixture
def client(tmp_path, monkeypatch):
    values = SimpleNamespace(ms=0, requests=[], on_sleep=lambda: None)

    async def sleep(seconds):
        values.ms += max(1, round(seconds * 1000))
        values.on_sleep()

    monkeypatch.setattr(benchmark, "monotonic_ns", lambda: values.ms * 1_000_000)
    monkeypatch.setattr(benchmark, "monotonic", lambda: values.ms / 1000)
    monkeypatch.setattr(benchmark, "asyncio", SimpleNamespace(sleep=sleep, wait_for=asyncio.wait_for))

    async def call_tool(name, args):
        values.requests.append((name, args))
        values.ms += 10
        response = values.reply(name, args)
        return SimpleNamespace(content=[], structuredContent={"request_id": args["request_id"], **response})

    session = tmp_path / "data" / "session-test"
    values.snapshot = session / "agent-commands" / "original.json"
    values.snapshot.parent.mkdir(parents=True)
    values.api = ExecutionClient(root=tmp_path, data_root=session.parent, allow_actions=True)
    values.api._session = SimpleNamespace(call_tool=call_tool)
    values.api._status = {"session_directory": str(session)}
    return values


def control():
    return {"request_id": "continue-77", "command": {"kind": "agent_command_continue",
            "request": {"command_id": "original", "grounding_request_id": "image-77"}}}


def worker(status, **extra):
    return {"status": "returned", "command_wall_ms": 1.491, "result": {
        "contract_version": "agent_command.v1", "command_id": "original", "status": status, **extra}}


@pytest.mark.parametrize("detail", ["full", "compact"])
def test_continue_keeps_status_wall_distinct_from_worker_and_caller(client, detail):
    local = {"invocation_timings": {"total_ms": 2912.8},
             "local_step_timings": {"steps": [{"name": "post_action_observation", "elapsed_ms": 2041.3},
                                             {"name": "route_call", "elapsed_ms": 712.1},
                                             {"name": "untrusted-field", "elapsed_ms": "do not copy"}]}}
    final = worker("completed", last_execution={"receipt": local})
    responses = iter([worker("running"), {"status": "pending"}, final])

    def reply(tool, args):
        if tool == "instant_result":
            client.ms += 3117
        return next(responses)

    client.reply = reply
    result = asyncio.run(client.api.execute({**control(), "detail": detail}))
    assert result["command_id"] == "original" and result["original_request_id"] == "continue-77"
    assert [name for name, _ in client.requests] == ["instant_run", "instant_run", "instant_result"]
    status = client.requests[1][1]
    assert status["command"] == {"kind": "agent_command_status", "request": {"command_id": "original"}}
    assert status["request_id"] == client.requests[-1][1]["request_id"] == result["current_status_request_id"]
    assert result["command_wall_ms"] == 1.491
    assert result["client_timing"] == {
        "elapsed_ms": 3347, "mcp_calls": 3, "mcp_ms": 3147, "decode_ms": 0,
        "status_calls": 1, "status_ms": 10, "result_reads": 1, "result_read_ms": 3127,
        "poll_sleep_ms": 200, "last_command_wall_ms": 1.491, "last_invocation_ms": 2912.8,
        "last_route_ms": 712.1, "last_observation_ms": 2041.3}
    assert "client_timing" not in final
    assert "untrusted-field" not in json.dumps(result["client_timing"])


@pytest.mark.parametrize("managed,exists", [(True, True), (False, True), (True, False)])
def test_local_change_wakes_the_original_worker_but_never_approves_it(client, managed, exists):
    client.api.local_server = managed
    if exists:
        client.snapshot.write_bytes(b"state")

    def publish():
        if exists and client.ms >= 2120 and not getattr(client, "posted", False):
            # Even conflicting local bytes cannot be used as a result.
            client.snapshot.write_bytes(b'{"status":"completed"}')
            client.posted = True

    client.on_sleep = publish
    client.reply = lambda tool, args: worker("awaiting_pre_action_review" if client.ms >= 2120 else "running")
    result = asyncio.run(client.api.execute(control()))
    assert result["client_state"] == "review_required"
    t = result["client_timing"]
    assert t["last_invocation_ms"] is t["last_observation_ms"] is None
    assert t["mcp_calls"] == 1 + t["status_calls"] == len(client.requests)
    assert len({args["request_id"] for _, args in client.requests}) == len(client.requests)
    for tool, args in client.requests[1:]:
        assert tool == "instant_run"
        assert args["command"] == {"kind": "agent_command_status", "request": {"command_id": "original"}}
    if managed and exists:
        assert 1 < t["status_calls"] <= 6 and 2120 <= client.ms <= 2155
    else:
        assert t["status_calls"] >= 19


def test_live_field_progress_only_wakes_mcp_for_a_transition(client):
    client.api.local_server = True
    def publish():
        row = {"contract_version": "agent_command.v1", "command_id": "original",
               "status": "running" if client.ms < 1890 else "completed",
               "cancel_requested": False, "progress": {"index": client.ms}}
        client.snapshot.write_text(json.dumps(row))
    publish()
    client.on_sleep = publish
    # Even a terminal local file cannot overrule the server's actual response.
    client.reply = lambda *_: worker("awaiting_field_review" if client.ms >= 1890 else "running")
    result = asyncio.run(client.api.execute(control()))
    assert result["client_state"] == "review_required"
    assert result["client_timing"]["status_calls"] == 2
    assert 1890 <= client.ms <= 1930


def test_long_cold_worker_limits_duplicate_reads_and_wakes_on_publish(client):
    client.api.local_server = True
    client.snapshot.write_bytes(b"starting")

    def publish():
        if client.ms >= 12760 and not getattr(client, "posted", False):
            client.snapshot.write_bytes(b"changed")
            client.posted = True

    client.on_sleep = publish
    client.reply = lambda *_: worker("completed" if getattr(client, "posted", False) else "running")
    result = asyncio.run(client.api.execute(control()))
    assert result["client_state"] == "terminal"
    assert 4 <= result["client_timing"]["status_calls"] <= 6
    assert 12760 <= client.ms <= 12798
    assert len([1 for _, args in client.requests if args["command"]["kind"] == "agent_command_continue"]) == 1


def test_unmodified_snapshot_still_checks_status_and_preserves_pending_id(client):
    client.api.local_server = True
    client.snapshot.write_bytes(b"unchanged")
    client.reply = lambda tool, args: worker("running")
    result = asyncio.run(client.api.execute({**control(), "total_timeout": .8}))
    assert 2 <= result["client_timing"]["status_calls"] <= 8
    assert result["client_state"] == "pending" and result["no_replay"]
    assert result["command_id"] == "original"
    assert result["next"]["arguments"]["command"]["kind"] == "agent_command_status"
    assert result["client_timing"]["elapsed_ms"] == client.ms


def test_duplicate_id_counts_actual_read_and_resets_clock(client):
    message = {"request_id": "same", "command": {"kind": "discover"}}
    client.reply = lambda *_: {"status": "returned", "command_wall_ms": 4}

    async def scenario():
        first = await client.api.execute(message)
        duplicate = await client.api.execute(message)
        expired = await client.api.execute({**message, "total_timeout": 0})
        return first, duplicate, expired

    first, duplicate, expired = asyncio.run(scenario())
    assert [name for name, args in client.requests] == ["instant_run", "instant_result"]
    assert first["client_timing"]["result_reads"] == 0
    assert duplicate["client_timing"]["result_reads"] == 1
    assert duplicate["client_timing"]["elapsed_ms"] == first["client_timing"]["elapsed_ms"] == 10
    assert expired["client_state"] == "pending" and expired["no_replay"]
    assert expired["client_timing"]["mcp_calls"] == 0
    assert expired["client_timing"]["last_command_wall_ms"] is None


def test_failed_call_cannot_leave_clock_active(client):
    client.reply = lambda *_: worker("completed", command_id="wrong")

    async def scenario():
        with pytest.raises(ValueError, match="identity_mismatch"):
            await client.api.execute(control())
        assert benchmark._command_clock.get() is None

    asyncio.run(scenario())


def test_concurrent_reads_have_separate_counts(client):
    def reply(tool, args):
        if tool == "instant_run" and args["request_id"] == "read-two":
            return {"status": "pending"}
        return {"status": "returned"}

    client.reply = reply

    async def scenario():
        return await asyncio.gather(*(client.api.execute({"request_id": rid, "command": {"kind": "discover"}})
                                    for rid in ("read-one", "read-two")))

    first, second = asyncio.run(scenario())
    assert (first["client_timing"]["mcp_calls"], first["client_timing"]["result_reads"]) == (1, 0)
    assert (second["client_timing"]["mcp_calls"], second["client_timing"]["result_reads"]) == (2, 1)


def test_server_measurements_preserved_on_pending_read_and_partial_support(client):
    snapshot = dict(worker_wait_ms=2., admission_ms=1.5, receipt_wait_ms=4., evidence_ms=3.5)
    replies = iter([{"status": "pending", "server_timing": snapshot}, worker("running"),
                    {**worker("completed"), "server_timing": {**snapshot, "admission_ms": 0}}])
    client.reply = lambda n, args: next(replies)
    result = asyncio.run(client.api.execute(control()))
    totals = result["client_timing"]["server_totals"]
    assert totals == dict(worker_wait_ms=4., admission_ms=1.5, receipt_wait_ms=8., evidence_ms=7.,
                          measured_calls=2, unmeasured_calls=1)
    assert result["server_timing"]["worker_wait_ms"] == 2.


def test_followup_image_points_at_this_pending_step_and_not_later_batch_outcome():
    result = ExecutionClient._compact_response({"request_id": "status-two", "original_request_id": "resume-one",
        "command_id": "original", **worker("awaiting_grounding")})
    assert result["images"][0]["arguments"]["request_id"] == "status-two"
    assert result["command_id"] == "original"
