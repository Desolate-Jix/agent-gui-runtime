"""A handoff to ordinary execution must not repeat a finished learned action."""
from copy import deepcopy

import pytest

from app.core.json_snapshot import write_json_snapshot
from app.function_memory.authoring import propose_step
from tests.test_function_memory_authoring import original
from tests.test_function_memory_capability_runtime import PREPARED, complete
from tests.test_function_memory_invocation import begin_prepared, m, prepare, revised
from tests.test_function_memory_verification import complete_memory_original
from tests.test_task_plan_adaptive_review import successor_request


def _parent(m, original, *, field=False):
    inputs = {}
    if field:
        definition = m.service.catalog.get(m.binding["memory_id"])["definition"]
        session, _, receipt, response, _, request = original
        response["command"] = {"kind": "input_sequence", "request": {"field_goal": "Search", "text": "Old report",
            "clear_existing": True, "submit_search": True}}
        result = response["result"]
        result.update(status="completed", interrupted_at=None, completed_steps=["focus", "type", "check_input", "search"],
            steps=[{"name": "focus", "operation": "execute_recognition_plan", "status": "returned",
                    "action_executed": True, "receipt": deepcopy(result)}])
        write_json_snapshot(receipt, response)
        candidate = propose_step(session, m.service.library_root, request)
        definition["parameters"] = candidate["parameters"]
        definition["plan"]["steps"][0]["action"] = candidate["step"]["action"]
        inputs["text"] = "Quarterly revenue"
        revised(m, definition)
    prepared = m.service.handle(prepare(m, inputs=inputs))
    s = begin_prepared(m, prepared)
    _, terminal = complete(s)
    assert terminal["status"] == terminal["runner_state"] == "completed"
    assert terminal["history"][0]["action_executed"] is True
    request = successor_request(s)
    request["vision_capabilities"] = {"current_vision": "supported", "image_transport": "supported"}
    action = deepcopy(prepared["plan"]["steps"][0]["action"])
    assert action.pop("target_memory")
    request["plan"]["inputs"] = inputs
    request["plan"]["steps"][0]["action"] = action
    return s, request


@pytest.mark.parametrize("field", [False, True])
def test_plain_successor_cannot_reissue_completed_memory_action(m, original, field):
    s, request = _parent(m, original, field=field)
    if field:
        request["plan"]["steps"][0]["action"]["text"] = "Quarterly revenue"
        request["plan"]["inputs"] = {}
    before = set((s.session / "commands").glob("*.json"))
    with pytest.raises(ValueError, match="task_plan_successor_completed_input_replay_forbidden"):
        s.runtime.control(request, "replay-as-ordinary")
    assert set((s.session / "commands").glob("*.json")) == before
    # A rejected plan must not consume the parent's successor slot.
    request["plan"]["steps"][0]["action"] = {"kind": "click", "goal": "Open the next report"}
    result = s.runtime.control(request, "valid-suffix")
    assert result["successor_of"] == s.run_id and result["wait_reason"] == "execution_pending"
    assert len(list((s.session / "commands").glob("*.json"))) == len(before) + 1


def test_distinct_bound_controls_can_share_a_goal(m, original):
    s, request = _parent(m, original)
    definition = m.service.catalog.get(m.binding["memory_id"])["definition"]
    session, _, _, _, _, annotation = original
    candidate = propose_step(session, m.service.library_root, {**annotation, "target_bbox": [46, 12, 15, 15]})
    step = definition["plan"]["steps"][-1]
    assert step["action"]["goal"] == candidate["step"]["action"]["goal"]
    assert step["action"]["target_memory"] != candidate["step"]["action"]["target_memory"]
    step["action"] = candidate["step"]["action"]
    definition["plan"]["steps"] = [step]
    revised(m, definition)
    request["plan"] = m.service.handle({"action": "compile", **m.binding, "inputs": {},
        "prepared_context": PREPARED, "mode": "trial"})["plan"]
    result = s.runtime.control(request, "different-recipe")
    assert result["successor_of"] == s.run_id and result["wait_reason"] == "execution_pending"


def test_cancelled_run_protects_completed_prefix_even_late_in_successor(m):
    prepared = m.service.handle(prepare(m))
    s = begin_prepared(m, prepared)
    complete_memory_original(s)
    assert s.runtime.tick(force=True)["wait_reason"] == "execution_pending"
    s.runtime.control({"action": "cancel", "run_id": s.run_id}, "cancel-at-second-step")
    complete_memory_original(s)
    terminal = s.runtime.tick(force=True)
    assert terminal["runner_state"] == "cancelled" and terminal["history"][0]["verdict"] == "success"
    request = successor_request(s)
    request["vision_capabilities"] = {"current_vision": "supported", "image_transport": "supported"}
    goal = prepared["plan"]["steps"][0]["action"]["goal"]
    request["plan"]["steps"].append({"step_id": "late-replay", "action": {"kind": "click", "goal": goal},
        "verification": {"kind": "agent_judgment"}})
    with pytest.raises(ValueError, match="task_plan_successor_completed_input_replay_forbidden"):
        s.runtime.control(request, "bad-suffix")
    assert len(list((s.session / "commands").glob("*.json"))) == 2


@pytest.mark.parametrize("change", ["target", "text"])
def test_different_control_or_new_value_is_not_a_replay(m, original, change):
    s, request = _parent(m, original, field=change == "text")
    if change == "text":
        request["plan"]["inputs"]["text"] = "Quarterly costs"
    else:
        request["plan"]["steps"][0]["action"]["target"] = {"control_type": "Button", "name": "Other record"}
    result = s.runtime.control(request, "valid-suffix")
    assert result["successor_of"] == s.run_id and result["wait_reason"] == "execution_pending"
