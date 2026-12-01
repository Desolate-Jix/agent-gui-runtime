from __future__ import annotations

import ctypes
from ctypes import wintypes
import importlib
import threading
import time
from types import SimpleNamespace

from PIL import Image, ImageDraw
import pytest

from app import runtime_status_overlay as hud


def snapshot(**changes):
    return {"stage": "locating", "source": "agent_delegate", "elapsed_seconds": 8.3,
            "quiet_seconds": 2, "step_index": 3, "total_steps": 8, **changes}


def until(predicate, timeout=2):
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() >= deadline:
            pytest.fail("overlay worker did not reach expected state")
        threading.Event().wait(0.005)


def started(overlay, backend):
    assert overlay.start()
    until(lambda: backend.visible)


class FakeBackend:
    scale = 1.0

    def __init__(self, failure=None):
        self.failure = failure
        self.visible = self.allocated = False
        self.calls = []
        self.images = []
        self.verified = False

    def call(self, name):
        self.calls.append((name, threading.get_ident()))

    def create(self):
        self.allocated = True
        self.call("create")
        if self.failure == "create":
            raise OSError("create")

    def update(self, image):
        self.call("update")
        self.images.append(image)
        if self.failure == "update":
            raise OSError("update")

    def show(self):
        assert self.verified
        self.call("show")
        self.visible = True
        if self.failure == "show":
            raise OSError("show")

    def verify_capture_exclusion(self):
        assert self.images and not self.visible
        self.call("affinity")
        if self.failure == "affinity":
            raise OSError("affinity")
        self.verified = True

    def hide(self):
        self.call("hide")
        if self.failure != "hide":
            self.visible = False

    def is_visible(self):
        self.call("visible")
        return self.visible

    def flush(self):
        self.call("flush")
        if self.failure == "flush":
            raise OSError("flush")

    def pump(self):
        pass

    def close(self):
        self.call("close")
        self.allocated = self.visible = False

    def count(self, name):
        return sum(call == name for call, _ in self.calls)


@pytest.fixture
def overlay_factory(monkeypatch):
    instances = []

    def make(failure=None, provider=snapshot):
        backend = FakeBackend(failure)
        monkeypatch.setattr(hud, "_create_backend", lambda: backend)
        overlay = hud.NativeStatusOverlay(provider)
        instances.append(overlay)
        return overlay, backend

    yield make
    for overlay in instances:
        overlay.close()
        assert overlay._thread is None or not overlay._thread.is_alive()


def test_import_construction_and_render_never_load_native_apis(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("offline import/render must not load native APIs")

    monkeypatch.setattr(ctypes, "WinDLL", forbidden, raising=False)
    module = importlib.reload(hud)
    overlay = module.NativeStatusOverlay(snapshot)
    assert overlay._thread is None
    assert module.render_status_card(snapshot()).mode == "RGBA"
    overlay.close()


@pytest.mark.parametrize("failure", ["create", "update", "affinity"])
def test_start_failure_destroys_partial_resources_and_exits(overlay_factory, failure):
    overlay, backend = overlay_factory(failure)
    assert overlay.start() is False
    overlay.close()
    assert not backend.allocated and not backend.visible
    assert backend.count("close") == 1
    assert backend.count("show") == 0
    assert not overlay._thread.is_alive()


def test_failed_show_closes_resources_and_exits(overlay_factory):
    overlay, backend = overlay_factory("show")
    overlay.start()
    until(lambda: not overlay._thread.is_alive())
    assert not backend.allocated and not backend.visible
    assert backend.count("close") == 1


def test_nested_suspend_confirms_hide_flush_and_does_not_reshow(overlay_factory):
    overlay, backend = overlay_factory()
    started(overlay, backend)
    with overlay.suspend():
        assert not backend.visible
        assert [name for name, _ in backend.calls][-4:] == ["hide", "visible", "flush", "visible"]
        shown = backend.count("show")
        request = overlay._suspend_request
        with overlay.suspend():
            assert overlay._depth == 2 and not backend.visible
            assert overlay._suspend_request is request
            threading.Event().wait(0.55)  # Exercise a real repaint deadline.
        assert overlay._depth == 1
        assert backend.count("hide") == backend.count("flush") == 1
        assert backend.count("show") == shown
    until(lambda: backend.visible)
    assert overlay._depth == 0 and overlay._suspend_request is None
    with overlay.suspend():
        assert overlay._suspend_request is not request
        assert backend.count("hide") == backend.count("flush") == 2
    assert all(image.tobytes() == backend.images[0].tobytes() for image in backend.images)
    overlay.close()
    assert not backend.allocated and not backend.visible
    assert {thread_id for _, thread_id in backend.calls} == {overlay._thread.ident}


def test_concurrent_suspensions_do_not_reshow_until_last_exit(overlay_factory):
    overlay, backend = overlay_factory()
    started(overlay, backend)
    entered = [threading.Event(), threading.Event()]
    release = [threading.Event(), threading.Event()]
    errors = []

    def hold(index):
        try:
            with overlay.suspend():
                entered[index].set()
                assert release[index].wait(2)
                assert not backend.visible
        except BaseException as exc:
            errors.append(exc)

    threads = [threading.Thread(target=hold, args=(i,)) for i in range(2)]
    for thread in threads:
        thread.start()
    assert all(event.wait(2) for event in entered)
    assert overlay._depth == 2 and not backend.visible
    release[0].set()
    threads[0].join(2)
    assert overlay._depth == 1 and not backend.visible
    threading.Event().wait(0.55)
    assert not backend.visible
    release[1].set()
    threads[1].join(2)
    assert not errors and overlay._depth == 0
    until(lambda: backend.visible)


@pytest.mark.parametrize("failure", [False, True])
def test_concurrent_entries_share_pending_hide_barrier_and_failure(overlay_factory, failure):
    overlay, backend = overlay_factory()
    started(overlay, backend)
    flushing, release_flush, release_bodies = (threading.Event() for _ in range(3))
    entered = [threading.Event(), threading.Event()]
    errors = []
    original_flush = backend.flush

    def delayed_flush():
        original_flush()
        flushing.set()
        assert release_flush.wait(2)
        if failure:
            raise OSError("shared flush failed")

    def hold(index):
        try:
            with overlay.suspend():
                entered[index].set()
                assert release_bodies.wait(2)
                assert not backend.visible
        except BaseException as exc:
            errors.append(exc)

    backend.flush = delayed_flush
    threads = [threading.Thread(target=hold, args=(i,)) for i in range(2)]
    threads[0].start()
    try:
        assert flushing.wait(2)
        request = overlay._suspend_request
        threads[1].start()
        until(lambda: overlay._depth == 2)
        assert overlay._suspend_request is request
        assert not request.done.is_set()
        assert not any(event.is_set() for event in entered)
        assert overlay._commands.empty()  # The second entry enqueues no new hide.
        release_flush.set()
        if failure:
            for thread in threads:
                thread.join(2)
            assert len(errors) == 2
            assert all(isinstance(error, hud.OverlayVisibilityError) for error in errors)
            assert all(error.__cause__ is request.error for error in errors)
            assert not any(event.is_set() for event in entered)
            assert not backend.visible and not backend.allocated
        else:
            assert all(event.wait(2) for event in entered)
            assert backend.count("hide") == backend.count("flush") == 1
            assert overlay._depth == 2 and not backend.visible
    finally:
        release_flush.set()
        release_bodies.set()
        for thread in threads:
            if thread.ident is not None:
                thread.join(2)
    assert not errors if not failure else len(errors) == 2
    assert backend.count("hide") == backend.count("flush") == 1
    assert overlay._depth == 0 and overlay._suspend_request is None


@pytest.mark.parametrize("failure", ["hide", "flush"])
def test_unconfirmed_hide_blocks_body_and_closes_ui(overlay_factory, failure):
    overlay, backend = overlay_factory(failure)
    started(overlay, backend)
    entered_body = False
    with pytest.raises(hud.OverlayVisibilityError, match="suspend_unconfirmed"):
        with overlay.suspend():
            entered_body = True
    assert not entered_body
    assert not backend.visible and not backend.allocated
    assert overlay._depth == 0
    overlay.close()
    assert not overlay._thread.is_alive()


def test_close_inside_suspend_and_exception_do_not_reshow(overlay_factory):
    overlay, backend = overlay_factory()
    started(overlay, backend)
    with pytest.raises(ValueError):
        with overlay.suspend():
            overlay.close()
            raise ValueError("caller operation failed")
    assert overlay._depth == 0 and not backend.visible
    with overlay.suspend():
        assert not backend.visible
    assert overlay.start() is False


def test_suspension_before_start_prevents_first_show(overlay_factory):
    overlay, backend = overlay_factory()
    with overlay.suspend():
        assert overlay.start()
        assert not backend.visible and len(backend.images) == 1 and backend.verified
    until(lambda: backend.visible)


def test_snapshot_failure_disables_and_releases_ui(overlay_factory):
    fail = threading.Event()

    def provider():
        if fail.is_set():
            raise ValueError("private payload must not be exposed")
        return snapshot()

    overlay, backend = overlay_factory(provider=provider)
    started(overlay, backend)
    fail.set()
    until(lambda: not overlay._thread.is_alive())
    assert overlay.last_error == "ValueError"
    assert not backend.visible and not backend.allocated
    with overlay.suspend():
        assert not backend.visible


def test_racing_close_and_suspend_never_leaves_a_pending_wait(overlay_factory):
    for _ in range(15):
        overlay, backend = overlay_factory()
        started(overlay, backend)
        barrier = threading.Barrier(3)
        errors = []

        def enter():
            try:
                barrier.wait()
                with overlay.suspend():
                    assert not backend.visible
            except BaseException as exc:
                errors.append(exc)

        def stop():
            barrier.wait()
            overlay.close()

        threads = [threading.Thread(target=enter), threading.Thread(target=stop)]
        for thread in threads:
            thread.start()
        barrier.wait()
        for thread in threads:
            thread.join(2)
            assert not thread.is_alive()
        assert not errors and not backend.allocated and overlay._depth == 0


def test_start_timeout_never_allows_late_created_window_to_show(overlay_factory, monkeypatch):
    overlay, backend = overlay_factory()
    monkeypatch.setattr(overlay, "_WAIT_SECONDS", 0.05)
    creating, release = threading.Event(), threading.Event()
    original = backend.create

    def slow_create():
        creating.set()
        assert release.wait(2)
        original()

    backend.create = slow_create
    before = time.monotonic()
    assert overlay.start() is False
    assert time.monotonic() - before < 0.5
    assert creating.is_set() and not backend.visible
    release.set()
    until(lambda: not overlay._thread.is_alive())
    assert not backend.visible and not backend.allocated
    assert backend.count("show") == 0


def test_blocked_publisher_makes_suspend_and_close_fail_with_bounded_wait(overlay_factory, monkeypatch):
    block, blocked, release = threading.Event(), threading.Event(), threading.Event()

    def provider():
        if block.is_set():
            blocked.set()
            assert release.wait(2)
        return snapshot()

    overlay, backend = overlay_factory(provider=provider)
    started(overlay, backend)
    monkeypatch.setattr(overlay, "_WAIT_SECONDS", 0.05)
    block.set()
    assert blocked.wait(2)
    shown = backend.count("show")
    before = time.monotonic()
    try:
        with pytest.raises(hud.OverlayVisibilityError, match="suspend_timeout"):
            with overlay.suspend():
                pytest.fail("unconfirmed HUD hide must block dependent work")
        with pytest.raises(hud.OverlayVisibilityError, match="shutdown_timeout"):
            overlay.close()
        assert time.monotonic() - before < 0.5
    finally:
        release.set()
    until(lambda: not overlay._thread.is_alive())
    overlay.close()
    assert backend.count("show") == shown
    assert overlay._depth == 0 and not backend.allocated and not backend.visible


def test_render_discards_private_text_and_unknown_enums():
    safe = snapshot(stage="needs_attention", source="local")
    secret = snapshot(stage="user private path C:/secret/token", source="secret key",
                      prompt="private user instructions", api_key="sk-private", file_path="C:/private")
    assert hud.render_status_card(safe).tobytes() == hud.render_status_card(secret).tobytes()
    assert hud.render_status_card(snapshot(elapsed_seconds=float("inf"))).tobytes() == hud.render_status_card(snapshot(elapsed_seconds=0)).tobytes()


@pytest.mark.parametrize("scale", [0.5, 1, 1.5, 2, 4])
@pytest.mark.parametrize("language", ["en", "zh-CN"])
def test_render_all_stages_have_fitting_readable_layout(language, scale):
    chinese = language == "zh-CN"
    for stage in hud._STAGES:
        value = snapshot(stage=stage, elapsed_seconds=999_999, quiet_seconds=31,
                         step_index=999_999, total_steps=999_999)
        image = hud.render_status_card(value, language, scale)
        assert image.size == (round(344 * scale), round(108 * scale))
        assert image.getpixel((0, 0))[3] == 0
        assert image.getpixel((round(40 * scale), round(40 * scale)))[3] >= 250
        draw = ImageDraw.Draw(image)
        label_width = draw.textlength(hud._STAGES[stage][int(chinese)], font=hud._font(round(16 * scale), chinese, True))
        timer_width = draw.textlength(f"999,999 {'秒' if chinese else 's'}", font=hud._font(round(13 * scale), chinese))
        assert round(35 * scale) + label_width + round(8 * scale) < image.width - round(18 * scale) - timer_width
        # The actual rendered footer contains amber ink within its allocated row.
        footer = image.crop((round(15 * scale), round(77 * scale), image.width - round(15 * scale), image.height - round(8 * scale)))
        pixels = footer.tobytes()
        assert any(pixels[i] > 180 and pixels[i + 1] > 130 and pixels[i + 2] < 120 for i in range(0, len(pixels), 4))


def test_english_chinese_and_quiet_threshold_change_rendered_pixels():
    en = hud.render_status_card(snapshot())
    zh = hud.render_status_card(snapshot(), "zh-CN")
    assert en.tobytes() != zh.tobytes()
    assert en.height == hud.render_status_card(snapshot(quiet_seconds=29.99)).height
    stale = hud.render_status_card(snapshot(quiet_seconds=30))
    assert stale.height > en.height
    assert en.tobytes() == hud.render_status_card(snapshot()).tobytes()  # Painting invents no elapsed progress.


@pytest.mark.parametrize("scale", [0, -1, 5, float("nan"), float("inf"), True])
def test_invalid_scale_rejected(scale):
    with pytest.raises(ValueError, match="scale_invalid"):
        hud.render_status_card(snapshot(), scale=scale)


def test_place_card_negative_monitors_dpi_and_small_work_area():
    assert hud.place_card((-1920, -200, 0, 880), (344, 84)) == (-356, -188)
    assert hud.place_card((-3840, 0, -1920, 2160), (688, 168), 24) == (-2632, 24)
    assert hud.place_card((40, 70, 200, 100), (344, 84)) == (40, 70)
    with pytest.raises(ValueError):
        hud.place_card((100, 0, 0, 100), (344, 84))


class NativeFunction:
    def __init__(self, callback):
        self.callback = callback

    def __call__(self, *args):
        return self.callback(*args)


def test_native_hit_testing_and_topmost_show_never_request_activation():
    backend = hud._Win32Backend.__new__(hud._Win32Backend)
    backend.hwnd = 555
    calls = []
    backend.con = SimpleNamespace(WM_NCHITTEST=0x84, HTTRANSPARENT=-1,
                                  WM_MOUSEACTIVATE=0x21, MA_NOACTIVATE=3,
                                  WM_ERASEBKGND=0x14, WM_PAINT=0x0F, HWND_TOPMOST=-1,
                                  SWP_NOMOVE=2, SWP_NOSIZE=1,
                                  SWP_NOACTIVATE=0x10, SWP_SHOWWINDOW=0x40)
    backend.gui = SimpleNamespace(
        SetWindowPos=lambda *args: calls.append(args),
        DefWindowProc=lambda *args: 99,
    )
    assert backend._window_proc(555, 0x84, 0, 0) == -1
    assert backend._window_proc(555, 0x21, 0, 0) == 3
    assert backend._window_proc(555, 0x14, 0, 0) == 1
    assert backend._window_proc(555, 0x999, 0, 0) == 99
    backend._capture_exclusion_verified = False
    with pytest.raises(hud.OverlayVisibilityError, match="capture_affinity_unconfirmed"):
        backend.show()
    assert calls == []
    backend._capture_exclusion_verified = True
    backend.show()
    assert calls == [(555, -1, 0, 0, 0, 0, 0x53)]


def test_cleanup_failure_is_explicit_for_close_and_later_suspend(monkeypatch):
    backend = FakeBackend("create")

    def cannot_close():
        raise OSError("cleanup failed")

    backend.close = cannot_close
    monkeypatch.setattr(hud, "_create_backend", lambda: backend)
    overlay = hud.NativeStatusOverlay(snapshot)
    assert overlay.start() is False
    assert not overlay._thread.is_alive()
    with pytest.raises(hud.OverlayVisibilityError, match="cleanup_unconfirmed"):
        overlay.close()
    with pytest.raises(hud.OverlayVisibilityError, match="suspend_unconfirmed"):
        with overlay.suspend():
            pytest.fail("failed cleanup must never admit a capture")


def test_cleanup_failure_invalidates_an_already_confirmed_shared_barrier(monkeypatch):
    backend = FakeBackend()
    monkeypatch.setattr(hud, "_create_backend", lambda: backend)
    overlay = hud.NativeStatusOverlay(snapshot)
    started(overlay, backend)

    def cannot_close():
        raise OSError("cleanup failed after a confirmed hide")

    with overlay.suspend():
        request = overlay._suspend_request
        assert request.done.is_set() and request.error is None
        backend.close = cannot_close
        with pytest.raises(hud.OverlayVisibilityError, match="cleanup_unconfirmed"):
            overlay.close()
        assert request.error is overlay._cleanup_error
        with pytest.raises(hud.OverlayVisibilityError, match="suspend_unconfirmed"):
            with overlay.suspend():
                pytest.fail("old successful hide must not conceal failed cleanup")
        assert overlay._depth == 1
    assert overlay._depth == 0 and overlay._suspend_request is None
    with pytest.raises(hud.OverlayVisibilityError, match="suspend_unconfirmed"):
        with overlay.suspend():
            pytest.fail("a new generation must also retain cleanup failure")
    assert not overlay._thread.is_alive()


@pytest.mark.parametrize("proof", ["verified", "set_failed", "read_failed", "wrong_value", "no_composition"])
def test_native_window_requires_capture_exclusion_proof_and_releases_resources(proof):
    # Exercise the actual native backend methods with inert API functions. This
    # never loads DLLs, creates a real HWND, or changes the desktop/DPI context.
    backend = hud._Win32Backend.__new__(hud._Win32Backend)
    backend.ctypes, backend.wt = ctypes, wintypes
    backend.hwnd = backend.atom = backend._dpi_previous = None
    backend._class, backend._instance, backend.scale = "offline-class", 7, 1
    backend._surface_initialized = backend._capture_exclusion_verified = False
    backend._dib = None
    calls = []
    windows = set()

    def composition(output):
        ctypes.cast(output, ctypes.POINTER(wintypes.BOOL))[0] = proof != "no_composition"
        return 0

    def affinity(hwnd, output):
        calls.append("affinity_read")
        ctypes.cast(output, ctypes.POINTER(wintypes.DWORD))[0] = 1 if proof == "wrong_value" else 0x11
        return proof != "read_failed"

    def create(extended, class_name, title, style, *args):
        calls.append(("create", extended, style))
        windows.add(555)
        return 555

    def destroy(hwnd):
        calls.append("destroy")
        windows.remove(hwnd)

    backend.user = SimpleNamespace(
        SetThreadDpiAwarenessContext=lambda context: calls.append("dpi") or 19,
        SetWindowDisplayAffinity=lambda hwnd, affinity: calls.append(("affinity_set", affinity)) or proof != "set_failed",
        GetWindowDisplayAffinity=affinity,
        GetDpiForWindow=lambda hwnd: 144,
    )
    backend.dwm = SimpleNamespace(DwmIsCompositionEnabled=composition,
                                  DwmFlush=lambda: calls.append("flush") or 0)
    backend.gui = SimpleNamespace(
        WNDCLASS=SimpleNamespace,
        RegisterClass=lambda cls: calls.append("register") or 44,
        GetForegroundWindow=lambda: 9,
        CreateWindowEx=create,
        SetLayeredWindowAttributes=lambda hwnd, key, alpha, flags: calls.append(("layered", key, alpha, flags)),
        IsWindow=lambda hwnd: hwnd in windows,
        DestroyWindow=destroy,
        UnregisterClass=lambda cls, instance: calls.append("unregister"),
    )
    backend.api = SimpleNamespace(MonitorFromWindow=lambda hwnd, fallback: 10,
                                  GetMonitorInfo=lambda monitor: {"Work": (-1920, 0, 0, 1080)})
    backend.con = SimpleNamespace(MONITOR_DEFAULTTOPRIMARY=1, WS_EX_NOACTIVATE=0x08000000,
                                  WS_EX_TOOLWINDOW=0x80, WS_EX_TRANSPARENT=0x20,
                                  WS_EX_LAYERED=0x80000, WS_POPUP=0x80000000,
                                  LWA_ALPHA=2, LWA_COLORKEY=1)
    if proof == "verified":
        backend.create()
        assert backend.scale == 1.5
        with pytest.raises(OSError, match="surface_uninitialized"):
            backend.verify_capture_exclusion()
        assert ("affinity_set", 0x11) not in calls
        backend._surface_initialized = True
        backend.verify_capture_exclusion()
        assert backend._capture_exclusion_verified
        assert calls.index(("layered", 0, 255, 3)) < calls.index(("affinity_set", 0x11))
        assert calls.index(("affinity_set", 0x11)) < calls.index("affinity_read")
        assert ("create", 0x080800A0, 0x80000000) in calls  # No WS_VISIBLE/APPWINDOW.
    else:
        with pytest.raises(OSError):
            backend.create()
            backend._surface_initialized = True
            backend.verify_capture_exclusion()
        assert not backend._capture_exclusion_verified
    backend.close()
    assert not windows
    assert backend.hwnd is backend.atom is backend._dpi_previous is None
    assert not backend._capture_exclusion_verified and not backend._surface_initialized
    if proof != "no_composition":
        assert calls.count("unregister") == 1 and calls.count("dpi") == 2
        assert calls.index("destroy") < calls.index("unregister")


@pytest.mark.parametrize("failure", [None, "bitmap", "paint", "restore"])
def test_native_bitmap_resources_released_on_every_frame_path(failure):
    backend = hud._Win32Backend.__new__(hud._Win32Backend)
    backend.ctypes, backend.wt = ctypes, wintypes
    backend.hwnd, backend.work_area, backend.scale = 100, (-1920, 0, 0, 1080), 1
    backend._surface_initialized = False
    backend._dib = None
    backend.con = SimpleNamespace(SWP_NOACTIVATE=0x10, SWP_NOZORDER=4, SRCCOPY=0xCC0020)
    calls = []
    buffer = ctypes.create_string_buffer(4)

    def dib(screen, header, usage, bits, section, offset):
        if failure == "bitmap":
            return 0
        ctypes.cast(bits, ctypes.POINTER(ctypes.c_void_p))[0] = ctypes.addressof(buffer)
        return 37

    def paint(*args):
        calls.append("paint")
        assert args == (11, 0, 0, 1, 1, 22, 0, 0, 0xCC0020)
        if failure == "paint":
            raise OSError("paint")

    def select(memory, obj):
        calls.append(("select", obj))
        if failure == "restore" and obj == 44:
            raise OSError("restore")
        return 44

    backend.gdi = SimpleNamespace(CreateDIBSection=NativeFunction(dib))
    backend.gui = SimpleNamespace(
        GetDC=lambda hwnd: calls.append("getdc") or 11,
        CreateCompatibleDC=lambda screen: calls.append("memory") or 22,
        SelectObject=select,
        SetWindowPos=lambda *args: calls.append(("position", args)),
        BitBlt=paint,
        DeleteObject=lambda obj: calls.append(("delete", obj)),
        DeleteDC=lambda memory: calls.append(("deletedc", memory)),
        ReleaseDC=lambda hwnd, screen: calls.append(("release", screen)),
    )
    if failure in {"bitmap", "paint"}:
        with pytest.raises(OSError):
            backend.update(Image.new("RGBA", (1, 1), (200, 100, 50, 128)))
    else:
        backend.update(Image.new("RGBA", (1, 1), (200, 100, 50, 128)))
        assert not any(isinstance(call, tuple) and call[0] == "delete" for call in calls)
        assert backend._dib == (22, 37, 44, 1, 1)
        dib, backend._dib = backend._dib, None
        if failure == "restore":
            with pytest.raises(OSError, match="restore"):
                backend._release_dib(dib)
        else:
            backend._release_dib(dib)
    assert ("release", 11) in calls
    if failure == "bitmap":
        assert not any(isinstance(call, tuple) and call[0] == "delete" for call in calls)
    else:
        assert ("select", 44) in calls and ("delete", 37) in calls
        assert calls.index(("deletedc", 22)) < calls.index(("delete", 37))
        assert buffer.raw[:3] == bytes((50, 100, 200))  # GDI BGRX, not per-pixel layered alpha.
        assert ("position", (100, 0, -13, 12, 1, 1, 0x14)) in calls
    assert backend._surface_initialized == (failure in {None, "restore"})


@pytest.mark.parametrize("failure", [False, True])
def test_native_wm_paint_uses_cached_dib_and_always_ends_paint(failure):
    backend = hud._Win32Backend.__new__(hud._Win32Backend)
    backend._dib = (22, 37, 44, 344, 84)
    backend._paint_error = None
    backend.con = SimpleNamespace(WM_NCHITTEST=0x84, WM_MOUSEACTIVATE=0x21,
                                  WM_ERASEBKGND=0x14, WM_PAINT=0x0F, SRCCOPY=0xCC0020)
    calls = []

    def blit(*args):
        calls.append(args)
        if failure:
            raise OSError("paint failed")

    backend.gui = SimpleNamespace(BeginPaint=lambda hwnd: (11, "paint-context"),
                                  EndPaint=lambda *args: calls.append(("end", *args)),
                                  BitBlt=blit, PumpWaitingMessages=lambda: None)
    assert backend._window_proc(555, 0x0F, 0, 0) == 0
    assert calls == [(11, 0, 0, 344, 84, 22, 0, 0, 0xCC0020), ("end", 555, "paint-context")]
    if failure:
        with pytest.raises(OSError, match="paint_failed"):
            backend.pump()
    else:
        backend.pump()


def test_native_replacing_cached_frames_and_close_release_each_gdi_resource_once():
    backend = hud._Win32Backend.__new__(hud._Win32Backend)
    backend.ctypes, backend.wt = ctypes, wintypes
    backend.hwnd, backend.atom, backend._dpi_previous = 100, None, None
    backend.work_area, backend.scale = (0, 0, 1920, 1080), 1
    backend._dib = None
    backend._surface_initialized = backend._capture_exclusion_verified = False
    backend.con = SimpleNamespace(SWP_NOACTIVATE=0x10, SWP_NOZORDER=4, SRCCOPY=0xCC0020)
    buffers, live_dcs, live_bitmaps, releases = [], set(), set(), []
    window_exists = [True]

    def memory_dc(window_dc):
        value = 22 + len(buffers)
        live_dcs.add(value)
        return value

    def dib(window_dc, header, usage, bits, section, offset):
        buffer = ctypes.create_string_buffer(4)
        buffers.append(buffer)
        ctypes.cast(bits, ctypes.POINTER(ctypes.c_void_p))[0] = ctypes.addressof(buffer)
        value = 36 + len(buffers)
        live_bitmaps.add(value)
        return value

    def delete_dc(value):
        live_dcs.remove(value)

    def delete_bitmap(value):
        live_bitmaps.remove(value)

    backend.gdi = SimpleNamespace(CreateDIBSection=NativeFunction(dib))
    backend.dwm = SimpleNamespace(DwmFlush=lambda: 0)
    backend.gui = SimpleNamespace(
        GetDC=lambda hwnd: 11, ReleaseDC=lambda *args: releases.append(args),
        CreateCompatibleDC=memory_dc, SelectObject=lambda *args: 44,
        BitBlt=lambda *args: None, SetWindowPos=lambda *args: None,
        DeleteDC=delete_dc, DeleteObject=delete_bitmap,
        IsWindow=lambda hwnd: window_exists[0],
        DestroyWindow=lambda hwnd: window_exists.__setitem__(0, False),
    )
    backend.update(Image.new("RGBA", (1, 1), (0, 0, 0, 0)))
    assert buffers[0].raw[:3] == bytes((0, 0, 0))  # Colorkey preserves empty corners.
    assert live_dcs == {22} and live_bitmaps == {37}
    backend.update(Image.new("RGBA", (1, 1), (100, 150, 200, 255)))
    assert live_dcs == {23} and live_bitmaps == {38}
    backend.close()
    assert not window_exists[0] and backend._dib is None
    assert not live_dcs and not live_bitmaps
    assert releases == [(100, 11), (100, 11)]
