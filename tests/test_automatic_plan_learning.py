"""Normal task-plan admission learns/replays without a second input executor.

Only the desktop/process and optional Decision boundaries are fixtures. The
queue, original receipts, verification, catalog and restart paths are real.
"""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

import numpy as np
from PIL import Image
import pytest

from app.core.json_snapshot import read_json_snapshot, write_json_snapshot
from app.execution.task_plan_admission import TaskPlanRuntime
from app.function_memory.automation_settings import set_learning_enabled
from app.function_memory.catalog import FunctionMemoryCatalog
from app.learning_memory.workflow_runtime import WorkflowRuntime
from tests.test_task_plan_adaptive_review import OfflineAssessment, review_request
from tests.test_task_plan_runner import complete_original


TARGET = {"handle": 11, "process_id": 22, "process_create_time": 33.0}
PNG_FIXTURES = Path(__file__).parent / "fixtures" / "function_button_contexts"


def _plan(*, semantic=False, with_input=False):
    check = ({"kind": "agent_judgment", "decision_condition": "The requested result is visible."}
             if semantic else {"kind": "native_condition", "condition": {"text": "Ready", "control_type": "Text"}})
    value = {"schema_version": "task_plan.v3", "title": "Open record tools", "goal": "The requested result is visible.",
        "inputs": {"query": "First task value"} if with_input else {},
        "steps": [{"step_id": "step-0", "action": {"kind": "click", "goal": "Open record tools"},
                   "verification": deepcopy(check)}],
        "completion": {"step_id": "step-0", "verification": deepcopy(check)}}
    if with_input:
        value["steps"].insert(0, {"step_id": "search", "action": {"kind": "input_sequence",
            "field_goal": "Search records", "text": {"source": "input", "name": "query"},
            "clear_existing": True, "submit_search": True}, "verification": deepcopy(check)})
    return value


def _scene(tmp_path, monkeypatch, *, enabled=True, decision=None, historical=False, grid=False):
    session, root = tmp_path / "session", tmp_path / "library"
    for directory in ("commands", "responses", "captures", "agent-commands"):
        (session / directory).mkdir(parents=True)
    set_learning_enabled(root, enabled)
    monkeypatch.setattr("app.function_memory.automatic_plan._application", lambda _: "records.exe")
    # Avoid optional OCR/model downloads; the stored/current pixels are real.
    monkeypatch.setattr("app.learning_memory.button_text._read_rows", lambda *_args: ())
    co = SimpleNamespace(_memory_library_root=root, _decision_service=decision)
    state = SimpleNamespace(session=session, root=root, co=co, historical=historical, grid=grid)
    def reopen():
        reviewed = WorkflowRuntime(session, co)
        state.runtime = TaskPlanRuntime(session, co, owner_id="owner-1",
            target_identity=lambda: deepcopy(TARGET), reviewed_runtime=reviewed)
        return state.runtime
    state.reopen = reopen
    reopen()
    return state


def _start(scene, plan, request_id):
    result = scene.runtime.control({"action": "start", "plan": deepcopy(plan)}, request_id)
    scene.run_id = result["run_id"]
    return result


def _original(scene, *, native=True, status="success", unproven_click=False, async_receipt=False):
    original = complete_original(scene, native=native, status=status)
    if scene.historical:
        with Image.open(PNG_FIXTURES / "attempt23-before.png") as image:
            before = np.asarray(image.convert("RGB"))
        with Image.open(PNG_FIXTURES / "attempt23-after.png") as image:
            after = np.asarray(image.convert("RGB"))
        point = {"x": 135, "y": 128}
    else:
        before = np.full((240, 360, 3), 235, np.uint8)
        rng = np.random.default_rng(11)
        before[60:80, 146:174] = rng.integers(0, 180, (20, 28, 3), dtype=np.uint8)
        before[60:80, 78:114] = rng.integers(0, 180, (20, 36, 3), dtype=np.uint8)
        if scene.grid:
            before[::20] = 60
            before[:, ::50] = 60
        after = before.copy()
        after[60:84, 250:290] = rng.integers(30, 160, (24, 40, 3), dtype=np.uint8)
        point = {"x": 160, "y": 70}
    width, height = before.shape[1], before.shape[0]
    def frame(path, pixels, name):
        Image.fromarray(pixels).save(path)
        return {"capture_id": name, "image_path": str(path), "sha256": sha256(path.read_bytes()).hexdigest(),
            "window_identity": deepcopy(TARGET), "window_rect": [0, 0, width, height],
            "image_size": {"width": width, "height": height}, "window_size": {"width": width, "height": height},
            "application": {"executable_name": "records.exe"}}
    before_frame = frame(original.before, before, original.command_id+"-before")
    after_frame = frame(original.after, after, original.command_id+"-after")
    result, receipt = original.result, original.receipt
    fact = {"contract_version": "windows_native_identity_observation_v1", "provider": "windows_native_identity",
        "status": "observed", "target_window_handle": TARGET["handle"], "process_id": TARGET["process_id"],
        "process_create_time": TARGET["process_create_time"], "executable_path": r"C:\Apps\records.exe"}
    result.update(contract_version="local_direct_step_v1", capture=before_frame, target_identity=fact,
        operation="execute_recognition_plan", local_input_scope_closed=True,
        finished_at="2026-12-05T00:00:00+00:00", request={"click_kind": "single"},
        target_window_geometry={"coordinate_space": "screen_pixels", "rect_format": "ltrb",
                                "rect": [0, 0, width, height]})
    result["observation"]["source"] = "post_action"
    result["observation"]["capture"] = after_frame
    if native:
        result["observation"]["condition"]["after_sha256"] = after_frame["sha256"]
    data = result["response"]["data"]["result"]
    data.update(selected_click_point=point, selected_click_point_coordinate_space="capture_image_pixels",
        live_capture=deepcopy(before_frame), click_result={"clicked": not unproven_click,
            "window_point": point, "screen_point": point, "window_handle": TARGET["handle"],
            "button": "left", "click_count": 1,
            "down": {"cursor": point, "button": "left", "state": "down"},
            "up": {"cursor": point, "button": "left", "state": "up"}})
    if original.pending["suggested_command"]["kind"] == "input_sequence":
        result["steps"][0]["receipt"].update(target_identity=deepcopy(fact), observation=deepcopy(result["observation"]))
    receipt["observation"] = after_frame
    if async_receipt:
        terminal = {"contract_version": "agent_command.v1", "command_id": original.command_id,
            "status": "completed", "result": deepcopy(result), "observation": deepcopy(result["observation"]),
            "action_executed": True}
        write_json_snapshot(scene.session / "agent-commands" / (original.command_id+".json"), terminal)
        receipt["result"] = {"contract_version": "agent_command.v1", "command_id": original.command_id,
                             "status": "running"}
    write_json_snapshot(scene.session / "responses" / (original.command_id+".json"), receipt)
    original.capture = after_frame
    return original


def _finish(scene, *, native=True, unproven_click=False, async_receipt=False):
    originals = []
    while True:
        original = _original(scene, native=native, unproven_click=unproven_click, async_receipt=async_receipt)
        originals.append(original)
        result = scene.runtime.tick(force=True)
        assert result is not None
        if result["wait_reason"] != "execution_pending":
            return result, originals


@pytest.mark.parametrize("with_input", [False, True])
def test_normal_start_completion_restart_trial_enable_and_reuse_keep_original_proofs(
        tmp_path, monkeypatch, with_input):
    scene = _scene(tmp_path, monkeypatch)
    plan = _plan(with_input=with_input)
    first = _start(scene, plan, "learn-start")
    assert first["automatic_learning"]["mode"] == "learn"
    learned, originals = _finish(scene)
    assert learned["status"] == learned["runner_state"] == "completed"
    assert learned["automatic_learning"]["status"] == "saved_for_trial"
    memory_id = learned["automatic_learning"]["memory_id"]
    catalog = FunctionMemoryCatalog(scene.root / "function-memory")
    entry = catalog.get(memory_id)
    assert entry["status"] == "reviewed"
    assert entry["definition"]["plan"]["completion"] == plan["completion"]
    assert [step["verification"] for step in entry["definition"]["plan"]["steps"]] == [
        step["verification"] for step in plan["steps"]]
    assert "target_memory" in entry["definition"]["plan"]["steps"][-1]["action"]
    assert all(row["judged_by"] == "native_condition" for row in learned["history"])
    immutable = {str(item): item.read_bytes() for original in originals
        for item in (original.before, original.after, scene.session / "responses" / (original.command_id+".json"))}

    for request_id, mode, outcome in (("normal-trial", "trial", "trial_passed_enabled"),
                                      ("normal-reuse", "reuse", "reused")):
        scene.reopen()
        current_plan = deepcopy(plan)
        if with_input:
            current_plan["inputs"]["query"] = request_id+" task data"
        started = _start(scene, current_plan, request_id)
        assert started["automatic_learning"]["mode"] == mode
        source = scene.runtime.backend._source(scene.runtime.backend.status(scene.run_id))["plan"]
        assert source["inputs"] == current_plan["inputs"]
        assert source["completion"] == plan["completion"]
        assert source["function_memory"]["mode"] == mode
        final, _ = _finish(scene)
        assert final["status"] == final["runner_state"] == "completed"
        assert final["automatic_learning"]["status"] == outcome
        assert all(row["judged_by"] == "native_condition" for row in final["history"])
        assert catalog.get(memory_id)["status"] == "enabled"
        replay = _start(scene, current_plan, request_id)
        assert replay["status"] == "completed"
    assert all(Path(path).read_bytes() == raw for path, raw in immutable.items())
    assert len(list(scene.session.glob("commands/*.json"))) == len(plan["steps"])*3


def test_historical_original_pngs_can_learn_without_inventing_an_image_business_rule(tmp_path, monkeypatch):
    scene = _scene(tmp_path, monkeypatch, historical=True)
    plan = _plan()
    _start(scene, plan, "historical-start")
    final, _ = _finish(scene)
    assert final["automatic_learning"]["status"] == "saved_for_trial"
    catalog = FunctionMemoryCatalog(scene.root / "function-memory")
    entry = catalog.get(final["automatic_learning"]["memory_id"])
    assert entry["definition"]["plan"]["steps"][0]["verification"] == plan["steps"][0]["verification"]
    assert entry["definition"]["plan"]["completion"] == plan["completion"]


def test_semantic_rules_still_reach_the_original_authenticated_decision_after_learning(tmp_path, monkeypatch):
    decision = OfflineAssessment(disposition="continue")
    scene = _scene(tmp_path, monkeypatch, decision=decision)
    plan = _plan(semantic=True)
    for index in range(3):
        scene.reopen()
        _start(scene, plan, "semantic-"+str(index))
        final, _ = _finish(scene, native=False)
        assert final["status"] == "completed"
        assert final["history"][0]["judged_by"] == "decision"
        assert len(decision.calls) == index+1
        assert decision.calls[-1]["condition"] == plan["steps"][0]["verification"]["decision_condition"]
    assert final["automatic_learning"]["status"] == "reused"


def test_inline_input_values_are_parameterized_and_the_next_normal_start_uses_fresh_data(tmp_path, monkeypatch):
    scene = _scene(tmp_path, monkeypatch)
    plan = _plan(with_input=True)
    plan["inputs"] = {"field_1": "Existing parameter"}
    plan["steps"][0]["action"]["text"] = "Private first value"
    _start(scene, plan, "inline-learn")
    learned, _ = _finish(scene)
    catalog = FunctionMemoryCatalog(scene.root / "function-memory")
    entry = catalog.get(learned["automatic_learning"]["memory_id"])
    definition = entry["definition"]
    assert "Private first value" not in str(definition)
    assert definition["plan"]["steps"][0]["action"]["text"] == {"source": "input", "name": "field_1_"}
    assert definition["parameters"]["field_1_"] == {"type": "string", "required": True}
    scene.reopen()
    plan["steps"][0]["action"]["text"] = "Private second value"
    started = _start(scene, plan, "inline-trial")
    assert started["automatic_learning"]["mode"] == "trial"
    assert started["pending"]["suggested_command"]["request"]["text"] == "Private second value"
    final, _ = _finish(scene)
    assert final["automatic_learning"]["status"] == "trial_passed_enabled"


@pytest.mark.parametrize("inline", [False, True])
@pytest.mark.parametrize("field", ["goal", "decision_condition"])
def test_automatic_learning_does_not_persist_current_values_inside_fixed_semantics(
        tmp_path, monkeypatch, inline, field):
    from app.function_memory import automatic
    decision = OfflineAssessment(disposition="continue")
    scene = _scene(tmp_path, monkeypatch, decision=decision)
    plan = _plan(with_input=True, semantic=field == "decision_condition")
    private = "PRIVATE-CURRENT-RECORD-731"
    if inline:
        plan["inputs"] = {}
        plan["steps"][0]["action"]["text"] = private
    else:
        plan["inputs"]["query"] = private
    if field == "goal":
        plan["goal"] = "The requested record " + private + " is visible."
    else:
        rule = {"kind": "agent_judgment", "decision_condition": "The detail belongs to " + private + "."}
        for step in plan["steps"]:
            step["verification"] = deepcopy(rule)
        plan["completion"]["verification"] = deepcopy(rule)
    suggestions = []
    original_suggest = automatic.suggest_runtime_click
    def tracked_suggest(*args, **kwargs):
        suggestions.append(args)
        return original_suggest(*args, **kwargs)
    monkeypatch.setattr(automatic, "suggest_runtime_click", tracked_suggest)
    _start(scene, plan, "private-semantics-start")
    final, originals = _finish(scene, native=field != "decision_condition")
    assert final["status"] == final["runner_state"] == "completed"
    assert final["automatic_learning"]["status"] == "learning_incomplete"
    assert final["automatic_learning"]["reason"] == "automatic_learning_task_values_in_fixed_semantics"
    assert suggestions == []
    assert FunctionMemoryCatalog(scene.root / "function-memory").list() == []
    immutable = {path: path.read_bytes() for original in originals for path in (
        original.before, original.after, scene.session / "responses" / (original.command_id + ".json"))}
    assert _start(scene, plan, "private-semantics-start")["status"] == "completed"
    assert len(list(scene.session.glob("commands/*.json"))) == len(plan["steps"])
    assert all(path.read_bytes() == raw for path, raw in immutable.items())


def test_automatic_learning_keeps_input_bound_condition_placeholders_for_fresh_task_values(tmp_path, monkeypatch):
    from app.judgment.condition_templates import make_record_id_template
    decision = OfflineAssessment(disposition="continue")
    scene = _scene(tmp_path, monkeypatch, decision=decision)
    plan = _plan(with_input=True, semantic=True)
    # This equals template syntax and parameter metadata, never literal prose.
    plan["inputs"]["query"] = "record_id"
    rule = {"kind": "agent_judgment", "condition_binding": {"schema": "condition_binding.v1",
        "template": make_record_id_template(), "typed_parameters": {
            "record_id": {"source": "input", "name": "query"}}}}
    for step in plan["steps"]:
        step["verification"] = deepcopy(rule)
    plan["completion"]["verification"] = deepcopy(rule)
    _start(scene, plan, "template-learning-start")
    final, _ = _finish(scene, native=False)
    assert final["automatic_learning"]["status"] == "saved_for_trial"
    entry = FunctionMemoryCatalog(scene.root / "function-memory").get(final["automatic_learning"]["memory_id"])
    assert entry["definition"]["parameters"] == {"query": {"type": "string", "required": True}}
    assert entry["definition"]["plan"]["steps"][-1]["verification"] == rule
    scene.reopen()
    plan["inputs"]["query"] = "CURRENT-SECOND-RECORD"
    started = _start(scene, plan, "template-fresh-trial")
    assert started["automatic_learning"]["mode"] == "trial"
    final, _ = _finish(scene, native=False)
    assert final["automatic_learning"]["status"] == "trial_passed_enabled"
    assert "CURRENT-SECOND-RECORD" in decision.calls[-1]["condition"]
    assert '"record_id"' not in decision.calls[-1]["condition"]


def test_restart_with_original_pending_start_id_consumes_the_same_receipt_once(tmp_path, monkeypatch):
    scene = _scene(tmp_path, monkeypatch)
    plan = _plan()
    started = _start(scene, plan, "restart-pending")
    original = _original(scene)
    scene.reopen()
    replay = _start(scene, plan, "restart-pending")
    assert replay["run_id"] == started["run_id"]
    final = replay if replay["status"] == "completed" else scene.runtime.tick(force=True)
    assert final["status"] == "completed"
    assert final["automatic_learning"]["status"] == "saved_for_trial"
    assert final["history"][0]["execution_request_id"] == original.command_id
    assert len(list(scene.session.glob("commands/*.json"))) == 1


def test_disabled_automatic_memory_keeps_normal_recognition_and_is_not_reenabled(tmp_path, monkeypatch):
    scene = _scene(tmp_path, monkeypatch)
    plan = _plan()
    _start(scene, plan, "learn-before-disable")
    learned, _ = _finish(scene)
    catalog = FunctionMemoryCatalog(scene.root / "function-memory")
    entry = catalog.get(learned["automatic_learning"]["memory_id"])
    catalog.disable(entry["memory_id"], entry["revision_sha256"])
    scene.reopen()
    started = _start(scene, plan, "disabled-normal-start")
    assert "automatic_learning" not in started
    command = started["pending"]["suggested_command"]
    assert "target_memory" not in command["request"]
    final, _ = _finish(scene)
    assert final["status"] == "completed" and "automatic_learning" not in final
    assert catalog.get(entry["memory_id"])["status"] == "disabled"


def test_original_always_main_policy_still_requires_review_and_continue_on_every_route(tmp_path, monkeypatch):
    scene = _scene(tmp_path, monkeypatch, decision=OfflineAssessment(disposition="continue"))
    plan = _plan(semantic=True)
    plan["steps"][0]["verification"]["review_policy"] = "always_main"
    plan["completion"]["verification"] = deepcopy(plan["steps"][0]["verification"])
    for index, outcome in enumerate(("saved_for_trial", "trial_passed_enabled", "reused")):
        scene.reopen()
        _start(scene, plan, "always-main-"+str(index))
        original = _original(scene, native=False)
        waiting = scene.runtime.tick(force=True)
        assert waiting["wait_reason"] == "verification_required" and waiting["history"] == []
        reviewed = scene.runtime.control(review_request(scene, waiting, original), "main-review-"+str(index))
        assert reviewed["status"] == "completed" and reviewed["runner_state"] == "waiting"
        assert reviewed["automatic_learning"].get("status") != outcome
        final = scene.runtime.control({"action": "continue", "run_id": scene.run_id,
            "wait_id": waiting["wait"]["wait_id"]}, "main-continue-"+str(index))
        assert final["runner_state"] == "completed" and final["automatic_learning"]["status"] == outcome
    assert len(list(scene.session.glob("commands/*.json"))) == 3


@pytest.mark.parametrize("async_receipt", [False, True], ids=["direct-receipt", "async-terminal"])
def test_receipt_rewritten_between_business_validation_and_region_learning_is_not_saved(
        tmp_path, monkeypatch, async_receipt):
    from app.function_memory.service import FunctionMemoryService
    scene = _scene(tmp_path, monkeypatch)
    _start(scene, _plan(), "rewrite-after-validation")
    original = _original(scene, async_receipt=async_receipt)
    validate = FunctionMemoryService._validated_run_plan
    rewritten = []
    def validated_then_rewritten(service, run_id):
        frozen = validate(service, run_id)
        if not rewritten:
            path = scene.session / ("agent-commands" if async_receipt else "responses") / (original.command_id+".json")
            receipt = read_json_snapshot(path)
            data = receipt["result"]["response"]["data"]["result"]
            # A different valid, textured control in the same original PNG.
            # All new point fields agree, but none belong to the settled proof.
            point = {"x": 96, "y": 70}
            data["selected_click_point"] = point
            for key in ("window_point", "screen_point"):
                data["click_result"][key] = point
            for key in ("down", "up"):
                data["click_result"][key]["cursor"] = point
            write_json_snapshot(path, receipt)
            rewritten.append(path)
        return frozen
    monkeypatch.setattr(FunctionMemoryService, "_validated_run_plan", validated_then_rewritten)
    final = scene.runtime.tick(force=True)
    assert final["status"] == "completed" and rewritten
    assert final["automatic_learning"]["status"] != "saved_for_trial"
    assert FunctionMemoryCatalog(scene.root / "function-memory").list() == []
    assert len(list(scene.session.glob("commands/*.json"))) == 1


def test_original_async_terminal_can_learn_trial_enable_and_reuse_without_rewriting_receipts(tmp_path, monkeypatch):
    scene = _scene(tmp_path, monkeypatch)
    plan = _plan()
    frozen = {}
    for index, outcome in enumerate(("saved_for_trial", "trial_passed_enabled", "reused")):
        scene.reopen()
        _start(scene, plan, "async-plan-"+str(index))
        final, originals = _finish(scene, async_receipt=True)
        assert final["status"] == "completed" and final["automatic_learning"]["status"] == outcome
        for original in originals:
            for directory in ("responses", "agent-commands"):
                path = scene.session / directory / (original.command_id+".json")
                frozen[str(path)] = path.read_bytes()
    assert all(Path(path).read_bytes() == raw for path, raw in frozen.items())
    assert len(list(scene.session.glob("commands/*.json"))) == 3


def test_separate_final_business_condition_requires_its_own_review_during_automatic_trial(tmp_path, monkeypatch):
    scene = _scene(tmp_path, monkeypatch)
    plan = _plan()
    plan["completion"]["verification"] = {"kind": "agent_judgment",
        "decision_condition": "The displayed result belongs to this task's current data."}
    for index, outcome in enumerate(("saved_for_trial", "trial_passed_enabled")):
        scene.reopen()
        _start(scene, plan, "separate-goal-"+str(index))
        original = _original(scene)
        waiting = scene.runtime.tick(force=True)
        assert waiting["wait_reason"] == "verification_required" and waiting["history"] == []
        assert waiting["review_packet"]["reason"] == "goal_completion_required"
        assert waiting["review_packet"]["completion"]["verification"] == plan["completion"]["verification"]
        scene.runtime.control(review_request(scene, waiting, original), "separate-goal-review-"+str(index))
        final = scene.runtime.control({"action": "continue", "run_id": scene.run_id,
            "wait_id": waiting["wait"]["wait_id"]}, "separate-goal-continue-"+str(index))
        assert final["runner_state"] == "completed" and final["automatic_learning"]["status"] == outcome
        assert final["history"][0]["goal_completion"]["proof"] == "main_review"
    assert len(list(scene.session.glob("commands/*.json"))) == 2


@pytest.mark.parametrize("enabled,unproven", [(False, False), (True, True)])
def test_opt_out_or_unproven_dispatched_point_never_saves_a_function(tmp_path, monkeypatch, enabled, unproven):
    scene = _scene(tmp_path, monkeypatch, enabled=enabled)
    _start(scene, _plan(), "no-learning-start")
    final, _ = _finish(scene, unproven_click=unproven)
    assert final["status"] == "completed"
    if enabled:
        assert final["automatic_learning"]["status"] == "no_fixed_controls"
    else:
        assert "automatic_learning" not in final
    assert FunctionMemoryCatalog(scene.root / "function-memory").list() == []
    assert len(list(scene.session.glob("commands/*.json"))) == 1


def test_trial_cannot_enable_from_click_success_when_original_business_condition_is_unproven(tmp_path, monkeypatch):
    scene = _scene(tmp_path, monkeypatch)
    plan = _plan()
    _start(scene, plan, "learn-condition")
    learned, _ = _finish(scene)
    scene.reopen()
    started = _start(scene, plan, "trial-condition")
    assert started["automatic_learning"]["mode"] == "trial"
    original = _original(scene, native=False)
    waiting = scene.runtime.tick(force=True)
    assert waiting["wait_reason"] == "verification_required" and waiting["history"] == []
    assert waiting["automatic_learning"].get("status") != "trial_passed_enabled"
    catalog = FunctionMemoryCatalog(scene.root / "function-memory")
    assert catalog.get(learned["automatic_learning"]["memory_id"])["status"] == "reviewed"
    assert read_json_snapshot(scene.session / "responses" / (original.command_id+".json")) == original.receipt
    assert scene.runtime.tick(force=True) is None
    assert len(list(scene.session.glob("commands/*.json"))) == 2


def test_same_start_id_keeps_the_pinned_trial_route_after_learning_is_switched_off(tmp_path, monkeypatch):
    scene = _scene(tmp_path, monkeypatch)
    plan = _plan()
    _start(scene, plan, "learn-before-toggle")
    _finish(scene)
    scene.reopen()
    started = _start(scene, plan, "pinned-trial")
    assert started["automatic_learning"]["mode"] == "trial"
    before = scene.runtime.backend.status(scene.run_id)
    set_learning_enabled(scene.root, False)
    retried = _start(scene, plan, "pinned-trial")
    assert retried["run_id"] == started["run_id"]
    assert retried["pending"] == before["pending"]
    assert retried["automatic_learning"]["mode"] == "trial"
    assert len(list(scene.session.glob("commands/*.json"))) == 2


def test_switching_learning_off_during_trial_does_not_enable_or_repeat_finished_input(tmp_path, monkeypatch):
    scene = _scene(tmp_path, monkeypatch)
    plan = _plan()
    _start(scene, plan, "learn-before-off")
    learned, _ = _finish(scene)
    scene.reopen()
    _start(scene, plan, "trial-before-off")
    set_learning_enabled(scene.root, False)
    final, _ = _finish(scene)
    assert final["status"] == "completed" and final["automatic_learning"]["status"] == "turned_off"
    entry = FunctionMemoryCatalog(scene.root / "function-memory").get(learned["automatic_learning"]["memory_id"])
    assert entry["status"] == "reviewed"
    assert len(list(scene.session.glob("commands/*.json"))) == 2


def test_unique_grid_cell_is_not_saved_as_a_fixed_control_after_business_success(tmp_path, monkeypatch):
    scene = _scene(tmp_path, monkeypatch, grid=True)
    _start(scene, _plan(), "grid-data-start")
    final, _ = _finish(scene)
    assert final["status"] == "completed"
    assert final["automatic_learning"]["status"] == "no_fixed_controls"
    assert FunctionMemoryCatalog(scene.root / "function-memory").list() == []


@pytest.mark.parametrize("status", ["failure", "partial", "unknown"])
def test_failed_partial_or_unknown_original_input_never_saves_or_dispatches_again(tmp_path, monkeypatch, status):
    scene = _scene(tmp_path, monkeypatch)
    _start(scene, _plan(), "failed-original-start")
    original = _original(scene, status=status)
    result = scene.runtime.tick(force=True)
    assert result["status"] != "completed"
    assert FunctionMemoryCatalog(scene.root / "function-memory").list() == []
    for index in range(2):
        scene.runtime.control({"action": "status", "run_id": scene.run_id}, "failed-status-"+str(index))
        scene.runtime.tick(force=True)
    assert len(list(scene.session.glob("commands/*.json"))) == 1
    assert read_json_snapshot(scene.session / "responses" / (original.command_id+".json")) == original.receipt


def _prepared_plan_target(scene, monkeypatch, *, manual=False):
    """Prepare the real target from a current desktop-boundary fixture frame."""
    from app.learning_memory.runtime_target import prepare_memory_grounding
    source = _plan()
    _start(scene, source, "admission-learn")
    learned, originals = _finish(scene)
    entry = FunctionMemoryCatalog(scene.root / "function-memory").get(learned["automatic_learning"]["memory_id"])
    scene.reopen()
    if manual:
        source = FunctionMemoryCatalog(scene.root / "function-memory").compile(
            entry["memory_id"], entry["revision_sha256"], {}, mode="trial", prepared_context={})
    started = _start(scene, source, "manual-memory-start" if manual else "automatic-memory-start")
    pending = started["pending"]
    command = pending["suggested_command"]
    bindings = scene.runtime.function_memory_bindings(pending["execution_request_id"], command)
    frame = deepcopy(originals[-1].result["capture"])
    path = scene.session / "captures" / "current-admission.png"
    path.write_bytes(Path(frame["image_path"]).read_bytes())
    frame.update(image_path=str(path), capture_id="current-admission")
    def capture(_coordinator, _handle, _pid, *, image_path=None, **_kwargs):
        if image_path is not None:
            assert Path(image_path) == path
        return deepcopy(frame), {}
    monkeypatch.setattr("app.learning_memory.memory_observation.capture_memory_observation", capture)
    scene.co._runtime_output_root = scene.session / "runtime-output"
    scene.co._windows = lambda: SimpleNamespace(bind_window_by_handle=lambda _: SimpleNamespace(handle=11, process_id=22))
    target, result = prepare_memory_grounding(scene.co, request=command["request"], handle=11, pid=22,
        memory_bindings=bindings)
    assert result["status"] == "matched" and target is not None
    return target, frame, originals[-1].result["target_identity"], entry, bindings


@pytest.mark.parametrize("stage", ["before_plan", "before_dispatch"])
@pytest.mark.parametrize("change", [None, "off", "disabled", "revision", "cancel", "queued_cancel", "closing", "journal", "completed"])
def test_automatic_plan_actual_memory_target_rechecks_revocation_at_input_boundary(
        tmp_path, monkeypatch, stage, change):
    from app.core.instant_command_queue import CommandQueueBusy
    scene = _scene(tmp_path, monkeypatch)
    target, frame, identity, entry, _ = _prepared_plan_target(scene, monkeypatch)
    assert target._admission_validator is not None
    if stage == "before_dispatch":
        target.plan(image_path=frame["image_path"], goal=target.goal, identity=identity)
    catalog = FunctionMemoryCatalog(scene.root / "function-memory")
    if change == "off":
        set_learning_enabled(scene.root, False)
    elif change == "disabled":
        catalog.disable(entry["memory_id"], entry["revision_sha256"])
    elif change == "revision":
        edited = deepcopy(entry["definition"])
        edited["title"] = "Manually edited latest revision"
        catalog.save(edited, parent_revision_sha256=entry["revision_sha256"])
    elif change == "cancel":
        scene.runtime.control({"action": "cancel", "run_id": scene.run_id}, "cancel-prepared-plan")
    elif change == "queued_cancel":
        write_json_snapshot(scene.session / "commands" / "queued-plan-cancel.json", {
            "kind": "task_plan", "request": {"action": "cancel", "run_id": scene.run_id}})
    elif change == "closing":
        write_json_snapshot(scene.session / "closing.json", {"schema": "test_session_closing"})
    elif change == "journal":
        path = scene.runtime.backend._path(scene.run_id).parent / "automatic-learning" / (scene.run_id+".json")
        record = read_json_snapshot(path)
        record["request_sha256"] = "0"*64
        write_json_snapshot(path, record)
    elif change == "completed":
        final, _ = _finish(scene)
        assert final["status"] == "completed"
    def claim():
        if stage == "before_plan":
            target.plan(image_path=frame["image_path"], goal=target.goal, identity=identity)
        target.before_dispatch(target._resolution["candidate"]["click_point"], identity=identity)
    if change is None:
        claim()
        assert target.input_claimed is True
    else:
        with pytest.raises((ValueError, CommandQueueBusy)):
            claim()
        assert target.input_claimed is False
    assert len(list(scene.session.glob("commands/trial-exec-*.json"))) == 2


def test_manual_memory_invocation_and_legacy_bindings_do_not_inherit_automatic_opt_in(tmp_path, monkeypatch):
    from app.function_memory.automatic_plan import bind_automatic_plan_admission
    scene = _scene(tmp_path, monkeypatch)
    target, frame, identity, _, bindings = _prepared_plan_target(scene, monkeypatch, manual=True)
    assert target._admission_validator is None
    legacy = {**bindings, "run_id": "trial-legacy-workflow"}
    bind_automatic_plan_admission(scene.co, target, legacy, window_identity=frame["window_identity"])
    assert target._admission_validator is None
    set_learning_enabled(scene.root, False)
    target.plan(image_path=frame["image_path"], goal=target.goal, identity=identity)
    target.before_dispatch(target._resolution["candidate"]["click_point"], identity=identity)
    assert target.input_claimed is True
