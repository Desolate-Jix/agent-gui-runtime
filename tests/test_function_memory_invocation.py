"""Ordinary MCP callers discover exact functions and retain current task duties."""
import asyncio
from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.core.instant_attachment_transport import InstantAttachmentTransport
from app.core.json_snapshot import write_json_snapshot
from app.execution.task_plan_admission import TaskPlanRuntime
from app.function_memory.authoring import propose_step
from app.function_memory.automatic_step import _review, automatic_step_id
from app.function_memory.automation_settings import set_learning_enabled
from app.function_memory.invocation import read_function_invocation
from app.function_memory.service import FunctionMemoryService
from app.instant_mcp import build_server
from app.learning_memory.workflow_runtime import WorkflowRuntime
from tests.test_function_memory_authoring import original
from tests.test_function_memory_capability_runtime import (
    PREPARED, call, complete, contract,
)
from tests.test_task_plan_runner import TARGET
from tests.test_function_memory_verification import complete_memory_original


CURRENT = {"goal": "Open the details of this quarter's selected invoice",
    "business_checks": ["The details belong to this invocation's selected invoice", "Check its fields against this request"]}


@pytest.fixture
def m(tmp_path, original, monkeypatch):
    source_session, _, _, _, frames, request = original
    host = InstantAttachmentTransport(Path(__file__).resolve().parents[1], tmp_path)
    service = FunctionMemoryService(host)
    candidate = propose_step(source_session, service.library_root, request)
    steps = [{**deepcopy(candidate["step"]), "step_id": "fixed-" + str(index)} for index in range(3)]
    fixed_contract = contract()
    fixed_contract.update(function_id="records.open_selected_details", agent_prepares=["Select the current task's record"],
        return_to_agent={"verification_required": True, "checklist": ["Check the current record's data and task outcome"]})
    value = {"schema_version": "function_memory.v2", "memory_id": "open-selected-record",
        "title": "Open selected record details", "application": candidate["application"], "parameters": {},
        "function_contract": fixed_contract, "plan": {"schema_version": "task_plan.v3", "title": "Fixed record menu",
            "goal": "Complete the fixed record menu sequence", "steps": steps,
            "completion": {"step_id": steps[-1]["step_id"], "verification": deepcopy(steps[-1]["verification"])}}}
    saved = service.handle({"action": "save", "definition": value})["memory"]
    binding = {"memory_id": saved["memory_id"], "revision_sha256": saved["revision_sha256"]}
    service.handle({"action": "review", **binding, "reason": "Reviewed the original fixed control and UI result"})
    monkeypatch.setattr("app.function_memory.invocation_admission._actual_application",
        lambda *_: {"executable_name": "Records.exe", "window_class": "SyntheticWindow"})
    return active(SimpleNamespace(host=host, service=service, binding=binding,
        raw=Path(frames["after"]["image_path"]).read_bytes()))


def prepare(m, *, task=CURRENT, prepared=PREPARED, mode="trial", inputs=None, application=None,
            start_request_id="memory-intent-test-invocation"):
    return {"action": "prepare", **m.binding, "mode": mode, "start_request_id": start_request_id,
        "application": application or {"executable_name": "RECORDS.EXE", "window_class": "SyntheticWindow"},
        "inputs": {} if inputs is None else inputs, "prepared_context": deepcopy(prepared),
        "current_task": deepcopy(task)}


def active(m):
    # Management remains input-free; the semantic route belongs to this live session.
    m.host.session = m.host.data_root / ("session-" + "e" * 32)
    m.host.session.mkdir(exist_ok=True)
    set_learning_enabled(m.service.library_root, True)
    return m


def begin_prepared(m, prepared):
    session = m.host.session
    for name in ("commands", "responses", "captures", "agent-commands"):
        (session / name).mkdir(exist_ok=True)
    coordinator = SimpleNamespace(_memory_library_root=m.service.library_root, _decision_service=None)
    runtime = TaskPlanRuntime(session, coordinator, owner_id="semantic-test-owner", target_identity=lambda: deepcopy(TARGET),
        reviewed_runtime=WorkflowRuntime(session, coordinator), requires_client_vision=True)
    call = prepared["start_call"]
    first = runtime.control(call["command"]["request"], call["request_id"])
    return SimpleNamespace(runtime=runtime, co=coordinator, session=session, first=first,
        run_id=first["run_id"], memory_raw=m.raw)


def revised(m, definition):
    newer = m.service.catalog.save(definition, parent_revision_sha256=m.binding["revision_sha256"])
    m.binding["revision_sha256"] = newer["revision_sha256"]
    m.service.handle({"action": "review", **m.binding, "reason": "Reviewed the revised fixed function"})


@pytest.mark.parametrize("preparation", [{}, {"notes": {"type": "string", "required": False}}])
def test_mcp_empty_context_can_be_omitted_and_binds_the_same_start_request(m, preparation):
    from app.instant_mcp import InstantCommand
    definition = m.service.catalog.get(m.binding["memory_id"])["definition"]
    definition["function_contract"]["preparation"] = preparation
    revised(m, definition)
    server = build_server(m.host)
    request = prepare(m)
    request.pop("prepared_context")
    result = call(server, "instant_memory", {"request": request})
    assert result == call(server, "instant_memory", {"request": {**request, "prepared_context": {}}})
    assert result["plan"]["function_memory"]["prepared_context"] == {}
    compiled = call(server, "instant_memory", {"request": {"action": "compile", **m.binding, "inputs": {}, "mode": "trial"}})
    assert compiled["plan"] == result["plan"]
    command = result["start_call"]["command"]
    assert InstantCommand.model_validate(command).command() == command
    assert not list(m.host.session.glob("commands/*.json"))
    assert begin_prepared(m, result).first["current_task"] == CURRENT


def test_mcp_legacy_prepare_omits_context_and_rejects_explicit_v2_declarations(m):
    definition = m.service.catalog.get(m.binding["memory_id"])["definition"]
    definition["schema_version"] = "function_memory.v1"
    definition.pop("function_contract")
    revised(m, definition)
    server = build_server(m.host)
    request = prepare(m, prepared={})
    rejected = asyncio.run(server.call_tool("instant_memory", {"request": request}))
    assert rejected.is_error
    assert json.loads(rejected.content[0].text)["error"] == {
        "code": "function_memory_prepared_context_unsupported", "field": "prepared_context"}
    request.pop("prepared_context")
    result = call(server, "instant_memory", {"request": request})
    assert "prepared_context" not in result["plan"]["function_memory"]
    assert result["start_call"]["request_id"] == request["start_request_id"]
    assert not list(m.host.session.glob("commands/*.json"))


@pytest.mark.parametrize("context,code,missing", [
    (None, "required", ["data_description", "selected_range"]),
    ({"selected_range": "A1:B2"}, "missing", ["data_description"])])
def test_mcp_context_rejection_identifies_missing_fields_without_registering_or_sending_input(m, context, code, missing):
    server = build_server(m.host)
    request = prepare(m, prepared=context)
    if context is None:
        request.pop("prepared_context")
    rejected = asyncio.run(server.call_tool("instant_memory", {"request": request}))
    detail = json.loads(rejected.content[0].text)
    assert rejected.is_error and detail["status"] == "validation_rejected"
    assert detail["error"] == {"code": "function_memory_prepared_context_" + code,
        "field": "prepared_context", "missing_fields": missing}
    assert detail["action_executed"] is False
    assert not list(m.host.session.glob("function-invocations/*.json"))
    assert not list(m.host.session.glob("commands/*.json"))
    result = call(server, "instant_memory", {"request": prepare(m)})
    assert result["start_call"]["request_id"] == request["start_request_id"]


def test_prepared_trial_cannot_replace_newer_activation_using_an_old_enable_call(m):
    first = begin_prepared(m, m.service.handle(prepare(m)))
    _, done = complete(first)
    old_request = done["function_activation"]["enable_call"]["arguments"]["request"]
    definition = m.service.catalog.get(m.binding["memory_id"])["definition"]
    definition["title"] += " (revised)"
    revised(m, definition)
    second = begin_prepared(m, m.service.handle(prepare(m, start_request_id="memory-intent-revised")))
    _, done = complete(second)
    current = done["function_activation"]["enable_call"]["arguments"]["request"]
    enabled = m.service.handle(current)
    assert enabled["memory"]["revision_sha256"] == m.binding["revision_sha256"]
    assert "function_activation" not in first.runtime.backend.status(first.run_id)
    assert "function_activation" not in second.runtime.backend.status(second.run_id)
    with pytest.raises(ValueError, match="activation_revision_superseded"):
        m.service.handle(old_request)
    assert m.service.catalog.get(m.binding["memory_id"]) == enabled["memory"]
    assert m.service.handle(current) == enabled


def test_normal_mcp_discovery_preparation_trial_enable_and_paraphrased_reuse(m):
    server = build_server(m.host)
    discovered = call(server, "instant_memory", {"request": {"action": "discover",
        "application": {"executable_name": "records.exe", "window_class": "SyntheticWindow"}}})
    card, = discovered["cards"]
    assert {key: card[key] for key in m.binding} == m.binding
    assert card["eligibility"] == {"trial": True, "reuse": False, "automatic_prepare": True}
    assert card["recommended_mode"] == "trial"
    first = call(server, "instant_memory", {"request": prepare(m)})
    manual = m.service.handle({"action": "compile", **m.binding, "inputs": {}, "mode": "trial",
        "prepared_context": PREPARED})
    assert first["plan"] == manual["plan"]
    assert first["start_command"] == manual["start_command"]
    assert first["current_task"] == CURRENT
    assert first["business_verification"]["status"] == "not_performed_by_runtime"
    assert first["current_application"]["verified"] is False
    assert not list(m.host.data_root.glob("**/commands/*.json"))
    s = begin_prepared(m, first)
    _, final = complete(s)
    assert final["status"] == "completed"
    activation = final["function_activation"]
    assert activation["status"] == "business_verification_required"
    assert activation["business_checks"] == CURRENT["business_checks"]
    assert activation["evidence"] == final["function_outcome"]["evidence"]
    assert m.service.catalog.get(m.binding["memory_id"])["status"] == "reviewed"
    # The caller checks this current task, then uses the original trial's exact
    # projected enable call, rather than reconstructing IDs from prior context.
    enable_call = activation["enable_call"]
    call(server, enable_call["tool"], enable_call["arguments"])
    assert call(server, "instant_memory", {"request": {"action": "discover"}})["cards"][0]["recommended_mode"] == "reuse"
    other_task = {"goal": "Show the full information for the current selected annual invoice",
        "business_checks": ["These details belong to the new invoice selection", "Verify fields against the new record"]}
    current = {"selected_range": "Year!F2:H22", "data_description": "The Agent selected current yearly data"}
    reused = call(server, "instant_memory", {"request": prepare(m, task=other_task, prepared=current, mode="reuse",
        start_request_id="memory-intent-another-task")})
    assert reused["plan"]["steps"] == first["plan"]["steps"]
    assert reused["plan"]["function_memory"]["revision_sha256"] == card["revision_sha256"]
    assert reused["plan"]["function_memory"]["prepared_context"] == current
    assert reused["current_task"] == other_task
    assert reused["business_verification"]["checklist"] == other_task["business_checks"]
    assert other_task["goal"] not in json.dumps(m.service.catalog.get(card["memory_id"])["definition"])


@pytest.mark.parametrize("application", [{"executable_name": "other.exe"},
    {"executable_name": "records.exe", "window_class": "OtherClass"}])
def test_current_application_scope_cannot_select_a_foreign_card(m, tmp_path, application):
    if application["executable_name"] == "records.exe":
        original = m.service.catalog.get(m.binding["memory_id"])["definition"]
        original["application"]["window_class"] = "ExpectedClass"
        entry = m.service.catalog.save(original, parent_revision_sha256=m.binding["revision_sha256"])
        m.binding["revision_sha256"] = entry["revision_sha256"]
        m.service.handle({"action": "review", **m.binding, "reason": "Bound this function to its actual window class"})
    with pytest.raises(ValueError, match="discovered_revision_unavailable"):
        m.service.handle(prepare(m, application=application))
    assert not list(tmp_path.glob("**/commands/*.json"))


def test_off_or_disabled_revision_refuses_preparation_without_input(m, tmp_path):
    set_learning_enabled(m.service.library_root, False)
    assert m.service.handle({"action": "discover"})["cards"] == []
    with pytest.raises(ValueError, match="automatic_learning_disabled"):
        m.service.handle(prepare(m))
    set_learning_enabled(m.service.library_root, True)
    m.service.handle({"action": "disable", **m.binding})
    with pytest.raises(ValueError, match="discovered_revision_unavailable"):
        m.service.handle(prepare(m))
    assert not list(tmp_path.glob("**/commands/*.json"))


def test_preparation_never_inherits_a_stored_input_default(m):
    service = m.service
    value = service.catalog.get(m.binding["memory_id"])["definition"]
    value["parameters"] = {"title": {"type": "string", "required": False, "default": "Previous customer 731"}}
    target = value["plan"]["steps"][0]["action"]["target_memory"]
    value["plan"]["steps"][0]["action"] = {"kind": "input_sequence", "field_goal": "Chart title", "target_memory": target,
        "text": {"source": "input", "name": "title"}, "clear_existing": True, "submit_search": False}
    saved = service.handle({"action": "save", "definition": value,
        "parent_revision_sha256": m.binding["revision_sha256"]})["memory"]
    m.binding["revision_sha256"] = saved["revision_sha256"]
    service.handle({"action": "review", **m.binding, "reason": "The title is provided anew each invocation"})
    request = prepare(m)
    with pytest.raises(ValueError, match="current_inputs_required"):
        service.handle(request)
    request["inputs"] = {"title": "This quarter's revenue"}
    result = service.handle(request)
    assert result["plan"]["inputs"] == request["inputs"]
    assert "Previous customer 731" not in json.dumps(result)


def test_preparation_is_idempotent_and_changed_task_or_current_data_cannot_reuse_the_id(m):
    request = prepare(m)
    first = m.service.handle(request)
    assert m.service.handle(deepcopy(request)) == first
    run_id = first["function_invocation"]["run_id"]
    original = read_function_invocation(m.host.session, run_id)
    changed = deepcopy(request)
    changed["current_task"]["goal"] += " with a changed request"
    with pytest.raises(ValueError, match="invocation_request_conflict"):
        m.service.handle(changed)
    current = deepcopy(request)
    current["prepared_context"]["selected_range"] = "Other!A8:F8"
    with pytest.raises(ValueError, match="invocation_request_conflict"):
        m.service.handle(current)
    assert read_function_invocation(m.host.session, run_id) == original
    assert not list(m.host.data_root.glob("**/commands/*.json"))


def test_mixed_card_is_reference_only_and_cannot_dispatch_old_recognition_actions(m):
    value = m.service.catalog.get(m.binding["memory_id"])["definition"]
    value["plan"]["steps"][0]["action"].pop("target_memory")
    saved = m.service.handle({"action": "save", "definition": value,
        "parent_revision_sha256": m.binding["revision_sha256"]})["memory"]
    m.binding["revision_sha256"] = saved["revision_sha256"]
    m.service.handle({"action": "review", **m.binding, "reason": "This partly learned plan is reference material"})
    card = next(card for card in m.service.handle({"action": "discover"})["cards"]
        if card["revision_sha256"] == saved["revision_sha256"])
    assert card["execution_scope"] == "mixed_plan"
    assert card["eligibility"]["automatic_prepare"] is False
    with pytest.raises(ValueError, match="automatic_prepare_unavailable"):
        m.service.handle(prepare(m))
    assert not list(m.host.data_root.glob("**/commands/*.json"))


def test_automatic_standalone_card_uses_the_existing_plan_trial_and_enable_path(m):
    value = m.service.catalog.get(m.binding["memory_id"])["definition"]
    value.pop("function_contract")
    value["schema_version"] = "function_memory.v1"
    value["plan"]["steps"] = value["plan"]["steps"][:1]
    step = value["plan"]["steps"][0]
    value["plan"]["completion"] = {"step_id": step["step_id"], "verification": deepcopy(step["verification"])}
    value["memory_id"] = automatic_step_id(value["application"], step["action"])
    saved = m.service.catalog.save(value, automatic_review=_review())
    m.binding = {"memory_id": saved["memory_id"], "revision_sha256": saved["revision_sha256"]}
    request = prepare(m)
    request.pop("prepared_context")
    compiled = m.service.handle(request)
    s = begin_prepared(m, compiled)
    complete_memory_original(s)
    final = s.runtime.tick(force=True)
    assert final["status"] == "completed"
    assert final["function_activation"]["business_checks"] == CURRENT["business_checks"]
    enabled = m.service.handle(final["function_activation"]["enable_call"]["arguments"]["request"])
    assert enabled["memory"]["status"] == "enabled"
    request.update(mode="reuse", start_request_id="memory-intent-standalone-paraphrase",
        current_task={"goal": "Show this other selected record", "business_checks": ["Verify this current record's details"]})
    reused = m.service.handle(request)
    assert reused["plan"]["function_memory"]["revision_sha256"] == saved["revision_sha256"]
    assert reused["plan"]["function_memory"]["mode"] == "reuse"


@pytest.mark.parametrize("current_task", [{}, {"goal": "", "business_checks": ["Check current data"]},
    {"goal": "Do this task", "business_checks": []},
    {"goal": "Do this task", "business_checks": ["Check current data"], "business_success": True}])
def test_current_task_obligation_is_required_and_cannot_claim_success(m, current_task):
    with pytest.raises(ValueError, match="current_task_invalid"):
        m.service.handle(prepare(m, task=current_task))


def test_actual_execution_tools_teach_normal_agent_discovery_and_abstention(m):
    server = build_server(m.host)
    tools = asyncio.run(server.list_tools())
    for name in ("instant_run", "instant_submit", "instant_memory"):
        text = next(tool.description for tool in tools if tool.name == name)
        assert text.startswith("Ordinary Agent tasks:")
        for contract in ("action:'discover'", "action:'prepare'", "one unambiguous equivalent fixed function",
                         "different function", "current_task", "business_checks", "original receipts"):
            assert contract in text


@pytest.mark.parametrize("status", ["focused", "launched_window_ready"])
@pytest.mark.parametrize("detail", ["compact", "full"])
def test_successful_window_receipt_provides_an_exact_scoped_discovery_call(m, status, detail):
    from tests.test_launched_window_close import IDENTITY
    server = build_server(m.host)
    identity = {**IDENTITY, "executable_path": r"C:\Apps\records.exe"}
    source = {"status": "returned", "command": {"kind": "select", "handle": 101, "process_id": 202},
        "result": {"status": status, "window": {"handle": 101, "process_id": 202},
            **({"native_identity": identity} if status == "focused" else
               {"launch_ownership": {"identity": identity}})}}
    path = m.host.session / "responses" / "selected-original.json"
    path.parent.mkdir(exist_ok=True)
    write_json_snapshot(path, source)
    original_bytes = path.read_bytes()
    received = call(server, "instant_result", {"request_id": "selected-original", "detail": detail})
    discovery = received["function_discovery"]
    assert discovery == {"tool": "instant_memory", "arguments": {"request": {"action": "discover",
        "application": {"executable_name": "Records.exe", "window_class": "SyntheticWindow"}}}}
    card, = call(server, discovery["tool"], discovery["arguments"])["cards"]
    assert card["memory_id"] == m.binding["memory_id"]
    assert path.read_bytes() == original_bytes
    assert not list(m.host.session.glob("commands/*.json"))


@pytest.mark.parametrize("change", ["same", "different_app", "different_package", "missing", "different_exe",
                                   "unknown_original", "unknown_both"])
def test_window_discovery_never_relabels_an_original_application(m, monkeypatch, change):
    from tests.test_launched_window_close import IDENTITY
    package = {"application_user_model_id": "vendor.tools_123!calculator", "package_family_name": "vendor.tools_123"}
    identity = {**IDENTITY, "executable_path": r"C:\Windows\System32\ApplicationFrameHost.exe",
        "packaged_application": {**package, "process_id": 55, "process_create_time": 23.5}}
    current = {"executable_name": "ApplicationFrameHost.exe", "window_class": "ApplicationFrameWindow",
        **{key: value.upper() for key, value in package.items()}}
    if change == "different_app":
        current["application_user_model_id"] = "vendor.tools_123!notes"
    elif change == "different_package":
        current.update(application_user_model_id="vendor.other_123!calculator", package_family_name="vendor.other_123")
    elif change in ("missing", "unknown_both"):
        for key in package:
            current.pop(key)
    elif change == "different_exe":
        identity = IDENTITY
    if change in ("unknown_original", "unknown_both"):
        identity.pop("packaged_application")
    monkeypatch.setattr("app.function_memory.invocation_admission._actual_application", lambda _: current)
    path = m.host.session / "responses" / "original-window.json"
    path.parent.mkdir(exist_ok=True)
    write_json_snapshot(path, {"status": "returned", "result": {"status": "focused",
        "window": {"handle": 101, "process_id": 202}, "native_identity": identity}})
    original = path.read_bytes()
    received = call(build_server(m.host), "instant_result", {"request_id": "original-window", "detail": "compact"})
    assert received["operation_succeeded"] is True
    hint = received["function_discovery"]
    if change == "same":
        assert hint["arguments"]["request"]["application"] == current
    else:
        assert hint["status"] == "application_unavailable" and "arguments" not in hint
    assert path.read_bytes() == original and not list(m.host.session.glob("commands/*.json"))


@pytest.mark.parametrize("enabled", [True, False])
def test_missing_window_identity_does_not_offer_unscoped_discovery_or_retry_input(m, monkeypatch, enabled):
    set_learning_enabled(m.service.library_root, enabled)
    (m.host.session / "responses").mkdir(exist_ok=True)
    write_json_snapshot(m.host.session / "responses" / "unscoped-window.json", {
        "status": "returned", "result": {"status": "focused", "window": {"handle": 101, "process_id": 202}}})
    monkeypatch.setattr(m.service.catalog.__class__, "discover", lambda *_: pytest.fail("Receipt must not enumerate cards"))
    received = call(build_server(m.host), "instant_result", {"request_id": "unscoped-window", "detail": "compact"})
    if enabled:
        assert received["function_discovery"]["status"] == "application_unavailable"
        assert "arguments" not in received["function_discovery"]
    else:
        assert "function_discovery" not in received
    assert received["automatic_retry_allowed"] is False


@pytest.mark.parametrize("failure", ["changed_window", "unreadable_class"])
def test_window_discovery_does_not_publish_invalid_or_stale_live_application(m, monkeypatch, failure):
    from tests.test_launched_window_close import IDENTITY
    def actual(_target):
        if failure == "changed_window":
            raise ValueError("function_memory_invocation_window_changed")
        return {"executable_name": "Records.exe", "window_class": None}
    monkeypatch.setattr("app.function_memory.invocation_admission._actual_application", actual)
    (m.host.session / "responses").mkdir(exist_ok=True)
    write_json_snapshot(m.host.session / "responses" / "changed-window.json", {
        "status": "returned", "result": {"status": "focused", "native_identity": IDENTITY,
            "window": {"handle": 101, "process_id": 202}}})
    received = call(build_server(m.host), "instant_result", {"request_id": "changed-window"})
    assert received["function_discovery"]["status"] == "application_unavailable"
    assert "arguments" not in received["function_discovery"]


@pytest.mark.parametrize("change", ["off", "missing_current_task"])
def test_prepared_trial_activation_rechecks_opt_in_and_current_task_before_enabling(m, change):
    from app.function_memory.invocation import invocation_path
    prepared = m.service.handle(prepare(m))
    scene = begin_prepared(m, prepared)
    assert "function_activation" not in scene.first
    _, final = complete(scene)
    enable_request = final["function_activation"]["enable_call"]["arguments"]["request"]
    if change == "off":
        set_learning_enabled(m.service.library_root, False)
        error = "automatic_learning_disabled"
    else:
        invocation_path(m.host.session, scene.run_id).unlink()
        error = "validation_current_task_unavailable"
    assert "function_activation" not in scene.runtime.backend.status(scene.run_id)
    with pytest.raises(ValueError, match=error):
        m.service.handle(enable_request)
    assert m.service.catalog.get(m.binding["memory_id"])["status"] == "reviewed"
