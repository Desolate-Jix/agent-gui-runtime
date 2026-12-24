"""Caller protocol tests. Real plan cancellation uses test_task_plan_queue_settlement."""

import asyncio
from types import SimpleNamespace

import pytest

from scripts.session_cleanup import stop_and_wait


def scripted_call(*rows):
    calls = iter(rows)

    def call(tool, arguments):
        expected, reply = next(calls)
        assert tool == expected
        if tool == "instant_result":
            assert arguments == {"request_id": "original-cancel", "detail": "full", "images": "none"}
        else:
            assert not arguments
        return reply
    return call


WAIT = {"stop_requested": False, "task_plan_cancel_request_id": "original-cancel", "task_plan_stop_run_id": "r1"}
ALIVE = {"host_alive": True, "cleanup_verified": False, "pending_ids": []}
EXITED = {"host_alive": False, "cleanup_verified": True, "pending_ids": []}


def test_cancel_pending_receipt_uses_only_the_original_id():
    call = scripted_call(
        ("instant_stop", WAIT),
        ("instant_status", {**ALIVE, "pending_ids": ["original-cancel"]}),
        ("instant_status", ALIVE),
        ("instant_result", {"request_id": "original-cancel", "status": "pending"}),
        ("instant_status", ALIVE),
        ("instant_result", {"request_id": "original-cancel", "status": "returned",
                            "result": {"run_id": "r1", "status": "cancel_requested"}}),
        ("instant_stop", WAIT),
        ("instant_status", ALIVE),
        ("instant_stop", {"stop_requested": True}),
        ("instant_status", EXITED))
    result = stop_and_wait(call, timeout=1, interval=.001)
    assert result["stop_attempts"] == 3 and not result["host_alive"]
    assert result["task_plan_cancel_request_id"] == "original-cancel"


@pytest.mark.parametrize("bad_receipt", [
    {"request_id": "other", "status": "returned", "result": {"run_id": "r1"}},
    {"request_id": "original-cancel", "status": "returned", "result": {"run_id": "r2"}},
    {"request_id": "original-cancel", "status": "failed"},
    {"request_id": "original-cancel", "status": "result_unknown"},
])
def test_unresolved_or_mismatched_cancel_never_requests_close(bad_receipt):
    call = scripted_call(("instant_stop", WAIT), ("instant_status", ALIVE), ("instant_result", bad_receipt))
    with pytest.raises(ValueError, match="benchmark_plan_cancel_"):
        stop_and_wait(call)


@pytest.mark.parametrize("stop,final", [
    (WAIT, EXITED),
    ({"stop_requested": True}, {**EXITED, "pending_ids": ["input"]}),
    ({"stop_requested": True}, {**EXITED, "host_alive": True}),
    ({"stop_requested": True}, {"cleanup_verified": True}),
    ({"stop_requested": True}, {**EXITED, "cleanup_verified": False}),
])
def test_inconsistent_or_missing_cleanup_proof_is_not_success(stop, final):
    with pytest.raises(ValueError, match="cleanup"):
        stop_and_wait(scripted_call(("instant_stop", stop), ("instant_status", final)))


def test_cleanup_block_keeps_diagnostics_without_automatic_retry(monkeypatch):
    from scripts import session_cleanup
    from scripts.learning_benchmark_client import LearningBenchmarkClient
    state = {**ALIVE, "phase": "cleanup_pending", "cleanup_errors": ["worker_still_owned"]}
    send = scripted_call(("instant_stop", WAIT), ("instant_status", state), ("instant_status", state))
    now = 0
    monkeypatch.setattr(session_cleanup, "monotonic", lambda: now)

    async def invoke(tool, args):
        nonlocal now
        now += 1
        return send(tool, args)

    client = SimpleNamespace(_invoke=invoke, cleanup_timeout=3, poll_interval=.001)
    with pytest.raises(TimeoutError, match="benchmark_cleanup_not_verified"):
        asyncio.run(LearningBenchmarkClient._stop_and_wait(client))
    assert client._status == state
