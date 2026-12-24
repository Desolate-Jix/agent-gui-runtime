"""虚拟时钟、合成窗口和真实计划调度。只检查命令队列，不执行输入。"""
from copy import deepcopy
from hashlib import sha256

from PIL import Image, ImageDraw
import pytest

from app.execution.conditional_observation import ConditionObservationError, observe_until_condition
from tests.test_conditional_observation import Clock
from tests.test_task_plan_native_semantic import native_plan, persist_original
from tests.test_task_plan_runner import TARGET, complete_original, scene


def simulate(s, visible, *, baseline=False):
    original = complete_original(s)
    clock = Clock()
    command = original.pending["suggested_command"]
    expected = command["observation_condition"]
    captured_at = []

    def marker(present):
        value = {"status": "absent", "source": "uia_exact_name",
                 "target_window_handle": TARGET["handle"], "process_id": TARGET["process_id"]}
        if present:
            value.update(status="matched", runtime_id=[42, 7], bbox=[2, 3, 55, 14])
            if expected["control_type"] != "Text":
                value["enabled"] = True
        return value

    def capture():
        captured_at.append(clock.now())
        image = Image.new("RGB", (80, 60), "white")
        label = expected["text"] if visible(clock.now()) else "Loading"
        ImageDraw.Draw(image).text((2, 3), label, fill="black")
        image.save(original.after)
        original.capture["sha256"] = sha256(original.after.read_bytes()).hexdigest()
        return deepcopy(original.capture)

    _, proof = observe_until_condition(lambda: marker(visible(clock.now())), capture, marker(baseline),
        timeout_ms=command["observation_wait_ms"], cancel=clock, clock=clock.now, condition=expected)
    proof["expected"] = deepcopy(expected)
    observation = original.result["observation"]
    observation.update(source="post_action", authorizes_action=False, readiness=proof["status"],
        render_grace_ms=2000, automatic_retry_allowed=False, condition=proof)
    observation["capture"].update(frame_id="after_settled", observation_stage="after_condition_wait",
        render_grace_ms=2000, render_completion_verified=False)
    if command["kind"] == "input_sequence":
        submit = original.result["steps"][-1]["receipt"]
        submit.update(observation=deepcopy(observation), capture=deepcopy(original.result["capture"]))
    persist_original(s, original)
    return original, proof, captured_at


def assert_paused(s, original):
    before = original.after.read_bytes()
    result = s.runtime.tick(force=True)
    assert result["history"] == [] and result["wait_reason"] == "verification_required"
    assert result["pending"]["execution_request_id"] == original.command_id
    assert result["review_packet"]["reason"] == "native_condition_requires_agent_review"
    assert result["review_packet"]["after"]["sha256"] == sha256(before).hexdigest()
    assert len(list(s.session.glob("commands/*.json"))) == 1
    assert original.after.read_bytes() == before


@pytest.mark.parametrize("control", ["Button", "Hyperlink", "Document"])
@pytest.mark.parametrize("case", ["stable", "revert", "old_proof", "disabled", "overrun"])
def test_control_condition_needs_final_enabled_read(tmp_path, monkeypatch, control, case):
    value = native_plan(opted=False)
    value["steps"][0]["verification"]["condition"]["control_type"] = control
    s = scene(tmp_path, monkeypatch, source=value)
    original, proof, times = simulate(s, lambda t: t < 1.55 or case != "revert")
    assert times[-1] >= 2
    if case == "stable":
        advanced = s.runtime.tick(force=True)
        assert advanced["history"][0]["judged_by"] == "native_condition"
        assert advanced["pending"]["step_id"] == "step-1"
        return
    if case == "old_proof":
        proof.pop("capture_started_ms")
    elif case == "disabled":
        proof["samples"][-1]["enabled"] = False
    elif case == "overrun":
        proof.update(elapsed_ms=2800)
    else:
        assert proof["status"] == "timed_out"
    persist_original(s, original)
    assert_paused(s, original)


@pytest.mark.parametrize("visible,baseline", [
    (lambda t: t < .15, False),               # 过渡页短暂出现同名控件
    (lambda t: t >= 1.89, False),             # 剩余预算无法完成三次确认
    (lambda t: True, True),                   # 原页面一直显示旧控件
    (lambda t: False, False),                 # 静止的加载页
])
def test_transient_late_or_old_marker_stays_on_original_step(tmp_path, monkeypatch, visible, baseline):
    s = scene(tmp_path, monkeypatch, source=native_plan(opted=False))
    original, proof, times = simulate(s, visible, baseline=baseline)
    assert proof["status"] == "timed_out" and times[-1] >= 2
    assert proof["after_sha256"] == sha256(original.after.read_bytes()).hexdigest()
    assert proof["task_effect_verified"] is None and proof["automatic_retry_allowed"] is False
    assert_paused(s, original)


@pytest.mark.parametrize("action", ["click", "input_sequence"])
@pytest.mark.parametrize("delay", [0, .75])
def test_fresh_marker_can_advance_once_only_after_independent_confirmation(tmp_path, monkeypatch, action, delay):
    s = scene(tmp_path, monkeypatch, source=native_plan(action=action, opted=False))
    original, proof, times = simulate(s, lambda t: t < .15 or t >= delay)
    assert proof["status"] == "condition_met" and proof["after_capture_rechecked"]
    assert delay + .199 <= times[-1] < 2
    assert proof["after_sha256"] == sha256(original.after.read_bytes()).hexdigest()
    assert proof["task_effect_verified"] is None
    advanced = s.runtime.tick(force=True)
    assert advanced["history"][0]["judged_by"] == "native_condition"
    assert advanced["pending"]["step_id"] == "step-1"
    assert len(list(tmp_path.glob("commands/*.json"))) == 2


@pytest.mark.parametrize("action", ["click", "input_sequence"])
@pytest.mark.parametrize("defect", ["same_tick", "late", "old_frame"])
def test_contradictory_marker_receipt_cannot_advance(tmp_path, monkeypatch, action, defect):
    s = scene(tmp_path, monkeypatch, source=native_plan(action=action, opted=False))
    original, _, _ = simulate(s, lambda t: True)
    local = original.result if action == "click" else original.result["steps"][-1]["receipt"]
    proof = local["observation"]["condition"]
    if defect == "same_tick":
        proof["samples"][-1]["elapsed_ms"] = proof["samples"][-2]["elapsed_ms"]
    elif defect == "late":
        proof.update(deadline_exceeded=True, elapsed_ms=2100)
    else:
        original.before.write_bytes(original.after.read_bytes())
        local["capture"]["sha256"] = original.capture["sha256"]
    persist_original(s, original)
    assert_paused(s, original)


def test_cancel_during_confirmation_stops_before_capture():
    clock = Clock()
    def probe():
        clock.cancelled = clock.now() >= .099
        return {"status": "matched", "runtime_id": [42], "bbox": [2, 3, 55, 14]}
    with pytest.raises(ConditionObservationError, match="cancelled"):
        observe_until_condition(probe, lambda: pytest.fail("cancelled before capture"), {"status": "absent"},
            timeout_ms=2000, cancel=clock, clock=clock.now)


def test_stable_early_frame_alone_keeps_original_main_review(tmp_path, monkeypatch):
    from tests.test_adaptive_grace_completion import grace_scene
    s, original, _, captures = grace_scene(tmp_path, monkeypatch)
    s.co._decision_service = None
    waiting = s.runtime.tick(force=True)
    assert waiting["review_required"] is True and waiting["history"] == []
    assert waiting["pending"]["execution_request_id"] == original.command_id
    assert waiting["review_packet"]["after"]["sha256"] == sha256(original.after.read_bytes()).hexdigest()
    assert captures == [] and len(list(tmp_path.glob("commands/*.json"))) == 1
