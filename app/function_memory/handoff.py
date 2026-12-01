"""Agent decisions between fixed functions; never submit or settle input."""
from copy import deepcopy
from hashlib import sha256
import re
from uuid import uuid4

from app.core.json_snapshot import read_json_snapshot, write_json_snapshot
from app.execution.task_plan_backend import TaskPlanBackend
from app.execution.task_plan_review import caller_controls, pending_packet, validate_packet
from app.learning_memory.workflow_runner import _run_id
from .catalog import _canonical, _copy, _exclusive, _identifier, _references, _text


_TYPES = {"string": str, "integer": int, "boolean": bool}
_SCHEMA = "function_memory_handoff.v1"
_HASH = re.compile(r"[0-9a-f]{64}\Z")
_ACTIONS = {
    "handoff_create": ({"action", "task_id", "source_run_id", "allowed_next"}, set()),
    "handoff_get": ({"action"}, {"handoff_id", "source_run_id"}),
    "handoff_decide": ({"action", "handoff_id", "decision_id", "basis_sha256", "decision", "reason"},
                       {"choice_id", "agent_values"}),
}


def _digest(value):
    return sha256(_canonical(value)).hexdigest()


def _run(request):
    if "handoff_id" in request:
        value = request["handoff_id"]
        if type(value) is not str or not value.startswith("handoff-"):
            raise ValueError("function_memory_handoff_id_invalid")
        return _run_id(value[len("handoff-"):])
    return _run_id(request["source_run_id"])


def _source(service, run_id):
    session = service._session_directory()
    backend = TaskPlanBackend(session, function_memory_library_root=service.library_root)
    state = backend.status(run_id)
    source = backend._source(state)
    if "function_memory" not in source["plan"] or "invocation_contract" not in source:
        raise ValueError("function_memory_handoff_function_source_required")
    path = session / "task-plan-runners" / (run_id + ".json")
    runner = read_json_snapshot(path)
    if (type(runner) is not dict or runner.get("schema") != "workflow_runner.v1"
            or runner.get("source_kind") != "caller_plan" or runner.get("run_id") != run_id
            or runner.get("start_request_id") != state["start_request_id"]):
        raise ValueError("function_memory_handoff_runner_invalid")
    # The runner's original ticket can remain after Main has reviewed the trial.
    # Reading this ledger must not consume that ticket or the original wait.
    wait = runner.get("wait")
    ticket = runner.get("ticket")
    snapshot = {**state, "runner_state": runner.get("runner_state"), "wait": deepcopy(wait),
        "wait_reason": wait.get("reason") if isinstance(wait, dict) else None,
        "active_command_id": ticket.get("execution_request_id") if isinstance(ticket, dict) else None}
    packet = pending_packet(snapshot)
    if packet is not None and snapshot["wait_reason"] == "verification_required":
        validate_packet(packet, snapshot, session)
        if packet["wait_id"] != wait.get("wait_id"):
            raise ValueError("task_plan_review_packet_wait_mismatch")
        snapshot.update(review_packet=packet, review_required=True)
    snapshot.update(backend.function_snapshot(snapshot))
    controls = caller_controls(snapshot)
    if backend.status(run_id) != state or read_json_snapshot(path) != runner or service._session_directory() != session:
        raise ValueError("function_memory_handoff_source_changed")
    return source, snapshot, runner, controls


def _enabled(service, choice):
    entry = service.catalog.get(choice["memory_id"], choice["revision_sha256"])
    if entry["status"] != "enabled" or entry["enabled_revision_sha256"] != choice["revision_sha256"]:
        raise ValueError("function_memory_activation_required")
    return entry


def _choices(service, value, source):
    if type(value) is not list or not value:
        raise ValueError("function_memory_handoff_choices_required")
    seen, choices = set(), []
    source_values = {"source_inputs": source["plan"]["inputs"],
        "source_prepared_context": source["plan"]["function_memory"].get("prepared_context", {})}
    for choice in value:
        if type(choice) is not dict or set(choice) != {"choice_id", "memory_id", "revision_sha256", "mapping"}:
            raise ValueError("function_memory_handoff_choice_invalid")
        _identifier(choice["choice_id"], "handoff_choice_id")
        if choice["choice_id"] in seen:
            raise ValueError("function_memory_handoff_choice_duplicate")
        seen.add(choice["choice_id"])
        definition = _enabled(service, choice)["definition"]
        specs = {"inputs": definition["parameters"],
            "prepared_context": definition.get("function_contract", {}).get("preparation", {})}
        mapping = choice["mapping"]
        if type(mapping) is not dict or set(mapping) != set(specs):
            raise ValueError("function_memory_handoff_mapping_invalid")
        for group, fields in specs.items():
            rows = mapping[group]
            if type(rows) is not dict or set(rows) - set(fields):
                raise ValueError("function_memory_handoff_mapping_destination_invalid")
            required = {name for name, spec in fields.items() if spec["required"]}
            if group == "inputs":
                required.update(name for name in _references(definition["plan"])
                    if "default" not in fields[name])
            if required - set(rows):
                raise ValueError("function_memory_handoff_mapping_required")
            origin = "source_inputs" if group == "inputs" else "source_prepared_context"
            for name, row in rows.items():
                if (type(row) is not dict or set(row) != {"from", "key"}
                        or type(row["from"]) is not str or row["from"] not in {origin, "agent_values"}):
                    raise ValueError("function_memory_handoff_mapping_origin_invalid")
                _identifier(row["key"], "handoff_mapping_key")
                if row["from"] != "agent_values":
                    values = source_values[row["from"]]
                    if row["key"] not in values:
                        raise ValueError("function_memory_handoff_mapping_source_missing")
                    if type(values[row["key"]]) is not _TYPES[fields[name]["type"]]:
                        raise ValueError("function_memory_handoff_mapping_type_invalid")
        choices.append(deepcopy(choice))
    return choices


def _current(service, record):
    source, state, runner, controls = _source(service, record["source_run_id"])
    if source != record["source"]:
        raise ValueError("function_memory_handoff_source_binding_changed")
    basis = _digest({"source": source, "status": state, "runner": runner})
    completed = (state["status"] == "completed" and state.get("pending") is None
        and state.get("function_outcome", {}).get("fixed_ui_sequence_completed") is True
        and runner.get("runner_state") == "completed" and runner.get("ticket") is None
        and runner.get("wait") is None and runner.get("verification_wait") is None
        and runner.get("mode") == "until_wait"
        and runner.get("steps_completed") == len(state["history"])
        and runner.get("seen_steps") == [row["step_id"] for row in state["history"]])
    blocked = None
    if completed:
        try:
            if service._validated_run_plan(record["source_run_id"]) != source["plan"]:
                raise ValueError("function_memory_handoff_source_binding_changed")
        except (OSError, ValueError) as error:
            completed = False
            blocked = str(error)
    choices = []
    for choice in record["allowed_next"]:
        item = deepcopy(choice)
        try:
            entry = _enabled(service, choice)
            item.update(status="available", title=entry["definition"]["title"])
        except (OSError, ValueError) as error:
            item.update(status="unavailable", reason=str(error))
        choices.append(item)
    allowed = [] if record.get("closed_by") else ["wait", "stop"]
    if allowed and completed and any(row["status"] == "available" for row in choices):
        allowed.insert(0, "next")
    plan = source["plan"]
    result = {"schema_version": _SCHEMA, "handoff_id": record["handoff_id"], "task_id": record["task_id"],
        "source_run_id": record["source_run_id"], "source": {"plan_id": source["plan_id"],
            "plan_sha256": source["plan_sha256"], "inputs": deepcopy(plan["inputs"]),
            "prepared_context": deepcopy(plan["function_memory"].get("prepared_context", {})),
            "function_memory": deepcopy(plan["function_memory"]), "target_identity": deepcopy(source["target_identity"])},
        "source_status": state["status"], "source_outcome": deepcopy(state["function_outcome"]),
        "runner_state": runner.get("runner_state"), "wait": deepcopy(runner.get("wait")),
        "basis_sha256": basis, "allowed_decisions": allowed, "caller_controls": controls,
        "choices": choices, "decision_history": [deepcopy(row["decision_result"]) for row in record["decisions"]],
        "closed_by": record.get("closed_by"), "input_executed": False}
    if blocked is not None:
        result["next_blocked_reason"] = blocked
    return result


def _resolve(service, choice, source, agent_values):
    definition = _enabled(service, choice)["definition"]
    values = {"source_inputs": source["plan"]["inputs"],
        "source_prepared_context": source["plan"]["function_memory"].get("prepared_context", {}),
        "agent_values": agent_values}
    used, groups = set(), {}
    for group, rows in choice["mapping"].items():
        groups[group] = {}
        for name, row in rows.items():
            if row["key"] not in values[row["from"]]:
                raise ValueError("function_memory_handoff_agent_value_missing")
            groups[group][name] = deepcopy(values[row["from"]][row["key"]])
            if row["from"] == "agent_values":
                used.add(row["key"])
    if set(agent_values) - used:
        raise ValueError("function_memory_handoff_agent_values_unknown")
    request = {"action": "compile", "memory_id": choice["memory_id"],
        "revision_sha256": choice["revision_sha256"], "mode": "reuse", "inputs": groups["inputs"]}
    if definition["schema_version"] == "function_memory.v2":
        request["prepared_context"] = groups["prepared_context"]
    return service.handle(request)


def handle_handoff(service, request):
    """Manage one source-run handoff; returned commands need ordinary admission."""
    request = _copy(request)
    if (type(request) is not dict or type(request.get("action")) is not str
            or request["action"] not in _ACTIONS):
        raise ValueError("function_memory_handoff_action_invalid")
    required, optional = _ACTIONS[request["action"]]
    if not required <= set(request) or set(request) - required - optional:
        raise ValueError("function_memory_handoff_request_fields_invalid")
    action = request["action"]
    if action == "handoff_get" and (("handoff_id" in request) == ("source_run_id" in request)):
        raise ValueError("function_memory_handoff_get_binding_invalid")
    run_id = _run(request)
    session = service._session_directory()
    root = session / "function-handoffs"
    if not root.resolve().is_relative_to(session):
        raise ValueError("function_memory_handoff_outside_session")
    path = root / (run_id + ".json")
    if not path.resolve().is_relative_to(root.resolve()):
        raise ValueError("function_memory_handoff_outside_session")
    if action != "handoff_create" and not path.is_file():
        raise ValueError("function_memory_handoff_not_found")
    if action == "handoff_create":
        _identifier(request["task_id"], "handoff_task_id")
    if action == "handoff_decide":
        _identifier(request["decision_id"], "handoff_decision_id")
        _identifier(request["basis_sha256"], "handoff_basis", _HASH)
        _text(request["reason"], "handoff_reason")
        if type(request["decision"]) is not str or request["decision"] not in {"next", "wait", "stop"}:
            raise ValueError("function_memory_handoff_decision_invalid")
        if request["decision"] == "next":
            if "choice_id" not in request:
                raise ValueError("function_memory_handoff_choice_required")
            _identifier(request["choice_id"], "handoff_choice_id")
            if type(request.get("agent_values", {})) is not dict:
                raise ValueError("function_memory_handoff_agent_values_invalid")
        elif "choice_id" in request or "agent_values" in request:
            raise ValueError("function_memory_handoff_decision_fields_invalid")
    with _exclusive(root):
        record = read_json_snapshot(path) if path.is_file() else None
        if action == "handoff_create":
            if record is not None:
                if record["create_request"] != request:
                    raise ValueError("function_memory_handoff_create_conflict")
            else:
                source, _, _, _ = _source(service, run_id)
                choices = _choices(service, request["allowed_next"], source)
                record = {"schema_version": _SCHEMA, "handoff_id": "handoff-" + run_id,
                    "task_id": request["task_id"], "source_run_id": run_id,
                    "source": source, "allowed_next": choices, "create_request": request,
                    "decisions": [], "closed_by": None}
                result = _current(service, record)
                write_json_snapshot(path, record)
                return result
        if action in {"handoff_create", "handoff_get"}:
            return _current(service, record)
        for previous in record["decisions"]:
            if previous["request"]["decision_id"] == request["decision_id"]:
                if previous["request"] != request:
                    raise ValueError("function_memory_handoff_decision_conflict")
                return deepcopy(previous["response"])
        if record["closed_by"] is not None:
            raise ValueError("function_memory_handoff_closed")
        current = _current(service, record)
        if current["basis_sha256"] != request["basis_sha256"]:
            raise ValueError("function_memory_handoff_basis_changed")
        if request["decision"] not in current["allowed_decisions"]:
            raise ValueError("function_memory_handoff_next_not_ready")
        result = {"decision_id": request["decision_id"], "decision": request["decision"],
            "basis_sha256": request["basis_sha256"], "reason": request["reason"],
            "status": {"wait": "wait", "stop": "stopped", "next": "next_ready"}[request["decision"]],
            "source_inputs": deepcopy(record["source"]["plan"]["inputs"]),
            "source_prepared_context": deepcopy(current["source"]["prepared_context"]), "input_executed": False}
        if request["decision"] == "next":
            choice = next((row for row in record["allowed_next"] if row["choice_id"] == request["choice_id"]), None)
            if choice is None:
                raise ValueError("function_memory_handoff_choice_unknown")
            compiled = _resolve(service, choice, record["source"], request.get("agent_values", {}))
            result.update(choice_id=choice["choice_id"], agent_values=deepcopy(request.get("agent_values", {})),
                final_inputs=deepcopy(compiled["plan"]["inputs"]),
                final_prepared_context=deepcopy(compiled["plan"]["function_memory"].get("prepared_context", {})),
                compiled=compiled, start_command=deepcopy(compiled["start_command"]),
                next_request_id="handoff-next-" + uuid4().hex)
        final = _current(service, record)
        if final["basis_sha256"] != current["basis_sha256"]:
            raise ValueError("function_memory_handoff_source_changed")
        if request["decision"] == "next" and ("next" not in final["allowed_decisions"]
                or not any(row["choice_id"] == request["choice_id"] and row["status"] == "available"
                           for row in final["choices"])):
            # Eligibility can change without changing the recorded outcome:
            # original PNG bytes and the selected revision's enabled state are
            # independently revalidated by this last read, before publication.
            raise ValueError("function_memory_handoff_next_not_ready")
        if request["decision"] in {"next", "stop"}:
            record["closed_by"] = request["decision_id"]
        row = {"request": request, "decision_result": result}
        record["decisions"].append(row)
        final.update(closed_by=record["closed_by"],
            allowed_decisions=[] if record["closed_by"] else final["allowed_decisions"],
            decision_history=[deepcopy(item["decision_result"]) for item in record["decisions"]])
        response = {**deepcopy(result), "handoff": final}
        row["response"] = deepcopy(response)
        write_json_snapshot(path, record)
        return response


__all__ = ["handle_handoff"]
