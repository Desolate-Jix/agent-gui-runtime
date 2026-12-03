from __future__ import annotations

from types import SimpleNamespace

import pytest

import app.core.input_controller as input_module
from app.core.input_controller import InputController, TargetPointOccludedError, VK_A, VK_CONTROL, VK_V


def test_click_point_rejects_occluded_point_before_mouse_down(monkeypatch) -> None:
    controller = InputController()
    bound = SimpleNamespace(handle=7, title="Browser")
    events: list[str] = []
    evidence = {
        "allowed": False,
        "reason": "target_point_occluded",
        "hit_window": {"handle": 900, "title": "QQ notification"},
    }

    monkeypatch.setattr(controller, "_ensure_windows_input", lambda: None)
    monkeypatch.setattr(controller, "_require_bound_window", lambda: bound)
    monkeypatch.setattr(
        controller,
        "_resolve_window_and_screen_point",
        lambda **kwargs: {"window_x": 315, "window_y": 246, "screen_x": 307, "screen_y": 238},
    )
    monkeypatch.setattr(input_module.win32gui, "GetForegroundWindow", lambda: 7)
    monkeypatch.setattr(input_module.win32api, "GetCursorPos", lambda: (0, 0))
    monkeypatch.setattr(controller, "_focus_window", lambda handle: True)
    monkeypatch.setattr(controller, "_send_move", lambda x, y: events.append("move"))
    monkeypatch.setattr(input_module.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(
        input_module.window_manager,
        "validate_bound_point_visibility",
        lambda **kwargs: evidence,
    )
    monkeypatch.setattr(controller, "mouse_down", lambda button: events.append("mouse_down"))

    with pytest.raises(TargetPointOccludedError) as exc_info:
        controller.click_point(315, 246)

    assert exc_info.value.evidence == evidence
    assert events == ["move"]


def test_type_text_verifies_clipboard_before_paste_and_restores_after_settle(monkeypatch) -> None:
    from test_text_input_guard import prepared

    controller, _, events, _ = prepared(monkeypatch)
    monkeypatch.setattr(input_module.time, "sleep", lambda seconds: events.append(("sleep", seconds)))
    result = controller.type_text("list comprehension", x=70, y=80, click_before_typing=True, clear_existing=True)
    assert result["typed"] is True
    assert result["clipboard_verified_before_paste"] is True
    assert result["clipboard_verify_attempts"] == 1
    assert result["clipboard_paste_settle_ms"] == 150
    assert result["clipboard_restore_status"] == "restored"
    assert events.index("clipboard-verified") < events.index((VK_CONTROL, VK_A))
    assert events.index((VK_CONTROL, VK_V)) < events.index(("sleep", input_module.CLIPBOARD_PASTE_SETTLE_SECONDS))
    assert events[-1] == "clipboard-restored"


def test_type_text_fails_when_clipboard_write_verification_mismatches(monkeypatch) -> None:
    from test_text_input_guard import prepared

    controller, _, events, session = prepared(monkeypatch)

    def mismatch():
        raise RuntimeError("Clipboard write verification failed before paste")

    monkeypatch.setattr(session, "verify_current_text", mismatch)
    with pytest.raises(RuntimeError, match="Clipboard write verification failed before paste"):
        controller.type_text("list comprehension")
    assert (VK_CONTROL, VK_V) not in events
    assert events[-1] == "clipboard-restored"


def test_excel_grid_only_uses_keyboard_after_clean_snapshot_rejection(monkeypatch):
    from app.core.clipboard_transaction import ClipboardTransactionError
    from test_text_input_guard import prepared

    controller, bound, events, _ = prepared(monkeypatch)
    bound.process_name = "EXCEL.EXE"

    def reject(*args, **kwargs):
        raise ClipboardTransactionError("unsupported_format", "not_started")

    monkeypatch.setattr(controller, "_clipboard_text_transaction", reject)
    calls = []
    monkeypatch.setattr(controller, "_type_excel_grid_without_clipboard",
                        lambda text, *args: calls.append(text) or {"typed": True})
    text = "Band\tMean\r\n1–10\t=AVERAGE(A1:A2)"
    assert controller.type_text(text, x=70, y=80, click_before_typing=True)["typed"]
    assert calls == [text] and "click" not in events


@pytest.mark.parametrize("code,status,cleanup,appname,flags", [
    ("unsupported_format", "restore_failed", (), "EXCEL.EXE", {}),
    ("temporary_write_failed", "not_started", (), "EXCEL.EXE", {}),
    ("unsupported_format", "not_started", ("owner_release_failed",), "EXCEL.EXE", {}),
    ("unsupported_format", "not_started", (), "notepad.exe", {}),
    ("unsupported_format", "not_started", (), "EXCEL.EXE", {"submit": True}),
    ("unsupported_format", "not_started", (), "EXCEL.EXE", {"clear_existing": True}),
    ("unsupported_format", "not_started", (), "EXCEL.EXE", {"click_before_typing": False}),
])
def test_unqualified_clipboard_failures_never_dispatch_grid(monkeypatch, code, status, cleanup, appname, flags):
    from app.core.clipboard_transaction import ClipboardTransactionError
    from app.core.typing_dispatch import typing_dispatch_from_error
    from test_text_input_guard import prepared

    controller, bound, events, _ = prepared(monkeypatch)
    bound.process_name = appname
    failure = ClipboardTransactionError(code, status)
    failure.cleanup_errors = cleanup

    def reject(*args, **kwargs):
        raise failure

    monkeypatch.setattr(controller, "_clipboard_text_transaction", reject)
    opts = {"x": 70, "y": 80, "click_before_typing": True, **flags}
    with pytest.raises(ClipboardTransactionError) as thrown:
        controller.type_text("Header\tMean", **opts)
    assert typing_dispatch_from_error(thrown.value)["input_started"] is False
    assert "click" not in events


@pytest.mark.parametrize("failure", [None, "preflight", "typed_one_cell"])
def test_excel_grid_dispatch_preserves_the_clipboard_and_partial_receipt(monkeypatch, failure):
    from contextlib import nullcontext
    from types import SimpleNamespace
    from app.core import excel_grid_keyboard, unicode_keyboard
    from app.core.clipboard_transaction import ClipboardTransactionError
    from app.core.typing_dispatch import typing_dispatch_from_error
    from test_text_input_guard import prepared

    controller, bound, events, _ = prepared(monkeypatch)
    bound.process_name = "EXCEL.EXE"
    text = "Band\tMean"

    def reject(*args, **kwargs):
        events.append("snapshot rejected")
        raise ClipboardTransactionError("unsupported_format", "not_started")

    def write(type_cell, press, verify):
        verify()
        type_cell("Band")
        if failure:
            raise RuntimeError(failure)
        press("Tab")
        type_cell("Mean")
        return {"cells_verified": 2}

    def prepare(target, x, y, requested):
        assert target is bound and requested == text
        if failure == "preflight":
            raise RuntimeError(failure)
        return nullcontext(SimpleNamespace(write=write))

    monkeypatch.setattr(controller, "_clipboard_text_transaction", reject)
    monkeypatch.setattr(excel_grid_keyboard, "prepare_excel_grid", prepare)
    monkeypatch.setattr(unicode_keyboard, "send_unicode_text", lambda value, verify: events.append(value))
    if failure:
        with pytest.raises(RuntimeError, match=failure) as thrown:
            controller.type_text(text, x=70, y=80, click_before_typing=True)
        dispatch = typing_dispatch_from_error(thrown.value)
        assert thrown.value._type_text_backend == "SendInput+ExcelGrid"
        if failure == "preflight":
            assert dispatch["input_started"] is False and "click" not in events
        else:
            assert dispatch["text_dispatch"] == "started" and events.count("Band") == 1
    else:
        outcome = controller.type_text(text, x=70, y=80, click_before_typing=True)
        assert outcome["clipboard_restore_status"] == "untouched"
        assert outcome["typing_dispatch"]["text_dispatch"] == "completed"
        assert outcome["excel_grid"]["cells_verified"] == 2
    assert events.count("snapshot rejected") == 1 and (VK_CONTROL, VK_V) not in events


@pytest.mark.parametrize("focused", [True, False])
def test_excel_grid_follows_normal_click_focus_before_any_keyboard(monkeypatch, focused):
    from contextlib import nullcontext
    from types import SimpleNamespace
    from app.core import excel_grid_keyboard, input_controller as inputs
    from app.core.clipboard_transaction import ClipboardTransactionError
    from test_text_input_guard import prepared

    controller, bound, events, _ = prepared(monkeypatch)
    bound.process_name = "EXCEL.EXE"
    foreground = [99]
    monkeypatch.setattr(inputs.win32gui, "GetForegroundWindow", lambda: foreground[0])

    def reject(*args, **kwargs):
        raise ClipboardTransactionError("unsupported_format", "not_started")

    def click(x, y, *, pre_input_validator, **kwargs):
        if focused:
            foreground[0] = bound.handle
        pre_input_validator()
        events.append("mousedown")
        return {"clicked": True}

    def write(*args):
        events.append("keyboard")
        return {"cells_verified": 2}

    monkeypatch.setattr(controller, "_clipboard_text_transaction", reject)
    monkeypatch.setattr(controller, "click_point", click)
    monkeypatch.setattr(excel_grid_keyboard, "prepare_excel_grid",
                        lambda *args: nullcontext(SimpleNamespace(write=write)))
    if focused:
        result = controller.type_text("A\tB", x=70, y=80, click_before_typing=True)
        assert result["typed"] and events == ["mousedown", "keyboard"]
    else:
        with pytest.raises(RuntimeError, match="foreground"):
            controller.type_text("A\tB", x=70, y=80, click_before_typing=True)
        assert events == []


def test_backend_requires_complete_matching_excel_grid_readback():
    from app.agent.desktop_backend import _verified_text_transport

    result = {"input_backend": "SendInput+ExcelGrid", "clipboard_restore_status": "untouched",
              "clipboard_verified_before_paste": False,
              "excel_grid": {"typed": True, "clipboard_used": False, "grid_rows": 2, "grid_columns": 2,
                             "cells_verified": 4, "final_cell_verified": True},
              "typing_dispatch": {"schema": "typing_dispatch.v1", "focus_dispatch": "completed",
                                  "text_dispatch": "completed", "selection_dispatch": "not_started",
                                  "submit_dispatch": "not_started"}}
    text = "A\tB\r\nC\tD"
    assert _verified_text_transport(result, text, allow_excel_grid=True)
    assert not _verified_text_transport(result, text, allow_excel_grid=False)
    assert not _verified_text_transport(result, text + "\tE", allow_excel_grid=True)
    assert not _verified_text_transport({**result, "excel_grid": {}}, text, allow_excel_grid=True)
    result["typing_dispatch"]["text_dispatch"] = "started"
    assert not _verified_text_transport(result, text, allow_excel_grid=True)


def test_paste_image_can_target_current_focus_without_refocusing_bound_window(monkeypatch, tmp_path) -> None:
    controller = InputController()
    image_path = tmp_path / "overlay.png"
    image_path.write_bytes(b"fake image bytes")
    events: list[tuple[str, object]] = []

    monkeypatch.setattr(controller, "_ensure_windows_input", lambda: events.append(("ensure", None)))
    monkeypatch.setattr(
        controller,
        "_require_bound_window",
        lambda: (_ for _ in ()).throw(AssertionError("should not require a bound window")),
    )
    monkeypatch.setattr(
        controller,
        "_focus_window",
        lambda handle: (_ for _ in ()).throw(AssertionError("should not refocus a bound window")),
    )
    monkeypatch.setattr(controller, "_image_path_to_cf_dib", lambda path: events.append(("read_image", path)) or b"dib")
    monkeypatch.setattr(controller, "_set_clipboard_image_dib", lambda data: events.append(("set_image", data)))
    monkeypatch.setattr(controller, "_press_chord", lambda keys: events.append(("press_chord", tuple(keys))))
    monkeypatch.setattr(input_module.time, "sleep", lambda seconds: events.append(("sleep", seconds)))

    result = controller.paste_image(str(image_path), focus_bound_window=False, settle_ms=25)

    assert result["pasted"] is True
    assert result["focus_bound_window"] is False
    assert result["window_handle"] is None
    assert result["clipboard_format"] == "CF_DIB"
    assert result["clipboard_paste_settle_ms"] == 25
    assert events == [
        ("ensure", None),
        ("read_image", image_path),
        ("set_image", b"dib"),
        ("press_chord", (VK_CONTROL, VK_V)),
        ("sleep", 0.025),
    ]


def test_paste_image_can_restore_previous_text_clipboard(monkeypatch, tmp_path) -> None:
    controller = InputController()
    image_path = tmp_path / "overlay.png"
    image_path.write_bytes(b"fake image bytes")
    events: list[tuple[str, object]] = []

    monkeypatch.setattr(controller, "_ensure_windows_input", lambda: None)
    monkeypatch.setattr(controller, "_require_bound_window", lambda: SimpleNamespace(handle=9, title="ChatGPT"))
    monkeypatch.setattr(controller, "_focus_window", lambda handle: events.append(("focus", handle)) or True)
    monkeypatch.setattr(controller, "_get_clipboard_text", lambda: "previous text")
    monkeypatch.setattr(controller, "_image_path_to_cf_dib", lambda path: b"dib")
    monkeypatch.setattr(controller, "_set_clipboard_image_dib", lambda data: events.append(("set_image", data)))
    monkeypatch.setattr(controller, "_set_clipboard_text", lambda text: events.append(("set_text", text)))
    monkeypatch.setattr(controller, "_press_chord", lambda keys: events.append(("press_chord", tuple(keys))))
    monkeypatch.setattr(input_module.time, "sleep", lambda seconds: events.append(("sleep", seconds)))

    result = controller.paste_image(str(image_path), restore_clipboard_text=True)

    assert result["window_handle"] == 9
    assert result["restore_clipboard_text"] is True
    assert events == [
        ("focus", 9),
        ("set_image", b"dib"),
        ("press_chord", (VK_CONTROL, VK_V)),
        ("sleep", input_module.CLIPBOARD_PASTE_SETTLE_SECONDS),
        ("set_text", "previous text"),
    ]
