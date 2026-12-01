"""Offline source-image, ownership and no-replay boundaries for visible drag."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from types import SimpleNamespace

from PIL import Image
import pytest

from app.core.local_input_policy import _local_operator_input_scope
from app.execution.local_action_contract import LocalDragRequest
from app.execution.local_drag_action import (drag_local_action, drag_rejected_before_dispatch,
    load_session_drag_target, session_drag_scope)
from app.instant_mcp import InstantCommand


@pytest.fixture
def drag_scene(tmp_path, monkeypatch):
    captures = tmp_path / "captures"
    captures.mkdir()
    (tmp_path / "responses").mkdir()
    image_path = captures / "source.png"
    Image.new("RGB", (100, 80), (30, 100, 200)).save(image_path)
    identity = {"contract_version": "windows_native_identity_observation_v1", "provider": "windows_native_identity",
        "status": "observed", "target_window_handle": 12, "process_id": 34, "process_create_time": 123.5,
        "executable_path": "c:\\fixture\\editor.exe"}
    target = {"handle": 12, "process_id": 34, "process_create_time": 123.5}
    rect = (10, 20, 110, 100)
    capture = {"capture_id": "capture-original", "image_path": str(image_path),
        "sha256": sha256(image_path.read_bytes()).hexdigest(), "image_width": 100, "image_height": 80,
        "image_size": {"width": 100, "height": 80}, "roi": None, "window_rect": list(rect),
        "window_identity": target, "capture_visibility": {"allowed": True, "masked": False, "coordinate_space": "window"}}
    request = {"start": {"x": 25, "y": 30}, "end": {"x": 60, "y": 40},
        "source_request_id": "before", "source_capture_id": capture["capture_id"],
        "source_sha256": capture["sha256"], "duration_ms": 500}
    response = {"status": "returned", "command": {"kind": "capture"}, "observation": capture,
        "finished_at": datetime.now(timezone.utc).isoformat()}
    bound = SimpleNamespace(handle=12, process_id=34,
        rect=SimpleNamespace(left=10, top=20, right=110, bottom=100))
    manager = SimpleNamespace(get_bound_window=lambda: bound)
    reader = SimpleNamespace(read_identity=lambda handle: deepcopy(identity))
    scene = SimpleNamespace(root=tmp_path, capture=capture, request=request, response=response,
        target=target, identity=identity, rect=rect, manager=manager, reader=reader, calls=[], cancel=False)

    def save():
        (tmp_path / "responses" / "before.json").write_text(json.dumps(response), encoding="utf-8")
    scene.save = save
    save()

    def backend(points, **kwargs):
        scene.calls.append((points, kwargs))
        kwargs["pre_input_validator"]()
        return {"dragged": True, "drag_sequence": {"input_attempted": True, "button_down_sent": True, "released": True}}
    from app.core.input_controller import input_controller
    monkeypatch.setattr(input_controller, "drag_path", backend)
    from app.core import screenshot
    class Screenshot:
        def __init__(self, **kwargs):
            pass
        def capture_window(self, **kwargs):
            return deepcopy(capture)
    monkeypatch.setattr(screenshot, "ScreenshotService", Screenshot)
    return scene


def invoke(scene, *, authorized=True, execution_id="drag-1", current=None):
    target = load_session_drag_target(scene.root, scene.request, scene.target, execution_id)
    def run():
        with session_drag_scope(target, scene.manager, scene.identity, scene.rect,
                current or scene.capture, lambda: scene.cancel):
            return drag_local_action(LocalDragRequest.model_validate(scene.request)).model_dump()
    if authorized:
        with _local_operator_input_scope(manager=scene.manager, identity_reader=scene.reader,
                identity=scene.identity, window_rect=scene.rect, enabled=lambda: True):
            return run()
    return run()


def test_public_drag_command_and_original_claim_cannot_be_replayed(drag_scene):
    scene = drag_scene
    command = InstantCommand.model_validate({"kind": "step", "operation": "drag", "request": scene.request}).command()
    assert command["request"] == scene.request
    result = invoke(scene)
    assert result["success"] is True
    assert result["data"]["execution_path"]["action_executed"] is True
    assert scene.calls[0][0] == [(25, 30), (60, 40)]
    assert len(scene.calls) == 1
    claim = json.loads(next((scene.root / "drag-claims").glob("*.json")).read_text())
    assert claim["execution_request_id"] == "drag-1"
    second = invoke(scene, execution_id="drag-2")
    assert drag_rejected_before_dispatch(second)
    assert len(scene.calls) == 1


@pytest.mark.parametrize("change,reason", [
    ("expired", "expired"), ("cross_window", "identity"), ("geometry", "geometry"),
    ("capture_id", "binding"), ("hash", "hash"), ("masked", "visible"),
    ("outside", "outside"), ("cropped", "full_window"), ("same_point", "distinct"),
    ("wrong_source", "receipt"), ("outside_session", "session"),
])
def test_stale_or_unbound_evidence_rejects_before_backend(drag_scene, tmp_path, change, reason):
    scene = drag_scene
    if change == "expired":
        scene.response["finished_at"] = (datetime.now(timezone.utc) - timedelta(seconds=181)).isoformat()
    elif change == "cross_window": scene.capture["window_identity"]["handle"] += 1
    elif change == "geometry": scene.capture["window_rect"][0] += 1
    elif change == "capture_id": scene.request["source_capture_id"] = "capture-other"
    elif change == "hash": Image.new("RGB", (100, 80), "red").save(scene.capture["image_path"])
    elif change == "masked": scene.capture["capture_visibility"]["masked"] = True
    elif change == "outside": scene.request["end"]["x"] = 100
    elif change == "cropped": scene.capture["roi"] = {"x": 0, "y": 0, "width": 100, "height": 80}
    elif change == "same_point": scene.request["end"] = dict(scene.request["start"])
    elif change == "wrong_source": scene.response["command"] = {"kind": "read_text"}
    elif change == "outside_session":
        path = tmp_path / "other.png"
        Image.open(scene.capture["image_path"]).save(path)
        scene.capture["image_path"] = str(path)
    scene.save()
    result = invoke(scene)
    assert drag_rejected_before_dispatch(result)
    assert reason in result["data"]["reason"]
    assert not scene.calls


def test_changed_endpoint_region_rejects_before_backend(drag_scene):
    scene = drag_scene
    current = deepcopy(scene.capture)
    path = scene.root / "captures" / "changed.png"
    image = Image.open(current["image_path"])
    image.paste("red", (20, 25, 35, 40))
    image.save(path)
    current.update(image_path=str(path), sha256=sha256(path.read_bytes()).hexdigest())
    result = invoke(scene, current=current)
    assert drag_rejected_before_dispatch(result)
    assert result["data"]["reason"] == "drag_endpoint_region_changed"
    assert not scene.calls


def test_input_permission_and_cancel_remain_required(drag_scene):
    assert drag_rejected_before_dispatch(invoke(drag_scene, authorized=False))
    drag_scene.cancel = True
    assert drag_rejected_before_dispatch(invoke(drag_scene))
    assert not drag_scene.calls


def test_partial_input_preserves_unknown_and_consumed_source(drag_scene, monkeypatch):
    scene = drag_scene
    from app.core.input_controller import input_controller
    def partial(*args, **kwargs):
        scene.calls.append(args)
        error = RuntimeError("release failed")
        error.drag_sequence = {"input_attempted": True, "pointer_move_attempted": True,
            "button_down_sent": True, "released": False, "completed_moves": 1}
        raise error
    monkeypatch.setattr(input_controller, "drag_path", partial)
    result = invoke(scene)
    assert result["success"] is False
    assert result["data"]["execution_path"]["action_executed"] is None
    assert result["data"]["dispatch_status"] == "unknown"
    assert result["data"]["drag_sequence"]["released"] is False
    assert not drag_rejected_before_dispatch(result)
    assert drag_rejected_before_dispatch(invoke(scene, execution_id="another"))
    assert len(scene.calls) == 1


def test_public_request_cannot_select_a_path_or_coerce_coordinates(drag_scene):
    for extra in ({"image_path": "arbitrary.png"}, {"start": {"x": "25", "y": 30}}, {"duration_ms": True}):
        with pytest.raises(ValueError):
            InstantCommand.model_validate({"kind": "step", "operation": "drag", "request": {**drag_scene.request, **extra}}).command()
