"""Original package facts reach cards and the real shared-host input gate."""
from copy import deepcopy
from types import SimpleNamespace
import sys

import pytest

from app.core.json_snapshot import write_json_snapshot
from app.execution.task_plan_admission import TaskPlanRuntime
from app.function_memory.automation_settings import set_learning_enabled
from app.learning_memory.target_recipe import load_target_recipe
from app.learning_memory.workspace import MemoryWorkspace
from app.learning_memory.workflow_runtime import WorkflowRuntime
from tests.test_function_memory_authoring import original
from tests.test_function_memory_draft import sequence_request, service_for
from tests.test_function_invocation_admission import memory_target, plan_target, queued_inputs, start_function
from tests.test_task_plan_runner import TARGET


PACKAGE_A = {"application_user_model_id": "vendor.calculator_123!app", "package_family_name": "vendor.calculator_123",
    "process_id": 44, "process_create_time": 55.0}
PACKAGE_B = {"application_user_model_id": "vendor.notes_123!app", "package_family_name": "vendor.notes_123",
    "process_id": 66, "process_create_time": 77.0}


@pytest.fixture
def packaged(original, monkeypatch):
    base_application = {"executable_name": "applicationframehost.exe", "window_class": "ApplicationFrameWindow"}
    for frame in original[4].values():
        frame["application"] = deepcopy(base_application)
    for frame in (original[3]["result"]["capture"], original[3]["result"]["observation"]["capture"], original[3]["observation"]):
        frame["application"] = deepcopy(base_application)
    native = {"contract_version": "windows_native_identity_observation_v1", "provider": "windows_native_identity",
        "status": "observed", "target_window_handle": 11, "process_id": 22, "process_create_time": 33.0,
        "executable_path": "C:\\Windows\\System32\\ApplicationFrameHost.exe", "packaged_application": deepcopy(PACKAGE_A)}
    original[3]["result"]["target_identity"] = native
    write_json_snapshot(original[2], original[3])
    service = service_for(original)
    saved = service.handle({"action": "remember_sequence", **sequence_request(original, count=1)})["memory"]
    binding = {key: saved[key] for key in ("memory_id", "revision_sha256")}
    service.handle({"action": "review", **binding, "reason": "Reviewed the original same-window packaged application controls"})
    set_learning_enabled(service.library_root, True)
    session = original[0]
    (session / "commands").mkdir(exist_ok=True)
    service.session.status = lambda: {"target": deepcopy(TARGET)}
    current = {"package": deepcopy(PACKAGE_A)}
    # Only native OS leaves are replaced: prepare/start/claim execute their real
    # selected-window resolver, exact revision checks and input admission logic.
    monkeypatch.setitem(sys.modules, "win32process", SimpleNamespace(GetWindowThreadProcessId=lambda _handle: (1, 22)))
    monkeypatch.setattr("psutil.Process", lambda pid: SimpleNamespace(
        exe=lambda: "C:\\Windows\\System32\\ApplicationFrameHost.exe", create_time=lambda: 33.0))
    monkeypatch.setattr("app.learning_memory.memory_observation._window_class", lambda _handle: "ApplicationFrameWindow")
    monkeypatch.setattr("app.agent.packaged_application_identity.read_window_package",
        lambda _handle, _pid: deepcopy(current["package"]))
    application = {**base_application, **{key: PACKAGE_A[key] for key in ("application_user_model_id", "package_family_name")}}
    frame = {**deepcopy(original[4]["before"]), "application": application,
        "image_size": {"width": 80, "height": 60}}
    monkeypatch.setattr("app.learning_memory.memory_observation.capture_memory_observation",
        lambda *_args, **_kwargs: (deepcopy(frame), {}))
    coordinator = SimpleNamespace(_memory_library_root=service.library_root, _decision_service=None,
        _runtime_output_root=session / "runtime-output", _windows=lambda: SimpleNamespace(
            bind_window_by_handle=lambda _handle: SimpleNamespace(handle=11, process_id=22)))
    runtime = TaskPlanRuntime(session, coordinator, owner_id="packaged-admission-test",
        target_identity=lambda: deepcopy(TARGET), reviewed_runtime=WorkflowRuntime(session, coordinator))
    return SimpleNamespace(service=service, binding=binding, saved=saved, session=session,
        coordinator=coordinator, runtime=runtime, current=current, frame=frame, base_application=base_application)


def prepare_packaged(scene):
    return scene.service.handle({"action": "prepare", **scene.binding, "mode": "trial", "inputs": {},
        "start_request_id": "memory-intent-packaged-test", "application": deepcopy(scene.base_application),
        "prepared_context": {"selection_summary": "Current task data is ready"},
        "current_task": {"goal": "Open the selected calculator's menu", "business_checks": ["The selected calculator's current record is used"]}})


def test_native_original_package_is_preserved_in_revision_and_recipe_without_a_later_window_lookup(packaged):
    scene = packaged
    application = scene.saved["definition"]["application"]
    assert application["application_user_model_id"] == PACKAGE_A["application_user_model_id"]
    assert application["package_family_name"] == PACKAGE_A["package_family_name"]
    with MemoryWorkspace(scene.service.library_root) as library:
        recipe = load_target_recipe(library, scene.saved["definition"]["plan"]["steps"][0]["action"]["target_memory"])
    assert recipe["scope"]["application"] == application
    # Another current package cannot relabel the immutable original revision.
    scene.current["package"] = deepcopy(PACKAGE_B)
    assert scene.service.handle({"action": "get", **scene.binding})["memory"]["definition"]["application"] == application


def test_ordinary_caller_can_discover_and_prepare_without_knowing_the_package(packaged):
    scene = packaged
    discovery = scene.service.handle({"action": "discover", "application": scene.base_application})
    card, = discovery["cards"]
    assert card["eligibility"]["automatic_prepare"] is True
    prepared = prepare_packaged(scene)
    assert prepared["current_application"]["identity"]["application_user_model_id"] == PACKAGE_A["application_user_model_id"]
    assert queued_inputs(scene) == []
    started = start_function(scene, prepared)
    target, resolution = memory_target(scene, started)
    identity = plan_target(scene, target)
    target.before_dispatch(resolution["candidate"]["click_point"], identity=identity)
    assert target.input_claimed is True and len(queued_inputs(scene)) == 1


@pytest.mark.parametrize("stage", ["prepare", "start", "dispatch"])
@pytest.mark.parametrize("package", [PACKAGE_B, None])
def test_same_shared_executable_and_class_cannot_cross_package_or_missing_identity(packaged, stage, package):
    scene = packaged
    if stage != "prepare":
        prepared = prepare_packaged(scene)
    if stage == "dispatch":
        started = start_function(scene, prepared)
        target, resolution = memory_target(scene, started)
        identity = plan_target(scene, target)
    scene.current["package"] = deepcopy(package)
    with pytest.raises(ValueError, match="function_memory_invocation_application_changed"):
        if stage == "prepare":
            prepare_packaged(scene)
        elif stage == "start":
            start_function(scene, prepared)
        else:
            target.before_dispatch(resolution["candidate"]["click_point"], identity=identity)
    if stage == "dispatch":
        assert target.input_claimed is False and len(queued_inputs(scene)) == 1
    else:
        assert queued_inputs(scene) == []
    if stage == "prepare":
        assert not list((scene.session / "function-invocations").glob("*.json"))


def test_unproven_package_in_an_old_capture_cannot_be_promoted_to_verified_scope(original):
    for frame in (original[3]["result"]["capture"], original[3]["result"]["observation"]["capture"], original[3]["observation"]):
        frame["application"] = {"executable_name": "applicationframehost.exe",
            "application_user_model_id": PACKAGE_A["application_user_model_id"],
            "package_family_name": PACKAGE_A["package_family_name"]}
    write_json_snapshot(original[2], original[3])
    with pytest.raises(ValueError, match="function_memory_captured_package_unproven"):
        service_for(original).handle({"action": "remember_sequence", **sequence_request(original, count=1)})


@pytest.mark.parametrize("session", [SimpleNamespace(), SimpleNamespace(status=None),
    SimpleNamespace(status=lambda: None), SimpleNamespace(status=lambda: {"target": []}),
    SimpleNamespace(status=lambda: {"target": {"title": "No selected binding"}})])
def test_hand_composed_service_context_without_a_selected_target_has_an_actionable_error(session):
    from app.function_memory.invocation_admission import selected_application
    with pytest.raises(ValueError, match="function_memory_invocation_selected_target_required"):
        selected_application(session)


def test_package_change_between_start_validation_and_actual_queue_admission_creates_no_input(packaged, monkeypatch):
    scene = packaged
    prepared = prepare_packaged(scene)
    reads = []

    def package_changes_at_queue(_handle, _pid):
        reads.append(True)
        return deepcopy(PACKAGE_A if len(reads) == 1 else PACKAGE_B)

    monkeypatch.setattr("app.agent.packaged_application_identity.read_window_package", package_changes_at_queue)
    started = start_function(scene, prepared)
    assert started["wait"]["error"]["message"] == "function_memory_invocation_application_changed"
    assert len(reads) == 2 and queued_inputs(scene) == []
