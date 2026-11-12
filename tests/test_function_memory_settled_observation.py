"""Memory clicks reuse live frames while their final result stays unproven."""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path

import pytest

from app.core.memory_grounding_target import MemoryGroundingTarget
from app.execution import local_direct_step as direct
from tests.test_function_memory_grounding import _command, _capability
from tests.test_local_before_capture_sharing import sharing_route, _REAL_AGENT_PLAN
from tests.test_local_step_timings import timed_scene
from tests.test_settled_observation_scope import observation_route


@pytest.fixture
def memory_route(sharing_route, monkeypatch):
    scene = sharing_route
    reference = {"recipe_id": "target-recipe-" + "a" * 64, "interface_key": "fixture", "state_key": "before"}
    command = _command(reference)
    command["request"]["goal"] = "Fixture target"
    command["action_review"]["plan"]["steps"][0]["action"]["goal"] = "Fixture target"
    source = scene.target_state["capture"]["image_path"]
    def current(image_path=None):
        path = Path(image_path or source)
        frame = {"capture_id": "memory-" + path.stem, "image_path": str(path),
            "sha256": sha256(path.read_bytes()).hexdigest(), "image_size": {"width": 1000, "height": 690},
            "window_identity": {"handle": 321, "process_id": 12, "process_create_time": 123.5}}
        return {"status": "matched", "goal": "Fixture target", "reference": reference,
            "context_verified": True, "frame": frame, "evidence": {"anchors": ["fixture-title"]},
            "candidate": {"capture_id": frame["capture_id"], "viewport_size": frame["image_size"],
                "source": "memory_template", "bbox": {"x": 160, "y": 492, "w": 48, "h": 48},
                "click_point": {"x": 184, "y": 516}, "score": 1.0, "label": "Fixture target"}}
    scene.make_memory = lambda: MemoryGroundingTarget(reference, current(), read_current=current)
    scene.memory_command = command
    monkeypatch.setattr(scene.action, "_run_recognition_plan_for_execution", _REAL_AGENT_PLAN)
    original_click = scene.action.input_controller.click_point
    scene.click_options = []
    def click(*args, **kwargs):
        scene.click_options.append(kwargs)
        return original_click(*args, **kwargs)
    monkeypatch.setattr(scene.action.input_controller, "click_point", click)
    def run(*, observation=True, authenticated=True):
        return scene.co.execute_local_step(target_window_handle=321, target_process_id=12,
            operation="execute_recognition_plan", request=deepcopy(command["request"]),
            memory_target=scene.make_memory(), include_observation=observation, observation_wait_ms=0,
            **({"action_review": command["action_review"], "function_memory_grounding": _capability(command)}
               if authenticated else {}))
    scene.run_memory = run
    return scene


def test_authenticated_memory_click_shares_before_and_defers_duplicate_diagnostic(memory_route):
    scene = memory_route
    receipt = scene.run_memory()
    assert receipt["phase"] == "returned" and receipt["response"]["success"] is True, receipt
    events = scene.state.events
    assert events.count("dispatch") == events.count("recognition_plan_execution") == 1
    assert events.count("memory-grounding-dispatch-check") == events.count("local-direct-post-action") == 1
    assert not {"local-direct-no-learning", "pre_action", "post_action", "diagnostic_wait", "diagnostic_diff"}.intersection(events)
    assert receipt["before_capture_status"] == "captured"
    result = receipt["response"]["data"]["result"]
    diagnostic = result["post_click_verification"]
    assert diagnostic["diagnostic_status"] == "deferred_to_settled_observation"
    assert diagnostic["before"]["capture_source"] == "same_invocation_live_capture"
    assert diagnostic["observation_ref"]["step_id"] == receipt["step_id"]
    assert diagnostic["verified"] is None and not diagnostic["after"]["image_path"]
    after = receipt["observation"]["capture"]
    assert after["sha256"] == sha256(Path(after["image_path"]).read_bytes()).hexdigest()
    assert after["image_path"] != receipt["capture"]["image_path"]
    assert receipt["effect_verified"] is False and receipt["automatic_retry_allowed"] is False
    assert scene.click_options[0]["settle_ms"] == scene.click_options[0]["hold_ms"] == 20
    assert result["execution_path"]["click_timing_reason"] == "function_memory_local_click"
    assert result["execution_path"]["low_risk_visual_fast_lane"]["allowed"] is False


@pytest.mark.parametrize("mode", ["no_outer_observation", "ordinary_memory"])
def test_other_memory_clicks_retain_original_diagnostic_and_timing(memory_route, mode):
    scene = memory_route
    receipt = scene.run_memory(observation=mode != "no_outer_observation", authenticated=mode != "ordinary_memory")
    assert receipt["response"]["success"] is True, receipt
    assert scene.state.events.count("local-direct-no-learning") == 1
    assert scene.state.events.count("pre_action") == scene.state.events.count("post_action") == 1
    assert scene.state.events.count("diagnostic_wait") == scene.state.events.count("diagnostic_diff") == 1
    assert scene.click_options[0]["settle_ms"] == 200 and scene.click_options[0]["hold_ms"] == 70


def test_deferred_memory_capture_failure_keeps_input_without_effect_success(memory_route, monkeypatch):
    scene = memory_route
    monkeypatch.setattr(direct, "_capture_observation", lambda *args: (_ for _ in ()).throw(OSError("after unavailable")))
    receipt = scene.run_memory()
    assert receipt["phase"] == "returned_observation_unavailable"
    assert receipt["response"]["data"]["result"]["execution_path"]["action_executed"] is True
    assert receipt["effect_verified"] is False and receipt["observation"]["status"] == "unavailable"
    assert scene.state.events.count("dispatch") == 1 and "post_action" not in scene.state.events


def test_initial_memory_miss_retains_its_real_before_capture(memory_route, monkeypatch):
    scene = memory_route
    monkeypatch.setattr(scene.co, "prepare_memory_grounding", lambda **kwargs: (None, {"status": "miss", "reason": "absent"}), raising=False)
    command = scene.memory_command
    receipt = scene.co.execute_local_step(target_window_handle=321, target_process_id=12,
        operation="execute_recognition_plan", request=command["request"], include_observation=True,
        action_review=command["action_review"], function_memory_grounding=_capability(command))
    assert receipt["phase"] == "not_dispatched" and receipt["action_executed"] is False
    assert scene.state.events.count("local-direct-no-learning") == 1
    assert "dispatch" not in scene.state.events and "recognition_plan_execution" not in scene.state.events
    assert Path(receipt["capture"]["image_path"]).is_file()
