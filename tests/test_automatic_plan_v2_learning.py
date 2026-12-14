"""Reviewed v2 originals can teach fixed controls without becoming v3 runs."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from app.core.json_snapshot import read_json_snapshot, write_json_snapshot
from app.function_memory.automation_settings import set_learning_enabled
from app.function_memory.catalog import FunctionMemoryCatalog
from app.function_memory.service import FunctionMemoryService
from tests.test_automatic_plan_learning import _finish, _original, _plan, _scene, _start
from tests.test_task_plan_adaptive_review import review_request


def v2_plan(count=2):
    value = _plan(semantic=True)
    value.pop("goal")
    value.pop("completion")
    value["schema_version"] = "task_plan.v2"
    first = value["steps"][0]
    value["steps"] = [{**deepcopy(first), "step_id": "step-" + str(index)} for index in range(count)]
    for index, step in enumerate(value["steps"]):
        step["action"]["goal"] = "Open tools" if index == 0 else "Choose the current command " + str(index)
        step["verification"]["review_policy"] = "always_main"
    return value


def finish_reviewed(scene, *, unproven_steps=(), async_receipt=False, verdict="success", persist_controls=False):
    from tests.test_session_input_task_plan import control
    submit = (lambda request, request_id: control(scene, request, request_id)) if persist_controls else scene.runtime.control
    originals = []
    while True:
        step_id = scene.runtime.backend.status(scene.run_id)["pending"]["step_id"]
        original = _original(scene, native=False, unproven_click=step_id in unproven_steps,
            async_receipt=async_receipt)
        originals.append(original)
        waiting = scene.runtime.tick(force=True)
        assert waiting["wait_reason"] == "verification_required"
        assert waiting.get("automatic_learning", {}).get("status") != "saved_for_trial"
        request = review_request(scene, waiting, original)
        request.update(step_id=step_id, verdict=verdict)
        submit(request, "review-" + original.command_id)
        final = submit({"action": "continue", "run_id": scene.run_id,
            "wait_id": waiting["wait"]["wait_id"]}, "continue-" + original.command_id)
        if final["status"] in {"completed", "failed", "cancelled"}:
            return final, originals
        if final.get("pending") is None:
            assert scene.runtime.tick(force=True)["wait_reason"] == "execution_pending"


@pytest.mark.parametrize("async_receipt", [False, True])
def test_v2_original_main_reviews_learn_trial_enable_and_reuse_with_fresh_task_data(
        tmp_path, monkeypatch, async_receipt):
    scene = _scene(tmp_path, monkeypatch)
    plan = v2_plan()
    plan["inputs"] = {"current_record": "PRIVATE-FIRST-RECORD"}
    from app.judgment.condition_templates import make_record_id_template
    plan["steps"][-1]["verification"] = {"kind": "agent_judgment", "review_policy": "always_main",
        "condition_binding": {"schema": "condition_binding.v1", "template": make_record_id_template(),
            "typed_parameters": {"record_id": {"source": "input", "name": "current_record"}}}}
    plan["title"] = "Complete the current business task for PRIVATE-FIRST-RECORD"
    first = _start(scene, plan, "reviewed-v2-learn")
    assert first["automatic_learning"]["source_plan_schema_version"] == "task_plan.v2"
    assert "action_review" not in first["pending"]["suggested_command"]
    source = scene.runtime.backend._source(scene.runtime.backend.status(scene.run_id))["plan"]
    assert source == plan and "goal" not in source and "completion" not in source
    source_path = scene.runtime.backend._source_path(scene.runtime.backend.status(scene.run_id)["plan_id"])
    source_bytes = source_path.read_bytes()
    final, originals = finish_reviewed(scene, async_receipt=async_receipt)
    learned = final["automatic_learning"]
    assert learned["status"] == "saved_for_trial"
    assert learned["coverage"] == {"source_plan_schema_version": "task_plan.v2",
        "source_step_ids": ["step-0", "step-1"], "learned_step_ids": ["step-0", "step-1"],
        "full_source_plan": True, "omitted_steps": []}
    assert all(row["judged_by"] == "agent" for row in final["history"])
    assert all("goal_completion" not in row for row in final["history"])
    catalog = FunctionMemoryCatalog(scene.root / "function-memory")
    entry = catalog.get(learned["memory_id"])
    assert entry["status"] == "reviewed"
    service = FunctionMemoryService(SimpleNamespace(session=scene.session, data_root=scene.session.parent),
        library_root=scene.root)
    with pytest.raises(ValueError, match="validation_run_not_completed"):
        service.handle({"action": "enable", "memory_id": entry["memory_id"],
            "revision_sha256": entry["revision_sha256"], "validation_run_id": scene.run_id})
    assert catalog.get(entry["memory_id"])["status"] == "reviewed"
    assert entry["definition"]["plan"]["schema_version"] == "task_plan.v3"
    assert "PRIVATE-FIRST-RECORD" not in str(entry["definition"])
    assert [step["verification"] for step in entry["definition"]["plan"]["steps"]] == [
        step["verification"] for step in plan["steps"]]
    immutable = {path: path.read_bytes() for path in scene.session.rglob("*") if path.is_file() and
        any(part in path.parts for part in ("commands", "responses", "agent-commands", "captures", "task-plan-reviews", "task-plan-sources"))}
    for index, (mode, expected) in enumerate((("trial", "trial_passed_enabled"), ("reuse", "reused")), 1):
        scene.reopen()
        current = deepcopy(plan)
        current["inputs"]["current_record"] = "PRIVATE-CURRENT-RECORD-" + str(index)
        current["title"] = "A paraphrased task for " + current["inputs"]["current_record"]
        started = _start(scene, current, "reviewed-v2-next-" + str(index))
        assert started["automatic_learning"]["mode"] == mode
        selected = scene.runtime.backend._source(scene.runtime.backend.status(scene.run_id))["plan"]
        assert selected["schema_version"] == "task_plan.v3" and selected["inputs"] == current["inputs"]
        assert all("target_memory" in step["action"] for step in selected["steps"])
        assert scene.co._decision_service is None
        finished, _ = finish_reviewed(scene, async_receipt=async_receipt)
        assert finished["automatic_learning"]["status"] == expected
        assert all(row["judged_by"] == "agent" for row in finished["history"])
        before = len(list(scene.session.glob("commands/*.json")))
        assert _start(scene, current, "reviewed-v2-next-" + str(index))["status"] == "completed"
        assert len(list(scene.session.glob("commands/*.json"))) == before
    assert all(path.read_bytes() == raw for path, raw in immutable.items())
    assert source_path.read_bytes() == source_bytes
    assert len(list(scene.session.glob("commands/*.json"))) == 6


def test_v2_partial_learning_saves_only_one_contiguous_function_and_exposes_omissions(tmp_path, monkeypatch):
    scene = _scene(tmp_path, monkeypatch)
    plan = v2_plan(3)
    _start(scene, plan, "partial-v2")
    final, _ = finish_reviewed(scene, unproven_steps={"step-1"})
    learning = final["automatic_learning"]
    assert learning["status"] == "saved_for_trial" and learning["learned_clicks"] == 1
    coverage = learning["coverage"]
    assert coverage["full_source_plan"] is False
    assert coverage["source_step_ids"] == ["step-0", "step-1", "step-2"]
    assert coverage["learned_step_ids"] == ["step-0"]
    assert {row["step_id"] for row in coverage["omitted_steps"]} == {"step-1", "step-2"}
    catalog = FunctionMemoryCatalog(scene.root / "function-memory")
    entry = catalog.get(learning["memory_id"])
    assert [step["step_id"] for step in entry["definition"]["plan"]["steps"]] == ["step-0"]
    assert entry["definition"]["plan"]["completion"]["step_id"] == "step-0"
    assert "other task steps must be handled separately" in str(entry["definition"]["function_contract"]["agent_prepares"])
    card, = catalog.discover("records.exe")["cards"]
    assert card["execution_scope"] == "fixed_ui_sequence" and card["eligibility"]["automatic_prepare"] is True
    # A partial function is discoverable, never silently substituted for the
    # caller's entire original plan or joined across its unlearned middle step.
    scene.reopen()
    started = _start(scene, plan, "partial-v2-next")
    assert started["automatic_learning"]["mode"] == "learn"
    assert "target_memory" not in started["pending"]["suggested_command"]["request"]


@pytest.mark.parametrize("failure", ["pending_review", "main_failure", "unknown_input", "off"])
def test_v2_unverified_failed_unknown_or_opted_out_originals_never_teach(tmp_path, monkeypatch, failure):
    scene = _scene(tmp_path, monkeypatch)
    _start(scene, v2_plan(1), "unverified-v2")
    if failure == "off":
        set_learning_enabled(scene.root, False)
        final, _ = finish_reviewed(scene)
        assert final["automatic_learning"]["status"] == "turned_off"
    elif failure == "main_failure":
        final, _ = finish_reviewed(scene, verdict="failure")
        assert final["status"] == "failed"
    else:
        original = _original(scene, native=False, status="unknown" if failure == "unknown_input" else "success")
        waiting = scene.runtime.tick(force=True)
        assert waiting["wait_reason"] == "verification_required" and waiting["history"] == []
        if failure == "unknown_input":
            assert "review" not in waiting.get("caller_controls", {})
            with pytest.raises(ValueError):
                scene.runtime.control({"action": "review", "run_id": scene.run_id, "step_id": "step-0",
                    "execution_request_id": original.command_id, "verdict": "success",
                    "reason": "Cannot turn unknown input into success", "evidence_sha256": original.capture["sha256"]},
                    "invalid-v2-review")
        assert scene.runtime.tick(force=True) is None
        assert len(list(scene.session.glob("commands/*.json"))) == 1
    assert FunctionMemoryCatalog(scene.root / "function-memory").list() == []


def test_v2_native_completion_without_original_main_reviews_is_not_a_learning_source(tmp_path, monkeypatch):
    scene = _scene(tmp_path, monkeypatch)
    plan = _plan()
    plan["schema_version"] = "task_plan.v2"
    plan.pop("goal")
    plan.pop("completion")
    _start(scene, plan, "native-v2")
    final, _ = _finish(scene)
    assert final["status"] == "completed"
    assert final["automatic_learning"]["status"] == "learning_incomplete"
    assert final["automatic_learning"]["reason"] == "function_memory_validation_main_review_required"
    assert FunctionMemoryCatalog(scene.root / "function-memory").list() == []


def test_v2_learning_rechecks_the_original_raw_receipt_after_main_validation(tmp_path, monkeypatch):
    scene = _scene(tmp_path, monkeypatch)
    _start(scene, v2_plan(1), "rewritten-v2")
    validate = FunctionMemoryService._validated_run_plan
    rewritten = []
    def validated_then_rewritten(service, run_id, **kwargs):
        frozen = validate(service, run_id, **kwargs)
        if not rewritten:
            state = scene.runtime.backend.status(run_id)
            request_id = state["history"][0]["execution_request_id"]
            path = scene.session / "responses" / (request_id + ".json")
            raw = read_json_snapshot(path)
            raw["result"]["response"]["data"]["result"]["click_result"]["clicked"] = False
            write_json_snapshot(path, raw)
            rewritten.append(path)
        return frozen
    monkeypatch.setattr(FunctionMemoryService, "_validated_run_plan", validated_then_rewritten)
    final, _ = finish_reviewed(scene)
    assert final["status"] == "completed" and rewritten
    assert final["automatic_learning"]["status"] != "saved_for_trial"
    assert FunctionMemoryCatalog(scene.root / "function-memory").list() == []


def test_v2_current_data_in_one_target_does_not_become_a_permanent_function(tmp_path, monkeypatch):
    scene = _scene(tmp_path, monkeypatch)
    plan = v2_plan()
    plan["inputs"] = {"record": "PRIVATE-CURRENT-RECORD"}
    plan["steps"][1]["action"]["goal"] = "Select PRIVATE-CURRENT-RECORD"
    _start(scene, plan, "variable-target-v2")
    final, _ = finish_reviewed(scene)
    coverage = final["automatic_learning"]["coverage"]
    assert coverage["learned_step_ids"] == ["step-0"]
    assert coverage["omitted_steps"] == [{"step_id": "step-1", "reason": "current_task_values_in_fixed_semantics"}]
    entry = FunctionMemoryCatalog(scene.root / "function-memory").get(final["automatic_learning"]["memory_id"])
    assert "PRIVATE-CURRENT-RECORD" not in str(entry["definition"])
    assert entry["definition"]["parameters"] == {}


def test_v2_initial_opt_out_does_not_register_or_learn_the_reviewed_plan(tmp_path, monkeypatch):
    scene = _scene(tmp_path, monkeypatch, enabled=False)
    _start(scene, v2_plan(1), "opted-out-v2")
    original = _original(scene, native=False)
    waiting = scene.runtime.tick(force=True)
    scene.runtime.control(review_request(scene, waiting, original), "opted-out-main-review")
    final = scene.runtime.control({"action": "continue", "run_id": scene.run_id,
        "wait_id": waiting["wait"]["wait_id"]}, "opted-out-continue")
    assert final["status"] == "completed" and "automatic_learning" not in final
    assert not list(scene.session.glob("**/automatic-learning/*.json"))
    assert FunctionMemoryCatalog(scene.root / "function-memory").list() == []


@pytest.mark.parametrize("version", [2, 3])
def test_learning_rechecks_original_main_review_before_publication(tmp_path, monkeypatch, version):
    scene = _scene(tmp_path, monkeypatch)
    plan = v2_plan(1) if version == 2 else _plan(semantic=True)
    if version == 3:
        plan["steps"][0]["verification"]["review_policy"] = "always_main"
        plan["completion"]["verification"] = deepcopy(plan["steps"][0]["verification"])
    _start(scene, plan, "rewritten-main-v" + str(version))
    validate = FunctionMemoryService._validated_run_plan
    rewritten = []
    def validated_then_rewritten(service, run_id, **kwargs):
        frozen = validate(service, run_id, **kwargs)
        if not rewritten:
            path, = scene.session.glob("task-plan-reviews/*.json")
            raw = read_json_snapshot(path)
            raw["reason"] = "Substituted Main review after settlement"
            write_json_snapshot(path, raw)
            rewritten.append(path)
        return frozen
    monkeypatch.setattr(FunctionMemoryService, "_validated_run_plan", validated_then_rewritten)
    final, _ = finish_reviewed(scene)
    assert final["status"] == "completed" and rewritten
    assert final["automatic_learning"]["status"] == "learning_incomplete"
    assert final["automatic_learning"]["reason"] == "function_memory_validation_evidence_changed"
    assert FunctionMemoryCatalog(scene.root / "function-memory").list() == []


def test_v2_learned_function_can_be_discovered_prepared_and_trialled_without_decision(tmp_path, monkeypatch):
    scene = _scene(tmp_path, monkeypatch)
    _start(scene, v2_plan(), "discoverable-v2")
    learned, _ = finish_reviewed(scene)
    host = SimpleNamespace(session=scene.session, data_root=scene.session.parent)
    manager = FunctionMemoryService(host, library_root=scene.root)
    card, = manager.handle({"action": "discover", "application": "records.exe"})["cards"]
    assert card["memory_id"] == learned["automatic_learning"]["memory_id"]
    monkeypatch.setattr("app.function_memory.invocation_admission._actual_application",
        lambda *_: {"executable_name": "records.exe"})
    prepared = manager.handle({"action": "prepare", "memory_id": card["memory_id"],
        "revision_sha256": card["revision_sha256"], "mode": "trial", "inputs": {}, "prepared_context": {},
        "application": {"executable_name": "records.exe"}, "start_request_id": "memory-intent-v2-discovered-trial",
        "current_task": {"goal": "A different task using the same menu controls",
            "business_checks": ["Inspect the current task's new result"]}})
    scene.reopen()
    scene.runtime.requires_client_vision = True
    start = prepared["start_call"]
    assert "vision_capabilities" not in start["command"]["request"]
    admitted = scene.runtime.control(start["command"]["request"], start["request_id"])
    scene.run_id = admitted["run_id"]
    command = admitted["pending"]["suggested_command"]
    assert "action_review" in command and "target_memory" in command["request"]
    assert scene.co._decision_service is None
    final, _ = finish_reviewed(scene)
    assert final["function_outcome"]["fixed_ui_sequence_completed"] is True
    assert final["function_activation"]["business_checks"] == ["Inspect the current task's new result"]
    enabled = manager.handle(final["function_activation"]["enable_call"]["arguments"]["request"])
    assert enabled["memory"]["status"] == "enabled"


@pytest.mark.parametrize("coverage_mode", ["full", "partial", "none"])
def test_v2_learning_coverage_preserves_strict_original_input_settlement(tmp_path, monkeypatch, coverage_mode):
    from tests.test_session_input_task_plan import control
    from tests.test_session_input_terminal import inspect
    scene = _scene(tmp_path, monkeypatch)
    scene.root = tmp_path / "memory-library"
    scene.co._memory_library_root = scene.root
    set_learning_enabled(scene.root, True)
    scene.reopen()
    plan = v2_plan(2 if coverage_mode == "partial" else 1)
    plan["inputs"] = {"order_reference": "original-order-9210"}
    started = control(scene, {"action": "start", "plan": plan}, "terminal-v2-start")
    scene.run_id = started["run_id"]
    unproven = {"step-1"} if coverage_mode == "partial" else {"step-0"} if coverage_mode == "none" else ()
    final, originals = finish_reviewed(scene, unproven_steps=unproven, persist_controls=True)
    assert final["automatic_learning"]["coverage"]["full_source_plan"] is (coverage_mode == "full")
    assert final["automatic_learning"]["status"] == ("no_fixed_controls" if coverage_mode == "none" else "saved_for_trial")
    before = {path: path.read_bytes() for path in scene.session.rglob("*") if path.is_file()}
    proof = inspect(scene.session)
    assert proof["input_terminal_settlement_verified"] is True
    assert all(proof["commands"][item.command_id]["action_executed"] is True for item in originals)
    assert before == {path: path.read_bytes() for path in scene.session.rglob("*") if path.is_file()}
    if coverage_mode != "none":
        card, = FunctionMemoryCatalog(scene.root / "function-memory").discover()["cards"]
        assert card["current_inputs_required"] == [] and card["parameters"] == {}
    if coverage_mode == "full":
        scene.reopen()
        next_plan = deepcopy(plan)
        next_plan["inputs"] = {}
        trial = control(scene, {"action": "start", "plan": next_plan}, "terminal-trial-no-inputs")
        scene.run_id = trial["run_id"]
        assert trial["automatic_learning"]["mode"] == "trial"
        verified, _ = finish_reviewed(scene, persist_controls=True)
        assert verified["automatic_learning"]["status"] == "trial_passed_enabled"
        assert inspect(scene.session)["input_terminal_settlement_verified"] is True


@pytest.mark.parametrize("damage", ["fake_full", "unknown_step", "missing_omission", "memory", "extra"])
def test_v2_malformed_partial_coverage_never_weakens_the_terminal_gate(tmp_path, monkeypatch, damage):
    from app.core.task_plan_input_terminal import _automatic_start
    scene = _scene(tmp_path, monkeypatch)
    source_plan = v2_plan()
    _start(scene, source_plan, "partial-proof-v2")
    _, _ = finish_reviewed(scene, unproven_steps={"step-1"})
    state = scene.runtime.backend.status(scene.run_id)
    source = scene.runtime.backend._source(state)
    path = scene.runtime.backend._path(scene.run_id).parent / "automatic-learning" / (scene.run_id + ".json")
    journal = read_json_snapshot(path)
    outcome = journal["outcome"]
    if damage == "fake_full":
        outcome["coverage"]["full_source_plan"] = True
    elif damage == "unknown_step":
        outcome["coverage"]["learned_step_ids"] = ["unknown-step"]
    elif damage == "missing_omission":
        outcome["coverage"]["omitted_steps"] = []
    elif damage == "memory":
        outcome["memory_id"] = "auto-plan-" + "0" * 64
    else:
        outcome["coverage"]["ignored"] = True
    with pytest.raises(ValueError, match="automatic_learning_outcome"):
        _automatic_start(journal, state, source, source_plan)


@pytest.mark.parametrize("existing_status", ["reviewed", "enabled", "disabled"])
def test_v2_partial_function_reuses_an_existing_identical_single_step_revision(tmp_path, monkeypatch, existing_status):
    scene = _scene(tmp_path, monkeypatch)
    _start(scene, v2_plan(1), "single-fixed-v2")
    first, _ = finish_reviewed(scene)
    catalog = FunctionMemoryCatalog(scene.root / "function-memory")
    if existing_status == "enabled":
        scene.reopen()
        _start(scene, v2_plan(1), "single-fixed-v2-trial")
        trial, _ = finish_reviewed(scene)
        assert trial["automatic_learning"]["status"] == "trial_passed_enabled"
    elif existing_status == "disabled":
        catalog.disable(first["automatic_learning"]["memory_id"], first["automatic_learning"]["revision_sha256"])
    scene.reopen()
    _start(scene, v2_plan(2), "larger-partial-v2")
    partial, _ = finish_reviewed(scene, unproven_steps={"step-1"})
    if existing_status == "disabled":
        assert partial["automatic_learning"]["status"] == "learning_incomplete"
        assert partial["automatic_learning"]["reason"] == "automatic_learning_existing_fixed_function_changed"
    else:
        assert partial["automatic_learning"]["status"] == "saved_for_trial"
        assert partial["automatic_learning"]["memory_id"] == first["automatic_learning"]["memory_id"]
        assert partial["automatic_learning"]["revision_sha256"] == first["automatic_learning"]["revision_sha256"]
    assert catalog.get(first["automatic_learning"]["memory_id"])["status"] == existing_status
    assert len(catalog.list()) == 1
