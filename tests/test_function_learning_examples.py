"""Portable archived examples, using synthetic receipt evidence (no desktop)."""
from copy import deepcopy
from hashlib import sha256

from PIL import Image
import pytest

from app.function_memory.catalog import FunctionMemoryCatalog
from app.function_memory.image_editor import propose_step_edit, read_step_edit_context
from app.function_memory.studio import FunctionStudio
from scripts.build_function_learning_examples import build_examples
from tests.test_function_memory_authoring import original
from tests.test_function_memory_image_editor import _save_original, _files


def _binding(entry):
    return {name: entry[name] for name in ("memory_id", "revision_sha256")}


def _no_session(*args, **kwargs):
    pytest.fail("opening an example must not create a runtime session")


def test_portable_example_opens_images_and_edits_after_original_locations_disappear(original, tmp_path):
    session, root, *_ = original
    catalog, entry, _ = _save_original(original)
    catalog.review(**_binding(entry), reviewer_kind="user", reviewer_id="fixture", reason="Fixture review")
    plan = catalog.compile(**_binding(entry), inputs={}, prepared_context={"selection_summary": "Fixture data"})
    catalog.enable(**_binding(entry), validation_run_id="synthetic-trial", validate_run=lambda _: plan)
    unrelated = deepcopy(entry["definition"])
    unrelated["memory_id"] = "not-selected"
    catalog.save(unrelated)
    before = _files(root)
    output = tmp_path / "portable"
    report = build_examples(root, [_binding(entry)], output)
    assert not report["input_executed"] and report["asset_count"] > 0
    assert _files(root) == before
    # Only pytest-owned paths are moved; no deletion or actual runtime session.
    assert root.resolve().is_relative_to(tmp_path.resolve())
    assert session.resolve().is_relative_to(tmp_path.resolve())
    root.rename(tmp_path / "old-library")
    session.rename(tmp_path / "old-session")
    fresh = FunctionMemoryCatalog(output / "memory-library" / "function-memory")
    saved = fresh.get(**_binding(entry))
    assert saved["definition"] == entry["definition"]
    assert saved["status"] == "draft" and saved["enabled_revision_sha256"] is None
    assert saved["review"] is None and saved["validation_run_id"] is None
    assert len(fresh.list()) == 1
    with pytest.raises(ValueError, match="review_required"):
        fresh.compile(**_binding(entry), inputs={}, prepared_context={"selection_summary": "New data"})
    studio = FunctionStudio(tmp_path, output, session_factory=_no_session)
    try:
        state = studio.action({"action": "open_memory", **_binding(entry)})
        for step in state["draft"]["steps"]:
            for view in ("before", "after"):
                raw = studio.image_bytes(step[view]["url"].rsplit("/", 1)[-1])
                assert raw.startswith(b"\x89PNG")
        step_id = entry["definition"]["plan"]["steps"][0]["step_id"]
        edited = propose_step_edit(output / "memory-library", entry["definition"], step_id,
            target_bbox=[11, 13, 18, 13], anchor_bbox=[3, 3, 12, 7], after_bbox=[31, 21, 14, 10])
        assert edited["status"] == "draft" and not edited["input_executed"]
        assert not edited["preview"]["can_authorize_input"]
    finally:
        studio.close()


def test_shared_interface_old_and_new_pins_keep_history_and_independent_completion(original, tmp_path):
    _, root, *_ = original
    catalog, old, _ = _save_original(original)
    first = old["definition"]["plan"]["steps"][0]
    changed = propose_step_edit(root, old["definition"], first["step_id"],
        target_bbox=[11, 13, 18, 13], anchor_bbox=[3, 3, 12, 7])
    definition = changed["definition"]
    definition["memory_id"] = "new-pin"
    # Independent completion picture: it is not either step image.
    extra = tmp_path / "completion.png"
    Image.open(original[0] / "captures" / "before.png").transpose(Image.Transpose.FLIP_LEFT_RIGHT).save(extra)
    raw, check = extra.read_bytes(), deepcopy(first["verification"]["image_check"])
    check["reference_sha256"] = sha256(raw).hexdigest()
    (root / "desktop-review" / "evidence-objects" / (check["reference_sha256"] + ".png")).write_bytes(raw)
    definition["plan"]["completion"]["verification"]["image_check"] = check
    newer = catalog.save(definition)
    output = tmp_path / "portable"
    build_examples(root, [_binding(old), _binding(newer)], output)
    target = output / "memory-library"
    assert (target / "desktop-review" / "evidence-objects" / (check["reference_sha256"] + ".png")).read_bytes() == raw
    for entry in (old, newer):
        result = read_step_edit_context(target, entry["definition"], first["step_id"])
        assert result["status"] == "ok"
    copied = list((target / "desktop-review" / "interface-contents").glob("interface-*/revisions/*.json"))
    assert len(copied) == 2  # Complete current -> parent chain shared by both pins.


@pytest.mark.parametrize("missing", ["anchor", "source_image", "descriptor", "completion", "ancestor"])
def test_incomplete_or_changed_evidence_never_publishes_example(original, tmp_path, missing):
    _, root, *_ = original
    catalog, entry, _ = _save_original(original)
    definition = entry["definition"]
    step_id = definition["plan"]["steps"][0]["step_id"]
    context = read_step_edit_context(root, definition, step_id)
    if missing == "anchor":
        path = root / context["templates"]["anchor"]["image_path"]
    elif missing == "source_image":
        path = root / "desktop-review" / "evidence-objects" / (context["source_refs"]["before_sha256"] + ".png")
    elif missing == "descriptor":
        path = root / "desktop-review" / "execution-sources" / (context["source_refs"]["source"]["source_ref"] + ".json")
    elif missing == "completion":
        definition = deepcopy(definition)
        definition["plan"]["completion"]["verification"]["image_check"]["reference_sha256"] = "f" * 64
        entry = catalog.save(definition, parent_revision_sha256=entry["revision_sha256"])
        path = None
    else:
        propose_step_edit(root, definition, step_id, target_bbox=[11, 13, 18, 13], anchor_bbox=[3, 3, 12, 7])
        interface = context["source_refs"]["interface_id"]
        path = root / "desktop-review" / "interface-contents" / interface / "revisions" / (context["source_refs"]["content_sha256"] + ".json")
    if path is not None:
        path.write_bytes(b"changed fixture")
    output = tmp_path / "portable"
    with pytest.raises((OSError, ValueError)):
        build_examples(root, [_binding(entry)], output)
    assert not output.exists()
    assert not list(tmp_path.glob(".function-examples-*"))


def test_existing_destination_and_unpinned_binding_leave_data_untouched(original, tmp_path):
    _, root, *_ = original
    _, entry, _ = _save_original(original)
    output = tmp_path / "existing"
    output.mkdir()
    marker = output / "user.txt"
    marker.write_text("Keep this", encoding="utf-8")
    with pytest.raises(FileExistsError):
        build_examples(root, [_binding(entry)], output)
    assert marker.read_text(encoding="utf-8") == "Keep this"
    with pytest.raises(ValueError, match="pinned_revision"):
        build_examples(root, [{"memory_id": entry["memory_id"]}], tmp_path / "new")
    with pytest.raises(ValueError, match="duplicate_memory"):
        build_examples(root, [_binding(entry), _binding(entry)], tmp_path / "new")
    with pytest.raises(ValueError, match="inside_source"):
        build_examples(root, [_binding(entry)], root / "nested")
    assert not (tmp_path / "new").exists()


def test_copy_time_damage_rejected_by_destination_readers(original, tmp_path, monkeypatch):
    from scripts import build_function_learning_examples as builder
    _, root, *_ = original
    _, entry, _ = _save_original(original)
    collect = builder._collect

    def broken(*args):
        assets = collect(*args)
        key = next(key for key in assets if key.startswith("desktop-review/control-templates/") and key.endswith(".png"))
        assets[key] = b"broken copied PNG"
        return assets

    monkeypatch.setattr(builder, "_collect", broken)
    output = tmp_path / "portable"
    with pytest.raises(ValueError):
        build_examples(root, [_binding(entry)], output)
    assert not output.exists()
    assert not list(tmp_path.glob(".function-examples-*"))


@pytest.mark.parametrize("revision", [None, "", "latest", 123, [], "A" * 64])
def test_null_or_invalid_revision_never_defaults_to_latest(original, tmp_path, revision):
    _, root, *_ = original
    _, entry, _ = _save_original(original)
    output = tmp_path / "portable"
    binding = {"memory_id": entry["memory_id"], "revision_sha256": revision}
    with pytest.raises(ValueError, match="pinned_revision"):
        build_examples(root, [binding], output)
    assert not output.exists()
