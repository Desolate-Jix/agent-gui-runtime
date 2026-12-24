"""独立 Agent 点击的后图经正式宿主、候选与动作路由，只替换窗口、截图与输入边界。"""
from hashlib import sha256
import os
from pathlib import Path
from threading import Event
import time
from time import perf_counter, sleep

from PIL import Image, ImageDraw
import pytest

from app.execution import local_direct_step as direct
from app.instant_mcp import write_json
from app.instant_receipt import compact_receipt
from app.vision.grounding_handoff import GroundingHandoffError, GroundingHandoffStore
from scripts.run_local_step_session import run_grounding_command, run_grounding_execution
from tests.test_instant_run import session
from tests.test_local_before_capture_sharing import sharing_route
from tests.test_local_step_timings import timed_scene
from tests.test_settled_observation_scope import observation_route


@pytest.fixture
def dropdown(sharing_route, tmp_path):
    scene = sharing_route
    state = scene.target_state
    identity = state["capture"]["window_identity"]
    scene.show_options = True
    scene.stale = False

    def render():
        image = Image.new("RGB", (1000, 690), "white")
        menu = ImageDraw.Draw(image)
        menu.rectangle((160, 492, 320, 540), outline="navy", fill="gray" if scene.stale else "white")
        menu.text((170, 508), "City", fill="black")
        if scene.show_options and scene.state.dispatched:
            menu.rectangle((160, 540, 320, 600), fill="navy")
            menu.text((170, 556), "Demo City", fill="white")
        return image

    def capture():
        frame = scene.action.screenshot_service.capture_window(purpose="synthetic-form")
        return {**frame, "window_identity": identity,
                "sha256": sha256(Path(frame["image_path"]).read_bytes()).hexdigest()}

    scene.state.render = render
    store = scene.store = GroundingHandoffStore(tmp_path, owner_id="synthetic-form")
    pending, _ = run_grounding_command(store, capture, "offline-grounding", {
        "kind": "grounding_prepare", "request": {"goal": "Open city list",
            "configuration": {"source": "agent_current"},
            "capabilities": {"image_transport": "supported", "current_vision": "supported"}}})
    result = state["result"]
    result["capture_id"] = pending["capture"]["capture_id"]
    result["candidates"][0].update(evidence_source="agent_visual", label="City")
    reference = {"grounding_request_id": pending["request_id"]}
    run_grounding_command(store, None, "resolve", {
        "kind": "grounding_resolve", "request": {**reference, "result": result}})
    scene.command = {"kind": "grounding_execute", "request": reference}
    scene.execute = lambda: run_grounding_execution(store, scene.co, identity, "execute", scene.command)
    return scene


def test_standalone_grounding_returns_stable_dropdown_without_claiming_effect(dropdown, session):
    dropdown.command["observation_mode"] = "local_transition"
    result = dropdown.execute()
    assert result["phase"] == "returned", result["response"]
    observation = result["observation"]
    assert observation["capture"]["observation_stage"] == "after_transition_observation"
    wait = observation["adaptive_wait"]
    assert wait["early"] and 400 <= wait["elapsed_ms"] < wait["budget_ms"] == 2000
    assert wait["reason"] == "changed_then_stable"
    assert len(wait["samples"]) == dropdown.state.events.count("local-direct-post-action") >= 3
    assert observation["readiness"] == "unassessed" and observation["authorizes_action"] is False
    assert result["effect_verified"] is result["automatic_retry_allowed"] is False
    after = observation["capture"]
    assert after["render_completion_verified"] is False
    assert Path(after["image_path"]) == dropdown.captures[-1]
    assert after["sha256"] == sha256(dropdown.captures[-1].read_bytes()).hexdigest()
    assert dropdown.state.events.count("agent-grounding-dispatch-check") == 1
    assert dropdown.state.events.count("dispatch") == 1
    assert dropdown.store.get("offline-grounding")["execution_result"] == result
    write_json(session._path("execute", "responses"),
        {"status": "returned", "command": dropdown.command, "result": result})
    review = compact_receipt(session.result("execute"))["agent_review"]
    assert review["status"] == "awaiting_agent_review" and review["verified"] is None
    assert review["after"]["render_grace_ms"] == 2000
    assert review["after"]["adaptive_wait"] == {
        key: wait[key] for key in ("budget_ms", "elapsed_ms", "early", "reason")}


def test_no_change_retains_full_grace_and_fresh_after(dropdown):
    dropdown.command["observation_mode"] = "local_transition"
    dropdown.show_options = False
    receipt = dropdown.execute()
    observation = receipt["observation"]
    wait = observation["adaptive_wait"]
    assert wait["reason"] == "budget_exhausted" and wait["elapsed_ms"] >= 2000
    assert observation["capture"]["image_path"] != receipt["capture"]["image_path"]
    assert observation["capture"]["sha256"] == receipt["capture"]["sha256"]
    assert receipt["effect_verified"] is False and dropdown.state.events.count("dispatch") == 1


def test_stale_grounding_target_cannot_trigger_input_or_early_return(dropdown, tmp_path):
    from tests.test_session_input_terminal import inspect, save

    dropdown.stale = True
    receipt = dropdown.execute()
    assert receipt["response"]["success"] is False
    assert "agent_grounding_target_region_changed" in str(receipt["response"]["error"])
    assert "adaptive_wait" not in receipt["observation"]
    assert "dispatch" not in dropdown.state.events
    assert dropdown.store.get("offline-grounding")["input_attempted"] is False
    save(tmp_path, "commands", "execute", dropdown.command)
    save(tmp_path, "responses", "execute", {"command": dropdown.command, "status": "returned", "result": receipt})
    assert inspect(tmp_path)["commands"]["execute"]["terminal_status"] == "not_dispatched"


@pytest.mark.parametrize("damage", [None, "missing_proof", "attempted", "other_point", "foreign_id",
                                    "different_result", "unclosed", "partial", "unknown", "other_source",
                                    "other_request_point", "unexpected_click", "lost_claim",
                                    "other_window", "other_candidate", "other_channel", "missing_dispatch"])
def test_handoff_only_settles_proven_pre_down_rejection(dropdown, monkeypatch, tmp_path, damage):
    from tests.test_session_input_terminal import inspect, save

    def reject(x, y, **kwargs):
        raise dropdown.action.TargetPointOccludedError({"contract_version": "bound_point_visibility_v1",
            "window_point": {"x": x, "y": y}, "allowed": False, "reason": "target_point_occluded"},
            button_down_attempted=None if damage == "unknown" else False)

    monkeypatch.setattr(dropdown.action.input_controller, "click_point", reject)
    receipt = dropdown.execute()
    state = dropdown.store.get("offline-grounding")
    assert state["input_attempted"] is True and state["input_dispatched"] is None
    assert receipt["phase"] == ("result_unknown" if damage == "unknown" else "not_dispatched")
    assert "adaptive_wait" not in receipt["observation"]
    data = receipt["response"]["data"]
    if damage == "missing_proof":
        del data["point_visibility_no_dispatch"]
    elif damage == "attempted":
        data["point_visibility_no_dispatch"]["button_down_attempted"] = True
    elif damage == "other_point":
        data["point_visibility"]["window_point"]["x"] += 1
    elif damage == "foreign_id":
        receipt["grounding_request_id"] = "other"
    elif damage == "different_result":
        state["execution_result"]["step_id"] = "other"
    elif damage == "other_source":
        data["recognition_plan"]["grounding_evidence"]["capture_id"] = "another-capture"
    elif damage == "other_request_point":
        data["input_dispatch_request"]["window_point"]["y"] += 1
    elif damage == "other_window":
        data["input_dispatch_request"]["bound_window"]["handle"] += 1
    elif damage == "other_candidate":
        state["result"]["candidates"][0]["click_point"]["x"] += 1
    elif damage == "other_channel":
        data["recognition_plan"]["grounding_evidence"]["source"] = "external_api"
    elif damage == "missing_dispatch":
        del state["input_dispatched"]
    elif damage == "unexpected_click":
        data["click_result"] = {"clicked": True}
    elif damage == "lost_claim":
        state.update(input_attempted=False, input_dispatched=False)
    elif damage == "unclosed":
        receipt["local_input_scope_closed"] = False
    elif damage == "partial":
        data["click_sequence"] = {"requested_click_count": 2, "completed_clicks": 1,
                                  "input_attempted": True, "button": "left"}
    if damage != "different_result":
        state["execution_result"] = receipt
    save(tmp_path, "grounding", "offline-grounding", state)
    save(tmp_path, "commands", "execute", dropdown.command)
    save(tmp_path, "responses", "execute", {"command": dropdown.command, "status": "returned", "result": receipt})
    if damage is None:
        assert inspect(tmp_path)["commands"]["execute"] == {"kind": "grounding_execute",
            "terminal_status": "not_dispatched", "action_executed": False}
    else:
        with pytest.raises(ValueError, match="session_input_grounding"):
            inspect(tmp_path)


@pytest.mark.parametrize("failure", ["cancel", "changed_identity"])
def test_interrupted_sampling_does_not_replay_or_publish_an_intermediate_frame(dropdown, monkeypatch, failure):
    dropdown.command["observation_mode"] = "local_transition"
    reader = direct.WindowsNativeIdentityReader
    if failure == "cancel":
        wait = dropdown.co._cancel_wait.wait
        monkeypatch.setattr(dropdown.co._cancel_wait, "wait",
            lambda seconds: "local-direct-post-action" in dropdown.state.events or wait(seconds))
    else:
        def changed(**kwargs):
            instance = reader(**kwargs)
            original = instance.read_identity
            def identity(handle):
                current = original(handle)
                if "local-direct-post-action" in dropdown.state.events:
                    current["process_create_time"] += 1
                return current
            instance.read_identity = identity
            return instance
        monkeypatch.setattr(direct, "WindowsNativeIdentityReader", changed)
    receipt = dropdown.execute()
    assert receipt["phase"] == "returned_observation_unavailable"
    assert receipt["response"]["data"]["result"]["execution_path"]["action_executed"] is True
    assert receipt["observation"]["status"] == "unavailable" and "capture" not in receipt["observation"]
    assert receipt["automatic_retry_allowed"] is receipt["effect_verified"] is False
    assert dropdown.state.events.count("local-direct-post-action") == 1
    with pytest.raises(GroundingHandoffError, match="execution_already_claimed"):
        dropdown.execute()
    assert dropdown.state.events.count("dispatch") == 1


@pytest.mark.parametrize("fixed", [True, False], ids=["fixed", "adaptive"])
def test_grounding_wait_comparison(dropdown, monkeypatch, fixed):
    """Set AGENT_GUI_GROUNDING_REAL_CLOCK=1 and run with -s to measure just the isolated execute command."""
    if not fixed:
        dropdown.command["observation_mode"] = "local_transition"
    real = os.getenv("AGENT_GUI_GROUNDING_REAL_CLOCK") == "1"
    if real:
        monkeypatch.setattr(time, "perf_counter", perf_counter)
        monkeypatch.setattr(time, "sleep", sleep)
        monkeypatch.setattr(direct, "perf_counter", perf_counter)
        event = dropdown.co._cancel_wait
        monkeypatch.setattr(event, "wait", Event.wait.__get__(event))
    start = perf_counter()
    receipt = dropdown.execute()
    elapsed = (perf_counter() - start) * 1000
    assert receipt["phase"] == "returned" and dropdown.state.events.count("dispatch") == 1
    assert ("adaptive_wait" in receipt["observation"]) is not fixed
    stages = {row["name"]: row["elapsed_ms"] for row in receipt["local_step_timings"]["steps"]}
    if real:
        print({"fixed": fixed, "handler_ms": round(elapsed, 3),
            "execute_local_step_ms": receipt["invocation_timings"]["total_ms"],
            "route_ms": stages["route_call"], "observation_ms": stages["post_action_observation"],
            "samples": dropdown.state.events.count("local-direct-post-action")})
    else:
        assert (stages["post_action_observation"] >= 2000) is fixed
