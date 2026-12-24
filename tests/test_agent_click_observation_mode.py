"""Original worker + gated click path. All windows, pixels, input and time are simulated."""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path

from PIL import Image, ImageDraw
import pytest

from app.instant_mcp import InstantCommand
from app.vision.agent_command_jobs import AgentCommandError, AgentCommandJobs
from app.vision.grounding_handoff import GroundingHandoffStore
from app.vision.recognition_source import RecognitionSourceConfig
from scripts.run_local_step_session import dispatch_agent_command, run_grounding_command
from tests.test_agent_command_jobs import _wait
from tests.test_local_before_capture_sharing import sharing_route
from tests.test_local_step_timings import timed_scene
from tests.test_settled_observation_scope import observation_route


def _click(mode=None):
    command = {"kind": "step", "operation": "execute_recognition_plan",
               "request": {"goal": "Open city list", "click_kind": "single"},
               "vision_capabilities": {"image_transport": "supported", "current_vision": "supported"}}
    if mode is not None:
        command["observation_mode"] = mode
    return command


@pytest.fixture
def menu(sharing_route, tmp_path, monkeypatch):
    scene = sharing_route
    identity = scene.target_state["capture"]["window_identity"]
    scene.transition = "stable"
    scene.stale = False
    scene.waits = []
    wait = scene.co._cancel_wait.wait

    def record_wait(seconds):
        scene.waits.append(seconds)
        return wait(seconds)

    def render():
        image = Image.new("RGB", (1000, 690), "white")
        draw = ImageDraw.Draw(image)
        draw.rectangle((160, 492, 320, 540), outline="navy", fill="gray" if scene.stale else "white")
        draw.text((170, 508), "City", fill="black")
        if scene.state.dispatched and scene.transition != "unchanged":
            changing = scene.transition == "moving" and len(scene.waits) % 2
            draw.rectangle((160, 540, 320, 600), fill="gray" if changing else "navy")
            draw.text((170, 556), "Loading" if scene.transition == "placeholder" else "Demo City", fill="white")
        return image

    def capture():
        frame = scene.action.screenshot_service.capture_window(purpose="synthetic-menu")
        return {**frame, "window_identity": identity,
                "sha256": sha256(Path(frame["image_path"]).read_bytes()).hexdigest()}

    scene.state.render = render
    monkeypatch.setattr(scene.co._cancel_wait, "wait", record_wait)
    scene.store = GroundingHandoffStore(tmp_path, owner_id="menu-session")
    scene.jobs = AgentCommandJobs(scene.co, scene.store, capture, RecognitionSourceConfig(source="agent_current"))
    try:
        yield scene
    finally:
        scene.jobs.close()


def _execute(scene, mode, *, stale=False):
    original = InstantCommand.model_validate(_click(mode)).command()
    target = scene.target_state["capture"]["window_identity"]
    assert dispatch_agent_command(scene.jobs, "open", original, target)["status"] == "running"
    pending = _wait(scene.jobs, "open", "awaiting_grounding")["pending_grounding"]
    assert not scene.state.dispatched
    # Editing a client-side object or supplying an option at continue must
    # never change the wait policy of a suspended command.
    original["observation_mode"] = "loading" if mode == "local_transition" else "local_transition"
    found = deepcopy(scene.target_state["result"])
    found.update(request_id=pending["request_id"], capture_id=pending["capture"]["capture_id"])
    found["candidates"][0].update(label="City", evidence_source="agent_visual")
    reference = {"grounding_request_id": pending["request_id"]}
    run_grounding_command(scene.store, None, "resolve", {
        "kind": "grounding_resolve", "request": {**reference, "result": found}})
    resume = {"kind": "agent_command_continue", "request": {"command_id": "open", **reference}}
    with pytest.raises(ValueError):
        InstantCommand.model_validate({**resume, "observation_mode": "local_transition"}).command()
    assert scene.jobs.get("open")["status"] == "awaiting_grounding" and not scene.state.dispatched
    scene.stale = stale
    dispatch_agent_command(scene.jobs, "continue", InstantCommand.model_validate(resume).command(), target)
    scene.jobs._jobs["open"].thread.join(8)
    worker = scene.jobs.get("open")
    assert worker["status"] == ("failed" if stale else "completed"), worker.get("error")
    assert len(worker["dispatch_attempts"]) == 1 and not worker["dispatch_in_progress"]
    with pytest.raises(AgentCommandError, match="not_awaiting"):
        dispatch_agent_command(scene.jobs, "repeat", resume, target)
    assert scene.state.events.count("dispatch") == (0 if stale else 1)
    result = worker["result"]
    assert result["effect_verified"] is result["automatic_retry_allowed"] is False
    assert scene.store.get(pending["request_id"])["execution_result"] == result
    return result


@pytest.mark.parametrize("mode", [None, "loading"])
def test_default_and_loading_wait_the_full_budget_even_on_stable_change(menu, mode):
    observation = _execute(menu, mode)["observation"]
    assert menu.waits == [2.0]
    assert "adaptive_wait" not in observation
    assert observation["capture"]["observation_stage"] == "after_render_wait"
    assert observation["render_grace_ms"] == 2000
    assert observation["readiness"] == "unassessed" and observation["authorizes_action"] is False


@pytest.mark.parametrize("transition", ["stable", "placeholder", "unchanged", "moving"])
def test_opt_in_stability_only_controls_image_delivery_not_success(menu, transition):
    menu.transition = transition
    observation = _execute(menu, "local_transition")["observation"]
    wait = observation["adaptive_wait"]
    assert observation["capture"]["observation_stage"] == "after_transition_observation"
    assert observation["capture"]["render_completion_verified"] is False
    assert observation["readiness"] == "unassessed" and observation["authorizes_action"] is False
    assert wait["effect_verified"] is wait["automatic_retry_allowed"] is False
    assert wait["samples"][-1]["sha256"] == observation["capture"]["sha256"]
    assert menu.state.events.count("agent-grounding-dispatch-check") == 1
    if transition in ("stable", "placeholder"):
        assert wait["early"] and 400 <= wait["elapsed_ms"] < wait["budget_ms"] == 2000
        assert wait["reason"] == "changed_then_stable"
        assert wait["samples"][-1]["stable_samples"] >= 3
    else:
        assert not wait["early"] and wait["elapsed_ms"] >= 2000
        assert wait["reason"] == "budget_exhausted"


def test_changed_original_target_prevents_click_and_adaptive_sampling(menu):
    result = _execute(menu, "local_transition", stale=True)
    assert "agent_grounding_target_region_changed" in str(result["response"]["error"])
    assert "adaptive_wait" not in result["observation"]


@pytest.mark.parametrize("options", [
    {"observation_mode": "guess"}, {"observation_wait_ms": 0}, {"observation_wait_ms": 2000},
    {"observation_condition": {"control_type": "Text", "text": "Loaded"}},
    {"action_review": {}}, {"decision_check": {}}, {"vision_capabilities": None},
    {"operation": "press_key", "request": {"key": "Enter"}},
    {"request": {"goal": "City", "click_kind": "double"}},
    {"request": {"goal": "City", "target_memory": {}}},
    {"request": {"goal": "City", "capture_roi": {}}},
    {"request": {"goal": "City", "selection_intent": {}}},
    {"request": {"goal": "City", "metadata": {"decision_check": {}}}},
    {"request": {"goal": "City", "metadata": "bad"}},
    {"request": {"goal": "City", "metadata": []}},
    {"kind": "agent_command_continue", "request": {"command_id": "open", "grounding_request_id": "x"}},
])
def test_mode_rejected_outside_an_unmodified_single_click(options):
    with pytest.raises(ValueError):
        InstantCommand.model_validate({**_click("local_transition"), **options}).command()


def test_empty_metadata_and_implicit_single_click_keep_the_original_policy():
    command = {**_click("local_transition"), "request": {"goal": "City", "metadata": {}}}
    assert InstantCommand.model_validate(command).command() == command
