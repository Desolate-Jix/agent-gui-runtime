"""Prepared ordinary calls cross the real plan and final memory-input gates."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from app.execution.task_plan_admission import TaskPlanRuntime
from app.function_memory import invocation_admission
from app.function_memory.automation_settings import set_learning_enabled
from app.function_memory.invocation import invocation_path
from app.learning_memory.runtime_target import prepare_memory_grounding
from app.learning_memory.workflow_runtime import WorkflowRuntime
from tests.test_function_memory_authoring import original
from tests.test_function_memory_draft import sequence_request, service_for
from tests.test_task_plan_runner import TARGET


@pytest.fixture
def invocation(original, monkeypatch):
    """Real catalog, recipes, queue and runner; replace only native OS reads."""
    service = service_for(original)
    saved = service.handle({"action": "remember_sequence", **sequence_request(original, count=1)})["memory"]
    binding = {key: saved[key] for key in ("memory_id", "revision_sha256")}
    service.handle({"action": "review", **binding, "reason": "Reviewed the original fixed menu and current screenshot condition"})
    set_learning_enabled(service.library_root, True)
    session = original[0]
    (session / "commands").mkdir(exist_ok=True)
    native_application = {"executable_name": "RECORDS.EXE", "window_class": "RecordsWindow"}
    observations = []

    def actual_application(target):
        assert target == TARGET
        observations.append(deepcopy(target))
        return deepcopy(native_application)

    monkeypatch.setattr(invocation_admission, "_actual_application", actual_application)
    before = original[4]["before"]
    frame = {**deepcopy(before), "image_size": {"width": 80, "height": 60}}

    def capture(_coordinator, handle, pid, **_options):
        assert (handle, pid) == (TARGET["handle"], TARGET["process_id"])
        return deepcopy(frame), {}

    monkeypatch.setattr("app.learning_memory.memory_observation.capture_memory_observation", capture)
    manager = SimpleNamespace(bind_window_by_handle=lambda _handle: SimpleNamespace(handle=11, process_id=22))
    coordinator = SimpleNamespace(_memory_library_root=service.library_root, _decision_service=None,
        _runtime_output_root=session / "runtime-output", _windows=lambda: manager)
    runtime = TaskPlanRuntime(session, coordinator, owner_id="prepared-admission-test",
        target_identity=lambda: deepcopy(TARGET), reviewed_runtime=WorkflowRuntime(session, coordinator))
    return SimpleNamespace(service=service, binding=binding, session=session, runtime=runtime,
        coordinator=coordinator, native_application=native_application, observations=observations,
        frame=frame, prepared_context={"selection_summary": "The Agent selected this request's current data"})


def compile_function(scene):
    return scene.service.handle({"action": "compile", **scene.binding, "mode": "trial", "inputs": {},
        "prepared_context": scene.prepared_context})


def prepare_function(scene):
    return scene.service.handle({"action": "prepare", **scene.binding, "mode": "trial", "inputs": {},
        "start_request_id": "memory-intent-admission-test",
        "application": {"executable_name": "records.exe", "window_class": "RecordsWindow"},
        "current_task": {"goal": "Open the current record's fixed menu", "business_checks": ["The menu belongs to this record"]},
        "prepared_context": scene.prepared_context})


def start_function(scene, compiled, request_id=None):
    call = compiled.get("start_call") or {"command": compiled["start_command"], "request_id": request_id}
    return scene.runtime.control(call["command"]["request"], call["request_id"])


def memory_target(scene, started):
    pending = started["pending"]
    command = pending["suggested_command"]
    bindings = scene.runtime.function_memory_bindings(pending["execution_request_id"], command)
    action = bindings["action"]
    target, resolution = prepare_memory_grounding(scene.coordinator,
        request={"goal": action["goal"], "click_kind": action.get("click_kind", "single"),
                 "target_memory": action["target_memory"]},
        handle=TARGET["handle"], pid=TARGET["process_id"], memory_bindings=bindings)
    assert target is not None and resolution["status"] == "matched"
    return target, resolution


def plan_target(scene, target):
    identity = {"target_window_handle": TARGET["handle"], "process_id": TARGET["process_id"],
        "process_create_time": TARGET["process_create_time"]}
    plan = target.plan(image_path=scene.frame["image_path"], goal=target.goal, identity=identity)
    assert plan["execution_path"]["action_executed"] is False
    return identity


def queued_inputs(scene):
    return sorted(path.name for path in (scene.session / "commands").glob("trial-exec-*.json"))


def test_reserved_start_without_preparation_cannot_reach_the_real_input_queue(invocation):
    scene = invocation
    with pytest.raises(ValueError, match="function_memory_invocation_not_prepared"):
        start_function(scene, compile_function(scene), "memory-intent-never-prepared")
    assert queued_inputs(scene) == [] and scene.observations == []


def test_changed_prepared_plan_is_rejected_before_plan_creation_or_input(invocation):
    scene = invocation
    prepared = prepare_function(scene)
    changed = deepcopy(prepared)
    changed["start_call"]["command"]["request"]["plan"]["title"] = "A substituted plan"
    with pytest.raises(ValueError, match="function_memory_invocation_plan_changed"):
        start_function(scene, changed)
    assert queued_inputs(scene) == []
    assert not scene.runtime.backend._path(prepared["function_invocation"]["run_id"]).exists()


@pytest.mark.parametrize("when", ["before_start", "after_queue"])
def test_complete_replacement_of_current_task_record_revokes_the_prepared_input(invocation, when):
    from app.core.json_snapshot import read_json_snapshot, write_json_snapshot
    from app.execution.task_plan_backend import _digest
    scene = invocation
    prepared = prepare_function(scene)
    if when == "after_queue":
        started = start_function(scene, prepared)
    path = invocation_path(scene.session, prepared["function_invocation"]["run_id"])
    record = read_json_snapshot(path)
    record["current_task"]["business_checks"] = ["A different task"]
    record["current_task_sha256"] = _digest(record["current_task"])
    write_json_snapshot(path, record)
    with pytest.raises(ValueError, match="function_memory_invocation_changed"):
        if when == "before_start":
            start_function(scene, prepared)
        else:
            target, _ = memory_target(scene, started)
            plan_target(scene, target)
    assert len(queued_inputs(scene)) == (0 if when == "before_start" else 1)
    assert not list((scene.session / "responses").glob("trial-exec-*.json"))


def test_opt_out_between_prepare_and_start_prevents_any_queued_input(invocation):
    scene = invocation
    prepared = prepare_function(scene)
    set_learning_enabled(scene.service.library_root, False)
    with pytest.raises(ValueError, match="function_memory_automatic_learning_disabled"):
        start_function(scene, prepared)
    assert queued_inputs(scene) == [] and scene.observations == []


@pytest.mark.parametrize("changed", ["executable_name", "window_class"])
def test_prepared_start_checks_the_actual_application_before_enqueuing(invocation, changed):
    scene = invocation
    prepared = prepare_function(scene)
    scene.native_application[changed] = "foreign.exe" if changed == "executable_name" else "ForeignWindow"
    with pytest.raises(ValueError, match="function_memory_invocation_application_changed"):
        start_function(scene, prepared)
    assert queued_inputs(scene) == []
    assert scene.observations == [TARGET]


def test_same_application_prepared_call_reaches_original_memory_claim_path(invocation):
    scene = invocation
    prepared = prepare_function(scene)
    assert queued_inputs(scene) == [] and scene.observations == []
    started = start_function(scene, prepared)
    assert started["run_id"] == prepared["function_invocation"]["run_id"]
    target, resolution = memory_target(scene, started)
    identity = plan_target(scene, target)
    target.before_dispatch(resolution["candidate"]["click_point"], identity=identity)
    assert target.input_claimed is True
    assert len(queued_inputs(scene)) == 1
    # Native application facts were checked again by actual target admission,
    # planning and final input claim, beyond the original start check.
    assert len(scene.observations) >= 4


@pytest.mark.parametrize("revocation,error", [
    ("opt_out", "function_memory_automatic_learning_disabled"),
    ("delete_registration", "function_memory_invocation_changed"),
    ("foreign_application", "function_memory_invocation_application_changed"),
])
@pytest.mark.parametrize("stage", ["before_plan", "before_dispatch"])
def test_original_target_rechecks_preparation_at_plan_and_final_dispatch(invocation, revocation, error, stage):
    scene = invocation
    prepared = prepare_function(scene)
    started = start_function(scene, prepared)
    target, resolution = memory_target(scene, started)
    if stage == "before_dispatch":
        identity = plan_target(scene, target)
    if revocation == "opt_out":
        set_learning_enabled(scene.service.library_root, False)
    elif revocation == "delete_registration":
        invocation_path(scene.session, started["run_id"]).unlink()
    else:
        scene.native_application["executable_name"] = "foreign.exe"
    with pytest.raises(ValueError, match=error):
        if stage == "before_plan":
            plan_target(scene, target)
        else:
            target.before_dispatch(resolution["candidate"]["click_point"], identity=identity)
    assert target.input_claimed is False and len(queued_inputs(scene)) == 1
    assert not list((scene.session / "responses").glob("trial-exec-*.json"))


def test_deleted_registration_cannot_fall_back_to_manual_admission_after_start(invocation):
    scene = invocation
    started = start_function(scene, prepare_function(scene))
    invocation_path(scene.session, started["run_id"]).unlink()
    with pytest.raises(ValueError, match="function_memory_invocation_not_prepared"):
        memory_target(scene, started)
    assert len(queued_inputs(scene)) == 1
    assert not list((scene.session / "responses").glob("trial-exec-*.json"))


def test_unreserved_explicit_manual_function_keeps_its_original_opt_in_contract(invocation):
    scene = invocation
    compiled = compile_function(scene)
    set_learning_enabled(scene.service.library_root, False)
    scene.native_application["executable_name"] = "not-read-by-this-explicit-manual-route.exe"
    started = start_function(scene, compiled, "explicit-manual-function")
    target, resolution = memory_target(scene, started)
    identity = plan_target(scene, target)
    target.before_dispatch(resolution["candidate"]["click_point"], identity=identity)
    assert target.input_claimed is True and len(queued_inputs(scene)) == 1
    assert scene.observations == []
