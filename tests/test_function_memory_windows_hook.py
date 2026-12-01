"""All events and native drivers are simulated; no real hook is installed."""
from copy import deepcopy
import ctypes
from ctypes import wintypes
import json
from threading import Event, Thread
from types import SimpleNamespace

import pytest

from app.function_memory.windows_click_hook import (
    ClickIntentStateMachine, WindowsClickHook, _Win32HookDriver,
)


WINDOW = {"handle": 7, "process_id": 11, "process_create_time": 17.0}
RECT = [-100, -50, 300, 250]


class Clock:
    def __init__(self):
        self.now = 10.0
        self.failed = False

    def __call__(self):
        if self.failed:
            raise RuntimeError("simulated clock failure")
        return self.now


def machine(*, sink=None, interrupt=None, clock=None, **options):
    offered, interrupted = [], []
    clock = clock or Clock()
    core = ClickIntentStateMachine(window_identity=WINDOW, window_rect=RECT,
        on_intent=sink or (lambda event: offered.append(event) or True),
        on_interrupt=interrupt or (lambda reason, event: interrupted.append((reason, event))),
        clock=clock, **options)
    core.start()
    return core, clock, offered, interrupted


@pytest.mark.parametrize("index", range(120))
def test_120_explicit_physical_event_cases_never_fabricate_or_replay_clicks(index):
    mode = index % 12
    core, clock, offered, interrupted = machine()
    x, y = -40 + index, 20 + index % 10
    if mode == 1:
        assert core.handle("left_down", 400, y) is False
        assert core.handle("left_up", 400, y) is False
    elif mode == 2:
        assert core.handle("left_down", x, y, injected=True) is False
        assert core.handle("left_up", x, y, injected=True) is False
    elif mode == 3:
        assert core.handle("left_down", x, y, modifiers=True) is False
        assert core.handle("left_up", x, y) is False
        assert interrupted[0][0] == "modified_click_unsupported"
    else:
        assert core.handle("left_down", x, y) is True
        assert offered == []  # A down alone is never an executable intent.
        if mode == 4:
            assert core.handle("move", x+30, y) is False
            assert core.handle("left_up", x+30, y) is True
            assert interrupted[0][0] == "drag_unsupported"
        elif mode == 5:
            clock.now += .7
            assert core.handle("tick") is False
            assert core.handle("left_up", x, y) is True
            assert interrupted[0][0] == "long_press_unsupported"
        elif mode == 7:
            assert core.handle("left_up", x, y, context_valid=False) is True
            assert interrupted[0][0] == "window_changed"
        elif mode == 8:
            core._sink = lambda _event: False
            assert core.handle("left_up", x, y) is True
            assert interrupted[0][0] == "intent_queue_rejected"
        elif mode == 9:
            def broken(_event):
                raise RuntimeError("sink failed")
            core._sink = broken
            assert core.handle("left_up", x, y) is True
            assert interrupted[0][0] == "intent_sink_failed"
        elif mode == 10:
            core.pause()
            with pytest.raises(ValueError, match="cannot_resume"):
                core.resume()
            assert core.handle("left_up", x, y) is True
            core.resume()
        elif mode == 11:
            assert core.handle("left_up", "invalid", y) is True
            assert interrupted[0][0] == "hook_event_invalid"
        else:
            clock.now += .04
            assert core.handle("left_up", x, y) is True
            assert len(offered) == 1
            event = offered[0]
            assert event["source"] == "manual_click" and event["injected"] is False
            assert event["window_identity"] == WINDOW and event["occurred_at"] == 10.0
            assert event["action"] == {"kind": "click", "click_kind": "single",
                                       "position": [x-RECT[0], y-RECT[1]]}
            if mode == 6:
                clock.now += .1
                assert core.handle("left_down", x, y) is True
                assert core.handle("left_up", x, y) is True
                assert len(offered) == 1
                assert interrupted[0][0] == "double_click_unsupported"
    assert len(offered) == (1 if mode in {0, 6} else 0)
    assert core.snapshot()["pending_pair"] is None
    assert core.snapshot()["input_dispatched"] is False
    assert json.loads(json.dumps(core.snapshot(), allow_nan=False)) == core.snapshot()


def test_long_sequence_preserves_order_and_never_records_injected_executor_pairs():
    core, clock, offered, _ = machine()
    for index in range(128):
        clock.now += 1
        x, y = index, 40
        assert core.handle("left_down", x, y) is True
        assert core.handle("left_down", x, y, injected=True) is False
        assert core.handle("left_up", x, y, injected=True) is False
        assert core.snapshot()["swallowed_down_pending_up"] is True
        assert core.handle("left_up", x, y) is True
    assert len(offered) == 128 and len({e["event_id"] for e in offered}) == 128
    assert [e["action"]["position"][0] for e in offered] == list(range(100, 228))
    assert all(e["action"]["click_kind"] == "single" for e in offered)


def test_pause_pairs_the_consumed_down_and_resume_cannot_replay_it():
    core, clock, offered, _ = machine()
    assert core.handle("left_down", 0, 0) is True
    core.pause()
    assert core.snapshot()["swallowed_down_pending_up"] is True
    assert core.handle("left_up", 0, 0) is True
    assert offered == []
    core.resume()
    clock.now += 1
    assert core.handle("left_up", 0, 0) is False
    assert core.handle("left_down", 1, 1) is True
    assert core.handle("left_up", 1, 1) is True
    assert len(offered) == 1


def test_stop_records_abandoned_consumed_pair_without_synthetic_release_or_intent():
    core, _, offered, interrupted = machine()
    assert core.handle("left_down", 0, 0) is True
    closed = core.close()
    assert closed["pending_pair"] is None and closed["state"] == "stopped"
    assert closed["abandoned_pair"]["action"]["position"] == [100, 50]
    assert closed["abandoned_pair_disposition"] == "original_down_was_not_dispatched"
    assert interrupted[0][0] == "stopped_pending_pair" and offered == []
    assert core.handle("left_up", 0, 0) is False
    assert core.close() == closed


def test_context_change_outside_selected_window_pauses_but_passes_other_app_click():
    core, _, offered, interrupted = machine()
    assert core.handle("left_down", 500, 500, point_allowed=False, context_valid=False) is False
    assert core.handle("left_up", 500, 500, point_allowed=False, context_valid=False) is False
    assert interrupted[0][0] == "window_changed" and offered == []


@pytest.mark.parametrize("stage", ["down", "up"])
def test_clock_failure_preserves_pair_consumption(stage):
    core, clock, offered, interrupted = machine()
    if stage == "up":
        assert core.handle("left_down", 0, 0) is True
    clock.failed = True
    assert core.handle("left_" + stage, 0, 0) is (stage == "up")
    assert core.snapshot()["pending_pair"] is None
    assert interrupted[0][0] == "hook_time_unavailable" and offered == []


def test_sink_cancellation_and_interrupt_callback_errors_never_unwind_into_native_hook():
    def sink(_event):
        raise SystemExit("cancelled")
    def interrupt(_reason, _event):
        raise KeyboardInterrupt()
    core, _, _, _ = machine(sink=sink, interrupt=interrupt)
    assert core.handle("left_down", 0, 0) is True
    assert core.handle("left_up", 0, 0) is True
    snapshot = core.snapshot()
    assert snapshot["state"] == "paused" and snapshot["callback_errors"] == ["KeyboardInterrupt"]


def test_inputs_and_snapshots_are_detached_and_rectangle_can_have_negative_origin():
    window, rect = deepcopy(WINDOW), deepcopy(RECT)
    events = []
    core = ClickIntentStateMachine(window_identity=window, window_rect=rect,
        on_intent=lambda e: events.append(e) or True, on_interrupt=lambda *_: None)
    window["handle"] = 99
    rect[0] = 999
    core.start()
    core.handle("left_down", -90, -40)
    core.handle("left_up", -90, -40)
    events[0]["window_identity"]["handle"] = 99
    snapshot = core.snapshot()
    snapshot["window_identity"]["handle"] = 98
    assert core.snapshot()["window_identity"] == WINDOW


class FakeDriver:
    def __init__(self, callback):
        self.callback = callback
        self.stop = Event()
        self.installed = Event()
        self.uninstalled = 0
        self.uninstall_error = False

    def install(self):
        self.installed.set()

    def pump(self):
        assert self.stop.wait(3), "fake driver was not closed"

    def request_stop(self):
        self.stop.set()

    def uninstall(self):
        self.uninstalled += 1
        if self.uninstall_error:
            raise OSError("fake unhook failed")

    def allowed_at_point(self, _x, _y, _identity):
        return True

    def current_window(self, _identity):
        return True


def hook(**options):
    drivers, offered, interrupted = [], [], []
    def factory(callback):
        driver = FakeDriver(callback)
        drivers.append(driver)
        return driver
    instance = WindowsClickHook(window_identity=WINDOW, window_rect=RECT,
        on_intent=lambda event: offered.append(event) or True,
        on_interrupt=lambda reason, event: interrupted.append((reason, event)),
        _driver_factory=options.pop("_driver_factory", factory), **options)
    return instance, drivers, offered, interrupted


def test_constructor_and_snapshot_install_nothing_and_fake_native_thread_unhooks_on_close():
    instance, drivers, offered, _ = hook()
    assert drivers == [] and instance.snapshot()["cleanup_verified"] is True
    try:
        assert instance.start()["native_thread_alive"] is True
        assert drivers[0].callback("left_down", 0, 0) is True
        assert drivers[0].callback("left_up", 0, 0) is True
        assert len(offered) == 1
    finally:
        closed = instance.close()
    assert closed["cleanup_verified"] is True and closed["native_thread_alive"] is False
    assert closed["state"] == "stopped" and drivers[0].uninstalled == 1
    assert instance.close()["cleanup_verified"] is True


def test_injected_callback_passes_without_context_callbacks_even_while_pair_pending():
    calls = []
    instance, drivers, offered, _ = hook(allowed_at_point=lambda *args: calls.append(args) or True,
        current_window=lambda: True)
    instance.start()
    try:
        callback = drivers[0].callback
        assert callback("left_down", 0, 0) is True
        count = len(calls)
        assert callback("left_down", 0, 0, True) is False
        assert callback("left_up", 0, 0, True) is False
        assert len(calls) == count
        assert callback("left_up", 0, 0) is True and len(offered) == 1
    finally:
        instance.close()


def test_context_callback_failure_still_swallows_original_up_and_pauses():
    failed = Event()
    def current():
        if failed.is_set():
            raise OSError("context gone")
        return True
    instance, drivers, offered, interrupted = hook(current_window=current)
    instance.start()
    try:
        assert drivers[0].callback("left_down", 0, 0) is True
        failed.set()
        assert drivers[0].callback("left_up", 0, 0) is True
        assert instance.snapshot()["pending_pair"] is None and offered == []
        assert interrupted[0][0] == "hook_context_unavailable"
    finally:
        instance.close()


def test_unhook_failure_stays_unverified_until_explicit_cleanup_retry():
    instance, drivers, _, _ = hook()
    instance.start()
    drivers[0].uninstall_error = True
    with pytest.raises(OSError, match="fake unhook failed"):
        instance.close()
    assert instance.snapshot()["cleanup_verified"] is False
    assert instance.snapshot()["native_thread_alive"] is False
    drivers[0].uninstall_error = False
    assert instance.close()["cleanup_verified"] is True


def test_install_failure_leaves_no_apparently_active_hook():
    class Broken(FakeDriver):
        def install(self):
            raise OSError("install failed")
    instance, _, offered, _ = hook(_driver_factory=Broken)
    with pytest.raises(RuntimeError, match="start_failed"):
        instance.start()
    snapshot = instance.snapshot()
    assert snapshot["cleanup_verified"] is True and snapshot["native_thread_alive"] is False
    assert snapshot["state"] == "stopped" and offered == []


def test_unexpected_message_loop_exit_notifies_runtime_instead_of_silently_staying_active():
    class EndsImmediately(FakeDriver):
        def pump(self):
            return
    instance, _, offered, interrupted = hook(_driver_factory=EndsImmediately)
    instance.start()
    instance._thread.join(2)
    assert instance.snapshot()["cleanup_verified"] is True
    assert instance.snapshot()["state"] == "stopped" and offered == []
    assert interrupted[0][0] == "native_hook_stopped"


def test_python_thread_start_failure_has_no_native_resources(monkeypatch):
    class CannotStart:
        def __init__(self, **_kwargs):
            pass
        def start(self):
            raise RuntimeError("thread not started")
        def is_alive(self):
            return False
    monkeypatch.setattr("app.function_memory.windows_click_hook.Thread", CannotStart)
    instance, drivers, _, _ = hook()
    with pytest.raises(RuntimeError, match="thread not started"):
        instance.start()
    assert drivers == []
    assert instance.close()["cleanup_verified"] is True


@pytest.mark.parametrize("override", [None, 500])
def test_system_double_click_interval_is_loaded_before_hook_install_unless_explicitly_overridden(override):
    drivers = []
    class SlowDoubleClick(FakeDriver):
        def double_click_settings(self):
            assert not self.installed.is_set()
            return 1000, 6
    def factory(callback):
        driver = SlowDoubleClick(callback)
        drivers.append(driver)
        return driver
    clock = Clock()
    instance, _, offered, interrupted = hook(_driver_factory=factory, clock=clock,
        double_click_ms=override)
    instance.start()
    try:
        callback = drivers[0].callback
        assert callback("left_down", 0, 0) is True
        assert callback("left_up", 0, 0) is True
        clock.now += .7
        assert callback("left_down", 0, 0) is True
        assert callback("left_up", 0, 0) is True
        assert len(offered) == (1 if override is None else 2)
        assert bool(interrupted) is (override is None)
    finally:
        instance.close()


def test_close_during_install_is_seen_before_message_pump_and_joined():
    entered, release = Event(), Event()
    class Slow(FakeDriver):
        def install(self):
            entered.set()
            assert release.wait(2)
    instance, _, _, _ = hook(_driver_factory=Slow)
    errors = []
    def start():
        try:
            instance.start()
        except BaseException as error:
            errors.append(error)
    starter = Thread(target=start)
    starter.start()
    assert entered.wait(2)
    closer = Thread(target=instance.close)
    closer.start()
    release.set()
    starter.join(2)
    closer.join(2)
    assert not starter.is_alive() and not closer.is_alive() and not errors
    assert instance.snapshot()["cleanup_verified"] is True
    assert instance.snapshot()["state"] == "stopped"


def test_default_native_association_checks_process_and_owner_chain_without_real_win32():
    class User:
        def GetWindowThreadProcessId(self, handle, pointer):
            ctypes.cast(pointer, ctypes.POINTER(wintypes.DWORD)).contents.value = 22 if handle == 99 else 11
        def GetAncestor(self, handle, _flag):
            return {8: 7, 9: 9, 7: 7, 99: 99}.get(handle, handle)
        def GetWindow(self, handle, _flag):
            return {9: 7, 99: 7}.get(handle, 0)
    driver = _Win32HookDriver.__new__(_Win32HookDriver)
    driver._user = User()
    assert driver._associated(7, WINDOW) is True
    assert driver._associated(8, WINDOW) is True
    assert driver._associated(9, WINDOW) is True
    assert driver._associated(99, WINDOW) is False
    assert driver._associated(0, WINDOW) is False


class NativeMouseEvent(ctypes.Structure):
    _fields_ = [("pt", wintypes.POINT), ("mouseData", wintypes.DWORD),
                ("flags", wintypes.DWORD), ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.c_size_t)]


class FakeNativeUser:
    """Python functions only: installing this driver touches no Win32 API."""
    def __init__(self):
        self.calls = []
        self.keys_fail = False
        self.messages = [0x0113, 0x0012]

    def PeekMessageW(self, *_args):
        self.calls.append("create_queue")
        return 0

    def SetWindowsHookExW(self, hook_id, callback, module, thread):
        assert hook_id == 14 and callback.value and module == 123 and thread == 0
        self.calls.append("install")
        return 456

    def SetTimer(self, window, timer, interval, callback):
        assert window is None and timer == 0 and interval == 50 and callback is None
        self.calls.append("timer")
        return 789

    def GetAsyncKeyState(self, _key):
        if self.keys_fail:
            raise OSError("simulated native context failure")
        return 0

    def CallNextHookEx(self, *_args):
        self.calls.append("pass")
        return 73

    def GetMessageW(self, pointer, *_args):
        message = self.messages.pop(0)
        ctypes.cast(pointer, ctypes.POINTER(wintypes.MSG)).contents.message = message
        ctypes.cast(pointer, ctypes.POINTER(wintypes.MSG)).contents.wParam = 789
        return 0 if message == 0x0012 else 1

    def PostThreadMessageW(self, thread, message, a, b):
        assert (thread, message, a, b) == (99, 0x0012, 0, 0)
        self.calls.append("quit")
        return 1

    def KillTimer(self, window, timer):
        assert window is None and timer == 789
        self.calls.append("kill_timer")
        return 1

    def UnhookWindowsHookEx(self, handle):
        assert handle == 456
        self.calls.append("unhook")
        return 1


def fake_native(handler):
    driver = _Win32HookDriver.__new__(_Win32HookDriver)
    driver._handler, driver._user = handler, FakeNativeUser()
    driver._kernel = SimpleNamespace(GetCurrentThreadId=lambda: 99, GetModuleHandleW=lambda _: 123)
    driver._handle = driver._thread_id = driver._callback = driver._timer = None
    driver.install()
    return driver


def test_ctypes_callback_pairs_and_injection_passthrough_with_only_python_native_stubs():
    core, _, offered, _ = machine()
    handler = lambda message, x, y, injected, modifiers, **native: core.handle(message, x, y,
        injected=injected, modifiers=modifiers, **native)
    driver = fake_native(handler)
    event = NativeMouseEvent(wintypes.POINT(0, 0), 0, 0, 0, 0)
    pointer = ctypes.addressof(event)
    assert driver._callback(-1, 0x0201, pointer) == 73
    assert driver._callback(0, 0x0201, pointer) == 1
    event.flags = 1
    driver._user.keys_fail = True  # Injected events must bypass modifier reads.
    assert driver._callback(0, 0x0201, pointer) == 73
    assert driver._callback(0, 0x0202, pointer) == 73
    event.flags = 0
    driver._user.keys_fail = False
    assert driver._callback(0, 0x0202, pointer) == 1
    assert len(offered) == 1
    driver.request_stop()
    driver.uninstall()
    assert driver._callback is None and driver._handle is None and driver._timer is None
    assert driver._user.calls[-3:] == ["quit", "kill_timer", "unhook"]


def test_ctypes_callback_context_failure_cannot_let_a_previously_consumed_up_through():
    instance, _, offered, interrupted = hook()
    instance._machine.start()
    driver = fake_native(instance._on_native)
    instance._driver = driver
    instance._allowed_at_point = lambda _x, _y: True
    instance._current_window = lambda: True
    event = NativeMouseEvent(wintypes.POINT(0, 0), 0, 0, 0, 0)
    assert driver._callback(0, 0x0201, ctypes.addressof(event)) == 1
    driver._user.keys_fail = True
    assert driver._callback(0, 0x0202, ctypes.addressof(event)) == 1
    assert offered == [] and interrupted[0][0] == "native_callback_failed"
    assert instance.snapshot()["pending_pair"] is None
    driver.uninstall()


def test_native_message_timer_services_long_press_without_dispatch_or_real_windows():
    seen = []
    driver = fake_native(lambda *event: seen.append(event) or False)
    driver.pump()
    assert seen == [("tick", 0, 0, False, False)]
    driver.uninstall()


def physical_pair(core, clock, *, down=100, up=120, x=0, y=0, hold=.02):
    assert core.handle("left_down", x, y, native_time_ms=down) is True
    clock.now += hold
    return core.handle("left_up", x, y, native_time_ms=up)


@pytest.mark.parametrize("index", range(120))
def test_120_explicit_mixed_gestures_keep_one_intent_or_a_clear_gap(index):
    variant = index % 12
    core, clock, offered, interrupted = machine(click_kind="single" if variant == 0 else "double",
        double_click_width_px=10, double_click_height_px=4)
    if variant == 0:
        assert physical_pair(core, clock) is True
        assert len(offered) == 1 and offered[0]["action"]["click_kind"] == "single"
        assert offered[0]["intent_ready_at"] == clock.now
        return
    if variant == 2:
        assert physical_pair(core, clock, down=0xfffffff0, up=0xfffffff8) is True
    else:
        assert physical_pair(core, clock) is True
    assert offered == [] and core.snapshot()["pending_gesture"] is not None
    assert core.snapshot()["swallowed_down_pending_up"] is False
    if variant == 3:
        clock.now += .501
        assert core.handle("tick") is False
        assert core.snapshot()["state"] == "paused" and offered == []
        assert core.handle("left_down", 0, 0, native_time_ms=700) is False
        return
    if variant == 7:
        before = core.snapshot()
        assert core.handle("left_down", 999, 999, injected=True, context_valid=False) is False
        assert core.handle("left_up", 999, 999, injected=True, context_valid=False) is False
        assert core.snapshot() == before
    if variant == 9:
        core.pause()
        assert core.handle("left_down", 0, 0, native_time_ms=200) is False
        assert core.handle("left_up", 0, 0, native_time_ms=220) is False
        core.resume(click_kind="single")
        assert core.snapshot()["click_kind"] == "single" and offered == []
        return
    # Callback scheduling delay does not change the native down-to-down time.
    clock.now += 1 if variant == 10 else .05
    down, up = (0x20, 0x40) if variant == 2 else (200, 220)
    if variant == 4: down, up = 110, 130  # Second down precedes the original first up.
    if variant == 11: down, up = 601, 620
    x, y = (5, 0) if variant == 5 else (0, 2) if variant == 6 else (4, 1) if variant == 1 else (0, 0)
    assert core.handle("left_down", x, y, native_time_ms=down, modifiers=variant == 8) is (variant != 8)
    if variant == 8:
        assert core.handle("left_up", x, y, native_time_ms=up) is False
    else:
        clock.now += .02
        assert core.handle("left_up", x, y, native_time_ms=up) is True
    if variant in {4, 5, 6, 8, 11}:
        assert offered == [] and core.snapshot()["state"] == "paused"
        assert core.snapshot()["pending_pair"] is None
    else:
        assert len(offered) == 1 and offered[0]["action"] == {"kind": "click", "click_kind": "double", "position": [100, 50]}
        event = offered[0]
        assert event["occurred_at"] == event["physical_down_at"] == 10
        assert event["physical_up_at"] == event["intent_ready_at"] == clock.now
        assert len(event["physical_clicks"]) == 2
        from app.function_memory.recording import _double_click_physical
        assert _double_click_physical(event)[0] == event["physical_clicks"]
        assert core.snapshot()["pending_gesture"] is None


def test_double_mode_needs_native_stamps_and_keeps_consumed_up_during_pause():
    core, clock, offered, interrupted = machine(click_kind="double")
    assert core.handle("left_down", 0, 0) is True
    assert core.snapshot()["state"] == "paused"
    with pytest.raises(ValueError, match="cannot_resume"):
        core.resume(click_kind="single")
    assert core.handle("left_up", 0, 0) is True
    core.resume(click_kind="double")
    assert physical_pair(core, clock) is True
    with pytest.raises(ValueError, match="cannot_resume"):
        core.resume(click_kind="single")
    assert core.snapshot()["pending_gesture"] is not None
    core.pause()
    core.resume(click_kind="single")
    assert offered == [] and core.snapshot()["click_kind"] == "single"


def test_double_second_held_pair_is_cancelled_and_original_up_consumed_without_replay():
    core, clock, offered, interrupted = machine(click_kind="double")
    physical_pair(core, clock)
    clock.now += .05
    assert core.handle("left_down", 0, 0, native_time_ms=200) is True
    core.pause()
    assert core.handle("left_up", 0, 0, native_time_ms=220) is True
    core.resume()
    assert core.snapshot()["click_kind"] == "double" and offered == []
    assert physical_pair(core, clock, down=300, up=1000) is True
    assert core.snapshot()["state"] == "paused" and offered == []
