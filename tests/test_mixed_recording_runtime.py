from copy import deepcopy
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from threading import get_ident

from PIL import Image
import pytest

from app.core.function_recording_terminal import settle_function_recordings
from app.core.json_snapshot import read_json_snapshot
from app.function_memory.recording_runtime import RecordingRuntime
from tests.test_function_memory_recording_runtime import Hook
from tests.test_recorded_click import IDENTITY, RECT, double_intent, setup_adapter


@pytest.fixture
def mixed(tmp_path, setup_adapter, monkeypatch):
    co, clock, _, controller, adapter, _ = setup_adapter
    hooks, calls = [], []
    value = {"color": "red", "visible": True}

    def record(**options):
        hook = Hook(**options)
        hooks.append(hook)
        return hook

    def capture(_self, **options):
        assert get_ident() == co._owner.thread_id
        assert options["save_image"] is options["focus_window"] is False
        calls.append(clock())
        rect = [getattr(co.bound.rect, name) for name in ("left", "top", "right", "bottom")]
        width, height = rect[2]-rect[0], rect[3]-rect[1]
        options["_on_pixels"](Image.new("RGB", (width, height), value["color"]))
        return {"capture_id": f"frame-{len(calls)}", "image_size": {"width": width, "height": height},
                "window_rect": rect, "capture_visibility": {"masked": not value["visible"]}}

    monkeypatch.setattr("app.function_memory.studio_shortcuts.read_window_identity",
                        lambda: IDENTITY if value["visible"] else None)
    monkeypatch.setattr("app.core.screenshot.ScreenshotService.capture_window", capture)
    engine = RecordingRuntime(tmp_path, co, hook_factory=lambda **_: pytest.fail("legacy hook selected"),
        mixed_hook_factory=record, input_authorized=lambda: True, idle=lambda: True, adapter=adapter, clock=clock)
    engine.handle({"action": "start", "click_kind": "auto", "recording_id": "lesson"})
    yield engine, hooks[0], clock, controller, value, calls
    hooks[0].fail_close = False
    engine.close()


def event(eid, kind, start, end, **fields):
    return {"event_id": eid, "window_identity": IDENTITY, "window_rect": RECT, "occurred_at": start,
            "finished_at": end, "action": {"kind": kind, **fields}}


def test_mixed_ordered_receipts_have_real_pre_post_pngs_and_zero_runtime_inputs(mixed):
    engine, hook, clock, controller, value, _ = mixed
    engine.tick()   # original screen from before the physical clicks
    clock.now = 10.2
    gesture = double_intent(clock, "original-double")
    gesture.update(window_rect=RECT, finished_at=clock.now)
    hook.options["on_event"](gesture)
    value["color"] = "blue"
    first = engine.tick()["events"][0]
    assert not first["finalized"] and first["before"]["capture_id"] == "frame-1"
    assert first["physical_clicks"] == gesture["physical_clicks"]
    clock.now = 10.34
    engine.tick()
    clock.now = 10.55
    hook.options["on_event"](event("original-drag", "drag", 10.5, 10.55, **{"from": [2, 4], "to": [8, 4]}))
    engine.tick()
    final = engine.close()
    a, b = final["events"]
    assert final["queue_size"] == 0 and not final["owns_input"] and not final["settlement_pending"]
    assert [row["event_id"] for row in final["events"]] == ["original-double", "original-drag"]
    assert a["finalized"] and a["observation_settled"] is True and a["after"]["capture_id"] == "frame-3"
    assert a["stability_witness"]["capture_id"] == "frame-2"
    assert a["before"]["sha256"] != a["after"]["sha256"]
    for role in ("before", "after", "stability_witness"):
        frame = a[role]
        raw = Path(frame["image_path"]).read_bytes()
        assert sha256(raw).hexdigest() == frame["sha256"] and Image.open(BytesIO(raw)).size == (80, 60)
    assert b["action"]["kind"] == "drag" and b["finalized"] and b["observation_settled"] is None
    for row in (a, b):
        assert row["status"] == "observed" and row["action_executed"] is row["original_dispatch"] is None
        assert row["dispatch_attempted"] is False and row["task_effect_verified"] is None
        assert row == read_json_snapshot(engine.session / "function-recordings/lesson/events" / (row["event_id"] + ".json"))
    assert not controller.calls


def test_rapid_and_late_gestures_cannot_borrow_frames_across_boundaries(mixed):
    engine, hook, clock, controller, _, _ = mixed
    offer = hook.options["on_event"]
    engine.tick()
    clock.now = 10.15
    offer(event("one", "click", 10.05, 10.06, click_kind="right", position=[3, 2]))
    engine.tick()  # acquired after both actions; not valid for the first
    clock.now = 10.18
    offer(event("two", "scroll", 10.07, 10.08, axis="vertical", delta=120))
    engine.tick()
    a, b = engine.close()["events"]
    assert a["before"]["status"] == "referenced" and a["after"]["status"] == "missing"
    assert b["before"]["status"] == "missing" and b["after"]["capture_id"] == "frame-2"
    assert not controller.calls


def test_foreground_boundaries_cut_visual_intervals_without_teaching_the_workbench(mixed):
    engine, hook, clock, _, _, _ = mixed
    offer = hook.options["on_event"]
    engine.tick()
    clock.now = 10.14
    offer(event("first", "press_key", 10.02, 10.03, key="Enter"))
    offer({"observation_boundary": "left_target", "occurred_at": 10.05})
    engine.tick()
    clock.now = 10.20
    offer({"observation_boundary": "returned_to_target", "occurred_at": 10.18})
    offer(event("second", "press_key", 10.19, 10.19, key="Tab"))
    engine.tick()
    a, b = engine.close()["events"]
    assert a["before"]["capture_id"] == "frame-1" and a["after"]["status"] == "missing"
    assert b["before"]["status"] == "missing"


def test_temporary_capture_visibility_failure_cuts_pre_and_post_evidence(mixed):
    engine, hook, clock, _, value, _ = mixed
    engine.tick()
    value["visible"] = False
    clock.now = 10.13
    engine.tick()
    hook.options["on_event"](event("at-gap", "press_key", 10.14, 10.14, key="Tab"))
    clock.now = 10.26
    engine.tick()
    value["visible"] = True
    clock.now = 10.39
    engine.tick()
    clock.now = 10.52
    engine.tick()
    row = engine.close()["events"][0]
    assert row["before"]["status"] == row["after"]["status"] == "missing"
    assert row["observation_settled"] is None


def test_same_instance_after_resize_uses_only_new_geometry_and_resumes(mixed):
    engine, hook, clock, controller, _, _ = mixed
    offer = hook.options["on_event"]
    engine.tick()
    offer(event("before-move", "press_key", 10.02, 10.03, key="Enter"))
    engine.adapter.co.bound.rect.right += 16
    moved = [100, 200, 196, 260]
    clock.now = 10.14
    engine.tick()
    clock.now = 10.28
    engine.tick()
    action = event("after-move", "click", 10.30, 10.31, click_kind="right", position=[22, 13])
    action["window_rect"] = moved
    offer(action)
    clock.now = 10.41
    engine.tick()
    a, b = engine.handle({"action": "pause"})["events"]
    assert a["before"]["window_rect"] == RECT and a["after"]["status"] == "missing"
    assert b["before"]["capture_id"] == "frame-3" and b["before"]["window_rect"] == b["after"]["window_rect"] == moved
    assert b["before"]["image_size"] == {"width": 96, "height": 60}
    assert engine.handle({"action": "resume"})["state"] == "recording" and not controller.calls
    engine.handle({"action": "pause"})
    engine.adapter.co.fact["process_create_time"] += 1
    with pytest.raises(ValueError, match="target_changed"):
        engine.handle({"action": "resume"})


def test_text_and_foreign_window_markers_are_content_free_and_never_dispatch(mixed):
    engine, hook, clock, controller, value, calls = mixed
    value["visible"] = False
    engine.tick()
    emit = hook.options["on_event"]
    emit(event("text", "text_input", 10, 10.2, method="paste", value="private contents"))
    marker = event("boundary", "window_change", 10.21, 10.21, direction="left_target")
    marker["window_identity"] = {**IDENTITY, "handle": 8}
    emit(marker)
    clock.now = 10.22
    first, second = engine.handle({"action": "pause"})["events"]
    assert not calls and "private contents" not in repr(first)
    assert first["action"] == {"kind": "text_input", "method": "paste", "value_source": "parameter", "commit_status": "unverified"}
    assert all(row[role]["status"] == "missing" for row in [first, second] for role in ("before", "after"))
    assert not emit(event("late", "unknown", 10.22, 10.22)) and not controller.calls
    assert second["native_identity"] is None
    with pytest.raises(ValueError, match="mode_change"):
        engine.handle({"action": "resume", "click_kind": "single"})
    assert engine.handle({"action": "resume"})["click_kind"] == "auto"
    assert emit(event("resumed", "press_key", clock(), clock(), key="Enter"))
    assert engine.close()["events"][-1]["before"]["status"] == "missing"


def test_shutdown_flushes_hook_before_draining_and_original_catalog_must_match(mixed):
    engine, hook, clock, controller, _, _ = mixed
    close = hook.close
    def flush():
        if hook.state == "recording":
            hook.options["on_event"](event("flush", "unknown", clock(), clock(), reason="stopped_during_gesture"))
        close()
    hook.close = flush
    stopped = engine.close()
    row = stopped["events"][0]
    values = {"report.json": {"function_recording": stopped}, "function-recordings/lesson/state.json": stopped,
              "function-recordings/lesson/events/flush.json": row}
    command = {"c": {"kind": "function_recording", "request": {"action": "start", "click_kind": "auto", "recording_id": "lesson"}}}
    fact = settle_function_recordings(values, command)["lesson"]["events"]["flush"]
    assert fact == {"action_executed": None, "terminal_status": "observed", "runtime_input_dispatched": False}
    with pytest.raises(ValueError, match="start_binding_missing"):
        settle_function_recordings(values, {"c": {**command["c"], "request": {"action": "start", "recording_id": "lesson"}}})
    forged = deepcopy(row)
    forged["dispatch_attempted"] = True
    with pytest.raises(ValueError, match="unsettled"):
        settle_function_recordings({**values, "function-recordings/lesson/events/flush.json": forged}, command)
    assert not controller.calls


def test_native_indicator_only_when_injected_tracks_original_steps_and_failed_cleanup(mixed):
    engine, _, clock, _, _, _ = mixed
    assert engine.status()["recording_indicator"] == "inactive"
    engine.close()
    indicators = []
    class Indicator:
        def __init__(self, snapshot):
            self.snapshot, self.fail = snapshot, False
            indicators.append(self)
        def start(self):
            return True
        def close(self):
            if self.fail:
                raise OSError("destroy pending")
    engine._indicator_factory = Indicator
    assert engine.handle({"action": "start", "recording_id": "with-hud", "click_kind": "auto"})["recording_indicator"] == "visible"
    assert indicators[0].snapshot() == {"application": "records", "steps": 0, "ui_language": "zh-CN"}
    engine._hook.options["on_event"](event("one", "scroll", clock(), clock(), delta=120))
    engine.tick()
    assert indicators[0].snapshot()["steps"] == 1
    assert engine.handle({"action": "pause"})["recording_indicator"] == "inactive"
    assert engine.handle({"action": "resume"})["recording_indicator"] == "visible"
    indicators[-1].fail = True
    with pytest.raises(RuntimeError, match="cleanup_pending"):
        engine.close()
    assert engine.status()["owns_input"] and engine.status()["state"] == "cleanup_pending"
    indicators[-1].fail = False
    assert engine.close()["recording_indicator"] == "inactive"


def test_hud_capture_exemption_needs_registered_hwnd_matching_class_and_actual_affinity(monkeypatch):
    from ctypes import byref
    from ctypes.wintypes import DWORD
    from types import SimpleNamespace
    import app.runtime_status_overlay as overlays
    trusted = "AgentGuiStatus_fixture"
    affinity = {"value": 0x11}
    def read(hwnd, pointer):
        pointer._obj.value = affinity["value"]
        return True
    backend = SimpleNamespace(hwnd=123, _class=trusted, user=SimpleNamespace(GetWindowDisplayAffinity=read),
                              ctypes=SimpleNamespace(byref=byref), wt=SimpleNamespace(DWORD=DWORD))
    monkeypatch.setitem(overlays._EXCLUDED_WINDOWS, 123, backend)
    assert overlays.is_own_capture_excluded_window(123, trusted)
    assert not overlays.is_own_capture_excluded_window(124, trusted)
    assert not overlays.is_own_capture_excluded_window(123, trusted + "_other")
    affinity["value"] = 1
    assert not overlays.is_own_capture_excluded_window(123, trusted)


def test_indicator_bilingual_card_renders_offscreen_and_uses_process_basename_only():
    from app.function_memory.recording_indicator import indicator_label, render_indicator
    assert indicator_label(r"C:\Office\EXCEL.EXE") == "Excel"
    a = render_indicator({"application": "Excel", "steps": 1})
    b = render_indicator({"application": "Excel", "steps": 2})
    assert a.mode == "RGBA" and a.size == (330, 63) and a.tobytes() != b.tobytes()
