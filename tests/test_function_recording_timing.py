"""Multiple physical/queue/capture/dispatch phases on one simulated clock."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from app.function_memory.recording_runtime import RecordingRuntime
from app.function_memory.windows_click_hook import ClickIntentStateMachine
from app.core.json_snapshot import read_json_snapshot
from app.execution.recorded_click import RecordedClickAdapter
from tests.test_recorded_click import setup_adapter


def timing_runtime(tmp_path, setup_adapter, *, offer_delay=0):
    co, clock, capture, controller, adapter, _recorder = setup_adapter
    hooks, offered = [], []
    class Hook:
        def __init__(self, **options):
            callback = options.pop("on_intent")
            def offer(event):
                offered.append(deepcopy(event))
                clock.now += offer_delay
                return callback(event)
            self.machine = ClickIntentStateMachine(clock=clock, on_intent=offer, **options)
            self.cleanup = True
            hooks.append(self)
        def start(self):
            self.cleanup = False
            self.machine.start()
        def pause(self): self.machine.pause()
        def resume(self): self.machine.resume()
        def close(self):
            self.machine.close()
            self.cleanup = True
        def snapshot(self):
            return {**self.machine.snapshot(), "cleanup_verified": self.cleanup, "native_thread_alive": False}
    # Production defaults: 600ms physical maximum, 250ms queue/before/input
    # freshness, 1500ms adapter observation and 2000ms core after budget.
    adapter = RecordedClickAdapter(co, capture=capture, input_controller=controller, clock=clock, wait=clock.wait,
        identity_reader_factory=lambda _manager: SimpleNamespace(read_identity=lambda _handle: deepcopy(co.fact)))
    runtime = RecordingRuntime(tmp_path / "session", co, hook_factory=Hook, adapter=adapter, clock=clock,
        input_authorized=lambda: True, idle=lambda: True)
    runtime.handle({"action": "start", "recording_id": "timing"})
    return runtime, hooks[0].machine, offered


@pytest.mark.parametrize("hold,dispatch_duration", [(.35, 0), (.04, .35)])
def test_valid_physical_pair_and_successful_slow_dispatch_get_their_own_after_budget(
        tmp_path, setup_adapter, hold, dispatch_duration):
    co, clock, capture, controller, adapter, _recorder = setup_adapter
    runtime, hook, offered = timing_runtime(tmp_path, setup_adapter)
    original = controller.click_point
    def dispatch(*args, **kwargs):
        result = original(*args, **kwargs)
        clock.now += dispatch_duration  # Input already happened; route returns later.
        return result
    controller.click_point = dispatch
    capture.before = lambda count: setattr(clock, "now", clock.now + (.04 if count == 1 else 0))
    try:
        assert hook.handle("left_down", 121, 232) is True
        clock.now += hold
        assert hook.handle("left_up", 121, 232) is True
        state = runtime.tick()
        row = state["events"][0]
        assert row["action_executed"] is True
        assert row["status"] == "recorded"
        assert row["observation_settled"] is True
        assert len(controller.calls) == 1 and len(capture.calls) == 3
        assert row["after"]["capture_id"] == "frame-3"
        assert row["occurred_at"] == row["physical_down_at"] == 10.0
        assert row["physical_up_at"] == row["intent_ready_at"] == pytest.approx(10 + hold)
        assert row["queued_at"] == row["timings"]["received_at"] == row["intent_ready_at"]
        assert row["timings"]["before_started_at"] == row["intent_ready_at"]
        assert row["timings"]["before_finished_at"] == pytest.approx(10 + hold + .04)
        assert row["timings"]["dispatch_finished_at"] == pytest.approx(10 + hold + .04 + dispatch_duration)
        assert row["timings"]["after_finished_at"] - row["timings"]["after_started_at"] == pytest.approx(.1)
        assert offered[0]["occurred_at"] == 10 and "queued_at" not in offered[0]
        saved = read_json_snapshot(runtime.session / state["receipts"][0]["path"])
        for key in ("occurred_at", "physical_down_at", "physical_up_at", "intent_ready_at", "queued_at"):
            assert saved[key] == row[key] == row["timings"][key]
        assert state["budgets"] == {"max_event_age_ms": 250, "max_before_age_ms": 250, "max_after_capture_ms": 2000}
    finally:
        runtime.close()


@pytest.mark.parametrize("offer_delay,queue_delay", [(0, .251), (.20, .06)])
def test_queue_freshness_uses_original_complete_intent_time_and_never_refreshes_at_enqueue(
        tmp_path, setup_adapter, offer_delay, queue_delay):
    co, clock, capture, controller, adapter, _recorder = setup_adapter
    runtime, hook, offered = timing_runtime(tmp_path, setup_adapter, offer_delay=offer_delay)
    try:
        assert hook.handle("left_down", 121, 232)
        clock.now += .35  # Valid physical hold, independent of queue delay.
        assert hook.handle("left_up", 121, 232)
        clock.now += queue_delay
        state = runtime.tick()
        row = state["events"][0]
        assert row["action_executed"] is False and row["status"] == "not_recorded"
        assert row["gaps"] == ["stale_intent"]
        assert row["occurred_at"] == row["physical_down_at"] == 10
        assert row["intent_ready_at"] == row["physical_up_at"] == pytest.approx(10.35)
        assert row["queued_at"] == pytest.approx(10.35 + offer_delay)
        assert len(offered) == 1 and not controller.calls and not capture.calls
    finally:
        runtime.close()


def test_physical_long_hold_still_rejected_by_unchanged_600ms_hook_budget(tmp_path, setup_adapter):
    co, clock, capture, controller, adapter, _recorder = setup_adapter
    runtime, hook, offered = timing_runtime(tmp_path, setup_adapter)
    try:
        assert hook.handle("left_down", 121, 232)
        clock.now += .601
        assert hook.handle("tick", 121, 232) is False
        assert hook.handle("left_up", 121, 232)
        state = runtime.tick()
        assert state["state"] == "paused" and state["interrupt_reason"] == "long_press_unsupported"
        assert offered == [] and state["events"] == [] and not controller.calls and not capture.calls
    finally:
        runtime.close()


@pytest.mark.parametrize("capture_duration,accepted", [(.249, True), (.251, False)])
def test_before_capture_and_pre_input_age_remain_bounded_at_250ms(tmp_path, setup_adapter, capture_duration, accepted):
    co, clock, capture, controller, adapter, _recorder = setup_adapter
    runtime, hook, offered = timing_runtime(tmp_path, setup_adapter)
    capture.before = lambda count: setattr(clock, "now", clock.now + (capture_duration if count == 1 else 0))
    try:
        hook.handle("left_down", 121, 232)
        hook.handle("left_up", 121, 232)
        state = runtime.tick()
        row = state["events"][0]
        assert row["action_executed"] is accepted
        assert row["status"] == ("recorded" if accepted else "not_recorded")
        if not accepted:
            assert "before_capture_budget_exceeded" in row["gaps"] and "stale_intent" in row["gaps"]
        assert row["before"]["capture_id"] == "frame-1"
        assert len(controller.calls) == (1 if accepted else 0)
    finally:
        runtime.close()


@pytest.mark.parametrize("delay_stage", ["journal", "controller_pre_input"])
def test_delay_after_good_before_frame_is_rejected_at_original_pre_input_gate(tmp_path, setup_adapter, delay_stage):
    co, clock, capture, controller, adapter, _recorder = setup_adapter
    runtime, hook, offered = timing_runtime(tmp_path, setup_adapter)
    if delay_stage == "journal":
        save = runtime._save_receipt
        def publish(row):
            value = save(row)
            if row["status"] == "dispatching": clock.now += .251
            return value
        runtime._save_receipt = publish
    else:
        controller.before = lambda: setattr(clock, "now", clock.now + .251)
        click = controller.click_point
        def dispatch(*args, **kwargs):
            try:
                return click(*args, **kwargs)
            except Exception as error:
                # Match InputController's real pre-down rejection diagnostics.
                assert co.trace == ["capture"]
                error.click_sequence = {"input_attempted": False, "completed_clicks": 0}
                raise
        controller.click_point = dispatch
    try:
        hook.handle("left_down", 121, 232)
        hook.handle("left_up", 121, 232)
        row = runtime.tick()["events"][0]
        assert row["action_executed"] is False and row["status"] == "incomplete"
        assert row["dispatch_result"]["error"]["message"] == "recording_intent_expired"
        assert co.trace == ["capture"] and len(capture.calls) == 1
        assert row["after"] == {"status": "missing"}
    finally:
        runtime.close()


@pytest.mark.parametrize("after_capture_duration", [1.501, 2.001])
def test_after_timeout_keeps_dispatched_input_and_real_late_frame_without_completion(tmp_path, setup_adapter, after_capture_duration):
    co, clock, capture, controller, adapter, _recorder = setup_adapter
    runtime, hook, offered = timing_runtime(tmp_path, setup_adapter)
    capture.before = lambda count: setattr(clock, "now", clock.now + (after_capture_duration if count == 2 else 0))
    try:
        hook.handle("left_down", 121, 232)
        hook.handle("left_up", 121, 232)
        row = runtime.tick()["events"][0]
        assert row["action_executed"] is True and len(controller.calls) == 1
        assert row["after"]["capture_id"] == "frame-2" and len(capture.calls) == 2
        assert row["observation_settled"] is False and row["status"] == "incomplete"
        assert "after_not_settled" in row["gaps"]
        assert ("after_capture_budget_exceeded" in row["gaps"]) is (after_capture_duration > 2)
    finally:
        runtime.close()


def test_delayed_return_does_not_remove_after_identity_permission_checks(tmp_path, setup_adapter):
    co, clock, capture, controller, adapter, _recorder = setup_adapter
    runtime, hook, offered = timing_runtime(tmp_path, setup_adapter)
    click = controller.click_point
    def dispatch(*args, **kwargs):
        raw = click(*args, **kwargs)
        clock.now += .35
        co.fact["process_create_time"] += 1
        return raw
    controller.click_point = dispatch
    try:
        hook.handle("left_down", 121, 232)
        hook.handle("left_up", 121, 232)
        row = runtime.tick()["events"][0]
        assert row["action_executed"] is True and len(controller.calls) == 1
        assert row["status"] == "incomplete" and len(capture.calls) == 1
        assert row["error"]["message"] == "recording_target_identity_or_geometry_changed"
    finally:
        runtime.close()


def test_after_stability_can_use_1500ms_budget_after_a_slow_successful_route(tmp_path, setup_adapter):
    co, clock, capture, controller, adapter, _recorder = setup_adapter
    runtime, hook, offered = timing_runtime(tmp_path, setup_adapter)
    click = controller.click_point
    def dispatch(*args, **kwargs):
        value = click(*args, **kwargs)
        clock.now += .35
        return value
    controller.click_point = dispatch
    capture.before = lambda count: setattr(clock, "now", clock.now + (1.2 if count == 2 else 0))
    try:
        hook.handle("left_down", 121, 232)
        hook.handle("left_up", 121, 232)
        row = runtime.tick()["events"][0]
        assert row["status"] == "recorded" and row["action_executed"] is True
        assert row["timings"]["after_finished_at"] - row["timings"]["after_started_at"] == pytest.approx(1.3)
        assert row["observation_settled"] is True and len(controller.calls) == 1
    finally:
        runtime.close()
