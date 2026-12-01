"""Visible, window-bound mouse drags through the maintained SendInput boundary."""
from __future__ import annotations

import math
import time
from typing import Any, Callable

import app.core.input_controller as input_module
from app.runtime_activity import feedback


class DragInputError(RuntimeError):
    def __init__(self, reason: str, *, stage: str, **evidence: Any) -> None:
        self.evidence = {"contract_version": "mouse_drag_boundary.v1", "reason": reason,
                         "stage": stage, **evidence}
        super().__init__(reason)


def _snapshot(window: Any) -> tuple[Any, ...] | None:
    if window is None:
        return None
    return (int(window.handle), getattr(window, "process_id", None),
            *(int(getattr(window.rect, key)) for key in ("left", "top", "right", "bottom")))


def _integer_option(value: Any, name: str, lower: int, upper: int) -> int:
    if type(value) is not int or not lower <= value <= upper:
        raise ValueError(f"{name} must be an integer from {lower} through {upper}")
    return value


def _path(points: Any, duration_ms: int) -> tuple[list[tuple[int, int]], list[tuple[int, int, float]]]:
    if not isinstance(points, (tuple, list)) or not 2 <= len(points) <= 64:
        raise ValueError("drag points must contain 2 through 64 window-coordinate pairs")
    if any(not isinstance(point, (tuple, list)) or len(point) != 2
           or any(type(value) is not int for value in point) for point in points):
        raise ValueError("drag points must be integer window-coordinate pairs")
    requested = [tuple(point) for point in points]
    lengths = [math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(requested, requested[1:])]
    total = sum(lengths)
    if not total:
        raise ValueError("drag path must move between distinct points")
    samples: list[tuple[int, int, float]] = []
    travelled = 0.0
    for start, end, length in zip(requested, requested[1:], lengths):
        if not length:
            continue
        # Bound each visible move in both distance and requested time.
        count = max(1, math.ceil(length / 16), math.ceil(duration_ms * length / total / 20))
        if len(samples) + count > 512:
            raise ValueError("drag path exceeds 512 visible movement steps")
        for index in range(1, count + 1):
            fraction = index / count
            samples.append((round(start[0] + (end[0] - start[0]) * fraction),
                            round(start[1] + (end[1] - start[1]) * fraction),
                            (travelled + length * fraction) / total))
        travelled += length
    return requested, samples


@feedback("acting", hide=True)
def drag_path(controller: Any, points: Any, *, button: str = "left", duration_ms: int = 400,
              settle_ms: int = 100, hold_ms: int = 60,
              pre_input_validator: Callable[[], Any] | None = None,
              cancelled: Callable[[], bool] | None = None) -> dict[str, Any]:
    """Dispatch one drag; a partial/unknown gesture is never retried here.

    The caller owns capture freshness and input serialization. Its validator runs
    after pointer settling, immediately before the first press. Geometry, target,
    cursor, visibility, authorization and cancellation remain checked during the
    gesture; the original screen coordinates are never reused after target drift.
    """
    duration_ms = _integer_option(duration_ms, "duration_ms", 100, 5000)
    settle_ms = _integer_option(settle_ms, "settle_ms", 0, 2000)
    hold_ms = _integer_option(hold_ms, "hold_ms", 0, 1000)
    requested, samples = _path(points, duration_ms)
    controller._button_down_flag(button)
    controller._button_up_flag(button)
    for callback, name in ((pre_input_validator, "pre_input_validator"), (cancelled, "cancelled")):
        if callback is not None and not callable(callback):
            raise ValueError(f"{name} must be callable")
    sequence = {"button": button, "input_attempted": False, "button_down_sent": False,
                "pointer_move_attempted": False, "completed_moves": 0,
                "planned_moves": len(samples), "release_attempted": False, "released": False,
                "last_window_point": None}
    stage = "prepare"
    boundary = None
    cursor_before = None
    down_result = up_result = None
    last_screen = None
    dispatch_started = time.perf_counter()

    def active() -> None:
        if cancelled is not None and cancelled():
            raise DragInputError("drag_cancelled", stage=stage)
        controller._ensure_windows_input()

    def current_window() -> Any:
        active()
        current = input_module.window_manager.get_bound_window()
        observed = _snapshot(current)
        if observed != boundary:
            raise DragInputError("drag_bound_window_changed", stage=stage,
                                 expected_bound_window=boundary, observed_bound_window=observed)
        foreground = int(input_module.win32gui.GetForegroundWindow())
        if foreground != boundary[0]:
            raise DragInputError("drag_target_not_foreground", stage=stage,
                                 expected_window_handle=boundary[0], observed_foreground_handle=foreground)
        return current

    def guard(point: tuple[int, int], *, expected_cursor: tuple[int, int] | None) -> dict[str, Any]:
        current = current_window()
        visibility = input_module.window_manager.validate_bound_point_visibility(
            bound=current, x=point[0], y=point[1])
        if (visibility.get("allowed") is not True
                or visibility.get("hit_window", {}).get("root_handle") != boundary[0]):
            raise DragInputError("drag_target_point_occluded", stage=stage, point_visibility=visibility)
        # Visibility probes and caller validators may yield; re-read state last.
        current_window()
        if expected_cursor is not None:
            observed = tuple(input_module.win32api.GetCursorPos())
            if observed != expected_cursor:
                raise DragInputError("drag_mouse_cursor_changed", stage=stage,
                                     expected_screen_point=expected_cursor, observed_screen_point=observed)
        return visibility

    def pause(milliseconds: float) -> None:
        remaining = milliseconds / 1000
        while remaining > 0:
            active()
            portion = min(.02, remaining)
            time.sleep(portion)
            remaining -= portion
        active()

    try:
        active()
        bound = controller._require_bound_window()
        boundary = _snapshot(bound)
        resolved = [controller._resolve_window_and_screen_point(bound=bound, x=x, y=y)
                    for x, y in requested]
        cursor_before = tuple(input_module.win32api.GetCursorPos())
        # A button held by the operator is never adopted or released by this drag.
        for virtual_key in (0x01, 0x02, 0x04):
            if input_module.win32api.GetAsyncKeyState(virtual_key) & 0x8000:
                raise DragInputError("drag_mouse_button_already_down", stage=stage)
        for point in requested:
            guard(point, expected_cursor=None)
        start = resolved[0]
        last_screen = (start["screen_x"], start["screen_y"])
        sequence["pointer_move_attempted"] = True
        controller._send_move(*last_screen)
        sequence["last_window_point"] = {"x": requested[0][0], "y": requested[0][1]}
        stage = "before_mouse_down"
        pause(settle_ms)
        if pre_input_validator is not None:
            verdict = pre_input_validator()
            if verdict is not None and verdict is not True:
                raise DragInputError("drag_pre_input_validator_rejected", stage=stage)
        start_visibility = guard(requested[0], expected_cursor=last_screen)
        for virtual_key in (0x01, 0x02, 0x04):
            if input_module.win32api.GetAsyncKeyState(virtual_key) & 0x8000:
                raise DragInputError("drag_mouse_button_already_down", stage=stage)
        primary_error = None
        with input_module._click_release_scope(controller, button) as release:
            try:
                sequence["input_attempted"] = True
                down_result = controller.mouse_down(button)
                sequence["button_down_sent"] = True
                stage = "dragging"
                pause(hold_ms)
                started = time.perf_counter()
                for x, y, fraction in samples:
                    pause(max(0.0, (started + duration_ms / 1000 * fraction - time.perf_counter()) * 1000))
                    guard((x, y), expected_cursor=last_screen)
                    # The immutable original rectangle is valid only after guard.
                    last_screen = (boundary[2] + x, boundary[3] + y)
                    controller._send_move(*last_screen)
                    sequence["completed_moves"] += 1
                    sequence["last_window_point"] = {"x": x, "y": y}
                stage = "before_mouse_up"
                guard(requested[-1], expected_cursor=last_screen)
            except BaseException as error:
                primary_error = error
                raise
            finally:
                # Only this scope's attempted down can bypass revoked input gates
                # for the matching one-shot release. No move or new press can.
                release["releasing"] = True
                sequence["release_attempted"] = True
                try:
                    up_result = controller.mouse_up(button)
                    sequence["released"] = True
                except BaseException as release_error:
                    sequence["release_error"] = type(release_error).__name__
                    if primary_error is None:
                        raise DragInputError("drag_mouse_release_failed", stage="release") from release_error
                    primary_error.add_note("Mouse button release also failed; drag outcome unknown")
        cursor_after = tuple(input_module.win32api.GetCursorPos())
        return {"dragged": True, "input_backend": "SendInput", "button": button,
                "window_handle": boundary[0], "window_title": getattr(bound, "title", None),
                "points": [{"x": x, "y": y} for x, y in requested],
                "duration_ms": duration_ms, "settle_ms": settle_ms, "hold_ms": hold_ms,
                "cursor_before": {"x": cursor_before[0], "y": cursor_before[1]},
                "cursor_after": {"x": cursor_after[0], "y": cursor_after[1]},
                "dispatch_elapsed_ms": round((time.perf_counter() - dispatch_started) * 1000, 3),
                "point_visibility": start_visibility, "down": down_result, "up": up_result,
                "drag_sequence": dict(sequence)}
    except BaseException as error:
        try:
            error.drag_sequence = dict(sequence)
            error.button_down_attempted = sequence["input_attempted"]
        except Exception:
            pass
        raise
