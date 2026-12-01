"""Real owner/input scopes with injected capture, identity and controller only."""
from copy import deepcopy
from asyncio import CancelledError
from hashlib import sha256
from pathlib import Path
from threading import Event, RLock, get_ident
from types import SimpleNamespace

import pytest

from app.core.local_input_policy import require_local_operator_input
from app.execution.recorded_click import RecordedClickAdapter
from app.execution.single_step_runtime_owner import SerialRuntimeOwner
from app.function_memory.recording import FunctionMemoryRecorder


IDENTITY = {"handle": 7, "process_id": 11, "process_create_time": 17.0}
NATIVE = {"contract_version": "windows_native_identity_observation_v1", "provider": "windows_native_identity",
    "status": "observed", "target_window_handle": 7, "process_id": 11,
    "process_create_time": 17.0, "executable_path": "C:\\Apps\\Records.exe"}
RECT = [100, 200, 180, 260]


class Clock:
    def __init__(self):
        self.now = 10.0

    def __call__(self):
        return self.now

    def wait(self, amount):
        self.now += amount
        return False


class Coordinator:
    def __init__(self):
        self._owner = SerialRuntimeOwner(initializer=lambda: None, finalizer=lambda: None)
        self._guard, self._cancel_wait = RLock(), Event()
        self._busy, self._shutdown, self._attached = False, False, False
        self._automatic_safety_interception = False
        self._phase, self._runtime, self._factory_outcome_unknown = "idle", None, False
        self.bound = SimpleNamespace(handle=7, process_id=11,
            rect=SimpleNamespace(left=100, top=200, right=180, bottom=260))
        self.fact = deepcopy(NATIVE)
        self.manager = SimpleNamespace(get_bound_window=lambda: self.bound)
        self.trace = []

    def _windows(self):
        return self.manager

    def _require_host_ready(self, **_kwargs):
        return None

    def _begin(self, phase):
        if self._busy or self._phase != phase:
            raise PermissionError("busy")
        self._busy = True
        self._cancel_wait.clear()

    def _end(self):
        self._busy = False


class Controller:
    def __init__(self, co):
        self.co, self.calls, self.result, self.error = co, [], {"clicked": True}, None
        self.before = None
        self.options = []

    def click_point(self, x, y, **options):
        assert get_ident() == self.co._owner.thread_id
        assert require_local_operator_input(self.co.manager) is True
        assert options["click_count"] in {1, 2} and options["settle_ms"] == 0
        self.options.append(options["click_count"])
        self.calls.append((x, y, get_ident()))
        if self.before:
            self.before()
        assert options["pre_input_validator"]() is True
        self.co.trace.append("dispatch")
        if self.error:
            raise self.error
        return deepcopy(self.result)


class Capturer:
    def __init__(self, co, root):
        self.co, self.root = co, Path(root)
        self.calls, self.before, self.fail_at, self.changing = [], None, None, False
        self.write_images = False

    def __call__(self, _co, handle, pid):
        assert (handle, pid) == (7, 11)
        assert get_ident() == self.co._owner.thread_id
        assert require_local_operator_input(self.co.manager) is False
        self.calls.append(get_ident())
        self.co.trace.append("capture")
        if self.before:
            self.before(len(self.calls))
        if len(self.calls) == self.fail_at:
            raise OSError("simulated capture failure")
        frame = {"capture_id": "frame-" + str(len(self.calls)),
            "image_path": str(self.root / (str(len(self.calls)) + ".png")),
            "sha256": format(len(self.calls) if self.changing else 1, "064x"),
            "window_identity": deepcopy(IDENTITY), "window_rect": list(RECT),
            "image_size": {"width": 80, "height": 60}, "application": {"executable_name": "Records.exe"}}
        if self.write_images:
            from PIL import Image
            path = Path(frame["image_path"])
            path.parent.mkdir(parents=True, exist_ok=True)
            Image.new("RGB", (80, 60), (30, 70, 110)).save(path)
            frame["sha256"] = sha256(path.read_bytes()).hexdigest()
        return frame


@pytest.fixture
def setup_adapter(tmp_path):
    co, clock = Coordinator(), Clock()
    capture, controller = Capturer(co, tmp_path), Controller(co)
    adapter = RecordedClickAdapter(co, capture=capture,
        identity_reader_factory=lambda _manager: SimpleNamespace(read_identity=lambda _handle: deepcopy(co.fact)),
        input_controller=controller, clock=clock, wait=clock.wait,
        observation_timeout_ms=300, observation_interval_ms=100)
    target = adapter.target()
    recorder = FunctionMemoryRecorder(capture=adapter.capture, dispatch=adapter.dispatch,
        clock=clock, max_event_age_ms=1500, max_before_age_ms=1000)
    recorder.start(recording_id="manual", window_identity=target["window_identity"])
    yield co, clock, capture, controller, adapter, recorder
    co._owner.close()


def intent(clock, event_id="click-1", **changes):
    return {"event_id": event_id, "source": "manual_click", "window_identity": deepcopy(IDENTITY),
        "action": {"kind": "click", "click_kind": "single", "position": [21, 32]},
        "occurred_at": clock(), **changes}


def double_intent(clock, event_id="double-1"):
    event = intent(clock, event_id)
    event["action"]["click_kind"] = "double"
    event.update(occurred_at=clock.now-.1, physical_down_at=clock.now-.1,
        physical_up_at=clock.now, intent_ready_at=clock.now,
        double_click_settings={"time_ms": 500, "width_px": 4, "height_px": 4},
        physical_clicks=[{"down_at": clock.now-.1, "up_at": clock.now-.08,
            "down_position": [21, 32], "up_position": [21, 32], "native_down_time_ms": 1000, "native_up_time_ms": 1020},
            {"down_at": clock.now-.04, "up_at": clock.now, "down_position": [21, 32], "up_position": [21, 32],
             "native_down_time_ms": 1060, "native_up_time_ms": 1100}])
    return event


def double_dispatch(interval=110):
    return {"clicked": True, "click_count": 2, "double_click_time_ms": 500,
        "double_click_dispatch_interval_ms": interval, "double_click_within_system_interval": interval < 500,
        "click_events": [{"index": index+1, "down": {"state": "down", "button": "left",
            "dispatched_monotonic_ns": 1000000000 + index * interval * 1000000},
            "up": {"state": "up", "button": "left"}} for index in range(2)]}


def test_single_click_uses_original_owner_and_scopes_and_real_input_fact(setup_adapter):
    co, clock, capture, controller, adapter, recorder = setup_adapter
    row = adapter.record(recorder, intent(clock))
    assert row["status"] == "recorded" and row["action_executed"] is True
    assert co.trace == ["capture", "dispatch", "capture", "capture"]
    assert row["before"]["capture_id"] == "frame-1" and row["after"]["capture_id"] == "frame-3"
    assert row["after"]["observation_settled"] is True
    assert row["after"]["observation_scope"] == "bounded_visual_stability_only"
    assert row["after"]["task_effect_verified"] is None
    assert len(controller.calls) == 1 and set(capture.calls) == {co._owner.thread_id}
    assert require_local_operator_input(co.manager) is False and co._busy is False
    assert co._automatic_safety_interception is False


@pytest.mark.parametrize("failure", ["before", "after", "identity", "permission", "bounds", "stale"])
def test_failed_preconditions_never_send_or_repeat_input_and_after_failure_keeps_input(setup_adapter, failure):
    co, clock, capture, controller, adapter, recorder = setup_adapter
    event = intent(clock)
    if failure == "before": capture.fail_at = 1
    elif failure == "after": capture.fail_at = 2
    elif failure == "identity": co.fact["process_create_time"] += 1
    elif failure == "permission": co._automatic_safety_interception = True
    elif failure == "bounds": event["action"]["position"] = [80, 0]
    elif failure == "stale": clock.now += 3
    if failure == "permission":
        with pytest.raises(PermissionError): adapter.record(recorder, event)
        assert not controller.calls and not co._busy
        return
    row = adapter.record(recorder, event)
    assert row["action_executed"] is (failure == "after")
    assert row["status"] != "recorded"
    assert len(controller.calls) == (1 if failure == "after" else 0)
    assert co._busy is False and require_local_operator_input(co.manager) is False


@pytest.mark.parametrize("known_false", [False, True])
def test_controller_exception_uses_original_no_down_proof_or_preserves_unknown(setup_adapter, known_false):
    co, clock, capture, controller, adapter, recorder = setup_adapter
    error = RuntimeError("simulated controller failure")
    if known_false: error.click_sequence = {"input_attempted": False, "completed_clicks": 0}
    controller.error = error
    row = adapter.record(recorder, intent(clock))
    assert row["action_executed"] is (False if known_false else None)
    assert len(controller.calls) == 1 and len(capture.calls) == 1
    assert row["dispatch_result"]["error"]["type"] == "RuntimeError"
    assert row["status"] == "incomplete" and not co._busy


def test_unstable_after_observation_is_bounded_without_business_success(setup_adapter):
    co, clock, capture, controller, adapter, recorder = setup_adapter
    capture.changing = True
    row = adapter.record(recorder, intent(clock))
    assert row["action_executed"] is True and row["observation_settled"] is False
    assert row["status"] == "incomplete" and len(controller.calls) == 1
    assert len(capture.calls) <= 6 and clock.now <= 10.31


def test_cancel_between_before_and_dispatch_does_not_grant_new_input(setup_adapter):
    co, clock, capture, controller, adapter, recorder = setup_adapter
    capture.before = lambda _count: adapter.cancel()
    row = adapter.record(recorder, intent(clock))
    assert row["action_executed"] is False and not controller.calls
    assert row["before"]["capture_id"] == "frame-1" and row["status"] == "incomplete"
    assert co._automatic_safety_interception is False


def test_changed_geometry_and_non_single_intent_rejected_before_controller(setup_adapter):
    co, clock, capture, controller, adapter, recorder = setup_adapter
    event = intent(clock)
    event["action"]["click_kind"] = "double"
    assert adapter.dispatch(event)["action_executed"] is False
    co.bound.rect.left += 1
    with pytest.raises(ValueError, match="geometry_changed"):
        co._owner.call(lambda: adapter.capture(intent(clock), role="before"))
    assert not controller.calls


def test_public_adapter_callbacks_cannot_create_another_input_owner(setup_adapter):
    co, clock, capture, controller, adapter, recorder = setup_adapter
    result = adapter.dispatch(intent(clock))
    assert result["action_executed"] is False
    assert result["error"]["message"] == "recording_original_owner_required"
    with pytest.raises(PermissionError, match="original_owner_required"):
        adapter.capture(intent(clock), role="before")
    assert not controller.calls and not capture.calls


def fail_observation(monkeypatch, adapter, capture, clock, *, stage, error, samples=1):
    """Fail after the requested number of successful after-frame samples."""
    capture.changing = True
    if stage == "clock":
        def fail_clock():
            if len(capture.calls) == samples + 1:
                raise error
            return clock()
        monkeypatch.setattr(adapter, "clock", fail_clock)
    elif stage == "wait":
        def fail_wait(amount):
            if len(capture.calls) == samples + 1:
                raise error
            return clock.wait(amount)
        monkeypatch.setattr(adapter, "_wait", fail_wait)
    else:
        original = adapter._capture
        def fail_capture(*args):
            if len(capture.calls) == samples + 1:
                raise error
            return original(*args)
        monkeypatch.setattr(adapter, "_capture", fail_capture)


@pytest.mark.parametrize("stage", ["clock", "wait", "capture"])
@pytest.mark.parametrize("error_type", [RuntimeError, KeyboardInterrupt, SystemExit, CancelledError])
@pytest.mark.parametrize("samples", [1, 2])
def test_completed_after_samples_survive_original_observation_failure(
        setup_adapter, monkeypatch, stage, error_type, samples):
    co, clock, capture, controller, adapter, recorder = setup_adapter
    error = error_type("original observation " + stage + " failure")
    fail_observation(monkeypatch, adapter, capture, clock, stage=stage, error=error, samples=samples)
    event = intent(clock)
    if isinstance(error, Exception):
        row = adapter.record(recorder, event)
    else:
        with pytest.raises(error_type) as caught:
            adapter.record(recorder, event)
        assert caught.value is error
        row = recorder.snapshot()["events"][0]
    assert row["before"]["capture_id"] == "frame-1"
    assert row["after"]["capture_id"] == "frame-" + str(samples + 1)
    assert row["after"]["window_identity"] == IDENTITY and row["after"]["window_rect"] == RECT
    assert row["after"]["observation_samples"] == [
        {"capture_id": "frame-" + str(index), "sha256": format(index, "064x")} for index in range(2, samples + 2)]
    assert row["after"]["observation_error"] == {"type": error_type.__name__, "message": str(error), "stage": stage}
    assert row["action_executed"] is True and row["dispatch_result"]["original_dispatch"] == {"clicked": True}
    assert row["observation_settled"] is None and row["status"] == "incomplete"
    assert len(controller.calls) == 1 and len(capture.calls) == samples + 1
    assert recorder.snapshot()["active_event_id"] is None and co._busy is False
    assert require_local_operator_input(co.manager) is False and co._owner.call(lambda: True) is True
    if stage == "clock":
        assert "error" not in row
        assert not any(gap.endswith("_failed") for gap in row["gaps"])
    else:
        assert row["error"]["type"] == error_type.__name__
        assert "timing_errors" not in row
    monkeypatch.undo()
    recorder.resume()
    duplicate = adapter.record(recorder, event)
    assert duplicate["duplicate"] is True and duplicate["after"] == row["after"]
    assert duplicate["action_executed"] is True and duplicate["status"] == "incomplete"
    assert len(controller.calls) == 1 and len(capture.calls) == samples + 1


@pytest.mark.parametrize("interval,recorded", [(110, True), (650, False)])
def test_double_uses_one_owner_call_with_two_controller_clicks_and_measured_semantics(setup_adapter, interval, recorded):
    co, clock, capture, controller, adapter, recorder = setup_adapter
    controller.result = double_dispatch(interval)
    event = double_intent(clock)
    row = adapter.record(recorder, event)
    assert controller.options == [2] and len(controller.calls) == 1
    assert co.trace == ["capture", "dispatch", "capture", "capture"]
    assert row["action_executed"] is True and row["click_semantics_preserved"] is recorded
    assert row["physical_clicks"] == event["physical_clicks"]
    assert row["before"]["capture_id"] == "frame-1" and row["after"]["capture_id"] == "frame-3"
    assert row["status"] == ("recorded" if recorded else "incomplete")
    assert ("double_click_semantics_unproven" in row["gaps"]) is (not recorded)
    assert recorder.snapshot()["active_event_id"] is None and co._busy is False


@pytest.mark.parametrize("attempted", [False, True])
def test_double_failure_before_or_after_first_input_never_replays_second_click(setup_adapter, attempted):
    co, clock, capture, controller, adapter, recorder = setup_adapter
    error = RuntimeError("double stopped at original input boundary")
    error.click_sequence = {"requested_click_count": 2, "completed_clicks": 1 if attempted else 0, "input_attempted": attempted}
    controller.error = error
    event = double_intent(clock)
    row = adapter.record(recorder, event)
    assert row["action_executed"] is (None if attempted else False)
    assert row["after"] == {"status": "missing"} and controller.options == [2]
    recorder.resume()
    assert adapter.record(recorder, event)["duplicate"] is True
    assert len(controller.calls) == 1
    assert recorder.snapshot()["active_event_id"] is None and co._busy is False
    assert require_local_operator_input(co.manager) is False and co._owner.call(lambda: True) is True
