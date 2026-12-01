"""Matching leaves the library available, without adopting changed evidence."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from io import BytesIO
from threading import Event

import pytest
from PIL import Image

from app.desktop_review.interface_content import InterfaceContentService
from app.desktop_review.workspace import DesktopReviewError
from app.function_memory.authoring import propose_step
from app.function_memory.image_editor import propose_step_edit
from app.learning_memory.target_read import target_read_scope
from app.learning_memory.target_recipe import load_target_recipe
from app.learning_memory.target_resolution import resolve_target_recipe
from app.learning_memory.workspace import MemoryWorkspace
from tests.helpers.memory_evidence import learned
from tests.test_function_memory_authoring import original
from tests.test_function_button_fallback import button_scene
from tests.test_function_memory_image_editor import _save_original
from tests.test_function_studio_review import studio_memory
from tests.test_memory_runtime_target import runtime_scene, prepare


def _while_matching(root, invoke, monkeypatch):
    """A second real workspace opens while the production matcher is blocked."""
    from app.operation import visual_asset_matching

    entered, release = Event(), Event()
    match = visual_asset_matching.match_visual_asset

    def blocked(*args, **kwargs):
        entered.set()
        assert release.wait(10), "test did not release the matching boundary"
        return match(*args, **kwargs)

    monkeypatch.setattr(visual_asset_matching, "match_visual_asset", blocked)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(invoke)
        try:
            assert entered.wait(10), "production matcher did not run"
            with MemoryWorkspace(root) as reader:
                assert reader.list_interface_contents()
        finally:
            release.set()
        return future.result(timeout=10)


@pytest.mark.parametrize("stage", ["prepare", "dispatch_recheck"])
def test_production_runtime_image_matching_does_not_hold_owner_lock(runtime_scene, monkeypatch, stage):
    co, _reference, state = runtime_scene
    if stage == "prepare":
        result = _while_matching(co._memory_library_root, lambda: prepare(runtime_scene), monkeypatch)
        assert result[1]["status"] == "matched"
    else:
        target, _resolution = prepare(runtime_scene)
        result = _while_matching(co._memory_library_root, lambda: target.plan(
            image_path=state["current"], goal="Search",
            identity={"target_window_handle": 17, "process_id": 29, "process_create_time": 123.0}), monkeypatch)
        assert result["memory_evidence"]["context_verified"] is True


def test_image_edit_keeps_mutations_atomic_but_matches_without_owner_lock(original, monkeypatch):
    _session, root, *_ = original
    _catalog, entry, _candidate = _save_original(original)
    step = entry["definition"]["plan"]["steps"][0]
    result = _while_matching(root, lambda: propose_step_edit(root, entry["definition"], step["step_id"],
        target_bbox=[11, 13, 18, 13], anchor_bbox=[3, 3, 12, 7]), monkeypatch)
    assert result["preview"]["target_resolution"]["archived_context_verified"] is True
    assert result["preview"]["can_authorize_input"] is False


def test_studio_archive_preview_matches_without_owner_lock(studio_memory, monkeypatch):
    studio, _catalog, entry, _session = studio_memory
    step = entry["definition"]["plan"]["steps"][0]
    result = _while_matching(studio.library_root,
        lambda: studio._preview(entry["definition"], step["step_id"]), monkeypatch)
    assert result["target_resolution"]["archived_context_verified"] is True
    assert result["can_authorize_input"] is False


@pytest.mark.parametrize("button_scene", ["labelled"], indirect=True)
def test_optional_ocr_releases_library_for_independent_readers(button_scene, monkeypatch):
    from app.learning_memory import button_text

    scene = button_scene
    entered, release = Event(), Event()

    def read_rows(png, row_center_range=None):
        with Image.open(BytesIO(png)) as image:
            if image.width == 54:
                return ()  # The independent reference is an unlabelled icon.
            if image.width == 48:
                entered.set()
                assert release.wait(10)
                return (("Open", .99, (10., 12., 24., 11.)),)
            assert row_center_range[0] <= 18.5 <= row_center_range[1]
            return (("Open", .99, (121., 13., 24., 11.)),)

    monkeypatch.setattr(button_text, "_read_rows", read_rows)
    frame = scene["frame"]("current", scene["pixels"](target_patch=255-scene["target"]))

    def resolve():
        with target_read_scope(scene["root"], scene["reference"]) as snapshot:
            return resolve_target_recipe(snapshot, scene["reference"], frame=frame,
                observations={}, bindings={"action": scene["action"]})

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(resolve)
        try:
            assert entered.wait(10)
            with MemoryWorkspace(scene["root"]) as reader:
                assert reader.list_interface_contents()
        finally:
            release.set()
        result = future.result(timeout=10)
    assert result["status"] == "matched" and result["evidence"]["local_ocr_used"] is True


@pytest.mark.parametrize("change", ["source_png", "template_png", "descriptor", "recipe", "delete"])
def test_end_read_rejects_evidence_or_activity_changes_after_matching(original, change):
    session, root, _receipt, _response, frames, request = original
    candidate = propose_step(session, root, request)
    action = candidate["step"]["action"]
    reference = action["target_memory"]
    frame = {**frames["before"], "image_size": {"width": 80, "height": 60}}
    with pytest.raises((ValueError, OSError, DesktopReviewError)):
        with target_read_scope(root, reference) as snapshot:
            result = resolve_target_recipe(snapshot, reference, frame=frame,
                observations={}, bindings={"action": action})
            assert result["status"] == "matched"
            # The resolver has already finished successfully; only the closing
            # authenticated read can catch these changes before publication.
            with MemoryWorkspace(root) as writer:
                recipe = load_target_recipe(writer, reference)
                if change == "delete":
                    service = InterfaceContentService(writer)
                    registry = service._registry()
                    registry.setdefault("tombstones", {})[recipe["interface_id"]] = {
                        "interface_id": recipe["interface_id"], "revision": 1,
                        "content_sha256": recipe["evidence_refs"][0]["content_sha256"],
                        "deleted_at": "2026-12-01T00:00:00Z"}
                    service._write_registry(registry)
                elif change == "source_png":
                    evidence = writer.load_interface_content_evidence(recipe["interface_id"], recipe["interface_version_id"])
                    path = writer._artifact_file(evidence["image_path"], "test source")
                elif change == "recipe":
                    path = root / "desktop-review/target-recipes" / (reference["recipe_id"] + ".json")
                else:
                    template = candidate["templates"]["target"]
                    path = root / "desktop-review/control-templates" / (
                        template["png_sha256"] + ".png" if change == "template_png" else template["template_id"] + ".json")
                if change != "delete":
                    path.write_bytes(path.read_bytes() + b"changed after matching")


def test_snapshot_returns_independent_values_and_is_revoked_after_use(original):
    session, root, _receipt, _response, _frames, request = original
    candidate = propose_step(session, root, request)
    reference = candidate["step"]["action"]["target_memory"]
    with target_read_scope(root, reference) as snapshot:
        recipe = load_target_recipe(snapshot, reference)
        pin = recipe["interface_id"], recipe["interface_version_id"]
        content = snapshot.load_interface_content(*pin)
        content["content"]["meaning"] = "caller mutation"
        assert snapshot.load_interface_content(*pin) != content
        foreign = deepcopy(reference)
        foreign["state_key"] = "foreign"
        with pytest.raises(ValueError, match="snapshot_reference_mismatch"):
            load_target_recipe(snapshot, foreign)
    with pytest.raises(ValueError, match="snapshot_closed"):
        load_target_recipe(snapshot, reference)


def test_concurrent_new_head_preserves_the_authenticated_pinned_read(original):
    session, root, _receipt, _response, frames, request = original
    candidate = propose_step(session, root, request)
    action = candidate["step"]["action"]
    reference = action["target_memory"]
    with target_read_scope(root, reference) as snapshot:
        recipe = load_target_recipe(snapshot, reference)
        with MemoryWorkspace(root) as writer:
            head = writer.load_interface_content(recipe["interface_id"])
            newer = writer.save_interface_content(head["interface_id"], head["revision"],
                head["content_sha256"], {"meaning": "An independently edited description"}, "concurrent-head")
            assert newer["version_id"] != recipe["interface_version_id"]
        result = resolve_target_recipe(snapshot, reference,
            frame={**frames["before"], "image_size": {"width": 80, "height": 60}},
            observations={}, bindings={"action": action})
        assert result["status"] == "matched"
        assert load_target_recipe(snapshot, reference) == recipe
    assert result["reference"] == reference
