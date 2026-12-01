"""功能记忆经维护的任务队列恢复；不启动宿主或执行桌面输入。"""
from copy import deepcopy
import os
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import psutil
import pytest

from app.core.instant_attachment_transport import InstantAttachmentTransport
from app.core.json_snapshot import read_json_snapshot, write_json_snapshot
from app.execution.task_plan_admission import TaskPlanRuntime
from app.function_memory.service import FunctionMemoryService
from app.learning_memory.workflow_runtime import WorkflowRuntime
from tests.test_function_memory_service import definition
from tests.test_function_memory_verification import complete_memory_original
from tests.test_image_verification import sample
from tests.test_task_plan_runner import TARGET


OWNER = "run-journey-owner"
QUERY = "关闭前固定的查询词"


def _session(root):
    session = root / ("session-" + uuid4().hex)
    for directory in ("commands", "responses", "captures", "agent-commands"):
        (session / directory).mkdir(parents=True)
    identity = {"pid": os.getpid(), "created": psutil.Process().create_time()}
    write_json_snapshot(root / "latest-session.json", {
        "name": session.name, "host_identity": identity,
        "recognition_source": "agent_current", "delegate_profile": None, "api_profile": None})
    write_json_snapshot(session / "report.json", {
        "phase": "ready", "runner_pid": identity["pid"], "target": None,
        "learning_recording": {"status": "disabled", "recording_enabled": False}})
    return session, identity


def _attachment(root, session, identity):
    client = InstantAttachmentTransport(Path(__file__).resolve().parents[1], root,
        recognition_source="agent_current")
    client.session = session
    client.host_identity = identity
    return client


def _runtime(journey, *, owner=OWNER, library_root=None):
    co = SimpleNamespace(_memory_library_root=library_root or journey.service.library_root,
        _decision_service=None)
    reviewed = WorkflowRuntime(journey.session, co)
    return TaskPlanRuntime(journey.session, co, owner_id=owner,
        target_identity=lambda: deepcopy(TARGET), reviewed_runtime=reviewed)


@pytest.fixture
def journey(tmp_path):
    root = tmp_path / "managed-data"
    session, identity = _session(root)
    client = _attachment(root, session, identity)
    service = FunctionMemoryService(client)
    check, raw, _, _ = sample(service.library_root)
    value = definition(check)
    value["parameters"] = {"query": {"type": "string", "required": True}}
    value["plan"]["steps"][0]["action"] = {
        "kind": "input_sequence", "field_goal": "查询框",
        "text": {"source": "input", "name": "query"},
        "clear_existing": True, "submit_search": True}
    saved = service.handle({"action": "save", "definition": value})["memory"]
    binding = {"memory_id": saved["memory_id"], "revision_sha256": saved["revision_sha256"]}
    service.handle({"action": "review", **binding, "reason": "审核固定查询步骤和原图核验规则"})
    compiled = service.handle({"action": "compile", **binding,
        "inputs": {"query": QUERY}, "mode": "trial"})
    return SimpleNamespace(root=root, session=session, identity=identity, client=client,
        service=service, binding=binding, compiled=compiled, memory_raw=raw)


def _queue_snapshot(session):
    return {path.relative_to(session).as_posix(): path.read_bytes()
        for directory in ("commands", "responses") for path in (session / directory).glob("*.json")}


def _consume_start(journey, runtime, request_id="original-start"):
    command = read_json_snapshot(journey.session / "commands" / (request_id + ".json"))
    assert command == journey.compiled["start_command"]
    state = runtime.control(command["request"], request_id)
    write_json_snapshot(journey.session / "responses" / (request_id + ".json"),
        {"status": "returned", "command": command, "result": state})
    return state


def test_attachment_reopens_existing_session_without_owning_or_closing_host(journey):
    report = (journey.session / "report.json").read_bytes()
    pointer = (journey.root / "latest-session.json").read_bytes()
    reopened = _attachment(journey.root, journey.session, journey.identity)
    status = reopened.status()
    service = FunctionMemoryService(reopened)
    assert status["host_alive"] and status["session_directory"] == str(journey.session)
    assert service.handle({"action": "get", **journey.binding})["memory"]["status"] == "reviewed"
    assert service.handle({"action": "compile", **journey.binding,
        "inputs": {"query": QUERY}, "mode": "trial"}) == journey.compiled
    assert _queue_snapshot(journey.session) == {}
    assert (journey.session / "report.json").read_bytes() == report
    assert (journey.root / "latest-session.json").read_bytes() == pointer
    assert not (journey.session / "closing.json").exists()
    assert sorted(journey.root.glob("session-*")) == [journey.session]


def test_foreign_session_and_wrong_library_reject_before_input(journey, tmp_path):
    foreign, _ = _session(tmp_path / "foreign-data")
    journey.client.session = foreign
    with pytest.raises(ValueError, match="validation_session_outside_data_root"):
        journey.service.handle({"action": "enable", **journey.binding,
            "validation_run_id": "original-trial"})
    journey.client.session = journey.session
    runtime = _runtime(journey, library_root=foreign.parent / "memory-library")
    with pytest.raises(ValueError, match="function_memory_not_found"):
        runtime.control(journey.compiled["start_command"]["request"], "wrong-library-start")
    assert journey.client.status()["session_directory"] == str(journey.session)
    assert _queue_snapshot(journey.session) == _queue_snapshot(foreign) == {}
    assert not list(journey.session.glob("task-plans/trial-*.json"))
    rejection = read_json_snapshot(journey.session / "task-plan-controls" / "wrong-library-start.json")
    assert rejection["phase"] == "rejected_before_dispatch"
    assert rejection["input_dispatch_started"] is False


def test_current_session_other_owner_can_read_but_cannot_resume(journey):
    journey.client.submit("original-start", journey.compiled["start_command"])
    first = _consume_start(journey, _runtime(journey))
    report = {"phase": "ready", "task_plan_run": first}
    write_json_snapshot(journey.session / "report.json", report)
    original_queue = _queue_snapshot(journey.session)
    attached = _attachment(journey.root, journey.session, journey.identity)
    other = _runtime(journey, owner="different-owner")
    assert attached.status()["task_plan_run"]["run_id"] == first["run_id"]
    assert other.control({"action": "status", "run_id": first["run_id"]},
        "other-owner-status")["inputs"] == {"query": QUERY}
    with pytest.raises(ValueError, match="owner_mismatch"):
        other.control({"action": "continue", "run_id": first["run_id"],
            "wait_id": first["wait"]["wait_id"]}, "other-owner-continue")
    assert other.tick(force=True) is None
    assert _queue_snapshot(journey.session) == original_queue
    assert read_json_snapshot(journey.session / "report.json") == report


def test_pending_original_start_is_read_after_reopen_without_another_trial(journey):
    pending = journey.client.submit("original-start", journey.compiled["start_command"])
    assert pending["status"] == "pending"
    original_queue = _queue_snapshot(journey.session)
    reopened = _attachment(journey.root, journey.session, journey.identity)
    assert reopened.result("original-start")["status"] == "pending"
    assert _queue_snapshot(journey.session) == original_queue
    runtime = _runtime(journey)
    first = _consume_start(journey, runtime)
    runtime.stop()
    next_task = journey.service.handle({"action": "compile", **journey.binding,
        "inputs": {"query": "另一个任务的查询词"}, "mode": "trial"})
    assert next_task["plan"]["inputs"] != {"query": QUERY}
    original_queue = _queue_snapshot(journey.session)
    recovered = _runtime(journey)
    assert recovered.tick(force=True) is None
    state = recovered.control({"action": "status", "run_id": first["run_id"]}, "reopened-status")
    receipt = reopened.result("original-start")
    assert receipt["result"]["run_id"] == state["run_id"] == first["run_id"]
    assert state["inputs"] == {"query": QUERY}
    assert state["pending"]["suggested_command"]["request"]["text"] == QUERY
    assert state["active_command_id"] == first["active_command_id"]
    assert _queue_snapshot(journey.session) == original_queue
    assert len(list(journey.session.glob("task-plans/trial-*.json"))) == 1
    assert not (journey.session / "closing.json").exists()
    resumed = recovered.control({"action": "continue", "run_id": state["run_id"],
        "wait_id": state["wait"]["wait_id"]}, "continue-original")
    assert resumed["active_command_id"] == first["active_command_id"]
    assert _queue_snapshot(journey.session) == original_queue
    scene = SimpleNamespace(runtime=recovered, session=journey.session,
        run_id=state["run_id"], memory_raw=journey.memory_raw)
    original = complete_memory_original(scene)
    final = recovered.tick(force=True)
    assert final["status"] == "completed" and final["inputs"] == {"query": QUERY}
    assert final["history"][0]["execution_request_id"] == original.command_id == first["active_command_id"]
    assert len(list(journey.session.glob("task-plans/trial-*.json"))) == 1
    assert len(list(journey.session.glob("commands/*.json"))) == 2


def test_original_queue_result_stays_pinned_across_revision_and_runtime_reopen(journey):
    journey.client.submit("original-start", journey.compiled["start_command"])
    runtime = _runtime(journey)
    first = _consume_start(journey, runtime)
    scene = SimpleNamespace(runtime=runtime, session=journey.session,
        run_id=first["run_id"], memory_raw=journey.memory_raw)
    original = complete_memory_original(scene)
    final = runtime.tick(force=True)
    assert final["status"] == final["runner_state"] == "completed"
    assert final["history"][0]["execution_request_id"] == original.command_id
    assert final["history"][0]["judged_by"] == "function_memory"
    write_json_snapshot(journey.session / "report.json", {"phase": "ready", "task_plan_run": final})
    runtime.stop()

    value = journey.service.handle({"action": "get", **journey.binding})["memory"]["definition"]
    value["plan"]["steps"][0]["action"]["field_goal"] = "下一版本的查询框"
    newer = journey.service.handle({"action": "save", "definition": value,
        "parent_revision_sha256": journey.binding["revision_sha256"]})["memory"]
    assert newer["revision_sha256"] != journey.binding["revision_sha256"]
    assert newer["status"] == "draft"
    original_queue = _queue_snapshot(journey.session)

    attached = _attachment(journey.root, journey.session, journey.identity)
    recovered = _runtime(journey)
    state = recovered.control({"action": "status", "run_id": first["run_id"]}, "completed-status")
    assert recovered.tick(force=True) is None
    assert state["history"] == final["history"]
    assert state["inputs"] == {"query": QUERY}
    source = recovered.backend._source(recovered.backend.status(first["run_id"]))
    assert source["plan"] == journey.compiled["plan"]
    assert source["plan"]["function_memory"]["revision_sha256"] == journey.binding["revision_sha256"]
    assert attached.status()["task_plan_run"]["history"] == final["history"]
    receipt = attached.result(original.command_id)
    assert receipt["request_id"] == original.command_id and receipt["status"] == "returned"
    assert receipt["result"]["observation"]["capture"]["sha256"] == original.capture["sha256"]
    assert "command" not in receipt
    assert read_json_snapshot(journey.session / "responses" / (original.command_id + ".json"))[
        "command"] == original.pending["suggested_command"]
    assert _queue_snapshot(journey.session) == original_queue
    assert set(path.stem for path in (journey.session / "commands").glob("*.json")) == {
        "original-start", original.command_id}
    assert len(list(journey.session.glob("task-plans/trial-*.json"))) == 1
