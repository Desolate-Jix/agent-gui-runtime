"""Function memory uses the real owner/receipt route; no desktop or API calls."""
from contextlib import contextmanager
from copy import deepcopy
import json
from threading import Condition
from types import SimpleNamespace

import pytest

from app.core.receipt_action import _receipt_action
from app.core.recognition_dispatch import local_receipt_zero_input_verified
from app.function_memory.grounding import (
    authenticate_function_memory_grounding, memory_grounding_rejection_verified,
)
from tests.test_local_step_timings import timed_scene
from tests.test_memory_grounding_execution import memory_scene, _target


def _command(reference, *, kind="click"):
    action = {"kind": "click", "goal": "Search", "target_memory": deepcopy(reference)}
    if kind == "input_sequence":
        action = {"kind": kind, "field_goal": "Search", "target_memory": deepcopy(reference),
            "text": "new range", "clear_existing": True, "submit_search": False}
    check = {"contract_version": "workflow_image_check.v1", "reference_sha256": "b" * 64,
        "reference_size": [800, 600], "template_bbox": [1, 1, 40, 30],
        "search_roi": [1, 1, 40, 30], "threshold": .95}
    verification = {"kind": "agent_judgment", "image_check": check}
    plan = {"schema_version": "task_plan.v3", "title": "Reuse table creation", "goal": "Create a table",
        "inputs": {}, "steps": [{"step_id": "select", "action": action, "verification": verification}],
        "completion": {"step_id": "select", "verification": deepcopy(verification)},
        "function_memory": {"schema_version": "function_memory_binding.v1", "memory_id": "excel-table",
            "revision_sha256": "c" * 64, "mode": "reuse"}}
    context = {"schema": "action_review_context.v1", "plan": plan, "step_id": "select",
        "run_id": "trial-" + "d" * 64, "attempt_id": "trial-exec-select", "budget_ms": 60000}
    command = {"kind": "step", "operation": "execute_recognition_plan",
        "request": {"goal": "Search", "target_memory": deepcopy(reference)}, "action_review": context}
    if kind == "input_sequence":
        command = {"kind": kind, "request": {key: deepcopy(value) for key, value in action.items() if key != "kind"},
            "action_review": context}
    return command


def _capability(command):
    return authenticate_function_memory_grounding(command, command["action_review"]["attempt_id"], lambda *_: True)


def _execute(coordinator, command, **kwargs):
    return coordinator.execute_local_step(target_window_handle=321, target_process_id=12,
        operation="execute_recognition_plan", request=command["request"],
        action_review=command["action_review"], function_memory_grounding=_capability(command), **kwargs)


def _proxy(coordinator, command, monkeypatch):
    from app.vision.agent_command_jobs import _CoordinatorProxy
    from app.execution import action_review
    calls = []
    def prohibited(*args, **kwargs):
        raise AssertionError("memory grounding must not invoke a model review")
    monkeypatch.setattr(action_review, "review_preflight", prohibited)
    manager = SimpleNamespace(coordinator=coordinator, _condition=Condition(),
        _update=lambda *args, **kwargs: None, _remaining_action_review=lambda *_: 60,
        field_review_plan_validator=lambda execution_id, context: execution_id == command["action_review"]["attempt_id"]
            and context == command["action_review"],
        _begin_dispatch=lambda *args: calls.append("begin") or 1,
        _record_receipt=lambda *args: calls.append("receipt"),
        _record_unknown=lambda *args: calls.append("unknown"))
    job = SimpleNamespace(manager=manager, command=command, command_id=command["action_review"]["attempt_id"],
        action_review=command["action_review"], action_review_deadline_ns=10**30,
        learning_context=None, cancelled=False, workflow_bindings=None)
    return _CoordinatorProxy(job), calls


@pytest.mark.parametrize("validator", [None, lambda *_: False])
def test_memory_grounding_requires_live_original_plan_validator(memory_scene, validator):
    command = _command(memory_scene[0])
    with pytest.raises(ValueError, match="original_plan_unverified"):
        authenticate_function_memory_grounding(command, "trial-exec-select", validator)
    with pytest.raises(ValueError, match="original_plan_unverified"):
        authenticate_function_memory_grounding(command, "other-attempt", lambda *_: True)
    ordinary = deepcopy(command)
    del ordinary["action_review"]["plan"]["function_memory"]
    assert authenticate_function_memory_grounding(ordinary, "trial-exec-select", None) is None


@pytest.mark.parametrize("status", ["miss", "ambiguous", "unsupported"])
def test_memory_miss_closes_real_owner_without_input_or_model(timed_scene, memory_scene, monkeypatch, status):
    from app.execution import local_direct_step as direct
    co, state, _, _ = timed_scene
    command = _command(memory_scene[0])
    monkeypatch.setattr(co, "prepare_memory_grounding", lambda **kwargs:
        (None, {"status": status, "reason": "target_absent", "candidate": None}), raising=False)
    @contextmanager
    def input_scope(**kwargs):
        state.events.append("input_scope")
        yield
    monkeypatch.setattr(direct, "_local_operator_input_scope", input_scope)
    receipt = _execute(co, command)
    assert memory_grounding_rejection_verified(receipt, command=command, execution_id="trial-exec-select")
    assert local_receipt_zero_input_verified(receipt)
    assert _receipt_action(receipt, "execute_recognition_plan") is False
    assert not {"route", "model_prepare", "configuration_load", "input_scope"}.intersection(state.events)
    assert state.events.count("capture") == 1
    assert receipt["request"]["target_memory"] == command["request"]["target_memory"]
    persisted = list((co._runtime_output_root / "local-direct-steps").glob("*/report.json"))
    assert len(persisted) == 1
    assert json.loads(persisted[0].read_text(encoding="utf-8"))["local_input_scope_closed"] is True


@pytest.mark.parametrize("change", ["scope", "input", "context", "capture", "resolution", "command", "eid"])
def test_memory_zero_input_proof_rejects_incomplete_or_changed_evidence(timed_scene, memory_scene, monkeypatch, change):
    co, _, _, _ = timed_scene
    command = _command(memory_scene[0])
    monkeypatch.setattr(co, "prepare_memory_grounding", lambda **kwargs:
        (None, {"status": "miss", "reason": "target_absent"}), raising=False)
    receipt = _execute(co, command)
    supplied_command, execution_id = deepcopy(command), "trial-exec-select"
    if change == "scope":
        receipt["local_input_scope_closed"] = False
    elif change == "input":
        receipt["action_executed"] = None
    elif change == "context":
        receipt["function_memory_grounding_rejection"]["action_review"]["step_id"] = "foreign"
    elif change == "capture":
        receipt["capture"]["sha256"] = "0" * 64
    elif change == "resolution":
        receipt["memory_resolution"]["status"] = "matched"
    elif change == "command":
        supplied_command["request"]["goal"] = "Other"
    else:
        execution_id = "foreign-attempt"
    assert not memory_grounding_rejection_verified(receipt, command=supplied_command, execution_id=execution_id)


def test_function_memory_claim_cannot_skip_review_without_host_capability(timed_scene, memory_scene):
    co, state, _, _ = timed_scene
    command = _command(memory_scene[0])
    with pytest.raises(ValueError, match="host_required"):
        co.execute_local_step(target_window_handle=321, target_process_id=12,
            operation="execute_recognition_plan", request=command["request"], action_review=command["action_review"])
    assert not {"begin", "route", "model_prepare", "capture"}.intersection(state.events)


def test_mixed_plan_ordinary_step_retains_original_model_review(timed_scene, memory_scene, monkeypatch):
    from app.execution import action_review
    from app.core.vision_admission_contract import AgentCommandError
    co, state, _, _ = timed_scene
    command = _command(memory_scene[0])
    del command["request"]["target_memory"]
    del command["action_review"]["plan"]["steps"][0]["action"]["target_memory"]
    assert authenticate_function_memory_grounding(command, "trial-exec-select", None) is None
    proxy, _ = _proxy(co, command, monkeypatch)
    calls = []
    monkeypatch.setattr(action_review, "review_preflight", lambda *_: calls.append("model_preflight")
        or {"ready": False, "reason": "ordinary_model_required"})
    with pytest.raises(AgentCommandError, match="ordinary_model_required"):
        proxy.execute_local_step(target_window_handle=321, target_process_id=12,
            operation="execute_recognition_plan", request=command["request"])
    assert calls == ["model_preflight"]
    assert "route" not in state.events


@pytest.mark.parametrize("binding_version", ["v1", "v2"])
@pytest.mark.parametrize("mode", ["trial", "reuse"])
def test_authenticated_memory_hit_skips_preflight_and_uses_existing_route(
        timed_scene, memory_scene, monkeypatch, binding_version, mode):
    from app.execution import action_review
    co, state, _, _ = timed_scene
    co._decision_service = None
    memory_scene[1]["frame"]["window_identity"].update(handle=321, process_id=12, process_create_time=123.5)
    target = _target(memory_scene)
    monkeypatch.setattr(co, "prepare_memory_grounding", lambda **kwargs: (target, deepcopy(memory_scene[1])), raising=False)
    command = _command(memory_scene[0])
    binding = command["action_review"]["plan"]["function_memory"]
    binding.update(schema_version="function_memory_binding." + binding_version, mode=mode)
    if binding_version == "v2":
        binding["prepared_context"] = {}
    proxy, calls = _proxy(co, command, monkeypatch)
    @contextmanager
    def review_scope(service, *, context=None, **kwargs):
        assert context is None
        yield None
    monkeypatch.setattr(action_review, "action_review_scope", review_scope)
    receipt = proxy.execute_local_step(target_window_handle=321, target_process_id=12,
        operation="execute_recognition_plan", request=proxy._job.command["request"])
    assert receipt["phase"] == "returned"
    assert calls == ["begin", "receipt"]
    assert state.events.count("route") == 1
    assert not {"configuration_load", "model_prepare"}.intersection(state.events)


def test_proxy_memory_miss_keeps_reference_and_never_enters_recognition(timed_scene, memory_scene, monkeypatch):
    co, state, _, _ = timed_scene
    command = _command(memory_scene[0])
    resolutions = []
    def resolve(**kwargs):
        resolutions.append(kwargs)
        return None, {"status": "miss", "reason": "target_absent"}
    monkeypatch.setattr(co, "prepare_memory_grounding", resolve, raising=False)
    proxy, calls = _proxy(co, command, monkeypatch)
    receipt = proxy.execute_local_step(target_window_handle=321, target_process_id=12,
        operation="execute_recognition_plan", request=command["request"])
    assert len(resolutions) == 1
    assert calls == ["begin", "receipt"]
    assert memory_grounding_rejection_verified(receipt, command=command)
    assert not {"route", "configuration_load", "model_prepare"}.intersection(state.events)


def test_input_sequence_first_memory_miss_preserves_all_zero_input_receipts(timed_scene, memory_scene, monkeypatch):
    from app.execution.input_sequence import run_input_sequence
    from app.learning_memory.workflow_trial import _actual_action_executed
    co, state, _, _ = timed_scene
    command = _command(memory_scene[0], kind="input_sequence")
    monkeypatch.setattr(co, "prepare_memory_grounding", lambda **kwargs:
        (None, {"status": "ambiguous", "reason": "duplicate_targets"}), raising=False)
    proxy, _ = _proxy(co, command, monkeypatch)
    result = run_input_sequence(proxy, {"handle": 321, "process_id": 12}, command["request"],
        action_review=command["action_review"])
    assert result["status"] == "interrupted"
    assert result["action_executed"] is False
    assert len(result["steps"]) == 1
    assert _actual_action_executed(result) is False
    assert memory_grounding_rejection_verified(result["steps"][0]["receipt"], command=command)
    assert not {"route", "configuration_load", "model_prepare"}.intersection(state.events)


def test_memory_dispatch_exception_stays_unknown_without_replay(timed_scene, memory_scene, monkeypatch):
    co, state, _, _ = timed_scene
    memory_scene[1]["frame"]["window_identity"].update(handle=321, process_id=12, process_create_time=123.5)
    target = _target(memory_scene)
    monkeypatch.setattr(co, "prepare_memory_grounding", lambda **kwargs: (target, deepcopy(memory_scene[1])), raising=False)
    proxy, calls = _proxy(co, _command(memory_scene[0]), monkeypatch)
    state.error_at = "route"
    with pytest.raises(RuntimeError):
        proxy.execute_local_step(target_window_handle=321, target_process_id=12,
            operation="execute_recognition_plan", request=proxy._job.command["request"])
    assert calls == ["begin", "unknown"]
    assert state.events.count("route") == 1


@pytest.mark.parametrize("kind", ["click", "input_sequence"])
def test_memory_miss_is_accepted_by_original_intervention_zero_input_gate(
        timed_scene, memory_scene, monkeypatch, tmp_path, kind):
    from app.execution.task_plan_intervention import zero_input_verified
    co, _, _, _ = timed_scene
    command = _command(memory_scene[0], kind=kind)
    monkeypatch.setattr(co, "prepare_memory_grounding", lambda **kwargs:
        (None, {"status": "miss", "reason": "target_absent"}), raising=False)
    proxy, _ = _proxy(co, command, monkeypatch)
    if kind == "click":
        result = proxy.execute_local_step(target_window_handle=321, target_process_id=12,
            operation="execute_recognition_plan", request=command["request"])
    else:
        from app.execution.input_sequence import run_input_sequence
        result = run_input_sequence(proxy, {"handle": 321, "process_id": 12}, command["request"],
            action_review=command["action_review"])
    session = tmp_path / "session"
    (session / "responses").mkdir(parents=True)
    (session / "commands").mkdir()
    execution_id = command["action_review"]["attempt_id"]
    (session / "commands" / (execution_id + ".json")).write_text(json.dumps(command), encoding="utf-8")
    (session / "responses" / (execution_id + ".json")).write_text(
        json.dumps({"command": command, "status": "returned", "result": result}), encoding="utf-8")
    state = {"target_identity": {"handle": 321, "process_id": 12, "process_create_time": 123.5}}
    pending = {"execution_request_id": execution_id, "suggested_command": command}
    assert zero_input_verified(SimpleNamespace(session=session), state, pending)
