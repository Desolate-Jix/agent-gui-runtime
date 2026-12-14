"""Caller task obligations survive read-only status without becoming input proof."""
from copy import deepcopy

import pytest

from app.core.json_snapshot import read_json_snapshot, write_json_snapshot
from app.execution.task_plan_backend import TaskPlanBackend, _digest
from app.function_memory.automation_settings import set_learning_enabled
from app.function_memory.invocation import current_task_projection, invocation_path
from app.instant_receipt import compact_receipt
from tests.test_function_memory_authoring import original
from tests.test_function_memory_capability_runtime import complete
from tests.test_function_memory_invocation import CURRENT, begin_prepared, m, prepare


def invocation_scene(m, version):
    if version == "v1":
        value = m.service.catalog.get(m.binding["memory_id"])["definition"]
        value.pop("function_contract")
        value["schema_version"] = "function_memory.v1"
        saved = m.service.catalog.save(value, parent_revision_sha256=m.binding["revision_sha256"])
        m.binding["revision_sha256"] = saved["revision_sha256"]
        m.service.handle({"action": "review", **m.binding, "reason": "Reviewed the legacy fixed sequence"})
    request = prepare(m)
    if version == "v1":
        request.pop("prepared_context")
    prepared = m.service.handle(request)
    return prepared, begin_prepared(m, prepared)


@pytest.mark.parametrize("version", ["v1", "v2"])
def test_reopened_status_restores_current_task_and_checks_without_changing_trial_state(m, version):
    prepared, scene = invocation_scene(m, version)
    stored = scene.runtime.backend._load(scene.run_id)
    assert "current_task" not in stored and "business_verification" not in stored
    before = {path: path.read_bytes() for path in scene.session.rglob("*") if path.is_file()}
    set_learning_enabled(m.service.library_root, False)
    reopened = TaskPlanBackend(scene.session)
    restored = reopened.status(scene.run_id)
    assert restored["function_invocation"]["source_status"] == "bound"
    assert restored["current_task"] == CURRENT
    assert restored["business_verification"] == {
        "required": True, "responsible": "agent", "status": "not_performed_by_runtime",
        "checklist": CURRENT["business_checks"]}
    assert before == {path: path.read_bytes() for path in scene.session.rglob("*") if path.is_file()}
    runtime_status = scene.runtime.control({"action": "status", "run_id": scene.run_id}, "read-current-task")
    assert runtime_status["current_task"] == CURRENT
    if version == "v2":
        assert restored["function_outcome"]["business_verification"] == restored["business_verification"]
        assert restored["invocation_contract"]["return_to_agent"]["checklist"] != CURRENT["business_checks"]
    else:
        assert "function_outcome" not in restored
    assert reopened._load(scene.run_id) == stored
    assert all(path.read_bytes() == raw for path, raw in before.items())
    assert {path for path in scene.session.rglob("*") if path.is_file()} - set(before) == {
        scene.session / "task-plan-controls" / "read-current-task.json"}
    assert prepared["current_task"] == restored["current_task"]


@pytest.mark.parametrize("version", ["v1", "v2"])
@pytest.mark.parametrize("damage", ["missing", "invalid_json", "task_hash", "plan_hash", "memory", "revision", "mode", "start", "extra"])
def test_unavailable_current_task_source_is_explicit_and_never_returns_old_checks(m, version, damage):
    _, scene = invocation_scene(m, version)
    path = invocation_path(scene.session, scene.run_id)
    if damage == "missing":
        path.unlink()
    elif damage == "invalid_json":
        path.write_text("{", encoding="utf-8")
    else:
        record = read_json_snapshot(path)
        if damage == "task_hash":
            record["current_task"]["goal"] = "A substituted task"
        if damage == "plan_hash":
            record["plan_sha256"] = "0" * 64
        if damage == "memory":
            record["memory_id"] = "another-reviewed-function"
        if damage == "revision":
            record["revision_sha256"] = "0" * 64
        if damage == "mode":
            record["mode"] = "reuse"
        if damage == "start":
            record["start_request_id"] = "memory-intent-another-invocation"
        if damage == "extra":
            record["task_success"] = True
        write_json_snapshot(path, record)
    before = {item: item.read_bytes() for item in scene.session.rglob("*") if item.is_file()}
    status = TaskPlanBackend(scene.session).status(scene.run_id)
    assert status["status"] == "pending" and status["pending"] is not None
    assert status["function_invocation"]["source_status"] == "unavailable"
    assert status["current_task"] is None
    assert status["business_verification"]["status"] == "current_task_source_unavailable"
    assert status["business_verification"]["checklist"] == []
    if version == "v2":
        assert status["function_outcome"]["business_verification"] == status["business_verification"]
    assert before == {item: item.read_bytes() for item in scene.session.rglob("*") if item.is_file()}


@pytest.mark.parametrize("damage", ["session", "run", "state_plan_hash", "plan"])
def test_task_projection_requires_all_original_state_and_plan_bindings(m, damage):
    _, scene = invocation_scene(m, "v2")
    state = scene.runtime.backend._load(scene.run_id)
    plan = scene.runtime.backend._source(state)["plan"]
    if damage == "session":
        state["session_directory"] += "-other"
    elif damage == "run":
        state["run_id"] = "trial-" + "0" * 64
    elif damage == "state_plan_hash":
        state["plan_sha256"] = "0" * 64
    else:
        plan = deepcopy(plan)
        plan["title"] = "A substituted plan"
    result = current_task_projection(scene.session, state, plan)
    assert result["function_invocation"]["source_status"] == "unavailable"
    assert result["current_task"] is None


def test_completed_fixed_function_keeps_current_business_checks_pending_after_reopen(m):
    _, scene = invocation_scene(m, "v2")
    _, final = complete(scene)
    assert final["function_outcome"]["fixed_ui_sequence_completed"] is True
    assert final["business_verification"]["status"] == "not_performed_by_runtime"
    restored = TaskPlanBackend(scene.session).status(scene.run_id)
    assert restored["current_task"] == CURRENT
    assert restored["function_outcome"]["business_verification"]["checklist"] == CURRENT["business_checks"]
    assert restored["function_outcome"]["business_verification"]["status"] == "not_performed_by_runtime"


@pytest.mark.parametrize("version", ["v1", "v2"])
def test_rewritten_task_and_its_digest_cannot_substitute_trial_business_checks(m, version):
    prepared, scene = invocation_scene(m, version)
    _, done = complete(scene)
    enable = done["function_activation"]["enable_call"]["arguments"]["request"]
    path = invocation_path(scene.session, scene.run_id)
    record = read_json_snapshot(path)
    pin = prepared["start_call"]["command"]["request"]["function_invocation_sha256"]
    backend = TaskPlanBackend(scene.session)
    state = backend._load(scene.run_id)
    assert backend._source(state)["function_invocation_sha256"] == pin == _digest(record)
    record["current_task"]["business_checks"] = ["A different task's checklist"]
    record["current_task_sha256"] = _digest(record["current_task"])
    write_json_snapshot(path, record)
    restored = backend.status(scene.run_id)
    assert restored["status"] == "completed" and restored["history"] == done["history"]
    assert restored["function_invocation"]["source_status"] == "unavailable"
    assert restored["current_task"] is None and "function_activation" not in restored
    with pytest.raises(ValueError, match="validation_current_task_unavailable"):
        m.service.handle(enable)
    assert m.service.catalog.get(m.binding["memory_id"])["status"] == "reviewed"


def test_legacy_ordinary_plan_with_later_reserved_prefix_remains_readable(tmp_path):
    from tests.test_task_plan_contract import plan
    from tests.test_task_plan_runner import TARGET
    backend = TaskPlanBackend(tmp_path, owner_id="original-owner")
    old = backend.start(plan(count=1), TARGET, "memory-intent-ordinary")
    assert TaskPlanBackend(tmp_path).status(old["run_id"]) == old


def test_prepared_start_binding_survives_original_terminal_settlement(m):
    from tests.test_session_input_terminal import inspect, save
    prepared, scene = invocation_scene(m, "v2")
    command = prepared["start_call"]["command"]
    request_id = prepared["start_call"]["request_id"]
    save(scene.session, "commands", request_id, command)
    save(scene.session, "responses", request_id, {"status": "returned", "command": command, "result": scene.first})
    complete(scene)
    assert inspect(scene.session)["input_terminal_settlement_verified"] is True


def test_unreserved_legacy_status_does_not_read_or_project_an_unrelated_sidecar(m):
    _, scene = invocation_scene(m, "v2")
    state = scene.runtime.backend._load(scene.run_id)
    state["start_request_id"] = "explicit-manual-function"
    assert current_task_projection(scene.session, state, {}) == {}


@pytest.mark.parametrize("missing", [False, True])
def test_compact_review_receipt_preserves_current_task_source_and_business_obligation(m, missing):
    _, scene = invocation_scene(m, "v1")
    if missing:
        invocation_path(scene.session, scene.run_id).unlink()
    status = TaskPlanBackend(scene.session).status(scene.run_id)
    # The formatter accepts the existing pre-action packet independently of its
    # authenticated producer. A review wait must preserve the caller obligation.
    status["review_packet"] = {"schema": "pre_action_review_packet.v1", "run_id": scene.run_id}
    receipt = compact_receipt({"request_id": "read-status", "status": "returned", "result": status})
    assert receipt["result"]["current_task"] == (None if missing else CURRENT)
    assert receipt["result"]["function_invocation"]["source_status"] == ("unavailable" if missing else "bound")
    assert receipt["result"]["business_verification"] == status["business_verification"]
