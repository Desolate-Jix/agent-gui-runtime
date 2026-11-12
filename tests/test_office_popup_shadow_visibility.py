"""Excel gallery 边效窗使用真实失败现场的句柄、矩形和 Win32 样式。"""

from types import SimpleNamespace as NS

import pytest

from app.core import window_manager as module


MAIN, POPUP, CONTENT, SHADOW = 792062, 661110, 4855270, 333400


@pytest.fixture
def office_scene(monkeypatch):
    state = NS(
        foreground=POPUP, active=POPUP, popup_owner=MAIN,
        shadow_identity=(25012, 30760), popup_identity=(25012, 30760),
        style=0x9E000000, exstyle=0x08080028, enabled=False,
        shadow_rect=(536, 103, 558, 529), popup_rect=(546, 113, 830, 519),
        popup_visible=True, popup_valid=True, popup_iconic=False,
        shadow_class="MSO_BORDEREFFECT_WINDOW_CLASS", shadow_owner=SHADOW,
    )

    def ancestor(handle, flag):
        if flag == 2:
            return POPUP if handle == CONTENT else handle
        return {POPUP: state.popup_owner, CONTENT: state.popup_owner,
                SHADOW: state.shadow_owner}.get(handle, handle)

    def rectangle(handle):
        return {MAIN: (0, 0, 2560, 1400), POPUP: state.popup_rect,
                CONTENT: state.popup_rect, SHADOW: state.shadow_rect}[handle]

    gui = NS(
        GetAncestor=ancestor, GetForegroundWindow=lambda: state.foreground,
        IsWindow=lambda handle: state.popup_valid if handle == POPUP else True,
        IsWindowVisible=lambda handle: state.popup_visible if handle == POPUP else True,
        IsIconic=lambda handle: state.popup_iconic if handle == POPUP else False,
        GetClassName=lambda handle: state.shadow_class if handle == SHADOW else "Net UI Tool Window",
        GetWindowLong=lambda handle, field: state.style if field == -16 else state.exstyle,
        IsWindowEnabled=lambda handle: state.enabled if handle == SHADOW else True,
        GetWindowRect=rectangle, GetTopWindow=lambda _: SHADOW,
        GetWindow=lambda handle, _: {SHADOW: POPUP, POPUP: MAIN}.get(handle, 0),
        WindowFromPoint=lambda point: CONTENT, IsChild=lambda *_: False,
        GetWindowText=lambda _: "",
    )
    constants = NS(GA_ROOT=2, GA_ROOTOWNER=3, GW_HWNDNEXT=2, GWL_STYLE=-16, GWL_EXSTYLE=-20,
                   WS_POPUP=0x80000000, WS_DISABLED=0x08000000,
                   WS_EX_TRANSPARENT=0x20, WS_EX_LAYERED=0x80000,
                   WS_EX_NOACTIVATE=0x08000000, WS_EX_TOPMOST=0x8)
    processes = NS(GetWindowThreadProcessId=lambda handle:
                   state.shadow_identity if handle == SHADOW else
                   state.popup_identity if handle in (POPUP, CONTENT) else (25012, 30760))
    monkeypatch.setattr(module, "win32gui", gui)
    monkeypatch.setattr(module, "win32con", constants)
    monkeypatch.setattr(module, "win32process", processes)
    manager = module.WindowManager()
    monkeypatch.setattr(manager, "_ensure_windows_backend", lambda: None)
    monkeypatch.setattr(manager, "_is_dwm_cloaked", lambda _: False)
    monkeypatch.setattr(manager, "_get_process_id", lambda handle: processes.GetWindowThreadProcessId(handle)[1])
    monkeypatch.setattr(manager, "_get_process_name", lambda _: "EXCEL.EXE")
    monkeypatch.setattr(manager, "_capture_surface_rect", rectangle)
    monkeypatch.setattr(manager, "_read_gui_menu_state",
                        lambda _: {"flags": 0, "active": state.active, "menu_owner": 0})
    bound = module.BoundWindow(MAIN, "Excel", 30760, "EXCEL.EXE",
                               module.WindowRect(0, 0, 2560, 1400), False)
    return manager, bound, state, gui


def region(manager, bound):
    # 原候选矩形与阴影相交 2px，点击中心仍属于 gallery 的子窗口。
    return manager.validate_bound_region_visibility(
        bound=bound, bbox=(556, 145, 44, 43))


def test_recorded_office_shadow_preserves_capture_and_candidate_region(office_scene):
    manager, bound, _, _ = office_scene
    assert manager.get_owned_foreground_popup_handle(bound) == POPUP
    capture = manager.validate_bound_capture_visibility(bound=bound,
        rect={"left": 0, "top": 0, "width": 2560, "height": 1400}, allow_partial=True)
    assert capture["allowed"] and capture["reason"] == "capture_window_visible"
    assert "occluded_regions" not in capture
    assert region(manager, bound)["allowed"]
    point = manager.validate_bound_point_visibility(bound=bound, x=577, y=166,
                                                    expected_owned_popup_handle=POPUP)
    assert point["allowed"] and point["reason"] == "target_point_owned_by_bound_popup"
    assert not manager._is_owned_popup(SHADOW, MAIN)


@pytest.mark.parametrize("field,value", [
    ("shadow_identity", (25012, 999)),
    ("shadow_identity", (999, 30760)),
    ("popup_identity", (25012, 999)),
    ("popup_identity", (999, 30760)),
    ("popup_owner", 0),
    ("popup_owner", 12345),
    ("shadow_owner", 12345),
    ("foreground", MAIN),
    ("foreground", 0),
    ("active", MAIN),
    ("popup_visible", False),
    ("popup_valid", False),
    ("popup_iconic", True),
    ("enabled", True),
    ("style", 0x96000000),  # 没有 WS_DISABLED。
    ("exstyle", 0x08080008),  # 没有 WS_EX_TRANSPARENT。
    ("exstyle", 0x08000028),  # 没有 WS_EX_LAYERED。
    ("exstyle", 0x00080028),  # 没有 WS_EX_NOACTIVATE。
    ("exstyle", 0x08080020),  # 没有 WS_EX_TOPMOST。
    ("shadow_class", "AnotherWindow"),
    ("shadow_rect", (550, 140, 580, 190)),  # 弹窗内部可见区域。
    ("shadow_rect", (536, 103, 800, 529)),  # 覆盖中心，而非边带。
    ("shadow_rect", (536, 150, 558, 529)),  # 没有沿完整边缘延展。
])
def test_unproven_or_interactive_window_remains_an_occluder(office_scene, field, value):
    manager, bound, state, _ = office_scene
    setattr(state, field, value)
    assert not manager._is_owned_popup(SHADOW, MAIN, include_shadow=True)
    result = region(manager, bound)
    assert not result["allowed"] and result["reason"] == "target_region_occluded"
    assert result["occluding_window_handle"] == SHADOW


def test_adjacent_class_without_overlap_is_not_recognized_as_a_shadow(office_scene):
    manager, _, state, _ = office_scene
    state.shadow_rect = (500, 103, 530, 529)
    assert not manager._is_owned_popup(SHADOW, MAIN, include_shadow=True)


def test_unknown_style_query_preserves_occlusion(office_scene):
    manager, bound, _, gui = office_scene

    def unavailable(*_):
        raise OSError("style unavailable")

    gui.GetWindowLong = unavailable
    assert not region(manager, bound)["allowed"]


def test_shadow_is_never_promoted_to_an_input_popup(office_scene):
    manager, bound, _, gui = office_scene
    gui.WindowFromPoint = lambda _: SHADOW
    assert not manager.validate_bound_point_visibility(bound=bound, x=557, y=166,
        expected_owned_popup_handle=POPUP)["allowed"]
