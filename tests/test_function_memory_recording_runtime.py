"""Session recording integration with the maintained owner and a fake hook."""
from copy import deepcopy
from asyncio import CancelledError
import json

import pytest

from app.core.json_snapshot import read_json_snapshot
from app.function_memory.recording_runtime import RecordingRuntime
from tests.test_recorded_click import setup_adapter, intent, IDENTITY, RECT, fail_observation, double_intent, double_dispatch


class Hook:
    def __init__(self, **options):
        self.options = options
        self.state, self.cleanup, self.fail_close, self.fail_start = "initial", True, False, False

    def start(self):
        self.state, self.cleanup = "recording", False
        if self.fail_start: raise OSError("hook start failed")

    def pause(self): self.state = "paused"
    def resume(self, *, click_kind=None):
        self.state = "recording"
        if click_kind is not None: self.options["click_kind"] = click_kind

    def close(self):
        if self.fail_close: raise RuntimeError("function_memory_hook_cleanup_pending")
        self.state, self.cleanup = "closed", True

    def snapshot(self):
        return {"state": self.state, "cleanup_verified": self.cleanup, "native_thread_alive": False}


def runtime(tmp_path, setup_adapter, *, authorized=True, idle=True):
    co, clock, capture, controller, adapter, _recorder = setup_adapter
    hooks = []
    gates = {"authorized": authorized, "idle": idle}
    def factory(**options):
        hook = Hook(**options)
        hooks.append(hook)
        return hook
    engine = RecordingRuntime(tmp_path / "session", co, hook_factory=factory,
        input_authorized=lambda: gates["authorized"], idle=lambda: gates["idle"], adapter=adapter, clock=clock)
    return engine, hooks, gates, clock, capture, controller


def start(engine):
    return engine.handle({"action": "start", "recording_id": "lesson-1", "goal": "Open record"})


def receipt(tmp_path, event_id="click-1"):
    return read_json_snapshot(tmp_path / "session/function-recordings/lesson-1/events" / (event_id + ".json"))


def test_session_single_click_receipt_is_distinct_and_published_unknown_before_controller(tmp_path, setup_adapter):
    engine, hooks, gates, clock, capture, controller = runtime(tmp_path, setup_adapter)
    status = start(engine)
    assert status["state"] == "recording" and status["owns_input"] is True
    assert hooks[0].options["window_identity"] == IDENTITY and hooks[0].options["window_rect"] == RECT
    observed = []
    controller.before = lambda: observed.append(receipt(tmp_path))
    assert hooks[0].options["on_intent"](intent(clock)) is True
    status = engine.tick()
    original = receipt(tmp_path)
    assert observed[0]["status"] == "dispatching" and observed[0]["action_executed"] is None
    assert observed[0]["before"]["capture_id"] == "frame-1"
    assert original["contract_version"] == "function_memory_demonstration_receipt.v1"
    assert original["source"] == "manual_click" and original["goal"] == "Open record"
    assert original["action_executed"] is True and original["observation_settled"] is True
    assert original["status"] == "recorded" and original["gaps"] == []
    assert original["window_identity"] == IDENTITY and original["window_rect"] == RECT
    assert original["original_dispatch"] == {"clicked": True}
    assert original["task_effect_verified"] is None and status["trial_passed"] is False
    assert "response" not in original and "execution_request_id" not in original
    assert status["receipts"][0]["path"] == "function-recordings/lesson-1/events/click-1.json"
    final = engine.close()
    assert final["state"] == "stopped" and not final["owns_input"] and final["hook_cleanup_verified"]


def test_100_single_clicks_keep_one_owner_and_one_dispatch_each(tmp_path, setup_adapter):
    engine, hooks, gates, clock, capture, controller = runtime(tmp_path, setup_adapter)
    start(engine)
    for index in range(100):
        identity = "click-" + str(index)
        assert engine.offer_intent(intent(clock, identity)) is True
        status = engine.tick()
        value = receipt(tmp_path, identity)
        assert value["event_id"] == identity and value["status"] == "recorded"
        assert value["before"]["capture_id"] != value["after"]["capture_id"]
    assert len(controller.calls) == 100 and len(capture.calls) == 300
    assert len({row[2] for row in controller.calls}) == 1
    assert len(status["receipts"]) == 100
    engine.close()


@pytest.mark.parametrize("gate", ["authorized", "idle", "coordinator"])
def test_start_cannot_change_or_bypass_existing_authorization_or_busy_state(tmp_path, setup_adapter, gate):
    engine, hooks, gates, clock, capture, controller = runtime(tmp_path, setup_adapter)
    if gate == "coordinator": setup_adapter[0]._automatic_safety_interception = True
    else: gates[gate] = False
    with pytest.raises(PermissionError): start(engine)
    assert not hooks and not controller.calls and not capture.calls
    assert not (tmp_path / "session/function-recordings").exists()
    assert setup_adapter[0]._automatic_safety_interception is (gate == "coordinator")


@pytest.mark.parametrize("state", ["paused", "stopped"])
def test_paused_or_stopped_hook_events_never_capture_or_input(tmp_path, setup_adapter, state):
    engine, hooks, gates, clock, capture, controller = runtime(tmp_path, setup_adapter)
    start(engine)
    engine.handle({"action": "pause" if state == "paused" else "stop"})
    assert engine.offer_intent(intent(clock)) is False and engine.tick() is None
    assert not capture.calls and not controller.calls
    engine.close()


def test_overflow_cancels_accepted_but_unprocessed_coordinates_instead_of_queuing(tmp_path, setup_adapter):
    engine, hooks, gates, clock, capture, controller = runtime(tmp_path, setup_adapter)
    start(engine)
    assert engine.offer_intent(intent(clock)) is True
    assert engine.offer_intent(intent(clock, "too-fast")) is False
    status = engine.tick()
    assert status["state"] == "paused" and status["queue_size"] == 0
    assert status["interrupt_reason"] == "recording_queue_overflow"
    assert receipt(tmp_path)["action_executed"] is False
    assert not controller.calls and not capture.calls
    engine.close()


def test_new_intent_during_before_capture_interrupts_without_controller_input(tmp_path, setup_adapter):
    engine, hooks, gates, clock, capture, controller = runtime(tmp_path, setup_adapter)
    start(engine)
    capture.before = lambda _count: engine.offer_intent(intent(clock, "during-capture"))
    assert engine.offer_intent(intent(clock)) is True
    status = engine.tick()
    assert status["state"] == "paused" and status["interrupt_reason"] == "overlapping_intent"
    assert receipt(tmp_path)["action_executed"] is False and not controller.calls
    engine.close()


@pytest.mark.parametrize("failure", ["unknown", "known_false", "after_capture"])
def test_failure_receipts_keep_original_facts_and_never_retry_after_resume(tmp_path, setup_adapter, failure):
    engine, hooks, gates, clock, capture, controller = runtime(tmp_path, setup_adapter)
    start(engine)
    if failure == "after_capture": capture.fail_at = 2
    else:
        controller.error = RuntimeError("simulated dispatch error")
        if failure == "known_false": controller.error.click_sequence = {"input_attempted": False}
    assert engine.offer_intent(intent(clock)) is True
    status = engine.tick()
    fact = True if failure == "after_capture" else False if failure == "known_false" else None
    assert receipt(tmp_path)["action_executed"] is fact
    assert status["state"] == "paused" and len(controller.calls) == 1
    engine.handle({"action": "resume"})
    assert engine.offer_intent(intent(clock)) is False
    engine.tick()
    assert len(controller.calls) == 1
    engine.close()


def test_hook_cleanup_failure_retains_occupancy_until_verified_retry(tmp_path, setup_adapter):
    engine, hooks, gates, clock, capture, controller = runtime(tmp_path, setup_adapter)
    start(engine)
    hooks[0].fail_close = True
    status = engine.handle({"action": "stop"})
    assert status["state"] == "cleanup_pending" and status["owns_input"] is True
    with pytest.raises(RuntimeError, match="cleanup_pending"): engine.close()
    with pytest.raises(ValueError, match="owns_input"):
        engine.admit("other", {"kind": "select"})
    hooks[0].fail_close = False
    assert engine.close()["owns_input"] is False


def test_recording_admission_blocks_competing_input_but_retains_read_and_stop_controls(tmp_path, setup_adapter):
    engine, hooks, gates, clock, capture, controller = runtime(tmp_path, setup_adapter)
    start(engine)
    for command in ({"kind": "select"}, {"kind": "step"}, {"kind": "task_plan", "request": {"action": "start"}}):
        with pytest.raises(ValueError, match="owns_input"): engine.admit("other", command)
    for command in ({"kind": "capture"}, {"kind": "close"}, {"kind": "function_recording"},
                    {"kind": "task_plan", "request": {"action": "cancel"}}):
        assert engine.admit("read", command) is None
    engine.close()


@pytest.mark.parametrize("kind", ["double", "drag", "held"])
def test_unsupported_physical_semantics_interrupt_instead_of_becoming_single_click(tmp_path, setup_adapter, kind):
    engine, hooks, gates, clock, capture, controller = runtime(tmp_path, setup_adapter)
    start(engine)
    event = intent(clock)
    event["action"]["click_kind"] = kind
    assert engine.offer_intent(event) is False
    assert engine.tick()["state"] == "paused"
    assert not controller.calls and not capture.calls
    engine.close()


def test_injected_events_are_excluded_and_new_recording_id_cannot_clear_same_session_unknowns(tmp_path, setup_adapter):
    engine, hooks, gates, clock, capture, controller = runtime(tmp_path, setup_adapter)
    start(engine)
    assert engine.offer_intent(intent(clock, injected=True)) is False
    assert engine.status()["events"] == [] and engine.status()["state"] == "recording"
    engine.close()
    with pytest.raises(ValueError, match="already_used"): start(engine)


def test_resume_rechecks_selected_window_identity_and_cannot_rebind_to_other_window(tmp_path, setup_adapter):
    engine, hooks, gates, clock, capture, controller = runtime(tmp_path, setup_adapter)
    start(engine)
    engine.handle({"action": "pause"})
    setup_adapter[0].fact["process_create_time"] += 1
    with pytest.raises(ValueError, match="target_changed"): engine.handle({"action": "resume"})
    assert engine.status()["state"] == "paused" and not controller.calls
    engine.close()


@pytest.mark.parametrize("error_type", [RuntimeError, KeyboardInterrupt, SystemExit, CancelledError])
@pytest.mark.parametrize("successful_after", [False, True])
def test_tick_persists_original_after_on_observation_cancellation_without_completing_or_replaying(
        tmp_path, setup_adapter, monkeypatch, error_type, successful_after):
    engine, hooks, gates, clock, capture, controller = runtime(tmp_path, setup_adapter)
    co = setup_adapter[0]
    capture.write_images = True
    start(engine)
    error = error_type("original adapter observation cancelled")
    fail_observation(monkeypatch, engine.adapter, capture, clock,
        stage="clock" if successful_after else "capture", error=error, samples=1 if successful_after else 0)
    event = intent(clock)
    assert engine.offer_intent(event) is True
    if isinstance(error, Exception):
        engine.tick()
    else:
        with pytest.raises(error_type) as caught:
            engine.tick()
        assert caught.value is error
    original = receipt(tmp_path)
    status = engine.status()
    assert original["before"]["capture_id"] == "frame-1" and original["action_executed"] is True
    assert original["dispatch_attempted"] is True and original["original_dispatch"] == {"clicked": True}
    assert original["status"] == "incomplete" and original["observation_settled"] is None
    if successful_after:
        assert original["after"]["capture_id"] == "frame-2"
        assert original["after"]["observation_samples"] == [{"capture_id": "frame-2", "sha256": original["after"]["sha256"]}]
        assert original["after"]["observation_error"]["stage"] == "clock"
        from pathlib import Path
        from hashlib import sha256
        assert sha256(Path(original["after"]["image_path"]).read_bytes()).hexdigest() == original["after"]["sha256"]
    else:
        assert original["after"] == {"status": "missing"}
    assert status["state"] == "paused" and status["processing"] is False
    assert status["active_event_id"] is None and status["queue_size"] == 0
    assert co._busy is False and co._owner.call(lambda: True) is True
    assert len(controller.calls) == 1
    from app.function_memory.demonstration import propose_demonstration_step
    library = tmp_path / "candidate-library"
    with pytest.raises(ValueError, match="function_demonstration_incomplete"):
        propose_demonstration_step(engine.session, library, {"recording_id": "lesson-1", "event_id": "click-1",
            "goal": "Open record", "target_bbox": [1, 1, 10, 10], "anchor_bbox": [20, 20, 10, 10]})
    assert not library.exists()
    monkeypatch.undo()
    engine.handle({"action": "resume"})
    assert engine.offer_intent(event) is False
    engine.tick()
    assert len(controller.calls) == 1 and receipt(tmp_path)["after"] == original["after"]
    final = engine.close()
    assert final["processing"] is False and final["active_event_id"] is None
    assert final["owns_input"] is False and final["hook_cleanup_verified"] is True


def test_explicit_double_runtime_receipt_is_one_event_and_resume_preserves_selected_mode(tmp_path, setup_adapter):
    engine, hooks, gates, clock, capture, controller = runtime(tmp_path, setup_adapter)
    controller.result = double_dispatch()
    result = engine.handle({"action": "start", "recording_id": "lesson-1", "click_kind": "double"})
    assert result["click_kind"] == hooks[0].options["click_kind"] == "double"
    event = double_intent(clock, "click-1")
    assert engine.offer_intent(event) is True
    result = engine.tick()
    original = receipt(tmp_path)
    assert original["status"] == "recorded" and original["click_semantics_preserved"] is True
    assert original["physical_clicks"] == event["physical_clicks"]
    assert original["double_click_settings"] == event["double_click_settings"]
    assert original["action"]["click_kind"] == "double" and controller.options == [2]
    engine.handle({"action": "pause"})
    assert engine.status()["can_change_click_kind"] is True
    assert engine.handle({"action": "resume"})["click_kind"] == "double"
    engine.handle({"action": "pause"})
    assert engine.handle({"action": "resume", "click_kind": "single"})["click_kind"] == "single"
    assert hooks[0].options["click_kind"] == "single"
    engine.close()


@pytest.mark.parametrize("block", ["recording", "pending_pair", "pending_gesture", "processing", "queued", "unknown"])
def test_click_kind_change_requires_paused_and_no_unsettled_or_unknown_input(tmp_path, setup_adapter, monkeypatch, block):
    engine, hooks, gates, clock, capture, controller = runtime(tmp_path, setup_adapter)
    start(engine)
    if block == "unknown":
        controller.error = RuntimeError("input outcome unknown")
        assert engine.offer_intent(intent(clock)) is True
        engine.tick()
    elif block != "recording":
        engine.handle({"action": "pause"})
    if block in {"pending_pair", "pending_gesture"}:
        snapshot = hooks[0].snapshot
        monkeypatch.setattr(hooks[0], "snapshot", lambda: {**snapshot(), block: {"owned": True}})
    if block == "processing": engine._processing.set()
    if block == "queued": engine._queue.put_nowait(intent(clock, "queued"))
    assert engine.status()["can_change_click_kind"] is False
    with pytest.raises(ValueError, match="mode_change_unsettled"):
        engine.handle({"action": "resume", "click_kind": "double"})
    assert engine.status()["click_kind"] == "single"
    engine._processing.clear()
    monkeypatch.undo()
    engine.close()


@pytest.mark.parametrize("error_type", [KeyboardInterrupt, SystemExit, CancelledError])
def test_double_tick_keeps_after_and_original_cancellation_without_replaying(tmp_path, setup_adapter, monkeypatch, error_type):
    engine, hooks, gates, clock, capture, controller = runtime(tmp_path, setup_adapter)
    controller.result = double_dispatch()
    capture.write_images = True
    engine.handle({"action": "start", "recording_id": "lesson-1", "click_kind": "double"})
    error = error_type("double post-capture cancelled")
    fail_observation(monkeypatch, engine.adapter, capture, clock, stage="clock", error=error)
    event = double_intent(clock, "click-1")
    assert engine.offer_intent(event) is True
    with pytest.raises(error_type) as caught:
        engine.tick()
    assert caught.value is error
    original = receipt(tmp_path)
    assert original["action_executed"] is True and original["click_semantics_preserved"] is True
    assert original["after"]["capture_id"] == "frame-2" and original["status"] == "incomplete"
    assert original["physical_clicks"] == event["physical_clicks"] and controller.options == [2]
    monkeypatch.undo()
    engine.handle({"action": "resume"})
    assert engine.offer_intent(event) is False
    engine.tick()
    assert controller.options == [2] and engine.status()["active_event_id"] is None
    assert engine.close()["owns_input"] is False
