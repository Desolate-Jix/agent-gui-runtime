"""Feedback must follow real stages and never weaken capture/input gates."""
from contextlib import contextmanager
from threading import Event, Thread

import pytest

from app import runtime_activity as activity


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


class Overlay:
    def __init__(self, *args, **kwargs):
        self.depth = 0
        self.events = []
        self.closed = False

    def start(self):
        return True

    def close(self):
        self.closed = True

    @contextmanager
    def suspend(self):
        self.depth += 1
        self.events.append("hide")
        try:
            yield
        finally:
            self.depth -= 1
            self.events.append("restore")


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    monkeypatch.setattr(activity, "_active", None)
    monkeypatch.setattr(activity, "_overlay", None)
    yield
    activity.close_runtime_status()


def test_parallel_grounding_does_not_replace_real_input_and_elapsed_is_per_stage():
    clock = Clock()
    state = activity.RuntimeActivity(clock=clock)
    state.set_base("working")
    with state.stage("locating"):
        clock.now += 2
        with state.stage("acting"):
            clock.now += .5
            assert state.snapshot()["stage"] == "acting"
            assert state.snapshot()["elapsed_seconds"] == .5
        assert state.snapshot()["stage"] == "locating"
        assert state.snapshot()["elapsed_seconds"] == 2.5
    assert state.snapshot()["stage"] == "working"


def test_stage_error_unwinds_without_claiming_success_or_changing_exception():
    state = activity.RuntimeActivity()
    state.set_base("working")
    error = RuntimeError("original-error")
    with pytest.raises(RuntimeError) as caught:
        with state.stage("checking_target"):
            raise error
    assert caught.value is error
    assert state.snapshot()["stage"] == "working"


def test_local_refresh_is_not_execution_progress_and_has_no_user_content():
    clock = Clock()
    state = activity.RuntimeActivity(source="external_api", clock=clock)
    state.observe_job({"status": "awaiting_field_review", "text": "private-user-value"})
    clock.now += 35
    first = state.snapshot()
    clock.now += 10
    second = state.snapshot()
    assert first["stage"] == "waiting_main"
    assert first["quiet_seconds"] == 35
    assert second["quiet_seconds"] == 45
    assert "private-user-value" not in str(second)
    assert not {"success", "percent", "action_executed", "authorizes_action"} & second.keys()


def test_waiting_for_main_dominates_concurrent_speculative_grounding():
    state = activity.RuntimeActivity()
    with state.stage("locating"):
        state.observe_job({"status": "awaiting_pre_action_review"})
        assert state.snapshot()["stage"] == "waiting_main"
        state.observe_job({"status": "running"})
        assert state.snapshot()["stage"] == "locating"


def test_automatic_read_only_observation_is_not_a_main_handoff():
    state = activity.RuntimeActivity()
    state.observe_plan({"status": "running", "runner_state": "waiting",
        "wait_reason": "verification_required", "observation_pending": True})
    assert state.snapshot()["stage"] == "waiting_ui"
    with state.stage("verifying_result"):
        assert state.snapshot()["stage"] == "verifying_result"


def test_plan_poll_keeps_grounding_wait_visible():
    state = activity.RuntimeActivity()
    state.observe_job({"status": "awaiting_grounding"})
    state.observe_plan({"status": "pending", "runner_state": "waiting", "wait_reason": "grounding_required"})
    assert state.snapshot()["stage"] == "waiting_agent"


def test_hud_cleanup_failure_preserves_original_execution_error(monkeypatch):
    from scripts import run_local_step_session as host
    error = RuntimeError("original_execution_error")
    def failed():
        raise error
    def not_clean():
        raise OSError("hud_shutdown_timeout")
    monkeypatch.setattr(host, "_run_session", failed)
    monkeypatch.setattr(host, "close_runtime_status", not_clean)
    with pytest.raises(RuntimeError) as caught:
        host.main()
    assert caught.value is error
    assert error.__notes__ == ["Status bar cleanup also failed: OSError"]


def test_completed_input_is_ready_not_completed_task():
    state = activity.RuntimeActivity()
    state.observe_job({"status": "completed", "action_executed": True})
    assert state.snapshot()["stage"] == "ready"
    state.observe_plan({"status": "completed", "runner_state": "completed",
        "metrics": {"planned_steps": 4, "successful_steps": 4}})
    assert state.snapshot()["stage"] == "completed"
    assert state.snapshot()["step_index"] == 4


@pytest.mark.parametrize("status,expected", [("failed", "needs_attention"),
    ("result_unknown", "needs_attention"), ("cancelled", "cancelled")])
def test_plan_failure_unknown_and_cancel_are_not_success(status, expected):
    state = activity.RuntimeActivity()
    state.observe_plan({"status": status, "runner_state": status})
    assert state.snapshot()["stage"] == expected


def test_concurrent_stages_leave_no_stale_activity():
    state = activity.RuntimeActivity()
    entered, release = Event(), Event()
    def run():
        with state.stage("locating"):
            entered.set()
            assert release.wait(3)
    thread = Thread(target=run)
    thread.start()
    try:
        assert entered.wait(3)
        with state.stage("verifying_result"):
            assert state.snapshot()["stage"] == "verifying_result"
        assert state.snapshot()["stage"] == "locating"
    finally:
        release.set()
        thread.join(3)
    assert state.snapshot()["stage"] == "starting"
    assert not thread.is_alive()


def test_disabled_feedback_never_creates_window_and_does_not_change_results():
    def unexpected(*args, **kwargs):
        raise AssertionError("must not create UI")
    activity.start_runtime_status(environ={"AGENT_GUI_STATUS_BAR": "0"}, overlay_factory=unexpected)
    result = object()
    @activity.feedback("acting", hide=True)
    def operation():
        return result
    assert operation() is result


def test_optional_window_start_failure_is_cleaned_without_affecting_runtime():
    overlay = Overlay()
    def fail():
        raise OSError("presentation-unavailable")
    overlay.start = fail
    state = activity.start_runtime_status(environ={}, overlay_factory=lambda *a, **k: overlay)
    assert state.snapshot()["stage"] == "starting"
    assert activity._overlay is None
    assert overlay.closed


def test_failed_window_with_unconfirmed_cleanup_still_guards_capture():
    overlay = Overlay()
    overlay.start = lambda: False
    def not_clean():
        raise RuntimeError("overlay_cleanup_unconfirmed")
    overlay.close = not_clean
    activity.start_runtime_status(environ={}, overlay_factory=lambda *a, **k: overlay)
    assert activity._overlay is overlay
    with activity.without_status_overlay():
        assert overlay.depth == 1
    with pytest.raises(RuntimeError, match="cleanup_unconfirmed"):
        activity.close_runtime_status()
    assert activity._overlay is overlay
    overlay.close = lambda: None


def test_input_guard_is_inside_hide_and_restored_on_original_rejection(monkeypatch):
    from app.core.input_controller import InputController
    overlay = Overlay()
    monkeypatch.setattr(activity, "_overlay", overlay)
    controller = InputController()
    error = ValueError("operator_input_not_enabled")
    def reject():
        assert overlay.depth == 1
        raise error
    monkeypatch.setattr(controller, "_ensure_windows_input", reject)
    with pytest.raises(ValueError) as caught:
        controller.click_point(1, 2)
    assert caught.value is error
    assert overlay.depth == 0
    assert overlay.events == ["hide", "restore"]


def test_unconfirmed_hide_does_not_run_input_or_screenshot_backend(monkeypatch):
    from app.core.input_controller import InputController
    from app.core.screenshot import ScreenshotService
    class Unconfirmed(Overlay):
        @contextmanager
        def suspend(self):
            raise RuntimeError("status_overlay_hide_unconfirmed")
            yield
    monkeypatch.setattr(activity, "_overlay", Unconfirmed())
    def forbidden():
        raise AssertionError("must not reach backend")
    controller, screenshot = InputController(), ScreenshotService()
    monkeypatch.setattr(controller, "_ensure_windows_input", forbidden)
    monkeypatch.setattr(screenshot, "_ensure_capture_backend", forbidden)
    with pytest.raises(RuntimeError, match="hide_unconfirmed"):
        controller.click_point(1, 2)
    with pytest.raises(RuntimeError, match="hide_unconfirmed"):
        screenshot.capture_window()


def test_nested_capture_visibility_checks_stay_hidden_without_weakening_occlusion(monkeypatch):
    from tests.test_capture_window_ownership import _setup
    from app.core.screenshot import ScreenshotService
    overlay = Overlay()
    monkeypatch.setattr(activity, "_overlay", overlay)
    manager, bound, _ = _setup(monkeypatch, overlay=(10, 20, 210, 120))
    monkeypatch.setattr(manager, "get_bound_window", lambda: bound)
    service = ScreenshotService(window_manager=manager)
    monkeypatch.setattr(service, "_ensure_capture_backend", lambda: None)
    with pytest.raises(ValueError, match="capture_window_occluded"):
        service.capture_window(focus_window=False)
    assert overlay.depth == 0
    assert overlay.events == ["hide", "hide", "restore", "restore"]


def test_decision_display_distinguishes_precheck_from_result_and_review(monkeypatch):
    assert activity.decision_display_stage(phase="before_action") == "checking_target"
    assert activity.decision_display_stage(phase="after_action") == "verifying_result"
    from app.judgment.service import DecisionService
    # Decorator preserves introspectable signatures; no real provider is needed.
    import inspect
    assert "phase" in inspect.signature(DecisionService.evaluate).parameters


def test_recording_indicator_keeps_execution_card_hidden_until_cleanup_is_confirmed(monkeypatch):
    from app.function_memory import recording_indicator as recording
    execution = Overlay()
    monkeypatch.setattr(activity, "_overlay", execution)
    monkeypatch.setattr(recording.NativeStatusOverlay, "start", lambda self: True)
    failed = [True]
    def close(_self):
        if failed[0]:
            raise OSError("recording_cleanup_unconfirmed")
    monkeypatch.setattr(recording.NativeStatusOverlay, "close", close)
    indicator = recording.create_recording_indicator(lambda: {"application": "Excel", "steps": 0})
    assert indicator.start()
    assert execution.depth == 1
    with pytest.raises(OSError, match="cleanup_unconfirmed"):
        indicator.close()
    assert execution.depth == 1
    failed[0] = False
    indicator.close()
    indicator.close()
    assert execution.events == ["hide", "restore"]


def test_recording_indicator_cannot_start_before_execution_card_hide_is_confirmed(monkeypatch):
    from app.function_memory import recording_indicator as recording
    class Unconfirmed(Overlay):
        @contextmanager
        def suspend(self):
            raise RuntimeError("execution_hide_unconfirmed")
            yield
    monkeypatch.setattr(activity, "_overlay", Unconfirmed())
    def forbidden(_self):
        pytest.fail("recording window must not show over an unconfirmed execution card")
    monkeypatch.setattr(recording.NativeStatusOverlay, "start", forbidden)
    indicator = recording.create_recording_indicator(lambda: {})
    with pytest.raises(RuntimeError, match="hide_unconfirmed"):
        indicator.start()
    indicator.close()


def test_function_memory_plan_publication_drives_hud_and_keeps_detached_report(monkeypatch):
    from scripts import run_local_step_session as host
    state = activity.RuntimeActivity()
    monkeypatch.setattr(activity, "_active", state)
    snapshot = {"status": "completed", "runner_state": "completed",
        "function_memory": {"capability_id": "sort-current-selection"},
        "metrics": {"planned_steps": 3, "successful_steps": 3}}
    report = {"task_plan_runtime_error": {"message": "old"}}
    host.record_task_plan_snapshot(report, snapshot, clear_error=True)
    assert state.snapshot()["stage"] == "completed"
    assert state.snapshot()["step_index"] == 3
    snapshot["metrics"]["successful_steps"] = 0
    assert report["task_plan_run"]["metrics"]["successful_steps"] == 3
    assert "task_plan_runtime_error" not in report
