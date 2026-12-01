"""Explicit recording start/resume uses the existing owner/preparation route.

Only native window preparation is simulated. The real recording runtime and
adapter retain their owner, authorization, identity and cleanup checks.
"""
from copy import deepcopy
from threading import get_ident

import pytest

from app.agent.native_identity import validate_native_identity_fact
from app.function_memory.recording_runtime import RecordingRuntime
from app.function_memory.windows_click_hook import ClickIntentStateMachine
from scripts.run_local_step_session import run_function_recording_control
from tests.test_recorded_click import setup_adapter, intent


@pytest.fixture
def scene(tmp_path, setup_adapter):
    co, clock, capture, controller, adapter, _recorder = setup_adapter
    trace, hooks = [], []
    control = {"foreground": False, "authorized": True, "idle": True,
               "preview_change": None, "confirm_change": None, "result_change": None,
               "expected_input_calls": 0}

    def preview(**selection):
        def on_owner():
            trace.append(("preview", get_ident()))
            assert selection == {"target_window_handle": 7, "target_process_id": 11}
            value = {"contract_version": "native_window_preparation_v1", "source": "selected_window",
                "mode": "focus", "preparation_id": "original-focus",
                "identity": validate_native_identity_fact(co.fact, target_window_handle=7)}
            if control["preview_change"]:
                control["preview_change"](value)
            return value
        return co._owner.call(on_owner)

    def confirm(identity):
        def on_owner():
            trace.append(("confirm", get_ident()))
            assert identity == "original-focus"
            control["foreground"] = True
            if control["confirm_change"]:
                control["confirm_change"]()
            result = {"status": "focused", "window": {"handle": 7, "process_id": 11, "title": "Original target"}}
            if control["result_change"]:
                control["result_change"](result)
            return result
        return co._owner.call(on_owner)

    co.preview_selected_window_preparation = preview
    co.confirm_window_preparation = confirm

    class Hook:
        def __init__(self, **options):
            self.options, self.cleanup = options, True
            self.machine = ClickIntentStateMachine(clock=clock, **options)
            hooks.append(self)

        def start(self):
            assert control["foreground"] is True
            trace.append(("hook_start", get_ident()))
            self.machine.start()
            self.cleanup = False

        def pause(self): self.machine.pause()
        def resume(self):
            assert control["foreground"] is True
            trace.append(("hook_resume", get_ident()))
            self.machine.resume()
        def close(self):
            self.machine.close()
            self.cleanup = True
        def snapshot(self): return {**self.machine.snapshot(), "cleanup_verified": self.cleanup}

    runtime = RecordingRuntime(tmp_path / "session", co, hook_factory=Hook, adapter=adapter, clock=clock,
        input_authorized=lambda: control["authorized"], idle=lambda: control["idle"])
    target = {"handle": 7, "process_id": 11, "title": "Previously selected target"}
    response = {}

    def call(request=None, *, selected=target):
        return run_function_recording_control(co, runtime, selected,
            request or {"action": "start", "recording_id": "focus-lesson"}, "original-control", response=response)

    yield co, runtime, control, trace, hooks, response, call
    runtime.close()
    assert len(controller.calls) == control["expected_input_calls"]
    if not control["expected_input_calls"]:
        assert not capture.calls


def test_passive_mixed_host_resume_rebinds_geometry_only_when_gestures_are_settled(scene):
    from app.function_memory.mixed_gestures import MixedGestures
    co, runtime, _, _, _, _, call = scene
    class Hook(MixedGestures):
        def snapshot(self):
            return {**super().snapshot(), "native_thread_alive": self.state != "stopped",
                    "cleanup_verified": self.state == "stopped"}
    runtime._mixed_factory = Hook
    call({"action": "start", "click_kind": "auto", "recording_id": "mixed-focus"})
    call({"action": "pause"})
    co.bound.rect.right += 24
    runtime._hook.pointer = {"incomplete": True}
    with pytest.raises(ValueError, match="hook_cannot_resume"):
        call({"action": "resume"})
    runtime._hook.pointer = None
    assert call({"action": "resume"})["state"] == "recording"


def test_explicit_start_confirms_same_target_on_original_owner_before_installing_hook(scene):
    co, runtime, control, trace, hooks, response, call = scene
    result = call()
    assert [name for name, _ in trace] == ["preview", "confirm", "hook_start"]
    assert {thread for name, thread in trace if name in {"preview", "confirm"}} == {co._owner.thread_id}
    assert result["state"] == "recording" and len(hooks) == 1
    assert result["window_identity"] == {"handle": 7, "process_id": 11, "process_create_time": 17.0}
    assert response["preparation_preview"]["preparation_id"] == "original-focus"
    assert response["recording_window_preparation"]["status"] == "focused"


@pytest.mark.parametrize("action", ["status", "pause", "stop"])
def test_read_pause_stop_controls_never_acquire_focus_even_when_browser_is_foreground(scene, action):
    co, runtime, control, trace, hooks, response, call = scene
    call()
    trace.clear()
    control["foreground"] = False
    call({"action": action})
    assert trace == [] and control["foreground"] is False
    assert len(hooks) == 1


def test_explicit_resume_focuses_original_target_without_clearing_interrupt_during_preparation(scene):
    co, runtime, control, trace, hooks, response, call = scene
    call()
    original_target = deepcopy(runtime._target)
    runtime.interrupt("window_changed")
    runtime.tick()
    assert runtime.adapter.cancelled.is_set()
    trace.clear()
    control["foreground"] = False

    def check_before_focus():
        assert runtime.adapter.cancelled.is_set()
        assert runtime.status()["interrupt_reason"] == "window_changed"
        assert runtime._target == original_target
    control["confirm_change"] = check_before_focus
    result = call({"action": "resume"})
    assert [name for name, _ in trace] == ["preview", "confirm", "hook_resume"]
    assert {thread for name, thread in trace if name in {"preview", "confirm"}} == {co._owner.thread_id}
    assert result["state"] == "recording" and result["interrupt_reason"] is None
    assert runtime._target == original_target and len(hooks) == 1
    assert not runtime.adapter.cancelled.is_set()


def test_stopped_recording_can_start_a_new_explicit_teaching_without_clearing_cancel_to_prepare(scene):
    co, runtime, control, trace, hooks, response, call = scene
    call()
    call({"action": "stop"})
    assert runtime.adapter.cancelled.is_set()
    trace.clear()
    control["foreground"] = False
    def cancelled_during_focus(): assert runtime.adapter.cancelled.is_set()
    control["confirm_change"] = cancelled_during_focus
    result = call({"action": "start", "recording_id": "second-teaching"})
    assert result["recording_id"] == "second-teaching" and result["state"] == "recording"
    assert [name for name, _ in trace] == ["preview", "confirm", "hook_start"]
    assert len(hooks) == 2


@pytest.mark.parametrize("state", ["idle", "recording", "stopped", "active", "queued", "processing", "pair"])
def test_resume_rejects_unready_state_before_focus_and_keeps_cancel_or_original_pair(scene, state):
    co, runtime, control, trace, hooks, response, call = scene
    if state != "idle":
        call()
        if state == "pair":
            assert hooks[0].machine.handle("left_down", 121, 232) is True
        if state not in {"recording", "stopped"}:
            call({"action": "pause"})
        elif state == "stopped":
            call({"action": "stop"})
        if state == "active":
            # A real recorder callback can be paused while an event is active.
            runtime.recorder.resume()
            def paused_before(_event, *, role):
                runtime.recorder.pause()
                with pytest.raises(ValueError, match="unsettled_intent"):
                    call({"action": "resume"})
                return {"window_identity": runtime._target["window_identity"]}
            original_capture = runtime.recorder._capture
            runtime.recorder._capture = paused_before
            trace.clear()
            try:
                runtime.recorder.record_intent(intent(runtime._clock))
            finally:
                runtime.recorder._capture = original_capture
            assert not trace
            return
        if state == "queued":
            runtime._queue.put_nowait(intent(runtime._clock))
        if state == "processing":
            runtime._processing.set()
    trace.clear()
    control["foreground"] = False
    before = runtime.status()
    try:
        with pytest.raises(ValueError):
            call({"action": "resume"})
        assert not trace and control["foreground"] is False
        after = runtime.status()
        assert after["state"] == before["state"]
        assert after["hook"] == before["hook"]
        assert after["interrupt_reason"] == before["interrupt_reason"]
    finally:
        runtime._processing.clear()


@pytest.mark.parametrize("change", ["birth", "geometry", "binding", "selection", "authorization"])
def test_resume_cannot_rebind_original_identity_geometry_or_permission_before_focus(scene, change):
    co, runtime, control, trace, hooks, response, call = scene
    call()
    call({"action": "pause"})
    original_target = deepcopy(runtime._target)
    selection = {"handle": 7, "process_id": 11}
    if change == "birth": co.fact["process_create_time"] += 1
    elif change == "geometry": co.bound.rect.left += 1
    elif change == "binding": co.bound.handle = 99
    elif change == "selection": selection["handle"] = 99
    else: control["authorized"] = False
    trace.clear()
    control["foreground"] = False
    with pytest.raises((ValueError, PermissionError)):
        call({"action": "resume"}, selected=selection)
    assert not trace and runtime._target == original_target
    assert runtime.adapter.cancelled.is_set() and runtime.status()["state"] == "paused"


def test_resume_does_not_focus_or_forget_a_real_unknown_dispatch(scene):
    co, runtime, control, trace, hooks, response, call = scene
    call()
    runtime.adapter._controller.result = {}
    control["expected_input_calls"] = 1
    assert runtime.offer_intent(intent(runtime._clock)) is True
    state = runtime.tick()
    assert state["events"][0]["dispatch_attempted"] is True
    assert state["events"][0]["action_executed"] is None
    assert state["state"] == "paused"
    trace.clear()
    control["foreground"] = False
    with pytest.raises(ValueError, match="input_unknown"):
        call({"action": "resume"})
    assert not trace and runtime.status()["events"] == state["events"]
    assert runtime.adapter.cancelled.is_set()


@pytest.mark.parametrize("executed", [False, True])
def test_known_input_fact_allows_new_intents_without_replaying_incomplete_event(scene, executed):
    co, runtime, control, trace, hooks, response, call = scene
    call()
    control["expected_input_calls"] = 1
    if executed:
        runtime.adapter._capture.fail_at = 2
    else:
        error = OSError("rejected before native down")
        error.button_down_attempted = False
        runtime.adapter._controller.error = error
    assert runtime.offer_intent(intent(runtime._clock)) is True
    state = runtime.tick()
    assert state["events"][0]["action_executed"] is executed
    assert state["state"] == "paused"
    trace.clear()
    control["foreground"] = False
    resumed = call({"action": "resume"})
    assert [name for name, _ in trace] == ["preview", "confirm", "hook_resume"]
    assert resumed["state"] == "recording" and resumed["events"] == state["events"]


@pytest.mark.parametrize("gate", ["authorized", "idle", "coordinator", "already_active", "used_id"])
def test_existing_admission_failures_never_attempt_window_preparation(scene, gate):
    co, runtime, control, trace, hooks, response, call = scene
    if gate in {"authorized", "idle"}:
        control[gate] = False
    elif gate == "coordinator":
        co._automatic_safety_interception = True
    elif gate == "already_active":
        call()
        trace.clear()
    else:
        (runtime.session / "function-recordings/focus-lesson").mkdir(parents=True)
    with pytest.raises((PermissionError, ValueError)):
        call()
    assert trace == []
    assert len(hooks) == (1 if gate == "already_active" else 0)


@pytest.mark.parametrize("selection", [None, {}, {"handle": True, "process_id": 11},
    {"handle": 99, "process_id": 11}, {"handle": 7, "process_id": 99}])
def test_missing_or_changed_selected_target_cannot_focus_or_install_hook(scene, selection):
    co, runtime, control, trace, hooks, response, call = scene
    with pytest.raises(ValueError):
        call(selected=selection)
    assert not trace and not hooks


@pytest.mark.parametrize("action", ["start", "resume"])
@pytest.mark.parametrize("change", ["birth", "mode", "source"])
def test_preview_must_preserve_native_identity_and_focus_mode_before_confirmation(scene, change, action):
    co, runtime, control, trace, hooks, response, call = scene
    if action == "resume":
        call()
        call({"action": "pause"})
        trace.clear()
        response.clear()
    def mutate(preview):
        if change == "birth": preview["identity"]["process_create_time"] += 1
        else: preview[change] = "unexpected"
    control["preview_change"] = mutate
    with pytest.raises(ValueError, match="preparation_identity_changed"):
        call(None if action == "start" else {"action": "resume"})
    assert [name for name, _ in trace] == ["preview"]
    assert len(hooks) == (1 if action == "resume" else 0)
    assert "preparation_preview" in response and "recording_window_preparation" not in response
    if action == "resume":
        assert runtime.adapter.cancelled.is_set() and runtime.status()["state"] == "paused"


@pytest.mark.parametrize("action", ["start", "resume"])
@pytest.mark.parametrize("change", ["status", "handle", "pid", "exception"])
def test_unknown_or_wrong_focus_result_is_not_retried_and_never_starts_hook(scene, change, action):
    co, runtime, control, trace, hooks, response, call = scene
    if action == "resume":
        call()
        call({"action": "pause"})
        trace.clear()
        response.clear()
    def mutate(result):
        if change == "status": result["status"] = "unknown"
        elif change == "handle": result["window"]["handle"] = 99
        else: result["window"]["process_id"] = 99
    if change == "exception":
        def fail(): raise OSError("focus may have started but was not verified")
        control["confirm_change"] = fail
    else:
        control["result_change"] = mutate
    with pytest.raises((ValueError, OSError)):
        call(None if action == "start" else {"action": "resume"})
    assert [name for name, _ in trace] == ["preview", "confirm"]
    assert len(hooks) == (1 if action == "resume" else 0)
    assert response["preparation_preview"]["preparation_id"] == "original-focus"
    if action == "resume":
        assert runtime.adapter.cancelled.is_set() and runtime.status()["state"] == "paused"


@pytest.mark.parametrize("action", ["start", "resume"])
@pytest.mark.parametrize("change", ["birth", "geometry", "binding", "authorization"])
def test_target_or_gate_changes_during_focus_cannot_become_a_different_recording(scene, change, action):
    co, runtime, control, trace, hooks, response, call = scene
    if action == "resume":
        call()
        call({"action": "pause"})
        trace.clear()
        response.clear()
    original_target = deepcopy(runtime._target)
    def changed():
        if change == "birth": co.fact["process_create_time"] += 1
        elif change == "geometry": co.bound.rect.left += 1
        elif change == "binding": co.bound.handle = 99
        else: control["authorized"] = False
    control["confirm_change"] = changed
    with pytest.raises((ValueError, PermissionError)):
        call(None if action == "start" else {"action": "resume"})
    assert [name for name, _ in trace] == ["preview", "confirm"]
    assert len(hooks) == (1 if action == "resume" else 0)
    assert response["recording_window_preparation"]["status"] == "focused"
    assert runtime._target == original_target
    if action == "resume":
        assert runtime.adapter.cancelled.is_set() and runtime.status()["state"] == "paused"
