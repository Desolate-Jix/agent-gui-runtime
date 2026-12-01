"""Public MCP handoff calls use original local evidence; no desktop dispatch."""
import asyncio
from copy import deepcopy

import pytest
from mcp.server.mcpserver.exceptions import UnexpectedToolError

from app.instant_mcp import build_server
from tests.test_function_memory_capability_runtime import call
from tests.test_function_memory_handoff import finished, choice, second_run, tree
from tests.test_function_memory_verification import complete_memory_original


def test_public_handoff_create_get_wait_next_and_replay_keep_original_run(finished):
    m = finished
    server = build_server(m.host)
    before = tree(m.s.session)
    source = call(server, "instant_memory", {"request": {
        "action": "handoff_create", "task_id": "public-task", "source_run_id": m.s.run_id,
        "allowed_next": [choice(m)]}})
    observed = call(server, "instant_memory", {"request": {
        "action": "handoff_get", "handoff_id": source["handoff_id"]}})
    assert observed == source
    wait = call(server, "instant_memory", {"request": {
        "action": "handoff_decide", "handoff_id": source["handoff_id"], "decision_id": "public-wait",
        "basis_sha256": source["basis_sha256"], "decision": "wait", "reason": "Need to inspect data labels"}})
    assert wait["status"] == "wait" and wait["input_executed"] is False
    request = {"action": "handoff_decide", "handoff_id": source["handoff_id"],
        "decision_id": "public-next", "basis_sha256": wait["handoff"]["basis_sha256"],
        "decision": "next", "reason": "Original output reviewed against the current task",
        "choice_id": "same-function"}
    ready = call(server, "instant_memory", {"request": request})
    assert ready["status"] == "next_ready" and ready["input_executed"] is False
    assert ready["start_command"] == ready["compiled"]["start_command"]
    assert call(server, "instant_memory", {"request": request}) == ready
    after = tree(m.s.session)
    assert {p: raw for p, raw in after.items() if not p.startswith("function-handoffs/")} == before
    assert ready["handoff"]["source_outcome"]["business_verification"]["status"] == "not_performed_by_runtime"


def test_public_handoff_unknown_result_rejects_next_without_new_input(finished):
    m = finished
    second_run(m)
    complete_memory_original(m.s, status="unknown")
    original = m.s.runtime.tick(force=True)
    server = build_server(m.host)
    source = call(server, "instant_memory", {"request": {
        "action": "handoff_create", "task_id": "unknown-task", "source_run_id": m.s.run_id,
        "allowed_next": [choice(m)]}})
    assert source["allowed_decisions"] == ["wait", "stop"]
    before = tree(m.s.session)
    with pytest.raises(UnexpectedToolError) as rejected:
        asyncio.run(server.call_tool("instant_memory", {"request": {
            "action": "handoff_decide", "handoff_id": source["handoff_id"], "decision_id": "invalid-next",
            "basis_sha256": source["basis_sha256"], "decision": "next", "choice_id": "same-function",
            "reason": "This must not approve unknown input"}}))
    assert str(rejected.value.__cause__) == "function_memory_handoff_next_not_ready"
    assert tree(m.s.session) == before
    assert m.s.runtime.control({"action": "status", "run_id": m.s.run_id}, "read-original") == deepcopy(original)
