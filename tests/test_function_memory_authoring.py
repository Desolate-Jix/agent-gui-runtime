"""Receipt-backed authoring uses real storage with synthetic original PNGs."""
from copy import deepcopy
from hashlib import sha256
import json

import numpy as np
from PIL import Image
import pytest

from app.core.json_snapshot import read_json_snapshot, write_json_snapshot
from app.function_memory.authoring import propose_step
from app.function_memory.catalog import FunctionMemoryCatalog
from app.learning_memory.image_verification import load_reference_image
from app.learning_memory.target_recipe import load_target_recipe
from app.learning_memory.workspace import MemoryWorkspace


@pytest.fixture
def original(tmp_path):
    session, library = tmp_path / "session-current", tmp_path / "library"
    for name in ("responses", "captures", "agent-commands"):
        (session / name).mkdir(parents=True)
    frames = {}
    for index, view in enumerate(("before", "after")):
        path = session / "captures" / (view + ".png")
        pixels = np.random.default_rng(index).integers(0, 256, (60, 80, 3), dtype=np.uint8)
        Image.fromarray(pixels).save(path)
        frames[view] = {"capture_id": view + "-capture", "image_path": str(path),
            "sha256": sha256(path.read_bytes()).hexdigest(), "window_size": {"width": 80, "height": 60},
            "window_identity": {"handle": 11, "process_id": 22, "process_create_time": 33.0},
            "window_rect": [0, 0, 80, 60], "application": {"executable_name": "Records.exe"}}
    result = {"contract_version": "local_direct_step_v1", "phase": "returned", "action_executed": True,
        "capture": deepcopy(frames["before"]), "observation": {"status": "captured", "capture": deepcopy(frames["after"])},
        "response": {"success": True, "data": {"result": {"execution_path": {"action_executed": True}}}}}
    response = {"status": "returned", "command": {"kind": "step", "operation": "execute_recognition_plan",
        "request": {"goal": "Open record", "click_kind": "single"}}, "result": result, "observation": deepcopy(frames["after"])}
    receipt = session / "responses" / "input-one.json"
    write_json_snapshot(receipt, response)
    request = {"execution_request_id": "input-one", "target_bbox": [10, 12, 20, 15],
               "anchor_bbox": [2, 2, 14, 8], "after_bbox": [30, 20, 16, 12]}
    return session, library, receipt, response, frames, request


def test_imported_step_is_editable_draft_and_roundtrips_real_catalog_and_recipe(original):
    session, root, receipt, response, frames, request = original
    original_bytes = receipt.read_bytes()
    candidate = propose_step(session, root, request)
    assert candidate["status"] == "draft" and candidate["review_required"] is True
    assert candidate["input_executed"] is False and candidate["source"]["task_effect_verified"] is None
    assert candidate["source"]["annotation_verdict"] == "uncertain"
    assert candidate["step"]["action"]["goal"] == "Open record"
    assert candidate["templates"]["target"]["crop_bbox"] == request["target_bbox"]
    assert candidate["templates"]["anchor"]["crop_bbox"] == request["anchor_bbox"]
    with MemoryWorkspace(root) as library:
        recipe = load_target_recipe(library, candidate["step"]["action"]["target_memory"])
        assert recipe["scope"]["application"] == frames["before"]["application"]
        assert recipe["scope"]["anchors"][0]["template_id"] == candidate["templates"]["anchor"]["template_id"]
        assert load_reference_image(library, candidate["step"]["verification"]["image_check"])
    memory = {"schema_version": "function_memory.v1", "memory_id": "open-record", "title": "Open record",
        "application": candidate["application"], "parameters": candidate["parameters"],
        "plan": {"schema_version": "task_plan.v3", "title": "Open record", "goal": "The record is visible.",
            "steps": [candidate["step"]], "completion": {"step_id": candidate["step"]["step_id"],
                                                       "verification": candidate["step"]["verification"]}}}
    entry = FunctionMemoryCatalog(root / "function-memory").save(memory)
    assert entry["status"] == "draft" and entry["enabled_revision_sha256"] is None
    assert receipt.read_bytes() == original_bytes
    assert not (session / "learning").exists() and not (session / "commands").exists()
    assert propose_step(session, root, request) == candidate
    edited = deepcopy(request)
    edited["target_bbox"] = [11, 12, 19, 15]
    other = propose_step(session, root, edited)
    assert other["step"]["action"]["target_memory"] != candidate["step"]["action"]["target_memory"]


def test_input_sequence_keeps_literal_private_input_in_original_receipt_only(original):
    session, root, receipt, response, _, request = original
    response["command"] = {"kind": "input_sequence", "request": {"field_goal": "Record search", "text": "PRIVATE-123",
        "clear_existing": True, "submit_search": True}}
    result = response["result"]
    result.update(status="completed", interrupted_at=None, completed_steps=["focus", "type", "check_input", "search"],
                  steps=[{"name": "focus", "operation": "execute_recognition_plan", "status": "returned",
                          "action_executed": True, "receipt": deepcopy(result)}])
    write_json_snapshot(receipt, response)
    candidate = propose_step(session, root, request)
    assert candidate["parameters"] == {"text": {"type": "string", "required": True}}
    assert candidate["step"]["action"]["text"] == {"source": "input", "name": "text"}
    assert "PRIVATE-123" not in json.dumps(candidate)
    assert all("PRIVATE-123" not in path.read_text(encoding="utf-8") for path in root.rglob("*.json"))


def test_async_original_terminal_is_imported_without_replaying_input(original):
    session, root, receipt, response, _, request = original
    result = deepcopy(response["result"])
    response["result"] = {"contract_version": "agent_command.v1", "command_id": "input-one", "status": "running"}
    write_json_snapshot(receipt, response)
    write_json_snapshot(session / "agent-commands" / "input-one.json", {"contract_version": "agent_command.v1",
        "command_id": "input-one", "status": "completed", "result": result, "observation": result["observation"]})
    candidate = propose_step(session, root, request)
    assert candidate["source"]["terminal_receipt"]["status"] == "completed"
    assert not (session / "commands").exists()


def test_production_capture_derives_application_from_original_native_invocation_binding(original):
    session, root, receipt, response, _, request = original
    result = response["result"]
    result["target_identity"] = {"contract_version": "windows_native_identity_observation_v1",
        "provider": "windows_native_identity", "status": "observed", "target_window_handle": 11,
        "process_id": 22, "process_create_time": 33.0, "executable_path": r"c:\Program Files\Office\EXCEL.EXE"}
    for frame in (result["capture"], result["observation"]["capture"]):
        frame.pop("application")
        frame.pop("window_identity")
        frame["capture_visibility"] = {"allowed": True, "bound_window_handle": 11}
    write_json_snapshot(receipt, response)
    candidate = propose_step(session, root, request)
    assert candidate["application"] == {"executable_name": "excel.exe"}
    with MemoryWorkspace(root) as library:
        recipe = load_target_recipe(library, candidate["step"]["action"]["target_memory"])
        assert recipe["scope"]["application"] == {"executable_name": "excel.exe"}


def test_native_application_cannot_override_changed_capture_window_binding(original):
    session, root, receipt, response, _, request = original
    result = response["result"]
    result["target_identity"] = {"contract_version": "windows_native_identity_observation_v1",
        "provider": "windows_native_identity", "status": "observed", "target_window_handle": 11,
        "process_id": 22, "process_create_time": 33.0, "executable_path": r"c:\Office\EXCEL.EXE"}
    for frame in (result["capture"], result["observation"]["capture"]):
        frame.pop("application")
        frame.pop("window_identity")
        frame["capture_visibility"] = {"allowed": True, "bound_window_handle": 999}
    write_json_snapshot(receipt, response)
    with pytest.raises(ValueError, match="window_identity_mismatch"):
        propose_step(session, root, request)
    assert not root.exists()


@pytest.mark.parametrize("change", ["failed", "unknown", "partial", "response_failure", "wrong_operation", "selection_semantics",
    "missing_app", "wrong_app", "wrong_window", "outside_image", "frame_bytes", "out_of_bounds", "arbitrary_path", "request_id"])
def test_unknown_partial_foreign_or_changed_sources_never_create_candidate(original, tmp_path, change):
    session, root, receipt, response, frames, request = original
    if change == "failed":
        response["status"] = "failed"
    elif change == "unknown":
        response["result"]["response"]["data"]["result"]["execution_path"].pop("action_executed")
    elif change == "partial":
        response["result"]["status"] = "partial"
    elif change == "response_failure":
        response["result"]["response"]["success"] = False
    elif change == "wrong_operation":
        response["command"]["operation"] = "press_key"
    elif change == "selection_semantics":
        response["command"]["request"]["selection_intent"] = {"range": "A1:B9"}
    elif change == "missing_app":
        response["result"]["capture"].pop("application")
    elif change == "wrong_app":
        request["application"] = {"executable_name": "Other.exe"}
    elif change == "wrong_window":
        response["result"]["observation"]["capture"]["window_identity"]["process_id"] = 777
    elif change == "outside_image":
        outside = tmp_path / "outside.png"
        outside.write_bytes((session / "captures" / "before.png").read_bytes())
        response["result"]["capture"]["image_path"] = str(outside)
    elif change == "frame_bytes":
        (session / "captures" / "before.png").write_bytes(b"replaced")
    elif change == "out_of_bounds":
        request["target_bbox"] = [70, 50, 20, 20]
    elif change == "arbitrary_path":
        request["image_path"] = str(session / "captures" / "before.png")
    else:
        request["execution_request_id"] = "../input-one"
    write_json_snapshot(receipt, response)
    with pytest.raises(ValueError):
        propose_step(session, root, request)
    assert not root.exists()


def test_candidate_without_after_box_marks_completion_work_remaining(original):
    session, root, _, _, _, request = original
    request.pop("after_bbox")
    candidate = propose_step(session, root, request)
    assert candidate["unresolved_items"] == ["completion_condition_required"]
    assert candidate["step"]["verification"] == {"kind": "agent_judgment"}
