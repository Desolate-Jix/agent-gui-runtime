"""The public compact view should not resend a whole audit journal on every poll."""
from copy import deepcopy
from math import isfinite

import pytest

from app.instant_mcp import build_server
from app.instant_receipt import compact_receipt
from tests.test_function_memory_capability_runtime import call
from tests.test_instant_mcp_http import HarmlessSession


def _plan():
    return {
        "schema": "task_plan_trial.v1", "source_kind": "caller_plan",
        "run_id": "example", "status": "pending", "current_step_id": "zoom",
        "active_command_id": "click-2", "pending": {"execution_request_id": "click-2"},
        "wait": {"wait_id": "wait-2", "reason": "verification_required"},
        "review_packet": {"schema": "review_packet.v2", "execution_request_id": "click-2"},
        "caller_controls": {"review": {"request": {"run_id": "example", "step_id": "zoom"}}},
        "history": [{"step_id": "view", "execution_request_id": "click-1",
                     "verification_request_id": "review-1", "verdict": "success", "action_executed": True}],
        "prepare_requests": {"old": {"result": {"preview": {"action": {"goal": "open View"}}}}},
        "verification_requests": {"review-1": "digest-1"},
        "verification_results": {"review-1": {"verdict": "success", "evidence_refs": ["before", "after"]}},
        "function_invocation": {"mode": "trial"},
        "function_outcome": {"status": "verification_required", "business_checks": ["Check current zoom"]},
        "automatic_learning": {"status": "saved_for_trial"},
    }


def _check_projection(observed, original):
    for key in ("prepare_requests", "verification_requests", "verification_results"):
        assert key not in observed
    for key in original.keys() - {"prepare_requests", "verification_requests", "verification_results"}:
        assert observed[key] == original[key]


@pytest.mark.parametrize("tool", ["instant_start", "instant_status", "instant_stop"])
def test_default_mcp_poll_preserves_controls_and_explicit_full_audit(tmp_path, monkeypatch, tool):
    host = HarmlessSession(tmp_path)
    host.state.update(phase="ready", host_alive=True, cleanup_verified=False, task_plan_run=_plan())
    original = deepcopy(host.state)
    monkeypatch.setattr(host, "stop", host.status)
    server = build_server(host)
    compact = call(server, tool, {})
    _check_projection(compact["task_plan_run"], original["task_plan_run"])
    assert compact["full_status"] == {"tool": "instant_status", "arguments": {"detail": "full"}}
    full = call(server, "instant_status", {"detail": "full"})
    assert full["task_plan_run"] == original["task_plan_run"]
    assert "full_status" not in full
    assert host.state == original and not host.submissions


def test_compact_original_request_keeps_all_review_and_recovery_controls(tmp_path, monkeypatch):
    host = HarmlessSession(tmp_path)
    receipt = {"request_id": "receipt-2", "status": "returned", "operation_success_scope": "task_plan_control",
               "result": _plan()}
    original = deepcopy(receipt)
    monkeypatch.setattr(host, "_path", lambda *_: tmp_path / "receipt-2.json", raising=False)
    monkeypatch.setattr(host, "result", lambda _: receipt)
    server = build_server(host)
    compact = call(server, "instant_result", {"request_id": "receipt-2", "detail": "compact"})
    _check_projection(compact["result"], original["result"])
    full = call(server, "instant_result", compact["full_receipt"]["arguments"])
    # Timing belongs to each read, never to the original stored receipt.
    for response in (compact, full):
        timing = response["server_timing"]
        assert set(timing) == {"worker_wait_ms", "admission_ms", "receipt_wait_ms", "evidence_ms"}
        assert all(type(value) in (int, float) and isfinite(value) and value >= 0
                   for value in timing.values())
        assert timing["worker_wait_ms"] == timing["admission_ms"] == 0
    assert receipt == original
    assert full == {**original, "server_timing": full["server_timing"]}
    assert not host.submissions


@pytest.mark.parametrize("change", [{"schema": "other"}, {"source_kind": "other"}])
def test_unrelated_schemas_are_never_pruned(change):
    data = {**_plan(), **change}
    assert compact_receipt({"result": data})["result"] == data
