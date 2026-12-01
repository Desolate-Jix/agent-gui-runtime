"""Real archived candidates, immutable revisions and image-only offline edits."""
from copy import deepcopy
from hashlib import sha256

from PIL import Image
import pytest

from app.core.json_snapshot import write_json_snapshot
from app.desktop_review.external_mapping import canonical_json_bytes
from app.function_memory.authoring import propose_step
from app.function_memory.catalog import FunctionMemoryCatalog
from app.function_memory.image_editor import propose_step_edit, read_step_edit_context
from app.learning_memory.image_verification import load_reference_image
from app.learning_memory.target_recipe import load_target_recipe, save_target_recipe
from app.learning_memory.target_resolution import resolve_target_recipe
from app.learning_memory.workspace import MemoryWorkspace
from tests.test_function_memory_authoring import original
from tests.test_function_memory_capability_contract import definition as capability_definition


def _save_original(original, *, version="function_memory.v2", after=True):
    session, root, _, _, _, request = original
    request = deepcopy(request)
    if not after:
        request.pop("after_bbox")
    candidate = propose_step(session, root, request)
    verification = deepcopy(candidate["step"]["verification"])
    if not after:
        verification = {"kind": "agent_judgment", "decision_condition": "The requested record is visible."}
    definition = {"schema_version": version, "memory_id": "open-record", "title": "Open record",
        "application": candidate["application"], "parameters": candidate["parameters"],
        "plan": {"schema_version": "task_plan.v3", "title": "Open record", "goal": "The record is visible.",
            "steps": [candidate["step"]], "completion": {"step_id": candidate["step"]["step_id"],
            "verification": verification}}}
    if version == "function_memory.v2":
        definition["function_contract"] = capability_definition()["function_contract"]
    catalog = FunctionMemoryCatalog(root / "function-memory")
    return catalog, catalog.save(definition), candidate


def _files(root):
    return {path.relative_to(root).as_posix(): path.read_bytes() for path in root.rglob("*") if path.is_file()}


def _edit(root, entry, **kwargs):
    return propose_step_edit(root, entry["definition"], entry["definition"]["plan"]["steps"][0]["step_id"],
        target_bbox=kwargs.pop("target_bbox", [11, 13, 18, 13]),
        anchor_bbox=kwargs.pop("anchor_bbox", [3, 3, 12, 7]), **kwargs)


@pytest.mark.parametrize("version", ["function_memory.v1", "function_memory.v2"])
def test_real_candidate_edit_save_reopen_compile_preserves_enabled_history_and_original_images(original, version):
    session, root, receipt, _, _, request = original
    catalog, entry, candidate = _save_original(original, version=version)
    catalog.review(entry["memory_id"], entry["revision_sha256"], reviewer_kind="user", reviewer_id="owner", reason="Check original.")
    context = {"selection_summary": "Current task data prepared."} if version.endswith("v2") else None
    old_plan = catalog.compile(entry["memory_id"], entry["revision_sha256"], {}, prepared_context=context)
    catalog.enable(entry["memory_id"], entry["revision_sha256"], validation_run_id="offline-fixture-trial", validate_run=lambda _: old_plan)
    old_files, session_files = _files(root), _files(session)
    old_definition = deepcopy(entry["definition"])
    result = _edit(root, entry, after_bbox=[31, 21, 14, 10])
    assert result["status"] == "draft" and result["review_required"] and result["assets_persisted"]
    assert result["input_executed"] is False
    assert result["preview"]["scope"] == "original_archived_images"
    assert result["preview"]["live_trial"] is False and result["preview"]["can_authorize_input"] is False
    assert result["preview"]["results"]["target"]["status"] == "matched"
    assert result["preview"]["results"]["anchor"]["status"] == "matched"
    assert result["preview"]["results"]["after"]["matched"] is True
    assert result["source_refs"]["target_memory"] == candidate["step"]["action"]["target_memory"]
    assert entry["definition"] == old_definition
    assert catalog.get(entry["memory_id"])["revision_sha256"] == entry["revision_sha256"]
    for path, data in old_files.items():
        if not path.endswith("/current.json"):
            assert (root / path).read_bytes() == data, path
    assert _files(session) == session_files
    changed = result["definition"]
    assert changed.get("function_contract") == old_definition.get("function_contract")
    step = changed["plan"]["steps"][0]
    assert step["verification"]["image_check"]["threshold"] == .95
    assert changed["plan"]["completion"]["verification"] == step["verification"]
    saved = catalog.save(changed, parent_revision_sha256=entry["revision_sha256"])
    assert saved["status"] == "draft" and saved["review"] is None and saved["validation_run_id"] is None
    assert saved["enabled_revision_sha256"] == entry["revision_sha256"]
    with pytest.raises(ValueError, match="review_required"):
        catalog.compile(entry["memory_id"], saved["revision_sha256"], {}, prepared_context=context)
    assert catalog.compile(entry["memory_id"], entry["revision_sha256"], {}, mode="reuse", prepared_context=context)
    catalog.review(entry["memory_id"], saved["revision_sha256"], reviewer_kind="user", reviewer_id="owner", reason="Check edited frames.")
    reopened = FunctionMemoryCatalog(root / "function-memory")
    compiled = reopened.compile(entry["memory_id"], saved["revision_sha256"], {}, prepared_context=context)
    with MemoryWorkspace(root) as library:
        new_recipe = load_target_recipe(library, compiled["steps"][0]["action"]["target_memory"])
        assert new_recipe["contract_version"] == "target_recipe.v1"
        assert new_recipe["recipe_id"] != candidate["step"]["action"]["target_memory"]["recipe_id"]
        assert new_recipe["strategies"][0]["kind"] == new_recipe["scope"]["anchors"][0]["kind"] == "template"
        old_recipe = load_target_recipe(library, candidate["step"]["action"]["target_memory"])
        assert old_recipe["interface_version_id"] != new_recipe["interface_version_id"]
        assert library.load_interface_content(old_recipe["interface_id"], old_recipe["interface_version_id"])["version_id"] == candidate["before"]["version_id"]
        assert load_reference_image(library, compiled["steps"][0]["verification"]["image_check"])
    assert receipt.read_bytes() == session_files["responses/input-one.json"]


def test_context_is_read_only_and_does_not_need_original_receipt_or_capture_files(original):
    session, root, _, _, _, request = original
    catalog, entry, candidate = _save_original(original)
    # Remove only these disposable synthetic fixture files: library archives are
    # the durable source; receipts/session PNGs are deliberately unavailable.
    for path in session.rglob("*"):
        if path.is_file():
            path.unlink()
    before = _files(root)
    step_id = candidate["step"]["step_id"]
    context = read_step_edit_context(root, catalog.get(entry["memory_id"])["definition"], step_id)
    assert _files(root) == before
    assert context["target_bbox"] == request["target_bbox"]
    assert context["anchor_bbox"] == request["anchor_bbox"]
    assert context["after_bbox"] == request["after_bbox"] and context["completion_linked"] is True
    assert context["before"]["sha256"] == candidate["before"]["source"]["screenshot_sha256"]
    assert context["input_executed"] is False
    assert _edit(root, entry)["after_edit"] == "preserved"
    assert not list(session.rglob("*.json"))


@pytest.mark.parametrize("completion", ["linked", "independent_image", "independent_condition", "other_step"])
def test_omitted_after_is_preserved_and_explicit_after_only_updates_linked_completion(original, completion):
    _, root, _, _, _, _ = original
    catalog, entry, candidate = _save_original(original)
    definition = entry["definition"]
    if completion == "independent_image":
        definition["plan"]["completion"]["verification"]["image_check"].update(
            template_bbox=[40, 30, 10, 8], search_roi=[40, 30, 10, 8], threshold=.98)
    elif completion == "independent_condition":
        definition["plan"]["completion"]["verification"] = {"kind": "agent_judgment", "decision_condition": "Agent confirms final state."}
    elif completion == "other_step":
        final = deepcopy(definition["plan"]["steps"][0])
        final["step_id"] = "last-step"
        definition["plan"]["steps"].append(final)
        definition["plan"]["completion"]["step_id"] = final["step_id"]
    old = deepcopy(definition)
    entry["definition"] = definition
    unchanged = _edit(root, entry)["definition"]
    assert unchanged["plan"]["steps"][0]["verification"] == old["plan"]["steps"][0]["verification"]
    assert unchanged["plan"]["completion"] == old["plan"]["completion"]
    result = _edit(root, entry, after_bbox=[32, 22, 12, 8])
    edited = result["definition"]
    assert result["completion_linked"] is (completion == "linked")
    if completion == "linked":
        assert edited["plan"]["completion"]["verification"] == edited["plan"]["steps"][0]["verification"]
    else:
        assert edited["plan"]["completion"] == old["plan"]["completion"]
    assert edited.get("function_contract") == old.get("function_contract")


@pytest.mark.parametrize("field,box", [("target_bbox", [-1, 2, 10, 8]), ("anchor_bbox", [70, 50, 20, 20]),
    ("after_bbox", [30, 50, 10, 20]), ("target_bbox", [True, 2, 10, 8]), ("anchor_bbox", [0, 0, 0, 4])])
def test_invalid_regions_are_rejected_before_asset_creation(original, field, box):
    _, root, _, _, _, _ = original
    _, entry, _ = _save_original(original)
    files = _files(root)
    with pytest.raises(ValueError, match="bbox_invalid"):
        _edit(root, entry, **{field: box})
    assert _files(root) == files


@pytest.mark.parametrize("field", ["target_bbox", "anchor_bbox", "after_bbox"])
def test_flat_regions_cannot_become_image_templates(original, field):
    session, root, receipt, response, frames, _ = original
    view = "after" if field == "after_bbox" else "before"
    path = session / "captures" / (view + ".png")
    with Image.open(path) as image:
        image.paste((220, 220, 220), (50, 40, 65, 55))
        image.save(path)
    digest = sha256(path.read_bytes()).hexdigest()
    frame = response["result"]["capture"] if view == "before" else response["result"]["observation"]["capture"]
    frame["sha256"] = digest
    if view == "after":
        response["observation"]["sha256"] = digest
    write_json_snapshot(receipt, response)
    _, entry, _ = _save_original(original)
    files = _files(root)
    with pytest.raises(ValueError, match="low_texture"):
        _edit(root, entry, **{field: [50, 40, 15, 15]})
    assert _files(root) == files


@pytest.mark.parametrize("view", ["before", "after"])
def test_changed_archived_images_reject_edit_without_touching_catalog(original, view):
    _, root, _, _, _, _ = original
    catalog, entry, candidate = _save_original(original)
    digest = candidate[view]["source"]["screenshot_sha256"]
    (root / "desktop-review" / "evidence-objects" / (digest + ".png")).write_bytes(b"changed")
    files = _files(root)
    with pytest.raises(ValueError):
        _edit(root, entry)
    assert _files(root) == files
    assert catalog.get(entry["memory_id"])["definition"] == entry["definition"]


@pytest.mark.parametrize("change", ["application", "goal", "click_kind", "after_reference", "missing_step"])
def test_wrong_application_action_or_after_binding_cannot_be_laundered_by_edit(original, change):
    _, root, _, _, _, _ = original
    _, entry, candidate = _save_original(original)
    definition = entry["definition"]
    step = definition["plan"]["steps"][0]
    if change == "application":
        definition["application"] = {"executable_name": "Other.exe"}
    elif change == "goal":
        step["action"]["goal"] = "Delete record"
    elif change == "click_kind":
        step["action"]["click_kind"] = "double"
    elif change == "after_reference":
        step["verification"]["image_check"]["reference_sha256"] = candidate["before"]["source"]["screenshot_sha256"]
    files = _files(root)
    with pytest.raises(ValueError):
        if change == "missing_step":
            read_step_edit_context(root, definition, "unknown-step")
        else:
            _edit(root, entry)
    assert _files(root) == files


def test_after_requires_existing_check_and_thresholds_cannot_be_supplied(original):
    _, root, _, _, _, _ = original
    _, entry, _ = _save_original(original, after=False)
    assert _edit(root, entry)["definition"]["plan"]["steps"][0]["verification"] == {"kind": "agent_judgment"}
    files = _files(root)
    with pytest.raises(ValueError, match="existing_after_check_required"):
        _edit(root, entry, after_bbox=[30, 20, 16, 12])
    with pytest.raises(TypeError):
        _edit(root, entry, threshold=.5)
    assert _files(root) == files


def test_stricter_existing_template_threshold_and_radius_survive_edit(original):
    _, root, _, _, _, _ = original
    _, entry, candidate = _save_original(original)
    with MemoryWorkspace(root) as library:
        recipe = load_target_recipe(library, candidate["step"]["action"]["target_memory"])
        from app.desktop_review.workspace import _write_immutable
        for locator in [recipe["strategies"][0], recipe["scope"]["anchors"][0]]:
            template = library.load_control_template_evidence(locator["template_id"])
            value = {key: value for key, value in template.items() if key not in {"template_id", "image_path"}}
            value.update(min_score=.98, radius=13)
            identity = "template-" + sha256(canonical_json_bytes(value)).hexdigest()
            _write_immutable(root / "desktop-review" / "control-templates" / (identity + ".json"), canonical_json_bytes(value))
            locator["template_id"] = identity
        from app.learning_memory.target_recipe import action_semantics_sha256
        recipe.pop("recipe_id")
        recipe["action_semantics_sha256"] = action_semantics_sha256(candidate["step"]["action"], scope=recipe["scope"], strategies=recipe["strategies"])
        recipe["recipe_id"] = "target-recipe-" + sha256(canonical_json_bytes(recipe)).hexdigest()
        save_target_recipe(library, recipe)
    entry["definition"]["plan"]["steps"][0]["action"]["target_memory"]["recipe_id"] = recipe["recipe_id"]
    result = _edit(root, entry)
    assert all(template["min_score"] == .98 and template["radius"] == 13 for template in result["templates"].values())
    assert all(row["status"] == "matched" for key, row in result["preview"]["results"].items() if key != "after")


def test_noop_on_enabled_revision_is_rejected_without_assets_or_fake_draft(original):
    _, root, _, _, _, request = original
    catalog, entry, candidate = _save_original(original)
    catalog.review(entry["memory_id"], entry["revision_sha256"], reviewer_kind="user", reviewer_id="owner", reason="Original reviewed.")
    plan = catalog.compile(entry["memory_id"], entry["revision_sha256"], {}, prepared_context={"selection_summary": "Current selection."})
    catalog.enable(entry["memory_id"], entry["revision_sha256"], validation_run_id="offline-fixture-trial", validate_run=lambda _: plan)
    files = _files(root)
    with pytest.raises(ValueError, match="edit_no_changes"):
        _edit(root, entry, target_bbox=request["target_bbox"], anchor_bbox=request["anchor_bbox"])
    assert _files(root) == files
    assert catalog.get(entry["memory_id"])["status"] == "enabled"


def test_edited_revision_can_be_opened_and_edited_again_without_losing_original_provenance(original):
    _, root, _, _, _, _ = original
    catalog, entry, candidate = _save_original(original)
    first = _edit(root, entry, after_bbox=[31, 21, 14, 10])
    saved = catalog.save(first["definition"], parent_revision_sha256=entry["revision_sha256"])
    context = read_step_edit_context(root, catalog.get(saved["memory_id"], saved["revision_sha256"])["definition"], candidate["step"]["step_id"])
    assert context["target_bbox"] == [11, 13, 18, 13]
    assert context["anchor_bbox"] == [3, 3, 12, 7]
    assert context["after_bbox"] == [31, 21, 14, 10]
    second = _edit(root, saved, target_bbox=[12, 14, 16, 11])
    assert second["source_refs"]["source"] == first["source_refs"]["source"]
    assert second["definition"]["plan"]["steps"][0]["verification"] == first["definition"]["plan"]["steps"][0]["verification"]


def test_preview_reports_original_image_ambiguity_without_passing_trial_or_enabling(original):
    session, root, receipt, response, _, _ = original
    path = session / "captures" / "before.png"
    with Image.open(path) as image:
        # Two separate identical textured targets within the recorded radius.
        copy = image.crop((11, 13, 29, 26))
        image.paste(copy, (50, 13))
        image.save(path)
    response["result"]["capture"]["sha256"] = sha256(path.read_bytes()).hexdigest()
    write_json_snapshot(receipt, response)
    catalog, entry, _ = _save_original(original)
    result = _edit(root, entry)
    assert result["preview"]["results"]["target"]["status"] == "ambiguous"
    assert result["preview"]["results"]["target"]["candidate"] is None
    assert result["status"] == "draft" and result["review_required"] is True
    assert result["preview"]["can_authorize_input"] is False
    assert catalog.get(entry["memory_id"])["enabled_revision_sha256"] is None


def test_input_sequence_action_binding_and_parameter_reference_survive_image_edit(original):
    _, root, receipt, response, _, _ = original
    response["command"] = {"kind": "input_sequence", "request": {"field_goal": "Record search", "text": "PRIVATE-123",
        "clear_existing": True, "submit_search": True}}
    result = response["result"]
    result.update(status="completed", interrupted_at=None, completed_steps=["focus", "type", "check_input", "search"],
        steps=[{"name": "focus", "operation": "execute_recognition_plan", "status": "returned",
            "action_executed": True, "receipt": deepcopy(result)}])
    write_json_snapshot(receipt, response)
    catalog, entry, _ = _save_original(original)
    result = _edit(root, entry)
    action = result["definition"]["plan"]["steps"][0]["action"]
    assert action["kind"] == "input_sequence" and action["text"] == {"source": "input", "name": "text"}
    assert result["definition"]["parameters"] == {"text": {"type": "string", "required": True}}
    saved = catalog.save(result["definition"], parent_revision_sha256=entry["revision_sha256"])
    catalog.review(entry["memory_id"], saved["revision_sha256"], reviewer_kind="user", reviewer_id="owner", reason="Check input field.")
    compiled = catalog.compile(entry["memory_id"], saved["revision_sha256"], {"text": "Different current task"},
        prepared_context={"selection_summary": "Current selection."})
    assert compiled["inputs"] == {"text": "Different current task"}
    invalid = deepcopy(entry)
    invalid["definition"]["plan"]["steps"][0]["action"]["clear_existing"] = False
    files = _files(root)
    with pytest.raises(ValueError, match="original_action_mismatch"):
        _edit(root, invalid)
    assert _files(root) == files


def _save_padded_original(original, *, padding=6, radius=13):
    """Build supported padded v1 assets with the maintained template writer."""
    catalog, entry, candidate = _save_original(original)
    root = original[1]
    action = entry["definition"]["plan"]["steps"][0]["action"]
    with MemoryWorkspace(root) as library:
        recipe = load_target_recipe(library, action["target_memory"])
        templates = {name: library.save_control_template({"action": "save",
            "interface_id": recipe["interface_id"], "version_id": recipe["interface_version_id"],
            "region_id": name, "padding": padding, "radius": radius}) for name in ("target", "anchor")}
        recipe.pop("recipe_id")
        recipe["strategies"] = [{"kind": "template", "template_id": templates["target"]["template_id"]}]
        recipe["scope"]["anchors"] = [{"kind": "template", "template_id": templates["anchor"]["template_id"]}]
        from app.learning_memory.target_recipe import action_semantics_sha256
        recipe["action_semantics_sha256"] = action_semantics_sha256(action, scope=recipe["scope"], strategies=recipe["strategies"])
        recipe["recipe_id"] = "target-recipe-" + sha256(canonical_json_bytes(recipe)).hexdigest()
        save_target_recipe(library, recipe)
    definition = deepcopy(entry["definition"])
    definition["plan"]["steps"][0]["action"]["target_memory"]["recipe_id"] = recipe["recipe_id"]
    return catalog, catalog.save(definition, parent_revision_sha256=entry["revision_sha256"]), templates


def _resolve_archived(root, definition, original_frame):
    action = definition["plan"]["steps"][0]["action"]
    with MemoryWorkspace(root) as library:
        recipe = load_target_recipe(library, action["target_memory"])
        evidence = library.load_interface_content_evidence(recipe["interface_id"], recipe["interface_version_id"])
        frame = {**deepcopy(original_frame), "image_path": str(root / evidence["image_path"]),
            "sha256": evidence["sha256"], "image_size": {"width": evidence["width"], "height": evidence["height"]}}
        return resolve_target_recipe(library, action["target_memory"], frame=frame, observations={}, bindings={"action": action})


def test_after_only_keeps_padded_recipe_and_pixels_that_disambiguate_repeated_control(original):
    session, root, receipt, response, _, request = original
    path = session / "captures" / "before.png"
    with Image.open(path) as image:
        x, y, width, height = request["target_bbox"]
        image.paste(image.crop((x, y, x + width, y + height)), (50, 12))
        image.save(path)
    response["result"]["capture"]["sha256"] = sha256(path.read_bytes()).hexdigest()
    write_json_snapshot(receipt, response)
    catalog, entry, templates = _save_padded_original(original, radius=80)
    old_action = entry["definition"]["plan"]["steps"][0]["action"]
    assert _resolve_archived(root, entry["definition"], response["result"]["capture"])["status"] == "matched"
    # The ordinary unpadded locator is ambiguous on this same real archived
    # source. Dropping padding during an after-only edit would regress it.
    with MemoryWorkspace(root) as library:
        from app.learning_memory.templates import match_template_frame
        recipe = load_target_recipe(library, old_action["target_memory"])
        unpadded = library.save_control_template({"action": "save", "interface_id": recipe["interface_id"],
            "version_id": recipe["interface_version_id"], "region_id": "target", "padding": 0, "radius": 80})
        frame = response["result"]["capture"]
        control = match_template_frame(library, {"template_id": unpadded["template_id"],
            "interface_key": old_action["target_memory"]["interface_key"],
            "state_key": old_action["target_memory"]["state_key"], "frame_sha256": frame["sha256"]}, path, frame)
        assert control["status"] == "ambiguous"
    files = _files(root)
    edited = _edit(root, entry, target_bbox=request["target_bbox"], anchor_bbox=request["anchor_bbox"],
        after_bbox=[31, 21, 14, 10])
    assert edited["assets_persisted"] is False and _files(root) == files
    assert edited["definition"]["plan"]["steps"][0]["action"] == old_action
    for name in ("target", "anchor"):
        assert edited["templates"][name] == templates[name]
    resolution = edited["preview"]["target_resolution"]
    assert resolution["status"] == "matched" and resolution["archived_context_verified"] is True
    assert resolution["context_verified"] is False and resolution["can_authorize_input"] is False
    assert resolution["candidate"]["freshness"] == "recorded_capture_requires_live_recheck"
    assert catalog.get(entry["memory_id"])["revision_sha256"] == entry["revision_sha256"]


@pytest.mark.parametrize("changed_name", ["target", "anchor"])
def test_one_sided_reframe_keeps_padded_other_pixels_and_binds_both_to_new_content(original, changed_name):
    _, root, _, response, _, request = original
    catalog, entry, templates = _save_padded_original(original)
    boxes = {"target_bbox": deepcopy(request["target_bbox"]), "anchor_bbox": deepcopy(request["anchor_bbox"])}
    boxes[changed_name + "_bbox"] = [11, 13, 18, 13] if changed_name == "target" else [1, 1, 14, 8]
    edited = _edit(root, entry, **boxes)
    unchanged_name = "anchor" if changed_name == "target" else "target"
    old, unchanged = templates[unchanged_name], edited["templates"][unchanged_name]
    for field in ("png_sha256", "crop_bbox", "target_offset", "min_score", "radius", "label", "viewport_size"):
        assert unchanged[field] == old[field]
    assert unchanged["template_id"] != old["template_id"]
    assert unchanged["version_id"] == edited["templates"][changed_name]["version_id"]
    changed = edited["templates"][changed_name]
    assert changed["radius"] == templates[changed_name]["radius"]
    assert changed["min_score"] == templates[changed_name]["min_score"]
    assert changed["crop_bbox"] == ([5, 7, 30, 25] if changed_name == "target" else [0, 0, 21, 15])
    assert changed["target_offset"] == ([6, 6, 18, 13] if changed_name == "target" else [1, 1, 14, 8])
    resolution = _resolve_archived(root, edited["definition"], response["result"]["capture"])
    assert resolution["status"] == "matched"
    assert edited["preview"]["target_resolution"]["status"] == resolution["status"]
    saved = catalog.save(edited["definition"], parent_revision_sha256=entry["revision_sha256"])
    catalog.review(entry["memory_id"], saved["revision_sha256"], reviewer_kind="user", reviewer_id="owner", reason="Reframed one locator.")
    plan = catalog.compile(entry["memory_id"], saved["revision_sha256"], {}, prepared_context={"selection_summary": "Current data."})
    assert _resolve_archived(root, catalog.get(entry["memory_id"], saved["revision_sha256"])["definition"],
        response["result"]["capture"])["status"] == "matched"
    assert plan["steps"][0]["action"] == edited["definition"]["plan"]["steps"][0]["action"]


def test_after_only_uses_pinned_padded_recipe_even_after_head_reframes(original):
    _, root, _, response, _, request = original
    catalog, entry, templates = _save_padded_original(original)
    other = _edit(root, entry)
    assert other["assets_persisted"] is True
    files = _files(root)
    edited = _edit(root, entry, target_bbox=request["target_bbox"], anchor_bbox=request["anchor_bbox"],
        after_bbox=[31, 21, 14, 10])
    assert _files(root) == files and edited["assets_persisted"] is False
    assert edited["templates"]["target"]["template_id"] == templates["target"]["template_id"]
    assert edited["templates"]["anchor"]["template_id"] == templates["anchor"]["template_id"]
    assert edited["definition"]["plan"]["steps"][0]["action"] == entry["definition"]["plan"]["steps"][0]["action"]
    assert _resolve_archived(root, edited["definition"], response["result"]["capture"])["status"] == "matched"


def test_fully_clipped_padding_recovers_only_observable_margins(original):
    _, root, _, _, _, request = original
    request["anchor_bbox"] = [0, 0, 80, 60]
    _, entry, templates = _save_padded_original(original, padding=12)
    assert templates["anchor"]["crop_bbox"] == [0, 0, 80, 60]
    assert templates["anchor"]["target_offset"] == [0, 0, 80, 60]
    edited = _edit(root, entry, target_bbox=request["target_bbox"], anchor_bbox=[1, 1, 78, 58])
    # The original descriptor cannot tell padding=0 from padding=12 when the
    # whole control reaches all four image edges. Do not invent the hidden 12.
    assert edited["templates"]["anchor"]["crop_bbox"] == [1, 1, 78, 58]
    assert edited["templates"]["anchor"]["target_offset"] == [0, 0, 78, 58]


@pytest.mark.parametrize("same_box", [[10, 12, 20, 15], [2, 2, 14, 8], [30, 30, 14, 10]])
def test_same_target_anchor_rejected_before_any_assets_or_catalog_change(original, same_box):
    _, root, _, _, _, _ = original
    _, entry, _ = _save_original(original)
    files = _files(root)
    with pytest.raises(ValueError, match="function_memory_context_anchor_is_target"):
        _edit(root, entry, target_bbox=same_box, anchor_bbox=same_box, after_bbox=[31, 21, 14, 10])
    assert _files(root) == files


@pytest.mark.parametrize("duplicated", ["target", "anchor"])
def test_composed_archive_preview_exposes_real_resolver_ambiguity(original, duplicated):
    session, root, receipt, response, _, _ = original
    path = session / "captures" / "before.png"
    box = [11, 13, 18, 13] if duplicated == "target" else [3, 3, 12, 7]
    with Image.open(path) as image:
        x, y, width, height = box
        image.paste(image.crop((x, y, x + width, y + height)), (50, 13))
        image.save(path)
    response["result"]["capture"]["sha256"] = sha256(path.read_bytes()).hexdigest()
    write_json_snapshot(receipt, response)
    _, entry, _ = _save_original(original)
    edited = _edit(root, entry)
    actual = _resolve_archived(root, edited["definition"], response["result"]["capture"])
    preview = edited["preview"]["target_resolution"]
    assert preview["status"] == actual["status"] == "ambiguous"
    assert preview["reason"] == actual["reason"] == ("target_ambiguous" if duplicated == "target" else "context_anchor_ambiguous")
    assert preview["candidate"] is None and preview["context_verified"] is False
    assert preview["archived_context_verified"] is False and preview["can_authorize_input"] is False
    assert preview["scope"] == edited["preview"]["scope"] == "original_archived_images"


def test_composed_preview_does_not_invent_missing_original_capture_identity(original):
    _, root, receipt, response, _, _ = original
    response["result"]["capture"].pop("capture_id")
    write_json_snapshot(receipt, response)
    _, entry, _ = _save_original(original)
    edited = _edit(root, entry)
    preview = edited["preview"]["target_resolution"]
    assert preview["status"] == "unavailable" and preview["reason"] == "archived_capture_identity_missing"
    assert preview["candidate"] is None and preview["context_verified"] is False
    assert preview["archived_context_verified"] is False and preview["can_authorize_input"] is False


def test_composed_preview_reuses_archived_native_invocation_identity(original):
    _, root, receipt, response, _, _ = original
    result = response["result"]
    result["target_identity"] = {"contract_version": "windows_native_identity_observation_v1",
        "provider": "windows_native_identity", "status": "observed", "target_window_handle": 11,
        "process_id": 22, "process_create_time": 33.0, "executable_path": r"C:\Apps\Records.exe"}
    for frame in (result["capture"], result["observation"]["capture"]):
        frame.pop("application")
        frame.pop("window_identity")
        frame["capture_visibility"] = {"allowed": True, "bound_window_handle": 11}
    write_json_snapshot(receipt, response)
    _, entry, _ = _save_padded_original(original)
    edited = _edit(root, entry)
    preview = edited["preview"]["target_resolution"]
    assert preview["status"] == "matched" and preview["archived_context_verified"] is True
    assert preview["frame"]["capture_id"] == result["capture"]["capture_id"]
    assert preview["frame"]["window_identity"] == {"handle": 11, "process_id": 22, "process_create_time": 33.0}
    assert preview["context_verified"] is False and preview["can_authorize_input"] is False
