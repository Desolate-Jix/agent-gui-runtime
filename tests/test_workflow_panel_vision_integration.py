"""Explicit vision declarations reach the original maintained execution path."""
from copy import deepcopy

import pytest

from app.core.json_snapshot import read_json_snapshot
from tests.helpers.run_evidence import live_session, query_plan, task_runtime
from tests.test_agent_command_jobs import env, _wait
from tests.test_workflow_trial import services, WORKFLOW
from tests.test_workflow_runtime import runtime_scene


@pytest.mark.parametrize("read_only", [False, True])
def test_workflow_control_forwards_declaration_through_runner_and_trial(runtime_scene, read_only):
    runtime, trials, run, session, _ = runtime_scene
    if read_only:
        saved = trials.programs.load(WORKFLOW, run["program_id"])
        definition = deepcopy(saved["definition"])
        definition["steps"][0]["action"] = {"kind": "read_text", "goal": "Read current result"}
        edited = trials.programs.save(WORKFLOW, saved["content_sha256"], definition, "save-read")
        reviewed = deepcopy(edited["definition"])
        reviewed["steps"][0]["review_status"] = "reviewed"
        saved = trials.programs.save(WORKFLOW, edited["content_sha256"], reviewed, "review-read")
        run = trials.start(WORKFLOW, saved["program_id"], "search", {"query": "current"}, "start-read")
    caps = {"image_transport": "supported", "current_vision": "supported"}
    started = runtime.control({"action": "run", "run_id": run["run_id"], "mode": "until_wait",
                               "vision_capabilities": caps}, "declared-workflow-run")
    assert started["wait_reason"] == "execution_pending"
    ticket = trials.status(run["run_id"])["pending"]
    original = read_json_snapshot(session / "commands" / (ticket["execution_request_id"] + ".json"))
    assert original == ticket["suggested_command"]
    if read_only:
        assert original["kind"] == "read_text" and "vision_capabilities" not in original
    else:
        assert original["kind"] == "input_sequence"
        assert original["vision_capabilities"]["image_transport"] == "supported"
        assert original["vision_capabilities"]["current_vision"] == "supported"
        assert original["vision_capabilities"]["delegate_vision"] == "unknown"


@pytest.mark.parametrize("read_only", [False, True])
def test_task_plan_declaration_reaches_original_command_without_affecting_read_text(tmp_path, read_only):
    session, _, _, _ = live_session(tmp_path)
    runtime = task_runtime(session)
    caps = {"image_transport": "supported", "current_vision": "supported"}
    started = runtime.control({"action": "start", "plan": query_plan(read_only=read_only),
                               "vision_capabilities": caps}, "declared-start")
    ticket = runtime.backend.status(started["run_id"])["pending"]
    original = read_json_snapshot(session / "commands" / (ticket["execution_request_id"] + ".json"))
    assert original == ticket["suggested_command"]
    if read_only:
        assert original["kind"] == "read_text" and "vision_capabilities" not in original
    else:
        assert original["kind"] == "input_sequence"
        assert original["vision_capabilities"]["image_transport"] == "supported"
        assert original["vision_capabilities"]["current_vision"] == "supported"
        assert original["vision_capabilities"]["delegate_vision"] == "unknown"


@pytest.mark.parametrize("declared", [False, True])
def test_declaration_controls_original_memory_miss_handoff_without_input(env, declared):
    jobs, coordinator, _ = env
    reference = {"recipe_id": "target-recipe-" + "a" * 64,
                 "interface_key": "search", "state_key": "results"}
    command = {"kind": "step", "operation": "execute_recognition_plan",
               "request": {"goal": "Open", "target_memory": reference}}
    coordinator.prepare_memory_grounding = lambda **kwargs: (
        None, {"status": "miss", "reason": "visible_row_missing", "grounding_goal": "Open current result"})
    if not declared:
        jobs.capture_current = lambda: pytest.fail("unknown capabilities must not capture for handoff")
    caps = {"image_transport": "supported", "current_vision": "supported"} if declared else {}
    jobs.start("original-memory-miss", command, {"handle": 100, "process_id": 200}, caps)
    status = _wait(jobs, "original-memory-miss", "awaiting_grounding" if declared else "failed")
    assert jobs._jobs["original-memory-miss"].command == command
    if declared:
        assert status["pending_grounding"]["goal"] == "Open current result"
        jobs.cancel("original-memory-miss")
        assert _wait(jobs, "original-memory-miss", "cancelled")["action_executed"] is False
    else:
        assert status["error"]["code"] == "capability_unknown"
        assert status["pending_grounding"] is None and status["action_executed"] is False
    assert coordinator.calls == []
