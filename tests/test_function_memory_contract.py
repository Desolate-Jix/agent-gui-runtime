"""Catalog admission, public transport and original-ticket memory boundaries.

All frames and receipts are synthetic. No desktop, model or API is contacted.
"""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from app.core.json_snapshot import read_json_snapshot, write_json_snapshot
from app.execution.task_plan_backend import TaskPlanBackend
from app.execution.task_plan_contract import validate_task_plan
from app.instant_mcp import InstantCommand
from tests.test_function_memory_grounding import _command
from tests.test_function_memory_authoring import original as authoring_original
from tests.test_function_memory_verification import runtime_scene, complete_memory_original
from tests.test_point_visibility_no_dispatch import visibility_route
from tests.test_task_plan_pre_dispatch_review import binding, reject


REFERENCE = {"recipe_id": "target-recipe-" + "a" * 64,
             "interface_key": "table", "state_key": "ready"}


def _plan(s):
    state = s.runtime.backend.status(s.run_id)
    return s.runtime.backend._source(state)["plan"]


def _disable(s):
    memory = _plan(s)["function_memory"]
    s.catalog.disable(memory["memory_id"], memory["revision_sha256"])


@pytest.mark.parametrize("kind", ["click", "input_sequence"])
def test_memory_targets_and_image_rules_roundtrip_through_public_task_plan_commands(tmp_path, kind):
    source = _command(REFERENCE, kind=kind)["action_review"]["plan"]
    source = validate_task_plan(source)
    outer = {"kind": "task_plan", "request": {"action": "start", "plan": source}}
    assert InstantCommand.model_validate(outer).command() == outer
    backend = TaskPlanBackend(tmp_path, owner_id="synthetic-owner")
    state = {"run_id": "trial-" + "b" * 64, "inputs": source["inputs"], "step_attempts": {}}
    command = backend._bound_command(state, source["steps"][0], source={"plan": source})
    assert InstantCommand.model_validate(command).command() == command
    assert command["request"]["target_memory"] == REFERENCE
    assert command["action_review"]["plan"]["function_memory"] == source["function_memory"]
    assert command["action_review"]["plan"]["steps"][0]["verification"]["image_check"] == (
        source["steps"][0]["verification"]["image_check"])
    assert command.get("field_evidence_mode") != "visual"
    source["steps"][0]["action"]["target_memory"]["state_key"] = "changed-outside"
    assert command["request"]["target_memory"] == REFERENCE


@pytest.mark.parametrize("version", ["task_plan.v1", "task_plan.v2", "task_plan.v3"])
@pytest.mark.parametrize("memory_field", ["target_memory", "image_check"])
def test_ordinary_plans_still_reject_memory_target_or_image_verification(version, memory_field):
    source = _command(REFERENCE)["action_review"]["plan"]
    source.pop("function_memory")
    source["schema_version"] = version
    if version != "task_plan.v3":
        source.pop("goal")
        source.pop("completion")
    if memory_field == "target_memory":
        source["steps"][0]["verification"] = {"kind": "agent_judgment"}
        if version == "task_plan.v3":
            source["completion"]["verification"] = {"kind": "agent_judgment",
                "decision_condition": "The table is visible."}
    else:
        source["steps"][0]["action"].pop("target_memory")
    with pytest.raises(ValueError):
        validate_task_plan(source)
    with pytest.raises(ValueError):
        InstantCommand.model_validate({"kind": "task_plan", "request": {"action": "start", "plan": source}}).command()


@pytest.mark.parametrize("change", ["approved_flag", "extra_binding", "bad_mode", "bad_revision", "old_version"])
def test_structural_binding_cannot_add_caller_approval_or_unversioned_authority(change):
    source = _command(REFERENCE)["action_review"]["plan"]
    if change == "approved_flag":
        source["approved"] = True
    elif change == "extra_binding":
        source["function_memory"]["approved"] = True
    elif change == "bad_mode":
        source["function_memory"]["mode"] = "approved"
    elif change == "bad_revision":
        source["function_memory"]["revision_sha256"] = "A" * 64
    else:
        source["schema_version"] = "task_plan.v2"
        source.pop("goal")
        source.pop("completion")
    with pytest.raises(ValueError):
        validate_task_plan(source)


@pytest.mark.parametrize("change", ["unknown_memory", "unknown_revision", "reuse_unenabled", "title", "goal",
                                   "action", "rule", "completion", "inputs"])
def test_structurally_valid_forgery_cannot_inherit_reviewed_catalog_authority(tmp_path, monkeypatch, change):
    s = runtime_scene(tmp_path, monkeypatch, count=1)
    original = _plan(s)
    changed = deepcopy(original)
    if change == "unknown_memory":
        changed["function_memory"]["memory_id"] = "foreign-memory"
    elif change == "unknown_revision":
        changed["function_memory"]["revision_sha256"] = "f" * 64
    elif change == "reuse_unenabled":
        changed["function_memory"]["mode"] = "reuse"
    elif change in {"title", "goal"}:
        changed[change] = "A caller replacement"
    elif change == "action":
        changed["steps"][0]["action"]["goal"] = "Other button"
    elif change == "rule":
        changed["steps"][0]["verification"]["image_check"]["threshold"] = .99
    elif change == "completion":
        changed["completion"]["verification"]["image_check"]["threshold"] = .99
    else:
        changed["inputs"]["injected"] = "not a declared parameter"
    validate_task_plan(changed)
    command_files = {path.name: path.read_bytes() for path in (s.session / "commands").glob("*.json")}
    with pytest.raises((ValueError, OSError)):
        s.runtime.backend.validate_function_memory_plan(changed)
    assert {path.name: path.read_bytes() for path in (s.session / "commands").glob("*.json")} == command_files
    assert _plan(s) == original


def test_live_memory_bindings_are_independent_and_use_the_original_pending_command(tmp_path, monkeypatch):
    s = runtime_scene(tmp_path, monkeypatch, count=1)
    pending = s.runtime.backend.status(s.run_id)["pending"]
    command = pending["suggested_command"]
    result = s.runtime.function_memory_bindings(pending["execution_request_id"], command)
    assert result["run_id"] == s.run_id
    assert result["step_id"] == pending["step_id"]
    assert result["execution_request_id"] == pending["execution_request_id"]
    assert result["action"] == _plan(s)["steps"][0]["action"]
    assert result["inputs"] == _plan(s)["inputs"] and result["outputs"] == {}
    result["action"]["goal"] = "external mutation"
    assert s.runtime.function_memory_bindings(pending["execution_request_id"], command)["action"]["goal"] == "Open details"


@pytest.mark.parametrize("change", ["eid", "run", "step", "attempt", "plan", "command", "extra_target", "queued_original"])
def test_memory_bindings_reject_foreign_context_or_command_identity(tmp_path, monkeypatch, change):
    s = runtime_scene(tmp_path, monkeypatch, count=1)
    pending = s.runtime.backend.status(s.run_id)["pending"]
    execution_id = pending["execution_request_id"]
    command = deepcopy(pending["suggested_command"])
    if change == "eid":
        execution_id = "foreign-execution"
    elif change == "run":
        command["action_review"]["run_id"] = "trial-" + "e" * 64
    elif change == "step":
        command["action_review"]["step_id"] = "foreign-step"
    elif change == "attempt":
        command["action_review"]["attempt_id"] = "foreign-execution"
    elif change == "plan":
        command["action_review"]["plan"]["goal"] = "Unreviewed purpose"
    elif change == "command":
        command["request"]["goal"] = "Another action"
    elif change == "extra_target":
        command["request"]["target_memory"] = deepcopy(REFERENCE)
    else:
        replaced = deepcopy(command)
        replaced["request"]["goal"] = "Disk command drift"
        write_json_snapshot(s.session / "commands" / (execution_id + ".json"), replaced)
    with pytest.raises(ValueError, match="function_memory_(ticket_invalid|command_mismatch)"):
        s.runtime.function_memory_bindings(execution_id, command)


def test_disabled_memory_rejects_pending_business_input_but_original_status_stays_readable(tmp_path, monkeypatch):
    s = runtime_scene(tmp_path, monkeypatch, count=1)
    pending = s.runtime.backend.status(s.run_id)["pending"]
    original = read_json_snapshot(s.session / "commands" / (pending["execution_request_id"] + ".json"))
    _disable(s)
    with pytest.raises(ValueError, match="function_memory_disabled"):
        s.runtime.admit(pending["execution_request_id"], pending["suggested_command"])
    with pytest.raises(ValueError, match="function_memory_ticket_invalid"):
        s.runtime.function_memory_bindings(pending["execution_request_id"], pending["suggested_command"])
    status = s.runtime.control({"action": "status", "run_id": s.run_id}, "read-disabled-original")
    assert status["pending"]["execution_request_id"] == pending["execution_request_id"]
    assert read_json_snapshot(s.session / "commands" / (pending["execution_request_id"] + ".json")) == original
    assert len(list((s.session / "commands").glob("*.json"))) == 1


def test_completed_memory_history_remains_readable_after_disabling_its_revision(tmp_path, monkeypatch):
    s = runtime_scene(tmp_path, monkeypatch, count=1)
    complete_memory_original(s)
    completed = s.runtime.tick(force=True)
    assert completed["runner_state"] == "completed"
    _disable(s)
    reopened = s.runtime.control({"action": "status", "run_id": s.run_id}, "read-completed-disabled")
    assert reopened["history"] == completed["history"]
    assert reopened["runner_state"] == "completed"
    assert len(list((s.session / "commands").glob("*.json"))) == 1


def test_disabling_between_steps_settles_original_effect_without_enqueuing_the_suffix(tmp_path, monkeypatch):
    s = runtime_scene(tmp_path, monkeypatch, count=2)
    original = complete_memory_original(s)
    _disable(s)
    waiting = s.runtime.tick(force=True)
    assert len(waiting["history"]) == 1
    assert waiting["history"][0]["execution_request_id"] == original.command_id
    assert waiting["history"][0]["judged_by"] == "function_memory"
    assert waiting["runner_state"] != "completed"
    assert "function_memory_disabled" in waiting["wait"]["error"]["message"]
    assert len(list((s.session / "commands").glob("*.json"))) == 1


def test_disabled_revision_revokes_an_existing_recovery_permit_without_consuming_it(
        tmp_path, monkeypatch, visibility_route):
    target = {"handle": 321, "process_id": 12, "process_create_time": 123.5}
    monkeypatch.setattr("tests.test_task_plan_runner.TARGET", target)
    s = runtime_scene(tmp_path, monkeypatch, count=1)
    reject(s, SimpleNamespace(route=visibility_route))
    waiting = s.runtime.tick(force=True)
    assert waiting["review_packet"]["reason"] == "blocked_before_dispatch"
    command = {"kind": "step", "operation": "execute_recognition_plan",
        "request": {"goal": "Dismiss the harmless synthetic popup", "click_kind": "single"}}
    request = {"action": "recover", **binding(waiting), "recovery_request_id": "memory-recovery-click", "command": command}
    permit = s.runtime.backend.permit_recovery(s.run_id, "memory-recovery-control", request)
    _disable(s)
    with pytest.raises(ValueError, match="function_memory_disabled"):
        s.runtime.admit(permit["recovery_request_id"], permit["command"])
    readable = s.runtime.backend.status(s.run_id)
    assert readable["intervention_recovery"]["recovery_request_id"] == permit["recovery_request_id"]
    assert readable["intervention_recovery"].get("admitted", False) is False
    assert not (s.session / "commands" / (permit["recovery_request_id"] + ".json")).exists()


@pytest.mark.parametrize("failure", ["unreviewed_revision", "missing_target_recipe"])
def test_new_start_rejects_catalog_or_template_before_input_capability_and_creates_no_trial(tmp_path, failure):
    from app.execution.task_plan_admission import TaskPlanRuntime
    from app.learning_memory.workflow_runtime import WorkflowRuntime
    from tests.test_function_memory_service import management
    from tests.test_task_plan_runner import TARGET
    managed = management(tmp_path)
    definition = managed.service.handle({"action": "get", **managed.binding})["memory"]["definition"]
    definition["title"] += " new revision"
    if failure == "missing_target_recipe":
        definition["plan"]["steps"][0]["action"]["target_memory"] = deepcopy(REFERENCE)
    saved = managed.service.handle({"action": "save", "definition": definition,
        "parent_revision_sha256": managed.binding["revision_sha256"]})["memory"]
    binding = {"memory_id": saved["memory_id"], "revision_sha256": saved["revision_sha256"]}
    if failure == "missing_target_recipe":
        managed.service.handle({"action": "review", **binding, "reason": "Reviewed synthetic missing-template plan."})
        plan = managed.service.handle({"action": "compile", **binding, "inputs": {}, "mode": "trial"})["plan"]
        expected_error = "target_recipe_file_invalid"
    else:
        # Structural validity is not permission to execute an unreviewed revision.
        plan = {**definition["plan"], "inputs": {}, "function_memory": {
            "schema_version": "function_memory_binding.v1", **binding, "mode": "trial"}}
        expected_error = "function_memory_review_required"
    validate_task_plan(plan)
    session = tmp_path / "session-before-dispatch"
    session.mkdir()
    for folder in ("commands", "responses", "agent-commands"):
        (session / folder).mkdir()
    coordinator = SimpleNamespace(_memory_library_root=tmp_path / "memory-library", _decision_service=None)
    runtime = TaskPlanRuntime(session, coordinator, owner_id="pre-dispatch-test",
        target_identity=lambda: deepcopy(TARGET), reviewed_runtime=WorkflowRuntime(session, coordinator))
    request = {"action": "start", "plan": plan}
    request_id = "rejected-memory-start"
    with pytest.raises(ValueError, match=expected_error) as caught:
        runtime.control(request, request_id)
    record = read_json_snapshot(session / "task-plan-controls" / (request_id + ".json"))
    assert record["phase"] == "rejected_before_dispatch"
    assert record["input_dispatch_started"] is False
    proof = caught.value.task_plan_control_rejection.value
    assert proof["input_attempted"] is False and proof["action_executed"] is False
    assert not list(session.glob("task-plans/trial-*.json"))
    assert not list(session.glob("task-plan-runners/*.json"))
    assert not list(session.glob("commands/*.json"))
    assert runtime.runner._active_run() is None


def test_missing_imported_target_png_rejects_before_dispatch_without_creating_trial(authoring_original):
    from app.execution.task_plan_admission import TaskPlanRuntime
    from app.function_memory.service import FunctionMemoryService
    from app.learning_memory.workflow_runtime import WorkflowRuntime
    from tests.test_task_plan_runner import TARGET
    session, _, receipt, _, _, proposal = authoring_original
    service = FunctionMemoryService(SimpleNamespace(data_root=session.parent, session=session))
    candidate = service.handle({"action": "propose_step", **proposal})
    original_receipt = receipt.read_bytes()
    definition = {"schema_version": "function_memory.v1", "memory_id": "missing-imported-template",
        "title": "Missing target PNG", "application": candidate["application"], "parameters": {},
        "plan": {"schema_version": "task_plan.v3", "title": "Open record", "goal": "Original record visible.",
            "steps": [candidate["step"]], "completion": {"step_id": candidate["step"]["step_id"],
                "verification": deepcopy(candidate["step"]["verification"])}}}
    saved = service.handle({"action": "save", "definition": definition})["memory"]
    binding = {"memory_id": saved["memory_id"], "revision_sha256": saved["revision_sha256"]}
    service.handle({"action": "review", **binding, "reason": "Reviewed original target and image before file removal."})
    request = service.handle({"action": "compile", **binding, "inputs": {}, "mode": "trial"})["start_command"]["request"]
    recipe_id = candidate["step"]["action"]["target_memory"]["recipe_id"]
    assert (service.library_root / "desktop-review" / "target-recipes" / (recipe_id + ".json")).is_file()
    target_png = service.library_root / "desktop-review" / "control-templates" / (candidate["templates"]["target"]["png_sha256"] + ".png")
    target_png.unlink()
    coordinator = SimpleNamespace(_memory_library_root=service.library_root, _decision_service=None)
    runtime = TaskPlanRuntime(session, coordinator, owner_id="missing-template-test",
        target_identity=lambda: deepcopy(TARGET), reviewed_runtime=WorkflowRuntime(session, coordinator))
    with pytest.raises(FileNotFoundError):
        runtime.control(request, "missing-template-start")
    record = read_json_snapshot(session / "task-plan-controls" / "missing-template-start.json")
    assert record["phase"] == "rejected_before_dispatch" and record["input_dispatch_started"] is False
    assert not list(session.glob("task-plans/trial-*.json"))
    assert not list(session.glob("task-plan-runners/*.json"))
    assert not list(session.glob("commands/*.json"))
    assert receipt.read_bytes() == original_receipt


@pytest.mark.parametrize("completed", [False, True])
def test_repeated_original_start_remains_idempotent_after_revision_is_disabled(tmp_path, monkeypatch, completed):
    s = runtime_scene(tmp_path, monkeypatch, count=1)
    original_plan = _plan(s)
    if completed:
        complete_memory_original(s)
        original = s.runtime.tick(force=True)
        assert original["runner_state"] == "completed"
    else:
        original = s.first
    before_commands = {path.name: path.read_bytes() for path in (s.session / "commands").glob("*.json")}
    before_trials = {path.name: path.read_bytes() for path in (s.session / "task-plans").glob("*.json")}
    _disable(s)
    repeated = s.runtime.control({"action": "start", "plan": original_plan}, "plan-start")
    assert repeated["run_id"] == original["run_id"] == s.run_id
    assert repeated["runner_state"] == original["runner_state"]
    assert repeated["history"] == original["history"]
    assert repeated["pending"] == original["pending"]
    assert _plan(s) == original_plan
    assert {path.name: path.read_bytes() for path in (s.session / "commands").glob("*.json")} == before_commands
    assert {path.name: path.read_bytes() for path in (s.session / "task-plans").glob("*.json")} == before_trials
    record = read_json_snapshot(s.session / "task-plan-controls" / "plan-start.json")
    assert record["phase"] == "returned"
    if not completed:
        pending = repeated["pending"]
        with pytest.raises(ValueError, match="function_memory_disabled"):
            s.runtime.admit(pending["execution_request_id"], pending["suggested_command"])
