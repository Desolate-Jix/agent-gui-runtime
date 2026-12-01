"""No global hotkey, desktop input or real application is started by these tests."""
from copy import deepcopy

import pytest

from app.function_memory import studio_shortcuts as shortcuts
from tests.test_function_memory_authoring import original
from tests.test_function_memory_demonstration import demonstration
from tests.test_function_studio_retake import action, scene


PAIR = {"handle": 11, "process_id": 22}
EXCEL = {**PAIR, "process_create_time": 123.0}
OTHER = {"handle": 31, "process_id": 32, "process_create_time": 300.0}


class Listener:
    def __init__(self, callback):
        self.callback, self.closed = callback, False

    def start(self):
        pass

    def close(self):
        self.closed = True


@pytest.fixture
def desktop(scene, monkeypatch):
    studio, host, *_ = scene
    env = {"foreground": EXCEL, "target": PAIR, "inventory": [PAIR]}
    monkeypatch.setattr(shortcuts, "WindowsRecordingHotkey", Listener)
    monkeypatch.setattr(shortcuts, "read_window_identity", lambda handle=None:
                        EXCEL if handle == EXCEL["handle"] else env["foreground"])
    status, submit = host.status, host.submit
    monkeypatch.setattr(host, "status", lambda: {**status(), "target": env["target"]})

    def handle(request_id, cmd):
        if cmd["kind"] not in ("discover", "select"):
            return submit(request_id, cmd)
        host.commands.append((request_id, deepcopy(cmd)))
        if cmd["kind"] == "discover":
            result = {"running_windows": env["inventory"]}
        else:
            assert cmd["expected_window_identity"] == EXCEL
            env["target"] = PAIR
            result = {"status": "bound_foreground", "window": PAIR}
        receipt = {"status": "returned", "result": result}
        host.responses[request_id] = receipt
        return receipt
    monkeypatch.setattr(host, "submit", handle)
    return studio, host, env


def arm(studio, target=PAIR):
    state = action(studio, "arm_recording_shortcut", click_kind="single", target=target)
    assert state["recording_shortcut"]["armed"]
    assert "disarm_recording_shortcut" in state["actions"] and "arm_recording_shortcut" not in state["actions"]
    return studio._recording_shortcut.registration


@pytest.mark.parametrize("auto", [False, True])
def test_only_armed_key_starts_once_then_stops_original_and_generates_teaching(desktop, auto):
    studio, host, env = desktop
    if auto:
        env["target"] = None
    key = arm(studio, env["target"])
    assert not host.commands
    key.callback(EXCEL)
    expected = ["discover", "select"] if auto else []
    assert [c["kind"] for _, c in host.commands] == expected + ["function_recording"]
    start = host.commands[-1][1]["request"]
    assert start["action"] == "start" and start["expected_window_identity"] == EXCEL
    host.event("short-demo")
    env["foreground"] = OTHER
    key.callback(OTHER)  # An Office popup must not prevent stopping.
    key.callback(EXCEL)  # An already released registration cannot start again.
    state = studio.state()
    assert [c["request"]["action"] for _, c in host.commands if c["kind"] == "function_recording"] == ["start", "stop"]
    assert state["recording"]["state"] == "stopped" and not state["recording_shortcut"]["armed"] and key.closed
    assert any(r.get("source", {}).get("event_id") == "short-demo" and "teaching" in r for r in state["draft"]["steps"])


def test_wrong_foreground_recycled_window_and_changed_draft_cannot_dispatch(desktop):
    studio, host, env = desktop
    original = arm(studio)
    for foreground in (None, OTHER, {**EXCEL, "process_create_time": 999}):
        original.callback(foreground)
    assert not host.commands
    action(studio, "new_draft", title="另一件事", goal="区分草稿")
    original.callback(EXCEL)
    assert original.closed and not host.commands
    key = arm(studio)
    env["target"] = {"handle": 31, "process_id": 32}
    key.callback(EXCEL)
    assert key.closed and not host.commands


@pytest.mark.parametrize("inventory", [[], [PAIR, PAIR], [OTHER]])
def test_automatic_binding_requires_unique_discovered_window(desktop, inventory):
    studio, host, env = desktop
    env.update(target=None, inventory=inventory)
    key = arm(studio, None)
    key.callback(EXCEL)
    assert [c["kind"] for _, c in host.commands] == ["discover"] and key.closed


def test_pending_or_unknown_original_is_never_resubmitted(desktop, monkeypatch):
    studio, host, env = desktop
    env["target"] = None
    key = arm(studio, None)
    monkeypatch.setattr(host, "result", lambda request_id: {"status": "result_unknown"})
    key.callback(EXCEL)
    key.callback(EXCEL)
    assert [c["kind"] for _, c in host.commands] == ["discover"] and key.closed


def test_original_start_pending_is_not_dispatched_twice(desktop):
    studio, host, env = desktop
    key = arm(studio)
    host.delayed = True
    key.callback(EXCEL)
    key.callback(EXCEL)
    assert [c["request"]["action"] for _, c in host.commands] == ["start"]
    host.delayed = False
    key.callback(EXCEL)
    assert [c["request"]["action"] for _, c in host.commands] == ["start", "stop"]


def test_changed_target_stale_draft_missing_permission_and_shortcut_conflict(desktop, monkeypatch):
    studio, host, _ = desktop
    with pytest.raises(ValueError, match="窗口"):
        arm(studio, target=OTHER)
    with pytest.raises(ValueError, match="draft_edit_conflict"):
        action(studio, "arm_recording_shortcut", draft_edit_token="old", click_kind="single", target=PAIR)
    host.allow_local_input = False
    assert "arm_recording_shortcut" not in studio.state()["actions"]
    host.allow_local_input = True
    def busy(self):
        raise ValueError("快捷键被占用")
    monkeypatch.setattr(Listener, "start", busy)
    with pytest.raises(ValueError, match="占用"):
        arm(studio)
    assert not studio.state()["recording_shortcut"]["armed"] and not host.commands


def test_prepare_again_follows_this_press_even_after_an_old_window_is_bound(desktop):
    studio, host, env = desktop
    env["target"] = shortcuts.window_pair(OTHER)
    key = arm(studio, None)
    key.callback(EXCEL)
    assert [c["kind"] for _, c in host.commands] == ["discover", "select", "function_recording"]
    assert host.commands[-1][1]["request"]["expected_window_identity"] == EXCEL


def test_new_target_selected_by_another_caller_after_arming_cancels(desktop):
    studio, host, env = desktop
    key = arm(studio, None)
    env["target"] = shortcuts.window_pair(OTHER)
    key.callback(EXCEL)
    assert key.closed and not host.commands


def test_original_pending_window_selection_completes_once_without_browser_polling(desktop, monkeypatch):
    studio, host, env = desktop
    env["target"] = None
    key = arm(studio, None)
    result = host.result
    reads = {}
    def delayed(request_id):
        reads[request_id] = reads.get(request_id, 0) + 1
        if reads[request_id] == 1:
            return {"status": "pending"}
        return result(request_id)
    monkeypatch.setattr(host, "result", delayed)
    key.callback(EXCEL)
    assert [c["kind"] for _, c in host.commands] == ["discover", "select", "function_recording"]
    assert [reads[rid] for rid, c in host.commands[:2]] == [2, 2]


def test_cancel_while_active_control_waits_prevents_late_start(desktop, monkeypatch):
    studio, host, env = desktop
    env["target"] = None
    key = arm(studio, None)
    original_result = host.result
    def cancelled(request_id):
        result = original_result(request_id)
        studio.action({"action": "disarm_recording_shortcut"})
        return result
    monkeypatch.setattr(host, "result", cancelled)
    key.callback(EXCEL)
    assert key.closed and [c["kind"] for _, c in host.commands] == ["discover"]


def test_selection_receipt_can_precede_host_target_report_without_reselection(desktop, monkeypatch):
    studio, host, env = desktop
    env["target"] = None
    key = arm(studio, None)
    original = host.status
    remaining = [None, None]
    def lagging():
        value = original()
        if env["target"] == PAIR and remaining:
            value["target"] = remaining.pop()
        return value
    monkeypatch.setattr(host, "status", lagging)
    key.callback(EXCEL)
    assert not remaining
    assert [c["kind"] for _, c in host.commands] == ["discover", "select", "function_recording"]


def test_started_recording_keeps_stop_shortcut_when_status_lags_receipt(desktop, monkeypatch):
    studio, host, _ = desktop
    key = arm(studio)
    key.callback(EXCEL)
    original = host.status
    monkeypatch.setattr(host, "status", lambda: {**original(), "function_recording": {"state": "idle", "events": []}})
    assert studio.state()["recording_shortcut"]["armed"]
    monkeypatch.setattr(host, "status", original)
    key.callback(EXCEL)
    assert [c["request"]["action"] for _, c in host.commands] == ["start", "stop"]


@pytest.mark.parametrize("shared", [False, True])
def test_close_releases_registration_and_respects_session_owner(desktop, shared, monkeypatch):
    studio, host, _ = desktop
    closed = []
    studio._shared_session = shared
    monkeypatch.setattr(host, "close", lambda: closed.append(True), raising=False)
    key = arm(studio)
    studio.close()
    key.callback(EXCEL)
    assert key.closed and not host.commands and len(closed) == (0 if shared else 1)


def test_windows_hotkey_registers_only_nonrepeating_chord_and_unregisters_even_while_processing(monkeypatch):
    import ctypes
    from threading import Event
    from types import SimpleNamespace
    entered, released = Event(), Event()
    queue = [1, 1]
    events = []
    def register(hwnd, identifier, modifiers, key):
        events.append(("registered", hwnd, identifier, modifiers, key))
        return True
    def peek(pointer, *args):
        if queue:
            pointer._obj.wParam = queue.pop(0)
            return True
        return False
    def unregister(hwnd, identifier):
        events.append(("unregistered", hwnd, identifier))
        return True
    api = SimpleNamespace(RegisterHotKey=register, PeekMessageW=peek, UnregisterHotKey=unregister)
    monkeypatch.setattr(shortcuts, "WINDOWS", True)
    monkeypatch.setattr(ctypes, "WinDLL", lambda *a, **kw: api, raising=False)
    monkeypatch.setattr(shortcuts, "read_window_identity", lambda: EXCEL)
    def callback(window):
        events.append(("pressed", window))
        entered.set()
        released.wait(2)
    listener = shortcuts.WindowsRecordingHotkey(callback)
    try:
        listener.start()
        assert entered.wait(2)
        listener.close()
    finally:
        released.set()
    assert events == [("registered", None, 1, 0x4003, 0x77), ("pressed", EXCEL), ("unregistered", None, 1)]


def test_windows_conflict_is_reported_with_no_release_of_another_registration(monkeypatch):
    import ctypes
    from types import SimpleNamespace
    observed = []
    def reject(*args):
        return False
    def unexpected(*args):
        observed.append(args)
        return False
    fake = SimpleNamespace(RegisterHotKey=reject, PeekMessageW=unexpected, UnregisterHotKey=unexpected)
    monkeypatch.setattr(shortcuts, "WINDOWS", True)
    monkeypatch.setattr(ctypes, "WinDLL", lambda *a, **kw: fake, raising=False)
    key = shortcuts.WindowsRecordingHotkey(lambda _: observed.append("pressed"))
    with pytest.raises(ValueError, match="占用"):
        key.start()
    key.close()
    assert not observed
