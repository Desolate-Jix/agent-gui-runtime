"""Offline scheduling core for complete click intents, not a mouse hook.

Adapters supply ``capture(event, *, role)`` and ``dispatch(event)`` on their
existing input owner. Capture returns the project's JSON frame reference
(capture_id, image_path, sha256, window_identity). An after-frame must also
declare ``observation_settled is True``; a frame alone proves no UI settlement.
Dispatch returns True/False/None, or a JSON dictionary with action_executed of
that exact type. These are adapter-reported input facts, never business success.
An unattempted callback's False describes this recorder only; no physical event
is consumed, released or certified by this module.

No callbacks, files, native input, background workers or hooks are installed by
this module. It understands complete single/double *intent*, not physical
down/up pairing, double-click recognition, modifiers, IME or resource ownership.
Adapters must retain existing input authorization and identify their injected
events. These snapshots cannot authorize execution or satisfy a memory trial.
"""
from copy import deepcopy
import json
from math import isfinite
from threading import RLock
from time import monotonic


def _json_copy(value):
    # Match the project's JSON snapshot boundary without reading image files or
    # inventing a second receipt/evidence store.
    json.dumps(value, ensure_ascii=False, allow_nan=False)
    return deepcopy(value)


def _identity(value):
    if (type(value) is not dict
            or type(value.get("handle", value.get("target_window_handle"))) is not int
            or value.get("handle", value.get("target_window_handle")) <= 0
            or type(value.get("process_id")) is not int or value["process_id"] <= 0
            or type(value.get("process_create_time")) not in (int, float)
            or not isfinite(value["process_create_time"]) or value["process_create_time"] <= 0):
        raise ValueError("function_memory_recording_window_identity_invalid")
    return _json_copy(value)


def _positive_budget(value):
    return type(value) in (int, float) and isfinite(value) and value > 0


_EVENT_TIMES = ("occurred_at", "physical_down_at", "physical_up_at", "intent_ready_at", "queued_at")
_PHYSICAL_FIELDS = ("physical_clicks", "double_click_settings")


def _double_click_physical(event):
    """Validate complete physical evidence; native message time is its own clock."""
    pairs, settings = event.get("physical_clicks"), event.get("double_click_settings")
    if (type(event.get("action")) is not dict or event["action"].get("click_kind") != "double"
            or type(pairs) is not list or len(pairs) != 2 or type(settings) is not dict
            or set(settings) != {"time_ms", "width_px", "height_px"}
            or any(type(value) is not int or value <= 0 for value in settings.values())
            or settings["time_ms"] > 5000):
        raise ValueError("function_memory_double_click_physical_invalid")
    previous = None
    for pair in pairs:
        if (type(pair) is not dict or set(pair) != {"down_at", "up_at", "down_position", "up_position",
                "native_down_time_ms", "native_up_time_ms"}
                or any(type(pair[key]) not in (int, float) or not isfinite(pair[key]) for key in ("down_at", "up_at"))
                or pair["down_at"] > pair["up_at"]
                or previous is not None and previous["up_at"] > pair["down_at"]
                or any(type(pair[key]) is not int or not 0 <= pair[key] <= 0xffffffff
                       for key in ("native_down_time_ms", "native_up_time_ms"))
                or any(type(pair[key]) is not list or len(pair[key]) != 2
                       or any(type(v) is not int for v in pair[key]) for key in ("down_position", "up_position"))
                or ((pair["native_up_time_ms"] - pair["native_down_time_ms"]) & 0xffffffff) > 600
                or any(abs(pair["up_position"][i] - pair["down_position"][i]) > 5 for i in (0, 1))):
            raise ValueError("function_memory_double_click_physical_invalid")
        previous = pair
    first, second = pairs
    delta = (second["native_down_time_ms"] - first["native_down_time_ms"]) & 0xffffffff
    if (delta > settings["time_ms"]
            or ((second["native_down_time_ms"] - first["native_up_time_ms"]) & 0xffffffff) >= 0x80000000
            or any(2 * abs(second["down_position"][i] - first["down_position"][i]) >= settings[key]
                   for i, key in enumerate(("width_px", "height_px")))
            or event.get("occurred_at") != first["down_at"] or event.get("physical_down_at") != first["down_at"]
            or event.get("physical_up_at") != second["up_at"] or event.get("intent_ready_at") != second["up_at"]
            or type(event.get("action")) is not dict or event["action"].get("position") != first["down_position"]):
        raise ValueError("function_memory_double_click_physical_invalid")
    return deepcopy(pairs), deepcopy(settings)


def valid_double_dispatch(raw):
    """Two completed controller clicks must have measured system-valid timing."""
    if (type(raw) is not dict or raw.get("clicked") is not True or type(raw.get("click_count")) is not int
            or raw["click_count"] != 2 or raw.get("double_click_within_system_interval") is not True
            or type(raw.get("double_click_time_ms")) is not int or not 1 <= raw["double_click_time_ms"] <= 5000):
        return False
    events = raw.get("click_events")
    if type(events) is not list or len(events) != 2:
        return False
    stamps = []
    for index, event in enumerate(events, 1):
        if (type(event) is not dict or type(event.get("index")) is not int or event["index"] != index
                or any(type(event.get(key)) is not dict or event[key].get("state") != key
                       or event[key].get("button") != "left" for key in ("down", "up"))):
            return False
        stamp = event["down"].get("dispatched_monotonic_ns")
        if type(stamp) is not int or stamp < 0:
            return False
        stamps.append(stamp)
    interval = (stamps[1] - stamps[0]) / 1_000_000
    declared = raw.get("double_click_dispatch_interval_ms")
    return (type(declared) in (int, float) and isfinite(declared)
        and abs(interval - declared) < .000001 and 0 <= interval < raw["double_click_time_ms"])


class _ObservationCaptureFailure(BaseException):
    """Internal callback handoff of an incomplete observation and its error.

    The adapter has already captured these samples. This carrier is never an
    input result or a completed observation; the recorder stores the validated
    reference and then raises the original error object.
    """
    def __init__(self, frame, *, error, stage):
        if not isinstance(error, BaseException) or stage not in {"clock", "wait", "capture"}:
            raise ValueError("function_memory_observation_failure_invalid")
        super().__init__(str(error))
        self.frame, self.error, self.stage = frame, error, stage


def _intent_ready_time(event, fallback=None):
    """Keep physical timing distinct from availability of a complete intent.

    Legacy complete-intent callers may supply only occurred_at. A physical hook
    supplies both boundaries and a genuine ready time; none is rewritten to
    refresh coordinates after queuing. All timestamps use monotonic seconds.
    """
    stamps = {key: event[key] for key in _EVENT_TIMES if key in event}
    if any(type(value) not in (int, float) or not isfinite(value) for value in stamps.values()):
        raise ValueError("function_memory_recording_event_time_invalid")
    ready = stamps.get("intent_ready_at", stamps.get("occurred_at", stamps.get("queued_at", fallback)))
    if {"physical_down_at", "physical_up_at"}.intersection(stamps):
        if (not {"physical_down_at", "physical_up_at", "intent_ready_at"} <= set(stamps)
                or not stamps["physical_down_at"] <= stamps["physical_up_at"] <= ready
                or "occurred_at" in stamps and stamps["occurred_at"] != stamps["physical_down_at"]):
            raise ValueError("function_memory_recording_physical_time_invalid")
    if "queued_at" in stamps and (ready is None or stamps["queued_at"] < ready):
        raise ValueError("function_memory_recording_queue_time_invalid")
    return ready


class FunctionMemoryRecorder:
    """Serialize one intent at a time; reject overlaps instead of queuing clicks.

    Event timestamps use the injected monotonic clock's seconds. Freshness uses
    intent_ready_at (a physical pair's completion), falling back to occurred_at
    for legacy complete-intent callers; physical down/up remain original facts.
    Before capture and after observation retain separate budgets. Defaults
    are prototype policy values, not measured desktop latency/tolerance claims.
    Synchronous callback I/O cannot be interrupted: pause/stop cancel work before
    its dispatch commitment, or leave an already committed dispatch unsettled
    until its original callback returns. They never retry, undo or fabricate its
    result. A late after-frame is retained but cannot complete the event.
    Callback facts are saved before diagnostic timestamps; a failed timestamp
    leaves a timing gap and pauses progression without changing those facts.

    Public operations return detached JSON snapshots. ``record_intent`` returns
    the event snapshot, with ``duplicate=True`` for an existing event ID. Resume
    accepts only new intents; it cannot replay incomplete or unknown events.
    A recording_id may be started only once per recorder instance. A different
    ID explicitly starts a new teaching; deduplication is not persisted across
    instances or promised across separate teachings.
    """

    def __init__(self, *, capture, dispatch, clock=monotonic,
                 max_event_age_ms=250, max_before_age_ms=250,
                 max_after_capture_ms=2000):
        if not all(callable(item) for item in (capture, dispatch, clock)):
            raise ValueError("function_memory_recording_dependencies_invalid")
        if not all(_positive_budget(item) for item in
                   (max_event_age_ms, max_before_age_ms, max_after_capture_ms)):
            raise ValueError("function_memory_recording_budget_invalid")
        self._capture, self._dispatch, self._clock = capture, dispatch, clock
        self._max_event_age = max_event_age_ms / 1000
        self._max_before_age = max_before_age_ms / 1000
        self._max_after_capture = max_after_capture_ms / 1000
        self._lock = RLock()
        self._state, self._recording_id, self._window = "idle", None, None
        self._active = None
        self._events = {}
        self._used_recording_ids = set()

    def start(self, *, recording_id, window_identity):
        if type(recording_id) is not str or not recording_id.strip():
            raise ValueError("function_memory_recording_id_invalid")
        window = _identity(window_identity)
        with self._lock:
            if self._state not in {"idle", "stopped"} or self._active is not None:
                raise ValueError("function_memory_recording_already_started")
            if recording_id in self._used_recording_ids:
                raise ValueError("function_memory_recording_id_already_used")
            self._used_recording_ids.add(recording_id)
            self._recording_id, self._window = recording_id, window
            self._events = {}
            self._state = "recording"
            return self.snapshot()

    def _interrupt(self, reason, state):
        self._state = state
        if self._active is not None:
            row = self._events[self._active]
            row["interrupted"] = reason
            self._gap(row, reason)

    def pause(self):
        with self._lock:
            if self._state not in {"recording", "paused"}:
                raise ValueError("function_memory_recording_not_running")
            self._interrupt("paused", "paused")
            return self.snapshot()

    def resume(self):
        with self._lock:
            if self._state != "paused" or self._active is not None:
                raise ValueError("function_memory_recording_cannot_resume")
            self._state = "recording"
            return self.snapshot()

    def stop(self):
        with self._lock:
            if self._state == "idle":
                raise ValueError("function_memory_recording_not_started")
            if self._state != "stopped":
                self._interrupt("stopped", "stopping" if self._active is not None else "stopped")
            return self.snapshot()

    def snapshot(self):
        with self._lock:
            return deepcopy({"schema_version": "function_memory_recording.v1",
                "recording_id": self._recording_id, "state": self._state,
                "window_identity": self._window, "active_event_id": self._active,
                "events": list(self._events.values()),
                "purpose": "recording_metadata_only", "execution_authorized": False,
                "task_effect_verified": None, "trial_passed": False,
                "automatic_retry_allowed": False})

    @staticmethod
    def _gap(row, reason):
        if reason not in row["gaps"]:
            row["gaps"].append(reason)

    def _pause_for(self, row, reason):
        self._gap(row, reason)
        if self._state == "recording":
            self._state = "paused"

    def _timing_failure(self, row, field, error):
        row["timings"][field] = None
        detail = {"field": field, "type": type(error).__name__, "message": str(error)[:500]}
        row.setdefault("timing_errors", []).append(detail)
        row["timing_error"] = detail
        self._pause_for(row, "finish_time_unavailable" if field == "finished_at"
                        else field + "_unavailable")

    def _stamp(self, row, field):
        """Timing failure stops progression without replacing callback facts."""
        try:
            value = self._clock()
            if type(value) not in (int, float) or not isfinite(value):
                raise ValueError("function_memory_recording_clock_value_invalid")
        except BaseException as error:
            self._timing_failure(row, field, error)
            if not isinstance(error, Exception):
                raise
            return None
        row["timings"][field] = value
        return value

    def _finish(self, row):
        with self._lock:
            try:
                if "click_semantics_preserved" in row and row["click_semantics_preserved"] is not True:
                    self._pause_for(row, "double_click_semantics_unproven")
                self._stamp(row, "finished_at")
            finally:
                # Timing is diagnostic. Its failure cannot retain scheduling
                # ownership or overwrite an already known/unknown input fact.
                row["status"] = ("recorded" if not row["gaps"] else
                                 "incomplete" if row["dispatch_attempted"] else "not_recorded")
                self._active = None
                if self._state == "stopping":
                    self._state = "stopped"
            return deepcopy(row)

    @staticmethod
    def _frame_reference(value):
        frame = _json_copy(value)
        if (type(frame) is not dict or any(type(frame.get(key)) is not str or not frame[key]
                for key in ("capture_id", "image_path", "sha256"))
                or frame.get("status") not in (None, "referenced")):
            raise ValueError("frame_reference_invalid")
        # Preserve the actual frame even when its window association is wrong.
        return {**frame, "status": "referenced", "bytes_verified": False}

    def _capture_frame(self, event, role):
        return self._frame_reference(self._capture(deepcopy(event), role=role))

    def record_intent(self, event):
        """Consume an adapter's complete click intent once, with no input queue.

        Required: event_id, source, window_identity, action. Action is exactly
        {kind: 'click', click_kind: 'single'|'double', position: [x, y]} in the
        adapter's declared coordinate system. Optional: occurred_at, injected,
        physical_down_at/physical_up_at/intent_ready_at and runtime queued_at.
        The core neither converts coordinates nor interprets physical events.
        """
        event = _json_copy(event)
        if (type(event) is not dict or not {"event_id", "source", "window_identity", "action"} <= set(event)
                or set(event) - {"event_id", "source", "window_identity", "action", "injected", *_EVENT_TIMES, *_PHYSICAL_FIELDS}
                or any(type(event[key]) is not str or not event[key].strip() for key in ("event_id", "source"))
                or type(event.get("injected", False)) is not bool):
            raise ValueError("function_memory_recording_event_invalid")
        _identity(event["window_identity"])
        _intent_ready_time(event)
        if any(key in event for key in _PHYSICAL_FIELDS):
            _double_click_physical(event)
        with self._lock:
            occurred = event.get("occurred_at")
            if "occurred_at" in event and (type(occurred) not in (int, float) or not isfinite(occurred)):
                raise ValueError("function_memory_recording_event_time_invalid")
            if event.get("injected") is True:
                return {"event_id": event["event_id"], "source": event["source"],
                        "status": "ignored", "reason": "self_injected", "dispatch_attempted": False}
            if event["event_id"] in self._events:
                previous = self._events[event["event_id"]]
                conflict = any(event[key] != previous[key] for key in
                               ("source", "window_identity", "action"))
                conflict = conflict or any(event[key] != previous.get(key) for key in _EVENT_TIMES if key in event)
                conflict = conflict or any(event[key] != previous.get(key) for key in _PHYSICAL_FIELDS if key in event)
                if conflict:
                    if self._state == "recording":
                        self._interrupt("event_id_conflict", "paused")
                return {**deepcopy(previous), "duplicate": True, "duplicate_conflict": conflict}
            now = self._clock()
            occurred = event.get("occurred_at", now)
            if type(occurred) not in (int, float) or not isfinite(occurred):
                raise ValueError("function_memory_recording_event_time_invalid")
            row = {"event_id": event["event_id"], "source": event["source"],
                "recording_id": self._recording_id, "occurred_at": occurred,
                "intent_ready_at": _intent_ready_time(event, occurred),
                **{key: event[key] for key in ("physical_down_at", "physical_up_at", "queued_at") if key in event},
                **{key: event[key] for key in _PHYSICAL_FIELDS if key in event},
                "window_identity": event["window_identity"], "action": event["action"],
                "status": "not_recorded", "dispatch_attempted": False, "action_executed": False,
                "observation_settled": None, "before": {"status": "missing"},
                "after": {"status": "missing"}, "gaps": [], "interrupted": None,
                "timings": {"received_at": now, **{key: event[key] for key in _EVENT_TIMES if key in event}},
                "intent_time_basis": "intent_ready_at" if "intent_ready_at" in event else
                    "occurred_at" if "occurred_at" in event else "queued_at" if "queued_at" in event else "received_at",
                "task_effect_verified": None,
                "automatic_retry_allowed": False}
            self._events[event["event_id"]] = row
            if self._state != "recording":
                self._gap(row, "recording_not_active")
                return deepcopy(row)
            if self._active is not None:
                self._interrupt("overlapping_intent", "paused")
                self._gap(row, "overlapping_intent")
                return deepcopy(row)
            action = event["action"]
            if event["window_identity"] != self._window:
                reason = "window_identity_changed"
            elif (type(action) is not dict or set(action) != {"kind", "click_kind", "position"}
                    or action["kind"] != "click" or type(action["click_kind"]) is not str
                    or action["click_kind"] not in {"single", "double"}
                    or type(action["position"]) is not list or len(action["position"]) != 2
                    or any(type(value) is not int for value in action["position"])):
                reason = "unsupported_action"
            elif not 0 <= now - row["intent_ready_at"] <= self._max_event_age:
                reason = "stale_intent"
            else:
                reason = None
            if reason:
                self._pause_for(row, reason)
                return deepcopy(row)
            self._active = row["event_id"]
            row["status"] = "capturing_before"
            row["timings"]["before_started_at"] = now
        try:
            return self._record(event, row)
        except BaseException as error:
            # Even cancellation/SystemExit must not leave an apparently ready
            # recorder or allow a dispatched-but-unknown event to be replayed.
            with self._lock:
                # _stamp already diagnosed a clock cancellation. It is not a
                # capture/dispatch exception and must not be relabelled as one.
                if not row.get("timing_errors"):
                    row["error"] = {"type": type(error).__name__, "message": str(error)[:500]}
                    self._pause_for(row, row["status"] + "_failed")
                owns_active = self._active == row["event_id"] and self._events.get(row["event_id"]) is row
                try:
                    result = self._finish(row) if owns_active else deepcopy(row)
                except BaseException as cleanup_error:
                    # _finish's finally has already released the scheduler.
                    # A second clock cancellation cannot replace the original
                    # cancellation returned by the observation callback.
                    if not isinstance(error, Exception):
                        raise error from cleanup_error
                    raise
            if not isinstance(error, Exception):
                raise
            return result

    def _record(self, event, row):
        before = self._capture_frame(event, "before")
        with self._lock:
            row["before"] = before
            if before.get("window_identity") != self._window:
                self._pause_for(row, "before_window_identity_changed")
            now = self._stamp(row, "before_finished_at")
            if now is not None and now - row["timings"]["before_started_at"] > self._max_before_age:
                self._pause_for(row, "before_capture_budget_exceeded")
            if now is not None and not 0 <= now - row["intent_ready_at"] <= self._max_event_age:
                self._pause_for(row, "stale_intent")
            if row["gaps"] or self._state != "recording":
                return self._finish(row)
            # Commit at most one dispatch; interruption from this point cannot
            # claim the input did not occur, even if the callback raises.
            row.update(status="dispatching", dispatch_attempted=True, action_executed=None)
            row["timings"]["dispatch_started_at"] = now
        result = self._dispatch(deepcopy(event))
        with self._lock:
            result = _json_copy(result)
            row["dispatch_result"] = result
            if type(result) is dict and "click_semantics_preserved" in result:
                row["click_semantics_preserved"] = result["click_semantics_preserved"]
            executed = result.get("action_executed") if type(result) is dict else result
            if (executed is not None and type(executed) is not bool
                    or type(result) is dict and "action_executed" not in result):
                self._pause_for(row, "dispatch_result_invalid")
            else:
                row["action_executed"] = executed
                if executed is not True:
                    self._pause_for(row, "dispatch_unknown" if executed is None else "input_not_executed")
            self._stamp(row, "dispatch_finished_at")
            if row["gaps"] or self._state != "recording":
                return self._finish(row)
            if self._stamp(row, "after_started_at") is None or row["gaps"] or self._state != "recording":
                return self._finish(row)
            row["status"] = "capturing_after"
        try:
            after = self._capture_frame(event, "after")
        except _ObservationCaptureFailure as failure:
            after = self._frame_reference(failure.frame)
            samples = after.get("observation_samples")
            if (after.get("observation_settled") is not None or type(samples) is not list or not samples
                    or any(type(sample) is not dict or set(sample) != {"capture_id", "sha256"}
                           or any(type(sample[key]) is not str or not sample[key] for key in sample)
                           for sample in samples)
                    or samples[-1] != {"capture_id": after["capture_id"], "sha256": after["sha256"]}):
                raise ValueError("function_memory_observation_failure_frame_invalid") from failure.error
            with self._lock:
                row["after"] = after
                row["observation_settled"] = None
                self._pause_for(row, "after_not_settled")
                if failure.stage == "clock":
                    self._timing_failure(row, "after_observation_at", failure.error)
            raise failure.error
        with self._lock:
            row["after"] = after
            if after.get("window_identity") != self._window:
                self._pause_for(row, "after_window_identity_changed")
            settled = after.get("observation_settled")
            if settled is not None and type(settled) is not bool:
                self._pause_for(row, "after_settlement_invalid")
            else:
                row["observation_settled"] = settled
                if settled is not True:
                    self._pause_for(row, "after_not_settled")
            now = self._stamp(row, "after_finished_at")
            if now is not None and now - row["timings"]["after_started_at"] > self._max_after_capture:
                self._pause_for(row, "after_capture_budget_exceeded")
            return self._finish(row)
