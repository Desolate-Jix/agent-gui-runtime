"""Public standalone grounding clicks keep their actual command and handoff proof."""
from copy import deepcopy

import pytest

from app.core.json_snapshot import read_json_snapshot, write_json_snapshot
from app.function_memory.automatic_step import settle_automatic_step, standalone_command, standalone_learning_command
from app.function_memory.authoring import inspect_runtime_step
from app.function_memory.automation_settings import set_learning_enabled
from app.vision.grounding_handoff import GroundingHandoffStore
from app.vision.recognition_source import ClientVisionCapabilities, RecognitionSourceConfig
from tests.test_automatic_standalone_step import standalone
from tests.test_function_memory_teaching_proposal import recorded


@pytest.fixture
def grounded(standalone):
    state = standalone
    set_learning_enabled(state.root, False)
    assert state.run("public-click")["status"] == "off"
    set_learning_enabled(state.root, True)
    request_id, grounding_id = "public-click", "original-grounding"
    path = state.session / "responses" / (request_id + ".json")
    response = read_json_snapshot(path)
    result = response["result"]
    store = GroundingHandoffStore(state.session, owner_id="original-host")
    prepared = store.prepare(grounding_id, goal=state.command["request"]["goal"], capture=deepcopy(state.before),
        configuration=RecognitionSourceConfig(source="agent_current"),
        capabilities=ClientVisionCapabilities(image_transport="supported", current_vision="supported"))
    store.resolve(grounding_id, {"schema_version": "grounding.v1", "request_id": grounding_id,
        "capture_id": state.before["capture_id"], "status": "found", "coordinate_space": "capture_image_pixels",
        "image_size": state.before["image_size"], "candidates": [{"id": "target", "label": "Tools",
            "bbox": {"x": 146, "y": 60, "width": 28, "height": 20}, "click_point": {"x": 160, "y": 70},
            "evidence_source": "agent_visual"}], "selected_candidate_id": "target"})
    store.claim_execution(grounding_id, request_id)
    result["grounding_request_id"] = grounding_id
    result["response"]["data"]["result"]["recognition_plan"] = {"grounding_evidence": {
        "request_id": grounding_id, "capture_id": prepared["capture"]["capture_id"],
        "source_sha256": prepared["capture"]["sha256"], "source": "agent_current", "evidence_source": "agent_visual"}}
    store.finish_execution(grounding_id, request_id, result, input_attempted=True)
    response["command"] = {"kind": "grounding_execute", "request": {"grounding_request_id": grounding_id}}
    write_json_snapshot(state.session / "commands" / (request_id + ".json"), response["command"])
    write_json_snapshot(path, response)
    state.response_path, state.grounding_path = path, state.session / "grounding" / (grounding_id + ".json")
    return state


def test_original_public_grounding_click_learns_without_rewriting_commands_or_calling_input(grounded):
    state = grounded
    original = {path: path.read_bytes() for path in state.session.rglob("*") if path.is_file()}
    source = inspect_runtime_step(state.session, "public-click")
    assert source["event"]["kind"] == "grounding_execute"
    assert source["action"] == {"kind": "click", "goal": "Open record tools", "click_kind": "single"}
    assert source["terminal_receipt"]["path"] == str(state.grounding_path)
    result = settle_automatic_step(state.session, state.root, "public-click")
    assert result["status"] == "learned", result
    assert state.catalog.get(result["memory_id"])["status"] == "reviewed"
    card, = state.catalog.discover({"executable_name": "records.exe"})["cards"]
    assert card["memory_id"] == result["memory_id"] and card["eligibility"]["trial"] is True
    assert len(state.calls) == 1 and all(path.read_bytes() == raw for path, raw in original.items())
    assert settle_automatic_step(state.session, state.root, "public-click")["status"] == "needs_review"
    assert len(state.catalog.list()) == 1 and state.catalog.get(result["memory_id"])["status"] == "reviewed"


@pytest.mark.parametrize("damage", ["failed", "unknown", "scope_open", "unattempted", "another_claim", "cancelled",
    "different_goal", "different_instance", "different_source", "unproven_point", "changed_handoff_result", "changed_command"])
def test_failed_unknown_or_changed_grounding_cannot_teach(grounded, damage):
    state = grounded
    response, handoff = read_json_snapshot(state.response_path), read_json_snapshot(state.grounding_path)
    result = response["result"]
    if damage == "failed": result["response"]["success"] = False
    elif damage == "unknown": result["phase"] = "result_unknown"
    elif damage == "scope_open": result["local_input_scope_closed"] = False
    elif damage == "unattempted": handoff["input_attempted"] = False
    elif damage == "another_claim": handoff["execution_id"] = "another-click"
    elif damage == "cancelled": handoff["phase"] = "cancelled"
    elif damage == "different_goal": handoff["goal"] = "A different never-requested function"
    elif damage == "different_instance": handoff["capture"]["window_identity"]["process_create_time"] += 1
    elif damage == "different_source": handoff["capture"]["sha256"] = "f" * 64
    elif damage == "unproven_point": result["response"]["data"]["result"]["click_result"]["window_point"]["x"] += 1
    elif damage == "changed_handoff_result": handoff["execution_result"]["request"]["goal"] = "Changed result"
    elif damage == "changed_command": response["command"]["request"]["grounding_request_id"] = "missing-other"
    if damage not in {"changed_handoff_result", "changed_command"}:
        handoff["execution_result"] = deepcopy(result)
    write_json_snapshot(state.response_path, response)
    write_json_snapshot(state.grounding_path, handoff)
    assert settle_automatic_step(state.session, state.root, "public-click")["status"] == "needs_review"
    assert state.catalog.list() == [] and len(state.calls) == 1


def test_opt_out_grounding_never_creates_function_memory(grounded):
    set_learning_enabled(grounded.root, False)
    assert settle_automatic_step(grounded.session, grounded.root, "public-click") == {"status": "off"}
    assert grounded.catalog.list() == []


@pytest.mark.parametrize("reason", ["runtime_click_context_ambiguous", "runtime_click_result_unproven"])
def test_ambiguous_public_click_tells_agent_it_is_unsaved_and_keeps_original_authoring_route(grounded, monkeypatch, reason):
    from app.instant_receipt import compact_receipt
    monkeypatch.setattr("app.function_memory.automatic.suggest_runtime_click",
        lambda *_args, **_kwargs: {"status": "needs_review", "reason": reason})
    result = settle_automatic_step(grounded.session, grounded.root, "public-click")
    assert result["status"] == "needs_review" and result["saved"] is False and result["reason"] == reason
    assert result["evidence"] == {"tool": "instant_result", "arguments": {
        "request_id": "public-click", "detail": "full", "images": "both"}}
    assert "remember_sequence" in result["guidance"] and "Do not repeat input" in result["guidance"]
    assert compact_receipt({"automatic_learning": result})["automatic_learning"] == result
    assert grounded.catalog.list() == [] and len(grounded.calls) == 1


def test_handoff_changes_during_image_inspection_invalidate_the_original_source(grounded, monkeypatch):
    from app.function_memory import authoring
    image = authoring._image
    changed = []
    def change_during_read(*args):
        value = image(*args)
        if not changed:
            handoff = read_json_snapshot(grounded.grounding_path)
            handoff["owner_id"] = "a different source snapshot"
            write_json_snapshot(grounded.grounding_path, handoff)
            changed.append(True)
        return value
    monkeypatch.setattr(authoring, "_image", change_during_read)
    assert settle_automatic_step(grounded.session, grounded.root, "public-click")["status"] == "needs_review"
    assert grounded.catalog.list() == []


def test_handoff_revoked_after_visual_suggestion_cannot_save_a_memory(grounded, monkeypatch):
    from app.function_memory import automatic
    propose = automatic.suggest_runtime_click
    def revoke_after_proposal(*args, **kwargs):
        suggestion = propose(*args, **kwargs)
        assert suggestion["status"] == "suggested"
        handoff = read_json_snapshot(grounded.grounding_path)
        handoff["phase"] = "cancelled"
        write_json_snapshot(grounded.grounding_path, handoff)
        return suggestion
    monkeypatch.setattr(automatic, "suggest_runtime_click", revoke_after_proposal)
    assert settle_automatic_step(grounded.session, grounded.root, "public-click")["status"] == "needs_review"
    assert grounded.catalog.list() == []


def test_grounding_learning_admission_does_not_relabel_it_as_a_step():
    command = {"kind": "grounding_execute", "request": {"grounding_request_id": "original"}}
    assert standalone_learning_command(command) is True and standalone_command(command) is False
    assert standalone_learning_command({"kind": "grounding_prepare", "request": {"goal": "Tools"}}) is False
    assert standalone_learning_command({**command, "request": {**command["request"], "goal": "Forged"}}) is False


@pytest.mark.parametrize("damage", [None, "contradiction", "unknown", "partial", "open", "handoff_changed"])
def test_successor_checks_original_grounding_dispatch_before_continuing(grounded, monkeypatch, damage):
    from tests.test_task_plan_adaptive_review import cancelled_parent, successor_request

    state = grounded
    parent, _ = cancelled_parent(state.session, monkeypatch)
    request = successor_request(parent)
    response = read_json_snapshot(state.response_path)
    proof = read_json_snapshot(state.grounding_path)
    result = response["result"]
    # An ordinary grounding_execute click reports its dispatch in execution_path.
    for key in ("status", "success", "action_executed"):
        result.pop(key, None)
    if damage == "contradiction":
        result["action_executed"] = False
    elif damage == "unknown":
        result["action_executed"] = None
    elif damage == "partial":
        result["status"] = "partial"
    elif damage == "open":
        result["local_input_scope_closed"] = False
    proof["execution_result"] = deepcopy(result)
    if damage == "handoff_changed":
        proof["execution_id"] = "another-request"
    write_json_snapshot(state.response_path, response)
    write_json_snapshot(state.grounding_path, proof)
    before = set(state.session.glob("commands/*.json"))
    if damage:
        with pytest.raises(ValueError, match="original_input_not_quiescent|grounding_execution_unproven"):
            parent.runtime.control(request, "blocked-transport")
        assert set(state.session.glob("commands/*.json")) == before
    else:
        child = parent.runtime.control(request, "transport-first")
        same = parent.runtime.control(request, "transport-second")
        assert child["run_id"] == same["run_id"] != parent.run_id
        assert len(set(state.session.glob("commands/*.json")) - before) == 1
    assert len(state.calls) == 1
