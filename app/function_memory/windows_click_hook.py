"""Bound-window explicit single/double teaching; no capture or input dispatch.

The hook consumes a physical left down/up pair before offering one complete
intent to a nonblocking sink. Double mode consumes two complete physical pairs;
single mode never waits to discover a second click. No consumed event is replayed.
Callbacks supplied here must be fast: no screenshot, I/O or owner-thread waits.
"""
from copy import deepcopy
import ctypes
from ctypes import wintypes
from math import isfinite
import os
from threading import Event, RLock, Thread, current_thread
from time import monotonic
from uuid import uuid4

from .recording import _identity


class ClickIntentStateMachine:
    """Pure physical-pair bookkeeping; ``handle`` returns whether to swallow.

    Pausing keeps an already consumed down until its physical up is swallowed.
    Closing discards it: no application received that down, so no synthetic up
    is needed. Long presses are rejected on the next event or explicit tick.
    """

    def __init__(self, *, window_identity, window_rect, on_intent, on_interrupt,
                 clock=monotonic, max_click_ms=600, max_move_px=5,
                 double_click_ms=500, double_click_px=5, double_click_width_px=4,
                 double_click_height_px=4, click_kind="single"):
        self.window_identity = _identity(window_identity)
        if (type(window_rect) not in (list, tuple) or len(window_rect) != 4
                or any(type(v) is not int for v in window_rect)
                or window_rect[2] <= window_rect[0] or window_rect[3] <= window_rect[1]):
            raise ValueError("function_memory_hook_window_rect_invalid")
        if not all(callable(v) for v in (on_intent, on_interrupt, clock)):
            raise ValueError("function_memory_hook_callbacks_invalid")
        if (any(type(v) not in (int, float) or not isfinite(v) or v <= 0
                for v in (max_click_ms, double_click_ms))
                or any(type(v) is not int or v < 0 for v in (max_move_px, double_click_px))):
            raise ValueError("function_memory_hook_budget_invalid")
        self.window_rect = list(window_rect)
        self._sink, self._interrupt_callback, self._clock = on_intent, on_interrupt, clock
        self._max_click = max_click_ms / 1000
        self._max_move = max_move_px
        self._double_interval, self._double_pixels = double_click_ms / 1000, double_click_px
        self._configure_double_rectangle(double_click_width_px, double_click_height_px)
        if type(click_kind) is not str or click_kind not in {"single", "double"}:
            raise ValueError("function_memory_hook_click_kind_invalid")
        self._click_kind = click_kind
        self._lock = RLock()
        self._state, self._pending, self._last, self._gesture = "idle", None, None, None
        self._gaps, self._callback_errors = [], []
        self._offered = 0
        self._abandoned_pair = None
        self._abandoned_gesture = None

    def start(self):
        with self._lock:
            if self._state != "idle":
                raise ValueError("function_memory_hook_already_started")
            self._state = "recording"
            return self.snapshot()

    def pause(self):
        with self._lock:
            if self._state not in {"recording", "paused"}:
                raise ValueError("function_memory_hook_not_running")
            self._state = "paused"
            self._cancel_gesture("paused_incomplete_double")
            if self._pending:
                self._pending["invalid"] = True
            return self.snapshot()

    def resume(self, *, click_kind=None):
        with self._lock:
            if self._state != "paused" or self._pending is not None or self._gesture is not None:
                raise ValueError("function_memory_hook_cannot_resume")
            if click_kind is not None:
                if type(click_kind) is not str or click_kind not in {"single", "double"}:
                    raise ValueError("function_memory_hook_click_kind_invalid")
                self._click_kind = click_kind
            self._state = "recording"
            self._last = None
            return self.snapshot()

    def close(self):
        with self._lock:
            if self._pending:
                self._abandoned_pair = deepcopy(self._pending["event"])
                self._interrupt("stopped_pending_pair", self._pending["event"])
            self._pending = None
            self._cancel_gesture("stopped_incomplete_double")
            self._state = "stopped"
            return self.snapshot()

    def snapshot(self):
        with self._lock:
            return deepcopy({"state": self._state, "window_identity": self.window_identity,
                "window_rect": self.window_rect, "pending_pair": self._pending,
                "pending_gesture": self._gesture, "click_kind": self._click_kind,
                "abandoned_gesture": self._abandoned_gesture,
                "swallowed_down_pending_up": self._pending is not None,
                "abandoned_pair": self._abandoned_pair,
                "abandoned_pair_disposition": ("original_down_was_not_dispatched" if self._abandoned_pair else None),
                "gaps": self._gaps, "callback_errors": self._callback_errors,
                "offered_intents": self._offered, "input_dispatched": False,
                "double_click_settings": {"time_ms": round(self._double_interval * 1000),
                    "width_px": self._double_width, "height_px": self._double_height},
                "physical_hook_supported_actions": ["single_left_click", "double_left_click"]})

    def _configure_double_rectangle(self, width, height):
        if any(type(value) is not int or value <= 0 for value in (width, height)):
            raise ValueError("function_memory_hook_double_click_settings_invalid")
        self._double_width, self._double_height = width, height

    def _cancel_gesture(self, reason):
        if self._gesture is not None:
            self._abandoned_gesture = deepcopy(self._gesture)
            if reason not in self._gaps:
                self._gaps.append(reason)
            self._gesture = None

    def _configure_double_click(self, milliseconds, pixels, *, width=None, height=None):
        if (type(milliseconds) not in (int, float) or not isfinite(milliseconds) or milliseconds <= 0
                or type(pixels) is not int or pixels < 0):
            raise ValueError("function_memory_hook_double_click_settings_invalid")
        with self._lock:
            self._double_interval, self._double_pixels = milliseconds / 1000, pixels
            if width is not None or height is not None:
                self._configure_double_rectangle(width, height)

    def _interrupt(self, reason, event=None):
        notify = reason not in self._gaps or self._state == "recording"
        if reason not in self._gaps:
            self._gaps.append(reason)
        if self._state != "stopped":
            self._state = "paused"
        if self._pending:
            self._pending["invalid"] = True
        self._cancel_gesture(reason)
        if notify:
            try:
                self._interrupt_callback(reason, deepcopy(event))
            except BaseException as error:
                # Exceptions must never unwind into a ctypes hook callback.
                self._callback_errors.append(type(error).__name__)

    def interrupt(self, reason):
        with self._lock:
            self._interrupt(reason, self._pending["event"] if self._pending else None)

    def fail_event(self, message, reason):
        """Fail closed for an owned pair, without calling the clock/callback I/O."""
        with self._lock:
            swallow = self._pending is not None and message in {"left_down", "left_up"}
            self._interrupt(reason, self._pending["event"] if self._pending else None)
            if message == "left_up":
                self._pending = None
            return swallow

    def handle(self, message, x=0, y=0, *, injected=False, modifiers=False,
               point_allowed=True, context_valid=True, native_time_ms=None):
        with self._lock:
            if injected or self._state in {"idle", "stopped"}:
                return False
            if (any(type(v) is not bool for v in (modifiers, point_allowed, context_valid))
                    or any(type(v) is not int for v in (x, y))):
                return self.fail_event(message, "hook_event_invalid")
            if not context_valid:
                self._interrupt("window_changed", self._pending["event"] if self._pending else None)
            # A claimed physical up is swallowed even if time/context is now
            # unavailable. Letting it through cannot restore the consumed down.
            swallow = self._pending is not None and message in {"left_down", "left_up"}
            try:
                now = self._clock()
                if type(now) not in (int, float) or not isfinite(now):
                    raise ValueError("invalid_hook_time")
            except BaseException:
                self._interrupt("hook_time_unavailable")
                if message == "left_up":
                    self._pending = None
                return swallow
            pending = self._pending
            if self._gesture is not None and pending is None and message == "tick":
                if now - self._gesture["occurred_at"] > self._double_interval or now < self._gesture["occurred_at"]:
                    self._interrupt("double_click_timeout", self._gesture)
            if pending is not None:
                event = pending["event"]
                if not context_valid:
                    self._interrupt("window_changed", event)
                if modifiers:
                    self._interrupt("modified_click_unsupported", event)
                if now < pending["down_at"] or now - pending["down_at"] > self._max_click:
                    self._interrupt("long_press_unsupported", event)
                if abs(x - pending["screen_x"]) > self._max_move or abs(y - pending["screen_y"]) > self._max_move:
                    if message in {"move", "left_up"}:
                        self._interrupt("drag_unsupported", event)
                if message == "left_down":
                    self._interrupt("overlapping_physical_down", event)
                    return True
                if message == "other":
                    self._interrupt("unsupported_physical_input", event)
                if message != "left_up":
                    return False
                self._pending = None
                if pending["invalid"] or self._state != "recording":
                    return True
                if not point_allowed:
                    self._interrupt("window_changed", event)
                    return True
                if self._click_kind == "double":
                    native_down = pending.get("native_down_time_ms")
                    if (type(native_time_ms) is not int or not 0 <= native_time_ms <= 0xffffffff
                            or type(native_down) is not int
                            or ((native_time_ms - native_down) & 0xffffffff) > self._max_click * 1000):
                        self._interrupt("double_click_physical_time_invalid", event)
                        return True
                    left, top, _, _ = self.window_rect
                    event["physical_clicks"].append({"down_at": pending["down_at"], "up_at": now,
                        "down_position": [pending["screen_x"]-left, pending["screen_y"]-top],
                        "up_position": [x-left, y-top], "native_down_time_ms": native_down,
                        "native_up_time_ms": native_time_ms})
                    if len(event["physical_clicks"]) == 1:
                        self._gesture = event
                        return True
                    self._gesture = None
                # occurred_at remains the original physical down. A complete
                # pair becomes available only now; holding the button within
                # max_click_ms must not consume the queue freshness budget.
                event["physical_up_at"] = now
                event["intent_ready_at"] = now
                self._last = (now, x, y) if self._click_kind == "single" else None
                try:
                    accepted = self._sink(deepcopy(event))
                except BaseException:
                    self._interrupt("intent_sink_failed", event)
                    return True
                if accepted is not True:
                    self._interrupt("intent_queue_rejected", event)
                else:
                    self._offered += 1
                return True
            if message == "other" and self._state == "recording":
                self._interrupt("unsupported_physical_input")
            if message != "left_down" or self._state != "recording":
                return False
            left, top, right, bottom = self.window_rect
            if not (left <= x < right and top <= y < bottom) or not point_allowed:
                # LL callbacks precede window activation. Cancel an already
                # queued teaching click now, before this passed-through down
                # can overlap its dispatch; waiting for foreground change is late.
                self._interrupt("window_changed")
                return False
            if not context_valid:
                self._interrupt("window_changed")
                return False
            if modifiers:
                self._interrupt("modified_click_unsupported")
                return False
            event = self._gesture or {"event_id": "manual-" + uuid4().hex, "source": "manual_click",
                "window_identity": deepcopy(self.window_identity), "occurred_at": now,
                "physical_down_at": now,
                "action": {"kind": "click", "click_kind": self._click_kind, "position": [x-left, y-top]},
                "injected": False}
            self._pending = {"event": event, "screen_x": x, "screen_y": y,
                             "down_at": now, "invalid": False, "native_down_time_ms": native_time_ms}
            if self._click_kind == "double":
                if type(native_time_ms) is not int or not 0 <= native_time_ms <= 0xffffffff:
                    self._interrupt("double_click_native_time_missing", event)
                elif self._gesture is None:
                    event["physical_clicks"] = []
                    event["double_click_settings"] = {"time_ms": round(self._double_interval * 1000),
                        "width_px": self._double_width, "height_px": self._double_height}
                else:
                    first = event["physical_clicks"][0]
                    delta = (native_time_ms - first["native_down_time_ms"]) & 0xffffffff
                    # SM_CX/YDOUBLECLK are FULL dimensions, not radii. Accept
                    # only the strict interior, conservatively excluding edges.
                    # https://learn.microsoft.com/windows/win32/api/winuser/nf-winuser-getsystemmetrics
                    if (delta > event["double_click_settings"]["time_ms"]
                            or ((native_time_ms-first["native_up_time_ms"]) & 0xffffffff) >= 0x80000000
                            or 2 * abs(x-left-first["down_position"][0]) >= self._double_width
                            or 2 * abs(y-top-first["down_position"][1]) >= self._double_height):
                        self._interrupt("double_click_pair_mismatch", event)
            elif self._last is not None:
                stamp, previous_x, previous_y = self._last
                if (0 <= now-stamp <= self._double_interval
                        and abs(x-previous_x) <= self._double_pixels and abs(y-previous_y) <= self._double_pixels):
                    self._interrupt("double_click_unsupported", event)
            return True


class WindowsClickHook:
    """One native hook/message thread, sharing no execution ownership.

    ``allowed_at_point(x,y)`` and ``current_window()`` optionally return fast
    cached/native booleans. Defaults verify the selected root or native owner
    chain and its process, rather than accepting any point in its rectangle.
    The execution adapter must revalidate full identity before real dispatch.
    """

    def __init__(self, *, window_identity, window_rect, on_intent, on_interrupt,
                 allowed_at_point=None, current_window=None, clock=monotonic,
                 max_click_ms=600, max_move_px=5, double_click_ms=None,
                 double_click_px=None, click_kind="single", _driver_factory=None):
        for callback in (allowed_at_point, current_window):
            if callback is not None and not callable(callback):
                raise ValueError("function_memory_hook_context_callback_invalid")
        self._machine = ClickIntentStateMachine(window_identity=window_identity,
            window_rect=window_rect, on_intent=on_intent, on_interrupt=on_interrupt,
            clock=clock, max_click_ms=max_click_ms, max_move_px=max_move_px,
            click_kind=click_kind,
            double_click_ms=500 if double_click_ms is None else double_click_ms,
            double_click_px=5 if double_click_px is None else double_click_px)
        self._double_click_overrides = double_click_ms, double_click_px
        self._allowed_at_point, self._current_window = allowed_at_point, current_window
        self._initialize_thread(_driver_factory or _Win32HookDriver)

    def _initialize_thread(self, driver_factory):
        self._factory = driver_factory
        self._guard, self._ready = RLock(), Event()
        self._stop_requested = Event()
        self._thread, self._driver, self._error = None, None, None
        self._cleanup_verified = True

    def start(self):
        with self._guard:
            if self._thread is not None:
                raise ValueError("function_memory_hook_already_started")
            self._machine.start()
            self._cleanup_verified = False
            self._thread = Thread(target=self._run, name="function-memory-click-hook", daemon=False)
            try:
                self._thread.start()
            except BaseException:
                self._machine.close()
                self._cleanup_verified = True  # No native thread was started.
                raise
        if not self._ready.wait(3):
            self.close()
            raise RuntimeError("function_memory_hook_start_timeout")
        if self._error is not None:
            self.close()
            raise RuntimeError("function_memory_hook_start_failed") from self._error
        return self.snapshot()

    def _run(self):
        try:
            driver = self._factory(self._on_native)
            with self._guard:
                self._driver = driver
            settings = getattr(driver, "double_click_settings", None)
            if callable(settings):
                measured = settings()
                milliseconds = measured[0]
                width, height = measured[1:] if len(measured) == 3 else (None, None)
                pixels = max(5, width, height) if width is not None else measured[1]
                requested_time, requested_pixels = self._double_click_overrides
                self._machine._configure_double_click(
                    milliseconds if requested_time is None else requested_time,
                    pixels if requested_pixels is None else requested_pixels, width=width, height=height)
            driver.install()
            self._ready.set()
            if self._stop_requested.is_set():
                driver.request_stop()
            driver.pump()
        except BaseException as error:
            self._error = error
            self._machine.interrupt("native_hook_failed")
        finally:
            if not self._stop_requested.is_set() and self._error is None:
                self._machine.interrupt("native_hook_stopped")
            self._machine.close()
            try:
                if self._driver is not None:
                    self._driver.uninstall()
                self._cleanup_verified = True
            except BaseException as error:
                self._error = error
            self._ready.set()

    def _on_native(self, message, x, y, injected=False, modifiers=False, native_time_ms=None):
        # Injected input belongs to the executor/another program, not this
        # teaching. Do not even consult context callbacks for these events.
        if injected:
            return False
        if message.startswith("native_error:"):
            return self._machine.fail_event(message.split(":", 1)[1], "native_callback_failed")
        try:
            point = (self._allowed_at_point(x, y) if self._allowed_at_point is not None
                     else self._driver.allowed_at_point(x, y, self._machine.window_identity))
            current = (self._current_window() if self._current_window is not None
                       else self._driver.current_window(self._machine.window_identity))
            return self._machine.handle(message, x, y, injected=injected, modifiers=modifiers,
                point_allowed=point is True, context_valid=current is True, native_time_ms=native_time_ms)
        except BaseException:
            return self._machine.fail_event(message, "hook_context_unavailable")

    def pause(self):
        return self._machine.pause()

    def resume(self, *, click_kind=None):
        return self._machine.resume(click_kind=click_kind)

    def close(self):
        self._stop_requested.set()
        self._machine.close()
        with self._guard:
            thread, driver = self._thread, self._driver
        if thread is current_thread():
            raise RuntimeError("function_memory_hook_cannot_join_self")
        if thread is not None and thread.is_alive() and driver is not None:
            driver.request_stop()
            thread.join(3)
        elif thread is not None and thread.is_alive():
            # Installation may still be completing. Its thread observes the
            # stop flag immediately after install, before entering the pump.
            thread.join(3)
        if thread is not None and thread.is_alive():
            raise RuntimeError("function_memory_hook_cleanup_pending")
        if not self._cleanup_verified and driver is not None:
            driver.uninstall()
            self._cleanup_verified = True
        return self.snapshot()

    def snapshot(self):
        with self._guard:
            thread, cleanup, error = self._thread, self._cleanup_verified, self._error
        return {**self._machine.snapshot(), "native_thread_alive": bool(thread and thread.is_alive()),
                "cleanup_verified": cleanup,
                "native_error": type(error).__name__ if error else None}


class _Win32HookDriver:
    """ctypes implementation; instantiated only by an explicit start()."""

    def __init__(self, handler):
        if os.name != "nt":
            raise RuntimeError("function_memory_windows_hook_unavailable")
        self._handler = handler
        self._user = ctypes.WinDLL("user32", use_last_error=True)
        self._kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self._handle, self._thread_id, self._callback, self._timer = None, None, None, None
        self._user.SetWindowsHookExW.argtypes = [ctypes.c_int, ctypes.c_void_p, wintypes.HINSTANCE, wintypes.DWORD]
        self._user.SetWindowsHookExW.restype = wintypes.HHOOK
        self._user.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
        self._user.UnhookWindowsHookEx.restype = wintypes.BOOL
        self._user.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
        self._user.CallNextHookEx.restype = ctypes.c_ssize_t
        self._user.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
        self._user.GetMessageW.restype = wintypes.BOOL
        self._user.PeekMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT]
        self._user.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
        self._user.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
        self._user.DispatchMessageW.restype = ctypes.c_ssize_t
        self._user.GetAsyncKeyState.argtypes = [ctypes.c_int]
        self._user.GetAsyncKeyState.restype = wintypes.SHORT
        self._user.GetDoubleClickTime.argtypes = []
        self._user.GetDoubleClickTime.restype = wintypes.UINT
        self._user.GetSystemMetrics.argtypes = [ctypes.c_int]
        self._user.GetSystemMetrics.restype = ctypes.c_int
        self._user.SetTimer.argtypes = [wintypes.HWND, ctypes.c_size_t, wintypes.UINT, ctypes.c_void_p]
        self._user.SetTimer.restype = ctypes.c_size_t
        self._user.KillTimer.argtypes = [wintypes.HWND, ctypes.c_size_t]
        self._user.KillTimer.restype = wintypes.BOOL
        self._user.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        self._user.PostThreadMessageW.restype = wintypes.BOOL
        self._user.WindowFromPoint.argtypes = [wintypes.POINT]
        self._user.WindowFromPoint.restype = wintypes.HWND
        self._user.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
        self._user.GetAncestor.restype = wintypes.HWND
        self._user.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
        self._user.GetWindow.restype = wintypes.HWND
        self._user.GetForegroundWindow.restype = wintypes.HWND
        self._user.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        self._kernel.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        self._kernel.GetModuleHandleW.restype = wintypes.HMODULE
        self._kernel.GetCurrentThreadId.restype = wintypes.DWORD

    def double_click_settings(self):
        # Read only at explicit start, before installing the hook. A larger
        # system interval must not silently turn an unsupported double into two
        # recorded singles. The distance is conservative about rejecting pairs.
        return self._user.GetDoubleClickTime(), self._user.GetSystemMetrics(36), self._user.GetSystemMetrics(37)

    def install(self):
        class MouseEvent(ctypes.Structure):
            _fields_ = [("pt", wintypes.POINT), ("mouseData", wintypes.DWORD),
                        ("flags", wintypes.DWORD), ("time", wintypes.DWORD),
                        ("dwExtraInfo", ctypes.c_size_t)]
        prototype = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
        def callback(code, message, pointer):
            if code >= 0:
                x = y = 0
                try:
                    event = ctypes.cast(pointer, ctypes.POINTER(MouseEvent)).contents
                    if event.flags & 1:
                        return self._user.CallNextHookEx(self._handle, code, message, pointer)
                    x, y = event.pt.x, event.pt.y
                    if self._mouse_message(message, event, x, y):
                        return 1
                except BaseException:
                    kind = {0x0201: "left_down", 0x0202: "left_up", 0x0200: "move"}.get(message, "other")
                    if self._handler("native_error:" + kind, x, y, False, False):
                        return 1
            return self._user.CallNextHookEx(self._handle, code, message, pointer)
        self._callback = prototype(callback)
        self._thread_id = self._kernel.GetCurrentThreadId()
        # Establish the message queue before another thread can request stop.
        message = wintypes.MSG()
        self._user.PeekMessageW(ctypes.byref(message), None, 0, 0, 0)
        self._handle = self._user.SetWindowsHookExW(14, ctypes.cast(self._callback, ctypes.c_void_p),
            self._kernel.GetModuleHandleW(None), 0)
        if not self._handle:
            raise ctypes.WinError(ctypes.get_last_error())
        self._timer = self._user.SetTimer(None, 0, 50, None)
        if not self._timer:
            raise ctypes.WinError(ctypes.get_last_error())

    def _mouse_message(self, message, event, x, y):
        kind = {0x0201: "left_down", 0x0202: "left_up", 0x0200: "move"}.get(message, "other")
        modifiers = any(self._user.GetAsyncKeyState(key) & 0x8000 for key in (0x10, 0x11, 0x12, 0x5B, 0x5C))
        return self._handler(kind, x, y, False, modifiers, native_time_ms=int(event.time))

    def pump(self):
        message = wintypes.MSG()
        while True:
            result = self._user.GetMessageW(ctypes.byref(message), None, 0, 0)
            if result == -1:
                raise ctypes.WinError(ctypes.get_last_error())
            if result == 0:
                return
            if message.message == 0x0113 and message.wParam == self._timer:
                self._handler("tick", 0, 0, False, False)
                continue
            self._user.TranslateMessage(ctypes.byref(message))
            self._user.DispatchMessageW(ctypes.byref(message))

    def request_stop(self):
        if self._thread_id is not None and not self._user.PostThreadMessageW(self._thread_id, 0x0012, 0, 0):
            raise ctypes.WinError(ctypes.get_last_error())

    def uninstall(self):
        error = None
        if self._timer:
            if self._user.KillTimer(None, self._timer):
                self._timer = None
            else:
                error = ctypes.WinError(ctypes.get_last_error())
        if self._handle:
            if not self._user.UnhookWindowsHookEx(self._handle):
                error = ctypes.WinError(ctypes.get_last_error())
            else:
                self._handle = None
        if error is not None:
            raise error
        self._callback = None

    def _associated(self, handle, identity):
        expected = identity.get("handle", identity.get("target_window_handle"))
        visited = set()
        while handle and handle not in visited:
            visited.add(handle)
            process = wintypes.DWORD()
            self._user.GetWindowThreadProcessId(handle, ctypes.byref(process))
            if process.value != identity["process_id"]:
                return False
            if handle == expected:
                return True
            root = self._user.GetAncestor(handle, 2)
            handle = root if root and root != handle else self._user.GetWindow(handle, 4)
        return False

    def allowed_at_point(self, x, y, identity):
        return self._associated(self._user.WindowFromPoint(wintypes.POINT(x, y)), identity)

    def current_window(self, identity):
        return self._associated(self._user.GetForegroundWindow(), identity)


__all__ = ["ClickIntentStateMachine", "WindowsClickHook"]
