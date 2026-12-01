"""Exercise real drag sequencing while replacing every OS input boundary."""
from types import SimpleNamespace

import pytest

import app.core.input_controller as input_module
import app.core.mouse_drag as drag_module
from app.core.input_controller import InputController
from app.core.mouse_drag import DragInputError


@pytest.fixture
def scene(monkeypatch):
    controller = InputController()
    state = SimpleNamespace(cursor=(0, 0), authorized=True, cancelled=False, now=0.0,
                            events=[], down_hook=None, move_hook=None, send_failure=None,
                            foreground=7, held=False)
    bound = SimpleNamespace(handle=7, process_id=11, title="Fixture",
                            rect=SimpleNamespace(left=100, top=200, right=900, bottom=800))

    def ensure():
        if not state.authorized:
            raise PermissionError("input permission revoked")

    def move(x, y):
        ensure()
        state.events.append(("move", x, y))
        state.cursor = (x, y)
        if state.move_hook:
            state.move_hook()

    def send(count, pointer, size):
        flag = pointer._obj.union.mi.dwFlags
        state.events.append(("native", flag))
        if flag == input_module.MOUSEEVENTF_LEFTDOWN and state.down_hook:
            state.down_hook()
        if state.send_failure == flag:
            raise RuntimeError("native outcome unknown")
        return 1

    def sleep(seconds):
        state.now += seconds

    monkeypatch.setattr(controller, "_ensure_windows_input", ensure)
    monkeypatch.setattr(controller, "_require_bound_window", lambda: bound)
    monkeypatch.setattr(controller, "_send_move", move)
    monkeypatch.setattr(input_module.window_manager, "get_bound_window", lambda: bound)
    monkeypatch.setattr(input_module.window_manager, "validate_bound_point_visibility",
                        lambda **kwargs: {"allowed": True, "hit_window": {"root_handle": 7}})
    monkeypatch.setattr(input_module.win32gui, "GetForegroundWindow", lambda: state.foreground)
    monkeypatch.setattr(input_module.win32api, "GetCursorPos", lambda: state.cursor)
    monkeypatch.setattr(input_module.win32api, "GetAsyncKeyState", lambda key: 0x8000 if state.held else 0)
    monkeypatch.setattr(input_module.ctypes.windll.user32, "SendInput", send)
    monkeypatch.setattr(drag_module.time, "sleep", sleep)
    monkeypatch.setattr(drag_module.time, "perf_counter", lambda: state.now)
    return controller, state, bound


def native_flags(state):
    return [event[1] for event in state.events if event[0] == "native"]


def test_drag_uses_continuous_moves_one_press_release_and_one_capture_validator(scene):
    controller, state, _ = scene
    result = controller.drag_path([(10, 20), (90, 60)], duration_ms=100, settle_ms=0, hold_ms=0,
                                 pre_input_validator=lambda: state.events.append(("validate",)))
    assert native_flags(state) == [input_module.MOUSEEVENTF_LEFTDOWN, input_module.MOUSEEVENTF_LEFTUP]
    assert state.events[0] == ("move", 110, 220)
    assert state.events[1] == ("validate",)
    assert state.cursor == (190, 260)
    assert len([event for event in state.events if event[0] == "move"]) > 2
    sequence = result["drag_sequence"]
    assert sequence["completed_moves"] == sequence["planned_moves"]
    assert sequence["input_attempted"] and sequence["button_down_sent"] and sequence["released"]
    assert result["dragged"] is True and result["input_backend"] == "SendInput"


@pytest.mark.parametrize("options", [
    {"points": [(1, 1)]}, {"points": [(1, 1), (True, 2)]},
    {"points": [(1, 1), (1, 1)]}, {"duration_ms": True},
    {"duration_ms": 5001}, {"hold_ms": -1}, {"pre_input_validator": False},
])
def test_invalid_path_is_rejected_without_any_os_input(scene, options):
    controller, state, _ = scene
    arguments = {"points": [(1, 1), (30, 30)], **options}
    with pytest.raises(ValueError):
        controller.drag_path(**arguments)
    assert not state.events


def test_known_occluded_destination_prevents_pointer_move_and_press(scene, monkeypatch):
    controller, state, _ = scene
    monkeypatch.setattr(input_module.window_manager, "validate_bound_point_visibility",
                        lambda **kw: {"allowed": kw["x"] < 80, "hit_window": {"root_handle": 7}})
    with pytest.raises(DragInputError, match="drag_target_point_occluded") as caught:
        controller.drag_path([(10, 20), (90, 60)])
    assert caught.value.drag_sequence["input_attempted"] is False
    assert not state.events


def test_capture_validator_failure_is_preserved_and_does_not_press_or_release(scene):
    controller, state, _ = scene
    failure = ValueError("capture expired")

    def stale():
        raise failure

    with pytest.raises(ValueError, match="capture expired") as caught:
        controller.drag_path([(10, 20), (90, 60)], pre_input_validator=stale)
    assert caught.value is failure
    assert caught.value.drag_sequence["pointer_move_attempted"] is True
    assert caught.value.drag_sequence["input_attempted"] is False
    assert not native_flags(state)


def test_in_place_geometry_change_in_validator_rejects_original_coordinates(scene):
    controller, state, bound = scene

    def moved():
        bound.rect.left += 30

    with pytest.raises(DragInputError, match="drag_bound_window_changed"):
        controller.drag_path([(10, 20), (90, 60)], pre_input_validator=moved)
    assert len(state.events) == 1
    assert not native_flags(state)


def test_window_moves_during_drag_stops_before_reusing_old_screen_coordinates_and_releases(scene):
    controller, state, bound = scene

    def moved():
        if native_flags(state):
            bound.rect.left += 20

    state.move_hook = moved
    with pytest.raises(DragInputError, match="drag_bound_window_changed") as caught:
        controller.drag_path([(10, 20), (200, 60)], settle_ms=0, hold_ms=0)
    assert caught.value.drag_sequence["completed_moves"] == 1
    assert caught.value.drag_sequence["released"] is True
    assert native_flags(state) == [input_module.MOUSEEVENTF_LEFTDOWN, input_module.MOUSEEVENTF_LEFTUP]
    assert len([event for event in state.events if event[0] == "move"]) == 2


@pytest.mark.parametrize("after_down", [False, True])
def test_cancellation_stops_with_only_owned_release(scene, after_down):
    controller, state, _ = scene
    state.cancelled = not after_down
    state.down_hook = lambda: setattr(state, "cancelled", True)
    with pytest.raises(DragInputError, match="drag_cancelled") as caught:
        controller.drag_path([(10, 20), (90, 60)], cancelled=lambda: state.cancelled)
    assert caught.value.drag_sequence["input_attempted"] is after_down
    assert native_flags(state) == ([input_module.MOUSEEVENTF_LEFTDOWN, input_module.MOUSEEVENTF_LEFTUP]
                                   if after_down else [])


def test_permission_revoked_after_down_still_allows_exact_owned_release(scene):
    controller, state, _ = scene
    state.down_hook = lambda: setattr(state, "authorized", False)
    with pytest.raises(PermissionError, match="permission revoked") as caught:
        controller.drag_path([(10, 20), (90, 60)])
    assert caught.value.drag_sequence["button_down_sent"] is True
    assert caught.value.drag_sequence["released"] is True
    assert native_flags(state) == [input_module.MOUSEEVENTF_LEFTDOWN, input_module.MOUSEEVENTF_LEFTUP]
    with pytest.raises(PermissionError):
        controller.mouse_up("left")


def test_unknown_down_dispatch_still_releases_and_retains_unknown_receipt(scene):
    controller, state, _ = scene
    state.send_failure = input_module.MOUSEEVENTF_LEFTDOWN
    with pytest.raises(RuntimeError, match="native outcome unknown") as caught:
        controller.drag_path([(10, 20), (90, 60)])
    sequence = caught.value.drag_sequence
    assert sequence["input_attempted"] is True and sequence["button_down_sent"] is False
    assert sequence["completed_moves"] == 0 and sequence["released"] is True
    assert native_flags(state) == [input_module.MOUSEEVENTF_LEFTDOWN, input_module.MOUSEEVENTF_LEFTUP]


def test_existing_operator_button_is_never_adopted_or_released(scene):
    controller, state, _ = scene
    state.held = True
    with pytest.raises(DragInputError, match="drag_mouse_button_already_down"):
        controller.drag_path([(10, 20), (90, 60)])
    assert not state.events


def test_release_failure_cannot_report_completed_drag(scene):
    controller, state, _ = scene
    state.send_failure = input_module.MOUSEEVENTF_LEFTUP
    with pytest.raises(DragInputError, match="drag_mouse_release_failed") as caught:
        controller.drag_path([(10, 20), (90, 60)], settle_ms=0, hold_ms=0)
    assert caught.value.drag_sequence["released"] is False
    assert caught.value.drag_sequence["release_attempted"] is True


def test_foreground_change_mid_drag_releases_without_refocusing(scene):
    controller, state, _ = scene
    state.down_hook = lambda: setattr(state, "foreground", 999)
    with pytest.raises(DragInputError, match="drag_target_not_foreground") as caught:
        controller.drag_path([(10, 20), (90, 60)], hold_ms=0)
    assert caught.value.drag_sequence["completed_moves"] == 0
    assert caught.value.drag_sequence["released"] is True


def test_cursor_drift_during_capture_validator_prevents_press(scene):
    controller, state, _ = scene

    def drifted():
        state.cursor = (1, 2)

    with pytest.raises(DragInputError, match="drag_mouse_cursor_changed") as caught:
        controller.drag_path([(10, 20), (90, 60)], pre_input_validator=drifted)
    assert not native_flags(state)
    assert caught.value.drag_sequence["input_attempted"] is False


def test_path_leaving_window_is_rejected_before_moving_pointer(scene):
    controller, state, _ = scene
    with pytest.raises(ValueError, match="outside the bound window"):
        controller.drag_path([(10, 20), (800, 60)])
    assert not state.events


def test_primary_failure_is_preserved_when_cleanup_also_fails(scene):
    controller, state, _ = scene
    state.down_hook = lambda: setattr(state, "cancelled", True)
    state.send_failure = input_module.MOUSEEVENTF_LEFTUP
    with pytest.raises(DragInputError, match="drag_cancelled") as caught:
        controller.drag_path([(10, 20), (90, 60)], cancelled=lambda: state.cancelled)
    assert caught.value.drag_sequence["release_attempted"] is True
    assert caught.value.drag_sequence["released"] is False
    assert caught.value.drag_sequence["release_error"] == "RuntimeError"
