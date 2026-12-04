"""Original receipts to editable v2 draft to the existing catalog/MCP backend."""
import asyncio
from copy import deepcopy
import json
from types import SimpleNamespace

import pytest

from app.core.json_snapshot import write_json_snapshot
from app.execution.task_plan_backend import TaskPlanBackend
from app.function_memory.draft import propose_sequence
from app.function_memory.service import FunctionMemoryService
from tests.test_function_memory_authoring import original
from tests.test_function_memory_capability_contract import definition as capability_definition


def sequence_request(original, *, count=2, inputs=False):
    session, _, _, response, _, box_request = original
    rows = []
    for index in range(count):
        source_id = "source-" + str(index)
        source = deepcopy(response)
        if inputs:
            source["command"] = {"kind": "input_sequence", "request": {"field_goal": "Field " + str(index),
                "text": "PRIVATE-SAMPLE-" + str(index), "clear_existing": True, "submit_search": False}}
            result = source["result"]
            result.update(status="completed", interrupted_at=None, completed_steps=["focus", "type", "check_input"],
                steps=[{"name": "focus", "operation": "execute_recognition_plan", "status": "returned",
                        "action_executed": True, "receipt": deepcopy(result)}])
        else:
            source["command"]["request"]["goal"] = "Open menu " + str(index)
        write_json_snapshot(session / "responses" / (source_id + ".json"), source)
        rows.append({**deepcopy(box_request), "execution_request_id": source_id, "step_id": "menu-" + str(index)})
    return {"memory_id": "recorded-function", "title": "Recorded stable function", "goal": "The fixed UI operation is complete.",
        "function_contract": capability_definition()["function_contract"], "steps": rows}


def service_for(original):
    session = original[0]
    return FunctionMemoryService(SimpleNamespace(data_root=session.parent, session=session))


def test_remember_sequence_freezes_selected_context_and_preserves_explicit_anchor(original, monkeypatch):
    from app.learning_memory import button_contexts
    from app.learning_memory.target_recipe import load_target_recipe
    from app.learning_memory.workspace import MemoryWorkspace

    service = service_for(original)
    request = sequence_request(original)
    del request["steps"][0]["anchor_bbox"]
    selected = [42, 10, 14, 8]
    calls = []

    def select_context(before, after, *, target_bbox, limit):
        assert before != after and target_bbox == request["steps"][0]["target_bbox"]
        calls.append(limit)
        return {"status": "ready", "candidates": [{"bbox": dict(zip(("x", "y", "w", "h"), selected))}]}

    monkeypatch.setattr(button_contexts, "extract_button_contexts", select_context)
    result = service.handle({"action": "remember_sequence", **request})
    assert calls == [1] and result["status"] == "saved" and result["review_required"]
    assert result["sources"][0]["automatic_anchor_bbox"] == selected
    assert "automatic_anchor_bbox" not in result["sources"][1]
    saved = service.catalog.get(request["memory_id"], result["memory"]["revision_sha256"])
    with MemoryWorkspace(service.library_root) as library:
        for candidate, step, expected in zip(result["candidates"], saved["definition"]["plan"]["steps"],
                (selected, request["steps"][1]["anchor_bbox"])):
            recipe = load_target_recipe(library, step["action"]["target_memory"])
            template = candidate["templates"]["anchor"]
            assert template["crop_bbox"] == expected
            assert recipe["scope"]["anchors"] == [{"kind": "template", "template_id": template["template_id"]}]


@pytest.mark.parametrize("case,error", [
    ("no_stable_context", "no_stable_anchor_supply_anchor_bbox"),
    ("explicit_null", "anchor_bbox_invalid"),
    ("input_sequence", "anchor_bbox_required_for_action"),
])
def test_unresolved_later_context_does_not_import_any_step(original, case, error):
    service = service_for(original)
    request = sequence_request(original, inputs=case == "input_sequence")
    row = request["steps"][1]
    if case == "explicit_null":
        row["anchor_bbox"] = None
    else:
        del row["anchor_bbox"]
    # The original fixture contains two completely different random screenshots.
    with pytest.raises(ValueError, match=error):
        service.handle({"action": "remember_sequence", **request})
    assert not service.library_root.exists()


def test_real_sources_create_unsaved_draft_graph_then_reviewed_trial_compiles(original):
    service = service_for(original)
    request = sequence_request(original, count=3)
    before = {p: p.read_bytes() for p in original[0].rglob("*") if p.is_file()}
    draft = service.handle({"action": "propose_sequence", **request})
    assert draft["status"] == "draft" and draft["review_required"] is True
    assert draft["input_executed"] is False and draft["task_effect_verified"] is None
    assert draft["unresolved_items"] == []
    assert draft["graph"]["edges"] == [{"from": "menu-0", "to": "menu-1"}, {"from": "menu-1", "to": "menu-2"}]
    assert [row["execution_request_id"] for row in draft["sources"]] == ["source-0", "source-1", "source-2"]
    assert not service.catalog.root.exists()
    saved = service.handle({"action": "save", "definition": draft["definition"]})["memory"]
    binding = {"memory_id": saved["memory_id"], "revision_sha256": saved["revision_sha256"]}
    with pytest.raises(ValueError, match="review_required"):
        service.handle({"action": "compile", **binding, "inputs": {}, "mode": "trial", "prepared_context": {"selection_summary": "Current data"}})
    service.handle({"action": "review", **binding, "reason": "Check original target and completion regions"})
    compiled = service.handle({"action": "compile", **binding, "inputs": {}, "mode": "trial", "prepared_context": {"selection_summary": "Current data"}})
    TaskPlanBackend(original[0], function_memory_library_root=service.library_root).validate_function_memory_plan(compiled["plan"])
    assert compiled["plan"]["completion"]["step_id"] == "menu-2"
    assert compiled["invocation_contract"]["preparation_verified"] is False
    assert not list(original[0].glob("commands/*.json"))
    assert all(path.read_bytes() == raw for path, raw in before.items())


def test_parameterized_fields_are_distinct_and_old_example_text_is_not_saved(original):
    service = service_for(original)
    request = sequence_request(original, inputs=True)
    request["steps"][0]["parameter_name"] = "first_text"
    draft = service.handle({"action": "propose_sequence", **request})
    definition = draft["definition"]
    assert set(definition["parameters"]) == {"first_text", "text_2"}
    assert definition["plan"]["steps"][0]["action"]["text"] == {"source": "input", "name": "first_text"}
    saved = service.handle({"action": "save", "definition": definition})["memory"]
    binding = {"memory_id": saved["memory_id"], "revision_sha256": saved["revision_sha256"]}
    service.handle({"action": "review", **binding, "reason": "Reviewed two separate fields"})
    plans = []
    for values in ({"first_text": "A", "text_2": "B"}, {"first_text": "Other", "text_2": "Different"}):
        plans.append(service.handle({"action": "compile", **binding, "inputs": values, "mode": "trial",
            "prepared_context": {"selection_summary": "Current fields"}})["plan"])
    assert plans[0]["inputs"] != plans[1]["inputs"]
    assert plans[0]["steps"] == plans[1]["steps"]
    assert plans[0]["function_memory"]["revision_sha256"] == plans[1]["function_memory"]["revision_sha256"]
    with pytest.raises(ValueError, match="required_input_missing"):
        service.handle({"action": "compile", **binding, "inputs": {"first_text": "A"}, "mode": "trial",
            "prepared_context": {"selection_summary": "Current fields"}})
    assert "PRIVATE-SAMPLE" not in json.dumps(draft)
    assert all("PRIVATE-SAMPLE" not in p.read_text(encoding="utf-8") for p in service.library_root.rglob("*.json"))


def test_missing_image_conditions_remain_visible_and_final_goal_requires_main(original):
    service = service_for(original)
    request = sequence_request(original)
    request["steps"][-1].pop("after_bbox")
    draft = service.handle({"action": "propose_sequence", **request})
    assert draft["unresolved_items"] == [{"step_id": "menu-1", "reason": "completion_condition_required"}]
    assert draft["definition"]["plan"]["completion"]["verification"] == {
        "kind": "agent_judgment", "decision_condition": request["goal"]}
    assert draft["task_effect_verified"] is None


@pytest.mark.parametrize("mutation", ["empty", "duplicate_source", "duplicate_step", "extra_success", "extra_path",
    "missing_contract", "invalid_contract", "parameter_on_click", "bad_source", "bad_boxes"])
def test_malformed_or_ambiguous_sources_never_create_a_saved_memory(original, mutation):
    service = service_for(original)
    request = sequence_request(original)
    if mutation == "empty": request["steps"] = []
    elif mutation == "duplicate_source": request["steps"][1]["execution_request_id"] = "source-0"
    elif mutation == "duplicate_step": request["steps"][1]["step_id"] = "menu-0"
    elif mutation == "extra_success": request["steps"][0]["success"] = True
    elif mutation == "extra_path": request["steps"][0]["image_path"] = "elsewhere.png"
    elif mutation == "missing_contract": request.pop("function_contract")
    elif mutation == "invalid_contract": request["function_contract"]["return_to_agent"]["verification_required"] = False
    elif mutation == "parameter_on_click": request["steps"][0]["parameter_name"] = "invented"
    elif mutation == "bad_source": request["steps"][0]["execution_request_id"] = "../outside"
    else: request["steps"][0]["target_bbox"] = [10000, 0, 1, 1]
    with pytest.raises(ValueError):
        service.handle({"action": "propose_sequence", **request})
    assert not service.catalog.root.exists()
    assert not list(original[0].glob("commands/*.json"))


@pytest.mark.parametrize("mutation", ["failed", "pending", "unknown", "window", "application", "application_case", "pixel_changed"])
def test_incompatible_original_receipts_cannot_be_composed(original, mutation):
    service = service_for(original)
    request = sequence_request(original)
    source = original[0] / "responses/source-1.json"
    response = json.loads(source.read_text(encoding="utf-8"))
    if mutation == "failed": response["status"] = "failed"
    elif mutation == "pending": response["result"] = {"contract_version": "agent_command.v1", "command_id": "source-1", "status": "running"}
    elif mutation == "unknown": response["result"]["response"]["data"]["result"]["execution_path"]["action_executed"] = None
    elif mutation == "pixel_changed": (original[0] / "captures/before.png").write_bytes(b"changed")
    else:
        for frame in (response["result"]["capture"], response["result"]["observation"]["capture"]):
            if mutation == "window": frame["window_identity"]["handle"] = 99
            elif mutation == "application_case": frame["application"]["executable_name"] = "records.exe"
            else: frame["application"]["executable_name"] = "Other.exe"
    write_json_snapshot(source, response)
    with pytest.raises((ValueError, RuntimeError)):
        service.handle({"action": "propose_sequence", **request})
    assert not service.catalog.root.exists()
    assert not list(original[0].glob("commands/*.json"))


def test_reused_parameter_name_is_rejected_instead_of_coupling_two_fields(original):
    service = service_for(original)
    request = sequence_request(original, inputs=True)
    for row in request["steps"]: row["parameter_name"] = "same"
    with pytest.raises(ValueError, match="parameter_conflict"):
        service.handle({"action": "propose_sequence", **request})


def test_mcp_sequence_draft_does_not_start_a_host_or_save_a_revision(original):
    from app.instant_mcp import build_server
    service = service_for(original)
    server = build_server(service.session)
    request = sequence_request(original)
    async def call():
        result = await server.call_tool("instant_memory", {"request": {"action": "propose_sequence", **request}})
        assert not result.is_error
        return json.loads(result.content[0].text)
    draft = asyncio.run(call())
    assert draft["graph"]["end_step_id"] == "menu-1"
    assert draft["input_executed"] is False and draft["status"] == "draft"
    assert not service.catalog.root.exists()
    assert not list(original[0].glob("commands/*.json"))


@pytest.mark.parametrize("action", ["propose_step", "propose_sequence"])
def test_mcp_authoring_rejects_target_as_anchor_without_assets_or_input(original, action):
    from mcp.server.mcpserver.exceptions import UnexpectedToolError
    from app.instant_mcp import build_server
    service = service_for(original)
    if action == "propose_step":
        request = {"action": action, **deepcopy(original[-1])}
        request["anchor_bbox"] = deepcopy(request["target_bbox"])
    else:
        request = {"action": action, **sequence_request(original)}
        request["steps"][0]["anchor_bbox"] = deepcopy(request["steps"][0]["target_bbox"])
    before = {p: p.read_bytes() for p in original[0].rglob("*") if p.is_file()}
    server = build_server(service.session)
    async def call():
        return await server.call_tool("instant_memory", {"request": request})
    # The installed MCP wrapper wraps service ValueErrors; inspect its original
    # cause rather than expecting a transport-level error return from call_tool.
    with pytest.raises(UnexpectedToolError) as caught:
        asyncio.run(call())
    assert isinstance(caught.value.__cause__, ValueError)
    assert str(caught.value.__cause__) == "function_memory_context_anchor_is_target"
    assert not service.library_root.exists()
    assert not list(original[0].glob("commands/*.json"))
    assert all(path.read_bytes() == raw for path, raw in before.items())


@pytest.mark.parametrize("edit_before", [False, True])
def test_archived_image_edit_through_mcp_saves_new_revision_and_recompiles(original, edit_before):
    from app.instant_mcp import build_server
    service = service_for(original)
    draft = service.handle({"action": "propose_sequence", **sequence_request(original, count=1)})
    first = service.handle({"action": "save", "definition": draft["definition"]})["memory"]
    binding = {"memory_id": first["memory_id"], "revision_sha256": first["revision_sha256"], "step_id": "menu-0"}
    # Stored originals, not an active desktop or the original session, supply
    # editing evidence. The public service must not try to start/attach a host.
    service.session.session = None
    server = build_server(service.session)
    async def call(request):
        result = await server.call_tool("instant_memory", {"request": request})
        assert not result.is_error
        return json.loads(result.content[0].text)
    context = asyncio.run(call({"action": "read_step_edit", **binding}))
    assert context["input_executed"] is False
    assert context["base_memory"]["revision_sha256"] == first["revision_sha256"]
    edit = asyncio.run(call({"action": "propose_step_edit", **binding,
        "target_bbox": [11, 12, 19, 15] if edit_before else context["target_bbox"],
        "anchor_bbox": context["anchor_bbox"], "after_bbox": [31, 20, 15, 12]}))
    assert edit["assets_persisted"] is edit_before and edit["preview"]["live_trial"] is False
    original_reference = first["definition"]["plan"]["steps"][0]["action"]["target_memory"]
    edited_reference = edit["definition"]["plan"]["steps"][0]["action"]["target_memory"]
    assert (edited_reference != original_reference) is edit_before
    assert service.catalog.get(first["memory_id"])["revision_sha256"] == first["revision_sha256"]
    saved = asyncio.run(call({"action": "save", "definition": edit["definition"],
                             "parent_revision_sha256": first["revision_sha256"]}))["memory"]
    assert saved["revision_sha256"] != first["revision_sha256"] and saved["status"] == "draft"
    assert service.catalog.get(first["memory_id"], first["revision_sha256"])["definition"] == first["definition"]
    new_binding = {"memory_id": saved["memory_id"], "revision_sha256": saved["revision_sha256"]}
    asyncio.run(call({"action": "review", **new_binding, "reason": "Reviewed new archived crop"}))
    compiled = asyncio.run(call({"action": "compile", **new_binding, "inputs": {}, "mode": "trial",
                                 "prepared_context": {"selection_summary": "Current data"}}))
    TaskPlanBackend(original[0], function_memory_library_root=service.library_root).validate_function_memory_plan(compiled["plan"])
    assert not list(original[0].glob("commands/*.json"))


@pytest.mark.parametrize("extra", [{"revision_sha256": None}, {"revision_sha256": "latest"},
    {"after_bbox": None}, {"threshold": 0.1}, {"image_path": "untrusted.png"}, {"definition": {}},
    {"reviewer_kind": "user"}])
def test_image_edit_service_rejects_unpinned_or_caller_supplied_authority(original, extra):
    service = service_for(original)
    draft = service.handle({"action": "propose_sequence", **sequence_request(original, count=1)})
    saved = service.handle({"action": "save", "definition": draft["definition"]})["memory"]
    request = {"action": "propose_step_edit", "memory_id": saved["memory_id"], "revision_sha256": saved["revision_sha256"],
               "step_id": "menu-0", "target_bbox": [10, 12, 20, 15], "anchor_bbox": [2, 2, 14, 8], **extra}
    with pytest.raises(ValueError):
        service.handle(request)
    assert service.catalog.get(saved["memory_id"])["revision_sha256"] == saved["revision_sha256"]


@pytest.mark.parametrize("identity_change", [None, "process_id", "process_create_time"])
def test_production_native_identity_sources_need_one_process_birth(original, identity_change):
    service = service_for(original)
    request = sequence_request(original)
    for index in range(2):
        path = original[0] / "responses" / ("source-" + str(index) + ".json")
        source = json.loads(path.read_text(encoding="utf-8"))
        result = source["result"]
        fact = {"contract_version": "windows_native_identity_observation_v1", "provider": "windows_native_identity",
            "status": "observed", "target_window_handle": 11, "process_id": 22, "process_create_time": 33.0,
            "executable_path": r"C:\Apps\Records.exe"}
        if index == 1 and identity_change:
            fact[identity_change] += 1
        result["target_identity"] = fact
        for frame in (result["capture"], result["observation"]["capture"]):
            frame.pop("application")
            frame.pop("window_identity")
            frame["capture_visibility"] = {"allowed": True, "bound_window_handle": 11}
        write_json_snapshot(path, source)
    if identity_change:
        with pytest.raises(ValueError, match="sequence_window_mismatch"):
            service.handle({"action": "propose_sequence", **request})
    else:
        draft = service.handle({"action": "propose_sequence", **request})
        assert draft["definition"]["application"] == {"executable_name": "records.exe"}
        assert all(row["window_identity"] == {"handle": 11, "process_id": 22, "process_create_time": 33.0}
                   for row in draft["sources"])


@pytest.mark.parametrize("has_final_image", [True, False])
def test_composed_draft_uses_real_trial_settlement_and_cannot_invent_completion(original, has_final_image):
    from tests.test_function_memory_capability_runtime import begin
    from tests.test_function_memory_verification import complete_memory_original
    service = service_for(original)
    request = sequence_request(original, count=1)
    if not has_final_image:
        request["steps"][0].pop("after_bbox")
    draft = service.handle({"action": "propose_sequence", **request})
    saved = service.handle({"action": "save", "definition": draft["definition"]})["memory"]
    binding = {"memory_id": saved["memory_id"], "revision_sha256": saved["revision_sha256"]}
    service.handle({"action": "review", **binding, "reason": "Review original draft conditions"})
    compile_request = {"action": "compile", **binding, "inputs": {}, "mode": "trial",
                       "prepared_context": {"selection_summary": "Current data"}}
    compiled = service.handle(compile_request)
    managed = SimpleNamespace(host=service.session, raw=(original[0] / "captures/after.png").read_bytes())
    run = begin(managed, compiled)
    complete_memory_original(run)
    final = run.runtime.tick(force=True)
    if has_final_image:
        assert final["status"] == "completed"
        assert final["history"][0]["judged_by"] == "function_memory"
        enabled = service.handle({"action": "enable", **binding, "validation_run_id": run.run_id})
        assert enabled["memory"]["status"] == "enabled"
        reused = service.handle({**compile_request, "mode": "reuse"})
        assert reused["plan"]["steps"] == compiled["plan"]["steps"]
    else:
        assert final["wait_reason"] == "verification_required" and final["status"] != "completed"
        assert final["history"] == []
        with pytest.raises(ValueError):
            service.handle({"action": "enable", **binding, "validation_run_id": run.run_id})
    assert len(list(run.session.glob("commands/*.json"))) == 1
    assert not list(run.session.glob("task-plan-decisions/*.json"))
