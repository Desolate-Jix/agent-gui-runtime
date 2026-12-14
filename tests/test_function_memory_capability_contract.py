"""Software functions keep current Agent declarations outside permanent steps."""
from copy import deepcopy
from hashlib import sha256
import json

import pytest

from app.function_memory.binding import validate_function_memory_binding
from app.function_memory.capability import invocation_contract, validate_invocation_contract
from app.function_memory.catalog import FunctionMemoryCatalog
from tests.test_function_memory_catalog import definition as legacy_definition


def definition():
    rules = ["The Insert ribbon is visible.", "The line-chart menu is open.",
             "The fixed chart menu has closed and Excel returned to the worksheet UI."]
    goals = ["Open Insert", "Open line-chart menu", "Choose standard 2D line"]
    steps = [{"step_id": "menu-" + str(index), "action": {"kind": "click", "goal": goal},
              "verification": {"kind": "agent_judgment", "decision_condition": rule}}
             for index, (goal, rule) in enumerate(zip(goals, rules))]
    return {"schema_version": "function_memory.v2", "memory_id": "excel-insert-line-chart-from-selection",
        "title": "Insert a standard line chart for the current selection", "application": {"executable_name": "excel.exe"},
        "parameters": {}, "function_contract": {"function_id": "excel.insert_line_chart_from_selection",
            "agent_prepares": ["Select this task's data and headers.", "Decide to use a standard two-dimensional line chart."],
            "preparation": {"selection_summary": {"type": "string", "required": True},
                            "series_count": {"type": "integer", "required": False},
                            "headers_selected": {"type": "boolean", "required": False}},
            "completion_scope": "fixed_ui_sequence",
            "return_to_agent": {"verification_required": True,
                "checklist": ["Verify the current data source and headers.", "Verify series and categories.",
                              "Verify the chart matches the business request."]}},
        "plan": {"schema_version": "task_plan.v3", "title": "Insert line chart via fixed menus",
                 "goal": "Finish the fixed menu sequence and return control for Agent business verification.",
                 "steps": steps, "completion": {"step_id": steps[-1]["step_id"], "verification": deepcopy(steps[-1]["verification"])}}}


def reviewed(catalog, value=None):
    saved = catalog.save(definition() if value is None else value)
    return catalog.review(saved["memory_id"], saved["revision_sha256"], reviewer_kind="agent", reviewer_id="contract-test",
                          reason="Reviewed the fixed software menus and return-to-Agent boundary.")


def compile_trial(catalog, entry, context):
    return catalog.compile(entry["memory_id"], entry["revision_sha256"], {}, prepared_context=context)


def test_different_task_data_share_the_same_permanent_menu_steps_and_revision(tmp_path):
    catalog = FunctionMemoryCatalog(tmp_path)
    entry = reviewed(catalog)
    first = compile_trial(catalog, entry, {"selection_summary": "Current monthly revenue data selected.", "series_count": 2})
    second = compile_trial(catalog, entry, {"selection_summary": "A different quarterly table selected.", "series_count": 4})
    assert first["steps"] == second["steps"] == definition()["plan"]["steps"]
    assert first["completion"] == second["completion"]
    assert first["inputs"] == second["inputs"] == {}
    assert first["function_memory"]["revision_sha256"] == second["function_memory"]["revision_sha256"] == entry["revision_sha256"]
    assert first["function_memory"]["schema_version"] == "function_memory_binding.v2"
    assert set(first["function_memory"]) == {"schema_version", "memory_id", "revision_sha256", "mode", "prepared_context"}
    digest = lambda value: sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()
    assert digest(first) != digest(second)
    assert "Current monthly revenue" not in json.dumps(catalog.get(entry["memory_id"])["definition"])
    assert "A different quarterly" not in json.dumps(catalog.get(entry["memory_id"])["definition"])


@pytest.mark.parametrize("context,error", [(None, "prepared_context_required"), ({}, "prepared_context_missing"),
    ({"selection_summary": "Current data", "business_success": True}, "prepared_context_unknown"),
    ({"selection_summary": True}, "prepared_context_type_invalid"),
    ({"selection_summary": "Current data", "series_count": True}, "prepared_context_type_invalid"),
    ({"selection_summary": "Current data", "headers_selected": 1}, "prepared_context_type_invalid"),
    ({"selection_summary": "   "}, "prepared_context_invalid"),
    ({"selection_summary": "Current data", "series_count": 1.0}, "prepared_context_invalid")])
def test_v2_requires_strict_current_declarations_without_business_success(tmp_path, context, error):
    catalog = FunctionMemoryCatalog(tmp_path)
    entry = reviewed(catalog)
    with pytest.raises(ValueError, match=error):
        compile_trial(catalog, entry, context)


def test_prepared_context_is_not_ui_input_or_an_action_text_reference(tmp_path):
    catalog = FunctionMemoryCatalog(tmp_path)
    entry = reviewed(catalog)
    with pytest.raises(ValueError, match="inputs_unknown"):
        catalog.compile(entry["memory_id"], entry["revision_sha256"], {"selection_summary": "Wrong namespace"},
                        prepared_context={"selection_summary": "Current data selected"})
    bad = definition()
    bad["plan"]["steps"][0]["action"] = {"kind": "input_sequence", "field_goal": "Chart title",
        "text": {"source": "input", "name": "selection_summary"}, "clear_existing": True, "submit_search": False}
    with pytest.raises(ValueError, match="input_reference_unknown"):
        FunctionMemoryCatalog(tmp_path / "other").save(bad)


def test_invocation_descriptor_keeps_preparation_and_business_verification_unproven(tmp_path):
    catalog = FunctionMemoryCatalog(tmp_path)
    entry = reviewed(catalog)
    absent = invocation_contract(entry["definition"])
    assert absent["prepared_context"] is None
    with pytest.raises(ValueError, match="prepared_context_required"):
        validate_invocation_contract(absent, require_prepared=True)
    context = {"selection_summary": "Current data already selected", "headers_selected": True}
    descriptor = invocation_contract(entry["definition"], prepared_context=context)
    assert descriptor["schema_version"] == "function_invocation_contract.v1"
    assert descriptor["completion_scope"] == "fixed_ui_sequence"
    assert descriptor["preparation_verified"] is False
    assert descriptor["return_to_agent"]["verification_required"] is True
    assert not {"success", "completed", "business_success", "task_effect_verified"}.intersection(descriptor)
    assert validate_invocation_contract(descriptor, require_prepared=True) == descriptor
    context["selection_summary"] = "External mutation"
    assert descriptor["prepared_context"]["selection_summary"] == "Current data already selected"
    descriptor["return_to_agent"]["checklist"].clear()
    assert invocation_contract(entry["definition"])["return_to_agent"]["checklist"]


def test_omitted_empty_preparation_is_normalized_only_when_compiling(tmp_path):
    value = definition()
    value["function_contract"]["preparation"] = {}
    catalog = FunctionMemoryCatalog(tmp_path)
    entry = reviewed(catalog, value)
    compiled = catalog.compile(entry["memory_id"], entry["revision_sha256"], {})
    assert compiled["function_memory"]["prepared_context"] == {}
    absent = invocation_contract(value)
    with pytest.raises(ValueError, match="prepared_context_required"):
        validate_invocation_contract(absent, require_prepared=True)


@pytest.mark.parametrize("change", ["function_id", "unknown_field", "business_scope", "no_business_verification",
    "empty_preparation_instructions", "empty_business_checklist", "default_preparation", "extra_spec_field"])
def test_contract_schema_does_not_turn_readiness_or_business_correctness_into_defaults(tmp_path, change):
    value = definition()
    contract = value["function_contract"]
    if change == "function_id":
        contract["function_id"] = "../chart"
    elif change == "unknown_field":
        contract["business_success"] = True
    elif change == "business_scope":
        contract["completion_scope"] = "business_task"
    elif change == "no_business_verification":
        contract["return_to_agent"]["verification_required"] = False
    elif change == "empty_preparation_instructions":
        contract["agent_prepares"] = []
    elif change == "empty_business_checklist":
        contract["return_to_agent"]["checklist"] = []
    else:
        contract["preparation"]["selection_summary"]["default" if change == "default_preparation" else "verified"] = "Selected"
    with pytest.raises(ValueError):
        FunctionMemoryCatalog(tmp_path).save(value)


def test_v2_trial_activation_rebuilds_the_frozen_prepared_context_and_reuse_can_have_new_data(tmp_path):
    catalog = FunctionMemoryCatalog(tmp_path)
    entry = reviewed(catalog)
    context = {"selection_summary": "The trial's current data is selected", "series_count": 2}
    trial = compile_trial(catalog, entry, context)
    context["selection_summary"] = "Caller changed its dictionary"
    assert trial["function_memory"]["prepared_context"]["selection_summary"] != context["selection_summary"]
    received = []
    def completed_run(run_id):
        received.append(run_id)
        return trial
    enabled = catalog.enable(entry["memory_id"], entry["revision_sha256"], validation_run_id="trial-v2",
                             validate_run=completed_run)
    assert received == ["trial-v2"] and enabled["status"] == "enabled"
    reused = catalog.compile(entry["memory_id"], entry["revision_sha256"], {}, mode="reuse",
        prepared_context={"selection_summary": "New data prepared for this invocation", "headers_selected": True})
    assert reused["steps"] == trial["steps"]
    assert reused["function_memory"]["prepared_context"] != trial["function_memory"]["prepared_context"]
    assert invocation_contract(enabled["definition"], prepared_context=reused["function_memory"]["prepared_context"])["preparation_verified"] is False


@pytest.mark.parametrize("change", ["missing_context", "unknown_context", "binding_v1", "changed_steps"])
def test_activation_rejects_a_trial_that_cannot_be_rebuilt_with_its_declarations(tmp_path, change):
    catalog = FunctionMemoryCatalog(tmp_path)
    entry = reviewed(catalog)
    trial = compile_trial(catalog, entry, {"selection_summary": "Current data selected"})
    if change == "missing_context":
        trial["function_memory"].pop("prepared_context")
    elif change == "unknown_context":
        trial["function_memory"]["prepared_context"]["business_success"] = True
    elif change == "binding_v1":
        trial["function_memory"]["schema_version"] = "function_memory_binding.v1"
    else:
        trial["steps"][0]["action"]["goal"] = "An unrelated menu"
    with pytest.raises(ValueError):
        catalog.enable(entry["memory_id"], entry["revision_sha256"], validation_run_id="trial-v2", validate_run=lambda _: trial)
    assert catalog.get(entry["memory_id"])["status"] == "reviewed"


def test_v1_remains_exact_and_does_not_silently_accept_v2_declarations(tmp_path):
    catalog = FunctionMemoryCatalog(tmp_path)
    entry = reviewed(catalog, legacy_definition())
    trial = catalog.compile(entry["memory_id"], entry["revision_sha256"], {"query": "REC-7"})
    assert trial["function_memory"]["schema_version"] == "function_memory_binding.v1"
    assert "prepared_context" not in trial["function_memory"]
    assert invocation_contract(entry["definition"]) is None
    with pytest.raises(ValueError, match="prepared_context_unsupported"):
        catalog.compile(entry["memory_id"], entry["revision_sha256"], {"query": "REC-7"}, prepared_context={})
    extended = legacy_definition()
    extended["function_contract"] = definition()["function_contract"]
    with pytest.raises(ValueError, match="definition_fields_invalid"):
        catalog.save(extended)
    extended_binding = {**trial["function_memory"], "prepared_context": {}}
    with pytest.raises(ValueError, match="binding_invalid"):
        validate_function_memory_binding(extended_binding)


def test_editing_the_function_boundary_creates_a_fresh_draft_without_replacing_enabled_revision(tmp_path):
    catalog = FunctionMemoryCatalog(tmp_path)
    first = reviewed(catalog)
    trial = compile_trial(catalog, first, {"selection_summary": "Original current data"})
    catalog.enable(first["memory_id"], first["revision_sha256"], validation_run_id="trial-v2", validate_run=lambda _: trial)
    changed = definition()
    changed["function_contract"]["return_to_agent"]["checklist"].append("Check the current requested chart title.")
    second = catalog.save(changed, parent_revision_sha256=first["revision_sha256"])
    assert second["revision_sha256"] != first["revision_sha256"]
    assert second["status"] == "draft" and second["review"] is None
    assert second["enabled_revision_sha256"] == first["revision_sha256"]
    with pytest.raises(ValueError, match="review_required"):
        compile_trial(catalog, second, {"selection_summary": "New data"})
    assert catalog.compile(first["memory_id"], first["revision_sha256"], {}, mode="reuse",
        prepared_context={"selection_summary": "Another current selection"})["steps"] == trial["steps"]


def test_binding_and_descriptor_reject_extra_authority_and_return_independent_snapshots(tmp_path):
    catalog = FunctionMemoryCatalog(tmp_path)
    entry = reviewed(catalog)
    trial = compile_trial(catalog, entry, {"selection_summary": "Current data"})
    binding = validate_function_memory_binding(trial["function_memory"])
    binding["prepared_context"]["selection_summary"] = "Mutated outside"
    assert trial["function_memory"]["prepared_context"]["selection_summary"] == "Current data"
    with pytest.raises(ValueError, match="binding_invalid"):
        validate_function_memory_binding({**binding, "function_contract": entry["definition"]["function_contract"]})
    descriptor = invocation_contract(entry["definition"], prepared_context={"selection_summary": "Current data"})
    descriptor["preparation_verified"] = True
    with pytest.raises(ValueError, match="invocation_contract_invalid"):
        validate_invocation_contract(descriptor)
