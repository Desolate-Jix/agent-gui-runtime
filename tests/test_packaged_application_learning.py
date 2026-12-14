"""Offline shared-host evidence across ordinary clicks, recording and Studio."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from app.core.json_snapshot import read_json_snapshot, write_json_snapshot
from app.core.memory_grounding_target import MemoryGroundingTarget
from app.execution import local_direct_step
from app.function_memory import automatic_step
from app.function_memory.automatic_step import _current_application, settle_automatic_step
from app.function_memory.studio import FunctionStudio
from app.function_memory.teaching_proposal import propose_recorded_click
from tests.test_automatic_grounding_step import grounded
from tests.test_automatic_plan_packaged_application import HOST, PACKAGE_A, PACKAGE_B
from tests.test_automatic_standalone_step import standalone
from tests.test_function_memory_authoring import original
from tests.test_function_memory_image_editor import _edit, _save_original
from tests.test_function_memory_shared_capture_projection import CAPTURE_ID, preview, projected, shared
from tests.test_function_memory_teaching_proposal import recorded
from tests.test_function_studio_mixed_teaching import mixed_teaching_scene, record_mixed
from tests.test_function_studio_retake import RetakeSession, action, begin, choose
from tests.test_local_step_observation import observed, timed_scene
from tests.test_recorded_click import intent, setup_adapter


EXE = r"C:\Windows\System32\ApplicationFrameHost.exe"


def application(package):
    result = {"executable_name": HOST}
    if package:
        result.update({key: package[key] for key in ("application_user_model_id", "package_family_name")})
    return result


def set_package(receipt, package):
    fact = receipt["native_identity"]
    fact["executable_path"] = EXE
    if package:
        fact["packaged_application"] = deepcopy(package)
    else:
        fact.pop("packaged_application", None)
    for role in ("before", "after", "stability_witness"):
        if role in receipt:
            receipt[role]["application"] = application(package)


@pytest.fixture
def host_step(standalone, monkeypatch):
    state = standalone
    set_package(state.original, PACKAGE_A)
    # Restore the real standalone application check, mocking only its Windows reads.
    monkeypatch.setattr(automatic_step, "_current_application", _current_application)
    state.co._owner = SimpleNamespace(call=lambda read: read())
    manager = state.co._windows()
    manager.get_bound_window = lambda: SimpleNamespace(handle=11, process_id=22)
    state.co._windows = lambda: manager
    monkeypatch.setattr("app.agent.native_identity.WindowsNativeIdentityReader",
        lambda **_kw: SimpleNamespace(read_identity=lambda _h: deepcopy(state.original["native_identity"])))
    monkeypatch.setattr("app.learning_memory.memory_observation._window_class", lambda _h: "ApplicationFrameWindow")
    return state


def test_standalone_trials_and_reuse_follow_the_app_even_on_the_same_host_and_pixels(host_step):
    state = host_step
    first = state.run("original")
    assert first["status"] == "learned"
    assert state.catalog.get(first["memory_id"])["definition"]["application"] == application(PACKAGE_A)
    for request_id, status in (("trial", "enabled"), ("reuse", "reused")):
        outcome = state.run(request_id)
        assert outcome["status"] == status and outcome["memory_id"] == first["memory_id"]
        assert state.calls[-1]["memory_target"].input_claimed
    set_package(state.original, PACKAGE_B)
    other = state.run("other")
    assert other["status"] == "learned" and other["memory_id"] != first["memory_id"]
    assert "memory_target" not in state.calls[-1]
    set_package(state.original, None)
    assert state.run("missing")["status"] == "needs_review"
    assert "memory_target" not in state.calls[-1] and len(state.catalog.list()) == 2


def test_legacy_host_only_memory_is_never_selected_for_another_app(host_step, monkeypatch):
    state = host_step
    set_package(state.original, None)
    with monkeypatch.context() as old:
        old.setattr(automatic_step, "_unproven_host", lambda _app: False)
        legacy = state.run("legacy")
    assert legacy["status"] == "learned"
    set_package(state.original, PACKAGE_B)
    assert state.run("fresh")["status"] == "learned"
    assert "memory_target" not in state.calls[-1]
    assert state.catalog.get(legacy["memory_id"])["status"] == "reviewed"


def test_changed_resolution_cannot_enable_a_same_host_trial(host_step):
    learned = host_step.run("original")

    def swap(result):
        other = {**PACKAGE_A, "application_user_model_id": PACKAGE_A["package_family_name"] + "!another"}
        result["memory_resolution"]["frame"]["application"] = application(other)

    outcome = host_step.run("trial", damage=swap)
    assert outcome["status"] == "needs_review"
    assert host_step.catalog.get(learned["memory_id"])["status"] == "reviewed"
    assert len(host_step.calls) == 2


def test_standalone_switch_between_planning_and_dispatch_cannot_claim_input(host_step, monkeypatch):
    state = host_step
    assert state.run("original")["status"] == "learned"
    dispatch = MemoryGroundingTarget.before_dispatch

    def switch_app(target, point, *, identity):
        set_package(state.original, PACKAGE_B)
        dispatch(target, point, identity=identity)

    monkeypatch.setattr(MemoryGroundingTarget, "before_dispatch", switch_app)
    with pytest.raises(ValueError, match="automatic_application_changed"):
        state.run("trial")
    assert not state.calls[-1]["memory_target"].input_claimed


@pytest.mark.parametrize("package", [None, PACKAGE_A])
def test_grounding_learning_and_archived_preview_use_the_original_native_package(grounded, package):
    response = read_json_snapshot(grounded.response_path)
    handoff = read_json_snapshot(grounded.grounding_path)
    result = response["result"]
    result["target_identity"]["executable_path"] = EXE
    if package:
        result["target_identity"]["packaged_application"] = deepcopy(package)
    for frame in (result["capture"], result["observation"]["capture"], response["observation"], handoff["capture"]):
        frame["application"] = application(None)
    handoff["execution_result"] = deepcopy(result)
    write_json_snapshot(grounded.response_path, response)
    write_json_snapshot(grounded.grounding_path, handoff)
    outcome = settle_automatic_step(grounded.session, grounded.root, "public-click")
    if package is None:
        assert outcome["status"] == "needs_review" and grounded.catalog.list() == []
        assert outcome["reason"] == "function_memory_captured_package_unproven"
    else:
        assert outcome["status"] == "learned", outcome
        definition = grounded.catalog.get(outcome["memory_id"])["definition"]
        assert definition["application"] == application(package)
        assert preview(grounded.root, definition)["status"] == "matched"
    assert len(grounded.calls) == 1


@pytest.mark.parametrize("changed_at", [None, "after_dispatch", "during_capture"])
def test_local_observation_rejects_another_app_without_retry(timed_scene, monkeypatch, changed_at):
    co, state, _, _ = timed_scene
    source = local_direct_step.WindowsNativeIdentityReader()

    def read(handle):
        fact = source.read_identity(handle)
        switched = ((changed_at == "after_dispatch" and "route" in state.events)
                    or (changed_at == "during_capture" and state.events.count("capture") == 2))
        fact.update(executable_path=EXE, packaged_application=deepcopy(PACKAGE_B if switched else PACKAGE_A))
        return fact

    monkeypatch.setattr(local_direct_step, "WindowsNativeIdentityReader", lambda **_kw: SimpleNamespace(read_identity=read))
    result = observed(co)
    assert result["observation"]["status"] == ("unavailable" if changed_at else "captured")
    assert result["automatic_retry_allowed"] is False and state.events.count("route") == 1


@pytest.mark.parametrize("change_at, package", [(None, PACKAGE_A), (1, None), (2, PACKAGE_B), (3, None), (3, PACKAGE_B)])
def test_recording_checks_every_sample_before_using_it_for_stability(setup_adapter, change_at, package):
    co, clock, capture, controller, adapter, recorder = setup_adapter
    co.fact.update(executable_path=EXE, packaged_application=deepcopy(PACKAGE_A))
    adapter.target()

    def sample(*args, **kwargs):
        frame = capture(*args, **kwargs)
        frame["application"] = application(package if change_at and len(capture.calls) >= change_at else PACKAGE_A)
        return frame

    adapter._capture = sample
    row = adapter.record(recorder, intent(clock))
    assert len(controller.calls) == (0 if change_at == 1 else 1)
    if not change_at:
        assert row["status"] == "recorded" and row["after"]["application"] == application(PACKAGE_A)
    elif change_at == 1:
        assert row["status"] == "not_recorded"
    else:
        assert row["status"] == "incomplete" and row["action_executed"] is True
        assert row.get("observation_settled") is not True


@pytest.mark.parametrize("frame_package", [PACKAGE_A, PACKAGE_B, None])
def test_shared_capture_recovery_checks_the_original_package(shared, frame_package):
    result = shared[3]["result"]
    result["target_identity"].update(executable_path=EXE, packaged_application=deepcopy(PACKAGE_A))
    result["memory_resolution"]["frame"]["application"] = application(frame_package)
    assert projected(shared)["before"].get("capture_id") == (CAPTURE_ID if frame_package == PACKAGE_A else None)


@pytest.mark.parametrize("host_on_after", [False, True])
def test_archived_editor_uses_native_scope_even_without_application_on_capture(shared, host_on_after):
    _, root, path, response, _, _ = shared
    result = response["result"]
    result["target_identity"].update(executable_path=EXE, packaged_application=deepcopy(PACKAGE_A))
    result["memory_resolution"]["frame"]["application"] = application(PACKAGE_A)
    if host_on_after:
        result["observation"]["capture"]["application"] = application(None)
        response["observation"]["application"] = application(None)
    write_json_snapshot(path, response)
    _, entry, _ = _save_original(shared)
    edited = _edit(root, entry)
    assert edited["definition"]["application"] == application(PACKAGE_A)
    assert edited["preview"]["target_resolution"]["status"] == "matched"
    assert edited["preview"]["can_authorize_input"] is False


def test_studio_teaching_retake_and_save_keep_the_recorded_package(recorded, tmp_path):
    session, _, receipt, *_ = recorded
    set_package(receipt, PACKAGE_A)
    (session / "responses").mkdir()
    studio = FunctionStudio(tmp_path, tmp_path)
    studio.action({"action": "new_draft", "title": "Open tools", "goal": "Tools are visible"})
    host = studio.session = RetakeSession(session, receipt)
    action(studio, "start_recording")
    host.event("first")
    studio.state()
    step, = action(studio, "stop_recording")["draft"]["steps"]
    assert step["teaching"]["status"] == "suggested"
    assert studio._build()[0]["application"] == application(PACKAGE_A)
    begin(studio)
    host.event("replacement")
    action(studio, "stop_recording")
    changed = choose(studio, "replacement")
    assert changed["draft"]["steps"][0]["source"]["event_id"] == "replacement"
    assert studio._runtime_combination(studio.draft["steps"])[step["step_id"]]["application"] == application(PACKAGE_A)


def test_studio_refuses_conflicting_frame_and_native_applications(recorded, tmp_path):
    session, path, receipt, *_ = recorded
    set_package(receipt, PACKAGE_A)
    receipt["after"]["application"] = application(PACKAGE_B)
    write_json_snapshot(path, receipt)
    assert propose_recorded_click(session, "recording-one", "click-one")["status"] == "needs_review"
    studio = FunctionStudio(tmp_path, tmp_path)
    with pytest.raises(ValueError, match="studio_retake_candidate_frame_changed"):
        studio._demonstration_candidate(session, "recording-one", "click-one", expected_mode="single")


@pytest.mark.parametrize("changed_witness", [False, True])
def test_observed_input_teaching_checks_the_stability_witness(mixed_teaching_scene, changed_witness):
    studio, host, _ = mixed_teaching_scene
    set_package(host.template, PACKAGE_A)
    if changed_witness:
        host.template["stability_witness"]["application"] = application(PACKAGE_B)
    record_mixed(mixed_teaching_scene, ("button", {}))
    step, = action(studio, "stop_recording")["draft"]["steps"]
    if changed_witness:
        assert step["teaching"]["status"] == "needs_review"
    else:
        assert step["teaching"]["status"] == "suggested"
        assert studio._build()[0]["application"] == application(PACKAGE_A)
