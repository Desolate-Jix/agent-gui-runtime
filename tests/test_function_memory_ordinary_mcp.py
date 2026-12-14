"""Offline ordinary MCP calls with a shared catalog and a new session per chat."""
from copy import deepcopy

import pytest

from app.core.instant_attachment_transport import InstantAttachmentTransport
from app.core.json_snapshot import read_json_snapshot, write_json_snapshot
from app.function_memory.automation_settings import set_learning_enabled
from app.instant_mcp import InstantCommand, build_server
from tests.test_automatic_plan_learning import _scene
from tests.test_automatic_plan_v2_learning import finish_reviewed
from tests.test_function_memory_capability_runtime import call


APP = {"executable_name": "records.exe"}
VISION = {"image_transport": "supported", "current_vision": "supported"}
CLICKS = [
    ("view", "View", "The View menu is open."),
    ("zoom", "Zoom", "The Zoom submenu is open."),
    ("zoom-in", "Zoom in", "The displayed zoom increased by one level."),
]


def test_reconnecting_to_completed_plan_marks_previous_images_and_keeps_opt_in(tmp_path):
    from tests.test_instant_mcp_http import HarmlessSession

    host = HarmlessSession(tmp_path)
    host.state.update(phase="stopped", target={"title": "Returns summary - Notepad"},
                      task_plan_run={"status": "completed", "run_id": "old",
                                     "history": [{"execution_request_id": "old-zoom"}]})
    set_learning_enabled(tmp_path / "memory-library", True)
    original = deepcopy(host.state)
    server = build_server(host)
    for tool in ("instant_start", "instant_status"):
        status = call(server, tool, {})
        evidence = status["session_evidence"]
        assert evidence["scope"] == "historical_session_only"
        assert evidence["live_observation"] is False
        assert evidence["for_new_task"]["tool"] == "instant_start"
        assert evidence["for_new_task"]["arguments"] == {"new_session": True}
        assert status["task_plan_run"] == original["task_plan_run"]
        assert status["automation_enabled"] is True
    assert host.state == original and not host.submissions
    host.state.update(phase="ready", host_alive=True, cleanup_verified=False, task_plan_run=None)
    live = call(server, "instant_start", evidence["for_new_task"]["arguments"])
    assert "session_evidence" not in live and live["automation_enabled"] is True


@pytest.mark.parametrize("change", [
    {"phase": "host_exited_without_cleanup_proof"}, {"cleanup_verified": False},
    {"pending_ids": ["unsettled"]}, {"host_alive": True}, {"pending_ids": None},
    {"next": "Check original input before continuing."},
])
def test_reconnect_does_not_suggest_new_start_over_unresolved_session(tmp_path, change):
    from tests.test_instant_mcp_http import HarmlessSession

    host = HarmlessSession(tmp_path)
    host.state.update(phase="stopped")
    host.state.update(change)
    response = call(build_server(host), "instant_start", {})
    assert "for_new_task" not in response["session_evidence"]
    assert response.get("next") == host.state.get("next")
    assert response["pending_ids"] == host.state["pending_ids"]
    assert not host.submissions


def chat(root, monkeypatch, name):
    scene = _scene(root / name, monkeypatch, enabled=False)
    scene.root = scene.co._memory_library_root = root / "memory-library"
    scene.reopen().requires_client_vision = True
    host = InstantAttachmentTransport(root, root, recognition_source="agent_current")
    host.session = scene.session
    monkeypatch.setattr(host, "_host_alive", lambda: True)
    monkeypatch.setattr("app.function_memory.invocation_admission._actual_application", lambda _: APP)
    write_json_snapshot(host.session / "report.json", {"phase": "ready"})
    scene.server = build_server(host)
    found = call(scene.server, "instant_memory", {"request": {"action": "discover", "application": APP}})
    assert not list((scene.session / "commands").glob("*.json"))
    return scene, found


def ordinary_command(guide):
    command = deepcopy(guide["command_template"])
    steps = []
    for step_id, goal, effect in CLICKS:
        step = deepcopy(guide["step_template"])
        step["step_id"] = step_id
        step["action"]["goal"] = goal
        step["verification"]["decision_condition"] = effect
        steps.append(step)
    command["request"]["plan"].update(title="Increase zoom by one level", steps=steps)
    command["request"]["vision_capabilities"] = VISION
    return command


def run_reviewed(scene, start):
    # Use the MCP validator and durable queue. Stand in for the desktop host by
    # handling the submitted control and supplying synthetic original receipts.
    queued = call(scene.server, "instant_run", {**start, "wait_ms": 0, "images": "none"})
    assert queued["status"] == "pending"
    request_id = start["request_id"]
    command = read_json_snapshot(scene.session / "commands" / (request_id + ".json"))
    assert command == start["command"]
    started = scene.runtime.control(command["request"], request_id)
    write_json_snapshot(scene.session / "responses" / (request_id + ".json"), {
        "status": "returned", "command": command, "result": started})
    receipt = call(scene.server, queued["next"]["tool"], queued["next"]["arguments"])
    scene.run_id = receipt["result"]["run_id"]
    final, originals = finish_reviewed(scene, async_receipt=True, persist_controls=True)
    assert final["status"] == "completed" and len(originals) == 3
    assert all(row["judged_by"] == "agent" for row in final["history"])
    return final


def test_opt_in_once_then_ordinary_click_plan_trial_and_reuse_in_fresh_chats(tmp_path, monkeypatch):
    set_learning_enabled(tmp_path / "memory-library", True)
    first, found = chat(tmp_path, monkeypatch, "learn")
    assert found["cards"] == []
    first_guide = found["when_no_match"]
    command = ordinary_command(first_guide)
    final = run_reviewed(first, {"request_id": "ordinary-zoom", "command": command})
    learning = final["automatic_learning"]
    assert learning["status"] == "saved_for_trial"
    assert learning["coverage"]["learned_step_ids"] == [key for key, _, _ in CLICKS]
    for mode, goal, baseline in (("trial", "把当前文档再放大一级", "110%"),
                                 ("reuse", "Make the new note one zoom level larger", "120%")):
        scene, found = chat(tmp_path, monkeypatch, mode)
        card, = found["cards"]
        assert card["revision_sha256"] == learning["revision_sha256"]
        assert card["recommended_mode"] == mode
        assert [step["verification"]["effect"] for step in card["steps"]] == [effect for _, _, effect in CLICKS]
        # Nonempty results keep the same click guidance without a second plan.
        assert found["when_no_match"]["step_template"] == first_guide["step_template"]
        assert "command_template" not in found["when_no_match"]
        task = {"goal": goal, "business_checks": [f"Verify one level above {baseline}", "Check its content is unchanged"]}
        prepared = call(scene.server, "instant_memory", {"request": {"action": "prepare",
            "application": APP, "memory_id": card["memory_id"], "revision_sha256": card["revision_sha256"],
            "mode": mode, "inputs": {}, "current_task": task, "start_request_id": "memory-intent-" + mode}})
        assert "vision_capabilities" not in prepared["start_call"]["command"]["request"]
        assert baseline not in str(prepared["plan"])
        assert prepared["plan"]["completion"]["verification"]["decision_condition"] == CLICKS[-1][2]
        final = run_reviewed(scene, prepared["start_call"])
        assert final["current_task"] == task
        assert final["function_outcome"]["fixed_ui_sequence_completed"] is True
        if mode == "trial":
            enable = final["function_activation"]["enable_call"]
            assert call(scene.server, enable["tool"], enable["arguments"])["status"] == "enabled"
        else:
            assert "function_activation" not in final


def test_ordinary_plan_guide_preserves_opt_in_input_and_capability_boundaries(tmp_path, monkeypatch):
    scene, off = chat(tmp_path, monkeypatch, "checks")
    assert "when_no_match" not in off
    set_learning_enabled(scene.root, True)
    unscoped = call(scene.server, "instant_memory", {"request": {"action": "discover"}})
    assert "when_no_match" not in unscoped
    scoped = call(scene.server, "instant_memory", {"request": {"action": "discover", "application": APP}})
    guide = scoped["when_no_match"]
    with pytest.raises(ValueError, match="task_plan_fields_invalid"):
        InstantCommand(**guide["command_template"]).command()
    command = ordinary_command(guide)
    request = command["request"]
    assert InstantCommand(**command).command() == command
    command["vision_capabilities"] = request.pop("vision_capabilities")
    with pytest.raises(ValueError, match="command fields do not match kind"):
        InstantCommand(**command).command()
    with pytest.raises(ValueError, match="task_plan_client_vision_capabilities_required"):
        scene.runtime.control(request, "missing-capabilities")
    assert not list((scene.session / "commands").glob("*.json"))
