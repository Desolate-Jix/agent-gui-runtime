"""只读闭合调用方计划的原输入事实；不重建执行权限或推定任务成功。"""
import hashlib
import json
from pathlib import Path
import re


_TERMINAL = {"completed", "failed", "cancelled"}


def _require(value, code):
    if not value:
        raise ValueError("session_input_task_plan_" + code)


def _digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
        separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()


def evidence_path(root, reference):
    """Validate an original, session-relative byte reference before cataloguing it."""
    _require(isinstance(reference, dict) and set(reference) == {"path", "sha256"}
        and isinstance(reference["path"], str) and bool(reference["path"])
        and isinstance(reference["sha256"], str) and len(reference["sha256"]) == 64
        and all(c in "0123456789abcdef" for c in reference["sha256"]), "evidence_invalid")
    relative = Path(reference["path"])
    path = (root / relative).resolve()
    _require(not relative.is_absolute() and path.is_relative_to(root) and path != root
        and path.is_file(), "evidence_path_invalid")
    return path.relative_to(root).as_posix()


def _review_bound(values, state, request, request_id):
    saved = values.get("task-plan-reviews/" + request_id + ".json")
    if saved == request:
        result = state["verification_results"].get(request_id)
        return isinstance(result, dict) and result.get("judged_by") == "agent"
    worker = values.get("agent-commands/" + request["execution_request_id"] + ".json", {})
    # Before-dispatch and field-value reviews remain evidence, never a new capability.
    for key, schema, stage in (("pre_action_review", "pre_action_review_packet.v1", "before"),
                               ("field_review", "field_review_packet.v1", "after")):
        record = worker.get(key)
        if not isinstance(record, dict) or record.get("review_request_id") != request_id:
            continue
        packet = record.get("packet") or {}
        return (record.get("review") == request and packet.get("schema") == schema
            and packet.get("packet_sha256") == _digest({k: v for k, v in packet.items() if k != "packet_sha256"})
            and all(packet.get(k) == request.get(k) for k in
                ("run_id", "step_id", "execution_request_id", "evidence_set_sha256", "assessment_round"))
            and packet.get("plan_sha256") == state["plan_sha256"]
            and request.get("review_packet_sha256") == packet["packet_sha256"]
            and request.get("evidence_sha256") == (packet.get(stage) or {}).get("sha256"))
    return False


def _automatic_start(journal, state, source, requested):
    """Authenticate the Runtime's saved selection, never a caller-supplied route."""
    from app.function_memory.automatic_plan import _contract, _eligible, pinned_invocation, plan_memory_ids
    fields = {"request_sha256", "target", "executable", "memory_id", "mode", "revision_sha256"}
    _require(isinstance(journal, dict) and fields <= set(journal) <= fields | {"outcome", "application", "source_plan_schema_version"}
        and _eligible(requested) and journal["request_sha256"] == _digest(requested)
        and journal["target"] == state["target_identity"]
        and isinstance(journal["executable"], str) and bool(journal["executable"])
        and not any(c in journal["executable"] for c in ("/", "\\", ":"))
        and journal["executable"] == journal["executable"].casefold()
        and journal["mode"] in {"learn", "trial", "reuse"}, "automatic_learning_binding")
    v2_source = requested["schema_version"] == "task_plan.v2"
    _require((journal.get("source_plan_schema_version") == "task_plan.v2") if v2_source
        else "source_plan_schema_version" not in journal, "automatic_learning_binding")
    application = journal.get("application")
    if "application" in journal:
        from app.agent.packaged_application_identity import package_scope, shared_application_host
        from app.function_memory.cards import application_filter
        _require(type(application) is dict and shared_application_host(journal["executable"])
            and application_filter(application) == application
            and application.get("executable_name") == journal["executable"]
            and package_scope(application) is not None, "automatic_learning_binding")
    _require(isinstance(journal["memory_id"], str), "automatic_learning_binding")
    invocation = pinned_invocation(requested, journal)
    _require(journal["memory_id"] in plan_memory_ids(journal["executable"], invocation, application), "automatic_learning_binding")
    selected = source["plan"]
    if journal["mode"] == "learn":
        _require(journal["revision_sha256"] is None and selected == requested, "automatic_learning_plan")
    else:
        binding = selected.get("function_memory") or {}
        _require(isinstance(journal["revision_sha256"], str)
            and re.fullmatch(r"[0-9a-f]{64}", journal["revision_sha256"]) is not None
            and binding == {"schema_version": "function_memory_binding.v2", "memory_id": journal["memory_id"],
                "revision_sha256": journal["revision_sha256"], "mode": journal["mode"], "prepared_context": {}}
            and selected["inputs"] == invocation["inputs"]
            and _contract(selected) == _contract(invocation), "automatic_learning_plan")
    if "outcome" not in journal:
        return
    outcome = journal["outcome"]
    _require(isinstance(outcome, dict) and state["status"] == "completed", "automatic_learning_outcome")
    status = outcome.get("status")
    if status == "saved_for_trial":
        saved_fields = {"status", "revision_sha256", "learned_clicks"} | ({"memory_id", "coverage"} if v2_source else set())
        _require(journal["mode"] == "learn" and set(outcome) == saved_fields
            and isinstance(outcome["revision_sha256"], str)
            and re.fullmatch(r"[0-9a-f]{64}", outcome["revision_sha256"]) is not None
            and type(outcome["learned_clicks"]) is int and 0 < outcome["learned_clicks"] <= len(selected["steps"]),
            "automatic_learning_outcome")
        if v2_source:
            from app.function_memory.automatic_plan import _template
            from app.function_memory.cards import _references
            covered = _automatic_v2_coverage(outcome.get("coverage"), requested)
            _require(len(covered) == outcome["learned_clicks"], "automatic_learning_outcome")
            template = _template(invocation)
            if covered != [step["step_id"] for step in template["steps"]]:
                template["steps"] = [step for step in template["steps"] if step["step_id"] in covered]
                template["title"] = " → ".join(step["action"]["goal"] for step in template["steps"])[:200]
                last = template["steps"][-1]
                template["completion"] = {"step_id": last["step_id"], "verification": last["verification"]}
                names = set(_references(template))
                invocation = {**template, "inputs": {key: value for key, value in invocation["inputs"].items() if key in names}}
            _require(type(outcome["memory_id"]) is str
                and outcome["memory_id"] in plan_memory_ids(journal["executable"], invocation, application),
                "automatic_learning_outcome")
    elif status in {"trial_passed_enabled", "reused", "turned_off"}:
        _require(set(outcome) == {"status"} and (status == "turned_off"
            or status == "trial_passed_enabled" and journal["mode"] == "trial"
            or status == "reused" and journal["mode"] == "reuse"), "automatic_learning_outcome")
    elif status == "no_fixed_controls":
        _require(journal["mode"] == "learn" and set(outcome) == ({"status", "coverage"} if v2_source else {"status"}),
            "automatic_learning_outcome")
        if v2_source:
            _require(_automatic_v2_coverage(outcome["coverage"], requested) == [], "automatic_learning_outcome")
    else:
        _require(status == "learning_incomplete" and set(outcome) == {"status", "reason"}
            and isinstance(outcome["reason"], str) and len(outcome["reason"]) <= 240, "automatic_learning_outcome")


def _automatic_v2_coverage(coverage, requested):
    """Check a descriptive subset without treating it as input authorization."""
    fields = {"source_plan_schema_version", "source_step_ids", "learned_step_ids", "full_source_plan", "omitted_steps"}
    source_ids = [step["step_id"] for step in requested["steps"]]
    _require(type(coverage) is dict and set(coverage) == fields
        and coverage["source_plan_schema_version"] == "task_plan.v2" and coverage["source_step_ids"] == source_ids
        and type(coverage["learned_step_ids"]) is list and type(coverage["omitted_steps"]) is list
        and type(coverage["full_source_plan"]) is bool, "automatic_learning_outcome")
    covered = coverage["learned_step_ids"]
    _require(all(type(step_id) is str and step_id in source_ids for step_id in covered)
        and covered == [step_id for step_id in source_ids if step_id in covered]
        and coverage["full_source_plan"] is (covered == source_ids), "automatic_learning_outcome")
    if covered:
        start = source_ids.index(covered[0])
        _require(source_ids[start:start + len(covered)] == covered, "automatic_learning_outcome")
        _require(all(step["action"]["kind"] == "click" and "target" not in step["action"]
            for step in requested["steps"] if step["step_id"] in covered), "automatic_learning_outcome")
    omissions = coverage["omitted_steps"]
    _require(all(type(row) is dict and set(row) == {"step_id", "reason"}
        and type(row["step_id"]) is str and type(row["reason"]) is str and 0 < len(row["reason"]) <= 240
        for row in omissions), "automatic_learning_outcome")
    omitted_ids = [row["step_id"] for row in omissions]
    _require(len(omitted_ids) == len(set(omitted_ids)) and set(omitted_ids) == set(source_ids) - set(covered),
        "automatic_learning_outcome")
    return covered


def settle_api_grounding(path, values, results, validate_worker, bind_dispatch):
    """Bind the runtime's internal API ID to its one original plan-owned dispatch."""
    grounding = values[path]
    request_id, receipt = grounding.get("request_id"), grounding.get("execution_result")
    _require(grounding.get("contract_version") == "grounding_handoff.v1"
        and Path(path).stem == request_id and grounding.get("phase") == "completed"
        and type(grounding.get("input_attempted")) is bool
        and grounding.get("input_dispatched") is (None if grounding["input_attempted"] else False)
        and isinstance(receipt, dict) and receipt.get("contract_version") == "local_direct_step_v1"
        and receipt.get("operation") == "execute_recognition_plan"
        and receipt.get("local_input_scope_closed") is True
        and receipt.get("phase") in {"returned", "returned_observation_unavailable", "not_dispatched"}, "api_grounding_unsettled")
    def origin_bound(worker):
        if (worker.get("api_request") or {}).get("request_id") == request_id:
            return True
        calls = worker.get("recognition_calls")
        if not isinstance(calls, list):
            return False
        matching = [call for call in calls if isinstance(call, dict) and call.get("request_id") == request_id]
        capture_id = (grounding.get("capture") or {}).get("capture_id")
        return (len(matching) == 1 and isinstance(capture_id, str) and bool(capture_id)
            and matching[0].get("capture_id") == capture_id and matching[0].get("source") == "external_api")
    candidates = [(Path(p).stem, value) for p, value in values.items()
        if p.startswith("agent-commands/") and origin_bound(value)]
    _require(len(candidates) == 1, "api_grounding_origin_unproven")
    original_id, worker = candidates[0]
    owners = [trial for p, trial in values.items() if p.startswith("task-plans/trial-")
        and any(row.get("execution_request_id") == original_id for row in trial.get("history", []))]
    _require(len(owners) == 1 and grounding.get("owner_id") == owners[0].get("owner_id")
        and original_id in results and type(results[original_id].get("action_executed")) is bool,
        "api_grounding_origin_unproven")
    validate_worker(worker, original_id)
    command = values.get("commands/" + original_id + ".json")
    _require(isinstance(command, dict), "api_grounding_receipt_unproven")
    # A sequence's earlier focus is not its final typing receipt. The shared
    # binder requires every ordered batch receipt and the matching attempt index.
    index, action = bind_dispatch(worker, command, receipt)
    _require(type(action) is bool and (grounding["input_attempted"] or action is False), "api_grounding_action_unproven")
    if receipt["phase"] == "not_dispatched":
        from app.core.recognition_dispatch import local_receipt_zero_input_verified
        _require(action is False and grounding["input_attempted"] is False
            and local_receipt_zero_input_verified(receipt, "execute_recognition_plan"), "api_grounding_zero_input_unproven")
    return original_id, index


def verify_unsubmitted_cancel(values, execution_id, command, response):
    """A returned cancellation alone cannot distinguish an unsubmitted ticket."""
    result = response["result"]
    run_id = result.get("run_id")
    _require(isinstance(run_id, str) and re.fullmatch(r"trial-[0-9a-f]{64}", run_id), "cancel_binding")
    state = values.get("task-plans/" + run_id + ".json", {})
    runner = values.get("task-plan-runners/" + run_id + ".json", {})
    proof = runner.get("cancelled_submission") or {}
    cancel_id = runner.get("cancel_request_id")
    _require(isinstance(cancel_id, str) and state.get("cancel_requests", {}).get(cancel_id) is True
        and state.get("status") == runner.get("runner_state") == "cancelled" and state.get("history")
        and state["history"][-1].get("execution_request_id") == execution_id
        and state["history"][-1].get("verdict") == "cancelled"
        and proof.get("execution_request_id") == execution_id and proof.get("command_sha256") == _digest(command)
        and proof.get("dispatch_state") in {"deferred", "rejected"}
        and "agent-commands/" + execution_id + ".json" not in values
        and "sequence-progress/" + execution_id + ".json" not in values
        and result.get("action_executed") is False and result.get("success") is False
        and response == {"command": command, "status": "returned", "result": {"status": "cancelled",
            "success": False, "action_executed": False, "reason": "cancelled_before_submission",
            "run_id": run_id}}, "unsubmitted_cancel_unproven")


def _stopped_zero_dispatch(backend, state, runner, values, raw, input_result):
    """Close only the input fact of an abandoned first-step intervention.

    Never synthesize a plan verdict or transfer the dead owner's capability.
    """
    from app.execution.session_resources import decode_session_resources
    from app.execution.task_plan_review import pending_packet, validate_packet
    from app.runtime_task_ledger import _resources

    root, run_id = backend.session, state["run_id"]
    report = values.get("report.json") or {}
    snapshot = report.get("task_plan_run") or {}
    close_id = (values.get("closing.json") or {}).get("request_id")
    _require(isinstance(close_id, str) and values.get("commands/" + close_id + ".json") == {"kind": "close"}
        and values.get("responses/" + close_id + ".json", {}).get("result") == {"closing": True}
        and report.get("phase") == report.get("host_phase") == "stopped" and report.get("finished_at")
        and report.get("sampler_stopped") is True and report.get("cleanup_errors") == []
        and "session-resources.json" in raw, "unsettled")
    resources = decode_session_resources(root, raw["session-resources.json"])
    _require(report.get("runner_pid") == resources["runner_identity"]["pid"], "runner_binding")
    _resources(root, resources, allow_current_process=False)

    pending = state["pending"]
    _require(isinstance(pending, dict) and state.get("recovery_policy") == "intervention_v1"
        and not any(state.get(key) for key in ("cancel_requests", "history", "step_attempts",
            "intervention_recovery", "intervention_resumes", "manual_observations"))
        and all(snapshot.get(key) == state[key] for key in
            ("run_id", "owner_id", "plan_sha256", "status", "pending", "history"))
        and runner.get("runner_state") == "waiting" and runner.get("cancel_request_id") is None
        and not runner.get("resume_requests") and not runner.get("verification_waits")
        and runner.get("seen_steps") == [pending["step_id"]], "unsettled")
    eid, step = pending["execution_request_id"], pending["step_id"]
    prepare = "wr-prepare-" + _digest([run_id, step, 1])[:32]
    verify = "wr-verify-" + _digest([run_id, eid])[:32]
    identity = {key: pending[key] for key in ("step_id", "execution_request_id", "command_sha256")}
    waiting = runner.get("verification_wait") or {}
    packet = pending_packet(state)
    result = state["verification_results"].get(verify, {})
    _require(isinstance(packet, dict) and result.get("review_packet") == packet
        and result.get("reason") == packet.get("reason") == "blocked_before_dispatch"
        and result.get("verdict") == "uncertain" and result.get("judged_by") == "runtime"
        and result.get("action_executed") is False and result.get("original_input_status") == "failed"
        and result.get("execution_request_id") == eid and result.get("step_id") == step
        and set(state["verification_results"]) == set(state["verification_requests"]) == {verify}
        and runner.get("ticket") == {**identity, "prepare_request_id": prepare, "verify_request_id": verify,
            "suggested_command": pending["suggested_command"], "dispatch_state": "submitted"}
        and state["prepare_requests"] == {prepare: {"request_sha256": _digest(pending["vision_capabilities"]),
            "result": {"run_id": run_id, "status": "pending", **pending, "input_executed": False}}}
        and runner.get("wait") == {"wait_id": packet["wait_id"], "reason": "verification_required",
            "run_id": run_id, "step_id": step, "command_id": eid}
        and all(waiting.get(key) == value for key, value in identity.items())
        and values.get("commands/" + eid + ".json") == pending["suggested_command"], "blocked_ticket_unproven")
    validate_packet(packet, state, root)
    original = input_result(eid)
    _require(original.get("action_executed") is False
        and original.get("terminal_status") in {"failed", "not_dispatched", "interrupted"}, "input_unknown")
    # Re-read the original response and worker, check all evidence hashes and
    # require the same no-dispatch proof used by the live intervention gate.
    backend._evidence(state, pending, result, request_id=verify, decision_service=None)


def settle_task_plan_inputs(root, values, raw, input_result):
    """Return control settlements only after every original input is proven terminal.

    Called by inspect_session_input_terminal inside its unchanged-catalog check. The
    backend's read-only loader authenticates source and history structure; original
    receipts, byte references and queue inputs independently prove input settlement.
    """
    from app.execution.task_plan_admission import validate_task_plan_request
    from app.execution.task_plan_backend import TaskPlanBackend
    from app.core.input_sequence_partial import original_input_status
    from app.learning_memory.receipt_adapter import resolve_execution_receipt
    from app.learning_memory.workflow_trial import _actual_action_executed, _receipt_state

    controls = {Path(path).stem: value for path, value in values.items()
                if path.startswith("commands/") and value.get("kind") == "task_plan"}
    results, rejected = {}, set()
    _require(all(path.count("/") == 1 for path in values if path.startswith("task-plan-controls/")),
        "control_receipt_layout")
    receipts = {Path(path).stem: value for path, value in values.items()
        if path.startswith("task-plan-controls/")}
    receipt_owners = set()
    for request_id, receipt in receipts.items():
        path = "task-plan-controls/" + request_id + ".json"
        command = controls.get(request_id)
        response = values.get("responses/" + request_id + ".json")
        expected = {"schema": "task_plan_control_receipt.v1", "session_directory": str(root),
            "owner_id": receipt.get("owner_id"), "request_id": request_id,
            "command_sha256": _digest(command)}
        _require(path in values and isinstance(command, dict) and isinstance(response, dict)
            and response.get("command") == command and isinstance(receipt.get("owner_id"), str)
            and bool(receipt["owner_id"].strip()) and len(receipt["owner_id"]) <= 160
            and all(receipt.get(key) == value for key, value in expected.items())
            and type(receipt.get("input_dispatch_started")) is bool, "control_receipt_binding")
        receipt_owners.add(receipt["owner_id"])
        if receipt.get("phase") == "returned":
            _require(receipt == {**expected, "phase": "returned",
                "input_dispatch_started": receipt["input_dispatch_started"]}
                and response.get("status") == "returned", "control_receipt_unsettled")
            continue
        _require(receipt == {**expected, "phase": "rejected_before_dispatch", "input_dispatch_started": False,
                "error_type": response.get("error_type"), "error_sha256": _digest(response.get("error"))}
            and response.get("status") == "failed" and isinstance(response.get("error_type"), str)
            and isinstance(response.get("error"), str) and response.get("automatic_retry_allowed") is False
            and response.get("result") == {"contract_version": "task_plan_control_rejection.v1",
                "request_id": request_id, "status": "rejected_before_dispatch", "input_attempted": False,
                "action_executed": False, "record": {"path": path, "sha256": hashlib.sha256(raw[path]).hexdigest()}}
            and (response.get("result") or {}).get("input_attempted") is False
            and (response.get("result") or {}).get("action_executed") is False
            and "agent-commands/" + request_id + ".json" not in values
            and response.get("observation") is None, "control_rejection_unproven")
        results[request_id] = {"kind": "task_plan", "terminal_status": "not_dispatched", "action_executed": False}
        rejected.add(request_id)
    _require(len(receipt_owners) <= 1, "control_owner_mismatch")
    artifacts = {path: value for path, value in values.items()
                 if path.startswith(("task-plans/", "task-plan-runners/"))}
    if not controls and not artifacts and not receipts:
        return {}
    if not artifacts:
        _require(set(controls) == rejected, "runner_missing")
        return results
    backend = TaskPlanBackend(root)
    states, runners, sources, automatic = {}, {}, set(), {}
    for path, value in artifacts.items():
        if path.startswith("task-plans/automatic-learning/"):
            _require(re.fullmatch(r"task-plans/automatic-learning/(trial-[0-9a-f]{64})\.json", path) is not None,
                "automatic_learning_layout")
            automatic[Path(path).stem] = value
            continue
        _require(path.count("/") == 1, "layout_invalid")
        if path.startswith("task-plans/trial-"):
            run_id = Path(path).stem
            # status() adds the public function outcome projection. The stored
            # trial is authenticated by the same loader before byte comparison.
            state = backend._load(run_id)
            _require(state == value and (state.get("status") in _TERMINAL and state.get("pending") is None
                or state.get("status") == "pending" and state.get("pending") is not None), "unsettled")
            source = backend._source(state)
            sources.add("task-plans/" + state["plan_id"] + ".json")
            states[run_id] = state
        elif path.startswith("task-plan-runners/trial-"):
            _require(value.get("schema") == "workflow_runner.v1" and value.get("source_kind") == "caller_plan"
                and value.get("run_id") == Path(path).stem, "runner_binding")
            runners[Path(path).stem] = value
        elif path == "task-plans/successor-admissions.json":
            _require(value == backend._lineage() and isinstance(value.get("requests"), dict)
                and all(isinstance(row, dict) and row.get("status") == "committed"
                    for row in value["requests"].values()), "lineage_unsettled")
        elif path == "task-plan-runners/active.json":
            _require(value.get("schema") == "workflow_runner.v1" and value.get("source_kind") == "caller_plan", "runner_binding")
        else:
            _require(path.startswith("task-plans/task-plan-"), "artifact_unknown")
    _require(states and set(states) == set(runners), "runner_missing")
    _require(set(automatic) <= set(states), "automatic_learning_orphan")
    _require(not receipt_owners or all(state["owner_id"] in receipt_owners for state in states.values()),
        "control_owner_mismatch")
    for request_id in rejected:
        request = controls[request_id].get("request")
        if (isinstance(request, dict) and request.get("action") == "observe"
                and all(isinstance(request.get(key), str) for key in
                    ("run_id", "execution_request_id", "observation_request_id"))):
            state = states.get(request.get("run_id"), {})
            observations = state.get("manual_observations", {})
            _require(isinstance(observations, dict), "control_observation_unsettled")
            entries = observations.get(request.get("execution_request_id"), {})
            _require(isinstance(entries, dict) and isinstance(entries.get("requests", {}), dict),
                "control_observation_unsettled")
            _require(request.get("observation_request_id") not in entries.get("requests", {}),
                "control_observation_unsettled")
        _require(all(request_id not in state.get(key, {}) for state in states.values()
            for key in ("verification_results", "verification_requests", "cancel_requests", "prepare_requests",
                "intervention_resumes")) and all(request_id not in runner.get(key, {}) for runner in runners.values()
                for key in ("control_requests", "resume_requests", "intervention_resume_requests"))
            and all(request_id not in {state.get("start_request_id"), state.get("start_transport_request_id")}
                for state in states.values()), "control_rejection_conflict")
    _require({p for p in artifacts if p.startswith("task-plans/task-plan-")} == sources, "source_orphan")
    active = artifacts.get("task-plan-runners/active.json")
    _require(active is not None and active.get("run_id") in states, "active_binding")
    actions = {}
    for run_id, state in states.items():
        source, runner = backend._source(state), runners[run_id]
        start_id = state.get("start_transport_request_id") or state["start_request_id"]
        start = controls.get(start_id)
        _require(isinstance(start, dict) and start.get("request", {}).get("action") == "start", "start_binding")
        request = validate_task_plan_request(start["request"])
        if run_id in automatic:
            _automatic_start(automatic[run_id], state, source, request["plan"])
        else:
            _require(start["request"].get("plan") == source["plan"], "start_binding")
        _require(run_id == "trial-" + _digest([str(root), state["start_request_id"]])
            and runner.get("start_request_id") == state["start_request_id"]
            and runner.get("current_step_id") == state["current_step_id"]
            and type(runner.get("steps_completed")) is int
            and runner["steps_completed"] == len(state["history"]), "runner_unsettled")
        if state["status"] == "pending":
            _require(active["run_id"] == run_id, "unsettled")
            _stopped_zero_dispatch(backend, state, runner, values, raw, input_result)
        else:
            _require(runner.get("runner_state") == state["status"]
                and runner.get("ticket") is None and runner.get("wait") is None
                and runner.get("verification_wait") is None
                and runner.get("seen_steps") == [row["step_id"] for row in state["history"]], "runner_unsettled")
        start_binding = [source["plan"], state["target_identity"]]
        if state.get("successor") is not None:
            _require(request.get("successor") == state["successor"], "start_binding")
            start_binding.append(state["successor"])
        if state.get("recovery_policy", "legacy") != "legacy":
            start_binding.append({"recovery_policy": state["recovery_policy"]})
        _require(request.get("function_invocation_sha256") == state.get("function_invocation_sha256"), "start_binding")
        if "function_invocation_sha256" in state:
            start_binding.append({"function_invocation_sha256": state["function_invocation_sha256"]})
        _require(state.get("start_request_sha256") == _digest(start_binding), "start_binding")
        _require(state["status"] != "cancelled" or state["cancel_requests"]
            or isinstance(values.get("closing.json"), dict), "cancel_origin_unproven")
        expected_start = {"action": "run", "run_id": run_id, "mode": runner.get("mode")}
        expected_capabilities = None
        if request.get("vision_capabilities") is not None:
            from app.vision.recognition_source import ClientVisionCapabilities
            expected_start["vision_capabilities"] = request["vision_capabilities"]
            # The runner hashes the exact caller fields, then persists the
            # validated model including defaults. These are distinct bindings.
            expected_capabilities = ClientVisionCapabilities.model_validate(
                request["vision_capabilities"]).model_dump(exclude_none=True)
        _require(runner.get("mode") == "until_wait"
            and runner.get("vision_capabilities") == expected_capabilities
            and runner.get("control_requests", {}).get(state["start_request_id"]) == {
                "schema": "workflow_runner_control.v1",
                "command_sha256": _digest({"kind": "task_plan", "request": expected_start})}, "start_origin_unproven")
        actions[run_id] = False
        for row in state["history"]:
            execution_id = row["execution_request_id"]
            original = input_result(execution_id)
            _require(isinstance(original, dict) and original.get("terminal_status") in
                {"returned", "completed", "failed", "cancelled", "interrupted", "not_dispatched"}, "input_unsettled")
            command = values.get("commands/" + execution_id + ".json")
            response = values.get("responses/" + execution_id + ".json")
            _require(isinstance(command, dict) and _digest(command) == row["command_sha256"]
                and isinstance(response, dict) and response.get("command") == command, "input_binding")
            succeeded, terminal, _ = _receipt_state(response, root / "responses" / (execution_id + ".json"), execution_id, command)
            effective, resolved = resolve_execution_receipt(response, root / "responses" / (execution_id + ".json"), execution_id)
            actual = False if command["kind"] == "read_text" else _actual_action_executed(effective.get("result"), terminal)
            status = original_input_status(effective, command, succeeded=succeeded,
                action_executed=actual, target_identity=state["target_identity"])
            _require(terminal == resolved and type(actual) is bool and status in {"completed", "failed", "cancelled"}
                and row.get("action_executed") is actual and row.get("original_input_status") == status
                and (command["kind"] == "read_text" or original.get("action_executed") is actual), "input_unknown")
            if terminal is not None and actual:
                worker = values["agent-commands/" + execution_id + ".json"]
                _require(any(attempt.get("action_executed") is True for attempt in worker["dispatch_attempts"]),
                    "dispatch_evidence_missing")
            actions[run_id] = actions[run_id] or actual
            refs = row.get("evidence_refs")
            _require(isinstance(refs, list) and refs, "evidence_missing")
            seen = set()
            for ref in refs:
                path = evidence_path(root, ref)
                _require(path not in seen and path in raw and hashlib.sha256(raw[path]).hexdigest() == ref["sha256"], "evidence_changed")
                seen.add(path)
            required = {"commands/" + execution_id + ".json", "responses/" + execution_id + ".json"}
            if terminal is not None:
                required.add("agent-commands/" + execution_id + ".json")
            _require(required <= seen, "evidence_missing")
        cancel_id = runner.get("cancel_request_id")
        _require(cancel_id is None or state["cancel_requests"].get(cancel_id) is True
            and controls.get(cancel_id) == {"kind": "task_plan", "request": {"action": "cancel", "run_id": run_id}}, "cancel_binding")

    for request_id, command in controls.items():
        if request_id in rejected:
            continue
        _require(set(command) == {"kind", "request"}, "control_invalid")
        request = validate_task_plan_request(command["request"])
        response = values.get("responses/" + request_id + ".json")
        _require(isinstance(response, dict) and response.get("command") == command, "response_missing")
        action = request["action"]
        if action == "start":
            matches = [s for s in states.values() if (s.get("start_transport_request_id") or s["start_request_id"]) == request_id]
            _require(len(matches) == 1, "start_binding")
            run_id = matches[0]["run_id"]
        else:
            run_id = request["run_id"]
        _require(run_id in states, "control_binding")
        state, runner = states[run_id], runners[run_id]
        snapshot = response.get("result")
        _require(response.get("status") == "returned" and isinstance(snapshot, dict)
            and all(snapshot.get(k) == state[k] for k in
                ("run_id", "plan_id", "plan_sha256", "owner_id", "session_directory", "target_identity"))
            and snapshot.get("source_kind") == "caller_plan"
            and isinstance(snapshot.get("history"), list)
            and snapshot["history"] == state["history"][:len(snapshot["history"])], "response_binding")
        if action == "observe":
            from .task_plan_observation_terminal import settle_task_plan_observe
            results[request_id] = settle_task_plan_observe(root, values, raw, state, runner,
                request_id, request, snapshot)
            continue
        if action == "continue":
            _require(runner.get("resume_requests", {}).get(request_id) == request["wait_id"]
                and runner.get("control_requests", {}).get(request_id) == {
                    "schema": "workflow_runner_control.v1", "command_sha256": _digest(command)}, "continue_binding")
        elif action == "review":
            _require(_review_bound(values, state, request, request_id), "review_binding")
        elif action == "cancel":
            recorded = runner.get("cancel_request_id") == request_id and state["cancel_requests"].get(request_id) is True
            terminal_noop = (runner.get("cancel_request_id") is None and request_id not in state["cancel_requests"]
                and snapshot.get("status") == state["status"] and snapshot.get("runner_state") == state["status"]
                and snapshot["history"] == state["history"] and snapshot.get("pending") is None
                and snapshot.get("active_command_id") is None and snapshot.get("wait") is None)
            _require(recorded or terminal_noop, "cancel_binding")
            if terminal_noop:
                results[request_id] = {"kind": "task_plan", "terminal_status": state["status"],
                    "action_executed": False, "run_id": run_id}
                continue
        else:
            _require(action in {"start", "status"}, "control_unsupported")
        results[request_id] = {"kind": "task_plan",
            "terminal_status": "not_dispatched" if state["status"] == "pending" else state["status"],
            "action_executed": actions[run_id], "run_id": run_id}
    return results
