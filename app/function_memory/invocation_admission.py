"""Recheck a prepared function at normal plan start and at the native input claim."""
from copy import deepcopy
from pathlib import PureWindowsPath

from app.core.artifact_paths import artifact_io_path
from app.core.json_snapshot import read_json_snapshot
from app.execution.task_plan_backend import _digest
from app.execution.task_plan_contract import validate_task_plan_target

from .automation_settings import learning_enabled
from .cards import application_filter, application_matches, function_card
from .catalog import FunctionMemoryCatalog
from .invocation import read_function_invocation


def _actual_application(target):
    import psutil
    import win32process
    from app.learning_memory.memory_observation import _window_class

    target = validate_task_plan_target(target)
    pid = target["process_id"]
    if win32process.GetWindowThreadProcessId(target["handle"])[1] != pid:
        raise ValueError("function_memory_invocation_window_changed")
    process = psutil.Process(pid)
    if process.create_time() != target["process_create_time"]:
        raise ValueError("function_memory_invocation_window_changed")
    application = {"executable_name": PureWindowsPath(process.exe()).name,
                   "window_class": _window_class(target["handle"])}
    from app.agent.packaged_application_identity import package_scope, read_window_package, shared_application_host
    if shared_application_host(application["executable_name"]):
        package = package_scope(read_window_package(target["handle"], pid) or {})
        if package is not None:
            application.update(package)
    return application


def selected_application(session):
    """Resolve a shared card's package from the selected live window, not chat."""
    import psutil
    read_status = getattr(session, "status", None)
    if not callable(read_status):
        raise ValueError("function_memory_invocation_selected_target_required")
    status = read_status()
    target = (status.get("target") or {}) if type(status) is dict else {}
    if type(target) is not dict:
        raise ValueError("function_memory_invocation_selected_target_required")
    if type(target.get("handle")) is not int or type(target.get("process_id")) is not int:
        raise ValueError("function_memory_invocation_selected_target_required")
    identity = {key: target[key] for key in ("handle", "process_id")}
    identity["process_create_time"] = psutil.Process(identity["process_id"]).create_time()
    return _actual_application(identity)


def receipt_application(receipt):
    """Scope discovery to an original successful window receipt, never all apps.

    Recheck the original process lifetime against that still-live window. This
    read-only hint cannot select a window or admit a remembered input.
    """
    from app.agent.native_identity import validate_native_identity_fact
    from app.agent.packaged_application_identity import application_from_native_fact, shared_application_host
    result = receipt.get("result") or {}
    window = result.get("window") or {}
    native = (result.get("native_identity") or (result.get("launch_ownership") or {}).get("identity")
        or (receipt.get("preparation_preview") or {}).get("identity"))
    observed = validate_native_identity_fact(native, target_window_handle=window.get("handle"),
        expected_process_id=window.get("process_id"))
    if observed is None:
        raise ValueError("function_memory_discovery_window_identity_unavailable")
    original = application_from_native_fact(observed)
    if shared_application_host(original["executable_name"]) and "packaged_application" not in observed:
        # A later read cannot retroactively identify the original frame contents.
        raise ValueError("function_memory_discovery_original_package_unavailable")
    actual = application_filter(_actual_application({"handle": observed["target_window_handle"],
        "process_id": observed["process_id"], "process_create_time": observed["process_create_time"]}))
    # The same Windows frame and process can now display another packaged
    # application. A later receipt read must not relabel the original selection.
    if not application_matches(original, actual):
        raise ValueError("function_memory_discovery_application_changed")
    return actual


def _validate(backend, record, plan, target):
    if not learning_enabled(backend.function_memory_library_root):
        raise ValueError("function_memory_automatic_learning_disabled")
    binding = plan.get("function_memory") or {}
    if (_digest(plan) != record["plan_sha256"]
            or any(binding.get(key) != record[key] for key in ("memory_id", "revision_sha256", "mode"))):
        raise ValueError("function_memory_invocation_plan_changed")
    entry = FunctionMemoryCatalog(backend.function_memory_library_root / "function-memory").get(
        record["memory_id"], record["revision_sha256"])
    card = function_card(entry, library_root=backend.function_memory_library_root)
    if (not card or not card["eligibility"]["automatic_prepare"]
            or not card["eligibility"][record["mode"]]
            or entry["revision_sha256"] not in (entry["enabled_revision_sha256"], entry["latest_revision_sha256"])):
        raise ValueError("function_memory_invocation_revision_unavailable")
    actual = _actual_application(target)
    if not all(application_matches(scope, actual) for scope in (record["application"], card["application"])):
        raise ValueError("function_memory_invocation_application_changed")


def validate_prepared_start(backend, request_id, request, read_target):
    if not request_id.startswith("memory-intent-"):
        if "function_invocation_sha256" in request:
            raise ValueError("function_memory_invocation_binding_invalid")
        return None
    run_id = "trial-" + _digest([str(backend.session), request_id])
    record = read_function_invocation(backend.session, run_id)
    if record is None or record["start_request_id"] != request_id or "successor" in request:
        raise ValueError("function_memory_invocation_not_prepared")
    if request.get("function_invocation_sha256") != _digest(record):
        raise ValueError("function_memory_invocation_changed")
    target = validate_task_plan_target(read_target())
    _validate(backend, record, request["plan"], target)
    return target


def bind_prepared_memory_admission(target, bindings, *, window_identity, backend):
    run_id = bindings["run_id"]
    state_path = backend._path(run_id)
    pinned = read_function_invocation(backend.session, run_id)
    if pinned is None:
        if artifact_io_path(state_path).is_file():
            start_id = read_json_snapshot(state_path).get("start_request_id")
            if isinstance(start_id, str) and start_id.startswith("memory-intent-"):
                raise ValueError("function_memory_invocation_not_prepared")
        return
    bound, identity, reference = deepcopy(bindings), deepcopy(window_identity), deepcopy(target.reference)

    def validate():
        from app.execution.task_plan_cancellation import assert_no_queued_plan_cancel
        if read_function_invocation(backend.session, run_id) != pinned:
            raise ValueError("function_memory_invocation_changed")
        if artifact_io_path(backend.session / "closing.json").exists():
            raise ValueError("function_memory_invocation_session_closing")
        assert_no_queued_plan_cancel(backend.session, run_id)
        state = backend._load(run_id)
        pending = state.get("pending") or {}
        if state.get("function_invocation_sha256") != _digest(pinned):
            raise ValueError("function_memory_invocation_changed")
        if (state["status"] != "pending" or state["target_identity"] != identity
                or state["start_request_id"] != pinned["start_request_id"]
                or any(pending.get(key) != bound.get(key) for key in ("execution_request_id", "step_id", "command_sha256"))):
            raise ValueError("function_memory_invocation_ticket_changed")
        command = read_json_snapshot(backend.session / "commands" / (pending["execution_request_id"] + ".json"))
        plan = backend._source(state)["plan"]
        step = next((step for step in plan["steps"] if step["step_id"] == pending["step_id"]), None)
        if (command != pending["suggested_command"] or not step or step["action"] != bound.get("action")
                or step["action"].get("target_memory") != reference or plan["inputs"] != bound.get("inputs")
                or bound.get("outputs") != {}):
            raise ValueError("function_memory_invocation_command_changed")
        _validate(backend, pinned, plan, identity)

    target.bind_admission_validator(validate)
