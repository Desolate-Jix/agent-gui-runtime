"""Read-only execution HUD; importing or rendering this module opens no windows.

Only the dedicated worker owns Win32 resources.  The capture exclusion is read
back before the first show, and ``suspend`` is a synchronous hide + DWM barrier.
The barrier is deliberately fail-closed: callers must not capture on failure.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
from functools import lru_cache
import math
import os
from pathlib import Path
import queue
import threading
import time
from typing import Callable, Mapping
import uuid

from PIL import Image, ImageDraw, ImageFont

from app.execution.operator_guidance import HINTS


_STAGES = {
    "starting": ("Starting", "正在启动"),
    "ready": ("Ready", "已就绪"),
    "working": ("Working", "正在执行"),
    "capturing": ("Capturing screen", "正在截图"),
    "locating": ("Locating target", "正在定位目标"),
    "checking_target": ("Checking target", "正在核对目标"),
    "verifying_result": ("Verifying result", "正在验证结果"),
    "reviewing": ("Reviewing action", "正在复核操作"),
    "acting": ("Performing action", "正在操作"),
    "waiting_ui": ("Waiting for interface", "等待界面响应"),
    "waiting_agent": ("Waiting for agent", "等待识图代理"),
    "waiting_main": ("Waiting for main agent", "等待主代理"),
    "completed": ("Completed", "已完成"),
    "cancelled": ("Cancelled", "已取消"),
    "needs_attention": ("Needs attention", "需要处理"),
    "stopping": ("Stopping", "正在停止"),
}
_SOURCES = {
    "local": ("Local runtime", "本地运行时"),
    "external_api": ("External API", "外部 API"),
    "agent_current": ("Current agent", "当前代理"),
    "agent_delegate": ("Delegated vision", "委派识图"),
}
_GREEN = (83, 215, 146, 255)
_BLUE = (103, 173, 255, 255)
_AMBER = (244, 191, 87, 255)
_WAITING = {"waiting_ui", "waiting_agent", "waiting_main", "needs_attention", "stopping", "cancelled"}
_EXCLUDED_WINDOWS = {}
_REGISTRY_LOCK = threading.Lock()


def is_own_capture_excluded_window(hwnd, class_name):
    """Only this process's live HUD can exempt its otherwise occluding rectangle."""
    with _REGISTRY_LOCK:
        backend = _EXCLUDED_WINDOWS.get(hwnd)
        if backend is None or backend._class != class_name or backend.hwnd != hwnd:
            return False
        affinity = backend.wt.DWORD()
        return bool(backend.user.GetWindowDisplayAffinity(hwnd, backend.ctypes.byref(affinity))
                    and affinity.value == 0x11)


class OverlayVisibilityError(RuntimeError):
    """The HUD could not prove it was absent; dependent work must not proceed."""


def _seconds(value: object) -> float:
    if isinstance(value, bool):
        return 0.0
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return 0.0
    return max(0.0, min(number, 999_999.0)) if math.isfinite(number) else 0.0


def _controlled(snapshot: Mapping) -> dict:
    """Project only allowlisted enums/numbers, never arbitrary user text."""
    stage = snapshot.get("stage")
    source = snapshot.get("source")
    step, total = snapshot.get("step_index"), snapshot.get("total_steps")
    valid_steps = (
        type(step) is int and type(total) is int and 1 <= step <= total <= 999_999
    )
    return {
        "stage": stage if isinstance(stage, str) and stage in _STAGES else "needs_attention",
        "source": source if isinstance(source, str) and source in _SOURCES else "local",
        "elapsed_seconds": _seconds(snapshot.get("elapsed_seconds")),
        "quiet_seconds": _seconds(snapshot.get("quiet_seconds")),
        "step_index": step if valid_steps else None,
        "total_steps": total if valid_steps else None,
        "hint_code": snapshot.get("hint_code") if isinstance(snapshot.get("hint_code"), str)
            and snapshot["hint_code"] in HINTS else None,
    }


@lru_cache(maxsize=32)
def _font(size: int, chinese: bool, bold: bool = False):
    fonts = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    names = ("msyhbd.ttc" if bold else "msyh.ttc",) if chinese else (
        "seguisb.ttf" if bold else "segoeui.ttf", "msyh.ttc"
    )
    for name in names:
        try:
            return ImageFont.truetype(str(fonts / name), size)
        except OSError:
            pass
    try:
        return ImageFont.truetype("DejaVuSans.ttf", size)
    except OSError:
        return ImageFont.load_default(size=size)


def render_status_card(snapshot: Mapping, language: str = "en", scale: float = 1.0) -> Image.Image:
    """Render only controlled execution state. No progress or timers are invented.

    ``quiet_seconds`` comes from the status publisher, not the paint timer.
    Returned pixels use straight RGBA; native presentation keys transparent black.
    """
    if isinstance(scale, bool) or not isinstance(scale, (int, float)) or not math.isfinite(scale) or not 0.5 <= scale <= 4:
        raise ValueError("status_overlay_scale_invalid")
    value = _controlled(snapshot)
    zh = language.lower().replace("_", "-") == "zh-cn"
    language_index = int(zh)
    stale = value["quiet_seconds"] >= 30
    hint = HINTS[value["hint_code"]][language_index] if value["hint_code"] else None
    extra = 44 if hint else 0
    width, height = round(344 * scale), round(((108 if stale else 84) + extra) * scale)
    image = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    px = lambda n: round(n * scale)
    draw.rounded_rectangle((0, 0, width - 1, height - 1), radius=px(15), fill=(31, 35, 41, 250), outline=(76, 83, 94, 255), width=max(1, px(1)))
    stage = value["stage"]
    color = _AMBER if stage in _WAITING else _GREEN if stage in {"ready", "completed"} else _BLUE
    draw.ellipse((px(17), px(23), px(25), px(31)), fill=color)
    title_font, secondary_font = _font(px(16), zh, True), _font(px(12), zh)
    timer_font = _font(px(13), zh)
    seconds = f"{int(value['elapsed_seconds']):,} {'秒' if zh else 's'}"
    timer_width = draw.textlength(seconds, font=timer_font)
    timer_x = width - px(18) - timer_width
    draw.text((px(35), px(15)), _STAGES[stage][language_index], font=title_font, fill=(242, 245, 249, 255))
    draw.text((timer_x, px(18)), seconds, font=timer_font, fill=(202, 210, 222, 255))
    draw.text((px(18), px(51)), _SOURCES[value["source"]][language_index], font=secondary_font, fill=(169, 182, 199, 255))
    if value["step_index"] is not None:
        steps = f"{'步骤' if zh else 'Step'} {value['step_index']}/{value['total_steps']}"
        draw.text((width - px(18) - draw.textlength(steps, font=secondary_font), px(51)), steps, font=secondary_font, fill=(202, 210, 222, 255))
    if stale:
        draw.text((px(18), px(80 + extra)), "暂无新阶段更新" if zh else "No new stage update", font=secondary_font, fill=_AMBER)
    if hint:
        draw.text((px(18), px(78)), hint[0], font=secondary_font, fill=_AMBER)
        draw.text((px(18), px(98)), hint[1], font=secondary_font, fill=(202, 210, 222, 255))
    return image


def place_card(work_area: tuple[int, int, int, int], size: tuple[int, int], margin: int = 12) -> tuple[int, int]:
    """Top-right work-area coordinates, including monitors left of the origin."""
    left, top, right, bottom = work_area
    width, height = size
    if right <= left or bottom <= top or width < 1 or height < 1 or margin < 0:
        raise ValueError("status_overlay_geometry_invalid")
    return max(left, right - width - margin), min(top + margin, max(top, bottom - height))


@dataclass
class _HideRequest:
    done: threading.Event = field(default_factory=threading.Event)
    error: BaseException | None = None


class NativeStatusOverlay:
    """Optional, session-scoped, non-interactive Windows status card.

    ``suspend`` supports nesting and concurrent callers. An entry only returns
    after hide visibility checks and DwmFlush; no show occurs until every entry
    has left. Import, construction and offscreen rendering make no Win32 calls.
    """

    _WAIT_SECONDS = 3.0

    def __init__(self, snapshot: Callable[[], Mapping], language: str = "en", *, render=render_status_card,
                 exclude_from_hit_tests=False):
        self._snapshot = snapshot
        self._language = language
        self._render = render
        self._exclude_from_hit_tests = exclude_from_hit_tests
        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._activate = threading.Event()
        self._commands: queue.Queue[_HideRequest] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._backend = None
        self._depth = 0
        self._suspend_request: _HideRequest | None = None
        self._closed = False
        self._started = False
        self._finished = False
        self._cleanup_error: BaseException | None = None
        self.last_error: str | None = None

    def start(self) -> bool:
        """Start once. Unsupported/failed initialization returns False, hidden."""
        try:
            if not self._lock.acquire(timeout=self._WAIT_SECONDS):
                raise TimeoutError("status_overlay_start_lock_timeout")
            try:
                if self._closed:
                    return False
                if self._thread is None:
                    self._thread = threading.Thread(target=self._run, name="runtime-status-overlay", daemon=True)
                    self._thread.start()
            finally:
                self._lock.release()
            if not self._ready.wait(self._WAIT_SECONDS):
                raise TimeoutError("status_overlay_start_timeout")
            if self._started and not self._stop.is_set():
                self._activate.set()
                self._wake.set()
                return True
            return False
        except Exception as exc:
            self.last_error = type(exc).__name__
            self._stop.set()
            self._wake.set()
            self._closed = True
            self._ready.set()
            return False

    def _run(self):
        try:
            self._backend = _create_backend()
            self._backend.create()
            if self._exclude_from_hit_tests:
                self._backend.disable_input()
            self._draw(show=False)
            if self._stop.is_set():
                return
            self._backend.verify_capture_exclusion()
            self._started = True
            self._ready.set()
            # Initialization never shows. Only a successful start() grants this
            # permit, so a timed-out, late create cannot flash a stray HUD.
            while not self._activate.is_set() and not self._stop.is_set():
                self._wake.wait(0.025)
                self._wake.clear()
            next_draw = 0.0
            while not self._stop.is_set():
                self._backend.pump()
                self._drain_hides()
                now = time.monotonic()
                if now >= next_draw and not self._stop.is_set():
                    self._draw()
                    next_draw = now + 0.5
                self._wake.wait(0.025)
                self._wake.clear()
        except Exception as exc:
            self.last_error = type(exc).__name__
            self._stop.set()
        finally:
            try:
                if self._backend is not None:
                    self._backend.close()
            except Exception as exc:
                self._cleanup_error = exc
                self.last_error = type(exc).__name__
            with self._lock:
                self._backend = None
                self._finished = True
                self._stop.set()
                self._ready.set()
                if self._suspend_request is not None and self._cleanup_error:
                    self._suspend_request.error = self._suspend_request.error or self._cleanup_error
                    self._suspend_request.done.set()
                # Enqueue and exit share the lock, so a request cannot arrive
                # after the worker's final drain and wait forever.
                while True:
                    try:
                        request = self._commands.get_nowait()
                    except queue.Empty:
                        break
                    request.error = request.error or self._cleanup_error
                    request.done.set()

    def _draw(self, show=True):
        # A publisher failure disables this optional UI, and a slow publisher
        # must not prevent a caller from requesting stop or timing out a hide.
        if self._stop.is_set():
            return
        image = self._render(self._snapshot(), self._language, self._backend.scale)
        # Lock also covers the actual show: an entering suspender cannot race it.
        with self._lock:
            if (show and self._depth) or self._stop.is_set():
                return
            self._backend.update(image)
            if show and self._activate.is_set() and not self._stop.is_set():
                self._backend.show()

    def _hide(self):
        backend = self._backend
        if backend is None:
            if self._cleanup_error:
                raise OverlayVisibilityError("status_overlay_cleanup_unconfirmed") from self._cleanup_error
            return
        backend.hide()
        if backend.is_visible():
            raise OverlayVisibilityError("status_overlay_hide_unconfirmed")
        backend.flush()
        if backend.is_visible():
            raise OverlayVisibilityError("status_overlay_hide_unconfirmed")

    def _drain_hides(self):
        while True:
            try:
                request = self._commands.get_nowait()
            except queue.Empty:
                return
            try:
                self._hide()
            except Exception as exc:
                request.error = request.error or exc
                # Keep this command pending until the finally block destroys the
                # window. Its explicit error must survive successful cleanup.
                self._commands.put(request)
                self._stop.set()
                raise
            request.done.set()

    @contextmanager
    def suspend(self):
        if not self._lock.acquire(timeout=self._WAIT_SECONDS):
            self._stop.set()
            self._wake.set()
            raise OverlayVisibilityError("status_overlay_suspend_lock_timeout")
        try:
            worker = self._thread
            if self._depth == 0:
                self._suspend_request = _HideRequest()
                if worker is not None and worker.is_alive() and not self._finished:
                    self._commands.put(self._suspend_request)
                    self._wake.set()
                else:
                    self._suspend_request.error = self._cleanup_error
                    self._suspend_request.done.set()
            request = self._suspend_request
            self._depth += 1
            # Every overlapping entry shares one generation's hide barrier,
            # including entries made before its first hide has completed.
            if self._cleanup_error:
                request.error = request.error or self._cleanup_error
                request.done.set()
        finally:
            self._lock.release()
        try:
            if worker is threading.current_thread():
                self._drain_hides()
            if not request.done.wait(self._WAIT_SECONDS):
                self._stop.set()
                self._wake.set()
                request.error = request.error or OverlayVisibilityError("status_overlay_suspend_timeout")
                request.done.set()
                raise OverlayVisibilityError("status_overlay_suspend_timeout")
            if request.error:
                raise OverlayVisibilityError("status_overlay_suspend_unconfirmed") from request.error
            yield
        finally:
            with self._lock:
                self._depth -= 1
                if self._depth == 0:
                    self._suspend_request = None
                    self._wake.set()

    def close(self):
        # Do not take the rendering lock here: an unresponsive native call or
        # snapshot must not turn optional HUD teardown into an unbounded wait.
        self._closed = True
        self._stop.set()
        self._wake.set()
        worker = self._thread
        if worker and worker is not threading.current_thread():
            worker.join(self._WAIT_SECONDS)
            if worker.is_alive():
                raise OverlayVisibilityError("status_overlay_shutdown_timeout")
        if self._cleanup_error:
            raise OverlayVisibilityError("status_overlay_cleanup_unconfirmed") from self._cleanup_error


def _create_backend():
    # Win32 imports and all native initialization are deferred until start().
    return _Win32Backend()


class _Win32Backend:
    def __init__(self):
        if os.name != "nt":
            raise OSError("status_overlay_windows_required")
        import ctypes
        from ctypes import wintypes
        import win32api
        import win32con
        import win32gui

        self.ctypes, self.wt = ctypes, wintypes
        self.api, self.con, self.gui = win32api, win32con, win32gui
        self.user = ctypes.WinDLL("user32", use_last_error=True)
        self.gdi = ctypes.WinDLL("gdi32", use_last_error=True)
        self.dwm = ctypes.WinDLL("dwmapi", use_last_error=True)
        self.user.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
        self.user.SetWindowDisplayAffinity.restype = wintypes.BOOL
        self.user.GetWindowDisplayAffinity.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        self.user.GetWindowDisplayAffinity.restype = wintypes.BOOL
        self.user.GetDpiForWindow.argtypes = [wintypes.HWND]
        self.user.GetDpiForWindow.restype = wintypes.UINT
        self.user.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        self.user.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
        self.dwm.DwmIsCompositionEnabled.argtypes = [ctypes.POINTER(wintypes.BOOL)]
        self.dwm.DwmIsCompositionEnabled.restype = ctypes.c_long
        self.dwm.DwmFlush.argtypes = []
        self.dwm.DwmFlush.restype = ctypes.c_long
        self.hwnd = None
        self.atom = None
        self.scale = 1.0
        self._surface_initialized = False
        self._capture_exclusion_verified = False
        self._dib = None
        self._paint_error = None
        self._dpi_previous = None
        self._class = "AgentGuiStatus_" + uuid.uuid4().hex
        self._instance = self.api.GetModuleHandle(None)

    def _window_proc(self, hwnd, message, wparam, lparam):
        if message == self.con.WM_NCHITTEST:
            return self.con.HTTRANSPARENT
        if message == self.con.WM_MOUSEACTIVATE:
            return self.con.MA_NOACTIVATE
        if message == self.con.WM_ERASEBKGND:
            return 1
        if message == self.con.WM_PAINT:
            dc, paint = self.gui.BeginPaint(hwnd)
            try:
                self._paint(dc)
            except Exception as exc:
                self._paint_error = exc
            finally:
                self.gui.EndPaint(hwnd, paint)
            return 0
        return self.gui.DefWindowProc(hwnd, message, wparam, lparam)

    def create(self):
        composed = self.wt.BOOL()
        if self.dwm.DwmIsCompositionEnabled(self.ctypes.byref(composed)) != 0 or not composed.value:
            raise OSError("status_overlay_dwm_required")
        self._dpi_previous = self.user.SetThreadDpiAwarenessContext(self.ctypes.c_void_p(-4))
        if not self._dpi_previous:
            raise OSError("status_overlay_dpi_context_unconfirmed")
        cls = self.gui.WNDCLASS()
        cls.hInstance = self._instance
        cls.lpszClassName = self._class
        cls.lpfnWndProc = self._window_proc
        self.atom = self.gui.RegisterClass(cls)
        monitor = self.api.MonitorFromWindow(self.gui.GetForegroundWindow(), self.con.MONITOR_DEFAULTTOPRIMARY)
        self.work_area = self.api.GetMonitorInfo(monitor)["Work"]
        x, y = place_card(self.work_area, (344, 84))
        extended = self.con.WS_EX_NOACTIVATE | self.con.WS_EX_TOOLWINDOW | self.con.WS_EX_TRANSPARENT | self.con.WS_EX_LAYERED
        self.hwnd = self.gui.CreateWindowEx(extended, self._class, "Execution status", self.con.WS_POPUP, x, y, 344, 84, 0, 0, self._instance, None)
        # No WS_VISIBLE, no foreground activation, no child/input controls.
        # Win10 can reject WDA for an unredirected/per-pixel layered window
        # (ERROR_NOT_ENOUGH_MEMORY). This creates the ordinary GDI redirected
        # surface while retaining layered click-through and rounded corners.
        # Never mix this path with UpdateLayeredWindow, which is incompatible.
        self.gui.SetLayeredWindowAttributes(self.hwnd, 0, 255, self.con.LWA_ALPHA | self.con.LWA_COLORKEY)
        dpi = self.user.GetDpiForWindow(self.hwnd)
        if not dpi:
            raise OSError("status_overlay_dpi_unconfirmed")
        self.scale = min(4.0, max(0.5, dpi / 96.0))

    def disable_input(self):
        # WindowFromPoint explicitly skips disabled HWNDs, including in another
        # GUI thread. WM_NCHITTEST transparency alone isn't that guarantee.
        self.gui.EnableWindow(self.hwnd, False)
        if self.gui.IsWindowEnabled(self.hwnd):
            raise OSError("status_overlay_input_exclusion_unconfirmed")

    def verify_capture_exclusion(self):
        # Populate the redirected surface while hidden, then verify protection
        # before granting even the first show.
        self._capture_exclusion_verified = False
        if not self._surface_initialized:
            raise OSError("status_overlay_surface_uninitialized")
        self.flush()
        affinity = self.wt.DWORD()
        if not self.user.SetWindowDisplayAffinity(self.hwnd, 0x11):
            raise OSError("status_overlay_capture_affinity_unavailable")
        if not self.user.GetWindowDisplayAffinity(self.hwnd, self.ctypes.byref(affinity)) or affinity.value != 0x11:
            raise OSError("status_overlay_capture_affinity_unconfirmed")
        self._capture_exclusion_verified = True
        with _REGISTRY_LOCK:
            _EXCLUDED_WINDOWS[self.hwnd] = self

    def update(self, image: Image.Image):
        ctypes, wt, gui = self.ctypes, self.wt, self.gui

        class BitmapHeader(ctypes.Structure):
            _fields_ = [("size", wt.DWORD), ("width", wt.LONG), ("height", wt.LONG), ("planes", wt.WORD), ("bits", wt.WORD), ("compression", wt.DWORD), ("image_size", wt.DWORD), ("xppm", wt.LONG), ("yppm", wt.LONG), ("colors", wt.DWORD), ("important", wt.DWORD)]

        header = BitmapHeader(ctypes.sizeof(BitmapHeader), image.width, -image.height, 1, 32, 0, 0, 0, 0, 0, 0)
        self.gdi.CreateDIBSection.argtypes = [wt.HDC, ctypes.c_void_p, wt.UINT, ctypes.POINTER(ctypes.c_void_p), wt.HANDLE, wt.DWORD]
        self.gdi.CreateDIBSection.restype = wt.HBITMAP
        window_dc = memory = bitmap = old = None
        try:
            window_dc = gui.GetDC(self.hwnd)
            if not window_dc:
                raise OSError("status_overlay_window_dc_failed")
            memory = gui.CreateCompatibleDC(window_dc)
            if not memory:
                raise OSError("status_overlay_memory_dc_failed")
            bits = ctypes.c_void_p()
            bitmap = self.gdi.CreateDIBSection(window_dc, ctypes.byref(header), 0, ctypes.byref(bits), None, 0)
            if not bitmap or not bits.value:
                raise OSError("status_overlay_bitmap_failed")
            old = gui.SelectObject(memory, bitmap)
            if not old or old == -1:
                old = None
                raise OSError("status_overlay_select_bitmap_failed")
            # Black transparent pixels are removed by LWA_COLORKEY. The card's
            # opaque text/background remain ordinary BGRX GDI pixels.
            pixels = image.convert("RGB").tobytes("raw", "BGRX")
            ctypes.memmove(bits, pixels, len(pixels))
            position = place_card(self.work_area, image.size, round(12 * self.scale))
            gui.SetWindowPos(self.hwnd, 0, *position, *image.size, self.con.SWP_NOACTIVATE | self.con.SWP_NOZORDER)
            new_dib = (memory, bitmap, old, image.width, image.height)
            self._paint(window_dc, new_dib)
            previous = self._dib
            self._dib = new_dib
            memory = bitmap = old = None
            self._surface_initialized = True
            self._release_dib(previous)
        finally:
            try:
                self._release_dib((memory, bitmap, old, 0, 0))
            finally:
                if window_dc:
                    gui.ReleaseDC(self.hwnd, window_dc)

    def _paint(self, dc, dib=None):
        dib = self._dib if dib is None else dib
        if dib is not None:
            memory, _, _, width, height = dib
            self.gui.BitBlt(dc, 0, 0, width, height, memory, 0, 0, self.con.SRCCOPY)

    def _release_dib(self, dib):
        if dib is None:
            return
        memory, bitmap, old, _, _ = dib
        try:
            if old is not None and memory:
                self.gui.SelectObject(memory, old)
        finally:
            try:
                if memory:
                    self.gui.DeleteDC(memory)
            finally:
                if bitmap:
                    self.gui.DeleteObject(bitmap)

    def show(self):
        if not self._capture_exclusion_verified:
            raise OverlayVisibilityError("status_overlay_capture_affinity_unconfirmed")
        self.gui.SetWindowPos(self.hwnd, self.con.HWND_TOPMOST, 0, 0, 0, 0, self.con.SWP_NOMOVE | self.con.SWP_NOSIZE | self.con.SWP_NOACTIVATE | self.con.SWP_SHOWWINDOW)

    def hide(self):
        self.gui.ShowWindow(self.hwnd, self.con.SW_HIDE)

    def is_visible(self):
        return bool(self.hwnd and self.gui.IsWindowVisible(self.hwnd))

    def flush(self):
        if self.dwm.DwmFlush() != 0:
            raise OverlayVisibilityError("status_overlay_dwm_flush_failed")

    def pump(self):
        self.gui.PumpWaitingMessages()
        if self._paint_error is not None:
            raise OSError("status_overlay_paint_failed") from self._paint_error

    def close(self):
        self._capture_exclusion_verified = False
        with _REGISTRY_LOCK:
            if _EXCLUDED_WINDOWS.get(self.hwnd) is self:
                del _EXCLUDED_WINDOWS[self.hwnd]
        try:
            if self.hwnd and self.gui.IsWindow(self.hwnd):
                self.gui.DestroyWindow(self.hwnd)
                if self.gui.IsWindow(self.hwnd):
                    raise OverlayVisibilityError("status_overlay_destroy_unconfirmed")
                self.flush()
            self.hwnd = None
            self._surface_initialized = False
        finally:
            try:
                dib, self._dib = self._dib, None
                self._release_dib(dib)
            finally:
                try:
                    if self.atom:
                        self.gui.UnregisterClass(self._class, self._instance)
                        self.atom = None
                finally:
                    if self._dpi_previous:
                        self.user.SetThreadDpiAwarenessContext(self._dpi_previous)
                        self._dpi_previous = None
