"""Offline Windows shortcut admission on the maintained recording/selection paths."""
from threading import get_ident
from types import SimpleNamespace

import pytest

from app.core import window_manager
from app.function_memory import studio_shortcuts
from app.instant_mcp import InstantCommand
from scripts.run_local_step_session import bind_recording_foreground, run_function_recording_control
from tests.test_function_memory_recording_runtime import runtime
from tests.test_recorded_click import IDENTITY, setup_adapter


def select_command(expected):
    return {"kind": "select", "handle": 7, "process_id": 11, "expected_window_identity": expected}


def start_command():
    return {"action": "start", "recording_id": "from-target", "expected_window_identity": IDENTITY}


@pytest.mark.parametrize("command", [
    select_command({"handle": 7, "process_id": 11}), select_command({**IDENTITY, "handle": True}),
    select_command({**IDENTITY, "process_id": 12}),
    {"kind": "maximize", "expected_window_identity": IDENTITY},
    {"kind": "function_recording", "request": {"action": "resume", "expected_window_identity": IDENTITY}},
    {"kind": "function_recording", "request": {**start_command(), "expected_window_identity": None}},
])
def test_foreground_pin_only_valid_for_matching_select_or_start(command):
    with pytest.raises(ValueError):
        InstantCommand.model_validate(command).command()


@pytest.mark.parametrize("problem", [None, "unlisted", "desktop", "old-birth", "foreground-switched", "pid-reused"])
def test_front_window_binding_uses_actual_visible_candidate_and_never_focuses(setup_adapter, monkeypatch, problem):
    co = setup_adapter[0]
    co.bound.title = "Settings"
    manager = window_manager.WindowManager()
    previous = SimpleNamespace(handle=5, process_id=9)
    manager._bound_window = previous
    co.manager = manager
    candidate = {"handle": 7, "process_id": 11, "title": "Settings"}
    if problem == "desktop":
        candidate["window_kind"] = "desktop"
    calls = []
    def observe_candidate(handle):
        assert handle == 7 and get_ident() == co._owner.thread_id
        calls.append(handle)
        if problem == "pid-reused":
            return SimpleNamespace(handle=7, process_id=12, title="Other window")
        return co.bound
    monkeypatch.setattr(window_manager, "HwndWrapper", lambda handle: handle, raising=False)
    monkeypatch.setattr(manager, "_ensure_windows_backend", lambda: None)
    monkeypatch.setattr(manager, "_is_bound_handle_valid", lambda handle: True)
    monkeypatch.setattr(manager, "_is_candidate_window", lambda handle: True)
    monkeypatch.setattr(manager, "_build_bound_window", observe_candidate)
    monkeypatch.setattr(manager, "list_visible_windows", lambda: [] if problem == "unlisted" else [candidate])
    def foreground():
        if problem == "old-birth" or (calls and problem == "foreground-switched"):
            return {**IDENTITY, "process_create_time": IDENTITY["process_create_time"] + 1}
        return IDENTITY
    monkeypatch.setattr(studio_shortcuts, "read_window_identity", foreground)
    command = InstantCommand.model_validate(select_command(IDENTITY)).command()
    if problem:
        with pytest.raises(ValueError, match="foreground|selected_window_changed"):
            bind_recording_foreground(co, command)
        assert calls == ([7] if problem in {"foreground-switched", "pid-reused"} else [])
        assert manager._bound_window is previous
    else:
        assert bind_recording_foreground(co, command) == {
            "status": "bound_foreground", "window": {**IDENTITY, "title": "Settings"}}
        assert calls == [7]
        assert manager._bound_window is co.bound
    assert co._busy is False


@pytest.mark.parametrize("problem", [None, "not-authorized", "busy", "stale-binding", "stale-host-target", "moved-before-hook"])
def test_foreground_start_retains_permission_identity_and_hook_install_checks(tmp_path, setup_adapter, monkeypatch, problem):
    co = setup_adapter[0]
    engine, hooks, gates, _, capture, controller = runtime(tmp_path, setup_adapter)
    gates["authorized"] = problem != "not-authorized"
    gates["idle"] = problem != "busy"
    if problem == "stale-binding":
        co.fact["process_create_time"] += 1
    def foreground():
        return None if problem == "moved-before-hook" and hooks else IDENTITY
    monkeypatch.setattr(studio_shortcuts, "read_window_identity", foreground)
    request = InstantCommand.model_validate({"kind": "function_recording", "request": start_command()}).command()["request"]
    selected = {**IDENTITY, "process_create_time": 13.0} if problem == "stale-host-target" else IDENTITY
    try:
        if problem:
            with pytest.raises((PermissionError, ValueError)):
                run_function_recording_control(co, engine, selected, request)
            assert all(hook.state != "recording" for hook in hooks)
        else:
            result = run_function_recording_control(co, engine, IDENTITY, request)
            assert result["state"] == "recording" and result["window_identity"] == IDENTITY
            engine.handle({"action": "stop"})
            with pytest.raises(ValueError, match="already_used"):
                run_function_recording_control(co, engine, IDENTITY, request)
            assert len(hooks) == 1
        assert not capture.calls and not controller.calls
    finally:
        engine.close()
