"""Complete-intent scheduling only: every capture/input below is simulated."""
from copy import deepcopy
from asyncio import CancelledError
import json
from threading import Event, Thread

import pytest

from app.function_memory.recording import FunctionMemoryRecorder, _ObservationCaptureFailure


WINDOW = {"handle": 7, "process_id": 11, "process_create_time": 17.0}
OTHER_WINDOW = {**WINDOW, "process_create_time": 18.0}


class Clock:
    def __init__(self):
        self.now = 10.0

    def __call__(self):
        return self.now


def intent(identity="event-1", *, click_kind="single", **changes):
    return {"event_id": identity, "source": "manual_intent", "window_identity": deepcopy(WINDOW),
            "action": {"kind": "click", "click_kind": click_kind, "position": [21, 32]}, **changes}


class Adapter:
    def __init__(self):
        self.trace = []
        self.result = True
        self.capture_error = None
        self.dispatch_error = None
        self.on_capture = None
        self.on_dispatch = None
        self.frame_changes = {}

    def capture(self, event, *, role):
        self.trace.append((event["event_id"], role))
        if self.on_capture:
            self.on_capture(event, role)
        if self.capture_error == role:
            raise OSError(role + " capture unavailable")
        return {"capture_id": event["event_id"] + "-" + role,
                "image_path": "simulated-" + event["event_id"] + "-" + role + ".png",
                "sha256": "a" * 64, "window_identity": deepcopy(WINDOW),
                "observation_settled": True, **deepcopy(self.frame_changes.get(role, {}))}

    def dispatch(self, event):
        self.trace.append((event["event_id"], "dispatch:" + event["action"]["click_kind"]))
        if self.on_dispatch:
            self.on_dispatch(event)
        if self.dispatch_error:
            raise self.dispatch_error
        return deepcopy(self.result)


def recorder(adapter=None, **options):
    adapter = adapter or Adapter()
    clock = options.pop("clock", Clock())
    engine = FunctionMemoryRecorder(capture=adapter.capture, dispatch=adapter.dispatch,
                                   clock=clock, **options)
    engine.start(recording_id="offline-example", window_identity=WINDOW)
    return engine, adapter, clock


@pytest.mark.parametrize("index", range(120))
def test_120_mixed_complete_click_intents_keep_original_order_and_input_facts(index):
    engine, adapter, _clock = recorder()
    event = intent("mixed-" + str(index), click_kind="single" if index % 2 else "double")
    mode = index % 10
    if mode == 2:
        adapter.result = False
    elif mode == 3:
        adapter.result = None
    elif mode == 4:
        adapter.dispatch_error = RuntimeError("input may already have happened")
    elif mode == 5:
        adapter.capture_error = "before"
    elif mode == 6:
        adapter.capture_error = "after"
    elif mode == 7:
        adapter.frame_changes["after"] = {"observation_settled": False}
    elif mode == 8:
        adapter.frame_changes["before"] = {"window_identity": OTHER_WINDOW}
    elif mode == 9:
        adapter.result = {"action_executed": 1}

    result = engine.record_intent(event)
    expected_trace = [(event["event_id"], "before")]
    if mode not in {5, 8}:
        expected_trace.append((event["event_id"], "dispatch:" + event["action"]["click_kind"]))
    if mode in {0, 1, 6, 7}:
        expected_trace.append((event["event_id"], "after"))
    assert adapter.trace == expected_trace
    expected_fact = False if mode in {2, 5, 8} else None if mode in {3, 4, 9} else True
    assert result["action_executed"] is expected_fact
    assert result["status"] == ("recorded" if mode in {0, 1} else
                                 "not_recorded" if mode in {5, 8} else "incomplete")
    assert result["event_id"] == event["event_id"]
    assert result["source"] == "manual_intent" and result["window_identity"] == WINDOW
    assert result["task_effect_verified"] is None and result["automatic_retry_allowed"] is False
    assert result["before"].get("capture_id") == (None if mode == 5 else event["event_id"] + "-before")
    if mode in {0, 1, 7}:
        assert result["after"]["capture_id"] == event["event_id"] + "-after"
    assert engine.record_intent(event)["duplicate"] is True
    assert adapter.trace == expected_trace
    if engine.snapshot()["state"] == "paused":
        engine.resume()
        assert engine.record_intent(event)["duplicate"] is True
        assert adapter.trace == expected_trace
    snapshot = engine.stop()
    assert snapshot["state"] == "stopped" and snapshot["active_event_id"] is None
    assert snapshot["execution_authorized"] is False and snapshot["trial_passed"] is False
    assert len(snapshot["events"]) == 1
    assert json.loads(json.dumps(snapshot)) == snapshot


def test_long_mixed_sequence_reuses_one_owner_and_ignores_recursively_injected_events():
    engine, adapter, _clock = recorder()
    ignored = []
    adapter.on_dispatch = lambda event: ignored.append(engine.record_intent({**event, "injected": True}))
    for index in range(128):
        kind = "single" if index % 2 else "double"
        event = intent("sequence-" + str(index), click_kind=kind)
        assert engine.record_intent(event)["status"] == "recorded"
        assert engine.record_intent(event)["duplicate"] is True
        assert adapter.trace[-3:] == [(event["event_id"], "before"),
                                     (event["event_id"], "dispatch:" + kind), (event["event_id"], "after")]
    assert len(adapter.trace) == 128 * 3
    assert len(engine.snapshot()["events"]) == 128
    assert all(row["reason"] == "self_injected" for row in ignored)


@pytest.mark.parametrize("control", ["pause", "stop"])
@pytest.mark.parametrize("role", ["before", "after"])
def test_capture_callback_can_pause_or_stop_without_fabricating_completion(control, role):
    engine, adapter, _clock = recorder()
    adapter.on_capture = lambda _event, current: getattr(engine, control)() if current == role else None
    result = engine.record_intent(intent())
    assert result["status"] == ("not_recorded" if role == "before" else "incomplete")
    assert result["action_executed"] is (role == "after")
    assert ("paused" if control == "pause" else "stopped") in result["gaps"]
    assert engine.snapshot()["state"] == ("paused" if control == "pause" else "stopped")
    if role == "before":
        assert adapter.trace == [("event-1", "before")]
    previous = deepcopy(adapter.trace)
    assert engine.record_intent(intent("new-paused-event"))["status"] == "not_recorded"
    assert adapter.trace == previous


@pytest.mark.parametrize("control", ["pause", "stop"])
def test_dispatch_interruption_keeps_known_input_and_no_invented_after(control):
    engine, adapter, _clock = recorder()
    observed = []

    def interrupt(_event):
        observed.append(getattr(engine, control)())
        with pytest.raises(ValueError, match="cannot_resume"):
            engine.resume()

    adapter.on_dispatch = interrupt
    result = engine.record_intent(intent())
    assert observed[0]["events"][0]["action_executed"] is None
    assert observed[0]["active_event_id"] == "event-1"
    assert observed[0]["state"] == ("paused" if control == "pause" else "stopping")
    assert result["action_executed"] is True and result["status"] == "incomplete"
    assert result["after"] == {"status": "missing"}
    assert adapter.trace == [("event-1", "before"), ("event-1", "dispatch:single")]


@pytest.mark.parametrize("role", ["before", "after"])
def test_capture_for_a_different_window_is_retained_but_cannot_complete(role):
    engine, adapter, _clock = recorder()
    adapter.frame_changes[role] = {"window_identity": OTHER_WINDOW}
    result = engine.record_intent(intent())
    assert result[role]["window_identity"] == OTHER_WINDOW
    assert role + "_window_identity_changed" in result["gaps"]
    assert result["action_executed"] is (role == "after")
    assert result["status"] != "recorded" and engine.snapshot()["state"] == "paused"


def test_switching_target_window_is_not_recorded_as_another_application():
    engine, adapter, _clock = recorder()
    result = engine.record_intent(intent(window_identity=OTHER_WINDOW))
    assert result["gaps"] == ["window_identity_changed"]
    assert adapter.trace == [] and engine.snapshot()["state"] == "paused"


@pytest.mark.parametrize("result", [1, 0, "true", {}, {"action_executed": 1}, {"action_executed": "false"}])
def test_non_boolean_dispatch_results_are_unknown_not_truthy_success(result):
    engine, adapter, _clock = recorder()
    adapter.result = result
    row = engine.record_intent(intent())
    assert row["action_executed"] is None and row["dispatch_attempted"] is True
    assert row["gaps"] == ["dispatch_result_invalid"] and row["status"] == "incomplete"
    assert len(adapter.trace) == 2 and engine.snapshot()["state"] == "paused"


@pytest.mark.parametrize("result", [True, False, None])
def test_structured_dispatch_result_preserves_exact_tristate_and_original_id(result):
    engine, adapter, _clock = recorder()
    adapter.result = {"action_executed": result, "original_request_id": "real-original-id"}
    row = engine.record_intent(intent())
    assert row["action_executed"] is result
    assert row["dispatch_result"] == adapter.result


@pytest.mark.parametrize("settled", [None, False, 1, "true"])
def test_unsettled_or_invalid_after_cannot_open_the_next_step(settled):
    engine, adapter, _clock = recorder()
    adapter.frame_changes["after"] = {"observation_settled": settled}
    row = engine.record_intent(intent())
    assert row["status"] == "incomplete" and row["action_executed"] is True
    trace = deepcopy(adapter.trace)
    assert engine.record_intent(intent("next"))["status"] == "not_recorded"
    assert adapter.trace == trace and engine.snapshot()["state"] == "paused"


def test_missing_settlement_is_unknown_even_with_a_valid_after_frame():
    adapter = Adapter()
    original = adapter.capture

    def capture(event, *, role):
        frame = original(event, role=role)
        frame.pop("observation_settled")
        return frame

    engine = FunctionMemoryRecorder(capture=capture, dispatch=adapter.dispatch, clock=Clock())
    engine.start(recording_id="missing-settlement", window_identity=WINDOW)
    row = engine.record_intent(intent())
    assert row["observation_settled"] is None and row["gaps"] == ["after_not_settled"]
    assert row["after"]["status"] == "referenced"


@pytest.mark.parametrize("role", ["before", "after"])
@pytest.mark.parametrize("status", ["missing", "failed", "unavailable", "timed_out"])
def test_failed_capture_status_cannot_be_relabelled_as_a_good_frame(role, status):
    engine, adapter, _clock = recorder()
    adapter.frame_changes[role] = {"status": status}
    row = engine.record_intent(intent())
    assert row[role] == {"status": "missing"}
    assert "capturing_" + role + "_failed" in row["gaps"]
    assert row["action_executed"] is (role == "after")
    assert engine.snapshot()["state"] == "paused"


@pytest.mark.parametrize("where", ["received", "before", "after"])
def test_budget_overrun_never_replays_stale_coordinates_or_labels_a_late_frame_complete(where):
    engine, adapter, clock = recorder(max_event_age_ms=300, max_before_age_ms=100, max_after_capture_ms=100)
    event = intent(occurred_at=clock.now)
    if where == "received":
        clock.now += 1
    else:
        def advance(_event, role):
            if role == where:
                clock.now += 1
        adapter.on_capture = advance
    row = engine.record_intent(event)
    assert row["status"] != "recorded" and engine.snapshot()["state"] == "paused"
    assert row["action_executed"] is (where == "after")
    if where == "after":
        assert row["after"]["capture_id"] == "event-1-after"
        assert "after_capture_budget_exceeded" in row["gaps"]
    elif where == "before":
        assert "before_capture_budget_exceeded" in row["gaps"]
    else:
        assert adapter.trace == [] and "stale_intent" in row["gaps"]


@pytest.mark.parametrize("role", ["before", "dispatch", "after"])
def test_concurrent_fast_second_event_is_rejected_without_a_coordinate_queue(role):
    engine, adapter, _clock = recorder()
    entered, release = Event(), Event()
    results = []

    def hold():
        entered.set()
        assert release.wait(3), "test did not release simulated callback"

    if role == "dispatch":
        adapter.on_dispatch = lambda _event: hold()
    else:
        adapter.on_capture = lambda _event, current: hold() if role == current else None
    thread = Thread(target=lambda: results.append(engine.record_intent(intent())), daemon=True)
    thread.start()
    try:
        assert entered.wait(3)
        duplicate = engine.record_intent(intent())
        assert duplicate["duplicate"] is True and duplicate["duplicate_conflict"] is False
        second = engine.record_intent(intent("too-fast", click_kind="double"))
        assert second["gaps"] == ["overlapping_intent"] and second["dispatch_attempted"] is False
        assert engine.snapshot()["state"] == "paused"
        with pytest.raises(ValueError, match="cannot_resume"):
            engine.resume()
    finally:
        release.set()
        thread.join(3)
    assert not thread.is_alive() and len(results) == 1
    assert results[0]["status"] != "recorded"
    assert "overlapping_intent" in results[0]["gaps"]
    assert not any(row[0] == "too-fast" for row in adapter.trace)
    engine.resume()
    assert engine.record_intent(intent("too-fast"))["duplicate"] is True
    assert not any(row[0] == "too-fast" for row in adapter.trace)


def test_same_id_with_different_intent_pauses_without_rewriting_earlier_input_facts():
    engine, adapter, _clock = recorder()
    original = engine.record_intent(intent())
    duplicate = engine.record_intent(intent(click_kind="double"))
    assert duplicate["duplicate_conflict"] is True and engine.snapshot()["state"] == "paused"
    assert engine.snapshot()["events"][0] == original
    assert len(adapter.trace) == 3


@pytest.mark.parametrize("action", [
    {"kind": "mouse_down"}, {"kind": "mouse_up"}, {"kind": "input_sequence", "text": "中文"},
    {"kind": "click", "click_kind": "triple", "position": [1, 2]},
    {"kind": "click", "click_kind": [], "position": [1, 2]},
    {"kind": "click", "click_kind": "single", "position": [True, 2]},
    {"kind": "click", "click_kind": "single", "position": [1, 2], "modifiers": ["ctrl"]},
])
def test_partial_physical_and_unsupported_semantics_are_not_accepted_as_clicks(action):
    engine, adapter, _clock = recorder()
    row = engine.record_intent(intent(action=action))
    assert row["gaps"] == ["unsupported_action"] and adapter.trace == []
    assert engine.snapshot()["state"] == "paused"


def test_injection_is_ignored_before_duplicate_or_busy_handling():
    engine, adapter, _clock = recorder()
    assert engine.record_intent(intent(injected=True))["reason"] == "self_injected"
    assert engine.snapshot()["events"] == [] and adapter.trace == []
    engine.record_intent(intent())
    assert engine.record_intent(intent(injected=True))["reason"] == "self_injected"
    assert len(engine.snapshot()["events"]) == 1 and len(adapter.trace) == 3


def test_snapshots_and_callback_inputs_cannot_mutate_recorded_identity_or_action():
    engine, adapter, _clock = recorder()
    source = intent()
    adapter.on_dispatch = lambda event: event["action"]["position"].__setitem__(0, 999)
    row = engine.record_intent(source)
    source["window_identity"]["handle"] = 999
    row["action"]["position"][0] = 999
    snapshot = engine.snapshot()
    snapshot["window_identity"]["handle"] = 999
    assert engine.snapshot()["window_identity"] == WINDOW
    assert engine.snapshot()["events"][0]["action"]["position"] == [21, 32]


def test_system_exit_leaves_dispatch_unknown_and_releases_only_scheduler_ownership():
    engine, adapter, _clock = recorder()
    adapter.dispatch_error = SystemExit("simulated owner exit")
    with pytest.raises(SystemExit):
        engine.record_intent(intent())
    snapshot = engine.snapshot()
    assert snapshot["state"] == "paused" and snapshot["active_event_id"] is None
    assert snapshot["events"][0]["action_executed"] is None
    engine.resume()
    assert engine.record_intent(intent())["duplicate"] is True
    assert len(adapter.trace) == 2


def test_lifecycle_never_captures_or_dispatches_without_explicit_recording_state():
    adapter = Adapter()
    engine = FunctionMemoryRecorder(capture=adapter.capture, dispatch=adapter.dispatch)
    assert engine.snapshot()["state"] == "idle"
    assert engine.record_intent(intent())["gaps"] == ["recording_not_active"]
    with pytest.raises(ValueError, match="not_started"):
        engine.stop()
    engine.start(recording_id="first", window_identity=WINDOW)
    with pytest.raises(ValueError, match="already_started"):
        engine.start(recording_id="second", window_identity=WINDOW)
    engine.pause()
    assert engine.record_intent(intent("paused"))["status"] == "not_recorded"
    engine.resume()
    assert adapter.trace == []
    engine.stop()
    assert engine.record_intent(intent("stopped"))["status"] == "not_recorded"
    assert engine.stop()["state"] == "stopped" and adapter.trace == []
    engine.start(recording_id="second", window_identity=WINDOW)
    assert engine.snapshot()["events"] == []


class FailingClock(Clock):
    def __init__(self, *, good_calls):
        super().__init__()
        self.good_calls = good_calls
        self.calls = 0
        self.failed = True

    def __call__(self):
        self.calls += 1
        if self.failed and self.calls > self.good_calls:
            raise RuntimeError("simulated clock unavailable")
        return self.now


@pytest.mark.parametrize("stop", [False, True])
def test_capture_and_finish_clock_failure_release_active_and_preserve_original_error(stop):
    clock = FailingClock(good_calls=1)
    engine, adapter, _clock = recorder(clock=clock)
    adapter.capture_error = "before"
    if stop:
        adapter.on_capture = lambda _event, _role: engine.stop()
    row = engine.record_intent(intent())
    assert row["error"]["type"] == "OSError"
    assert row["timing_error"] == {"field": "finished_at", "type": "RuntimeError",
                                    "message": "simulated clock unavailable"}
    assert row["timings"]["finished_at"] is None
    assert "finish_time_unavailable" in row["gaps"]
    assert row["status"] == "not_recorded" and row["action_executed"] is False
    assert engine.snapshot()["active_event_id"] is None
    assert engine.snapshot()["state"] == ("stopped" if stop else "paused")
    clock.failed = False
    if not stop:
        assert engine.resume()["state"] == "recording"
    assert engine.record_intent(intent())["duplicate"] is True
    assert adapter.trace == [("event-1", "before")]


def test_unknown_dispatch_and_finish_clock_failure_remain_unknown_after_resume():
    clock = FailingClock(good_calls=2)
    engine, adapter, _clock = recorder(clock=clock)
    adapter.dispatch_error = RuntimeError("dispatch result unavailable")
    row = engine.record_intent(intent())
    assert row["action_executed"] is None and row["dispatch_attempted"] is True
    assert row["error"]["message"] == "dispatch result unavailable"
    assert row["status"] == "incomplete" and "finish_time_unavailable" in row["gaps"]
    assert engine.snapshot()["active_event_id"] is None
    assert engine.resume()["state"] == "recording"
    clock.failed = False
    duplicate = engine.record_intent(intent())
    assert duplicate["duplicate"] is True and duplicate["action_executed"] is None
    assert adapter.trace == [("event-1", "before"), ("event-1", "dispatch:single")]


@pytest.mark.parametrize("clock_fails", [False, True])
def test_finish_timestamp_is_diagnostic_and_does_not_rewrite_known_input(clock_fails):
    clock = FailingClock(good_calls=5)
    clock.failed = clock_fails
    engine, adapter, _clock = recorder(clock=clock)
    row = engine.record_intent(intent())
    assert row["action_executed"] is True
    assert row["after"]["capture_id"] == "event-1-after"
    assert engine.snapshot()["active_event_id"] is None
    assert row["status"] == ("incomplete" if clock_fails else "recorded")
    if clock_fails:
        assert row["timings"]["finished_at"] is None
        assert row["gaps"] == ["finish_time_unavailable"]
    else:
        assert row["timings"]["finished_at"] == clock.now and row["gaps"] == []
    assert len(adapter.trace) == 3


def test_restarting_same_recording_id_cannot_erase_unknown_event_deduplication():
    engine, adapter, _clock = recorder()
    adapter.result = None
    original = engine.record_intent(intent())
    assert original["action_executed"] is None
    stopped = engine.stop()
    with pytest.raises(ValueError, match="recording_id_already_used"):
        engine.start(recording_id="offline-example", window_identity=WINDOW)
    assert engine.snapshot() == stopped
    duplicate = engine.record_intent(intent())
    assert duplicate["duplicate"] is True and duplicate["action_executed"] is None
    assert adapter.trace == [("event-1", "before"), ("event-1", "dispatch:single")]


def test_different_recording_id_is_explicit_new_teaching_but_used_ids_stay_reserved():
    engine, adapter, _clock = recorder()
    adapter.result = None
    original = engine.record_intent(intent())
    engine.stop()
    new = engine.start(recording_id="new-teaching", window_identity=WINDOW)
    assert new["events"] == [] and new["state"] == "recording"
    adapter.result = True
    assert engine.record_intent(intent())["status"] == "recorded"
    assert original["action_executed"] is None and original["recording_id"] == "offline-example"
    new_stopped = engine.stop()
    for used in ("offline-example", "new-teaching"):
        with pytest.raises(ValueError, match="recording_id_already_used"):
            engine.start(recording_id=used, window_identity=WINDOW)
        assert engine.snapshot() == new_stopped
    assert len(adapter.trace) == 5


class FailAtClock(Clock):
    def __init__(self, call, *, persistent=False, error_type=RuntimeError):
        super().__init__()
        self.call, self.persistent, self.error_type = call, persistent, error_type
        self.calls = 0
        self.on_failure = None

    def __call__(self):
        self.calls += 1
        if self.calls == self.call or self.persistent and self.calls > self.call:
            if self.on_failure:
                self.on_failure()
            raise self.error_type("simulated timestamp failure")
        return self.now


def assert_timing_gap(row, field):
    assert row["timings"][field] is None
    assert any(item["field"] == field for item in row["timing_errors"])
    assert "error" not in row
    assert not any(item.endswith("_failed") for item in row["gaps"])
    assert row["task_effect_verified"] is None and row["automatic_retry_allowed"] is False
    assert json.loads(json.dumps(row, allow_nan=False)) == row


@pytest.mark.parametrize("persistent", [False, True])
@pytest.mark.parametrize("stop", [False, True])
def test_successful_before_capture_survives_timestamp_failure_without_dispatch(persistent, stop):
    clock = FailAtClock(2, persistent=persistent)
    engine, adapter, _clock = recorder(clock=clock)
    if stop:
        adapter.on_capture = lambda _event, _role: engine.stop()
    row = engine.record_intent(intent())
    assert row["before"]["capture_id"] == "event-1-before"
    assert row["before"]["window_identity"] == WINDOW
    assert row["action_executed"] is False and row["dispatch_attempted"] is False
    assert row["status"] == "not_recorded"
    assert_timing_gap(row, "before_finished_at")
    assert adapter.trace == [("event-1", "before")]
    assert engine.snapshot()["active_event_id"] is None
    assert engine.snapshot()["state"] == ("stopped" if stop else "paused")
    calls = clock.calls
    assert engine.record_intent(intent())["duplicate"] is True
    assert clock.calls == calls and len(adapter.trace) == 1


@pytest.mark.parametrize("persistent", [False, True])
@pytest.mark.parametrize("executed", [True, False, None])
@pytest.mark.parametrize("structured", [False, True])
def test_returned_dispatch_fact_survives_timestamp_failure_exactly(persistent, executed, structured):
    clock = FailAtClock(3, persistent=persistent)
    engine, adapter, _clock = recorder(clock=clock)
    adapter.result = ({"action_executed": executed, "original_request_id": "original-dispatch"}
                      if structured else executed)
    row = engine.record_intent(intent())
    assert row["action_executed"] is executed
    assert row["dispatch_result"] == adapter.result and row["dispatch_attempted"] is True
    assert row["before"]["capture_id"] == "event-1-before" and row["after"] == {"status": "missing"}
    assert row["status"] == "incomplete"
    assert_timing_gap(row, "dispatch_finished_at")
    assert engine.snapshot()["state"] == "paused" and engine.snapshot()["active_event_id"] is None
    assert engine.resume()["state"] == "recording"
    calls = clock.calls
    duplicate = engine.record_intent(intent())
    assert duplicate["duplicate"] is True and duplicate["action_executed"] is executed
    assert clock.calls == calls
    assert adapter.trace == [("event-1", "before"), ("event-1", "dispatch:single")]


@pytest.mark.parametrize("persistent", [False, True])
@pytest.mark.parametrize("settled", [True, False, None])
def test_successful_after_capture_and_settlement_survive_timestamp_failure(persistent, settled):
    clock = FailAtClock(5, persistent=persistent)
    engine, adapter, _clock = recorder(clock=clock)
    adapter.frame_changes["after"] = {"observation_settled": settled}
    row = engine.record_intent(intent())
    assert row["action_executed"] is True and row["dispatch_result"] is True
    assert row["before"]["capture_id"] == "event-1-before"
    assert row["after"]["capture_id"] == "event-1-after" and row["observation_settled"] is settled
    assert row["status"] == "incomplete"
    assert_timing_gap(row, "after_finished_at")
    assert engine.snapshot()["state"] == "paused" and engine.snapshot()["active_event_id"] is None
    assert len(adapter.trace) == 3


@pytest.mark.parametrize("persistent", [False, True])
def test_after_start_timestamp_failure_keeps_input_and_does_not_call_capture(persistent):
    clock = FailAtClock(4, persistent=persistent)
    engine, adapter, _clock = recorder(clock=clock)
    row = engine.record_intent(intent())
    assert row["action_executed"] is True and row["dispatch_result"] is True
    assert row["after"] == {"status": "missing"} and row["status"] == "incomplete"
    assert_timing_gap(row, "after_started_at")
    assert engine.snapshot()["active_event_id"] is None and engine.snapshot()["state"] == "paused"
    assert adapter.trace == [("event-1", "before"), ("event-1", "dispatch:single")]


@pytest.mark.parametrize("call,field", [(4, "after_started_at"), (6, "finished_at")])
@pytest.mark.parametrize("error_type", [KeyboardInterrupt, SystemExit])
@pytest.mark.parametrize("stop", [False, True])
def test_clock_cancellation_at_after_start_or_finish_keeps_facts_and_releases_owner(call, field, error_type, stop):
    clock = FailAtClock(call, error_type=error_type)
    engine, adapter, _clock = recorder(clock=clock)
    if stop:
        clock.on_failure = engine.stop
    with pytest.raises(error_type, match="simulated timestamp failure"):
        engine.record_intent(intent())
    snapshot = engine.snapshot()
    row = snapshot["events"][0]
    assert row["action_executed"] is True and row["dispatch_result"] is True
    assert row["before"]["capture_id"] == "event-1-before"
    assert row["status"] == "incomplete"
    assert_timing_gap(row, field)
    assert snapshot["active_event_id"] is None and snapshot["state"] == ("stopped" if stop else "paused")
    assert len(adapter.trace) == (2 if call == 4 else 3)
    assert engine.record_intent(intent())["duplicate"] is True


def test_persistently_cancelling_finish_clock_cannot_keep_scheduler_ownership():
    clock = FailAtClock(4, persistent=True, error_type=SystemExit)
    engine, adapter, _clock = recorder(clock=clock)
    clock.on_failure = engine.stop
    with pytest.raises(SystemExit):
        engine.record_intent(intent())
    snapshot = engine.snapshot()
    row = snapshot["events"][0]
    assert row["action_executed"] is True
    assert {item["field"] for item in row["timing_errors"]} == {"after_started_at", "finished_at"}
    assert snapshot["state"] == "stopped" and snapshot["active_event_id"] is None
    assert engine.record_intent(intent())["duplicate"] is True
    assert len(adapter.trace) == 2


@pytest.mark.parametrize("executed", [True, False, None])
def test_healthy_timestamps_and_input_tristate_remain_independent(executed):
    engine, adapter, clock = recorder()
    adapter.result = executed
    row = engine.record_intent(intent())
    assert row["action_executed"] is executed and row["dispatch_result"] is executed
    assert "timing_errors" not in row and "timing_error" not in row and "error" not in row
    assert all(value == clock.now for value in row["timings"].values())
    assert row["status"] == ("recorded" if executed is True else "incomplete")
    assert len(adapter.trace) == (3 if executed is True else 2)


def test_one_failed_timestamp_requires_explicit_resume_and_a_new_intent_to_continue():
    clock = FailAtClock(3)
    engine, adapter, _clock = recorder(clock=clock)
    first = engine.record_intent(intent())
    assert first["action_executed"] is True and engine.snapshot()["state"] == "paused"
    assert engine.record_intent(intent("blocked"))["dispatch_attempted"] is False
    assert len(adapter.trace) == 2
    engine.resume()
    assert engine.record_intent(intent())["duplicate"] is True
    assert engine.record_intent(intent("new-intent"))["status"] == "recorded"
    assert adapter.trace == [("event-1", "before"), ("event-1", "dispatch:single"),
                             ("new-intent", "before"), ("new-intent", "dispatch:single"), ("new-intent", "after")]


@pytest.mark.parametrize("change", [
    {"physical_down_at": True}, {"physical_up_at": float("inf")},
    {"physical_up_at": 9.9}, {"physical_down_at": 9.9},
    {"intent_ready_at": 10.1}, {"queued_at": 10.2},
])
def test_physical_boundaries_and_queue_times_cannot_be_reordered_or_relabelled(change):
    engine, adapter, clock = recorder()
    clock.now = 10.35
    event = intent(occurred_at=10.0, physical_down_at=10.0, physical_up_at=10.3,
                   intent_ready_at=10.3, queued_at=10.31)
    event.update(change)
    with pytest.raises(ValueError):
        engine.record_intent(event)
    assert adapter.trace == [] and engine.snapshot()["events"] == []


def test_completed_intent_time_preserves_physical_provenance_and_duplicate_identity():
    engine, adapter, clock = recorder()
    clock.now = 10.4
    event = intent(occurred_at=10.0, physical_down_at=10.0, physical_up_at=10.35,
                   intent_ready_at=10.35, queued_at=10.37)
    original = engine.record_intent(event)
    assert original["status"] == "recorded" and original["action_executed"] is True
    assert original["intent_time_basis"] == "intent_ready_at"
    for key in ("occurred_at", "physical_down_at", "physical_up_at", "intent_ready_at", "queued_at"):
        assert original[key] == original["timings"][key] == event[key]
    altered = {**event, "intent_ready_at": 10.36}
    duplicate = engine.record_intent(altered)
    assert duplicate["duplicate"] is True and duplicate["duplicate_conflict"] is True
    assert engine.snapshot()["state"] == "paused" and engine.snapshot()["events"][0] == original
    assert len(adapter.trace) == 3


def interrupted_observation(frame):
    return {**frame, "observation_settled": None,
        "observation_samples": [{"capture_id": frame["capture_id"], "sha256": frame["sha256"]}]}


@pytest.mark.parametrize("error_type", [KeyboardInterrupt, SystemExit, CancelledError])
@pytest.mark.parametrize("stop", [False, True])
def test_original_observation_cancellation_survives_a_second_finish_clock_cancellation(error_type, stop):
    clock = FailAtClock(5, persistent=True, error_type=SystemExit)
    engine, adapter, _clock = recorder(clock=clock)
    original_error = error_type("original post-capture clock cancellation")
    capture = adapter.capture
    def interrupted(event, *, role):
        frame = capture(event, role=role)
        if role == "after":
            raise _ObservationCaptureFailure(interrupted_observation(frame), error=original_error, stage="clock")
        return frame
    engine._capture = interrupted
    if stop:
        clock.on_failure = engine.stop
    with pytest.raises(error_type) as caught:
        engine.record_intent(intent())
    assert caught.value is original_error
    state = engine.snapshot()
    row = state["events"][0]
    assert row["action_executed"] is True and row["dispatch_result"] is True
    assert row["before"]["capture_id"] == "event-1-before" and row["after"]["capture_id"] == "event-1-after"
    assert row["observation_settled"] is None and row["status"] == "incomplete"
    assert {entry["field"] for entry in row["timing_errors"]} == {"after_observation_at", "finished_at"}
    assert "error" not in row and not any(gap.endswith("_failed") for gap in row["gaps"])
    assert state["active_event_id"] is None and state["state"] == ("stopped" if stop else "paused")
    assert engine.record_intent(intent())["duplicate"] is True
    assert len(adapter.trace) == 3


@pytest.mark.parametrize("error_type", [RuntimeError, KeyboardInterrupt])
def test_untyped_capture_error_attributes_cannot_publish_a_successful_after_frame(error_type):
    engine, adapter, _clock = recorder()
    error = error_type("ordinary capture failure")
    capture = adapter.capture
    def failed(event, *, role):
        frame = capture(event, role=role)
        if role == "after":
            error.frame = interrupted_observation(frame)
            raise error
        return frame
    engine._capture = failed
    if isinstance(error, Exception):
        row = engine.record_intent(intent())
    else:
        with pytest.raises(error_type) as caught:
            engine.record_intent(intent())
        assert caught.value is error
        row = engine.snapshot()["events"][0]
    assert row["after"] == {"status": "missing"} and row["action_executed"] is True
    assert row["status"] == "incomplete" and row["error"]["type"] == error_type.__name__
    assert engine.snapshot()["active_event_id"] is None


@pytest.mark.parametrize("change", ["settled", "missing_reference", "missing_samples", "different_last_sample"])
def test_observation_carrier_requires_a_valid_incomplete_frame_and_matching_last_sample(change):
    engine, adapter, _clock = recorder()
    capture = adapter.capture
    def invalid(event, *, role):
        frame = capture(event, role=role)
        if role == "after":
            frame = interrupted_observation(frame)
            if change == "settled": frame["observation_settled"] = True
            elif change == "missing_reference": frame.pop("capture_id")
            elif change == "missing_samples": frame["observation_samples"] = []
            else: frame["observation_samples"][-1]["capture_id"] = "another-capture"
            raise _ObservationCaptureFailure(frame, error=RuntimeError("original capture failure"), stage="capture")
        return frame
    engine._capture = invalid
    row = engine.record_intent(intent())
    assert row["after"] == {"status": "missing"} and row["action_executed"] is True
    assert row["status"] == "incomplete" and row["error"]["type"] == "ValueError"
    assert engine.snapshot()["active_event_id"] is None


@pytest.mark.parametrize("change", ["late", "missing_interval", "contradictory_interval", "missing_stamp", "false_stamp",
    "wrong_count", "partial", "missing_release", "wrong_button", "unknown_within", "backwards", "bad_time"])
def test_shared_double_dispatch_proof_rejects_unproven_or_contradictory_sequences(change):
    from app.function_memory.recording import valid_double_dispatch
    from tests.test_recorded_click import double_dispatch
    raw = double_dispatch()
    assert valid_double_dispatch(raw) is True
    if change == "late": raw = double_dispatch(650)
    elif change == "missing_interval": raw.pop("double_click_dispatch_interval_ms")
    elif change == "contradictory_interval": raw["double_click_dispatch_interval_ms"] = 250
    elif change == "missing_stamp": raw["click_events"][1]["down"].pop("dispatched_monotonic_ns")
    elif change == "false_stamp": raw["click_events"][1]["down"]["dispatched_monotonic_ns"] = True
    elif change == "wrong_count": raw["click_count"] = True
    elif change == "partial": raw["click_events"] = raw["click_events"][:1]
    elif change == "missing_release": raw["click_events"][1].pop("up")
    elif change == "wrong_button": raw["click_events"][1]["up"]["button"] = "right"
    elif change == "unknown_within": raw["double_click_within_system_interval"] = None
    elif change == "backwards": raw["click_events"][1]["down"]["dispatched_monotonic_ns"] = 1
    else: raw["double_click_time_ms"] = True
    assert valid_double_dispatch(raw) is False


@pytest.mark.parametrize("change", ["missing_native", "wrong_order", "long_press", "drag", "full_width_radius"])
def test_invalid_physical_double_is_rejected_before_any_capture_or_input(change):
    from tests.test_recorded_click import Clock as PhysicalClock, double_intent
    engine, adapter, clock = recorder()
    event = double_intent(PhysicalClock())
    if change == "missing_native": event["physical_clicks"][0].pop("native_down_time_ms")
    elif change == "wrong_order": event["physical_clicks"][0]["native_up_time_ms"] = 1080
    elif change == "long_press": event["physical_clicks"][1]["native_up_time_ms"] = 1700
    elif change == "drag": event["physical_clicks"][1]["up_position"][0] += 6
    else: event["physical_clicks"][1]["down_position"][0] += 2
    with pytest.raises(ValueError, match="double_click_physical_invalid"):
        engine.record_intent(event)
    assert adapter.trace == [] and engine.snapshot()["events"] == []
