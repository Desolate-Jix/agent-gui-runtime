"""Manual single-click adapter over the maintained coordinator's input owner.

No recognition-plan receipt or model judgment is manufactured. Native capture,
identity and InputController retain their existing input and visibility gates.
"""
from copy import deepcopy
from hashlib import sha256
from io import BytesIO
from math import ceil
from threading import Event, get_ident
from time import monotonic

from app.agent.native_identity import WindowsNativeIdentityReader, validate_native_identity_fact
from app.agent.packaged_application_identity import PACKAGE_FIELDS, application_from_native_fact, package_scope
from app.core.local_input_policy import _local_operator_input_scope, _local_operator_step_scope, _window_rect
from app.learning_memory.memory_observation import capture_memory_observation
from app.function_memory.recording import _intent_ready_time, _ObservationCaptureFailure, valid_double_dispatch


class RecordedClickAdapter:
    def __init__(self, coordinator, *, capture=None, identity_reader_factory=None,
                 input_controller=None, clock=monotonic, wait=None,
                 observation_timeout_ms=1500, observation_interval_ms=100, max_event_age_ms=250):
        if (type(observation_timeout_ms) is not int or not 1 <= observation_timeout_ms <= 2000
                or type(observation_interval_ms) is not int or not 1 <= observation_interval_ms <= 250):
            raise ValueError("recording_observation_budget_invalid")
        self.co = coordinator
        self._capture = capture or capture_memory_observation
        self._reader = identity_reader_factory or (lambda manager: WindowsNativeIdentityReader(window_manager=manager))
        self._controller = input_controller
        self.clock = clock
        self.cancelled = Event()
        self._wait = wait or self.cancelled.wait
        self.timeout = observation_timeout_ms / 1000
        self.interval = observation_interval_ms / 1000
        if type(max_event_age_ms) is not int or max_event_age_ms <= 0:
            raise ValueError("recording_intent_budget_invalid")
        self.max_event_age = max_event_age_ms / 1000
        self._target = None

    def _allowed(self):
        return (self.co._automatic_safety_interception is False and not self.co._shutdown
                and not self.cancelled.is_set() and not self.co._cancel_wait.is_set())

    def _ready(self):
        if not self._allowed():
            raise PermissionError("recording_input_not_authorized")
        self.co._require_host_ready(require_unattached=True)
        if self.co._runtime is not None or self.co._attached or self.co._factory_outcome_unknown:
            raise PermissionError("recording_coordinator_not_idle")

    def _read_target(self):
        if self.co._owner.thread_id != get_ident():
            raise PermissionError("recording_original_owner_required")
        self._ready()
        manager = self.co._windows()
        bound = manager.get_bound_window()
        if bound is None:
            raise ValueError("recording_selected_window_required")
        reader = self._reader(manager)
        fact = validate_native_identity_fact(reader.read_identity(bound.handle),
            target_window_handle=bound.handle, expected_process_id=bound.process_id)
        if fact is None:
            raise ValueError("recording_native_identity_unavailable")
        return {"window_identity": {"handle": bound.handle, "process_id": bound.process_id,
                    "process_create_time": fact["process_create_time"]},
                "window_rect": list(_window_rect(bound)), "native_identity": fact}

    def target(self):
        """Read the selected window on the existing owner; never bind/focus it."""
        with self.co._guard:
            if self.co._busy or self.co._phase != "idle":
                raise PermissionError("recording_coordinator_not_idle")
        value = self.co._owner.call(self._read_target)
        self._target = deepcopy(value)
        return value

    def reset_cancel(self):
        self.cancelled.clear()

    def cancel(self):
        # Safe for a lightweight hook callback. No capture, input or owner wait.
        self.cancelled.set()

    def _validate_target(self, event, *, before_dispatch=True):
        current = self._read_target()
        if self._target is None or current != self._target or event["window_identity"] != current["window_identity"]:
            raise ValueError("recording_target_identity_or_geometry_changed")
        if before_dispatch:
            ready = _intent_ready_time(event)
            if ready is not None and not 0 <= self.clock() - ready <= self.max_event_age:
                raise ValueError("recording_intent_expired")
        return current

    def observe_mixed_frame(self):
        """Acquire target-only pixels on the existing owner, without activation or input."""
        from app.core.screenshot import ScreenshotService
        from app.function_memory.studio_shortcuts import read_window_identity

        def acquire():
            identity = self._target["window_identity"]
            current = self._read_target()
            if (current["window_identity"] != identity or current["native_identity"] != self._target["native_identity"]
                    or read_window_identity() != identity):
                raise ValueError("recording_foreground_changed")
            data = BytesIO()
            capture = ScreenshotService(window_manager=self.co._windows()).capture_window(
                save_image=False, focus_window=False, purpose="function-recording-observation",
                _on_pixels=lambda image: image.save(data, format="PNG", compress_level=1))
            if (self._read_target() != current or read_window_identity() != identity
                    or capture["window_rect"] != current["window_rect"]
                    or capture["capture_visibility"].get("masked") is not False):
                raise ValueError("recording_capture_visibility_or_geometry_changed")
            raw = data.getvalue()
            return ({"capture_id": capture["capture_id"], "sha256": sha256(raw).hexdigest(),
                "window_identity": deepcopy(identity), "window_rect": capture["window_rect"],
                "image_size": capture["image_size"],
                "application": application_from_native_fact(self._target["native_identity"])}, raw)

        return self.co._owner.call(acquire)

    def capture(self, event, *, role):
        if role not in {"before", "after"}:
            raise ValueError("recording_capture_role_invalid")
        # After input, old pre-dispatch coordinates are no longer a proposed
        # action. Keep identity/permission/cancellation checks, but settle the
        # original input within its independent after-observation budget.
        started = self.clock() if role == "after" else None
        self._validate_target(event, before_dispatch=role == "before")
        identity = event["window_identity"]
        expected = application_from_native_fact(self._target["native_identity"])

        def take():
            captured = self._capture(self.co, identity["handle"], identity["process_id"])
            frame = captured[0] if type(captured) is tuple else captured
            if (frame.get("window_identity") != identity
                    or frame.get("window_rect") != self._target["window_rect"]):
                raise ValueError("recording_capture_identity_or_geometry_changed")
            application = frame.get("application")
            if (type(application) is not dict
                    or application.get("executable_name", "").casefold() != expected["executable_name"]
                    or PACKAGE_FIELDS.intersection(application) != PACKAGE_FIELDS.intersection(expected)
                    or package_scope(application) != package_scope(expected)):
                raise ValueError("recording_capture_application_changed")
            return {**deepcopy(frame), "application": deepcopy(expected)}

        if role == "before":
            return take()
        deadline = started + self.timeout
        previous, frame, samples = None, None, []
        error = None

        def observation(settled, failure=None):
            return {**deepcopy(frame), "observation_settled": settled,
                "observation_scope": "bounded_visual_stability_only", "observation_samples": deepcopy(samples),
                "observation_error": failure, "task_effect_verified": None}

        def failed(original, stage):
            detail = {"type": type(original).__name__, "message": str(original), "stage": stage}
            return _ObservationCaptureFailure(observation(None, detail), error=original, stage=stage)

        while True:
            if self.cancelled.is_set():
                if frame is None:
                    raise ValueError("recording_observation_cancelled")
                settled = None
                break
            try:
                captured = take()
                sample = {"capture_id": captured["capture_id"], "sha256": captured["sha256"]}
            except BaseException as capture_error:
                if frame is None:
                    raise
                raise failed(capture_error, "capture") from capture_error
            frame = captured
            samples.append(sample)
            try:
                now = self.clock()
            except Exception as timing_error:
                error = {"type": type(timing_error).__name__, "message": str(timing_error), "stage": "clock"}
                settled = None
                break
            except BaseException as timing_cancelled:
                raise failed(timing_cancelled, "clock") from timing_cancelled
            if now > deadline:
                settled = False
                break
            if previous == frame["sha256"]:
                settled = True
                break
            previous = frame["sha256"]
            remaining = deadline - now
            if remaining <= 0 or len(samples) >= ceil(self.timeout / self.interval) + 1:
                settled = False
                break
            try:
                cancelled = self._wait(min(self.interval, remaining))
            except BaseException as wait_error:
                raise failed(wait_error, "wait") from wait_error
            if cancelled:
                settled = None
                break
        return observation(settled, error)

    def dispatch(self, event):
        action = event["action"]
        if (action.get("kind") != "click" or type(action.get("click_kind")) is not str
                or action["click_kind"] not in {"single", "double"}
                or set(action) != {"kind", "click_kind", "position"}):
            return {"action_executed": False, "error": "recording_click_kind_unsupported"}
        attempted = False
        try:
            target = self._validate_target(event)
            x, y = action["position"]
            rect = target["window_rect"]
            if (type(x) is not int or type(y) is not int or not 0 <= x < rect[2] - rect[0]
                    or not 0 <= y < rect[3] - rect[1]):
                return {"action_executed": False, "error": {"type": "ValueError",
                    "message": "recording_click_outside_window"}}
            manager = self.co._windows()
            reader = self._reader(manager)
            controller = self._controller
            if controller is None:
                from app.core.input_controller import input_controller
                controller = input_controller
            def validate():
                self._validate_target(event)
                return True
            with _local_operator_input_scope(manager=manager, identity_reader=reader,
                    identity=target["native_identity"], window_rect=rect, enabled=self._allowed):
                attempted = True
                raw = controller.click_point(x, y, click_count=2 if action["click_kind"] == "double" else 1, settle_ms=0,
                    pre_input_validator=validate)
            executed = True if type(raw) is dict and raw.get("clicked") is True else None
            return {"action_executed": executed, "original_dispatch": deepcopy(raw),
                **({"click_semantics_preserved": valid_double_dispatch(raw)} if action["click_kind"] == "double" else {})}
        except Exception as error:
            # Only the maintained controller's actual before-down sequence fact
            # establishes no input. A generic exception remains unknown.
            sequence = getattr(error, "click_sequence", None)
            no_input = not attempted or type(sequence) is dict and sequence.get("input_attempted") is False
            if getattr(error, "button_down_attempted", None) is False:
                no_input = True
            return {"action_executed": False if no_input else None,
                "error": {"type": type(error).__name__, "message": str(error)},
                "original_dispatch": {"click_sequence": deepcopy(sequence),
                    "evidence": deepcopy(getattr(error, "evidence", None))}}

    def record(self, recorder, event):
        """One owner call and desktop exclusion cover the entire recorded step."""
        self.co._begin("idle")
        try:
            def run():
                with _local_operator_step_scope():
                    self._ready()
                    return recorder.record_intent(event)
            return self.co._owner.call(run)
        finally:
            self.co._end()


__all__ = ["RecordedClickAdapter"]
