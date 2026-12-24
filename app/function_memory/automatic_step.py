"""Opted-in standalone click learning; the maintained executor owns all input."""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import re
from types import SimpleNamespace

from app.agent.packaged_application_identity import application_from_native_fact, package_scope, shared_application_host
from app.core.artifact_paths import resolved_artifact_path
from app.core.json_snapshot import read_json_snapshot
from app.desktop_review.external_mapping import canonical_json_bytes
from app.learning_memory.receipt_adapter import ExecutionReceiptPending, content_hash, resolve_execution_receipt
from .automation_settings import learning_enabled
from .cards import application_matches


REVIEWER = "automatic-standalone-step"


def _digest(value):
    return sha256(canonical_json_bytes(value)).hexdigest()


def _workflow_execution(request_id):
    # Both task plans and workflow trials allocate this ticket namespace.
    # A v2 command has no action_review, and can look just like a public step.
    return isinstance(request_id, str) and re.fullmatch(r"trial-exec-[0-9a-f]{32}", request_id) is not None


def standalone_command(command, request_id=None):
    request = command.get("request") if type(command) is dict else None
    return (not _workflow_execution(request_id) and type(request) is dict and command.get("kind") == "step"
        and command.get("operation") == "execute_recognition_plan"
        and command.get("action_review") is None
        and request.get("target_memory") is None and request.get("selection_intent") is None
        and type(request.get("goal")) is str and bool(request["goal"].strip())
        and request.get("click_kind", "single") in ("single", "double"))


def standalone_learning_command(command, request_id=None):
    """Keep the public grounding command intact; settlement reads its handoff."""
    if _workflow_execution(request_id):
        return False
    return standalone_command(command) or (type(command) is dict and command.get("kind") == "grounding_execute"
        and type(command.get("request")) is dict and set(command["request"]) == {"grounding_request_id"}
        and type(command["request"]["grounding_request_id"]) is str)


def _application(value):
    return {key: item.casefold() for key, item in value.items()}


def automatic_step_id(application, action):
    return "auto-step-" + _digest([_application(application), action["goal"], action.get("click_kind", "single")])


def standalone_source_allowed(library_root, entry):
    """Keep old workflow clicks out of automatic use without editing the catalog."""
    review = entry.get("review") or {}
    if (not entry["memory_id"].startswith("auto-step-")
            or review.get("reviewer_kind") != "runtime" or review.get("reviewer_id") != REVIEWER):
        return True
    from app.learning_memory.target_recipe import target_source_event_id
    try:
        step, = entry["definition"]["plan"]["steps"]
        original_id = target_source_event_id(Path(library_root), step["action"]["target_memory"])
        return not _workflow_execution(original_id)
    except (OSError, ValueError, KeyError, TypeError):
        return False


def _unproven_host(application):
    return shared_application_host(application["executable_name"]) and package_scope(application) is None


def _current_application(coordinator, target):
    from app.agent.native_identity import WindowsNativeIdentityReader, validate_native_identity_fact
    from app.learning_memory.memory_observation import _window_class
    def read():
        manager = coordinator._windows()
        bound = manager.get_bound_window()
        if (bound is None or bound.handle != target["handle"] or bound.process_id != target["process_id"]):
            raise ValueError("automatic_step_window_changed")
        fact = validate_native_identity_fact(WindowsNativeIdentityReader(window_manager=manager).read_identity(target["handle"]),
            target_window_handle=target["handle"], expected_process_id=target["process_id"])
        if fact is None:
            raise ValueError("automatic_step_application_unavailable")
        result = application_from_native_fact(fact)
        window_class = _window_class(target["handle"])
        if window_class:
            result["window_class"] = window_class.casefold()
        return result
    return coordinator._owner.call(read)


def automatic_step_candidate(coordinator, target, command, request_id=None):
    """Read current application and catalog only; never capture or dispatch input."""
    root = getattr(coordinator, "_memory_library_root", None)
    if root is None or not standalone_command(command, request_id) or not learning_enabled(root):
        return None
    try:
        from .catalog import FunctionMemoryCatalog
        application = _current_application(coordinator, target)
        entries = FunctionMemoryCatalog(Path(root) / "function-memory").list({"executable_name": application["executable_name"]})
        eligible = []
        for entry in entries:
            definition = entry["definition"]
            steps = definition["plan"]["steps"]
            if (len(steps) != 1 or entry["status"] not in {"reviewed", "enabled"}
                    or entry["revision_sha256"] != entry["latest_revision_sha256"]
                    or entry["review"] != _review()
                    or definition["schema_version"] != "function_memory.v1" or definition["parameters"]):
                continue
            action = steps[0]["action"]
            if (action.get("kind") != "click" or action.get("goal") != command["request"]["goal"]
                    or action.get("click_kind", "single") != command["request"].get("click_kind", "single")
                    or entry["memory_id"] != automatic_step_id(definition["application"], action)
                    or _unproven_host(definition["application"])
                    or not application_matches(definition["application"], application)
                    or not standalone_source_allowed(root, entry)):
                continue
            eligible.append(entry)
        return eligible[0] if len(eligible) == 1 else None
    except Exception:
        return None


def _review():
    return {"reviewer_kind": "runtime", "reviewer_id": REVIEWER,
        "reason": "Original standalone click, independent context and changed result pixels were verified locally."}


def prepare_automatic_step(coordinator, target, command, request_id=None):
    entry = automatic_step_candidate(coordinator, target, command, request_id)
    if entry is None:
        return None
    request = deepcopy(command["request"])
    action = entry["definition"]["plan"]["steps"][0]["action"]
    request["target_memory"] = deepcopy(action["target_memory"])
    try:
        memory_target, resolution = coordinator.prepare_memory_grounding(target_window_handle=target["handle"],
            target_process_id=target["process_id"], request=request, action=action)
        if memory_target is None:
            return None
        # The catalog can be edited or disabled during image matching.
        from .catalog import FunctionMemoryCatalog
        catalog = FunctionMemoryCatalog(Path(coordinator._memory_library_root) / "function-memory")
        current = catalog.get(entry["memory_id"])
        if current != entry or not learning_enabled(coordinator._memory_library_root):
            return None
        application = entry["definition"]["application"]
        def require_admission():
            if (not learning_enabled(coordinator._memory_library_root)
                    or catalog.get(entry["memory_id"]) != entry
                    or not standalone_source_allowed(coordinator._memory_library_root, entry)):
                raise ValueError("function_memory_automatic_admission_changed")
            if shared_application_host(application["executable_name"]) and not application_matches(
                    application, _current_application(coordinator, target)):
                raise ValueError("function_memory_automatic_application_changed")
        memory_target.bind_admission_validator(require_admission)
        return {"request": request, "memory_target": memory_target, "memory_resolution": resolution,
                "memory_action": deepcopy(action)}
    except Exception:
        return None  # Matching has sent no input; the original recognition path remains available.


def _source(session, request_id):
    from .authoring import inspect_runtime_step
    path = session / "responses" / (request_id + ".json")
    response = read_json_snapshot(path)
    effective, terminal = resolve_execution_receipt(response, path, request_id)
    command = read_json_snapshot(session / "commands" / (request_id + ".json"))
    if command != response.get("command") or not standalone_learning_command(command, request_id):
        raise ValueError("function_memory_standalone_command_changed")
    source = inspect_runtime_step(session, request_id)
    # A shared frame alone proves neither the original app nor a later trial.
    if _unproven_host(source["application"]):
        raise ValueError("function_memory_captured_package_unproven")
    if (source["terminal_receipt"] != terminal or source["receipt_sha256"] != content_hash(response)
            or read_json_snapshot(session / "commands" / (request_id + ".json")) != command):
        raise ValueError("function_memory_standalone_receipt_changed")
    result = effective["result"]
    audited = result.get("request") or {}
    original_action = source["action"] if command["kind"] == "grounding_execute" else command["request"]
    if (result.get("operation") != "execute_recognition_plan" or audited.get("goal") != original_action["goal"]
            or audited.get("click_kind", "single") != original_action.get("click_kind", "single")):
        raise ValueError("function_memory_standalone_command_changed")
    if (result.get("local_input_scope_closed") is not True or result.get("automatic_retry_allowed") is not False
            or source["frames"]["before"]["sha256"] == source["frames"]["after"]["sha256"]
            or source["event"]["before"].get("capture_id") == source["event"]["after"].get("capture_id")):
        raise ValueError("function_memory_standalone_result_unproven")
    if command.get("observation_condition") is not None:
        from app.instant_receipt import result_condition_status
        if result_condition_status(result.get("observation") or {}, command["observation_condition"]) != "condition_met":
            raise ValueError("function_memory_standalone_condition_unconfirmed")
    check = command.get("decision_check") or (command["request"].get("metadata") or {}).get("decision_check")
    if check is not None and check.get("phase") == "after_action":
        _validate_after_decision(session, request_id, check, result)
    return source, result


def _validate_after_decision(session, request_id, check, result):
    """Consume the original authenticated judgment without evaluating it again."""
    from app.core.decision_configuration import PROFILE_SNAPSHOT
    from app.execution.decision_check import decision_frame, validate_decision_check
    from app.judgment import DecisionService, load_decision_profile
    check = validate_decision_check(check)
    judgment = result.get("decision_judgment") or {}
    raw = judgment.get("judgment_result") or {}
    required = {"status": "completed", "phase": "after_action", "verdict": "success", "adopted": True,
        "request_id": "decision-after-" + request_id, "execution_request_id": request_id,
        "authorizes_action": False, "automatic_retry_allowed": False}
    if (any(judgment.get(key) != value for key, value in required.items())
            or judgment.get("effect_verified") is not True or judgment.get("task_effect") != "success"
            or result.get("effect_verified") is not True or raw.get("condition") != check["condition"]
            or any(raw.get(key) != value for key, value in required.items() if key != "automatic_retry_allowed")):
        raise ValueError("function_memory_standalone_decision_not_successful")
    frame = decision_frame(result["observation"]["capture"], result["target_identity"], role="after")
    frame["image_path"] = str(resolved_artifact_path(session / frame["image_path"]))
    if raw.get("frames") != [frame]:
        raise ValueError("function_memory_standalone_decision_evidence_changed")
    service = DecisionService(session, profile=load_decision_profile(session / PROFILE_SNAPSHOT))
    try:
        if service.validate_result(raw) is not True:
            raise ValueError("function_memory_standalone_decision_unproven")
    finally:
        service.close()


def _needs_review(session, request_id, reason):
    outcome = {"status": "needs_review", "reason": reason}
    try:
        command = read_json_snapshot(session / "commands" / (request_id + ".json"))
    except (OSError, ValueError):
        return outcome
    if isinstance(command, dict) and command.get("kind") == "grounding_execute":
        outcome.update(saved=False, next_action="continue_task_and_inspect_original_evidence",
            evidence={"tool": "instant_result", "arguments": {
                "request_id": request_id, "detail": "full", "images": "both"}},
            guidance="This step did not save or enable a function. action_executed proves input only. "
                "Continue the business task. If the original evidence supports a fixed function, inspect it and use "
                "instant_memory propose_step, propose_sequence or remember_sequence; otherwise leave it unsaved "
                "until a later ordinary execution supplies sufficient evidence. Do not repeat input to force learning.")
    return outcome


def settle_automatic_step(session_dir, library_root, request_id):
    """Read one already-published receipt. Pending is inspected again, never replayed."""
    if not learning_enabled(library_root):
        return {"status": "off"}
    session = resolved_artifact_path(session_dir)
    try:
        from .automatic import suggest_runtime_click
        from .authoring import inspect_runtime_step, propose_step
        from .catalog import FunctionMemoryCatalog
        source, result = _source(session, request_id)
        catalog = FunctionMemoryCatalog(Path(library_root) / "function-memory")
        identity = automatic_step_id(source["application"], source["action"])
        from .menu_sources import check_standalone, observed_preparation
        from functools import cache
        from .catalog import _exclusive

        @cache
        def preparation():
            return observed_preparation(session, source, result)

        scope = source["source_id"], preparation
        with _exclusive(catalog.root):
            check_standalone(catalog.root, *scope)
        try:
            existing = catalog.get(identity)
        except ValueError as error:
            if str(error) != "function_memory_not_found":
                raise
            existing = None
        if existing is not None:
            if source["event"]["kind"] == "grounding_execute":
                return _needs_review(session, request_id, "function_memory_standalone_trial_requires_memory_recipe")
            enabled = catalog.enable_standalone(identity, existing["revision_sha256"],
                session_dir=session, execution_request_id=request_id, standalone_source=scope)
            return {"status": "reused" if existing["status"] == "enabled" else "enabled",
                    "memory_id": identity, "revision_sha256": enabled["revision_sha256"]}
        proposed = suggest_runtime_click(session, request_id, expected_source_fingerprint=source["source_fingerprint"])
        if proposed["status"] != "suggested":
            return _needs_review(session, request_id, proposed.get("reason"))
        if not learning_enabled(library_root):
            return {"status": "off"}
        candidate = propose_step(session, library_root, {"execution_request_id": request_id, **proposed["boxes"]},
            expected_source_fingerprint=source["source_fingerprint"])
        step = candidate["step"]
        definition = {"schema_version": "function_memory.v1", "memory_id": identity,
            "title": source["action"]["goal"], "application": source["application"], "parameters": {},
            "plan": {"schema_version": "task_plan.v3", "title": source["action"]["goal"],
                "goal": source["action"]["goal"], "steps": [step],
                "completion": {"step_id": step["step_id"], "verification": deepcopy(step["verification"])}}}
        if inspect_runtime_step(session, request_id)["source_fingerprint"] != source["source_fingerprint"]:
            raise ValueError("function_memory_standalone_receipt_changed")
        entry = catalog.save(definition, automatic_review=_review(), standalone_source=scope)
        return {"status": "learned", "memory_id": identity, "revision_sha256": entry["revision_sha256"]}
    except ExecutionReceiptPending:
        return {"status": "pending"}
    except Exception as error:
        if str(error) in {"function_memory_menu_member", "function_memory_variable_preparation"}:
            return {"status": "excluded", "saved": False, "reason": str(error)}
        return _needs_review(session, request_id, str(error) if str(error).startswith("function_memory_")
                else "function_memory_standalone_evidence_unavailable")


def validate_standalone_trial(library_root, entry, session_dir, request_id):
    """Catalog-locked validation against actual source pixels and the saved recipe."""
    from app.learning_memory.image_verification import load_reference_image, match_image_check
    from .automatic import dispatched_point
    from .authoring import _image, inspect_runtime_step
    session = resolved_artifact_path(session_dir)
    if session.parent != resolved_artifact_path(library_root).parent or not session.name.startswith("session-"):
        raise ValueError("function_memory_standalone_session_outside_data_root")
    source, result = _source(session, request_id)
    definition = entry["definition"]
    steps = definition["plan"]["steps"]
    if (definition["schema_version"] != "function_memory.v1" or len(steps) != 1 or definition["parameters"]
            or entry["review"] != _review() or entry["memory_id"] != automatic_step_id(source["application"], source["action"])
            or _application(definition["application"]) != _application(source["application"])
            or not standalone_source_allowed(library_root, entry)):
        raise ValueError("function_memory_standalone_binding_invalid")
    step = steps[0]
    action = deepcopy(step["action"])
    reference = action.pop("target_memory", None)
    check = step["verification"].get("image_check")
    resolution = result.get("memory_resolution") or {}
    data = result.get("response", {}).get("data", {}).get("result", {})
    scene = data.get("memory_grounding_dispatch_scene") or {}
    if (action != source["action"] or check is None or step["verification"] != {"kind": "agent_judgment", "image_check": check}
            or definition["plan"]["completion"] != {"step_id": step["step_id"], "verification": step["verification"]}
            or resolution.get("status") != "matched" or resolution.get("context_verified") is not True
            or resolution.get("reference") != reference or scene.get("reference") != reference
            or scene.get("context_verified") is not True or result.get("request", {}).get("target_memory") != reference):
        raise ValueError("function_memory_standalone_recipe_unproven")
    # Memory matching captures its own source and a fresh dispatch frame. The
    # recorder's before-input capture has an independent ID even on a static UI.
    candidate = resolution.get("candidate") or {}
    capture = resolution.get("frame") or {}
    live = data.get("live_capture") or {}
    point = dispatched_point(data, source)
    size = {key: source["frames"]["before"][key] for key in ("width", "height")}
    if (point is None or candidate.get("click_point") != point
            or candidate.get("viewport_size") != size or live.get("image_size") != size
            or capture.get("window_identity") != source["window_identity"]
            or not application_matches(source["application"], capture.get("application"))
            or not live.get("capture_id") or live["capture_id"] != candidate.get("capture_id")
            or live["capture_id"] != capture.get("capture_id")
            or not scene.get("capture_id")):
        raise ValueError("function_memory_standalone_dispatch_unproven")
    if "image_path" in scene:
        if scene.get("click_point") != point or scene.get("bbox") != candidate.get("bbox"):
            raise ValueError("function_memory_standalone_dispatch_unproven")
        _image(session, {"status": "referenced", "image_path": scene["image_path"],
            "window_size": size, "sha256": scene.get("sha256")})
    elif scene.get("sha256") != source["frames"]["before"]["sha256"]:
        raise ValueError("function_memory_standalone_dispatch_unproven")
    raw = load_reference_image(SimpleNamespace(_artifact_root=Path(library_root)), check)
    matches = {role: match_image_check(check, raw, {**source["event"][role], "image_size": {
        "width": source["frames"][role]["width"], "height": source["frames"][role]["height"]}})
        for role in ("before", "after")}
    if (matches["after"].get("matched") is not True or matches["before"].get("reason") != "image_not_matched"
            or inspect_runtime_step(session, request_id)["source_fingerprint"] != source["source_fingerprint"]):
        raise ValueError("function_memory_standalone_after_unproven")
    validation_id = "standalone-" + _digest([str(session), request_id, entry["memory_id"], entry["revision_sha256"]])
    return {"schema_version": "function_memory_standalone_validation.v1", "validation_id": validation_id,
        "memory_id": entry["memory_id"], "revision_sha256": entry["revision_sha256"],
        "session_dir": str(session), "execution_request_id": request_id,
        "source_fingerprint": source["source_fingerprint"], "target_memory": reference,
        "before_sha256": source["frames"]["before"]["sha256"], "after_sha256": source["frames"]["after"]["sha256"],
        "image_match": matches["after"]}
