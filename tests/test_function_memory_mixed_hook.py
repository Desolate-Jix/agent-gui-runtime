"""Target-window observation with simulated physical events and native drivers."""
import ctypes
from threading import Event
from types import SimpleNamespace

import pytest

from app.function_memory.mixed_gestures import MixedGestures
from app.function_memory.mixed_hook import WindowsMixedHook, _KeyboardEvent, _MixedDriver, key_activity
from app.function_memory.recording import _double_click_physical
from app.core.editing_keys import EDITING_KEY_CHORDS


IDENTITY = {"handle": 12, "process_id": 34, "process_create_time": 56.0}
RECT = [-60, 15, 205, 250]
TARGET = {"window_identity": IDENTITY, "window_rect": RECT, "receiver": 27}


def machine():
    rows = []
    core = MixedGestures(IDENTITY, RECT, rows.append, lambda *_: None, clock=lambda: 100)
    core.start()
    return core, rows


def mouse(core, kind, ms, x=0, y=100, *, context=TARGET, **options):
    core.mouse(kind, context, x, y, now=ms / 1000, stamp=ms & 0xffffffff, **options)


def click(core, ms, x=0, *, button="left", context=TARGET, modifiers=()):
    mouse(core, button + "_down", ms, x, context=context, modifiers=modifiers)
    mouse(core, button + "_up", ms + 20, x, context=context, modifiers=modifiers)


def test_mixed_sequence_without_a_mode_or_replayed_mouse():
    core, rows = machine()
    click(core, 100)
    mouse(core, "left_down", 160, 30)
    mouse(core, "move", 170, 55)
    mouse(core, "left_up", 200, 30)  # Drag came back to its starting position.
    click(core, 260)
    click(core, 350, 1)
    core.key(TARGET, *key_activity(0x41, ()), .380)
    core.key(TARGET, *key_activity(0xe5, ()), .390)
    core.key(TARGET, *key_activity(0x0d, ()), .400)
    mouse(core, "wheel", 500, delta=120)
    mouse(core, "wheel", 600, delta=120)
    click(core, 800, button="right")
    core.key(TARGET, *key_activity(0x53, ("Ctrl",)), .9)
    core.close()
    assert [row["action"]["kind"] for row in rows] == [
        "click", "drag", "click", "text_input", "press_key", "scroll", "click", "press_key"]
    assert rows[0]["action"] == {"kind": "click", "click_kind": "single", "position": [60, 85]}
    assert rows[1]["action"]["from"] == rows[1]["action"]["to"] == [90, 85]
    assert _double_click_physical(rows[2])[0][1]["down_at"] == .35
    assert rows[3]["action"] == {"kind": "text_input", "method": "typing", "value_source": "parameter", "commit_status": "unverified"}
    assert rows[3]["occurred_at"] == .38 and rows[3]["finished_at"] == .39
    assert rows[4]["action"]["key"] == "Enter"
    assert rows[5]["action"]["delta"] == 240
    assert rows[6]["action"]["click_kind"] == "right"
    assert rows[7]["action"]["key"] == "Ctrl+S"
    assert len(set(row["event_id"] for row in rows)) == len(rows)
    assert all(a["finished_at"] <= b["occurred_at"] for a, b in zip(rows, rows[1:]))
    assert core.snapshot()["passive"] and not core.snapshot()["swallowed_down_pending_up"]


@pytest.mark.parametrize("offset,mods,receiver,expected", [
    (1, (), 27, ["double"]), (2, (), 27, ["single", "single"]),
    (1, ("Shift",), 27, ["single", "single"]), (1, (), 28, ["single", "single"]),
])
def test_double_requires_native_time_rectangle_receiver_and_plain_click(offset, mods, receiver, expected):
    core, rows = machine()
    click(core, 0xfffffff0)
    click(core, 0x1000000a0, offset, context={**TARGET, "receiver": receiver}, modifiers=mods)
    core.close()
    assert [r["action"]["click_kind"] for r in rows] == expected
    if expected == ["double"]:
        assert _double_click_physical(rows[0])[0][0]["native_down_time_ms"] == 0xfffffff0
    if mods:
        assert rows[-1]["action"]["modifiers"] == ["Shift"]


def test_holds_single_during_possible_double_then_flushes_on_idle_pause_or_stop():
    core, rows = machine()
    click(core, 1000)
    core.tick(1.4)
    assert rows == []
    core.tick(1.6)
    assert rows[0]["occurred_at"] == 1 and rows[0]["finished_at"] == 1.02
    click(core, 2000)
    core.pause()
    click(core, 2100)
    core.resume()
    mouse(core, "right_down", 2500)
    core.close()
    assert [row["action"].get("click_kind", row["action"].get("reason")) for row in rows] == [
        "single", "single", "stopped_during_gesture"]
    core.close()
    assert len(rows) == 3


def test_owned_dialog_and_leaving_scope_retain_order_and_only_target_identities():
    core, rows = machine()
    mouse(core, "left_down", 1, context=None)  # Starting on the recorder itself.
    click(core, 7)
    popup = {**TARGET, "receiver": 28, "window_identity": {**IDENTITY, "handle": 14}}
    click(core, 40, context=popup)
    core.focus(False, .1)
    core.focus(False, .2)
    mouse(core, "wheel", 250, context=None, delta=120)
    click(core, 300)
    core.close()
    assert [(r["action"]["kind"], r["window_identity"]["handle"]) for r in rows if "action" in r] == [
        ("click", 12), ("window_change", 14), ("click", 14),
        ("window_change", 12), ("click", 12)]
    assert [r["observation_boundary"] for r in rows if "observation_boundary" in r] == [
        "left_target", "returned_to_target", "left_target", "returned_to_target"]


def test_focus_excursion_and_stopping_via_workbench_or_hotkey_never_manufacture_a_step():
    core, rows = machine()
    click(core, 100)
    core.focus(False, .15)  # Read a notification without interacting with it.
    core.focus(True, .22)
    click(core, 250)  # Despite native timing and position, not a double.
    core.modifier(TARGET, "Ctrl", True, (), .28)
    core.modifier(TARGET, "Alt", True, ("Ctrl",), .3)
    assert key_activity(0x77, ("Ctrl", "Alt")) is None
    core.modifier(TARGET, "Alt", False, ("Ctrl",), .31)
    core.modifier(TARGET, "Ctrl", False, (), .32)
    click(core, 340, context=None)  # Workbench Stop is outside the target.
    core.close()
    assert [r["action"]["click_kind"] for r in rows if "action" in r] == ["single", "single"]
    assert [r["occurred_at"] for r in rows if r.get("observation_boundary") in (
        "left_target", "returned_to_target")] == [.15, .22, .34]
    assert [r["occurred_at"] for r in rows if r.get("observation_boundary") == "modifier_started"] == [.28, .3]
    assert core.snapshot()["offered_intents"] == 2


def test_lone_alt_is_visible_and_modifier_held_mid_gesture_prevents_plain_reuse():
    core, rows = machine()
    core.modifier(TARGET, "Alt", True, (), .08)
    core.modifier(TARGET, "Alt", False, ("Alt",), .12)
    mouse(core, "left_down", 180)
    core.modifier(TARGET, "Shift", True, (), .20)
    core.modifier(TARGET, "Shift", False, (), .21)
    mouse(core, "left_up", 230)
    core.close()
    actions = [row["action"] for row in rows if "action" in row]
    assert actions[0] == {"kind": "press_key", "key": "Alt"}
    assert actions[1] == {"kind": "click", "click_kind": "single", "position": [60, 85], "modifiers": ["Shift"]}
    assert [r["occurred_at"] for r in rows if r.get("observation_boundary") == "modifier_started"] == [.08]


def test_ambiguous_or_incomplete_inputs_do_not_turn_into_plain_clicks():
    core, rows = machine()
    mouse(core, "left_down", 20)
    mouse(core, "left_up", 40, context={**TARGET, "receiver": 1200})
    mouse(core, "left_down", 100)
    mouse(core, "left_up", 900)
    click(core, 950, button="middle")
    click(core, 1000, -100)
    mouse(core, "right_down", 1500)
    core.key(TARGET, "press_key", "Tab", 1.6)
    core.close()
    assert [r["action"].get("reason", r["action"]["kind"]) for r in rows] == [
        "pointer_target_changed", "long_press", "other_mouse_button", "outside_capture_surface",
        "key_during_pointer_gesture", "press_key"]


@pytest.mark.parametrize("vk,mods,expected", [
    (0x5a, (), ("text_input", "typing")), (0xe5, (), ("text_input", "typing")),
    (0xe7, (), ("text_input", "typing")), (0x56, ("Ctrl",), ("text_input", "paste")),
    (0x2d, ("Shift",), ("text_input", "paste")), (0x0d, ("Alt",), ("press_key", "Alt+Enter")),
    (0x77, ("Ctrl", "Alt"), None), (0xa1, (), None), (0x42, ("Ctrl",), ("unknown", "other_shortcut")),
])
def test_keyboard_only_reports_named_actions_or_value_placeholders(vk, mods, expected):
    assert key_activity(vk, mods) == expected


def test_all_supported_runtime_editing_chords_have_observation_names():
    for expected, keys in EDITING_KEY_CHORDS.items():
        modifiers = tuple({0x10: "Shift", 0x11: "Ctrl"}[key] for key in keys[:-1])
        assert key_activity(keys[-1], modifiers) == ("press_key", expected)


def test_pastes_stay_separate_and_wheel_axis_direction_modifiers_are_preserved():
    core, rows = machine()
    core.key(TARGET, *key_activity(0x56, ("Ctrl",)), 1)
    core.key(TARGET, *key_activity(0x56, ("Ctrl",)), 1.2)
    mouse(core, "horizontal_wheel", 1400, delta=-120, modifiers=("Shift",))
    mouse(core, "horizontal_wheel", 1450, delta=120, modifiers=("Shift",))
    mouse(core, "wheel", 1500, delta=120)
    core.close()
    assert [r["action"]["method"] for r in rows[:2]] == ["paste", "paste"]
    assert [(r["action"]["axis"], r["action"]["delta"], r["action"].get("modifiers")) for r in rows[2:]] == [
        ("horizontal", -120, ["Shift"]), ("horizontal", 120, ["Shift"]), ("vertical", 120, None)]


def test_broken_callback_suspends_observation_without_unwinding_or_losing_native_cleanup():
    problems = []
    def broken(event):
        raise ValueError("simulated failure")
    def note(reason, event):
        problems.append(reason)
        raise RuntimeError("simulated notification failure")
    core = MixedGestures(IDENTITY, RECT, broken, note)
    core.start()
    click(core, 100, button="right")
    assert problems == ["mixed_event_sink_failed"] and core.state == "paused"
    core.close()
    assert core.snapshot()["state"] == "stopped"


def test_native_callback_never_reads_keys_of_another_app_or_emits_injected_input():
    driver = object.__new__(_MixedDriver)
    driver.identity = IDENTITY
    driver.machine, rows = machine()
    driver._user = SimpleNamespace(GetForegroundWindow=lambda: 12)
    driver.clock = lambda: 0
    driver._alive = lambda: True
    driver._associated = lambda *args: False
    driver._key_message(None)  # A pointer dereference here would raise.
    driver._associated = lambda *args: True
    driver._modifiers = lambda: ()
    driver._context = lambda handle: TARGET
    driver._time = lambda stamp: stamp / 1000
    driver._key_message(ctypes.byref(_KeyboardEvent(0x0d, 0, 0x10, 1, 0)))
    assert rows == [{"observation_boundary": "left_target", "occurred_at": 0}]
    driver._key_message(ctypes.byref(_KeyboardEvent(0x0d, 0, 0, 5, 0)))
    assert [r["action"] for r in rows if "action" in r] == [{"kind": "press_key", "key": "Enter"}]


def test_constructor_registers_nothing_and_explicit_close_joins_fake_driver():
    stop, installed, removed = Event(), Event(), Event()
    class Driver:
        def __init__(self, handler):
            self.handler = handler
        def install(self):
            installed.set()
        def pump(self):
            assert stop.wait(3)
        def request_stop(self):
            stop.set()
        def uninstall(self):
            removed.set()
        def double_click_settings(self):
            return (400, 6, 8)
    hook = WindowsMixedHook(window_identity=IDENTITY, window_rect=RECT, on_event=lambda _: None,
                            on_interrupt=lambda *_: None, _driver_factory=Driver)
    assert not installed.is_set() and hook.snapshot()["state"] == "idle"
    assert hook.start()["native_thread_alive"] and installed.is_set()
    assert hook._machine.settings == {"time_ms": 400, "width_px": 6, "height_px": 8}
    assert hook.pause()["state"] == "paused"
    assert hook.resume()["state"] == "recording"
    assert hook.close()["cleanup_verified"] and removed.is_set()


def test_native_tick_wrap_resolves_nearby_and_slightly_future_events():
    driver = object.__new__(_MixedDriver)
    driver._kernel = SimpleNamespace(GetTickCount64=lambda: 0x100000020)
    driver._tick_origin, driver._clock_origin = 0x100000020, 10
    assert driver._time(0xfffffff0) == pytest.approx(9.952)
    assert driver._time(0x25) == pytest.approx(10.005)
