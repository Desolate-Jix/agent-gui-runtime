"""Public capability calls retain the fixed-UI/business boundary through real runs."""
import asyncio
from copy import deepcopy
import json
from pathlib import Path
from types import MethodType, SimpleNamespace

import pytest

from app.core.instant_attachment_transport import InstantAttachmentTransport
from app.core.json_snapshot import read_json_snapshot, write_json_snapshot
from app.execution.task_plan_admission import TaskPlanRuntime
from app.execution.task_plan_backend import TaskPlanBackend
from app.function_memory.catalog import FunctionMemoryCatalog
from app.function_memory.service import FunctionMemoryService
from app.instant_mcp import InstantSession, build_server
from app.learning_memory.workflow_runtime import WorkflowRuntime
from tests.test_function_memory_service import definition, running as v1_running, complete as v1_complete, enable as v1_enable
from tests.test_function_memory_verification import complete_memory_original
from tests.test_image_verification import sample
from tests.test_task_plan_runner import TARGET


PREPARED = {"selected_range": "Sales!A1:D9", "data_description": "Agent selected this month's sales data"}


def contract():
    return {"function_id": "excel.insert_line_chart_from_selection",
        "agent_prepares": ["Choose the task's data and select its range before invocation"],
        "preparation": {"selected_range": {"type": "string", "required": True},
            "data_description": {"type": "string", "required": True}},
        "completion_scope": "fixed_ui_sequence",
        "return_to_agent": {"verification_required": True,
            "checklist": ["Check data source", "Check series and category labels against the user's task"]}}


def managed(tmp_path):
    host = InstantAttachmentTransport(Path(__file__).resolve().parents[1], tmp_path)
    host.image = MethodType(InstantSession.image, host)
    service = FunctionMemoryService(host)
    check, raw, _, _ = sample(tmp_path / "memory-library")
    value = definition(check, count=3)
    value.update(schema_version="function_memory.v2", function_contract=contract())
    value["plan"]["goal"] = "The fixed Insert → Line menu → standard 2D Line sequence is complete"
    for step, goal in zip(value["plan"]["steps"], ("Open Insert", "Open Line menu", "Choose standard 2D Line")):
        step["action"]["goal"] = goal
    saved = service.handle({"action": "save", "definition": value})["memory"]
    binding = {"memory_id": saved["memory_id"], "revision_sha256": saved["revision_sha256"]}
    service.handle({"action": "review", **binding, "reason": "Reviewed only the fixed menu sequence and UI condition"})
    return SimpleNamespace(host=host, service=service, binding=binding, raw=raw)


def compile_request(m, *, prepared=PREPARED, mode="trial"):
    return {"action": "compile", **m.binding, "inputs": {}, "mode": mode, "prepared_context": deepcopy(prepared)}


def begin(m, compiled):
    session = m.host.data_root / ("session-" + "e" * 32)
    session.mkdir(exist_ok=True)
    for name in ("commands", "responses", "captures", "agent-commands"):
        (session / name).mkdir(exist_ok=True)
    m.host.session = session
    co = SimpleNamespace(_memory_library_root=m.host.data_root / "memory-library", _decision_service=None)
    reviewed = WorkflowRuntime(session, co)
    runtime = TaskPlanRuntime(session, co, owner_id="capability-owner", target_identity=lambda: deepcopy(TARGET),
        reviewed_runtime=reviewed)
    first = runtime.control(compiled["start_command"]["request"], "capability-start")
    m.s = SimpleNamespace(runtime=runtime, co=co, session=session, first=first,
        run_id=first["run_id"], memory_raw=m.raw)
    return m.s


def complete(s):
    for _ in range(3):
        original = complete_memory_original(s)
        final = s.runtime.tick(force=True)
    return original, final


def call(server, name, arguments):
    async def run():
        result = await server.call_tool(name, arguments)
        assert not result.is_error, result.content
        return json.loads(result.content[0].text)
    return asyncio.run(run())


def test_public_compile_runtime_status_compact_original_image_and_enable_keep_the_contract(tmp_path):
    m = managed(tmp_path)
    server = build_server(m.host)
    listed = call(server, "instant_memory", {"request": {"action": "list"}})
    assert listed["memories"][0]["definition"]["function_contract"] == contract()
    compiled = call(server, "instant_memory", {"request": compile_request(m)})
    assert compiled["invocation_contract"]["prepared_context"] == PREPARED
    assert compiled["invocation_contract"]["preparation_verified"] is False
    s = begin(m, compiled)
    assert s.first["invocation_contract"] == compiled["invocation_contract"]
    assert s.first["function_outcome"]["fixed_ui_sequence_completed"] is False
    original, final = complete(s)
    assert final["status"] == final["runner_state"] == "completed"
    outcome = final["function_outcome"]
    assert outcome["status"] == "fixed_ui_sequence_completed" and outcome["fixed_ui_sequence_completed"] is True
    assert outcome["business_verification"] == {"required": True, "responsible": "agent",
        "status": "not_performed_by_runtime", "checklist": contract()["return_to_agent"]["checklist"]}
    assert outcome["preparation_verified"] is False and outcome["prepared_context"] == PREPARED
    assert "business_success" not in outcome
    evidence = outcome["evidence"]
    assert evidence["execution_request_id"] == original.command_id
    assert evidence["after"]["sha256"] == original.capture["sha256"]
    assert evidence["original_receipt"]["path"] == f"responses/{original.command_id}.json"
    assert m.host.image(**evidence["read_original_image"]["arguments"]) == m.raw
    write_json_snapshot(s.session / "report.json", {"phase": "ready", "task_plan_run": final})
    observed = call(server, "instant_status", {})["task_plan_run"]
    assert observed["invocation_contract"] == compiled["invocation_contract"]
    assert observed["function_outcome"] == outcome
    status_command = {"kind": "task_plan", "request": {"action": "status", "run_id": s.run_id}}
    write_json_snapshot(s.session / "commands" / "function-status.json", status_command)
    write_json_snapshot(s.session / "responses" / "function-status.json",
        {"status": "returned", "command": status_command, "result": final})
    compact = call(server, "instant_result", {"request_id": "function-status", "detail": "compact", "images": "none"})
    assert compact["result"]["function_outcome"] == outcome
    assert compact["result"]["invocation_contract"] == compiled["invocation_contract"]
    assert compact["task_effect_verified"] is None
    enabled = call(server, "instant_memory", {"request": {"action": "enable", **m.binding, "validation_run_id": s.run_id}})
    assert enabled["memory"]["status"] == "enabled"
    different = {"selected_range": "Other!G4:J19", "data_description": "Agent prepared a different dataset"}
    reused = call(server, "instant_memory", {"request": compile_request(m, prepared=different, mode="reuse")})
    assert reused["plan"]["steps"] == compiled["plan"]["steps"]
    assert reused["invocation_contract"]["prepared_context"] == different
    assert reused["plan"]["function_memory"]["prepared_context"] == different
    assert len(list(s.session.glob("commands/trial-exec-*.json"))) == 3
    persisted = read_json_snapshot(s.runtime.backend._path(s.run_id))
    assert "function_outcome" not in persisted and "invocation_contract" not in persisted


@pytest.mark.parametrize("prepared", [None, {}, {"selected_range": 42, "data_description": "data"},
    {"selected_range": "Sheet1!A1:B5", "data_description": "data", "business_success": True}])
def test_public_compile_rejects_missing_wrong_or_extra_preparation_before_input(tmp_path, prepared):
    m = managed(tmp_path)
    with pytest.raises(ValueError, match="prepared_context"):
        m.service.handle(compile_request(m, prepared=prepared))
    assert m.host.session is None and not list(tmp_path.glob("**/commands/*.json"))


@pytest.mark.parametrize("state", ["failure", "partial", "unknown", "review", "cancel"])
def test_real_noncompleted_runs_never_report_fixed_ui_or_business_success(tmp_path, state):
    m = managed(tmp_path)
    s = begin(m, m.service.handle(compile_request(m)))
    if state == "cancel":
        s.runtime.control({"action": "cancel", "run_id": s.run_id}, "cancel-capability")
    complete_memory_original(s, status=state if state in {"failure", "partial", "unknown"} else "success",
        matched=state != "review")
    snapshot = s.runtime.tick(force=True)
    assert snapshot["function_outcome"]["fixed_ui_sequence_completed"] is False
    assert snapshot["function_outcome"]["status"] != "fixed_ui_sequence_completed"
    assert snapshot["function_outcome"]["business_verification"]["required"] is True
    assert snapshot["invocation_contract"]["prepared_context"] == PREPARED
    assert snapshot["function_outcome"]["business_verification"]["status"] == "not_performed_by_runtime"
    assert len(list(s.session.glob("commands/*.json"))) == 1


def test_completed_run_with_missing_original_after_reports_not_completed(tmp_path):
    m = managed(tmp_path)
    s = begin(m, m.service.handle(compile_request(m)))
    original, _ = complete(s)
    original.after.unlink()
    snapshot = s.runtime.control({"action": "status", "run_id": s.run_id}, "missing-after-status")
    assert snapshot["status"] == "completed"
    assert snapshot["function_outcome"]["status"] == "not_completed"
    assert snapshot["function_outcome"]["fixed_ui_sequence_completed"] is False
    assert snapshot["function_outcome"]["evidence"]["status"] == "unavailable"


@pytest.mark.parametrize("field", ["prepared_context", "function_id", "digest"])
def test_preparation_and_contract_snapshot_cannot_be_rebound_after_admission(tmp_path, field):
    m = managed(tmp_path)
    s = begin(m, m.service.handle(compile_request(m)))
    state = s.runtime.backend.status(s.run_id)
    path = s.runtime.backend._source_path(state["plan_id"])
    source = read_json_snapshot(path)
    if field == "prepared_context":
        source["invocation_contract"]["prepared_context"]["selected_range"] = "Other!A1:B2"
    elif field == "function_id":
        source["invocation_contract"]["function_id"] = "excel.other_function"
    else:
        trial_path = s.runtime.backend._path(s.run_id)
        trial = read_json_snapshot(trial_path)
        trial["invocation_contract_sha256"] = "f" * 64
        write_json_snapshot(trial_path, trial)
    if field != "digest":
        write_json_snapshot(path, source)
    with pytest.raises(ValueError, match="function_contract_source|source_binding"):
        s.runtime.backend.status(s.run_id)


def test_disabled_history_remains_readable_without_reopening_the_catalog(tmp_path, monkeypatch):
    m = managed(tmp_path)
    s = begin(m, m.service.handle(compile_request(m)))
    _, final = complete(s)
    m.service.handle({"action": "disable", **m.binding})
    def no_catalog(*args, **kwargs):
        pytest.fail("read-only history must use its admitted contract snapshot")
    for name in ("compile", "get", "list"):
        monkeypatch.setattr(FunctionMemoryCatalog, name, no_catalog)
    for _ in range(2):
        snapshot = s.runtime.control({"action": "status", "run_id": s.run_id}, "disabled-history-status")
        assert snapshot["function_outcome"] == final["function_outcome"]
    reopened = TaskPlanBackend(s.session, function_memory_library_root=m.service.library_root)
    assert reopened.status(s.run_id)["invocation_contract"]["prepared_context"] == PREPARED


def test_v1_real_runtime_and_activation_keep_their_original_output(tmp_path):
    m = v1_running(tmp_path)
    assert "invocation_contract" not in m.compiled and "function_outcome" not in m.s.first
    v1_complete(m)
    snapshot = m.s.runtime.control({"action": "status", "run_id": m.s.run_id}, "v1-status")
    assert snapshot["status"] == "completed"
    assert "function_outcome" not in snapshot and "invocation_contract" not in snapshot
    assert v1_enable(m)["memory"]["status"] == "enabled"
