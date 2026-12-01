"""Shared synthetic memory evidence; no desktop, host, or retired UI entrypoint."""
from copy import deepcopy
import hashlib
from hashlib import sha256
from pathlib import Path

import numpy as np
from PIL import Image
import pytest

from app.core.json_snapshot import write_json_snapshot
from app.learning_memory.event_store import LearningEventStore
from app.learning_memory.receipt_adapter import content_hash


@pytest.fixture
def learned(tmp_path):
    session = tmp_path / "session-fresh"
    (session / "responses").mkdir(parents=True)
    image = session / "fresh.png"
    pixels = np.random.default_rng(7).integers(0, 256, (100, 160, 3), dtype=np.uint8)
    Image.fromarray(pixels).save(image)
    sha = hashlib.sha256(image.read_bytes()).hexdigest()
    frame = {"image_path": str(image), "sha256": sha,
             "window_size": {"width": 160, "height": 100}, "capture_id": "fresh-1"}
    store = LearningEventStore(session)
    store.control("learning_start", {"scope": "interface", "title": "独立界面"}, "start")
    command = {"kind": "capture"}
    ticket = store.prepare("capture-one", command, None)
    store.reserve(ticket)
    response = {"command": command, "status": "returned", "learning_binding": ticket, "observation": frame}
    write_json_snapshot(session / "responses" / "capture-one.json", response)
    store.record("capture-one", ticket)
    event = store.control("learning_event", {"event_id": "capture-one"}, "read")["event"]
    store.control("learning_review", {"review": {"event_id": "capture-one", "event_sha256": content_hash(event),
        "verdict": "success", "reviewer": "unit-contract", "reason": "只验证记录，不是 GUI 成功证明",
        "after": {"interface_key": "search", "state_key": "home", "frame_sha256": sha, "meaning": "搜索首页"}}}, "review")
    content = store.control("learning_import", {"event_id": "capture-one", "view": "after",
        "regions": [{"region_id": "search-button", "bbox": [35, 25, 30, 20], "name": "搜索",
                     "kind": "button", "meaning": "启动搜索", "recognition_text": "搜索"}]}, "import")
    return store, tmp_path / "memory-library", content, frame

@pytest.fixture
def observation_scene(tmp_path):
    image = tmp_path / "before.png"
    Image.new("RGB", (160, 100), "white").save(image)
    identity = {"handle": 17, "process_id": 29, "process_create_time": 123.0}
    frame = {"capture_id": "before-1", "image_path": str(image),
             "sha256": sha256(image.read_bytes()).hexdigest(),
             "image_size": {"width": 160, "height": 100}, "window_identity": identity,
             "window_rect": [20, 30, 180, 130],
             "application": {"executable_name": "fixture.exe", "window_class": "Fixture"}}
    event = {"request_id": "click-one", "command_sha256": "a" * 64,
             "before": {"status": "referenced", "capture_id": "before-1",
                        "sha256": frame["sha256"], "image_path": str(image),
                        "window_size": frame["image_size"]}}
    controls = [{"name": "Record desk", "control_type": "Text", "runtime_id": [1],
                 "visible": True, "enabled": True, "bbox": {"x": 1, "y": 1, "w": 80, "h": 15}},
                {"name": "Search", "control_type": "Button", "runtime_id": [2],
                 "visible": True, "enabled": True, "bbox": {"x": 35, "y": 25, "w": 30, "h": 20}}]
    snapshot = {"status": "ok", "scan_scope": "bound_window", "scan_complete": True,
                "truncated": False, "window": {"handle": 17, "process_id": 29},
                "capture_id": "before-1", "window_identity": identity, "controls": controls}
    observation = {"contract_version": "learning_target_observation.v1", "event_id": "click-one",
                   "command_sha256": event["command_sha256"], "observation_stage": "before",
                   "frame": frame, "uia": {"status": "ok", "capture_id": "before-1",
                                             "window_identity": identity, "snapshot": snapshot},
                   "candidate": {"capture_id": "before-1", "viewport_size": frame["image_size"],
                                 "source": "agent_visual", "bbox": controls[1]["bbox"],
                                 "click_point": {"x": 50, "y": 35}, "freshness": "current_capture"}}
    return tmp_path / "library", event, observation

def record_learning_click(observation_scene):
    from app.core.json_snapshot import write_json_snapshot
    from app.learning_memory.event_store import LearningEventStore
    from app.learning_memory.receipt_adapter import content_hash
    root, _, observation = observation_scene
    session = root.parent / "fresh-session"
    (session / "responses").mkdir(parents=True)
    store = LearningEventStore(session)
    started = store.control("learning_start", {"scope": "workflow", "title": "查询记录",
        "project_id": "search-records"}, "start")
    command = {"kind": "step", "operation": "execute_recognition_plan",
               "request": {"goal": "Search", "click_kind": "single"}}
    ticket = store.prepare("click-one", command, None)
    observation = deepcopy(observation)
    observation["command_sha256"] = ticket["command_sha256"]
    from pathlib import Path
    before_path = session / "actual-before.png"
    before_path.write_bytes(Path(observation["frame"]["image_path"]).read_bytes())
    observation["frame"]["image_path"] = str(before_path)
    after_path = session / "after.png"
    Image.new("RGB", (160, 100), "blue").save(after_path)
    after = {"image_path": str(after_path), "sha256": sha256(after_path.read_bytes()).hexdigest(),
             "capture_id": "after-1", "window_size": {"width": 160, "height": 100}}
    result = {"phase": "returned", "capture": after, "observation": {"capture": after},
              "response": {"success": True, "data": {"result": {
                  "execution_path": {"action_executed": True}, "learning_observation": observation}}}}
    write_json_snapshot(session / "responses/click-one.json", {
        "command": command, "status": "returned", "learning_binding": ticket, "result": result})
    store.record("click-one", ticket)
    event = store.control("learning_event", {"event_id": "click-one"}, "read")["event"]
    store.control("learning_review", {"review": {"event_id": "click-one", "event_sha256": content_hash(event),
        "verdict": "success", "reviewer": "synthetic-contract", "reason": "合成终态仅用于源码契约",
        "before": {"interface_key": "search", "state_key": "home", "meaning": "查询首页",
                   "frame_sha256": observation["frame"]["sha256"]},
        "after": {"interface_key": "search", "state_key": "results", "meaning": "查询结果",
                  "frame_sha256": after["sha256"]}}}, "review")
    store.control("learning_stop", {}, "stop")
    return store, root.parent / "memory-library", started, event, observation

@pytest.fixture
def repeated_state(observation_scene):
    original_root, _, original_observation = observation_scene
    session = original_root.parent / "multi-action-session"
    (session / "responses").mkdir(parents=True)
    store = LearningEventStore(session)
    started = store.control("learning_start", {"scope": "workflow", "title": "同状态多动作",
        "project_id": "same-state"}, "start")
    events, observations = [], []
    for index, (name, color) in enumerate((("Search", "white"), ("Refresh", "green"))):
        event_id = f"click-{index}"
        command = {"kind": "step", "operation": "execute_recognition_plan",
                   "request": {"goal": name, "click_kind": "single"}}
        ticket = store.prepare(event_id, command, None)
        before_path, after_path = session / f"before-{index}.png", session / f"after-{index}.png"
        Image.new("RGB", (160, 100), color).save(before_path)
        Image.new("RGB", (160, 100), "green" if index == 0 else "blue").save(after_path)
        observation = deepcopy(original_observation)
        observation.update(event_id=event_id, command_sha256=ticket["command_sha256"])
        observation["frame"].update(capture_id=f"before-{index}", image_path=str(before_path),
                                    sha256=sha256(before_path.read_bytes()).hexdigest())
        observation["uia"]["capture_id"] = f"before-{index}"
        observation["uia"]["snapshot"]["capture_id"] = f"before-{index}"
        observation["uia"]["snapshot"]["controls"][1]["name"] = name
        observation["uia"]["snapshot"]["controls"].append({"name": "Other action",
            "control_type": "Button", "runtime_id": [3], "visible": True, "enabled": True,
            "bbox": {"x": 100, "y": 25, "w": 40, "h": 20}})
        observation["candidate"]["capture_id"] = f"before-{index}"
        after = {"image_path": str(after_path), "sha256": sha256(after_path.read_bytes()).hexdigest(),
                 "capture_id": f"after-{index}", "window_size": {"width": 160, "height": 100}}
        result = {"phase": "returned", "capture": after, "observation": {"capture": after},
                  "response": {"success": True, "data": {"result": {
                      "execution_path": {"action_executed": True}, "learning_observation": observation}}}}
        write_json_snapshot(session / "responses" / f"{event_id}.json", {
            "command": command, "status": "returned", "learning_binding": ticket, "result": result})
        store.record(event_id, ticket)
        event = store.control("learning_event", {"event_id": event_id}, f"read-{index}")["event"]
        identity = {"interface_key": "search", "state_key": "home", "meaning": "查询界面"}
        store.control("learning_review", {"review": {"event_id": event_id,
            "event_sha256": content_hash(event), "verdict": "success", "reviewer": "synthetic-contract",
            "reason": "合成回执只验证存储契约，不是实机输入验收",
            "before": {**identity, "frame_sha256": observation["frame"]["sha256"]},
            "after": {**identity, "frame_sha256": after["sha256"]}}}, f"review-{index}")
        events.append(event)
        observations.append(observation)
    store.control("learning_stop", {}, "stop")
    return store, session.parent / "memory-library", started, events, observations

def _compile(store, started):
    return store.control("learning_workflow", {
        "action": "compile", "learning_session_id": started["learning_id"]}, "compile")

def _stop(store):
    return store.control("learning_stop", {}, "stop-again")["synthesis"]

def _reply(request, **changes):
    value = {"action": "synthesis_complete", "synthesis_id": request["synthesis_id"],
             "source_sha256": request["source_sha256"], "parameter_bindings": {},
             "annotations": {"click-0": {"title": "查询", "verification": {"kind": "agent_judgment"}},
                             "click-1": {"title": "刷新", "verification": {"kind": "agent_judgment"}}}}
    value.update(changes)
    return value
