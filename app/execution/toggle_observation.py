"""Optional, bounded UIA timing hint for a single local toggle. No input or authorization."""
from dataclasses import dataclass
from threading import Lock, Thread
from time import perf_counter


_PROBE_SLOT = Lock()
_PROBE_SECONDS = .12


@dataclass(frozen=True)
class ToggleHit:
    role: str
    runtime_id: tuple
    bounds: tuple  # Window-relative ltrb
    checked: bool
    native_handle: int = 0


def _cache_request(api, fields):
    request = api.iuia.CreateCacheRequest()
    request.TreeScope = api.tree_scope["element"]
    request.AutomationElementMode = 1
    for field in fields:
        request.AddProperty(getattr(api.UIA_dll, "UIA_" + field + "PropertyId"))
    return request


_IDENTITY = ("RuntimeId", "ProcessId", "NativeWindowHandle")
_CONTROL = _IDENTITY + ("ControlType", "IsPassword", "IsEnabled", "IsOffscreen",
    "BoundingRectangle", "AriaRole", "AriaProperties", "ToggleToggleState", "SelectionItemIsSelected")


def _cached_id(element, dll):
    rid = element.GetCachedPropertyValueEx(dll.UIA_RuntimeIdPropertyId, True)
    if (type(rid) in (list, tuple) and 1 <= len(rid) <= 64
            and all(type(item) is int for item in rid)):
        return tuple(rid)


def _cached_owner(api, node, handle, pid):
    """Trace only the direct ControlView lineage, as for _top_window_handle."""
    import win32gui
    seen = set()
    request = walker = None
    for _ in range(32):
        if not node or node.CachedProcessId != pid:
            return False
        hwnd = node.CachedNativeWindowHandle
        if hwnd:
            return win32gui.GetAncestor(hwnd, 2) == handle
        rid = _cached_id(node, api.UIA_dll)
        if not rid or rid in seen:
            return False
        seen.add(rid)
        if request is None:
            request = _cache_request(api, _IDENTITY)
            walker = api.iuia.ControlViewWalker
        node = walker.GetParentElementBuildCache(node, request)
    return False


def _uia():
    # The bounded worker can finish after the owner has timed out. Never
    # share pywinauto's process-global IUIA or a live pattern with that owner.
    from types import SimpleNamespace
    import comtypes.client
    dll = comtypes.client.GetModule("UIAutomationCore.dll")
    client = comtypes.CoCreateInstance(dll.CUIAutomation._reg_clsid_,
        interface=dll.IUIAutomation, clsctx=comtypes.CLSCTX_INPROC_SERVER)
    return SimpleNamespace(iuia=client, UIA_dll=dll, tree_scope={"element": dll.TreeScope_Element},
        known_control_type_ids={dll.UIA_CheckBoxControlTypeId: "CheckBox",
                                dll.UIA_RadioButtonControlTypeId: "RadioButton"})


def _read_hit(handle, pid, rect, point, trace=None):
    from ctypes.wintypes import tagPOINT
    import win32gui
    from app.core.window_manager import WindowManager

    trace = {} if trace is None else trace
    trace.update(source="uia_point", reason="window_mismatch")
    left, top, right, bottom = rect
    if (win32gui.GetForegroundWindow() != handle or win32gui.GetClassName(handle) == "#32770"
            or WindowManager._capture_surface_rect(handle) != rect):
        return None
    # One native provider round trip for the hit and its properties. No global
    # cache, label searches, descendants, ancestor substitution or action patterns.
    trace["reason"] = "point_unavailable"
    api = _uia()
    dll = api.UIA_dll
    screen = left + point[0], top + point[1]
    node = api.iuia.ElementFromPointBuildCache(tagPOINT(*screen), _cache_request(api, _CONTROL))
    if not node:
        return None
    trace["reason"] = "unsupported_role"
    role = api.known_control_type_ids.get(node.CachedControlType)
    if role not in ("CheckBox", "RadioButton"):
        return None
    trace["reason"] = "identity_mismatch"
    rid = _cached_id(node, dll)
    if not rid or node.CachedProcessId != pid or not _cached_owner(api, node, handle, pid):
        return None
    trace["reason"] = "not_available"
    if any(type(value) not in (int, bool) or value != wanted for value, wanted in (
            (node.CachedIsPassword, 0), (node.CachedIsOffscreen, 0), (node.CachedIsEnabled, 1))):
        return None
    hwnd = node.CachedNativeWindowHandle or 0
    if hwnd and win32gui.GetClassName(hwnd).casefold() == "button":
        import win32con
        trace.update(source="uia_win32_button", reason="style_conflict")
        style = win32gui.GetWindowLong(hwnd, win32con.GWL_STYLE)
        styles = ((win32con.BS_CHECKBOX, win32con.BS_AUTOCHECKBOX) if role == "CheckBox"
                  else (win32con.BS_RADIOBUTTON, win32con.BS_AUTORADIOBUTTON))
        if ((style & 0xF) not in styles or not style & win32con.WS_CHILD or style & win32con.BS_PUSHLIKE
                or win32gui.WindowFromPoint(screen) != hwnd):
            return None
    trace["reason"] = "state_unavailable"
    property_id = (dll.UIA_ToggleToggleStatePropertyId if role == "CheckBox"
                   else dll.UIA_SelectionItemIsSelectedPropertyId)
    state = node.GetCachedPropertyValueEx(property_id, True)
    if type(state) not in (int, bool) or state not in (0, 1):
        return None
    checked = bool(state)
    trace["reason"] = "aria_conflict"
    expected = "checkbox" if role == "CheckBox" else "radio"
    if node.CachedAriaRole not in (None, "", expected):
        return None
    properties = node.CachedAriaProperties
    if properties is None:
        properties = ""
    if not isinstance(properties, str) or len(properties) > 8192:
        return None
    for token in properties.casefold().split(";"):
        name, _, value = token.partition("=")
        if ((name.strip() in {"busy", "haspopup", "disabled", "invalid", "readonly"} and value.strip() != "false")
                or name.strip() in {"expanded", "controls"}
                or (name.strip() == "checked" and value.strip() != str(checked).lower())):
            return None
    trace["reason"] = "point_outside"
    box = node.CachedBoundingRectangle
    if not (left <= box.left <= screen[0] < box.right <= right
            and top <= box.top <= screen[1] < box.bottom <= bottom):
        return None
    trace["reason"] = "window_changed"
    if win32gui.GetForegroundWindow() != handle or WindowManager._capture_surface_rect(handle) != rect:
        return None
    trace["reason"] = "matched"
    bounds = box.left - left, box.top - top, box.right - left, box.bottom - top
    return ToggleHit(role, rid, bounds, checked, hwnd)


def _bounded_hit(handle, pid, rect, point, diagnostics=None):
    # A blocked provider must not stall input or queue more work. The worker owns
    # all its COM objects and receives only immutable coordinates and identities.
    started = perf_counter()
    trace = {}
    def finish(reason, hit=None):
        if diagnostics is not None:
            diagnostics.update(reason=reason, elapsed_ms=round((perf_counter() - started) * 1000, 3))
            if reason != "timeout" and "source" in trace:
                diagnostics["source"] = trace["source"]
        return hit

    if not _PROBE_SLOT.acquire(blocking=False):
        return finish("busy")
    result = []

    def read():
        try:
            import pythoncom
            pythoncom.CoInitializeEx(pythoncom.COINIT_MULTITHREADED)
            try:
                result.append(_read_hit(handle, pid, rect, point, trace))
            finally:
                pythoncom.CoUninitialize()
        except Exception:
            result.clear()  # Never forward provider text.
        finally:
            _PROBE_SLOT.release()

    worker = Thread(target=read, name="toggle-observation", daemon=True)
    try:
        worker.start()
    except RuntimeError:
        _PROBE_SLOT.release()
        return finish("unavailable")
    worker.join(max(0., _PROBE_SECONDS - (perf_counter() - started)))
    if worker.is_alive() or perf_counter() - started > _PROBE_SECONDS:
        return finish("timeout")
    return finish(trace.get("reason", "unknown"), result[0]) if result else finish("unavailable")


class ToggleProbe:
    def __init__(self, manager, handle, pid, rect):
        self.manager = manager
        self.window = handle, pid, tuple(rect)
        self.point = self.before = None
        self.diagnostics = {}

    def _hit(self):
        from app.core.window_manager import WindowManager
        if type(self.manager) is WindowManager:
            details = self.diagnostics["before" if self.before is None else "after"] = {}
            return _bounded_hit(*self.window, self.point, details)

    def sample_before(self, point):
        if isinstance(point, dict) and all(type(point.get(key)) is int for key in ("x", "y")):
            self.point = point["x"], point["y"]
            self.before = self._hit()

    def matches_dispatch(self, result):
        if self.before is None or (self.before.role == "RadioButton" and self.before.checked):
            return False
        handle, _, (left, top, _, _) = self.window
        x, y = self.point
        path, click = result.get("execution_path") or {}, result.get("click_result") or {}
        return (path.get("action_executed") is True and path.get("execution_attempt_count") == 1
            and click.get("clicked") is True and click.get("click_count") == 1 and click.get("button") == "left"
            and click.get("window_handle") == handle and click.get("foreground_after") == handle
            and click.get("screen_point") == click.get("cursor_after") == {"x": left + x, "y": top + y}
            and click.get("window_point") == {"x": x, "y": y}
            and (click.get("point_visibility") or {}).get("allowed") is True
            and not result.get("popup_decision_judgment"))

    def confirms_toggle(self):
        old = self.before
        return self._hit() == ToggleHit(old.role, old.runtime_id, old.bounds, not old.checked, old.native_handle)
