"""Prepare a discovered fixed function while the Agent keeps the current task.

Selection is an explicit Main Agent judgment. This module never compares task
wording, authorizes input or changes the reviewed function's compiled plan.
"""
from copy import deepcopy
import re

from app.core.artifact_paths import artifact_io_path, resolved_artifact_path
from app.core.json_snapshot import read_json_snapshot, write_json_snapshot
from app.execution.task_plan_backend import _digest

from .automation_settings import learning_enabled


_START = re.compile(r"memory-intent-[a-z0-9][a-z0-9_-]{0,65}\Z")
_RUN = re.compile(r"trial-[0-9a-f]{64}\Z")
_HASH = re.compile(r"[0-9a-f]{64}\Z")


def invocation_path(session, run_id):
    if type(run_id) is not str or _RUN.fullmatch(run_id) is None:
        raise ValueError("function_memory_invocation_run_id_invalid")
    return resolved_artifact_path(session) / "function-invocations" / (run_id + ".json")


def read_function_invocation(session, run_id):
    """Read an immutable route binding; absence retains the explicit legacy path."""
    path = invocation_path(session, run_id)
    if not artifact_io_path(path).is_file():
        return None
    value = read_json_snapshot(path)
    fields = {"schema_version", "start_request_id", "run_id", "plan_sha256", "memory_id",
              "revision_sha256", "mode", "application", "current_task", "current_task_sha256"}
    if (type(value) is not dict or set(value) != fields
            or value["schema_version"] != "function_invocation.v1"
            or type(value["start_request_id"]) is not str or _START.fullmatch(value["start_request_id"]) is None
            or value["run_id"] != run_id
            or run_id != "trial-" + _digest([str(resolved_artifact_path(session)), value["start_request_id"]])
            or any(type(value[key]) is not str or _HASH.fullmatch(value[key]) is None
                   for key in ("plan_sha256", "revision_sha256", "current_task_sha256"))
            or type(value["memory_id"]) is not str
            or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,159}", value["memory_id"]) is None
            or type(value["mode"]) is not str or value["mode"] not in {"trial", "reuse"}
            or value["current_task_sha256"] != _digest(_current_task(value["current_task"]))):
        raise ValueError("function_memory_invocation_record_invalid")
    from .cards import application_filter
    application_filter(value["application"])
    if type(value["application"]) is not dict:
        raise ValueError("function_memory_invocation_record_invalid")
    return value


def current_task_projection(session, state, plan):
    """Restore caller obligations from the bound record without granting input.

    A missing/damaged sidecar must not hide known original input facts or make
    the stored function's older checklist stand in for this caller's task.
    """
    start_id = state.get("start_request_id")
    if not isinstance(start_id, str) or not start_id.startswith("memory-intent-"):
        return {}
    source = {"schema_version": "function_invocation_snapshot.v1", "source_status": "unavailable",
        "run_id": state.get("run_id"), "start_request_id": start_id}
    result = {"function_invocation": source, "current_task": None,
        "business_verification": {"required": True, "responsible": "agent",
            "status": "current_task_source_unavailable", "checklist": []}}
    try:
        record = read_function_invocation(session, state["run_id"])
        binding = plan.get("function_memory") or {}
        if (record is None or state.get("function_invocation_sha256") != _digest(record)
                or state.get("session_directory") != str(resolved_artifact_path(session))
                or record["start_request_id"] != start_id
                or state["run_id"] != "trial-" + _digest([str(resolved_artifact_path(session)), start_id])
                or record["plan_sha256"] != state.get("plan_sha256")
                or record["plan_sha256"] != _digest(plan)
                or any(binding.get(key) != record[key] for key in ("memory_id", "revision_sha256", "mode"))):
            source["reason"] = "current_task_binding_unavailable"
            return result
        source.update(source_status="bound", **{key: record[key] for key in
            ("memory_id", "revision_sha256", "mode", "plan_sha256", "current_task_sha256")})
        result["current_task"] = deepcopy(record["current_task"])
        result["business_verification"].update(status="not_performed_by_runtime",
            checklist=deepcopy(record["current_task"]["business_checks"]))
    except (OSError, ValueError, KeyError, TypeError):
        source["reason"] = "current_task_record_unavailable"
    return result


def _register(service, request, compiled, current_task, application):
    """Reserve one ordinary invocation ID, without queuing or claiming input."""
    from .catalog import _exclusive
    start_id = request["start_request_id"]
    if type(start_id) is not str or _START.fullmatch(start_id) is None:
        raise ValueError("function_memory_invocation_start_request_id_invalid")
    session = service._session_directory()
    run_id = "trial-" + _digest([str(session), start_id])
    record = {"schema_version": "function_invocation.v1", "start_request_id": start_id,
        "run_id": run_id, "plan_sha256": _digest(compiled["plan"]),
        **{key: compiled["plan"]["function_memory"][key] for key in ("memory_id", "revision_sha256", "mode")},
        "application": deepcopy(application), "current_task": deepcopy(current_task),
        "current_task_sha256": _digest(current_task)}
    path = invocation_path(session, run_id)
    with _exclusive(path.parent):
        if not learning_enabled(service.library_root):
            raise ValueError("function_memory_automatic_learning_disabled")
        if artifact_io_path(session / "closing.json").exists():
            raise ValueError("function_memory_invocation_session_closing")
        previous = read_function_invocation(session, run_id)
        if previous is not None:
            if previous != record:
                raise ValueError("function_memory_invocation_request_conflict")
        else:
            if (artifact_io_path(session / "commands" / (start_id + ".json")).exists()
                    or artifact_io_path(session / "task-plans" / (run_id + ".json")).exists()):
                raise ValueError("function_memory_invocation_already_started")
            write_json_snapshot(path, record)
    return record


def _current_task(value):
    if (type(value) is not dict or set(value) != {"goal", "business_checks"}
            or type(value["goal"]) is not str or not value["goal"].strip()
            or len(value["goal"]) > 8000
            or type(value["business_checks"]) is not list
            or not 1 <= len(value["business_checks"]) <= 128
            or any(type(item) is not str or not item.strip() or len(item) > 4000
                   for item in value["business_checks"])):
        raise ValueError("function_memory_current_task_invalid")
    return deepcopy(value)


def prepare_function_invocation(service, request):
    """Consume one exact discovery card; current values must be supplied anew."""
    if not learning_enabled(service.library_root):
        raise ValueError("function_memory_automatic_learning_disabled")
    current_task = _current_task(request["current_task"])
    from app.agent.packaged_application_identity import APPLICATION_FIELDS, PACKAGE_FIELDS, package_scope, shared_application_host
    application = request["application"]
    if (type(application) is not dict or "executable_name" not in application
            or set(application) - APPLICATION_FIELDS
            or PACKAGE_FIELDS.intersection(application) and package_scope(application) is None
            or any(type(item) is not str or not item.strip() or len(item) > 1000
                   for item in application.values())):
        raise ValueError("function_memory_current_application_invalid")
    discovery = service.handle({"action": "discover", "application": application})
    cards = [card for card in discovery["cards"]
             if card["memory_id"] == request["memory_id"]
             and card["revision_sha256"] == request["revision_sha256"]]
    if len(cards) != 1:
        raise ValueError("function_memory_discovered_revision_unavailable")
    card = cards[0]
    if card["eligibility"].get("automatic_prepare") is not True:
        raise ValueError("function_memory_automatic_prepare_unavailable")
    if shared_application_host(card["application"]["executable_name"]):
        from .cards import application_matches
        from .invocation_admission import selected_application
        actual = selected_application(service.session)
        if not all(application_matches(scope, actual) for scope in (application, card["application"])):
            raise ValueError("function_memory_invocation_application_changed")
        # Freeze the observed package without requiring users/callers to name it.
        application = {**application, **package_scope(actual)}
    if type(request["inputs"]) is not dict:
        raise ValueError("function_memory_inputs_invalid")
    missing = set(card["current_inputs_required"]) - set(request["inputs"])
    if missing:
        error = ValueError("function_memory_current_inputs_required")
        error.missing_fields = sorted(missing)
        raise error
    compiled = service.handle({key: deepcopy(value) for key, value in request.items()
        if key in {"memory_id", "revision_sha256", "inputs", "mode", "prepared_context"}}
        | {"action": "compile"})
    registered = _register(service, request, compiled, current_task, application)
    # The exact compiled function stays intact. The Agent's current goal/checks
    # remain a separate obligation rather than a claimed UI or business result.
    command = deepcopy(compiled["start_command"])
    command["request"]["function_invocation_sha256"] = _digest(registered)
    return {**compiled, "status": "prepared", "current_task": current_task,
        "start_call": {"request_id": registered["start_request_id"], "command": command},
        "function_invocation": {key: registered[key] for key in
            ("run_id", "start_request_id", "memory_id", "revision_sha256", "plan_sha256")},
        "business_verification": {"required": True, "responsible": "agent",
            "status": "not_performed_by_runtime", "checklist": current_task["business_checks"]},
        "current_application": {"identity": deepcopy(application), "verified": False}}
