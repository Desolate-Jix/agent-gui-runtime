"""Virtual deadlines and real image matching; native capture/input are replaced."""
from copy import deepcopy
from hashlib import sha256

import numpy as np
from PIL import Image
import pytest

from app.function_memory.observation import (
    MemoryObservationError, memory_result_observation_context, observe_memory_result,
)
from tests.test_function_memory_grounding import _command, _capability
from tests.test_image_verification import sample
from tests.test_local_step_timings import timed_scene
from tests.test_memory_grounding_execution import memory_scene, _target


class Clock:
    def __init__(self):
        self.now = 0.0
        self.waits = []
        self.cancelled = False

    def monotonic(self):
        return self.now

    def wait(self, seconds):
        self.waits.append(seconds)
        self.now = round(self.now + seconds, 9)
        return self.cancelled


def _scene(tmp_path, *, ready_at=0, completion_at=None, capture_duration=0):
    check, _raw, pixels, frame = sample(tmp_path)
    check["search_roi"] = deepcopy(check["template_bbox"])
    reference = {"recipe_id": "target-recipe-" + "a" * 64,
        "interface_key": "table", "state_key": "ready"}
    command = _command(reference)
    plan = command["action_review"]["plan"]
    plan["steps"][0]["verification"] = {"kind": "agent_judgment", "image_check": deepcopy(check)}
    plan["completion"]["verification"] = deepcopy(plan["steps"][0]["verification"])
    if completion_at is not None:
        goal_check = deepcopy(check)
        goal_check["template_bbox"] = goal_check["search_roi"] = [45, 35, 20, 20]
        plan["completion"]["verification"] = {"kind": "agent_judgment", "image_check": goal_check}
    capability = _capability(command)
    report = {"contract_version": "local_direct_step_v1", "phase": "returned", "operation": "execute_recognition_plan",
        "request": deepcopy(command["request"]), "capture": {"image_path": "original-before-never-read"},
        "target_identity": {"target_window_handle": 1, "process_id": 2, "process_create_time": 3.0},
        "response": {"success": True, "data": {"execution_path": {"action_executed": True}}}}
    clock = Clock()
    captures = []

    def capture():
        captures.append(clock.now)
        clock.now = round(clock.now + capture_duration, 9)
        current = pixels.copy()
        if ready_at is None or clock.now < ready_at:
            current[:] = 0
        elif completion_at is not None and clock.now < completion_at:
            current[35:55, 45:65] = 0
        path = tmp_path / ("after-" + str(len(captures)) + ".png")
        Image.fromarray(current).save(path)
        return {**deepcopy(frame), "capture_id": "fresh-after-" + str(len(captures)),
            "image_path": str(path), "sha256": sha256(path.read_bytes()).hexdigest()}

    def run(**kwargs):
        return observe_memory_result(capability, report, capture, library_root=tmp_path, timeout_ms=2000,
            cancelled=lambda: clock.cancelled, wait=clock.wait, clock=clock.monotonic, **kwargs)

    return capability, report, capture, clock, captures, run


def test_current_expected_image_ends_observation_without_fixed_wait(tmp_path):
    _cap, report, _capture, clock, captures, run = _scene(tmp_path)
    before = deepcopy(report["capture"])
    after, observed = run()
    assert observed["status"] == "condition_met"
    assert captures == [0] and clock.waits == []
    assert observed["fixed_render_wait_ms"] == 0
    assert observed["after_sha256"] == after["sha256"]
    assert observed["task_effect_verified"] is None
    assert report["capture"] == before


def test_asynchronous_render_waits_for_a_new_matching_capture(tmp_path):
    _cap, _report, _capture, clock, captures, run = _scene(tmp_path, ready_at=.3)
    after, observed = run()
    assert observed["status"] == "condition_met"
    assert captures == [0, .1, .2, .3] and clock.now == .3
    assert after["capture_id"] == "fresh-after-4"
    assert [row["status"] for row in observed["samples"]] == ["not_matched"] * 3 + ["condition_met"]


def test_independent_final_goal_must_match_the_same_frame_before_early_return(tmp_path):
    _cap, _report, _capture, clock, captures, run = _scene(tmp_path, completion_at=.3)
    after, observed = run()
    assert observed["status"] == "condition_met" and after["capture_id"] == "fresh-after-4"
    assert captures == [0, .1, .2, .3]
    assert observed["samples"][0]["matches"]["step"]["matched"] is True
    assert observed["samples"][0]["matches"]["completion"]["matched"] is False
    assert all(row["matched"] is True for row in observed["samples"][-1]["matches"].values())
    assert clock.now < 2


def test_never_matching_result_returns_last_real_frame_at_budget_without_extra_capture(tmp_path):
    _cap, _report, _capture, clock, captures, run = _scene(tmp_path, ready_at=None)
    after, observed = run()
    assert observed["status"] == "timed_out"
    assert clock.now == 2 and len(captures) == 20 and all(at < 2 for at in captures)
    assert after["capture_id"] == "fresh-after-20"
    assert observed["after_sha256"] == sha256(open(after["image_path"], "rb").read()).hexdigest()
    assert observed["automatic_retry_allowed"] is False


def test_slow_capture_checks_deadline_and_never_labels_a_late_match_success(tmp_path):
    _cap, _report, _capture, clock, captures, run = _scene(tmp_path, ready_at=2.4, capture_duration=.8)
    after, observed = run()
    assert observed["status"] == "timed_out" and observed["deadline_exceeded"] is True
    assert captures == [0, .9, 1.8] and clock.now == 2.6
    assert after["capture_id"] == "fresh-after-3"
    assert observed["samples"][-1]["status"] == "capture_finished_after_deadline"


def test_slow_matching_consumes_same_deadline(tmp_path, monkeypatch):
    import app.function_memory.observation as module
    _cap, _report, _capture, clock, captures, run = _scene(tmp_path)
    original = module.match_image_check
    def slow_match(*args, **kwargs):
        clock.now += 2.1
        return original(*args, **kwargs)
    monkeypatch.setattr(module, "match_image_check", slow_match)
    _after, observed = run()
    assert observed["status"] == "timed_out" and observed["deadline_exceeded"] is True
    assert captures == [0] and clock.waits == []


@pytest.mark.parametrize("when", ["before", "during_wait"])
def test_cancellation_stops_read_only_observation_without_input_retry(tmp_path, when):
    _cap, report, _capture, clock, captures, run = _scene(tmp_path, ready_at=None)
    original = deepcopy(report)
    if when == "before":
        clock.cancelled = True
    else:
        def cancel_wait(seconds):
            clock.cancelled = True
            return True
        clock.wait = cancel_wait
    with pytest.raises(MemoryObservationError, match="observation_cancelled"):
        run()
    assert captures == ([] if when == "before" else [0])
    assert report == original


@pytest.mark.parametrize("change", ["ordinary", "caller_flag", "unknown", "failed_status", "failed_response", "unknown_input",
                                    "declared_unknown", "declared_no_input",
                                    "nonreturned", "no_image_rule", "input_focus"])
def test_ordinary_untrusted_or_unsettled_actions_do_not_enable_memory_polling(tmp_path, change):
    capability, report, _capture, _clock, _captures, _run = _scene(tmp_path)
    if change == "ordinary":
        capability = None
    elif change == "caller_flag":
        capability = {"approved": True}
    elif change == "unknown":
        report["phase"] = "result_unknown"
    elif change == "failed_status":
        report["status"] = "failed"
    elif change == "failed_response":
        report["response"]["success"] = False
    elif change == "unknown_input":
        report["response"]["data"]["execution_path"]["action_executed"] = None
    elif change in {"declared_unknown", "declared_no_input"}:
        report["action_executed"] = None if change == "declared_unknown" else False
    elif change == "nonreturned":
        report["phase"] = "returned_observation_unavailable"
    else:
        command = _command(report["request"]["target_memory"], kind="input_sequence" if change == "input_focus" else "click")
        if change == "no_image_rule":
            command["action_review"]["plan"]["steps"][0]["verification"].pop("image_check")
        capability = _capability(command)
    assert memory_result_observation_context(capability, report) is None


def _local_call(timed_scene, memory_scene, monkeypatch, tmp_path, *, success=True):
    from app.execution import local_direct_step as direct
    co, state, clock, _ = timed_scene
    check, _raw, _pixels, frame = sample(tmp_path / "library")
    command = _command(memory_scene[0])
    command["action_review"]["plan"]["steps"][0]["verification"]["image_check"] = deepcopy(check)
    command["action_review"]["plan"]["completion"]["verification"]["image_check"] = deepcopy(check)
    capability = _capability(command)
    co._memory_library_root = tmp_path / "library"
    memory_scene[1]["frame"]["window_identity"].update(handle=321, process_id=12, process_create_time=123.5)
    target = _target(memory_scene)
    monkeypatch.setattr(co, "prepare_memory_grounding", lambda **kwargs: (target, deepcopy(memory_scene[1])), raising=False)
    def route(*args):
        state.events.append("route")
        return {"success": success, "data": {"execution_path": {"action_executed": True if success else None}}}
    monkeypatch.setattr(direct, "_post_action", route)
    # This fixture replaces the route completely; it intentionally has no
    # production live-capture publication. Sharing is exercised by route tests.
    monkeypatch.setattr("app.core.settled_observation_scope.before_capture_sharing_eligible", lambda *args, **kwargs: False)
    waits = []
    def wait(seconds):
        waits.append(seconds)
        clock.advance(seconds * 1000)
        return False
    monkeypatch.setattr(co._cancel_wait, "wait", wait)
    captures = []
    def capture(manager, reader, identity, handle, pid, output, roi):
        assert (handle, pid) == (321, 12)
        assert identity["target_window_handle"] == 321
        captures.append(True)
        return {**deepcopy(frame), "window_identity": {"handle": 321, "process_id": 12, "process_create_time": 123.5}}
    monkeypatch.setattr(direct, "_capture_observation", capture)
    def run():
        return co.execute_local_step(target_window_handle=321, target_process_id=12,
            operation="execute_recognition_plan", request=command["request"], include_observation=True,
            action_review=command["action_review"], function_memory_grounding=capability)
    return co, state, waits, captures, run


def test_common_local_owner_returns_the_matching_frame_without_the_fixed_two_second_wait(
        timed_scene, memory_scene, monkeypatch, tmp_path):
    _co, state, waits, captures, run = _local_call(timed_scene, memory_scene, monkeypatch, tmp_path)
    receipt = run()
    assert waits == [] and len(captures) == 1 and state.events.count("route") == 1
    assert receipt["phase"] == "returned" and receipt["effect_verified"] is False
    assert receipt["capture"]["frame_id"] == "before_input"
    observed = receipt["observation"]
    assert observed["function_memory_wait"]["status"] == "condition_met"
    assert observed["capture"]["observation_stage"] == "after_function_memory_condition"
    assert observed["render_grace_ms"] == 0 and observed["observation_budget_ms"] == 2000
    assert receipt["local_input_scope_closed"] is True


def test_unknown_action_keeps_original_wait_and_cannot_be_promoted_by_matching_pixels(
        timed_scene, memory_scene, monkeypatch, tmp_path):
    _co, state, waits, captures, run = _local_call(timed_scene, memory_scene, monkeypatch, tmp_path, success=False)
    receipt = run()
    assert waits == [2] and len(captures) == 1 and state.events.count("route") == 1
    assert receipt["phase"] == "result_unknown" and receipt["response"]["success"] is False
    assert "function_memory_wait" not in receipt["observation"]


def test_capture_failure_preserves_returned_input_without_replay_or_a_fake_after(
        timed_scene, memory_scene, monkeypatch, tmp_path):
    from app.execution import local_direct_step as direct
    from app.core.screenshot import CaptureVisibilityError
    _co, state, waits, _captures, run = _local_call(timed_scene, memory_scene, monkeypatch, tmp_path)
    def failed_capture(*args):
        raise CaptureVisibilityError("capture_visibility_changed")
    monkeypatch.setattr(direct, "_capture_observation", failed_capture)
    receipt = run()
    assert receipt["phase"] == "returned_observation_unavailable"
    assert receipt["response"]["data"]["execution_path"]["action_executed"] is True
    assert receipt["observation"]["status"] == "unavailable" and waits == []
    assert state.events.count("route") == 1 and receipt["automatic_retry_allowed"] is False


def test_cancelling_during_owner_wait_stops_new_captures_and_preserves_dispatched_input(
        timed_scene, memory_scene, monkeypatch, tmp_path):
    from app.execution import local_direct_step as direct
    co, state, _waits, _captures, run = _local_call(timed_scene, memory_scene, monkeypatch, tmp_path)
    path = tmp_path / "unmatched.png"
    Image.new("RGB", (80, 60), "black").save(path)
    captures, waits = [], []
    def capture(*args):
        captures.append(True)
        return {"capture_id": "real-unmatched-after", "image_path": str(path),
            "sha256": sha256(path.read_bytes()).hexdigest(), "image_size": {"width": 80, "height": 60},
            "window_rect": [0, 0, 80, 60]}
    def cancel_wait(seconds):
        waits.append(seconds)
        co._cancel_wait.set()
        return True
    monkeypatch.setattr(direct, "_capture_observation", capture)
    monkeypatch.setattr(co._cancel_wait, "wait", cancel_wait)
    receipt = run()
    assert len(captures) == len(waits) == 1 and state.events.count("route") == 1
    assert receipt["phase"] == "returned_observation_unavailable"
    assert receipt["response"]["data"]["execution_path"]["action_executed"] is True
    assert receipt["observation"]["status"] == "unavailable"
    assert receipt["observation"]["error_code"] == "function_memory_observation_cancelled"
    assert receipt["effect_verified"] is False and receipt["automatic_retry_allowed"] is False
    assert receipt["local_input_scope_closed"] is True
