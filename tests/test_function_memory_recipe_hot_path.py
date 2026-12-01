"""A locked recipe read shares source validation, never later file authority."""
from copy import deepcopy
import json

import pytest

from app.function_memory.authoring import propose_step
from app.desktop_review.workspace import DesktopReviewError
from app.learning_memory.target_recipe import load_target_recipe
from app.learning_memory.workspace import MemoryWorkspace
from tests.test_function_memory_authoring import original


def test_target_and_anchor_share_this_reads_pinned_content_only(original, monkeypatch):
    session, root, _receipt, _response, _frames, request = original
    candidate = propose_step(session, root, request)
    reference = candidate["step"]["action"]["target_memory"]
    with MemoryWorkspace(root) as library:
        calls = []
        load = library.load_interface_content

        def counted(*args):
            calls.append(args)
            return load(*args)

        monkeypatch.setattr(library, "load_interface_content", counted)
        first = load_target_recipe(library, reference)
        assert len(first["scope"]["anchors"]) == len(first["strategies"]) == 1
        assert len(calls) == 1  # The same pinned source serves both templates.
        assert load_target_recipe(library, reference) == first
        assert len(calls) == 2  # A subsequent call authenticates it again.


@pytest.mark.parametrize("changed", ["source_png", "target_png", "anchor_png", "descriptor", "content"])
def test_warm_recipe_read_rejects_changed_original_or_template_bytes(original, changed):
    session, root, _receipt, _response, _frames, request = original
    candidate = propose_step(session, root, request)
    reference = candidate["step"]["action"]["target_memory"]
    with MemoryWorkspace(root) as library:
        recipe = load_target_recipe(library, reference)
        if changed == "source_png":
            evidence = library.load_interface_content_evidence(recipe["interface_id"], recipe["interface_version_id"])
            path = library._artifact_file(evidence["image_path"], "original fixture image")
        elif changed == "content":
            path = root / "desktop-review/interface-contents" / recipe["interface_id"] / "revisions" / (
                recipe["evidence_refs"][0]["content_sha256"] + ".json")
        else:
            locator = recipe["scope"]["anchors"][0] if changed == "anchor_png" else recipe["strategies"][0]
            path = root / "desktop-review/control-templates" / (locator["template_id"] + ".json")
            if changed != "descriptor":
                descriptor = json.loads(path.read_text(encoding="utf-8"))
                path = path.with_name(descriptor["png_sha256"] + ".png")
        if changed in {"descriptor", "content"}:
            changed_value = json.loads(path.read_text(encoding="utf-8"))
            if changed == "descriptor":
                changed_value["radius"] += 1
            else:
                changed_value["content"]["meaning"] += " changed"
            path.write_text(json.dumps(changed_value), encoding="utf-8")
        else:
            path.write_bytes(path.read_bytes() + b"changed fixture bytes")
        with pytest.raises((OSError, ValueError, DesktopReviewError)):
            load_target_recipe(library, deepcopy(reference))
