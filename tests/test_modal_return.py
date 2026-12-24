"""Offline native facts + real instant receipt/image projection, no desktop or input."""
from hashlib import sha256
from pathlib import Path
import sys
from types import SimpleNamespace

from PIL import Image
import pytest

from app.core.key_dispatch import create_key_dispatch
from app.execution import modal_return as api
from app.instant_mcp import InstantSession, write_json
from app.instant_receipt import compact_receipt


PARENT = {"handle": 11, "process_id": 101, "process_create_time": 20.5}
DIALOG = {"handle": 22, "process_id": 303, "process_create_time": 25.5}


@pytest.fixture
def ui(monkeypatch, tmp_path):
    session = InstantSession(Path(__file__).resolve().parents[1], tmp_path, tmp_path)
    session.session = tmp_path / "session-1"
    (session.session / "responses").mkdir(parents=True)
    state = SimpleNamespace(session=session, parent=PARENT.copy(), child=DIALOG.copy(),
        front=PARENT.copy(), owner=11, root=11, dialog_class="#32770", extra=False,
        closed=True, modal=True, capture_calls=[], tracker=api.ModalReturn())
    monkeypatch.setattr(api, "read_window_identity",
        lambda handle=None: state.front if handle is None else state.parent if handle == 11 else None)

    def windows(collect, param):
        for handle in [11] + ([] if state.closed else [22]) + ([33] if state.extra else []):
            collect(handle, param)

    monkeypatch.setitem(sys.modules, "win32gui", SimpleNamespace(
        EnumWindows=windows, IsWindowVisible=lambda h: True,
        GetClassName=lambda h: state.dialog_class, IsWindowEnabled=lambda h: (
            not state.modal or state.closed if h == 11 else True),
        GetWindow=lambda h, f: state.owner if f == 4 else None,
        GetAncestor=lambda h, f: state.root if f == 3 else None,
        IsWindow=lambda h: h == 22 and not state.closed))
    state.tracker.on_selected({**PARENT, "title": "Application"})

    def select(foreground=True):
        state.closed = False
        state.front = state.child if foreground else PARENT
        previous = state.tracker.before_select(PARENT)
        state.front = state.child
        state.tracker.on_selected(state.child, previous)

    def press(key="Enter"):
        command = {"kind": "step", "operation": "press_key", "request": {"key": key, "x": 1, "y": 2}}
        dispatch = create_key_dispatch(key, 1, 2)
        dispatch.record("started")
        dispatch.record("completed")
        result = {"contract_version": "local_direct_step_v1", "operation": "press_key",
            "request": command["request"].copy(), "phase": "returned_observation_unavailable",
            "local_input_scope_closed": True, "automatic_retry_allowed": False,
            "target_identity": {"contract_version": "windows_native_identity_observation_v1",
                "provider": "windows_native_identity", "status": "observed", "target_window_handle": 22,
                "process_id": state.child["process_id"], "process_create_time": state.child["process_create_time"],
                "executable_path": r"C:\Example\app.exe"},
            "capture": {"capture_id": "before"}, "observation": {"status": "unavailable"},
            "response": {"success": True, "data": {"pressed": True, "key": key, "window_handle": 22,
                "text_retyped": False, "key_dispatch": dispatch.reference()}}}
        return {"command": command, "result": result}

    def capture(parent):
        state.capture_calls.append(parent)
        path = session.session / "parent.png"
        Image.new("RGB", (2, 2)).save(path)
        return {**parent, "title": "New title"}, {"image_path": str(path), "capture_id": "new-frame",
            "window_identity": parent, "sha256": sha256(path.read_bytes()).hexdigest()}

    def issue(key="Enter"):
        select()
        response = press(key)
        ticket = state.tracker.prepare(state.child, response["command"])
        assert ticket is not None
        state.front, state.closed = PARENT, True
        return ticket, response

    state.select, state.press, state.capture, state.issue = select, press, capture, issue
    return state


@pytest.mark.parametrize("key,status", [("Enter", "unavailable"), ("Escape", "captured")])
def test_exact_owner_new_image_in_same_receipt_without_promoting_business_success(ui, key, status):
    if key == "Escape":
        ui.child = {**PARENT, "handle": 22}
    ticket, response = ui.issue(key)
    if status == "captured":
        response["result"].update(phase="returned", observation={"status": "captured",
            "capture": {"image_path": "old-dialog.png", "capture_id": "dialog"}})
    owner = ui.tracker.finish(ticket, response, ui.capture)
    assert owner == {**PARENT, "title": "New title"}
    assert ui.capture_calls == [PARENT] and ui.tracker.selected == PARENT and ui.tracker.parent is None
    response["status"] = "returned"
    write_json(ui.session._path("modal-exit", "responses"), response)
    full = ui.session.result("modal-exit")
    assert full["result"]["observation"]["status"] == status
    assert full["result"]["window_return"]["capture"] == full["observation"]
    assert ui.session.image("modal-exit") == (ui.session.session / "parent.png").read_bytes()
    compact = compact_receipt(full)
    assert compact["window_return"] == full["agent_review"]["window_return"]
    assert compact["window_return"]["status"] == "parent_restored"
    assert compact["window_return"]["window"] == PARENT
    assert compact["window_return"]["authorizes_action"] is False
    assert compact["window_return"]["effect_verified"] is False
    assert compact["agent_review"]["after"]["window_identity"] == PARENT
    assert compact["agent_review"]["status"] == "awaiting_agent_review"
    assert compact["image"]["observation_stage"] == "parent_return"
    assert compact["input_route_succeeded"] and not compact["task_effect_verified"]
    assert not compact["automatic_retry_allowed"] and "recovery" not in compact["agent_review"]


@pytest.mark.parametrize("damage", ["none", "pending", "claim_missing", "unknown_cleanup", "wrong_target"])
def test_protected_close_requires_original_close_confirmation(ui, damage):
    # A parent close that opens a confirmation must not forget the original selection.
    assert ui.tracker.prepare(PARENT, {"kind": "close_launched_window", **PARENT}) is None
    ui.select()
    command = {"kind": "close_launched_window", **DIALOG}
    if damage == "wrong_target":
        command["handle"] += 1
    ticket = ui.tracker.prepare(DIALOG, command)
    if damage == "wrong_target":
        assert ticket is None
        return
    ui.front, ui.closed = PARENT, True
    step = {"status": "window_closed", "success": True, "close_requested": True,
        "automatic_retry_allowed": False}
    if damage == "pending":
        step["status"] = "window_close_pending"
    elif damage == "claim_missing":
        del step["close_requested"]
    elif damage == "unknown_cleanup":
        step["window_cleanup_verified"] = False
    response = {"status": "returned", "command": command, "result": step}
    owner = ui.tracker.finish(ticket, response, ui.capture)
    write_json(ui.session._path("modal-close", "responses"), response)
    compact = compact_receipt(ui.session.result("modal-close"))
    if damage == "none":
        assert owner["handle"] == PARENT["handle"] and ui.capture_calls == [PARENT]
        assert compact["window_return"]["status"] == "parent_restored"
        assert compact["agent_review"]["after"]["window_identity"] == PARENT
    else:
        assert owner is None and not ui.capture_calls
        assert compact["window_return"]["status"] == "not_restored"
    assert compact["task_effect_verified"] is False and not compact["automatic_retry_allowed"]


def test_mismatched_parent_frame_stops_receipt_projection(ui):
    ticket, response = ui.issue()
    ui.tracker.finish(ticket, response, ui.capture)
    response.update(status="returned", observation={**response["observation"], "capture_id": "wrong-frame"})
    write_json(ui.session._path("wrong-frame", "responses"), response)
    compact = compact_receipt(ui.session.result("wrong-frame"))
    assert compact["window_return"]["status"] == "not_restored"
    assert compact["agent_review"]["status"] == "evidence_incomplete"
    assert compact["agent_review"]["next"].startswith("Pause")


@pytest.mark.parametrize("damage", ["no_parent", "foreground", "owner", "wrong_root", "not_dialog",
    "sibling", "modeless", "focus_changed", "parent_reused", "not_selected", "wrong_key",
    "action_review", "decision_check", "observation_condition", "access_denied"])
def test_no_implicit_dialog_selection_or_untrusted_return(ui, damage, monkeypatch):
    if damage == "no_parent":
        ui.tracker = api.ModalReturn()
    elif damage == "owner":
        ui.owner = 0
    elif damage == "wrong_root":
        ui.root = 55
    elif damage == "not_dialog":
        ui.dialog_class = "Unknown"
    elif damage == "sibling":
        ui.extra = True
    elif damage == "modeless":
        ui.modal = False
    elif damage == "access_denied":
        monkeypatch.setattr(sys.modules["win32gui"], "EnumWindows",
            lambda *_: (_ for _ in ()).throw(PermissionError()))
    ui.select(foreground=damage != "foreground")
    if damage == "focus_changed":
        ui.front = None
    elif damage == "parent_reused":
        ui.parent = {**PARENT, "process_create_time": 42}
    command = ui.press("Tab" if damage == "wrong_key" else "Enter")["command"]
    if damage in {"action_review", "decision_check", "observation_condition"}:
        command[damage] = {"required": True}
    assert ui.tracker.prepare(ui.child if damage != "not_selected" else PARENT, command) is None
    assert ui.capture_calls == []


@pytest.mark.parametrize("damage", ["pending", "unknown", "identity", "scope", "action", "response",
    "key", "point", "events", "dispatch", "missing", "child_alive", "sibling", "parent_reused",
    "stolen_focus", "bad_frame", "foreground_during_capture", "capture_exception", "recorded_key",
    "conflicting_action", "retyped", "failed_status"])
def test_incomplete_or_ambiguous_result_never_switches_target_or_replays(ui, damage):
    ticket, response = ui.issue()
    step = response["result"]
    data = step["response"]["data"]
    if damage == "pending":
        step["phase"] = "pending"
    elif damage == "unknown":
        step["result_unknown"] = True
    elif damage == "identity":
        step["target_identity"]["process_create_time"] = 55
    elif damage == "scope":
        step["local_input_scope_closed"] = False
    elif damage == "action":
        step["action_executed"] = None
    elif damage == "conflicting_action":
        data["action_executed"] = False
    elif damage == "recorded_key":
        step["request"]["key"] = "Tab"
    elif damage == "retyped":
        data["text_retyped"] = True
    elif damage == "failed_status":
        step["status"] = "failed"
    elif damage == "response":
        step["response"]["success"] = False
    elif damage == "key":
        data["key"] = "Escape"
    elif damage == "point":
        data["key_dispatch"]["point"]["x"] = 33
    elif damage == "events":
        data["key_dispatch"]["events"].pop()
    elif damage == "dispatch":
        data["key_dispatch"]["dispatch"] = "started"
    elif damage == "missing":
        del data["key_dispatch"]
    elif damage == "child_alive":
        ui.closed = False
    elif damage == "sibling":
        ui.extra = True
    elif damage == "parent_reused":
        ui.parent = {**PARENT, "process_create_time": 27}
    elif damage == "stolen_focus":
        ui.front = None

    def capture(parent):
        window, image = ui.capture(parent)
        if damage == "bad_frame":
            image["window_identity"] = DIALOG
        elif damage == "foreground_during_capture":
            ui.front = DIALOG
        elif damage == "capture_exception":
            raise PermissionError()
        return window, image

    assert ui.tracker.finish(ticket, response, capture) is None
    assert step["window_return"]["status"] == "not_restored" and not step["window_return"]["automatic_retry_allowed"]
    assert ui.tracker.selected == DIALOG and "observation" not in response
    assert ui.tracker.prepare(ui.child, response["command"]) is None
    assert len(ui.capture_calls) == int(damage in {"bad_frame", "foreground_during_capture", "capture_exception"})
