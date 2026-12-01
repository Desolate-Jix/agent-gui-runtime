"""Session-owned manual demonstration control, without a second input owner.

Hook callbacks only offer one complete intent or signal interruption. The host
calls tick() on its maintained command loop; all actual capture/input remains on
the coordinator's existing owner. These independent receipts are not execution
receipts, memory authorization, business verification, or a successful trial.
"""
from copy import deepcopy
from pathlib import Path
from queue import Empty, Full, Queue
import re
from threading import Event, Lock
from time import monotonic

from app.core.json_snapshot import write_json_snapshot
from app.execution.recorded_click import RecordedClickAdapter
from .mixed_recording import KINDS, MixedRecording
from .recording import FunctionMemoryRecorder, _json_copy, _intent_ready_time, _double_click_physical


def _id(value):
    if type(value) is not str or re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,79}", value) is None:
        raise ValueError("function_memory_recording_id_invalid")
    return value


def require_recording_foreground(expected):
    from .studio_shortcuts import read_window_identity
    if read_window_identity() != expected:
        raise ValueError("function_memory_recording_foreground_changed")


def validate_recording_request(request):
    if type(request) is not dict:
        raise ValueError("function_memory_recording_request_invalid")
    action = request.get("action")
    required = {"action", "recording_id"} if action == "start" else {"action"}
    optional = {"goal", "click_kind", "expected_window_identity", "ui_language"} if action == "start" else {"click_kind", "ui_language"} if action == "resume" else set()
    if (type(action) is not str or action not in {"start", "pause", "resume", "stop", "status"}
            or not required <= set(request) or set(request) - required - optional):
        raise ValueError("function_memory_recording_request_invalid")
    if action == "start":
        _id(request["recording_id"])
        if "expected_window_identity" in request:
            from app.execution.task_plan_contract import validate_task_plan_target
            validate_task_plan_target(request["expected_window_identity"])
        if "goal" in request and (type(request["goal"]) is not str or len(request["goal"]) > 2000):
            raise ValueError("function_memory_recording_goal_invalid")
    if "click_kind" in request and (type(request["click_kind"]) is not str or request["click_kind"] not in {"auto", "single", "double"}):
        raise ValueError("function_memory_recording_click_kind_invalid")
    if "ui_language" in request and request["ui_language"] not in ("zh-CN", "en"):
        raise ValueError("function_memory_recording_ui_language_invalid")
    return deepcopy(request)


class RecordingRuntime:
    def __init__(self, session_dir, coordinator, *, hook_factory, input_authorized, idle,
                 adapter=None, clock=monotonic, max_event_age_ms=250, max_before_age_ms=250, mixed_hook_factory=None,
                 indicator_factory=None):
        if not all(callable(item) for item in (hook_factory, input_authorized, idle, clock)):
            raise ValueError("function_memory_recording_dependencies_invalid")
        self.session = Path(session_dir).resolve()
        self.adapter = adapter or RecordedClickAdapter(coordinator, clock=clock, max_event_age_ms=max_event_age_ms)
        self._budgets = {"max_event_age_ms": max_event_age_ms, "max_before_age_ms": max_before_age_ms,
                         "max_after_capture_ms": 2000}
        self._factory, self._authorized, self._idle = hook_factory, input_authorized, idle
        self._clock = clock
        self._mixed_factory = mixed_hook_factory
        self._mixed = None
        self._indicator_factory, self._indicator = indicator_factory, None
        self._indicator_state = "inactive"
        self._ui_language = "zh-CN"
        self._hook = None
        self._hook_attempted = False
        self._cleanup_verified = True
        self._target = None
        self._goal = None
        self._click_kind = "single"
        self._directory = None
        self._queue = Queue(maxsize=1)
        self._gate = Lock()
        self._processing = Event()
        self._accepting = Event()
        self._interrupt = None
        self._error = None
        self._offered = set()
        self._receipts = {}
        self.recorder = FunctionMemoryRecorder(capture=self.adapter.capture, dispatch=self._dispatch,
            clock=clock, **self._budgets)

    def _allowed(self):
        if self._authorized() is not True or self._idle() is not True:
            raise PermissionError("function_memory_recording_input_not_authorized_or_idle")

    def same_recording_target(self, target):
        if self._mixed is None:
            return target == self._target
        return (target["window_identity"] == self._target["window_identity"]
                and target["native_identity"] == self._target["native_identity"])

    @property
    def owns_input(self):
        return (not self._cleanup_verified or self._indicator_state == "cleanup_pending" or self._processing.is_set()
                or self.recorder.snapshot()["state"] not in {"idle", "stopped"})

    def status(self):
        snapshot = self.recorder.snapshot()
        if self._mixed is not None:
            snapshot["events"] = deepcopy(list(self._mixed.rows.values()))
            snapshot["active_event_id"] = self._mixed.pending["event_id"] if self._mixed.pending else None
        hook = self._hook.snapshot() if self._hook is not None else None
        can_change = (self._mixed is None and snapshot["state"] == "paused" and not self._processing.is_set() and self._queue.empty()
            and snapshot["active_event_id"] is None and hook is not None and hook.get("state") == "paused"
            and hook.get("pending_pair") is None and hook.get("pending_gesture") is None
            and hook.get("swallowed_down_pending_up") is not True
            and not any(row["dispatch_attempted"] and row["action_executed"] is None for row in snapshot["events"]))
        return {**snapshot, "contract_version": "function_memory_recording_runtime.v1",
            "state": "cleanup_pending" if snapshot["state"] == "stopped" and self.owns_input else snapshot["state"],
            "owns_input": self.owns_input, "queue_size": self._mixed.inbox.qsize() if self._mixed else self._queue.qsize(),
            "processing": self._processing.is_set(), "hook": hook,
            "settlement_pending": self._processing.is_set() or snapshot["active_event_id"] is not None,
            "hook_cleanup_verified": self._cleanup_verified, "interrupt_reason": self._interrupt,
            "hook_start_attempted": self._hook_attempted,
            "error": deepcopy(self._error), "window_rect": deepcopy((self._target or {}).get("window_rect")),
            "receipts": deepcopy(list(self._receipts.values())), "supported_actions": list(KINDS) if self._mixed else ["single_click", "double_click"],
            "click_kind": self._click_kind, "can_change_click_kind": can_change,
            "recording_indicator": self._indicator_state,
            "display_language_supported": True,
            "budgets": deepcopy(self._budgets), "budget_basis": "prototype_policy_not_live_latency_measurement",
            "trial_passed": False, "task_effect_verified": None, "automatic_retry_allowed": False}

    def _persist(self):
        result = self.status()
        if self._directory is not None:
            write_json_snapshot(self._directory / "state.json", result)
        return result

    def _receipt(self, row):
        dispatch = row.get("dispatch_result")
        return {"contract_version": "function_memory_demonstration_receipt.v1",
            "recording_id": row["recording_id"], "event_id": row["event_id"], "source": "manual_click",
            "goal": self._goal, "action": deepcopy(row["action"]),
            "window_identity": deepcopy(row["window_identity"]),
            "window_rect": deepcopy(self._target["window_rect"]),
            "native_identity": deepcopy(self._target["native_identity"]),
            "before": deepcopy(row["before"]), "after": deepcopy(row["after"]),
            "dispatch_attempted": row["dispatch_attempted"], "action_executed": row["action_executed"],
            "observation_settled": row["observation_settled"], "status": row["status"],
            "original_dispatch": deepcopy(dispatch.get("original_dispatch") if type(dispatch) is dict else None),
            "error": deepcopy(row.get("error") or (dispatch.get("error") if type(dispatch) is dict else None)),
            "timings": deepcopy(row["timings"]), "timing_errors": deepcopy(row.get("timing_errors", [])),
            **{key: row[key] for key in ("occurred_at", "physical_down_at", "physical_up_at", "intent_ready_at", "queued_at") if key in row},
            **{key: deepcopy(row[key]) for key in ("physical_clicks", "double_click_settings", "click_semantics_preserved") if key in row},
            "gaps": deepcopy(row["gaps"]), "task_effect_verified": None, "automatic_retry_allowed": False}

    def _save_receipt(self, row):
        value = row if self._mixed is not None else self._receipt(row)
        path = self._directory / "events" / (_id(row["event_id"]) + ".json")
        write_json_snapshot(path, value)
        self._receipts[row["event_id"]] = {"event_id": row["event_id"],
            "path": path.relative_to(self.session).as_posix(), "status": row["status"],
            "action_executed": row["action_executed"]}
        return value

    def _dispatch(self, event):
        # Recorder already committed the original dispatch as unknown. Publish
        # that durable fact before entering the maintained input controller.
        row = next(row for row in self.recorder.snapshot()["events"] if row["event_id"] == event["event_id"])
        self._save_receipt(row)
        if self._interrupt is not None:
            return {"action_executed": False, "error": {"type": "InterruptedError", "message": self._interrupt}}
        return self.adapter.dispatch(event)

    def interrupt(self, reason, event=None):
        # Called on a native hook thread: constant work, no owner wait or I/O.
        if self._interrupt is None:
            self._interrupt = str(reason)[:160]
        self._accepting.clear()
        self.adapter.cancel()

    def offer_intent(self, event):
        if not self._gate.acquire(blocking=False):
            self.interrupt("recording_queue_busy")
            return False
        try:
            if type(event) is dict and event.get("injected") is True:
                return False
            if not self._accepting.is_set() or self._interrupt is not None:
                return False
            if self._processing.is_set():
                self.interrupt("overlapping_intent")
                return False
            try:
                event = _json_copy(event)
                _id(event["event_id"])
                valid = (event.get("source") == "manual_click"
                    and event.get("window_identity") == self._target["window_identity"]
                    and event.get("action", {}).get("kind") == "click"
                    and event["action"].get("click_kind") == self._click_kind)
                if not valid:
                    raise ValueError("unsupported_or_wrong_window_intent")
                if self._click_kind == "double":
                    _double_click_physical(event)
                # Queue admission has its own actual timestamp; never replace
                # the hook's physical boundaries or intent-ready timestamp.
                event["queued_at"] = self._clock()
                _intent_ready_time(event)
            except (ValueError, KeyError, TypeError, AttributeError):
                self.interrupt("unsupported_or_wrong_window_intent")
                return False
            if event["event_id"] in self._offered:
                self.interrupt("duplicate_intent")
                return False
            try:
                self._queue.put_nowait(event)
            except Full:
                self.interrupt("recording_queue_overflow")
                return False
            self._offered.add(event["event_id"])
            return True
        finally:
            self._gate.release()

    def _pause(self):
        self._accepting.clear()
        self.adapter.cancel()
        if self.recorder.snapshot()["state"] == "recording":
            self.recorder.pause()
        if self._hook is not None:
            try:
                self._hook.pause()
            except Exception as error:
                self._error = {"type": type(error).__name__, "message": str(error)}
        if self._mixed is not None:
            self._mixed.tick(finish=True)
            from .recording_indicator import indicator_language
            self._ui_language = indicator_language(self.session, self.recorder.snapshot()["recording_id"], self._ui_language)
        self._hide_indicator()

    def _show_indicator(self):
        if self._mixed is None or self._indicator_factory is None:
            return
        from .recording_indicator import indicator_label, indicator_language
        application = indicator_label(self._target["native_identity"]["executable_path"])
        recording_id = self.recorder.snapshot()["recording_id"]
        try:
            display_stamp = (self.session / "function-recording-display.json").stat().st_mtime_ns
        except OSError:
            display_stamp = 0
        self._indicator = self._indicator_factory(lambda: {"application": application, "steps": len(self._mixed.rows),
            "ui_language": indicator_language(self.session, recording_id, self._ui_language, after_stamp=display_stamp)})
        try:
            if self._indicator.start():
                self._indicator_state = "visible"
                return
            self._hide_indicator()
            if self._indicator is None:
                self._indicator_state = "unavailable"
        except Exception:
            self._hide_indicator()
            if self._indicator is None:
                self._indicator_state = "unavailable"

    def _hide_indicator(self):
        if self._indicator is not None:
            try:
                self._indicator.close()
            except Exception as error:
                self._indicator_state = "cleanup_pending"
                self._error = {"type": type(error).__name__, "message": str(error)}
                return
        self._indicator, self._indicator_state = None, "inactive"

    def _create_hook(self, target):
        config = {"window_identity": deepcopy(target["window_identity"]), "window_rect": deepcopy(target["window_rect"]),
                  "on_interrupt": self.interrupt}
        if self._click_kind != "auto":
            return self._factory(**config, on_intent=self.offer_intent, click_kind=self._click_kind)
        factory = self._mixed_factory
        if factory is None:
            from .mixed_hook import WindowsMixedHook
            factory = WindowsMixedHook
        self._mixed = MixedRecording(self._directory, target, self._goal, sample=self.adapter.observe_mixed_frame,
            save=self._save_receipt, interrupt=self.interrupt, clock=self._clock, budgets=self._budgets)
        return factory(**config, on_event=self._mixed.offer, clock=self._clock)

    def handle(self, request, request_id=None):
        request = validate_recording_request(request)
        action = request["action"]
        if action == "status":
            return self.status()
        if action == "start":
            if self.owns_input:
                raise ValueError("function_memory_recording_already_active")
            self._allowed()
            directory = self.session / "function-recordings" / request["recording_id"]
            if directory.exists():
                raise ValueError("function_memory_recording_id_already_used")
            self.adapter.reset_cancel()
            target = self.adapter.target()
            expected = request.get("expected_window_identity")
            if expected is not None:
                if target["window_identity"] != expected:
                    raise ValueError("function_memory_recording_selected_window_changed")
                require_recording_foreground(expected)
            self.recorder.start(recording_id=request["recording_id"], window_identity=target["window_identity"])
            self._target, self._goal, self._click_kind = target, request.get("goal"), request.get("click_kind", "single")
            self._ui_language = request.get("ui_language", "zh-CN")
            self._directory = directory
            (directory / "events").mkdir(parents=True)
            self._offered, self._receipts = set(), {}
            self._interrupt, self._error = None, None
            self._hook, self._hook_attempted = None, False
            self._mixed = None
            try:
                self._hook = self._create_hook(target)
                if expected is not None:
                    self._allowed()
                    require_recording_foreground(expected)
                self._hook_attempted, self._cleanup_verified = True, False
                self._accepting.set()
                self._hook.start()
                self._show_indicator()
            except BaseException as error:
                self.interrupt("hook_start_failed")
                if self.recorder.snapshot()["state"] == "recording":
                    self.recorder.pause()
                self._error = {"type": type(error).__name__, "message": str(error)}
                self._close_hook()
                if self._mixed is not None:
                    self._mixed.tick(finish=True)
                self._persist()
                raise
        elif action == "pause":
            self._pause()
        elif action == "resume":
            click_kind = request.get("click_kind", self._click_kind)
            if click_kind != self._click_kind and (click_kind == "auto" or not self.status()["can_change_click_kind"]):
                raise ValueError("function_memory_recording_mode_change_unsettled")
            self._allowed()
            if self._indicator_state == "cleanup_pending":
                self._hide_indicator()
                if self._indicator_state == "cleanup_pending":
                    raise ValueError("function_memory_recording_indicator_cleanup_pending")
            if self._processing.is_set() or not self._queue.empty():
                raise ValueError("function_memory_recording_unsettled_intent")
            self.adapter.reset_cancel()
            if not self.same_recording_target(self.adapter.target()):
                self.adapter.cancel()
                raise ValueError("function_memory_recording_target_changed")
            self.recorder.resume()
            self._interrupt = None
            self._ui_language = request.get("ui_language", self._ui_language)
            try:
                if self._mixed is not None:
                    with self._mixed.admission:
                        self._mixed.accepting = True
                if click_kind == self._click_kind:
                    self._hook.resume()
                else:
                    self._hook.resume(click_kind=click_kind)
                self._click_kind = click_kind
                self._accepting.set()
                self._show_indicator()
            except BaseException:
                self.interrupt("hook_resume_failed")
                self._pause()
                raise
        elif action == "stop":
            self._accepting.clear()
            self.adapter.cancel()
            if self.recorder.snapshot()["state"] != "idle":
                self.recorder.stop()
            self._close_hook()
            if self._mixed is not None:
                self._mixed.tick(finish=True)
            self._hide_indicator()
        self._drain_cancelled()
        return self._persist()

    def _close_hook(self):
        if self._hook is None:
            return
        try:
            self._hook.close()
        except Exception as error:
            self._error = {"type": type(error).__name__, "message": str(error)}
        try:
            self._cleanup_verified = self._hook.snapshot().get("cleanup_verified") is True
        except Exception as error:
            self._cleanup_verified = False
            self._error = {"type": type(error).__name__, "message": str(error)}

    def _drain_cancelled(self):
        if self.recorder.snapshot()["state"] == "recording":
            return
        while True:
            try:
                event = self._queue.get_nowait()
            except Empty:
                return
            self._save_receipt(self.recorder.record_intent(event))

    def tick(self):
        if self._interrupt is not None and self.recorder.snapshot()["state"] == "recording":
            self._pause()
            self._drain_cancelled()
            return self._persist()
        if self._mixed is not None:
            if self.recorder.snapshot()["state"] != "recording":
                return None
            self._processing.set()
            try:
                self._allowed()
                changed = self._mixed.tick()
            except Exception as error:
                self._error = {"type": type(error).__name__, "message": str(error)}
                self.interrupt("mixed_recording_observer_failed")
                self._pause()
                changed = True
            finally:
                self._processing.clear()
            return self._persist() if changed else None
        with self._gate:
            if self.recorder.snapshot()["state"] != "recording" or self._processing.is_set():
                return None
            try:
                event = self._queue.get_nowait()
            except Empty:
                return None
            self._processing.set()
        try:
            self._allowed()
            row = self.adapter.record(self.recorder, event)
            self._save_receipt(row)
        except BaseException as error:
            self.interrupt("recording_step_failed")
            self._error = {"type": type(error).__name__, "message": str(error)}
            self._pause()
            rows = [row for row in self.recorder.snapshot()["events"] if row["event_id"] == event["event_id"]]
            if not rows:
                rows = [self.recorder.record_intent(event)]
            self._save_receipt(rows[0])
            if not isinstance(error, Exception):
                raise
        finally:
            self._processing.clear()
        if self.recorder.snapshot()["state"] != "recording" or self._interrupt is not None:
            self._pause()
            self._drain_cancelled()
        return self._persist()

    def admit(self, request_id, command):
        if not self.owns_input or command.get("kind") in {
                "function_recording", "discover", "capture", "read_text", "close", "agent_command_status", "grounding_status",
                "agent_command_cancel", "grounding_cancel"}:
            return
        if command.get("kind") == "task_plan" and (command.get("request") or {}).get("action") in {"status", "cancel"}:
            return
        raise ValueError("function_memory_recording_owns_input")

    def close(self):
        result = self.handle({"action": "stop"})
        if not result["hook_cleanup_verified"] or result["settlement_pending"] or result["recording_indicator"] == "cleanup_pending":
            raise RuntimeError("function_memory_recording_cleanup_pending")
        return result


__all__ = ["RecordingRuntime", "validate_recording_request"]
