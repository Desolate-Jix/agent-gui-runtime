"""Synthetic MCP evidence only. No desktop, real files to upload or dispatch."""
import asyncio
from hashlib import sha256
from pathlib import Path
import sys
from types import SimpleNamespace

from PIL import Image
import pytest

from app.instant_mcp import InstantCommand, InstantSession, write_json
from scripts import file_dialog_return as api


PARENT = {"handle": 17, "process_id": 500, "process_create_time": 1000.5}
PICKER = {"handle": 32, "process_id": 501, "process_create_time": 1010.2}
SIBLING = {"handle": 46, "process_id": 500, "process_create_time": 1000.5}
FILENAME = "sample.pdf"


@pytest.fixture
def case(tmp_path, monkeypatch):
    # Project the same full receipts as the real client, including redaction
    # of the original command. These mocks never start an MCP host.
    session = InstantSession(Path(__file__).resolve().parents[1], tmp_path, tmp_path)
    session.session = tmp_path / "session-test"
    (session.session / "responses").mkdir(parents=True)
    ui = SimpleNamespace(parent=PARENT.copy(), picker=PICKER.copy(), front=PARENT,
                         owner=17, root=17, dialog_class="#32770", other=False,
                         closed=False, absent=False, calls=[], broken="", checks=[])

    def identity(handle=None):
        if handle is None:
            return ui.front and ui.front.copy()
        return ui.parent.copy() if handle == 17 else None

    monkeypatch.setattr(api, "read_window_identity", identity)
    monkeypatch.setitem(sys.modules, "win32gui", SimpleNamespace(
        GetClassName=lambda h: ui.dialog_class if h in (32, 46) else "Other",
        GetAncestor=lambda h, flag: ui.root if flag == 3 else None,
        GetWindow=lambda h, flag: ui.owner if flag == 4 else None,
        IsWindow=lambda h: h == 32 and not ui.closed))

    def project(rid, command, result=None, observation=None):
        write_json(session._path(rid, "responses"), {
            "status": "returned", "command": command, "result": result, "observation": observation})
        return session.result(rid)

    async def execute(message):
        assert message["detail"] == "full"
        command = InstantCommand.model_validate(message["command"]).command()
        kind = command["kind"]
        rid = message["request_id"]
        ui.calls.append((kind, rid))
        if ui.broken == kind:
            return {"status": "pending", "request_id": rid}
        if kind == "discover":
            rows = [] if ui.absent else [PARENT]
            if not ui.closed:
                rows.append(ui.picker)
            if ui.other:
                rows.append(SIBLING)
            return project(rid, command, {"contract_version": "native_application_discovery_v1",
                "running_windows": [{"handle": r["handle"], "process_id": r["process_id"]} for r in rows]})
        if kind == "select":
            assert command["expected_window_identity"] == ui.front
            return project(rid, command, {"status": "bound_foreground",
                "window": SIBLING if ui.broken == "wrong_selection" else ui.front})
        assert kind == "capture"
        path = tmp_path / (rid + ".png")
        Image.new("RGB", (100, 60), color="blue").save(path)
        return project(rid, command, observation={
            "window_identity": SIBLING if ui.broken == "stale" else ui.front,
            "capture_id": "capture-" + rid, "image_path": str(path),
            "sha256": "bad" if ui.broken == "digest" else sha256(path.read_bytes()).hexdigest()})

    def open_picker():
        ui.handoff = api.FileDialogReturn(execute, parent=PARENT, expected_filename=FILENAME)
        ui.front = ui.picker
        return asyncio.run(ui.handoff.bind_picker())

    def confirm():
        ui.closed = True
        ui.front = PARENT
        key = {"pressed": True, "key": "Enter", "window_handle": 32,
               "key_dispatch": {"schema": "key_dispatch.v1", "key": "Enter",
                                "dispatch": "completed", "action_executed": True}}
        return project(ui.handoff.confirmation_id, {"kind": "step", "operation": "press_key",
            "request": {"key": "Enter", "x": 1, "y": 1}}, {
            "contract_version": "local_direct_step_v1", "phase": "returned_observation_unavailable",
            "local_input_scope_closed": True, "automatic_retry_allowed": False, "operation": "press_key",
            "target_identity": {"contract_version": "windows_native_identity_observation_v1",
                "provider": "windows_native_identity", "status": "observed", "target_window_handle": 32,
                "process_id": ui.picker["process_id"], "process_create_time": ui.picker["process_create_time"],
                "executable_path": r"C:\Example\browser.exe"},
            "observation": {"status": "unavailable"}, "response": {"success": True, "data": key}})

    async def review(capture, filename):
        ui.checks.append((capture["observation"]["window_identity"], filename))
        return True

    ui.open, ui.confirm, ui.review = open_picker, confirm, review
    ui.finish = lambda receipt: asyncio.run(ui.handoff.verify_return(receipt, verify_attachment=ui.review))
    return ui


@pytest.mark.parametrize("same_process", [False, True])
def test_disappearing_dialog_returns_to_exact_parent_with_original_image(case, same_process):
    if same_process:
        case.picker.update(process_id=PARENT["process_id"], process_create_time=PARENT["process_create_time"])
    picker = case.open()
    assert picker["observation"]["window_identity"] == case.picker == case.handoff.picker
    original = case.confirm()
    assert original["observation_status"] == "unavailable"
    result = case.finish(original)
    assert result["scope"] == "visible_attachment" and result["verified"]
    assert result["capture"]["request_id"] == case.calls[-1][1]
    assert case.checks == [(PARENT, FILENAME)]
    with pytest.raises(api.FileDialogError, match="return_not_available"):
        case.finish(original)
    assert [k for k, _ in case.calls] == ["discover", "select", "capture"] * 2
    assert len({rid for _, rid in case.calls}) == 6


@pytest.mark.parametrize("change", [{"other": True}, {"absent": True}, {"owner": 0}, {"root": 23},
                                     {"dialog_class": "Chrome_WidgetWin_1"}])
def test_does_not_guess_dialog_by_title_or_process_id(case, change):
    case.picker.update(process_id=PARENT["process_id"], process_create_time=PARENT["process_create_time"])
    vars(case).update(change)
    with pytest.raises(api.FileDialogError):
        case.open()
    assert [k for k, _ in case.calls] == ["discover"] and not case.checks


@pytest.mark.parametrize("damage", ["request", "status", "not_closed", "replaced", "wrong_key", "pressed",
                                    "dispatch", "decision", "observation", "missing", "action_unknown"])
def test_unproven_enter_cannot_rebind_or_replay(case, damage):
    case.open()
    receipt = case.confirm()
    step = receipt["result"]
    key = step["response"]["data"]
    if damage == "request":
        receipt["request_id"] = "previous-confirmation"
    elif damage == "status":
        receipt["status"] = "pending"
    elif damage == "not_closed":
        step["local_input_scope_closed"] = False
    elif damage == "replaced":
        step["target_identity"]["process_create_time"] += 1
    elif damage == "wrong_key":
        key["key"] = "Escape"
    elif damage == "pressed":
        key["pressed"] = False
    elif damage == "dispatch":
        key["key_dispatch"]["dispatch"] = "started"
    elif damage == "decision":
        step["decision_judgment"] = {"verdict": "failure"}
    elif damage == "observation":
        step["observation"]["status"] = "pending"
    elif damage == "action_unknown":
        step["action_executed"] = None
    else:
        step.pop("response")
    with pytest.raises(api.FileDialogError) as fault:
        case.finish(receipt)
    assert fault.value.request_id == case.handoff.confirmation_id
    assert len(case.calls) == 3 and not case.checks


@pytest.mark.parametrize("damage", ["owner_reused", "still_open", "sibling", "wrong_selection", "stale",
                                    "digest", "capture", "select", "discover", "other_picker"])
def test_unconfirmed_parent_stops_without_invoking_review(case, damage):
    case.open()
    receipt = case.confirm()
    if damage == "owner_reused":
        case.parent["process_create_time"] += 10
    elif damage == "still_open":
        case.closed = False
    elif damage == "sibling":
        case.front = SIBLING
    elif damage == "other_picker":
        case.other = True
    else:
        case.broken = damage
    with pytest.raises(api.FileDialogError):
        case.finish(receipt)
    assert not case.checks
    assert [kind for kind, _ in case.calls] == (["discover", "select", "capture"] * 2)[:len(case.calls)]


@pytest.mark.parametrize("verdict", [False, None, "success", "change_window", "replace_image", "exception"])
def test_agent_must_verify_visible_file_in_bound_parent(case, verdict):
    case.open()
    receipt = case.confirm()

    def review(captured, filename):
        if verdict == "change_window":
            case.front = SIBLING
            return True
        if verdict == "replace_image":
            Path(captured["observation"]["image_path"]).write_bytes(b"changed")
            return True
        if verdict == "exception":
            raise RuntimeError("review unavailable")
        return verdict

    case.review = review
    with pytest.raises(api.FileDialogError):
        case.finish(receipt)
    assert len(case.calls) == 6


@pytest.mark.parametrize("defect", [None, "wrong_dialog", "stale", "other_image", "effect"])
def test_same_enter_receipt_can_carry_a_verified_parent_capture(case, tmp_path, defect):
    case.open()
    original = case.confirm()
    path = tmp_path / "parent.png"
    Image.new("RGB", (32, 24), color="green").save(path)
    frame = dict(window_identity=PARENT, capture_id="owner", image_path=str(path),
                 sha256=sha256(path.read_bytes()).hexdigest(), observation_stage="parent_return")
    original["observation"] = frame
    back = original["result"]["window_return"] = dict(status="parent_restored", operation="press_key",
        key="Enter", effect_verified=False, authorizes_action=False, dialog=case.picker, window=PARENT, capture=frame)
    if defect == "wrong_dialog":
        back["dialog"] = SIBLING
    elif defect == "stale":
        path.write_bytes(b"wrong")
    elif defect == "other_image":
        original["observation"] = {**frame, "capture_id": "different"}
    elif defect == "effect":
        back["effect_verified"] = True
    if defect:
        with pytest.raises(api.FileDialogError, match="return_unconfirmed"):
            case.finish(original)
        assert not case.checks
    else:
        assert case.finish(original)["verified"]
        assert case.checks == [(PARENT, FILENAME)]
    assert [k for k, _ in case.calls] == ["discover", "select", "capture"]
