"""Real local catalog/runner/evidence fixtures; no desktop or input dispatch."""
from copy import deepcopy

import pytest

from app.core.json_snapshot import read_json_snapshot, write_json_snapshot
from app.function_memory.handoff import handle_handoff
from tests.test_function_memory_capability_runtime import managed, begin, complete, compile_request, PREPARED
from tests.test_function_memory_verification import complete_memory_original


@pytest.fixture
def finished(tmp_path):
    m = managed(tmp_path)
    entry = m.service.catalog.get(**m.binding)
    value = deepcopy(entry["definition"])
    value["parameters"] = {"query": {"type": "string", "required": True},
        "count": {"type": "integer", "required": False}}
    saved = m.service.catalog.save(value, parent_revision_sha256=entry["revision_sha256"])
    m.binding = {"memory_id": saved["memory_id"], "revision_sha256": saved["revision_sha256"]}
    m.service.handle({"action": "review", **m.binding, "reason": "Offline handoff fixture"})
    m.compiled = m.service.handle({**compile_request(m), "inputs": {"query": "source-value", "count": 2}})
    s = begin(m, m.compiled)
    m.original, m.final = complete(s)
    m.service.handle({"action": "enable", **m.binding, "validation_run_id": s.run_id})
    return m


def choice(m):
    return {"choice_id": "same-function", **m.binding, "mapping": {
        "inputs": {"query": {"from": "source_inputs", "key": "query"}},
        "prepared_context": {name: {"from": "source_prepared_context", "key": name} for name in PREPARED}}}


def create(m, **changes):
    request = {"action": "handoff_create", "task_id": "task-one", "source_run_id": m.s.run_id,
        "allowed_next": [choice(m)], **changes}
    return handle_handoff(m.service, request)


def get(m, **changes):
    return handle_handoff(m.service, {"action": "handoff_get", "source_run_id": m.s.run_id, **changes})


def decide(m, current, decision="next", **changes):
    request = {"action": "handoff_decide", "handoff_id": current["handoff_id"], "decision_id": "decide-one",
        "basis_sha256": current["basis_sha256"], "decision": decision, "reason": "Agent inspected the original result"}
    if decision == "next":
        request["choice_id"] = "same-function"
    return handle_handoff(m.service, {**request, **changes})


def tree(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def second_run(m):
    compiled = m.service.handle({**compile_request(m, mode="reuse"), "inputs": {"query": "second", "count": 5}})
    first = m.s.runtime.control(compiled["start_command"]["request"], "second-source")
    m.s.run_id = first["run_id"]
    m.s.first = first
    return first


def test_completed_source_only_returns_ordinary_compile_and_stable_start_id(finished):
    m = finished
    current = create(m)
    assert current["allowed_decisions"] == ["next", "wait", "stop"]
    assert current["source_outcome"] == m.final["function_outcome"]
    assert current["source"]["inputs"] == {"query": "source-value", "count": 2}
    assert current["source"]["prepared_context"] == PREPARED
    before = tree(m.s.session)
    result = decide(m, current)
    expected = m.service.handle({**compile_request(m, mode="reuse"), "inputs": {"query": "source-value"}})
    assert result["status"] == "next_ready" and result["compiled"] == expected
    assert result["start_command"] == expected["start_command"]
    assert result["next_request_id"].startswith("handoff-next-")
    assert result["final_inputs"] == {"query": "source-value"}
    assert result["final_prepared_context"] == PREPARED
    assert result["input_executed"] is False
    assert result["handoff"]["allowed_decisions"] == []
    assert result["handoff"]["source_outcome"]["business_verification"]["status"] == "not_performed_by_runtime"
    assert {p: b for p, b in tree(m.s.session).items() if not p.startswith("function-handoffs/")} == {
        p: b for p, b in before.items() if not p.startswith("function-handoffs/")}
    after = tree(m.s.session)
    assert decide(m, current) == result
    assert tree(m.s.session) == after


def test_create_is_idempotent_get_is_read_only_and_new_service_reads_original_revision(finished):
    m = finished
    first = create(m)
    before = tree(m.host.data_root)
    assert create(m) == first
    assert get(m) == first
    assert handle_handoff(m.service, {"action": "handoff_get", "handoff_id": first["handoff_id"]}) == first
    assert tree(m.host.data_root) == before
    with pytest.raises(ValueError, match="create_conflict"):
        create(m, task_id="different-task")
    old = m.service.catalog.get(**m.binding)
    newer = deepcopy(old["definition"])
    newer["title"] += " edited"
    saved = m.service.catalog.save(newer, parent_revision_sha256=old["revision_sha256"])
    assert saved["status"] == "draft"
    from app.function_memory.service import FunctionMemoryService
    observed = handle_handoff(FunctionMemoryService(m.host), {"action": "handoff_get", "source_run_id": m.s.run_id})
    assert observed["choices"][0]["revision_sha256"] == m.binding["revision_sha256"]
    assert observed["choices"][0]["status"] == "available"
    assert observed["source"] == first["source"]


def test_missing_get_does_not_create_any_handoff_directory(finished):
    m = finished
    assert not (m.s.session / "function-handoffs").exists()
    before = tree(m.host.data_root)
    with pytest.raises(ValueError, match="^function_memory_handoff_not_found$"):
        get(m)
    assert tree(m.host.data_root) == before
    assert not (m.s.session / "function-handoffs").exists()


@pytest.mark.parametrize("binding", [{}, {"handoff_id": "handoff-trial-a", "source_run_id": "trial-a"},
    {"source_run_id": "../escape"}, {"handoff_id": "../escape"}])
def test_get_rejects_ambiguous_or_escaping_binding(finished, binding):
    with pytest.raises(ValueError):
        handle_handoff(finished.service, {"action": "handoff_get", **binding})


@pytest.mark.parametrize("mutation", ["missing_input", "missing_prepared", "prepared_into_input", "input_into_prepared",
    "expression", "unknown_destination", "missing_source", "type", "duplicate", "draft"])
def test_create_rejects_invalid_or_unavailable_choices_without_publishing_record(finished, mutation):
    m = finished
    row = choice(m)
    if mutation == "missing_input": row["mapping"]["inputs"] = {}
    if mutation == "missing_prepared": row["mapping"]["prepared_context"] = {}
    if mutation == "prepared_into_input": row["mapping"]["inputs"]["query"]["from"] = "source_prepared_context"
    if mutation == "input_into_prepared": row["mapping"]["prepared_context"]["selected_range"]["from"] = "source_inputs"
    if mutation == "expression": row["mapping"]["inputs"]["query"] = {"from": "expression", "key": "query + 'x'"}
    if mutation == "unknown_destination": row["mapping"]["inputs"]["other"] = {"from": "source_inputs", "key": "query"}
    if mutation == "missing_source": row["mapping"]["inputs"]["query"]["key"] = "missing"
    if mutation == "type": row["mapping"]["inputs"]["query"]["key"] = "count"
    rows = [row, deepcopy(row)] if mutation == "duplicate" else [row]
    if mutation == "draft":
        entry = m.service.catalog.get(**m.binding)
        value = deepcopy(entry["definition"])
        value["title"] += " draft"
        row["revision_sha256"] = m.service.catalog.save(value,
            parent_revision_sha256=entry["revision_sha256"])["revision_sha256"]
    with pytest.raises(ValueError):
        create(m, allowed_next=rows)
    assert not list((m.s.session / "function-handoffs").glob("trial-*.json"))


@pytest.mark.parametrize("values,error", [({}, "agent_value_missing"), ({"text": 42}, "input_type_invalid"),
    ({"text": "next", "extra": "unused"}, "agent_values_unknown")])
def test_next_rejects_missing_wrong_type_or_unused_agent_values(finished, values, error):
    m = finished
    row = choice(m)
    row["mapping"]["inputs"]["query"] = {"from": "agent_values", "key": "text"}
    current = create(m, allowed_next=[row])
    before = tree(m.s.session)
    with pytest.raises(ValueError, match=error):
        decide(m, current, agent_values=values)
    assert tree(m.s.session) == before
    assert get(m)["decision_history"] == []


def test_explicit_agent_values_bind_inputs_and_prepared_separately(finished):
    m = finished
    row = choice(m)
    row["mapping"]["inputs"]["query"] = {"from": "agent_values", "key": "actual_text"}
    row["mapping"]["inputs"]["count"] = {"from": "source_inputs", "key": "count"}
    row["mapping"]["prepared_context"]["selected_range"] = {"from": "agent_values", "key": "new_selection"}
    current = create(m, allowed_next=[row])
    result = decide(m, current, agent_values={"actual_text": "new actual input", "new_selection": "Other!G1:J9"})
    assert result["final_inputs"] == {"query": "new actual input", "count": 2}
    assert result["final_prepared_context"]["selected_range"] == "Other!G1:J9"
    assert result["source_inputs"] == {"query": "source-value", "count": 2}
    assert result["source_prepared_context"] == PREPARED


def test_wait_is_not_closed_stop_closes_only_handoff_and_decision_replays_original_response(finished):
    m = finished
    current = create(m)
    waiting = decide(m, current, "wait")
    assert waiting["status"] == "wait" and waiting["handoff"]["closed_by"] is None
    assert len(waiting["handoff"]["decision_history"]) == 1
    stopped = decide(m, get(m), "stop", decision_id="stop-later")
    assert stopped["status"] == "stopped" and stopped["handoff"]["allowed_decisions"] == []
    assert decide(m, current, "wait") == waiting
    assert m.s.runtime.backend.status(m.s.run_id)["status"] == "completed"
    with pytest.raises(ValueError, match="decision_conflict"):
        decide(m, current, "wait", reason="changed reason")
    with pytest.raises(ValueError, match="handoff_closed"):
        decide(m, get(m), "wait", decision_id="new-after-stop")


@pytest.mark.parametrize("state", ["pending", "unknown", "cancel_requested", "review_wait", "reviewed_not_continued"])
def test_unsettled_source_can_only_wait_or_stop_and_original_controls_are_preserved(finished, state):
    m = finished
    second_run(m)
    if state in {"unknown", "cancel_requested"}:
        complete_memory_original(m.s, status="unknown")
        m.s.runtime.tick(force=True)
        if state == "cancel_requested":
            m.s.runtime.control({"action": "cancel", "run_id": m.s.run_id}, "cancel-second")
    elif state in {"review_wait", "reviewed_not_continued"}:
        original = complete_memory_original(m.s, matched=False)
        snapshot = m.s.runtime.tick(force=True)
        if state == "reviewed_not_continued":
            request = snapshot["caller_controls"]["review"]["request"]
            m.s.runtime.control({**request, "verdict": "success", "reason": "Reviewed original pixels"}, "review-second")
    status = m.s.runtime.control({"action": "status", "run_id": m.s.run_id}, "read-original")
    current = create(m)
    assert current["allowed_decisions"] == ["wait", "stop"]
    assert current["caller_controls"] == status.get("caller_controls", {})
    before = tree(m.s.session)
    with pytest.raises(ValueError, match="next_not_ready"):
        decide(m, current)
    assert tree(m.s.session) == before
    waiting = decide(m, current, "wait")
    assert waiting["handoff"]["caller_controls"] == current["caller_controls"]
    stopped = decide(m, get(m), "stop", decision_id="stop-only-handoff")
    assert stopped["handoff"]["source_status"] == status["status"]
    assert m.s.runtime.control({"action": "status", "run_id": m.s.run_id}, "read-after-stop")["runner_state"] == status["runner_state"]


def test_basis_rejects_source_progress_after_agent_read(finished):
    m = finished
    second_run(m)
    current = create(m)
    complete_memory_original(m.s)
    m.s.runtime.tick(force=True)
    assert get(m)["basis_sha256"] != current["basis_sha256"]
    with pytest.raises(ValueError, match="basis_changed"):
        decide(m, current, "wait")


def test_final_review_completed_trial_still_requires_original_continue_before_next(finished):
    m = finished
    second_run(m)
    for _ in range(2):
        complete_memory_original(m.s)
        m.s.runtime.tick(force=True)
    complete_memory_original(m.s, matched=False)
    waiting = m.s.runtime.tick(force=True)
    request = waiting["caller_controls"]["review"]["request"]
    reviewed = m.s.runtime.control({**request, "verdict": "success", "reason": "Inspected original final frame"}, "review-final")
    assert reviewed["status"] == "completed" and reviewed["runner_state"] == "waiting"
    current = create(m)
    assert current["caller_controls"] == reviewed["caller_controls"]
    assert current["allowed_decisions"] == ["wait", "stop"]
    with pytest.raises(ValueError, match="next_not_ready"):
        decide(m, current)
    before = len(list(m.s.session.glob("commands/trial-exec-*.json")))
    m.s.runtime.control(reviewed["caller_controls"]["continue"]["request"], "settle-original-final")
    ready = get(m)
    assert ready["runner_state"] == "completed" and "next" in ready["allowed_decisions"]
    assert ready["basis_sha256"] != current["basis_sha256"]
    assert decide(m, ready)["status"] == "next_ready"
    assert len(list(m.s.session.glob("commands/trial-exec-*.json"))) == before


def test_changed_original_pixels_disable_next_without_faking_business_outcome(finished):
    m = finished
    current = create(m)
    m.original.after.write_bytes(b"changed original pixels")
    observed = get(m)
    assert observed["allowed_decisions"] == ["wait", "stop"]
    assert "evidence_changed" in observed["next_blocked_reason"]
    assert observed["source_outcome"]["business_verification"]["status"] == "not_performed_by_runtime"
    with pytest.raises(ValueError, match="next_not_ready"):
        decide(m, current)


def test_disabled_pinned_choice_does_not_fall_through_to_new_revision(finished):
    m = finished
    current = create(m)
    m.service.handle({"action": "disable", **m.binding})
    observed = get(m)
    assert observed["choices"][0]["revision_sha256"] == m.binding["revision_sha256"]
    assert observed["choices"][0]["status"] == "unavailable"
    assert observed["allowed_decisions"] == ["wait", "stop"]
    with pytest.raises(ValueError, match="next_not_ready"):
        decide(m, current)


def test_successful_next_retry_does_not_recompile_or_revalidate_mutated_source(finished, monkeypatch):
    m = finished
    current = create(m)
    original = decide(m, current)
    m.original.after.write_bytes(b"later evidence change")
    def forbidden(*args, **kwargs):
        pytest.fail("An idempotent decision retry must read its original result only")
    monkeypatch.setattr(m.service, "handle", forbidden)
    monkeypatch.setattr(m.service, "_validated_run_plan", forbidden)
    assert decide(m, current) == original


def test_runner_terminal_with_original_wait_or_ticket_is_not_next_ready(finished):
    m = finished
    current = create(m)
    path = m.s.runtime.runner._path(m.s.run_id)
    runner = read_json_snapshot(path)
    runner["wait"] = {"wait_id": "original-still-unsettled", "reason": "verification_required", "run_id": m.s.run_id}
    write_json_snapshot(path, runner)
    observed = get(m)
    assert observed["runner_state"] == "completed" and observed["allowed_decisions"] == ["wait", "stop"]
    with pytest.raises(ValueError, match="basis_changed"):
        decide(m, current)


def test_changed_source_during_compile_is_not_published(finished, monkeypatch):
    m = finished
    current = create(m)
    original_handle = m.service.handle
    def changing(request):
        result = original_handle(request)
        path = m.s.runtime.runner._path(m.s.run_id)
        runner = read_json_snapshot(path)
        runner["wait"] = {"wait_id": "changed-during-compile", "reason": "verification_required", "run_id": m.s.run_id}
        write_json_snapshot(path, runner)
        return result
    monkeypatch.setattr(m.service, "handle", changing)
    with pytest.raises(ValueError, match="source_changed"):
        decide(m, current)
    assert get(m)["decision_history"] == []


@pytest.mark.parametrize("mutation", ["pixels", "disabled", "replaced", "selected_disabled_with_other"])
def test_last_read_rechecks_source_evidence_and_selected_revision_before_publication(finished, monkeypatch, mutation):
    m = finished
    catalog = m.service.catalog
    choices = [choice(m)]
    if mutation == "selected_disabled_with_other":
        value = deepcopy(catalog.get(**m.binding)["definition"])
        value["memory_id"] = "other-next"
        other = catalog.save(value)
        other = catalog.review(other["memory_id"], other["revision_sha256"], reviewer_kind="agent",
            reviewer_id="offline-test", reason="Other explicit catalog choice")
        trial = catalog.compile(other["memory_id"], other["revision_sha256"], {"query": "target"}, prepared_context=PREPARED)
        # Only catalog activation is doubled; the source run/evidence use the
        # real capability_runtime fixture above. No desktop trial is claimed.
        catalog.enable(other["memory_id"], other["revision_sha256"], validation_run_id="offline-target-validation",
            validate_run=lambda _: trial)
        second = choice(m)
        second.update(choice_id="other-choice", memory_id=other["memory_id"], revision_sha256=other["revision_sha256"])
        choices.append(second)
    current = create(m, allowed_next=choices)
    path = m.s.session / "function-handoffs" / (m.s.run_id + ".json")
    before = path.read_bytes()
    original_handle = m.service.handle
    def changing(request):
        result = original_handle(request)
        if mutation == "pixels":
            m.original.after.write_bytes(b"changed only after ordinary compile returned")
        elif mutation == "replaced":
            entry = catalog.get(**m.binding)
            value = deepcopy(entry["definition"])
            value["title"] += " replacement"
            newer = catalog.save(value, parent_revision_sha256=entry["revision_sha256"])
            catalog.review(newer["memory_id"], newer["revision_sha256"], reviewer_kind="agent",
                reviewer_id="offline-test", reason="Catalog replacement fixture")
            trial = catalog.compile(newer["memory_id"], newer["revision_sha256"], {"query": "replacement"},
                prepared_context=PREPARED)
            catalog.enable(newer["memory_id"], newer["revision_sha256"], validation_run_id="offline-replacement-validation",
                validate_run=lambda _: trial)
        else:
            catalog.disable(**m.binding)
        return result
    monkeypatch.setattr(m.service, "handle", changing)
    with pytest.raises(ValueError, match="^function_memory_handoff_next_not_ready$"):
        decide(m, current)
    assert path.read_bytes() == before
    observed = get(m)
    assert observed["decision_history"] == [] and observed["closed_by"] is None
    if mutation == "selected_disabled_with_other":
        assert "next" in observed["allowed_decisions"]
        assert [row["status"] for row in observed["choices"]] == ["unavailable", "available"]


def test_concurrent_same_decision_has_one_original_compilation(finished, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    m = finished
    current = create(m)
    original = m.service.handle
    calls = []
    def counted(request):
        calls.append(deepcopy(request))
        return original(request)
    monkeypatch.setattr(m.service, "handle", counted)
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(decide, m, current) for _ in range(2)]
        results = [future.result() for future in futures]
    assert results[0] == results[1]
    assert len(calls) == 1 and calls[0]["action"] == "compile"
    assert len(get(m)["decision_history"]) == 1


def test_new_current_session_does_not_find_or_create_original_handoff(finished):
    m = finished
    current = create(m)
    original_session = m.host.session
    new_session = m.host.data_root / ("session-" + "f" * 32)
    new_session.mkdir()
    m.host.session = new_session
    with pytest.raises(ValueError, match="^function_memory_handoff_not_found$"):
        handle_handoff(m.service, {"action": "handoff_get", "handoff_id": current["handoff_id"]})
    assert not (new_session / "function-handoffs").exists()
    m.host.session = original_session
    assert get(m)["handoff_id"] == current["handoff_id"]


@pytest.mark.parametrize("value", [None, [], {"action": []}, {"action": "handoff_get", "source_run_id": []}])
def test_malformed_requests_are_rejected_without_writes(finished, value):
    before = tree(finished.host.data_root)
    with pytest.raises(ValueError):
        handle_handoff(finished.service, value)
    assert tree(finished.host.data_root) == before
