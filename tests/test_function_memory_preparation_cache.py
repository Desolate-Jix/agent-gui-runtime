"""Warm preparation reuses content, while live catalog/file changes still apply."""
import os
from types import SimpleNamespace

import pytest

from app.desktop_review.workspace import DesktopReviewError
from app.execution.task_plan_backend import TaskPlanBackend
from app.function_memory.service import FunctionMemoryService
from tests.test_function_memory_authoring import original as authoring_original
from tests.test_function_memory_verification import runtime_scene


@pytest.fixture
def prepared_memory(authoring_original):
    session, _, _, _, _, proposal = authoring_original
    service = FunctionMemoryService(SimpleNamespace(data_root=session.parent, session=session))
    candidate = service.handle({"action": "propose_step", **proposal})
    definition = {"schema_version": "function_memory.v1", "memory_id": "cached-original-step",
        "title": "Original step", "application": candidate["application"], "parameters": {},
        "plan": {"schema_version": "task_plan.v3", "title": "Original step", "goal": "Original record visible.",
            "steps": [candidate["step"]], "completion": {"step_id": candidate["step"]["step_id"],
                "verification": candidate["step"]["verification"]}}}
    saved = service.handle({"action": "save", "definition": definition})["memory"]
    binding = {"memory_id": saved["memory_id"], "revision_sha256": saved["revision_sha256"]}
    service.handle({"action": "review", **binding, "reason": "Reviewed original target, anchor, and effect."})
    plan = service.handle({"action": "compile", **binding, "inputs": {}, "mode": "trial"})["plan"]
    backend = TaskPlanBackend(session, function_memory_library_root=service.library_root)
    return SimpleNamespace(service=service, binding=binding, candidate=candidate, backend=backend, plan=plan)


def test_warm_same_plan_skips_repeated_recipe_validation_and_png_decode(prepared_memory, monkeypatch):
    from app.learning_memory import image_verification, target_recipe
    counts = {"recipe": 0, "image": 0}
    original_recipe, original_image = target_recipe.load_target_recipe, image_verification.load_reference_image
    def recipe(*args):
        counts["recipe"] += 1
        return original_recipe(*args)
    def image(*args):
        counts["image"] += 1
        return original_image(*args)
    monkeypatch.setattr(target_recipe, "load_target_recipe", recipe)
    monkeypatch.setattr(image_verification, "load_reference_image", image)
    prepared_memory.backend.validate_function_memory_plan(prepared_memory.plan)
    assert counts == {"recipe": 1, "image": 1}
    for _ in range(3):
        prepared_memory.backend.validate_function_memory_plan(prepared_memory.plan)
    assert counts == {"recipe": 1, "image": 1}


@pytest.mark.parametrize("changed", ["recipe", "target_png", "anchor_png", "source", "source_png", "current", "revision", "reference_png"])
def test_warm_preparation_detects_changed_bytes_even_with_same_size_and_mtime(prepared_memory, changed):
    memory = prepared_memory
    memory.backend.validate_function_memory_plan(memory.plan)
    root = memory.service.library_root / "desktop-review"
    candidate = memory.candidate
    before = candidate["before"]
    interface = root / "interface-contents" / before["interface_id"]
    paths = {"recipe": root / "target-recipes" / (candidate["step"]["action"]["target_memory"]["recipe_id"] + ".json"),
        "target_png": root / "control-templates" / (candidate["templates"]["target"]["png_sha256"] + ".png"),
        "anchor_png": root / "control-templates" / (candidate["templates"]["anchor"]["png_sha256"] + ".png"),
        "source": root / "execution-sources" / (before["source"]["source_ref"] + ".json"),
        "source_png": root / "evidence-objects" / (before["source"]["screenshot_sha256"] + ".png"),
        "current": interface / "current.json", "revision": interface / "revisions" / (before["content_sha256"] + ".json"),
        "reference_png": root / "evidence-objects" / (candidate["step"]["verification"]["image_check"]["reference_sha256"] + ".png")}
    path = paths[changed]
    original, stat = path.read_bytes(), path.stat()
    path.write_bytes(b"!" + original[1:])
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    with pytest.raises((ValueError, OSError, DesktopReviewError)):
        memory.backend.validate_function_memory_plan(memory.plan)
    path.write_bytes(original)
    memory.backend.validate_function_memory_plan(memory.plan)


def test_warm_asset_cache_does_not_hide_catalog_disable(prepared_memory):
    memory = prepared_memory
    memory.backend.validate_function_memory_plan(memory.plan)
    memory.service.handle({"action": "disable", **memory.binding})
    with pytest.raises(ValueError, match="function_memory_disabled"):
        memory.backend.validate_function_memory_plan(memory.plan)


def test_memory_bindings_reuse_the_state_already_validated_for_the_original_ticket(tmp_path, monkeypatch):
    scene = runtime_scene(tmp_path, monkeypatch, count=1)
    pending = scene.runtime.backend.status(scene.run_id)["pending"]
    original = scene.runtime.backend.status
    calls = []
    def status(run_id):
        calls.append(run_id)
        return original(run_id)
    monkeypatch.setattr(scene.runtime.backend, "status", status)
    bound = scene.runtime.function_memory_bindings(pending["execution_request_id"], pending["suggested_command"])
    assert bound["execution_request_id"] == pending["execution_request_id"]
    assert calls == [scene.run_id]
