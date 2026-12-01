"""Read-only execution feedback. Presentation never supplies input or success proof."""
from __future__ import annotations

from contextlib import contextmanager
from functools import wraps
from itertools import count
import os
from threading import RLock
from time import monotonic

from app.execution.operator_guidance import guidance_code


_PRIORITY = {"capturing": 10, "locating": 30, "working": 1,
    "waiting_ui": 20, "checking_target": 40, "verifying_result": 40,
    "reviewing": 45, "acting": 60}
_BASE = frozenset({"starting", "ready", "working", "waiting_ui", "waiting_agent", "waiting_main",
    "completed", "cancelled", "needs_attention", "stopping"})
_SOURCE = frozenset({"local", "external_api", "agent_current", "agent_delegate"})


class RuntimeActivity:
    """One process-local display, with overlapping work retained independently."""

    def __init__(self, *, source="local", clock=monotonic):
        self._clock, self._lock = clock, RLock()
        self._base, self._base_at = "starting", clock()
        self._changed_at = self._base_at
        self._source = source if source in _SOURCE else "local"
        self._stages, self._ids = {}, count()
        self._step, self._total = None, None
        self._hint = None

    def set_base(self, stage):
        if stage not in _BASE:
            return
        with self._lock:
            if self._base != stage:
                self._base, self._base_at = stage, self._clock()
                self._changed_at = self._base_at
            self._hint = "cleanup_pending" if stage == "stopping" else None

    def explain(self, state):
        with self._lock:
            self._hint = guidance_code(state)

    @contextmanager
    def stage(self, stage):
        if stage not in _PRIORITY:
            raise ValueError("unknown execution display stage")
        with self._lock:
            token, started = next(self._ids), self._clock()
            self._stages[token] = (stage, started)
            self._changed_at = started
        try:
            yield
        finally:
            with self._lock:
                self._stages.pop(token, None)
                self._changed_at = self._clock()

    def observe_job(self, state):
        # Completed input is not completed task: only the plan can say that.
        status = state.get("status")
        stage = {"awaiting_grounding": "waiting_agent",
            "awaiting_field_review": "waiting_main", "awaiting_pre_action_review": "waiting_main",
            "running": "working", "completed": "ready", "cancelled": "cancelled",
            "failed": "needs_attention"}.get(status)
        if stage:
            self.set_base(stage)
            self.explain(state)

    def observe_direct(self, state):
        # A returned command can contain a refusal/interrupted sequence. Do not
        # show Ready merely because the queue successfully returned its receipt.
        hint = guidance_code(state)
        self.set_base("waiting_main" if hint in {"review_before_action", "review_result"} else
            "stopping" if hint == "cleanup_pending" else
            "needs_attention" if hint in {"input_not_sent", "outcome_unknown"} else "ready")
        self.explain(state)

    def observe_plan(self, state):
        if not isinstance(state, dict):
            return
        metrics = state.get("metrics") or {}
        total, done = metrics.get("planned_steps"), metrics.get("successful_steps")
        if type(total) is int and total > 0 and type(done) is int and 0 <= done <= total:
            with self._lock:
                index = min(done + 1, total)
                if (index, total) != (self._step, self._total):
                    self._step, self._total = index, total
                    self._changed_at = self._clock()
        status, runner = state.get("status"), state.get("runner_state")
        if status == "completed" and runner == "completed":
            self.set_base("completed" if type(total) is int and total > 0 and done == total else "needs_attention")
        elif status in {"failed", "uncertain", "result_unknown", "blocked", "recovery_paused"} or runner in {"blocked", "recovery_paused", "uncertain"}:
            self.set_base("needs_attention")
        elif status == "cancelled":
            self.set_base("cancelled")
        elif runner == "waiting":
            self.set_base("needs_attention" if guidance_code(state) == "outcome_unknown" else
                "waiting_ui" if state.get("observation_pending") is True else
                "waiting_agent" if state.get("wait_reason") == "grounding_required" else
                "waiting_main" if state.get("wait_reason") == "verification_required" else "working")
        elif runner in {"running", "ready", "cancel_requested"}:
            self.set_base("working")
        self.explain(state)

    def snapshot(self):
        with self._lock:
            now = self._clock()
            stages = list(self._stages.items())
            if self._base in {"waiting_main", "stopping", "needs_attention"}:
                stage, started = self._base, self._base_at
            elif stages:
                # Higher-priority foreground work beats a concurrent prefetch.
                _, (stage, started) = max(stages, key=lambda row: (_PRIORITY[row[1][0]], row[0]))
            else:
                stage, started = self._base, self._base_at
            return {"stage": stage, "elapsed_seconds": max(0.0, now - started),
                "quiet_seconds": max(0.0, now - self._changed_at),
                "hint_code": self._hint if not stages or self._base in {"waiting_main", "stopping", "needs_attention"} else None,
                "step_index": self._step, "total_steps": self._total, "source": self._source}


_active = None
_overlay = None


def start_runtime_status(*, source="local", environ=None, overlay_factory=None):
    """Called by the execution host, never by an imported module or a client."""
    global _active, _overlay
    environ = os.environ if environ is None else environ
    if _active is not None:
        raise RuntimeError("execution status is already owned by this host")
    _active = RuntimeActivity(source=source)
    if environ.get("AGENT_GUI_STATUS_BAR", "1").strip().lower() in {"0", "off", "false"}:
        return _active
    if overlay_factory is None:
        from app.runtime_status_overlay import NativeStatusOverlay
        overlay_factory = NativeStatusOverlay
    candidate = None
    try:
        candidate = overlay_factory(_active.snapshot,
            language="zh-CN" if environ.get("AGENT_GUI_STATUS_LANGUAGE", "en").lower().startswith("zh") else "en")
        # Retain the candidate until it proves cleanup, even if startup fails.
        # A possibly-visible failed window must still guard capture and input.
        _overlay = candidate
        if not candidate.start():
            try:
                candidate.close()
            except Exception:
                return _active
            _overlay = None
    except Exception:
        # Optional presentation cannot turn startup into an input permission.
        if candidate is not None:
            try:
                candidate.close()
            except Exception:
                return _active
            _overlay = None
    return _active


def close_runtime_status():
    global _active, _overlay
    if _overlay is not None:
        _overlay.close()
    _overlay, _active = None, None


def status_base(stage):
    if _active is not None:
        _active.set_base(stage)


def observe_job_status(state):
    if _active is not None:
        _active.observe_job(state)


def observe_plan_status(state):
    if _active is not None:
        _active.observe_plan(state)


def explain_status(state):
    if _active is not None:
        _active.explain(state)


def observe_direct_status(state):
    if _active is not None:
        _active.observe_direct(state)


@contextmanager
def display_stage(stage):
    activity = _active
    if activity is None:
        yield
    else:
        with activity.stage(stage):
            yield


@contextmanager
def without_status_overlay():
    overlay = _overlay
    if overlay is None:
        yield
    else:
        # A failure to prove hidden must not turn into a capture/point exemption.
        with overlay.suspend():
            yield


def feedback(stage=None, *, hide=False):
    """Preserve signatures, returns and errors; no retries or execution changes."""
    def decorate(operation):
        @wraps(operation)
        def call(*args, **kwargs):
            selected = stage(*args, **kwargs) if callable(stage) else stage
            if hide:
                with without_status_overlay():
                    if selected is None:
                        return operation(*args, **kwargs)
                    with display_stage(selected):
                        return operation(*args, **kwargs)
            with display_stage(selected):
                return operation(*args, **kwargs)
        return call
    return decorate


def decision_display_stage(*args, **kwargs):
    return "checking_target" if kwargs.get("phase", "after_action") == "before_action" else "verifying_result"
