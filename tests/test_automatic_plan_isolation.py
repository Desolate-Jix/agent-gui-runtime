"""Exercise the host's standalone entrypoints as well as plan settlement."""
from copy import deepcopy

import pytest

from app.function_memory.automatic_step import standalone_learning_command
from app.function_memory.catalog import FunctionMemoryCatalog
from tests.test_automatic_plan_learning import _scene, _start
from tests.test_automatic_plan_v2_learning import finish_reviewed, v2_plan
from tests.test_automatic_standalone_step import recorded, standalone


@pytest.mark.parametrize("async_receipt", [True, False])
def test_v2_ticket_neither_teaches_nor_consumes_standalone_memory(standalone, monkeypatch, async_receipt):
    from app.core.vision_admission_contract import AgentCommandVisionAdmissionError
    from app.vision.agent_command_jobs import AgentCommandJobs
    from app.vision.grounding_handoff import GroundingHandoffStore
    from app.vision.recognition_source import RecognitionSourceConfig
    from tests.test_task_plan_adaptive_review import review_request
    from types import SimpleNamespace

    s = standalone
    from app.execution.task_plan_admission import TaskPlanRuntime
    from app.learning_memory.workflow_runtime import WorkflowRuntime
    from tests.test_automatic_plan_learning import TARGET
    monkeypatch.setattr("app.function_memory.automatic_plan._application", lambda _: "records.exe")
    s.co._decision_service = None
    scene = SimpleNamespace(session=s.session, root=s.root, co=s.co, runtime=TaskPlanRuntime(
        s.session, s.co, owner_id="owner-1", target_identity=lambda: deepcopy(TARGET),
        reviewed_runtime=WorkflowRuntime(s.session, s.co)))
    plan = v2_plan(1)
    ticket = _start(scene, plan, "first-v2")["pending"]
    s.command = deepcopy(ticket["suggested_command"])
    original = ticket["execution_request_id"]
    assert standalone_learning_command(s.command, "ordinary-click")
    assert not standalone_learning_command(s.command, original)
    assert s.run(original, asynchronous=async_receipt)["status"] == "needs_review"
    assert not s.catalog.list()
    waiting = scene.runtime.tick(force=True)
    assert waiting["wait_reason"] == "verification_required"
    review = review_request(scene, waiting, SimpleNamespace(command_id=original, capture=s.after))
    review.update(step_id="step-0", verdict="failure")
    scene.runtime.control(review, "reject-v2")
    final = scene.runtime.control({"action": "continue", "run_id": scene.run_id,
        "wait_id": waiting["wait"]["wait_id"]}, "finish-v2")
    assert final["status"] == "failed" and not s.catalog.list()

    learned = s.run("ordinary-click")
    assert learned["status"] == "learned"
    ticket = _start(scene, plan, "next-v2")["pending"]
    again = ticket["execution_request_id"]
    assert ticket["suggested_command"] == s.command
    jobs = AgentCommandJobs(s.co, GroundingHandoffStore(s.session, owner_id="v2-route"),
        lambda: pytest.fail("unexpected grounding"), RecognitionSourceConfig(source="agent_current"))
    try:
        with pytest.raises(AgentCommandVisionAdmissionError):
            jobs.start(again, s.command, {"handle": 11, "process_id": 22}, {})
    finally:
        jobs.close()
    assert s.run(again, asynchronous=async_receipt)["status"] == "needs_review"
    assert "memory_target" not in s.calls[-1]
    assert s.catalog.get(learned["memory_id"])["status"] == "reviewed"


@pytest.mark.parametrize("where", ["literal", "email", "step_id"])
def test_dynamic_step_never_becomes_fixed_even_on_exact_repeat(tmp_path, monkeypatch, where):
    from app.judgment.condition_templates import make_record_id_template
    scene = _scene(tmp_path, monkeypatch)
    plan = v2_plan()
    step = plan["steps"][-1]
    if where == "literal":
        step["verification"] = {"kind": "agent_judgment", "review_policy": "always_main",
            "condition_binding": {"schema": "condition_binding.v1", "template": make_record_id_template(),
                "typed_parameters": {"record_id": {"source": "literal", "value": "PRIVATE-ACCOUNT-123"}}}}
    elif where == "email":
        plan["inputs"]["account"] = "PRIVATE-account@Example.COM"
        step["action"]["goal"] = "Choose private-account@example.com"
    else:
        plan["inputs"]["account"] = "PRIVATE-ACCOUNT-123"
        step["step_id"] = "open-private-account-123"
    _start(scene, plan, "learn-current")
    final, _ = finish_reviewed(scene)
    assert final["automatic_learning"]["coverage"]["learned_step_ids"] == ["step-0"]
    entry, = FunctionMemoryCatalog(scene.root / "function-memory").list()
    assert "private" not in str(entry["definition"]).lower()
    scene.reopen()
    again = _start(scene, plan, "repeat-current")
    assert again["automatic_learning"]["mode"] == "learn"


@pytest.mark.parametrize("no_condition, expected", [
    ([1], ["step-0"]), ([0], ["step-0", "step-1"]), ([0, 1], [])])
def test_learning_uses_longest_contiguous_observable_endpoint(tmp_path, monkeypatch, no_condition, expected):
    scene = _scene(tmp_path, monkeypatch)
    plan = v2_plan()
    for index in no_condition:
        del plan["steps"][index]["verification"]["decision_condition"]
    _start(scene, plan, "observable-endpoint")
    final, _ = finish_reviewed(scene)
    assert final["status"] == "completed"
    learning = final["automatic_learning"]
    assert learning["status"] == ("saved_for_trial" if expected else "no_fixed_controls")
    assert learning["coverage"]["learned_step_ids"] == expected
    if expected:
        entry = FunctionMemoryCatalog(scene.root / "function-memory").get(learning["memory_id"])
        assert entry["definition"]["plan"]["completion"]["step_id"] == expected[-1]
