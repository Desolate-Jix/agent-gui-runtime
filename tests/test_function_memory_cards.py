"""Automatic discovery is a safe exact-revision catalog read, not an input route."""
from copy import deepcopy
import json
from types import SimpleNamespace

import pytest

from app.function_memory.automation_settings import set_learning_enabled
from app.function_memory.cards import application_filter, application_matches, function_card
from app.function_memory.catalog import FunctionMemoryCatalog
from app.function_memory.service import FunctionMemoryService
from app.judgment.condition_templates import make_record_id_template
from tests.test_function_memory_capability_contract import definition as capability_definition
from tests.test_function_memory_catalog import definition as parameter_definition


def fixed_definition(memory_id="calculator-open", goal="Open the standard calculator"):
    check = {"kind": "agent_judgment", "image_check": {
        "contract_version": "workflow_image_check.v1", "reference_sha256": "e" * 64,
        "reference_size": [80, 60], "template_bbox": [5, 5, 20, 15],
        "search_roi": [0, 0, 80, 60], "threshold": 0.9}}
    return {"schema_version": "function_memory.v1", "memory_id": memory_id,
        "title": goal, "application": {"executable_name": "CalculatorApp.exe"}, "parameters": {},
        "plan": {"schema_version": "task_plan.v3", "title": goal, "goal": goal,
            "steps": [{"step_id": "open", "action": {"kind": "click", "goal": goal,
                "target_memory": {"recipe_id": "target-recipe-" + "a" * 64,
                                  "interface_key": "calculator", "state_key": "main"}},
                "verification": deepcopy(check)}],
            "completion": {"step_id": "open", "verification": check}}}


def reviewed(catalog, value):
    saved = catalog.save(value)
    return catalog.review(saved["memory_id"], saved["revision_sha256"],
        reviewer_kind="agent", reviewer_id="card-test", reason="Checked each action and expected effect.")


def enable(catalog, entry, inputs=None, prepared_context=None):
    frozen = catalog.compile(entry["memory_id"], entry["revision_sha256"], inputs or {},
        prepared_context=prepared_context)
    return catalog.enable(entry["memory_id"], entry["revision_sha256"],
        validation_run_id="original-test-trial", validate_run=lambda _: frozen)


def service(tmp_path):
    return FunctionMemoryService(SimpleNamespace(data_root=tmp_path, session=None))


def test_checkbox_controls_automatic_cards_without_hiding_manual_management(tmp_path):
    manager = service(tmp_path)
    entry = reviewed(manager.catalog, fixed_definition())
    assert manager.handle({"action": "discover"}) == {
        "status": "ok", "automation_enabled": False, "cards": [], "unavailable_count": 0}
    assert manager.handle({"action": "get", "memory_id": entry["memory_id"]})["memory"] == entry
    set_learning_enabled(manager.library_root, True)
    assert len(manager.handle({"action": "discover"})["cards"]) == 1
    set_learning_enabled(manager.library_root, False)
    assert manager.handle({"action": "discover"})["cards"] == []
    assert manager.handle({"action": "list"})["memories"] == [entry]


def test_missing_catalog_is_not_created_by_discovery(tmp_path):
    catalog = FunctionMemoryCatalog(tmp_path / "absent")
    assert catalog.discover() == {"cards": [], "unavailable_count": 0}
    assert not catalog.root.exists()


def test_standalone_card_is_compact_and_never_exposes_replay_images_or_definitions(tmp_path):
    manager = service(tmp_path)
    set_learning_enabled(manager.library_root, True)
    saved = manager.catalog.save(fixed_definition(), automatic_review={"reviewer_kind": "runtime",
        "reviewer_id": "automatic-standalone-step", "reason": "Original automatic standalone evidence checked."})
    state = manager.catalog._state_path(saved["memory_id"])
    before = state.read_bytes()
    response = manager.handle({"action": "discover", "application": "CALCULATORAPP.EXE"})
    card, = response["cards"]
    assert card["revision_sha256"] == saved["revision_sha256"]
    assert card["function_id"] is None
    assert card["execution_scope"] == "fixed_ui_sequence"
    assert card["eligibility"] == {"reuse": False, "trial": True, "automatic_prepare": True}
    assert card["steps"] == [{"step_id": "open", "kind": "click",
        "goal": "Open the standard calculator", "grounding": "stored_template",
        "verification": {"kind": "agent_judgment", "local_image_check": True}, "click_kind": "single"}]
    payload = json.dumps(response)
    for forbidden in ("definition", "plan", "target_memory", "target-recipe", "reference_sha256",
                      "template_bbox", "search_roi", "recipe_id", "original-test-trial"):
        assert forbidden not in payload
    assert len(payload) < 2000
    assert state.read_bytes() == before
    assert manager.session.session is None
    assert not list(tmp_path.glob("**/commands/*.json"))


def test_enabled_ancestor_survives_latest_draft_and_new_review_is_trial_only(tmp_path):
    catalog = FunctionMemoryCatalog(tmp_path)
    first = enable(catalog, reviewed(catalog, fixed_definition()))
    changed = fixed_definition(goal="Open the calculator menu")
    draft = catalog.save(changed, parent_revision_sha256=first["revision_sha256"])
    result = catalog.discover()["cards"]
    assert [(card["revision_sha256"], card["eligibility"]) for card in result] == [
        (first["revision_sha256"], {"reuse": True, "trial": True, "automatic_prepare": True})]
    latest = catalog.review(draft["memory_id"], draft["revision_sha256"], reviewer_kind="agent",
        reviewer_id="review-new", reason="Reviewed the changed action.")
    assert [(card["revision_sha256"], card["eligibility"]) for card in catalog.discover()["cards"]] == [
        (first["revision_sha256"], {"reuse": True, "trial": True, "automatic_prepare": True}),
        (latest["revision_sha256"], {"reuse": False, "trial": True, "automatic_prepare": True})]
    catalog.disable(first["memory_id"], first["revision_sha256"])
    assert [card["revision_sha256"] for card in catalog.discover()["cards"]] == [latest["revision_sha256"]]
    catalog.disable(latest["memory_id"], latest["revision_sha256"])
    assert catalog.discover()["cards"] == []


def test_application_scope_is_casefolded_exact_and_preserves_saved_class_constraints(tmp_path):
    catalog = FunctionMemoryCatalog(tmp_path)
    generic = reviewed(catalog, fixed_definition())
    scoped = fixed_definition(memory_id="calculator-class")
    scoped["application"]["window_class"] = "CalculatorWindow"
    scoped = reviewed(catalog, scoped)
    ids = lambda value: {card["memory_id"] for card in catalog.discover(value)["cards"]}
    assert ids({"executable_name": "calculatorapp.EXE", "window_class": "calculatorwindow"}) == {
        generic["memory_id"], scoped["memory_id"]}
    assert ids("calculatorapp.exe") == {generic["memory_id"]}
    assert ids({"executable_name": "CalculatorApp.exe", "window_class": "OtherClass"}) == {generic["memory_id"]}
    assert ids("calculator.exe") == ids("C:/Windows/CalculatorApp.exe") == set()


def packaged_application(family="Vendor.Calculator_test", name="Calculator"):
    return {"executable_name": "ApplicationFrameHost.exe", "window_class": "ApplicationFrameWindow",
        "application_user_model_id": family + "!" + name, "package_family_name": family}


def test_shared_host_discovery_separates_packages_and_keeps_unknown_package_candidates_read_only(tmp_path):
    catalog = FunctionMemoryCatalog(tmp_path)
    scopes = [packaged_application(), packaged_application(name="DifferentApp"),
              packaged_application("Vendor.Notepad_test", "Notepad")]
    for index, application in enumerate(scopes):
        value = fixed_definition(memory_id="packaged-" + str(index))
        value["application"] = application
        reviewed(catalog, value)
    unknown = {"executable_name": "APPLICATIONFRAMEHOST.EXE", "window_class": "applicationframewindow"}
    assert {card["memory_id"] for card in catalog.discover(unknown)["cards"]} == {
        "packaged-0", "packaged-1", "packaged-2"}
    exact = {key: value.upper() for key, value in scopes[0].items()}
    card, = catalog.discover(exact)["cards"]
    assert card["memory_id"] == "packaged-0"
    assert card["application"] == scopes[0]
    assert card["eligibility"]["automatic_prepare"] is True
    assert [entry["memory_id"] for entry in catalog.list(exact)] == ["packaged-0"]
    assert [entry["memory_id"] for entry in catalog.list({
        "application_user_model_id": scopes[0]["application_user_model_id"],
        "package_family_name": scopes[0]["package_family_name"]})] == ["packaged-0"]
    assert len(catalog.list({"window_class": "ApplicationFrameWindow"})) == 3
    assert catalog.discover({**exact, "window_class": "ForeignWindow"})["cards"] == []


def test_package_match_is_strict_at_admission_and_relaxes_only_completely_unknown_discovery_scope():
    stored = packaged_application()
    current = {key: value for key, value in stored.items() if key in {"executable_name", "window_class"}}
    assert application_matches(stored, current) is False
    assert application_matches(stored, current, allow_unknown_package=True) is True
    assert application_matches(stored, None) is False
    assert application_matches(stored, None, allow_unknown_package=True) is True
    assert application_matches(stored, {key: value.upper() for key, value in stored.items()}) is True
    for other in (packaged_application(name="DifferentApp"), packaged_application("Other.Family_test", "Other")):
        assert application_matches(stored, other) is False
        assert application_matches(stored, other, allow_unknown_package=True) is False
    partial = {**current, "package_family_name": stored["package_family_name"]}
    assert application_matches(stored, partial, allow_unknown_package=True) is False
    # A current caller may declare exe/class; the saved card supplies the actual
    # package constraint independently at the execution admission boundary.
    assert application_matches(current, stored) is True


def test_legacy_shared_host_card_is_reference_only_without_changing_manual_compile(tmp_path):
    catalog = FunctionMemoryCatalog(tmp_path)
    value = fixed_definition()
    value["application"] = {"executable_name": "ApplicationFrameHost.exe", "window_class": "ApplicationFrameWindow"}
    entry = enable(catalog, reviewed(catalog, value))
    card, = catalog.discover(value["application"])["cards"]
    assert card["eligibility"] == {"reuse": True, "trial": True, "automatic_prepare": False}
    assert card["application"] == value["application"]
    assert catalog.compile(entry["memory_id"], entry["revision_sha256"], {}, mode="reuse")["steps"] == value["plan"]["steps"]
    assert catalog.get(entry["memory_id"])["definition"] == value
    ordinary = fixed_definition(memory_id="ordinary-calculator")
    reviewed(catalog, ordinary)
    assert catalog.discover(ordinary["application"])["cards"][0]["eligibility"]["automatic_prepare"] is True


@pytest.mark.parametrize("fields", [
    {"application_user_model_id": "Vendor.Calculator_test!Calculator"},
    {"package_family_name": "Vendor.Calculator_test"},
    {"application_user_model_id": "Vendor.Calculator_test!Calculator", "package_family_name": "Other_test"},
    {"application_user_model_id": "Vendor.Calculator_test", "package_family_name": "Vendor.Calculator_test"},
    {"application_user_model_id": False, "package_family_name": "Vendor.Calculator_test"},
    {"application_user_model_id": "Vendor.Calculator_test!Calculator", "package_family_name": ""},
    {"application_user_model_id": "x" * 261 + "!App", "package_family_name": "x" * 261},
])
def test_package_scope_must_be_complete_and_valid_in_definitions_and_filters(tmp_path, fields):
    catalog = FunctionMemoryCatalog(tmp_path)
    value = fixed_definition()
    value["application"] = {"executable_name": "ApplicationFrameHost.exe", **fields}
    with pytest.raises(ValueError, match="function_memory_application"):
        catalog.save(value)
    with pytest.raises(ValueError, match="application_filter_invalid"):
        application_filter(value["application"])
    with pytest.raises(ValueError, match="application_filter_invalid"):
        catalog.list(value["application"])


@pytest.mark.parametrize("application", [{}, {"window_class": "OnlyClass"}, {"executable_name": ""},
    {"executable_name": True}, {"executable_name": "calculator.exe", "process_id": 42}, [], True])
def test_discovery_application_filter_is_strict_even_when_checkbox_is_off(tmp_path, application):
    with pytest.raises(ValueError, match="application_filter_invalid"):
        service(tmp_path).handle({"action": "discover", "application": application})


def test_parameter_names_and_conditions_survive_without_old_values_or_defaults(tmp_path):
    catalog = FunctionMemoryCatalog(tmp_path)
    value = parameter_definition()
    secret = "PRIVATE-OLD-RECORD-374"
    value["parameters"]["query"]["default"] = secret
    value["title"] += " " + secret
    value["plan"]["goal"] += " " + secret
    for rule in (value["plan"]["steps"][0]["verification"], value["plan"]["completion"]["verification"]):
        rule["decision_condition"] += " " + secret
    entry = reviewed(catalog, value)
    card, = catalog.discover()["cards"]
    assert card["revision_sha256"] == entry["revision_sha256"]
    assert card["parameters"]["query"] == {"type": "string", "required": True}
    assert card["current_inputs_required"] == ["confirm", "query"]
    assert card["steps"][0]["input_parameter"] == "query"
    assert card["steps"][0]["clear_existing"] is True
    assert card["steps"][0]["submit_search"] is True
    assert secret not in json.dumps(card)
    assert "default" not in json.dumps(card)
    assert "{input:query}" in card["title"]


@pytest.mark.parametrize("field", ["title", "plan_title", "goal", "action_goal", "decision_condition",
                                   "native_condition", "dynamic_content"])
def test_known_default_in_fixed_semantics_is_reference_only_and_cannot_prepare_old_effects(tmp_path, field):
    manager = service(tmp_path)
    manager.session.session = tmp_path / "session"
    manager.session.session.mkdir()
    set_learning_enabled(manager.library_root, True)
    value = fixed_definition()
    secret = "PRIVATE-OLD-RECORD-374"
    value["parameters"] = {"record": {"type": "string", "required": False, "default": secret}}
    if field == "title":
        value["title"] += " " + secret
    elif field == "plan_title":
        value["plan"]["title"] += " " + secret
    elif field == "goal":
        value["plan"]["goal"] += " " + secret
    elif field == "action_goal":
        value["plan"]["steps"][0]["action"]["goal"] += " " + secret
    else:
        if field == "decision_condition":
            rule = {"kind": "agent_judgment", "decision_condition": "The deleted record is " + secret}
        elif field == "dynamic_content":
            rule = {"kind": field, "decision_condition": "The chart changed.", "target_description": secret}
        else:
            rule = {"kind": field, "condition": {"text": secret, "control_type": "Text"},
                "decision_condition": "Details are visible."}
        value["plan"]["steps"][0]["verification"] = deepcopy(rule)
        value["plan"]["completion"]["verification"] = rule
    entry = reviewed(manager.catalog, value)
    card, = manager.handle({"action": "discover"})["cards"]
    assert secret not in json.dumps(card)
    if field == "native_condition":
        assert card["completion"]["condition"]["text"] == "{input:record}"
        assert card["effects"] == ["Details are visible."]
    elif field == "dynamic_content":
        assert card["completion"]["target_description"] == "{input:record}"
    assert card["execution_scope"] == "fixed_ui_sequence"
    assert card["eligibility"]["automatic_prepare"] is False
    binding = {key: entry[key] for key in ("memory_id", "revision_sha256")}
    with pytest.raises(ValueError, match="automatic_prepare_unavailable"):
        manager.handle({"action": "prepare", **binding, "inputs": {"record": "CURRENT-RECORD"},
            "application": value["application"], "mode": "trial", "start_request_id": "memory-intent-old-semantics",
            "current_task": {"goal": "Open the current record", "business_checks": ["Check the current record"]}})
    # The explicit legacy contract still compiles the exact immutable revision.
    manual = manager.handle({"action": "compile", **binding, "inputs": {}, "mode": "trial"})
    assert manual["plan"]["inputs"] == {"record": secret}
    assert manual["plan"]["goal"] == value["plan"]["goal"]
    assert not list(tmp_path.glob("**/commands/*.json"))


def test_structured_parameter_default_and_reference_names_do_not_count_as_old_semantic_prose(tmp_path):
    manager = service(tmp_path)
    manager.session.session = tmp_path / "session"
    manager.session.session.mkdir()
    set_learning_enabled(manager.library_root, True)
    value = fixed_definition()
    value["parameters"] = {"record_key": {"type": "string", "required": False, "default": "record_key"}}
    target = value["plan"]["steps"][0]["action"]["target_memory"]
    value["plan"]["steps"][0]["action"] = {"kind": "input_sequence", "field_goal": "Search field",
        "text": {"source": "input", "name": "record_key"}, "target_memory": target,
        "clear_existing": True, "submit_search": True}
    entry = reviewed(manager.catalog, value)
    card, = manager.handle({"action": "discover"})["cards"]
    assert card["eligibility"]["automatic_prepare"] is True
    assert card["current_inputs_required"] == ["record_key"]
    prepared = manager.handle({"action": "prepare", **{key: entry[key] for key in ("memory_id", "revision_sha256")},
        "inputs": {"record_key": "CURRENT-RECORD"}, "application": value["application"], "mode": "trial",
        "start_request_id": "memory-intent-current-parameter", "current_task": {
            "goal": "Search the current record", "business_checks": ["Check this task's record"]}})
    assert prepared["plan"]["inputs"] == {"record_key": "CURRENT-RECORD"}
    assert prepared["plan"]["steps"] == value["plan"]["steps"]


@pytest.mark.parametrize("default", ["record_id", "{record_id}"])
def test_condition_template_placeholder_is_syntax_even_when_a_default_has_the_same_text(tmp_path, default):
    catalog = FunctionMemoryCatalog(tmp_path)
    value = fixed_definition()
    value["parameters"] = {"record_key": {"type": "string", "required": False, "default": default}}
    target = value["plan"]["steps"][0]["action"]["target_memory"]
    value["plan"]["steps"][0]["action"] = {"kind": "input_sequence", "field_goal": "Search field",
        "text": {"source": "input", "name": "record_key"}, "target_memory": target,
        "clear_existing": True, "submit_search": True}
    rule = {"kind": "agent_judgment", "condition_binding": {"schema": "condition_binding.v1",
        "template": make_record_id_template(), "typed_parameters": {
            "record_id": {"source": "input", "name": "record_key"}}}}
    value["plan"]["steps"][0]["verification"] = deepcopy(rule)
    value["plan"]["completion"]["verification"] = rule
    entry = reviewed(catalog, value)
    card, = catalog.discover()["cards"]
    assert card["eligibility"]["automatic_prepare"] is True
    assert card["effects"] == ["The detail page record ID equals {record_id}."]
    compiled = catalog.compile(entry["memory_id"], entry["revision_sha256"], {"record_key": "CURRENT-RECORD"})
    assert compiled["inputs"] == {"record_key": "CURRENT-RECORD"}


@pytest.mark.parametrize("text", ["Old customer secret", {"source": "constant", "value": "Old customer secret"}])
def test_inline_input_values_are_not_discovered_as_automatically_callable_functions(tmp_path, text):
    catalog = FunctionMemoryCatalog(tmp_path)
    value = parameter_definition()
    value["plan"]["steps"][0]["action"]["text"] = text
    entry = reviewed(catalog, value)
    assert catalog.discover()["cards"] == []
    assert catalog.get(entry["memory_id"])["definition"] == value


@pytest.mark.parametrize("source", ["input", "literal"])
def test_bound_effects_expose_template_semantics_but_never_old_literal_condition_values(tmp_path, source):
    catalog = FunctionMemoryCatalog(tmp_path)
    value = parameter_definition()
    reference = {"source": "input", "name": "query"} if source == "input" else {
        "source": "literal", "value": "PRIVATE-OLD-ID"}
    rule = {"kind": "agent_judgment", "condition_binding": {
        "schema": "condition_binding.v1", "template": make_record_id_template(),
        "typed_parameters": {"record_id": reference}}}
    value["plan"]["steps"][0]["verification"] = deepcopy(rule)
    value["plan"]["completion"]["verification"] = rule
    reviewed(catalog, value)
    cards = catalog.discover()["cards"]
    if source == "literal":
        assert cards == []
    else:
        assert cards[0]["effects"] == ["The detail page record ID equals {record_id}."]
        assert cards[0]["completion"]["condition_inputs"] == ["query"]
        assert "typed_parameters" not in json.dumps(cards)


def test_fixed_inputs_with_read_only_steps_remain_eligible_and_show_the_read(tmp_path):
    catalog = FunctionMemoryCatalog(tmp_path)
    value = fixed_definition()
    value["plan"]["steps"].insert(0, {"step_id": "read", "action": {
        "kind": "read_text", "goal": "Read the current calculator mode"},
        "verification": {"kind": "agent_judgment"}})
    reviewed(catalog, value)
    card, = catalog.discover()["cards"]
    assert card["eligibility"]["automatic_prepare"] is True
    assert [step["kind"] for step in card["steps"]] == ["read_text", "click"]


def test_automatic_plan_card_includes_preconditions_and_all_mixed_step_semantics(tmp_path):
    catalog = FunctionMemoryCatalog(tmp_path / "function-memory")
    set_learning_enabled(tmp_path, True)
    value = capability_definition()
    value["memory_id"] = "auto-plan-" + "f" * 64
    value["function_contract"]["function_id"] = "runtime.learned_function"
    value["parameters"] = {"query": {"type": "string", "required": True}}
    steps = value["plan"]["steps"]
    steps[0]["action"]["target_memory"] = fixed_definition()["plan"]["steps"][0]["action"]["target_memory"]
    steps[1] = {"step_id": "read-current", "action": {"kind": "read_text", "goal": "Read current status"},
                "verification": {"kind": "agent_judgment"}}
    steps[2]["action"] = {"kind": "input_sequence", "field_goal": "Search this task's query",
        "text": {"source": "input", "name": "query"}, "clear_existing": True, "submit_search": True}
    value["plan"]["completion"] = {"step_id": steps[2]["step_id"], "verification": deepcopy(steps[2]["verification"])}
    entry = catalog.save(value, automatic_review={"reviewer_kind": "runtime",
        "reviewer_id": "verified-plan-learning", "reason": "Successful original fixed controls and current checks."})
    card, = catalog.discover("EXCEL.EXE")["cards"]
    assert card["memory_id"] == entry["memory_id"]
    assert card["execution_scope"] == "mixed_plan"
    assert card["eligibility"]["automatic_prepare"] is False
    assert [(step["kind"], step["goal"], step["grounding"]) for step in card["steps"]] == [
        ("click", "Open Insert", "stored_template"), ("read_text", "Read current status", "current_recognition"),
        ("input_sequence", "Search this task's query", "current_recognition")]
    assert card["preconditions"] == value["function_contract"]["agent_prepares"]
    assert card["preparation"] == value["function_contract"]["preparation"]
    assert card["business_checks"] == value["function_contract"]["return_to_agent"]["checklist"]
    assert card["preparation_verified"] is False and card["business_verification_required"] is True


def test_damaged_record_does_not_hide_valid_cards_and_reports_only_a_count(tmp_path):
    catalog = FunctionMemoryCatalog(tmp_path)
    valid = reviewed(catalog, fixed_definition())
    broken = reviewed(catalog, fixed_definition(memory_id="damaged-record"))
    path = catalog.root / broken["memory_id"] / "revisions" / (broken["revision_sha256"] + ".json")
    data = json.loads(path.read_text(encoding="utf-8"))
    data["title"] = "Tampered private path C:/secret"
    path.write_text(json.dumps(data), encoding="utf-8")
    result = catalog.discover()
    assert [card["memory_id"] for card in result["cards"]] == [valid["memory_id"]]
    assert result["unavailable_count"] == 1
    assert "secret" not in json.dumps(result) and "damaged-record" not in json.dumps(result)


def test_ambiguous_cards_are_returned_without_selection_or_execution(tmp_path):
    manager = service(tmp_path)
    set_learning_enabled(manager.library_root, True)
    for name in ("calculator-one", "calculator-two"):
        reviewed(manager.catalog, fixed_definition(memory_id=name))
    response = manager.handle({"action": "discover", "application": "CalculatorApp.exe"})
    assert len(response["cards"]) == 2
    assert not {"selected", "start_command", "plan", "success"}.intersection(response)
    assert manager.handle({"action": "discover", "application": "Other.exe"})["cards"] == []
    assert not list(tmp_path.glob("**/commands/*.json"))


@pytest.mark.parametrize("kind", ["native_condition", "dynamic_content"])
def test_same_label_revisions_keep_distinct_observable_results_through_prepare(tmp_path, kind):
    manager = service(tmp_path)
    manager.session.session = tmp_path / "session"
    manager.session.session.mkdir()
    set_learning_enabled(manager.library_root, True)
    value = fixed_definition(goal="Open the selected view")
    effects = ["Revenue chart", "Inventory chart"]
    parent = None
    for label in effects:
        rule = ({"kind": kind, "condition": {"text": label, "control_type": "Document"}}
            if kind == "native_condition" else {"kind": kind, "target_description": label,
                "decision_condition": "The displayed chart changes."})
        value["plan"]["steps"][0]["verification"] = deepcopy(rule)
        value["plan"]["completion"]["verification"] = rule
        revision = manager.catalog.save(value, parent_revision_sha256=parent)
        entry = manager.catalog.review(value["memory_id"], revision["revision_sha256"],
            reviewer_kind="agent", reviewer_id="reviewer", reason="Verified the visible chart")
        if parent is None:
            enable(manager.catalog, entry)
        parent = entry["revision_sha256"]
    cards = manager.handle({"action": "discover", "application": value["application"]})["cards"]
    assert [card["recommended_mode"] for card in cards] == ["reuse", "trial"]
    if kind == "native_condition":
        assert [card["effects"] for card in cards] == [[label] for label in effects]
        assert all(card["completion"]["condition"]["control_type"] == "Document" for card in cards)
    else:
        assert [card["completion"]["target_description"] for card in cards] == effects
    assert all(card["steps"][0]["verification"] == card["completion"] for card in cards)
    target = cards[1]
    prepared = manager.handle({"action": "prepare", "application": value["application"],
        "memory_id": target["memory_id"], "revision_sha256": target["revision_sha256"], "inputs": {},
        "mode": target["recommended_mode"], "start_request_id": "memory-intent-inventory-chart",
        "current_task": {"goal": "打开库存图表", "business_checks": ["核对当前库存数据"]}})
    assert prepared["plan"]["completion"]["verification"] == rule
    assert not list(manager.session.session.glob("commands/*.json"))


def test_projection_returns_independent_copies(tmp_path):
    catalog = FunctionMemoryCatalog(tmp_path)
    entry = reviewed(catalog, capability_definition())
    first = function_card(entry)
    first["application"]["executable_name"] = "wrong.exe"
    first["preparation"].clear()
    first["steps"].clear()
    assert function_card(entry) == catalog.discover()["cards"][0]
