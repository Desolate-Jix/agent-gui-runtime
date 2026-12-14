"""Offline memory clicks. Only the observation time may change, never the verdict."""
from copy import deepcopy
from hashlib import sha256

from PIL import Image
import pytest

from app.execution.decision_check import decision_frame
from app.execution.task_plan_adaptive_grace import adaptive_grace
from tests.test_function_memory_grounding import _command, _execute
from tests.test_local_step_timings import timed_scene
from tests.test_memory_grounding_execution import memory_scene, _target


@pytest.fixture
def menu(timed_scene, memory_scene, monkeypatch, tmp_path):
    from app.execution import local_direct_step as direct

    co, state, clock, _ = timed_scene
    reference, resolution, _ = memory_scene
    resolution["frame"]["window_identity"].update(handle=321, process_id=12, process_create_time=123.5)
    target = _target(memory_scene)
    command = _command(reference)
    plan = command["action_review"]["plan"]
    rule = {"kind": "agent_judgment", "review_policy": "always_main", "decision_condition": "Menu open"}
    plan["steps"][0]["verification"] = rule
    plan["completion"]["verification"] = deepcopy(rule)
    window = co._windows().bind_window_by_handle(321)
    window.rect.right, window.rect.bottom = 180, 100
    monkeypatch.setattr(co, "prepare_memory_grounding", lambda **kw: (target, deepcopy(resolution)), raising=False)

    def image(name, color):
        path = tmp_path / (name + ".png")
        Image.new("RGB", (180, 100), color).save(path)
        return {"capture_id": name, "window_rect": [0, 0, 180, 100], "image_path": str(path),
                "window_size": {"width": 180, "height": 100}, "sha256": sha256(path.read_bytes()).hexdigest()}

    before = image("original", "white")
    monkeypatch.setattr(direct, "ScreenshotService", lambda **kw: type(
        "Captured", (), {"capture_window": lambda self, **kw: deepcopy(before)})())
    scene = {"reference": reference, "context_verified": True, "sha256": before["sha256"]}
    data = {"execution_path": {"action_executed": True}, "memory_grounding_dispatch_scene": scene}
    options = {"data": data, "color": "navy", "success": True}
    waits, captures = [], []

    def route(*args):
        state.events.append("route")
        return {"success": options["success"], "data": {"result": data}}

    def wait(seconds):
        waits.append(seconds)
        clock.advance(seconds * 1000)
        return False

    def capture(*args):
        color = options["color"]
        if color == "animation":
            color = "navy" if len(captures) % 2 else "green"
        frame = image("after-" + str(len(captures)), color)
        captures.append(frame)
        return deepcopy(frame)

    monkeypatch.setattr(direct, "_post_action", route)
    monkeypatch.setattr(direct, "_capture_observation", capture)
    monkeypatch.setattr(co._cancel_wait, "wait", wait)

    def run(**kwargs):
        result = _execute(co, command, include_observation=True, **kwargs)
        assert state.events.count("route") == 1
        return {"command": command, "result": result, "status": "returned",
                "observation": result["observation"].get("capture")}

    return command, options, waits, captures, run


def _frame(receipt):
    return decision_frame(receipt["observation"], receipt["result"]["target_identity"], role="after")


@pytest.mark.parametrize("mode", ["trial", "reuse"])
def test_stable_changed_menu_observed_early_still_requires_main(menu, mode):
    command, _, waits, captures, run = menu
    command["action_review"]["plan"]["function_memory"]["mode"] = mode
    receipt = run()
    result = receipt["result"]
    assert result["phase"] == "returned" and result["effect_verified"] is False
    assert result["local_input_scope_closed"] and result["automatic_retry_allowed"] is False
    observed = result["observation"]
    assert observed["readiness"] == "unassessed" and observed["authorizes_action"] is False
    assert .4 <= sum(waits) < 2 and len(captures) >= 3
    assert observed["capture"]["sha256"] == captures[-1]["sha256"]
    assert observed["capture"]["render_completion_verified"] is False
    assert observed["adaptive_wait"]["early"] is True
    assert adaptive_grace(receipt, _frame(receipt))["budget_ms"] == 2000


@pytest.mark.parametrize("color", ["white", "animation"])
def test_no_stable_change_spends_full_observation_budget(menu, color):
    _, options, waits, captures, run = menu
    options["color"] = color
    receipt = run()
    assert sum(waits) == pytest.approx(2) and len(captures) >= 3
    assert receipt["result"]["observation"]["adaptive_wait"]["early"] is False
    assert adaptive_grace(receipt, _frame(receipt)) is None


@pytest.mark.parametrize("reason", ["unknown", "not_clicked", "failed", "explicit_wait", "changed_dispatch",
                                    "not_main", "missing_dispatch", "loading", "context_lost", "completion_wait"])
def test_ineligible_memory_keeps_the_original_wait(menu, reason):
    command, options, waits, captures, run = menu
    step = command["action_review"]["plan"]["steps"][0]
    extra = {}
    if reason == "unknown":
        options["data"]["execution_path"]["action_executed"] = None
    elif reason == "not_clicked":
        options["data"]["execution_path"]["action_executed"] = False
    elif reason == "failed":
        options["success"] = False
    elif reason == "explicit_wait":
        extra["observation_wait_ms"] = 1350
    elif reason == "changed_dispatch":
        options["data"]["memory_grounding_dispatch_scene"]["sha256"] = "a" * 64
    elif reason == "not_main":
        step["verification"].pop("review_policy")
    elif reason == "missing_dispatch":
        options["data"].pop("memory_grounding_dispatch_scene")
    elif reason == "loading":
        step["verification"]["wait_policy"] = {"loading_condition": "Loading", "completion_excludes_loading": True}
    elif reason == "context_lost":
        options["data"]["memory_grounding_dispatch_scene"]["context_verified"] = False
    elif reason == "completion_wait":
        command["action_review"]["plan"]["completion"]["verification"]["wait_policy"] = {
            "loading_condition": "Loading", "completion_excludes_loading": True}
    receipt = run(**extra)
    assert waits == [1.35 if reason == "explicit_wait" else 2] and len(captures) == 1
    assert "adaptive_wait" not in receipt["result"]["observation"]


@pytest.mark.parametrize("damage", ["unconfirmed", "reference", "command", "explicit", "review",
                                    "binding", "capture", "samples", "completion", "frame_hash", "unstable"])
def test_changed_original_memory_evidence_cannot_authorize_early_frame(menu, damage):
    receipt = menu[-1]()
    frame = _frame(receipt)
    command, result = receipt["command"], receipt["result"]
    plan = command["action_review"]["plan"]
    data = result["response"]["data"]["result"]
    if damage == "unconfirmed":
        data["execution_path"]["action_executed"] = None
    elif damage == "reference":
        result["memory_resolution"]["reference"]["recipe_id"] = "target-recipe-" + "f" * 64
    elif damage == "command":
        command["request"].pop("target_memory")
    elif damage == "explicit":
        command["observation_wait_ms"] = 2000
    elif damage == "review":
        plan["steps"][0]["verification"].pop("review_policy")
    elif damage == "binding":
        del plan["function_memory"]
    elif damage == "capture":
        result["capture"]["sha256"] = "c" * 64
    elif damage == "samples":
        observed = result["observation"]["adaptive_wait"]
        observed["samples"] = observed["samples"][-1:]
    elif damage == "unstable":
        result["observation"]["adaptive_wait"]["samples"][-1]["stable_samples"] = None
    elif damage == "completion":
        result["effect_verified"] = True
    elif damage == "frame_hash":
        frame["sha256"] = "b" * 64
    with pytest.raises(ValueError, match="adaptive_grace_binding_invalid"):
        adaptive_grace(receipt, frame)


def test_early_memory_frame_requires_original_main_review_and_continue(tmp_path, monkeypatch):
    from app.core.json_snapshot import write_json_snapshot
    from app.execution.adaptive_observation import observe_after_transition
    from tests.test_automatic_plan_learning import _scene, _start, _original
    from tests.test_automatic_plan_v2_learning import finish_reviewed, v2_plan
    from tests.test_function_memory_observation import Clock

    s = _scene(tmp_path, monkeypatch)
    plan = v2_plan()
    _start(s, plan, "learn")
    finish_reviewed(s)
    s.reopen()
    _start(s, plan, "trial")
    original = _original(s, native=False)
    command = original.pending["suggested_command"]
    reference = command["request"]["target_memory"]
    result = original.result
    result.update(effect_verified=False, request=deepcopy(command["request"]),
        memory_resolution={"status": "matched", "reference": reference, "context_verified": True})
    before = result["capture"]
    before["frame_id"] = "before_input"
    result["response"]["data"]["result"]["memory_grounding_dispatch_scene"] = {
        "reference": reference, "context_verified": True, "sha256": before["sha256"]}
    clock = Clock()
    clock.is_set = lambda: False
    after, timing = observe_after_transition(lambda: original.capture, before=before, timeout_ms=2000,
        cancel=clock, clock=clock.monotonic)
    assert timing["early"] is True
    after.update(observation_stage="after_transition_observation", render_completion_verified=False)
    result["observation"] = {"status": "captured", "capture": after, "source": "post_action",
        "readiness": "unassessed", "render_grace_ms": 2000, "authorizes_action": False, "adaptive_wait": timing}
    write_json_snapshot(s.session / "responses" / (original.command_id + ".json"), original.receipt)
    commands = set((s.session / "commands").iterdir())
    waiting = s.runtime.tick(force=True)
    assert waiting["wait_reason"] == "verification_required" and not waiting["history"]
    assert waiting["review_packet"]["after"]["sha256"] == after["sha256"]
    assert "continue" not in waiting["caller_controls"]
    assert s.runtime.tick(force=True) is None
    review = waiting["caller_controls"]["review"]["request"]
    reviewed = s.runtime.control({**review, "verdict": "success", "reason": "Main inspected the menu"}, "review-trial")
    assert reviewed["history"][0]["judged_by"] == "agent"
    assert set((s.session / "commands").iterdir()) == commands
    continued = s.runtime.control(reviewed["caller_controls"]["continue"]["request"], "continue-trial")
    if continued["pending"] is None:
        continued = s.runtime.tick(force=True)
    assert continued["pending"]["step_id"] == "step-1"
