"""Offline edits of receipt-backed v1 image recipes, using archived PNGs only.

The caller supplies a catalog-pinned definition. Proposals persist new interface
content/template/recipe assets, but never save, review or enable a catalog entry.
Preview results describe the selected original images, not a live trial.
"""
from copy import deepcopy
from hashlib import sha256
from io import BytesIO
from math import isfinite

from PIL import Image

from app.core.json_snapshot import read_json_snapshot
from app.core.artifact_paths import read_artifact_bytes
from app.desktop_review.external_mapping import canonical_json_bytes
from app.desktop_review.workspace import DesktopReviewError, _write_immutable
from app.learning_memory.content_source import descriptor_path
from app.learning_memory.image_verification import _pixels, match_image_check, validate_image_check
from app.learning_memory.target_recipe import action_semantics_sha256, load_target_recipe, save_target_recipe
from app.learning_memory.target_resolution import resolve_target_recipe
from app.learning_memory.target_read import target_read_scope
from app.learning_memory.templates import _root as template_root, match_template_frame
from app.learning_memory.workspace import MemoryWorkspace
from .authoring import _box, _distinct_target_anchor
from .catalog import _definition


def _frame(library, digest, size=None):
    path = library._artifact_file("desktop-review/evidence-objects/" + digest + ".png", "原存档图")
    raw = read_artifact_bytes(path)
    if sha256(raw).hexdigest() != digest:
        raise ValueError("function_memory_edit_original_image_changed")
    with Image.open(BytesIO(raw)) as image:
        if image.format != "PNG" or size is not None and list(image.size) != size:
            raise ValueError("function_memory_edit_original_image_invalid")
        width, height = image.size
    return {"image_path": str(path), "sha256": digest, "width": width, "height": height}, raw


def _action_binding(action, event):
    hints = event["action_hints"]
    if event.get("kind") == "manual_demonstration":
        from app.learning_memory.receipt_adapter import content_hash
        original = event.get("original_demonstration") or {}
        from .demonstration import validate_demonstration_action, validate_observed_click
        observed = original.get("source") == "observed_input"
        try:
            physical = validate_observed_click(original) if observed else validate_demonstration_action(original)
        except (ValueError, KeyError, TypeError):
            physical = {}
        valid = (event.get("contract_version") == "function_demonstration_event.v1"
            and event.get("source") == original.get("source")
            and content_hash(original) == event.get("receipt_sha256")
            and ((observed and event.get("dispatch_attempted") is False and event.get("action_executed") is None)
                 or (original.get("source") == "manual_click" and original.get("status") == "recorded"
                     and original.get("action_executed") is True and original.get("observation_settled") is True
                     and original.get("gaps") == [] and original.get("dispatch_attempted") is True
                     and original.get("error") is None))
            and action["kind"] == hints.get("kind") == "click"
            and action["goal"] == hints.get("goal")
            and physical.get("kind") == "click"
            and action.get("click_kind", "single") == hints.get("click_kind") == physical.get("click_kind"))
    elif action["kind"] == "click":
        valid = (event["kind"] == "step" and event["operation"] == "execute_recognition_plan"
            and action["goal"] == hints.get("goal")
            and action.get("click_kind", "single") == hints.get("click_kind", "single"))
    elif action["kind"] == "input_sequence":
        valid = (event["kind"] == "input_sequence" and action["field_goal"] == hints.get("field_goal")
            and action["clear_existing"] == hints.get("clear_existing", True)
            and action["submit_search"] == hints.get("submit_search"))
    else:
        valid = False
    if not valid:
        raise ValueError("function_memory_edit_original_action_mismatch")


def _context(library, definition, step_id):
    definition = _definition(definition)
    matches = [step for step in definition["plan"]["steps"] if step["step_id"] == step_id]
    if len(matches) != 1:
        raise ValueError("function_memory_edit_step_not_found")
    step = matches[0]
    reference = step["action"].get("target_memory")
    if reference is None:
        raise ValueError("function_memory_edit_image_recipe_required")
    try:
        recipe = load_target_recipe(library, reference)
    except DesktopReviewError as error:
        raise ValueError("function_memory_edit_archived_source_invalid") from error
    anchors = recipe["scope"].get("anchors", [])
    if (recipe["contract_version"] != "target_recipe.v1" or len(recipe["strategies"]) != 1
            or recipe["strategies"][0]["kind"] != "template" or len(anchors) != 1
            or anchors[0]["kind"] != "template"):
        raise ValueError("function_memory_edit_single_image_target_anchor_required")
    if recipe["scope"].get("application") != definition["application"]:
        raise ValueError("function_memory_edit_application_mismatch")
    if action_semantics_sha256(step["action"], scope=recipe["scope"], strategies=recipe["strategies"]) != recipe["action_semantics_sha256"]:
        raise ValueError("function_memory_edit_action_binding_mismatch")
    before = library.load_interface_content(recipe["interface_id"], recipe["interface_version_id"])
    source = before["source"]
    if source["view"] != "before":
        raise ValueError("function_memory_edit_original_before_required")
    descriptor = read_json_snapshot(library._artifact_file(descriptor_path(source), "原存档来源"))
    event = descriptor["event"]
    _action_binding(step["action"], event)
    for view in ("before", "after"):
        application = event[view].get("application")
        if application is not None and application != definition["application"]:
            raise ValueError("function_memory_edit_application_mismatch")
    before_frame, before_raw = _frame(library, source["screenshot_sha256"])
    templates = {name: library.load_control_template_evidence(locator["template_id"])
        for name, locator in (("target", recipe["strategies"][0]), ("anchor", anchors[0]))}
    boxes, padding = {}, {}
    for name, template in templates.items():
        score, radius = template["min_score"], template["radius"]
        if (type(score) is not float or not isfinite(score) or not .5 <= score <= 1
                or type(radius) is not int or not 0 <= radius <= 512):
            raise ValueError("function_memory_edit_template_settings_invalid")
        x, y, _, _ = template["crop_bbox"]
        ox, oy, width, height = template["target_offset"]
        boxes[name] = _box([x + ox, y + oy, width, height],
            [before_frame["width"], before_frame["height"]], name + "_bbox")
        padding[name] = _recorded_padding(template, boxes[name])
    if templates["target"]["region_id"] == templates["anchor"]["region_id"]:
        raise ValueError("function_memory_edit_distinct_target_anchor_required")
    check = step["verification"].get("image_check")
    auxiliary = definition.get("presentation", {}).get("step_evidence", {}).get(step_id)
    if auxiliary is not None:
        check = auxiliary["after_image_check"]
    after_frame = after_raw = None
    if check is not None:
        check = validate_image_check(check)
        if check["reference_sha256"] != event["after"].get("sha256"):
            raise ValueError("function_memory_edit_original_after_mismatch")
        after_frame, after_raw = _frame(library, check["reference_sha256"], check["reference_size"])
        _pixels(after_raw, check)
    completion = definition["plan"]["completion"]
    shared = completion["step_id"] == step_id and completion["verification"] == step["verification"]
    return {"definition": definition, "step": step, "recipe": recipe, "before": before,
        "before_frame": before_frame, "before_raw": before_raw, "after_frame": after_frame,
        "after_raw": after_raw, "templates": templates, "boxes": boxes, "padding": padding,
        "event": event, "check": check,
        "after_evidence_only": auxiliary is not None,
        "completion_linked": shared}


def _source_refs(context):
    recipe = context["recipe"]
    return {"target_memory": deepcopy(context["step"]["action"]["target_memory"]),
        "interface_id": recipe["interface_id"], "version_id": recipe["interface_version_id"],
        "content_sha256": context["before"]["content_sha256"],
        "source": deepcopy(context["before"]["source"]),
        "before_sha256": context["before_frame"]["sha256"],
        "after_sha256": context["after_frame"]["sha256"] if context["after_frame"] else None}


def read_step_edit_context(library_root, definition, step_id):
    """Read a pinned step and archived image bindings without saving assets."""
    with MemoryWorkspace(library_root) as library:
        context = _context(library, definition, step_id)
        return {"schema_version": "function_memory_step_edit_context.v1", "status": "ok",
            "input_executed": False, "step_id": step_id, "source_refs": _source_refs(context),
            "before": deepcopy(context["before_frame"]), "after": deepcopy(context["after_frame"]),
            "target_bbox": context["boxes"]["target"], "anchor_bbox": context["boxes"]["anchor"],
            "after_bbox": deepcopy(context["check"]["template_bbox"]) if context["check"] else None,
            "image_check": deepcopy(context["check"]), "completion_linked": context["completion_linked"],
            "after_evidence_only": context["after_evidence_only"],
            "templates": deepcopy(context["templates"]), "preview_scope": "original_archived_images"}


def _texture(raw, frame, box, name):
    try:
        _pixels(raw, {"reference_sha256": frame["sha256"],
            "reference_size": [frame["width"], frame["height"]], "template_bbox": box})
    except ValueError as error:
        if str(error) != "workflow_image_template_low_texture":
            raise
        raise ValueError("function_memory_edit_" + name + "_low_texture") from error


def _padded_box(box, padding, size):
    x, y, width, height = box
    left, top = max(0, x - padding), max(0, y - padding)
    return [left, top, min(size[0], x + width + padding) - left,
            min(size[1], y + height + padding) - top]


def _recorded_padding(template, box):
    """Recover visible padding, without inventing the amount clipped offscreen.

    Template v1 stores the crop and offset, not the requested padding. Use the
    smallest padding that reproduces those recorded pixels. At image boundaries
    a larger original request is indistinguishable and cannot be recovered.
    """
    x, y, width, height = template["crop_bbox"]
    ox, oy, tw, th = template["target_offset"]
    margins = [ox, oy, width - ox - tw, height - oy - th]
    if any(type(value) is not int or not 0 <= value <= 32 for value in margins):
        raise ValueError("function_memory_edit_template_padding_invalid")
    padding = max(margins)
    size = template["viewport_size"]
    if _padded_box(box, padding, [size["width"], size["height"]]) != [x, y, width, height]:
        raise ValueError("function_memory_edit_template_padding_invalid")
    return padding


def _template_descriptor(template):
    return {key: deepcopy(value) for key, value in template.items()
        if key not in {"template_id", "input_executed", "image_path"}}


def _save_template_descriptor(library, value):
    identity = "template-" + sha256(canonical_json_bytes(value)).hexdigest()
    _write_immutable(template_root(library) / (identity + ".json"), canonical_json_bytes(value) + b"\n")
    return {"template_id": identity, **value, "input_executed": False}


def _rebind_template(library, content, original):
    # A recipe pins one content version for all locators. Keep the unedited
    # locator's exact PNG/crop/offset/settings while rebinding only its version.
    value = _template_descriptor(original)
    value.update(interface_id=content["interface_id"], version_id=content["version_id"],
                 content_sha256=content["content_sha256"])
    return _save_template_descriptor(library, value)


def _save_template(library, content, original, padding):
    template = library.save_control_template({"action": "save", "interface_id": content["interface_id"],
        "version_id": content["version_id"], "region_id": original["region_id"],
        "padding": padding, "radius": original["radius"]})
    # save_control_template's default is .92. Keep a stricter original threshold
    # in a new immutable descriptor rather than relaxing it through that default.
    if template["min_score"] != original["min_score"]:
        value = _template_descriptor(template)
        value["min_score"] = original["min_score"]
        template = _save_template_descriptor(library, value)
    return template


def _archived_resolution(library, context, reference, action):
    """Run the real resolver with archived identity, never a fabricated capture."""
    from pathlib import PureWindowsPath
    from app.agent.native_identity import validate_native_identity_fact
    from app.execution.task_plan_contract import validate_task_plan_target
    original = context["event"]["before"]
    identity, application = original.get("window_identity"), original.get("application")
    native = context["event"].get("target_before")
    fact = (validate_native_identity_fact(native, target_window_handle=native.get("target_window_handle"))
            if type(native) is dict else None)
    if identity is None and fact is not None:
        identity = {"handle": fact["target_window_handle"], "process_id": fact["process_id"],
                    "process_create_time": fact["process_create_time"]}
    if application is None and fact is not None:
        application = {"executable_name": PureWindowsPath(fact["executable_path"]).name.casefold()}
    try:
        if type(identity) is dict:
            identity = {"handle": identity.get("handle", identity.get("target_window_handle")),
                "process_id": identity.get("process_id"), "process_create_time": identity.get("process_create_time")}
        identity = validate_task_plan_target(identity)
    except ValueError:
        identity = None
    capture_id = original.get("capture_id")
    if type(capture_id) is not str or not capture_id or identity is None or application is None:
        result = {"status": "unavailable", "reason": "archived_capture_identity_missing",
            "candidate": None, "context_verified": False}
    else:
        frame = {**deepcopy(original), **context["before_frame"], "window_identity": identity,
            "application": application, "image_size": {"width": context["before_frame"]["width"],
                                                        "height": context["before_frame"]["height"]}}
        result = resolve_target_recipe(library, reference, frame=frame, observations={}, bindings={"action": action})
    # The resolver's current-capture fields describe its supplied frame. These
    # supplied pixels are historical, so never expose them as live readiness.
    result["archived_context_verified"] = result.pop("context_verified")
    result.update(context_verified=False, scope="original_archived_images", input_executed=False,
                  can_authorize_input=False)
    if result["candidate"] is not None:
        result["candidate"]["freshness"] = "recorded_capture_requires_live_recheck"
    return result


def propose_step_edit(library_root, definition, step_id, *, target_bbox, anchor_bbox, after_bbox=None):
    """Persist image assets and return an unreviewed definition, never input.

    Omitted/None after_bbox preserves verification verbatim. A supplied box can
    only reframe the existing step check's original after PNG at its unchanged
    threshold. Equal final-step completion follows that edit; independent goal
    conditions remain unchanged. After-only edits retain the pinned front-image
    recipe without advancing the interface head or writing template assets.
    """
    with MemoryWorkspace(library_root) as library:
        context = _context(library, definition, step_id)
        source_refs = _source_refs(context)
        before_frame = context["before_frame"]
        size = [before_frame["width"], before_frame["height"]]
        boxes = {"target": _box(target_bbox, size, "target_bbox"),
                 "anchor": _box(anchor_bbox, size, "anchor_bbox")}
        _distinct_target_anchor(boxes["target"], boxes["anchor"])
        changed = {name for name, box in boxes.items() if box != context["boxes"][name]}
        for name, box in boxes.items():
            if name in changed:
                _texture(context["before_raw"], before_frame,
                    _padded_box(box, context["padding"][name], size), name)
        check = deepcopy(context["check"])
        if after_bbox is not None:
            if check is None:
                raise ValueError("function_memory_edit_existing_after_check_required")
            box = _box(after_bbox, check["reference_size"], "after_bbox")
            check = validate_image_check({**check, "template_bbox": box, "search_roi": box})
            _pixels(context["after_raw"], check)
        if boxes == context["boxes"] and check == context["check"]:
            raise ValueError("function_memory_edit_no_changes")
        templates = {name: {"template_id": original["template_id"], **_template_descriptor(original),
                            "input_executed": False} for name, original in context["templates"].items()}
        recipe = deepcopy(context["recipe"])
        if changed:
            before = context["before"]
            head = library.load_interface_content(before["interface_id"])
            if head["source"] != before["source"]:
                raise ValueError("function_memory_edit_source_head_changed")
            regions = deepcopy(head["content"]["regions"])
            for name, box in boxes.items():
                rows = [row for row in regions if row["region_id"] == context["templates"][name]["region_id"]]
                if len(rows) != 1:
                    raise ValueError("function_memory_edit_source_region_missing")
                rows[0]["bbox"] = box
            content = head
            if regions != head["content"]["regions"]:
                key = "function-edit-" + sha256(canonical_json_bytes([head["content_sha256"], regions])).hexdigest()
                content = library.save_interface_content(head["interface_id"], head["revision"],
                    head["content_sha256"], {"regions": regions}, key)
            templates = {name: (_save_template(library, content, original, context["padding"][name])
                if name in changed else _rebind_template(library, content, original))
                for name, original in context["templates"].items()}
            recipe.pop("recipe_id")
            recipe["interface_version_id"] = content["version_id"]
            recipe["scope"]["anchors"] = [{"kind": "template", "template_id": templates["anchor"]["template_id"]}]
            recipe["strategies"] = [{"kind": "template", "template_id": templates["target"]["template_id"]}]
            recipe["evidence_refs"][0]["content_sha256"] = content["content_sha256"]
            recipe["action_semantics_sha256"] = action_semantics_sha256(context["step"]["action"],
                scope=recipe["scope"], strategies=recipe["strategies"])
            recipe["recipe_id"] = "target-recipe-" + sha256(canonical_json_bytes(recipe)).hexdigest()
            save_target_recipe(library, recipe)
        reference = {"recipe_id": recipe["recipe_id"], "interface_key": recipe["scope"]["interface_key"],
            "state_key": recipe["scope"]["state_key"]}
        # Reopen through the same production evidence validator used by execution.
        load_target_recipe(library, reference)
        edited = context["definition"]
        context["step"]["action"]["target_memory"] = reference
        if after_bbox is not None:
            if context["after_evidence_only"]:
                edited["presentation"]["step_evidence"][step_id]["after_image_check"] = check
            else:
                context["step"]["verification"]["image_check"] = check
                if context["completion_linked"]:
                    edited["plan"]["completion"]["verification"] = deepcopy(context["step"]["verification"])
        edited = _definition(edited)
    # All mutations above stay in one transaction. Preview matching can take
    # seconds (including optional OCR), so it uses a detached authenticated read.
    with target_read_scope(library_root, reference) as library:
        request = {"interface_key": reference["interface_key"], "state_key": reference["state_key"],
            "frame_sha256": before_frame["sha256"]}
        preview = {name: match_template_frame(library, {**request, "template_id": template["template_id"]},
            library._artifact_file("desktop-review/evidence-objects/" + before_frame["sha256"] + ".png", "原前图"),
            {**before_frame, "image_path": before_frame["image_path"]}) for name, template in templates.items()}
        resolution = _archived_resolution(library, context, reference, context["step"]["action"])
        if check is not None:
            frame = context["after_frame"]
            preview["after"] = match_image_check(check, context["after_raw"], {**frame,
                "image_size": {"width": frame["width"], "height": frame["height"]},
                "window_rect": [0, 0, frame["width"], frame["height"]]}, current_raw=context["after_raw"])
        return {"schema_version": "function_memory_step_edit_candidate.v1", "status": "draft",
            "review_required": True, "input_executed": False, "assets_persisted": bool(changed),
            "definition": edited, "source_refs": source_refs, "templates": templates,
            "completion_linked": context["completion_linked"],
            "after_edit": "reframed" if after_bbox is not None else "preserved",
            "preview": {"scope": "original_archived_images", "live_trial": False,
                "can_authorize_input": False, "results": preview, "target_resolution": resolution}}


__all__ = ["read_step_edit_context", "propose_step_edit"]
