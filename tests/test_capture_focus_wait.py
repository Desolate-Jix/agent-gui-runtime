"""仅用 Win32 和 MSS 替身核对截图准备，不触碰桌面。"""
from types import SimpleNamespace as NS

import pytest

from app.core import screenshot
from tests.test_owned_popup_foreground import popup_scene


@pytest.fixture
def capture_scene(popup_scene, monkeypatch):
    manager, bound, state, gui = popup_scene
    service = screenshot.ScreenshotService(window_manager=manager)
    monkeypatch.setattr(service, "_ensure_capture_backend", lambda: None)
    monkeypatch.setattr(service, "_wait_after_focus", lambda: state.events.append("focus_wait"))

    def visibility(*args):
        state.events.append("visibility")
        return {"allowed": True}

    monkeypatch.setattr(service, "_require_capture_visibility", visibility)

    class Screen:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def grab(self, monitor):
            state.events.append("grab")
            if getattr(state, "binding_drift", False):
                bound.process_id += 1
            return NS(size=(200, 150), bgra=bytes((255, 0, 0, 255)) * 200 * 150)

    monkeypatch.setattr(screenshot, "mss", Screen)
    return service, manager, bound, state, gui


def test_owned_foreground_popup_needs_no_focus_or_wait(capture_scene, monkeypatch):
    service, manager, _, state, _ = capture_scene
    monkeypatch.setattr(manager, "focus_bound_window", lambda: pytest.fail("owned popup was focused"))
    result = service.capture_window(save_image=False)
    assert state.foreground == 200
    assert state.events == ["visibility", "grab", "visibility"]
    assert result["capture_visibility"]["allowed"] is True


@pytest.mark.parametrize("field,value", [("owner", 999), ("popup_pid", 99),
    ("visible", False), ("valid", False), ("foreground", 300)])
def test_unverified_popup_requires_real_focus_then_wait(capture_scene, field, value):
    service, _, _, state, _ = capture_scene
    setattr(state, field, value)
    service.capture_window(save_image=False)
    assert state.foreground == 100
    assert state.events == [("activate", 100), "focus_wait", "visibility", "grab", "visibility"]


def test_unknown_popup_ownership_stops_before_focus_or_capture(capture_scene):
    service, _, _, state, _ = capture_scene
    state.query_error = True
    with pytest.raises(RuntimeError, match="foreground_popup_ownership_unavailable"):
        service.capture_window(save_image=False)
    assert state.events == []


@pytest.mark.parametrize("active,focus_window", [(True, True), (False, False)])
def test_existing_active_and_explicit_no_focus_paths_stay_read_only(capture_scene, monkeypatch, active, focus_window):
    service, manager, bound, state, _ = capture_scene
    bound.is_active = active
    monkeypatch.setattr(manager, "get_owned_foreground_popup_handle",
                        lambda _: pytest.fail("unexpected popup query"))
    monkeypatch.setattr(manager, "focus_bound_window", lambda: pytest.fail("unexpected focus"))
    service.capture_window(save_image=False, focus_window=focus_window)
    assert state.events == ["visibility", "grab", "visibility"]


def test_manager_without_popup_reader_keeps_focus_wait(capture_scene, monkeypatch):
    service, _, bound, state, _ = capture_scene
    service._window_manager = NS(get_bound_window=lambda: bound,
        focus_bound_window=lambda: state.events.append("focus") or bound)
    service.capture_window(save_image=False)
    assert state.events == ["focus", "focus_wait", "visibility", "grab", "visibility"]


def test_missing_initial_binding_keeps_focus_wait(capture_scene, monkeypatch):
    service, manager, bound, state, _ = capture_scene
    bindings = iter((None, bound))
    monkeypatch.setattr(manager, "get_bound_window", lambda: next(bindings))
    monkeypatch.setattr(manager, "focus_bound_window", lambda: state.events.append("focus") or bound)
    monkeypatch.setattr(manager, "get_owned_foreground_popup_handle",
                        lambda _: pytest.fail("popup query without a bound window"))
    service.capture_window(save_image=False)
    assert state.events == ["focus", "focus_wait", "visibility", "grab", "visibility"]


def test_real_focus_wait_interruption_never_captures(capture_scene, monkeypatch):
    service, _, _, state, _ = capture_scene
    state.popup_pid = 99

    def interrupted():
        raise InterruptedError("cancelled during focus wait")

    monkeypatch.setattr(service, "_wait_after_focus", interrupted)
    with pytest.raises(InterruptedError, match="cancelled"):
        service.capture_window(save_image=False)
    assert state.events == [("activate", 100)]


@pytest.mark.parametrize("gate", ["visibility", "post_visibility", "binding"])
def test_skipping_noop_focus_preserves_capture_gates(capture_scene, monkeypatch, gate):
    service, _, _, state, _ = capture_scene
    if gate in {"visibility", "post_visibility"}:
        def occluded(*args):
            if gate == "post_visibility" and not state.events:
                state.events.append("visibility")
                return {"allowed": True}
            raise screenshot.CaptureVisibilityError("capture_window_occluded")

        monkeypatch.setattr(service, "_require_capture_visibility", occluded)
    else:
        state.binding_drift = True
    with pytest.raises(ValueError, match="capture_window_occluded|capture_binding_changed"):
        service.capture_window(save_image=False)
    assert "focus_wait" not in state.events
    if gate == "visibility":
        assert "grab" not in state.events
    else:
        assert state.events == ["visibility", "grab"]
