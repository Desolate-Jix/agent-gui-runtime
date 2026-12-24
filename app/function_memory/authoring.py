"""Import editable image candidates from original successful session receipts.

No recording session is started and no action is replayed. The internal
``uncertain`` source annotation assigns image identities only; it is explicitly
not function-memory review, activation, or proof of the requested task effect.
"""
from copy import deepcopy
from datetime import datetime
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import re
import math

from PIL import Image

from app.core.json_snapshot import read_json_snapshot
from app.core.artifact_paths import read_artifact_bytes, resolved_artifact_path
from app.desktop_review.external_mapping import canonical_json_bytes
from app.learning_memory.event_store import LearningEventStore
from app.learning_memory.image_verification import _pixels, validate_image_check
from app.learning_memory.projector import validate_event_review
from app.learning_memory.receipt_adapter import content_hash, project_receipt, resolve_execution_receipt
from app.learning_memory.target_recipe import action_semantics_sha256, save_target_recipe
from app.learning_memory.workspace import MemoryWorkspace


def _box(value, size, name):
    if (type(value) is not list or len(value) != 4 or any(type(item) is not int for item in value)
            or min(value[:2]) < 0 or min(value[2:]) <= 0
            or value[0] + value[2] > size[0] or value[1] + value[3] > size[1]):
        raise ValueError("function_memory_" + name + "_invalid")
    return deepcopy(value)


def _distinct_target_anchor(target_box, anchor_box):
    # The production resolver rejects an anchor that resolves to the target
    # itself. Check this known-invalid geometry before persisting candidates;
    # overlapping but distinct boxes remain supported by the same contract.
    if target_box == anchor_box:
        raise ValueError("function_memory_context_anchor_is_target")


def _image(session, frame):
    if type(frame) is not dict or frame.get("status") != "referenced":
        raise ValueError("function_memory_original_frame_missing")
    source = frame.get("image_path")
    if type(source) is not str or not source:
        raise ValueError("function_memory_original_frame_missing")
    path = Path(source)
    path = resolved_artifact_path(path if path.is_absolute() else session / path)
    if not path.is_relative_to(resolved_artifact_path(session)):
        raise ValueError("function_memory_original_frame_outside_session")
    raw = read_artifact_bytes(path)
    if sha256(raw).hexdigest() != frame.get("sha256"):
        raise ValueError("function_memory_original_frame_changed")
    with Image.open(BytesIO(raw)) as image:
        if image.format != "PNG":
            raise ValueError("function_memory_original_frame_not_png")
        size = list(image.size)
    declared = frame.get("window_size")
    if declared is not None and declared != {"width": size[0], "height": size[1]}:
        raise ValueError("function_memory_original_frame_size_changed")
    return raw, size


def _action(effective, event):
    command = effective.get("command") or {}
    request = command.get("request") or {}
    result = effective.get("result") or {}
    if request.get("selection_intent") is not None:
        raise ValueError("function_memory_original_action_unsupported")
    if effective.get("status") != "returned" or event.get("action_executed") is not True:
        raise ValueError("function_memory_original_input_not_successful")
    if (command.get("kind") == "step" and command.get("operation") == "execute_recognition_plan"
            or command.get("kind") == "grounding_execute"):
        if (result.get("phase") != "returned" or (result.get("response") or {}).get("success") is not True
                or result.get("status") not in {None, "completed", "returned", "success"}):
            raise ValueError("function_memory_original_input_not_successful")
        recorded_request = result["request"] if command.get("kind") == "grounding_execute" else request
        action = {"kind": "click", "goal": recorded_request.get("goal"), "click_kind": recorded_request.get("click_kind", "single")}
        if action["click_kind"] not in {"single", "double"}:
            raise ValueError("function_memory_original_action_unsupported")
        if action["click_kind"] == "double":
            from .recording import valid_double_dispatch
            data = result["response"].get("data")
            output = data.get("result") if type(data) is dict else None
            raw = output.get("click_result") if type(output) is dict else None
            # Two dispatched clicks are input facts, but do not by themselves
            # establish the Windows double-click semantics being taught.
            if not valid_double_dispatch(raw):
                raise ValueError("function_memory_original_double_click_unverified")
        parameters = {}
    elif command.get("kind") == "input_sequence":
        rows = result.get("steps")
        if (result.get("status") != "completed" or result.get("interrupted_at") is not None
                or type(rows) is not list or not rows
                or not event.get("input_text")
                or any(type(row) is not dict or row.get("status") != "returned" or row.get("action_executed") is not True
                       or (row.get("receipt", {}).get("response") or {}).get("success") is not True
                       for row in rows)):
            raise ValueError("function_memory_original_input_not_successful")
        action = {"kind": "input_sequence", "field_goal": request.get("field_goal"),
                  "text": {"source": "input", "name": "text"},
                  "clear_existing": request.get("clear_existing", True), "submit_search": request.get("submit_search")}
        if type(action["clear_existing"]) is not bool or type(action["submit_search"]) is not bool:
            raise ValueError("function_memory_original_action_unsupported")
        # Actual field text stays in the original local receipt, not templates.
        parameters = {"text": {"type": "string", "required": True}}
    else:
        raise ValueError("function_memory_original_action_unsupported")
    goal = action.get("goal", action.get("field_goal"))
    if type(goal) is not str or not goal.strip() or len(goal) > 2000:
        raise ValueError("function_memory_original_action_unsupported")
    return action, parameters


def _application_and_binding(effective, event):
    """Use captured metadata or the original invocation's native binding."""
    from app.agent.native_identity import validate_native_identity_fact
    result = effective["result"]
    receipts = [result] if effective["command"]["kind"] in {"step", "grounding_execute"} else [row["receipt"] for row in result["steps"]]
    facts = []
    for receipt in receipts:
        raw = receipt.get("target_identity")
        if raw is None:
            continue
        fact = validate_native_identity_fact(raw, target_window_handle=raw.get("target_window_handle")) if type(raw) is dict else None
        if fact is None:
            raise ValueError("function_memory_original_native_identity_invalid")
        facts.append(fact)
    if facts and any(item != facts[0] for item in facts[1:]):
        raise ValueError("function_memory_original_window_identity_mismatch")
    fact = facts[0] if facts else None
    before_identity, after_identity = (event[view].get("window_identity") for view in ("before", "after"))
    if before_identity is not None and after_identity is not None:
        if before_identity != after_identity:
            raise ValueError("function_memory_original_window_identity_mismatch")
    else:
        if fact is None:
            raise ValueError("function_memory_original_window_identity_mismatch")
        # Production captures carry HWND binding in their visibility contract;
        # the invocation's verified native identity supplies executable+process.
        captures = [result.get("capture"), (result.get("observation") or {}).get("capture")]
        for capture in captures:
            visibility = (capture or {}).get("capture_visibility") or {}
            if (visibility.get("allowed") is not True
                    or visibility.get("bound_window_handle") != fact["target_window_handle"]):
                raise ValueError("function_memory_original_window_identity_mismatch")
    if fact is not None:
        for identity in (before_identity, after_identity):
            if identity is not None and (identity.get("handle", identity.get("target_window_handle")) != fact["target_window_handle"]
                    or identity.get("process_id") != fact["process_id"]
                    or identity.get("process_create_time") != fact["process_create_time"]):
                raise ValueError("function_memory_original_window_identity_mismatch")
    application = _captured_application(event, fact)
    identity = ({"handle": fact["target_window_handle"], "process_id": fact["process_id"],
                 "process_create_time": fact["process_create_time"]} if fact is not None else before_identity)
    if type(identity) is not dict:
        raise ValueError("function_memory_original_window_identity_invalid")
    identity = {"handle": identity.get("handle", identity.get("target_window_handle")),
                "process_id": identity.get("process_id"), "process_create_time": identity.get("process_create_time")}
    if (any(type(identity[key]) is not int or identity[key] <= 0 for key in ("handle", "process_id"))
            or type(identity["process_create_time"]) not in (int, float)
            or not math.isfinite(identity["process_create_time"]) or identity["process_create_time"] <= 0):
        raise ValueError("function_memory_original_window_identity_invalid")
    return application, identity


def _captured_application(event, fact):
    """Use the same original application evidence for authoring and archived previews."""
    from app.agent.packaged_application_identity import (
        APPLICATION_FIELDS, PACKAGE_FIELDS, application_from_native_fact, package_scope,
    )
    native = application_from_native_fact(fact) if fact is not None else {}
    application = event["before"].get("application")
    if application is None and native:
        # Older before captures omit application while the after capture
        # can still declare the host executable alone.
        application = {"executable_name": native["executable_name"]}
    if (type(application) is not dict or "executable_name" not in application or set(application) - APPLICATION_FIELDS
            or any(type(item) is not str or not item.strip() or len(item) > 260 for item in application.values())
            or "/" in application["executable_name"] or "\\" in application["executable_name"]):
        raise ValueError("function_memory_captured_application_unavailable")
    if native and application["executable_name"].casefold() != native["executable_name"]:
        raise ValueError("function_memory_captured_application_mismatch")
    if event["after"].get("application", application) != application:
        raise ValueError("function_memory_captured_application_mismatch")
    package = package_scope(native)
    if PACKAGE_FIELDS.intersection(application):
        captured = package_scope(application)
        if captured is None:
            raise ValueError("function_memory_captured_application_unavailable")
        if captured != package:
            raise ValueError("function_memory_captured_package_unproven")
    return {**application, **package} if package is not None else application


def _original_execution_timing(result):
    """Project recorded local invocation time, never inspection/caller time."""
    if result.get("contract_version") != "local_direct_step_v1":
        return None
    values, parsed = {}, {}
    for field in ("started_at", "finished_at"):
        value = result.get(field)
        if type(value) is not str:
            continue
        try:
            instant = datetime.fromisoformat(value)
        except ValueError:
            continue
        if instant.tzinfo is not None:
            values[field], parsed[field] = value, instant
    if not values:
        return None
    if len(parsed) == 2:
        elapsed = (parsed["finished_at"] - parsed["started_at"]).total_seconds()
        if elapsed >= 0:
            values["elapsed_seconds"] = elapsed
    return {"scope": "original_local_invocation", **values}


class _ReceiptSource:
    """Small provenance adapter for MemoryWorkspace.import_observation."""
    _verify_review_frames = LearningEventStore._verify_review_frames

    def __init__(self, session, event, review_record, receipt_sha256):
        self.session, self.event, self.record = session, event, review_record
        self.receipt_sha256 = receipt_sha256

    def _event(self, learning_id, event_id):
        receipt_path = self.session / "responses" / (event_id + ".json")
        response = read_json_snapshot(receipt_path)
        if content_hash(response) != self.receipt_sha256:
            raise ValueError("function_memory_original_receipt_changed")
        ticket = {"learning_id": learning_id, "session_id": self.session.name,
                  "request_id": event_id, "command_sha256": self.event["command_sha256"],
                  "target_before": deepcopy(self.event["target_before"])}
        if project_receipt(event_id, response, receipt_path, ticket, recover_shared_capture_id=True) != self.event:
            raise ValueError("function_memory_original_receipt_changed")
        return deepcopy(self.event)

    def _review(self, learning_id, event_id):
        return deepcopy(self.record)


def inspect_runtime_step(session_dir, execution_request_id):
    """Validate original Runtime facts and PNGs without creating any assets.

    This internal snapshot contains projected provenance; callers publishing a
    source list must use the restricted projection in ``runtime_sources``.
    """
    if (type(execution_request_id) is not str
            or re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,79}", execution_request_id) is None):
        raise ValueError("function_memory_step_candidate_request_invalid")
    session = resolved_artifact_path(session_dir)
    identity = execution_request_id
    receipt_path = session / "responses" / (identity + ".json")
    if not resolved_artifact_path(receipt_path).is_relative_to(session):
        raise ValueError("function_memory_original_receipt_outside_session")
    response = read_json_snapshot(receipt_path)
    receipt_sha = content_hash(response)
    if (response.get("result") or {}).get("contract_version") == "agent_command.v1":
        terminal_path = session / "agent-commands" / (identity + ".json")
        if not resolved_artifact_path(terminal_path).is_relative_to(session):
            raise ValueError("function_memory_original_receipt_outside_session")
    effective, terminal = resolve_execution_receipt(response, receipt_path, identity)
    from app.learning_memory.receipt_adapter import runtime_source_id
    source_id = runtime_source_id(session.name, identity, receipt_sha)
    original_result = effective.get("result") or {}
    original_target = original_result.get("target_identity", original_result.get("target"))
    if (effective.get("command") or {}).get("kind") == "input_sequence":
        rows = original_result.get("steps")
        if type(rows) is list and rows and type(rows[0]) is dict:
            original_target = (rows[0].get("receipt") or {}).get("target_identity", original_target)
    ticket = {"learning_id": source_id, "session_id": session.name, "request_id": identity,
              "command_sha256": content_hash(effective.get("command")), "target_before": deepcopy(original_target)}
    event = project_receipt(identity, response, receipt_path, ticket, recover_shared_capture_id=True)
    projection = event.get("projection_version")
    if projection is not None:
        source_id = runtime_source_id(session.name, identity, receipt_sha, projection)
        event["learning_id"] = source_id
    if event.get("terminal_receipt") != terminal:
        raise ValueError("function_memory_original_receipt_changed")
    action, parameters = _action(effective, event)
    application, source_window_identity = _application_and_binding(effective, event)
    frames = {}
    for view in ("before", "after"):
        frame = event[view]
        _, size = _image(session, frame)
        path = Path(frame["image_path"])
        path = resolved_artifact_path(path if path.is_absolute() else session / path)
        frames[view] = {"image_path": str(path), "sha256": frame["sha256"],
                        "width": size[0], "height": size[1]}
    # A terminal may be published while inspection is reading its images. Do
    # not combine two versions or let a changed source acquire the old pin.
    terminal_value = read_json_snapshot(terminal["path"]) if terminal is not None else None
    if (content_hash(read_json_snapshot(receipt_path)) != receipt_sha
            or terminal is not None and content_hash(terminal_value) != terminal["sha256"]):
        raise ValueError("function_memory_original_receipt_changed")
    fingerprint = content_hash({"session_id": session.name, "execution_request_id": identity,
        **({"source_projection": projection} if projection is not None else {}),
        "receipt_sha256": receipt_sha,
        "terminal_sha256": terminal["sha256"] if terminal is not None else None,
        "images": {view: frames[view]["sha256"] for view in frames}, "action": action,
        "application": application, "window_identity": source_window_identity,
        "native_identity": original_target})
    timing = _original_execution_timing(original_result)
    return {"session": session, "execution_request_id": identity, "receipt_sha256": receipt_sha,
        "terminal_receipt": terminal, "source_id": source_id, "event": event,
        "action": action, "parameters": parameters, "application": application,
        "window_identity": source_window_identity, "frames": frames,
        "completed_at": (effective if effective["command"]["kind"] == "grounding_execute"
            else terminal_value if terminal is not None else effective).get("finished_at"),
        **({"execution_timing": timing} if timing is not None else {}),
        "source_fingerprint": fingerprint}


def _automatic_anchor(action, target_box, before_raw, after_raw):
    if action["kind"] != "click":
        raise ValueError("function_memory_anchor_bbox_required_for_action")
    from app.learning_memory.button_contexts import extract_button_contexts
    selection = extract_button_contexts(before_raw, after_raw, target_bbox=target_box, limit=1)
    if selection["status"] != "ready" or not selection["candidates"]:
        raise ValueError("function_memory_no_stable_anchor_supply_anchor_bbox")
    box = selection["candidates"][0]["bbox"]
    return [box[key] for key in ("x", "y", "w", "h")]


def propose_step(session_dir, library_root, request, *, expected_source_fingerprint=None, prepared_anchor=None,
                 verified_menu_label=None):
    """Import a draft target/anchor and optional after-image verification rule.

    Boxes are integer [x, y, width, height] in the original capture. Supplied
    application must equal captured metadata. Inspection itself writes nothing.
    """
    required = {"execution_request_id", "target_bbox"}
    if (type(request) is not dict or not required <= set(request)
            or set(request) - required - {"anchor_bbox", "after_bbox", "application"}):
        raise ValueError("function_memory_step_candidate_request_invalid")
    inspected = inspect_runtime_step(session_dir, request["execution_request_id"])
    if expected_source_fingerprint is not None:
        if (type(expected_source_fingerprint) is not str
                or re.fullmatch(r"[a-f0-9]{64}", expected_source_fingerprint) is None):
            raise ValueError("function_memory_runtime_fingerprint_invalid")
        if inspected["source_fingerprint"] != expected_source_fingerprint:
            raise ValueError("function_memory_runtime_source_changed")
    session, identity = inspected["session"], inspected["execution_request_id"]
    event, receipt_sha = inspected["event"], inspected["receipt_sha256"]
    action, parameters = inspected["action"], inspected["parameters"]
    if verified_menu_label is not None:
        # Internal only. Bind the new recipe to the observed fixed control,
        # never to data or instructions embedded in the original task goal.
        if (expected_source_fingerprint is None or action["kind"] != "click"
                or action.get("click_kind") != "single" or type(verified_menu_label) is not str
                or not verified_menu_label.strip()):
            raise ValueError("function_memory_menu_source_invalid")
        action = {**action, "goal": "Click " + verified_menu_label}
    source_id, application = inspected["source_id"], inspected["application"]
    source_window_identity = inspected["window_identity"]
    if "application" in request and request["application"] != application:
        raise ValueError("function_memory_captured_application_mismatch")
    return _build_candidate(session, library_root, request, identity=identity, event=event,
        receipt_sha=receipt_sha, source_id=source_id, action=action, parameters=parameters, prepared_anchor=prepared_anchor,
        application=application, source_window_identity=source_window_identity,
        source_factory=lambda record: _ReceiptSource(session, event, record, receipt_sha),
        source_details={"execution_request_id": identity, "receipt_sha256": receipt_sha,
                        "terminal_receipt": inspected["terminal_receipt"],
                        **({"execution_timing": inspected["execution_timing"]} if "execution_timing" in inspected else {}),
                        **({"projection_version": event["projection_version"]} if "projection_version" in event else {}),
                        "source_fingerprint": inspected["source_fingerprint"]})


def _build_candidate(session, library_root, request, *, identity, event, receipt_sha,
                     source_id, action, parameters, application, source_window_identity,
                     source_factory, source_details, prepared_anchor=None):
    """Shared image authoring; callers retain their distinct original provenance."""
    before_raw, before_size = _image(session, event["before"])
    after_raw, after_size = _image(session, event["after"])
    target_box = _box(request["target_bbox"], before_size, "target_bbox")
    automatic = "anchor_bbox" not in request
    if automatic and prepared_anchor is None:
        prepared_anchor = _automatic_anchor(action, target_box, before_raw, after_raw)
    anchor_box = _box(prepared_anchor if automatic else request["anchor_bbox"], before_size, "anchor_bbox")
    _distinct_target_anchor(target_box, anchor_box)
    check = None
    if "after_bbox" in request:
        box = _box(request["after_bbox"], after_size, "after_bbox")
        check = validate_image_check({"contract_version": "workflow_image_check.v1",
            "reference_sha256": event["after"]["sha256"], "reference_size": after_size,
            "template_bbox": box, "search_roi": box, "threshold": .95})
        _pixels(after_raw, check)
    candidate_key = [session.name, identity, receipt_sha, target_box, anchor_box, request.get("after_bbox"), action]
    if automatic:
        candidate_key.append("automatic_visual_context.v1")
    if "projection_version" in event:
        candidate_key.append({"source_projection": event["projection_version"]})
    candidate_sha = content_hash(candidate_key)
    interface_key = "function-" + candidate_sha[:40]
    annotation = {"event_id": identity, "event_sha256": content_hash(event), "verdict": "uncertain",
        "reviewer": "function_memory_authoring", "reason": "Image source identity only; function review and trial remain required.",
        **{view: {"interface_key": interface_key, "state_key": view, "frame_sha256": event[view]["sha256"],
                  "meaning": "Original " + view + " image for draft function-memory candidate."} for view in ("before", "after")}}
    record = {"contract_version": "instant_learning_review_v1", "learning_id": source_id,
              "review": validate_event_review(event, annotation), "frame_bytes_verified_at_ingestion": True}
    record["review_sha256"] = content_hash(record)
    source = source_factory(record)
    regions = [{"region_id": name, "bbox": box, "name": name, "kind": "control" if name == "target" else "image",
                "meaning": "Draft " + name + " template candidate.", "recognition_text": ""}
               for name, box in (("target", target_box), ("anchor", anchor_box))]
    if automatic:
        regions[1]["meaning"] = "Context selected automatically from the original before and after screenshots."
    with MemoryWorkspace(library_root) as library:
        before = library.import_observation(source, source_id, identity, "before", regions=regions)
        if before["content"]["regions"] != regions:
            raise ValueError("function_memory_candidate_content_changed")
        after = library.import_observation(source, source_id, identity, "after")
        # Return pinned content snapshots, independent of first-import notices.
        before = library.load_interface_content(before["interface_id"], before["version_id"])
        after = library.load_interface_content(after["interface_id"], after["version_id"])
        templates = {name: library.save_control_template({"action": "save", "interface_id": before["interface_id"],
            "version_id": before["version_id"], "region_id": name, "padding": 0, "radius": 80})
            for name in ("target", "anchor")}
        scope = {"task_id": "memory-local", "interface_key": interface_key, "state_key": "before",
                 "application": deepcopy(application),
                 "anchors": [{"kind": "template", "template_id": templates["anchor"]["template_id"]}]}
        strategies = [{"kind": "template", "template_id": templates["target"]["template_id"]}]
        body = {"contract_version": "target_recipe.v1", "interface_id": before["interface_id"],
                "interface_version_id": before["version_id"], "scope": scope, "strategies": strategies,
                "action_semantics_sha256": action_semantics_sha256(action, scope=scope, strategies=strategies),
                "evidence_refs": [{"kind": "interface_content", "content_sha256": before["content_sha256"],
                                   "source_image_sha256": event["before"]["sha256"]}]}
        recipe = save_target_recipe(library, {**body, "recipe_id": "target-recipe-" + sha256(canonical_json_bytes(body)).hexdigest()})
    reference = {"recipe_id": recipe["recipe_id"], "interface_key": interface_key, "state_key": "before"}
    rule = {"kind": "agent_judgment", **({"image_check": check} if check else {})}
    return {"schema_version": "function_memory_step_candidate.v1", "status": "draft", "review_required": True,
        "input_executed": False, "application": deepcopy(application), "parameters": parameters,
        "step": {"step_id": "step-" + candidate_sha[:16], "action": {**action, "target_memory": reference}, "verification": rule},
        "source": {**source_details,
                   **({"automatic_anchor_bbox": deepcopy(anchor_box)} if automatic else {}),
                   "window_identity": source_window_identity,
                   "task_effect_verified": None, "annotation_verdict": "uncertain"},
        "before": before, "after": after, "templates": templates,
        "unresolved_items": [] if check else ["completion_condition_required"]}


__all__ = ["inspect_runtime_step", "propose_step"]
