"""Cross-layer recording review; all physical events and native I/O are fake."""
from copy import deepcopy

import pytest

from app.function_memory.recording_runtime import RecordingRuntime
from app.function_memory.windows_click_hook import ClickIntentStateMachine
from tests.test_recorded_click import setup_adapter


@pytest.mark.parametrize("injected", [False, True])
@pytest.mark.parametrize("message", ["left_down", "other"])
def test_physical_takeover_interrupts_original_before_dispatch_but_injected_events_do_not(tmp_path, setup_adapter, injected, message):
    co, clock, capture, controller, adapter, _recorder = setup_adapter
    hooks = []

    class Hook:
        def __init__(self, **options):
            self.machine = ClickIntentStateMachine(clock=clock, **options)
            self.cleanup = True
            hooks.append(self)

        def start(self):
            self.cleanup = False
            return self.machine.start()

        def pause(self): return self.machine.pause()
        def resume(self): return self.machine.resume()

        def close(self):
            self.machine.close()
            self.cleanup = True

        def snapshot(self):
            return {**self.machine.snapshot(), "cleanup_verified": self.cleanup}

    engine = RecordingRuntime(tmp_path / "session", co, hook_factory=Hook,
        input_authorized=lambda: True, idle=lambda: True, adapter=adapter, clock=clock)
    engine.handle({"action": "start", "recording_id": "integration-review"})
    machine = hooks[0].machine
    try:
        assert machine.handle("left_down", 121, 232) is True
        assert machine.handle("left_up", 121, 232) is True
        assert engine.status()["queue_size"] == 1

        def user_changes_window(index):
            if index == 1:
                # A low-level mouse callback runs before this event activates
                # the other window. Thus the old foreground is still valid,
                # while native hit testing already proves the point is outside.
                # An unsupported right/wheel event can instead occur inside
                # the selected window. Neither may race the accepted intent.
                outside = message == "left_down"
                assert machine.handle(message, 500 if outside else 121, 500 if outside else 232,
                    injected=injected, point_allowed=not outside, context_valid=True) is False

        capture.before = user_changes_window
        state = engine.tick()
        assert len(controller.calls) == (1 if injected else 0)
        row = deepcopy(state["events"][0])
        assert row["action_executed"] is injected
        assert row["status"] == ("recorded" if injected else "incomplete")
        assert state["state"] == ("recording" if injected else "paused")
    finally:
        engine.close()
