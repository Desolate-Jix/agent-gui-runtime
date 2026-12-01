"""Visible teaching-session observer. All physical input passes to Windows unchanged.

Keyboard observations are limited to the selected application/owned foreground
surface. Text is represented by an input parameter; neither translated input nor
field/clipboard contents are read. Registration exists only between start/close.
"""
import ctypes
from ctypes import wintypes
from time import monotonic

from .mixed_gestures import MixedGestures
from .recording import _identity
from .windows_click_hook import WindowsClickHook, _Win32HookDriver


_KEYS = {0x08: "Backspace", 0x09: "Tab", 0x0d: "Enter", 0x1b: "Escape",
         0x21: "PageUp", 0x22: "PageDown", 0x23: "End", 0x24: "Home", 0x25: "Left",
         0x26: "Up", 0x27: "Right", 0x28: "Down", 0x2d: "Insert", 0x2e: "Delete"}
_SHORTCUT_LETTERS = {0x41: "A", 0x43: "C", 0x46: "F", 0x53: "S", 0x58: "X", 0x59: "Y", 0x5a: "Z"}
_MODIFIER_KEYS = {0x10: "Shift", 0xa0: "Shift", 0xa1: "Shift", 0x11: "Ctrl", 0xa2: "Ctrl", 0xa3: "Ctrl",
                  0x12: "Alt", 0xa4: "Alt", 0xa5: "Alt", 0x5b: "Win", 0x5c: "Win"}
_MOUSE = {0x0200: "move", 0x0201: "left_down", 0x0202: "left_up", 0x0204: "right_down",
          0x0205: "right_up", 0x0207: "middle_down", 0x0208: "middle_up", 0x020a: "wheel",
          0x020b: "extra_down", 0x020c: "extra_up", 0x020e: "horizontal_wheel"}


class _KeyboardEvent(ctypes.Structure):
    _fields_ = [("vkCode", wintypes.DWORD), ("scanCode", wintypes.DWORD),
                ("flags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


def key_activity(vk, modifiers):
    if vk in _MODIFIER_KEYS or (vk == 0x77 and modifiers == ("Ctrl", "Alt")):
        return None  # The workbench recording chord is never a taught action.
    if (vk == 0x56 and modifiers == ("Ctrl",)) or (vk == 0x2d and modifiers == ("Shift",)):
        return "text_input", "paste"
    if 0x70 <= vk <= 0x87:
        name = "F" + str(vk - 0x6f)
    else:
        name = _KEYS.get(vk)
    if name is None and modifiers and not set(modifiers) <= {"Shift"}:
        name = _SHORTCUT_LETTERS.get(vk) if modifiers == ("Ctrl",) else None
        if name is None:
            return "unknown", "other_shortcut"
    if name:
        return "press_key", "+".join((*modifiers, name))
    if (vk in (0x20, 0xe5, 0xe7) or 0x30 <= vk <= 0x39 or 0x41 <= vk <= 0x5a
            or 0x60 <= vk <= 0x6f or 0xba <= vk <= 0xe2):
        return "text_input", "typing"
    return "unknown", "other_key"


class WindowsMixedHook(WindowsClickHook):
    """Use the existing joinable hook lifecycle with a pass-through event sink."""

    def __init__(self, *, window_identity, window_rect, on_event, on_interrupt, clock=monotonic,
                 _driver_factory=None):
        identity = _identity(window_identity)
        if not callable(on_event) or not callable(on_interrupt) or not callable(clock):
            raise ValueError("function_memory_hook_callbacks_invalid")
        if (not isinstance(window_rect, (tuple, list)) or len(window_rect) != 4 or any(type(v) is not int for v in window_rect)
                or window_rect[2] <= window_rect[0] or window_rect[3] <= window_rect[1]):
            raise ValueError("function_memory_hook_window_rect_invalid")
        self._machine = MixedGestures(identity, window_rect, on_event, on_interrupt, clock=clock)
        self._clock = clock
        self._double_click_overrides = None, None
        self._initialize_thread(_driver_factory or (lambda handler: _MixedDriver(handler, self._machine, identity, clock)))

    def _on_native(self, message, x=0, y=0, injected=False, modifiers=False, **kwargs):
        if message == "tick" and self._machine.state == "recording":
            now = self._clock()
            driver = self._driver
            if isinstance(driver, _MixedDriver):
                if not driver._alive():
                    self._machine.interrupt("target_process_exited")
                    return False
                self._machine.focus(driver._associated(driver._user.GetForegroundWindow(), driver.identity), now)
            self._machine.tick(now)
        elif message.startswith("native_error:"):
            self._machine.interrupt("mixed_observation_unavailable")
        return False


class _MixedDriver(_Win32HookDriver):
    """A target-bound observer; the callbacks never suppress or replay input."""

    def __init__(self, handler, machine, identity, clock):
        super().__init__(handler)
        self.machine, self.identity, self.clock = machine, identity, clock
        self._key_hook = self._key_callback = self._target_process = None
        self._kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        self._kernel.OpenProcess.restype = wintypes.HANDLE
        self._kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        self._kernel.WaitForSingleObject.restype = wintypes.DWORD
        self._kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        self._kernel.GetTickCount64.restype = ctypes.c_ulonglong
        self._clock_origin = clock()
        self._tick_origin = self._kernel.GetTickCount64()

    def install(self):
        import psutil
        from app.core.window_manager import WindowManager
        self._capture_rect = WindowManager._capture_surface_rect
        self._target_process = self._kernel.OpenProcess(0x00100000, False, self.identity["process_id"])
        if not self._target_process:
            raise ctypes.WinError(ctypes.get_last_error())
        if (psutil.Process(self.identity["process_id"]).create_time() != self.identity["process_create_time"]
                or not self._alive()):
            raise RuntimeError("function_memory_hook_target_replaced")
        self.machine.drag_width = max(1, self._user.GetSystemMetrics(68))  # SM_CXDRAG
        self.machine.drag_height = max(1, self._user.GetSystemMetrics(69))
        super().install()

        prototype = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)

        def key_callback(code, message, pointer):
            if code >= 0 and message in (0x0100, 0x0101, 0x0104, 0x0105) and self.machine.state == "recording":
                try:
                    self._key_message(pointer, pressed=message in (0x0100, 0x0104))
                except BaseException:
                    self._handler("native_error:keyboard")
            return self._user.CallNextHookEx(None, code, message, pointer)

        self._key_callback = prototype(key_callback)
        self._key_hook = self._user.SetWindowsHookExW(13, ctypes.cast(self._key_callback, ctypes.c_void_p),
                                                      self._kernel.GetModuleHandleW(None), 0)
        if not self._key_hook:
            raise ctypes.WinError(ctypes.get_last_error())

    def _key_message(self, pointer, *, pressed=True):
        handle = self._user.GetForegroundWindow()
        # Verify scope before dereferencing any keyboard payload.
        if not self._alive():
            return
        if not self._associated(handle, self.identity):
            # A very short excursion can end before the next foreground poll.
            # Only a scope boundary is needed; do not inspect the outside key.
            self.machine.focus(False, self.clock())
            return
        event = ctypes.cast(pointer, ctypes.POINTER(_KeyboardEvent)).contents
        if event.flags & 0x10:
            return
        vk = int(event.vkCode)
        if not pressed and vk not in _MODIFIER_KEYS:
            return
        modifiers = self._modifiers()
        context = self._context(handle)
        if context is None or self._user.GetForegroundWindow() != handle:
            return
        now = self._time(event.time)
        self.machine.focus(True, now)
        if vk in _MODIFIER_KEYS:
            self.machine.modifier(context, _MODIFIER_KEYS[vk], pressed, modifiers, now)
        else:
            activity = key_activity(vk, modifiers)
            if activity is not None:
                self.machine.key(context, *activity, now)

    def _alive(self):
        return self._target_process and self._kernel.WaitForSingleObject(self._target_process, 0) == 258

    def _time(self, native_stamp):
        # Native mouse/key messages timestamp occurrence (not callback delivery).
        # Extend the 32-bit value around the current 64-bit uptime across wraps.
        uptime = self._kernel.GetTickCount64()
        occurred = uptime + ctypes.c_int32(int(native_stamp) - uptime).value
        return self._clock_origin + (occurred - self._tick_origin) / 1000

    def _modifiers(self):
        return tuple(name for name, keys in (("Ctrl", (0x11,)), ("Alt", (0x12,)), ("Shift", (0x10,)),
                                              ("Win", (0x5b, 0x5c)))
                     if any(self._user.GetAsyncKeyState(vk) & 0x8000 for vk in keys))

    def _context(self, handle):
        if not handle or not self._alive() or not self._associated(handle, self.identity):
            return None
        root = self._user.GetAncestor(handle, 2)
        try:
            rect = self._capture_rect(root)
        except Exception:  # Transient menus can disappear between the hit test and capture geometry.
            return None
        handle_key = "handle" if "handle" in self.identity else "target_window_handle"
        return {"receiver": int(handle), "window_identity": {**self.identity, handle_key: int(root)},
                "window_rect": list(rect)}

    def _mouse_message(self, message, event, x, y):
        if self.machine.state != "recording":
            return False
        kind = _MOUSE.get(message, "other")
        if kind == "move" and self.machine.pointer is None:
            return False
        now = self._time(event.time)
        stamp = int(event.time)
        if kind == "move":
            self.machine.mouse(kind, None, x, y, now=now, stamp=stamp)
        else:
            point_handle = self._user.WindowFromPoint(wintypes.POINT(x, y))
            context = self._context(point_handle)
            if context is not None and (not self._associated(self._user.GetForegroundWindow(), self.identity)
                                        and not kind.endswith("_down")):
                context = None
            delta = ctypes.c_short((event.mouseData >> 16) & 0xffff).value
            self.machine.mouse(kind, context, x, y, now=now, stamp=stamp, modifiers=self._modifiers() if context else (),
                               delta=delta if kind in ("wheel", "horizontal_wheel") else 0)
        return False

    def uninstall(self):
        try:
            super().uninstall()
        finally:
            if self._key_hook:
                if not self._user.UnhookWindowsHookEx(self._key_hook):
                    raise ctypes.WinError(ctypes.get_last_error())
                self._key_hook = self._key_callback = None
            if self._target_process:
                self._kernel.CloseHandle(self._target_process)
                self._target_process = None
