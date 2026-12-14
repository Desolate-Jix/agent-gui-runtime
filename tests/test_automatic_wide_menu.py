"""Wide, hollow Agent menu rows must still pass original screenshot checks."""
from copy import deepcopy
from hashlib import sha256

import numpy as np
from PIL import Image
import pytest

from app.core.json_snapshot import read_json_snapshot, write_json_snapshot
from app.function_memory.automatic import suggest_runtime_click
from app.function_memory.catalog import FunctionMemoryCatalog
from tests.test_automatic_plan_learning import _original, _scene, _start
from tests.test_automatic_plan_v2_learning import v2_plan


def menu(tmp_path, monkeypatch, *, layout="hollow"):
    scene = _scene(tmp_path, monkeypatch)
    _start(scene, v2_plan(1), "menu")
    original = _original(scene, native=False, async_receipt=True)
    scene.execution = original.command_id
    scene.path = scene.session / "agent-commands" / (scene.execution + ".json")
    scene.terminal = read_json_snapshot(scene.path)
    result = scene.terminal["result"]
    pixels = np.full((240, 360, 3), 235, np.uint8)
    rng = np.random.default_rng(5)
    # A label and a shortcut flank the actual click at (160, 70). The
    # independent toolbar anchor remains after the menu closes.
    if layout != "no-anchor":
        pixels[14:30, 146:174] = rng.integers(0, 180, (16, 28, 3), dtype=np.uint8)
    after = pixels.copy()
    if layout != "blank":
        pixels[62:78, 68:110] = rng.integers(0, 180, (16, 42, 3), dtype=np.uint8)
        pixels[62:78, 230:256] = rng.integers(0, 180, (16, 26, 3), dtype=np.uint8)
    if layout in ("adjacent", "duplicate"):
        pixels[88:98, 148:172] = rng.integers(0, 180, (10, 24, 3), dtype=np.uint8)
    if layout == "duplicate":
        pixels[100:124] = pixels[58:82]
    if layout == "compact":
        pixels[60:80, 146:174] = rng.integers(0, 180, (20, 28, 3), dtype=np.uint8)
    Image.fromarray(pixels).save(original.before)
    Image.fromarray(after).save(original.after)
    digest = sha256(original.before.read_bytes()).hexdigest()
    result["capture"]["sha256"] = digest
    after_hash = sha256(original.after.read_bytes()).hexdigest()
    result["observation"]["capture"]["sha256"] = after_hash
    scene.terminal["observation"]["capture"]["sha256"] = after_hash
    original.receipt["observation"]["sha256"] = after_hash
    write_json_snapshot(scene.session / "responses" / (scene.execution + ".json"), original.receipt)
    data = result["response"]["data"]["result"]
    data["live_capture"]["sha256"] = digest
    data["execution_path"]["coordinate_source"] = "agent_visual"
    point = data["selected_click_point"]
    data["pre_click_decision"] = {"allowed": True, "selected_candidate_id": "menu-item",
        "selected_click_point": deepcopy(point)}
    box = {"x": 50, "y": 55, "w": 220, "h": 30}
    data["recognition_plan"] = {
        "grounding_evidence": {"source": "agent_current", "evidence_source": "agent_visual",
            "capture_id": "agent-view", "source_sha256": digest},
        "recommended_target": {"candidate_id": "menu-item", "source": "agent_visual",
            "capture_id": "agent-view", "viewport_size": {"width": 360, "height": 240},
            "bbox": box, "refined_bbox": deepcopy(box), "click_point": deepcopy(point),
            "freshness": {"status": "revalidated", "source_sha256": digest, "current_sha256": digest}}}
    scene.data = data
    write_json_snapshot(scene.path, scene.terminal)
    return scene


@pytest.mark.parametrize("layout", ["hollow", "adjacent", "compact"])
def test_menu_row_learns_only_after_original_main_review(tmp_path, monkeypatch, layout):
    scene = menu(tmp_path, monkeypatch, layout=layout)
    suggestion = suggest_runtime_click(scene.session, scene.execution, verified_plan_effect=True)
    assert suggestion["status"] == "suggested", suggestion
    assert suggestion["boxes"]["target_bbox"] == (
        [144, 58, 32, 24] if layout == "compact" else [58, 58, 204, 24])
    assert suggestion["boxes"]["anchor_bbox"] is not None
    waiting = scene.runtime.tick(force=True)
    assert waiting["wait_reason"] == "verification_required"
    catalog = FunctionMemoryCatalog(scene.root / "function-memory")
    assert not catalog.discover()["cards"]
    review = waiting["caller_controls"]["review"]["request"]
    reviewed = scene.runtime.control({**review, "verdict": "success", "reason": "Checked original result"}, "review")
    final = scene.runtime.control(reviewed["caller_controls"]["continue"]["request"], "continue")
    assert final["automatic_learning"]["status"] == "saved_for_trial"
    card, = catalog.discover()["cards"]
    assert card["recommended_mode"] == "trial"
    assert len(list((scene.session / "commands").glob("*.json"))) == 1


@pytest.mark.parametrize("layout,reason", [
    ("blank", "runtime_click_target_ambiguous"), ("duplicate", "runtime_click_target_ambiguous"),
    ("no-anchor", "runtime_click_context_ambiguous"), ("hollow", "runtime_click_result_unproven"),
])
def test_row_does_not_replace_original_uniqueness_anchor_or_effect(tmp_path, monkeypatch, layout, reason):
    scene = menu(tmp_path, monkeypatch, layout=layout)
    result = suggest_runtime_click(scene.session, scene.execution, verified_plan_effect=layout != "hollow")
    assert result["status"] == "needs_review" and result["reason"] == reason


@pytest.mark.parametrize("change", [
    "source", "capture", "viewport", "freshness", "source-hash", "current-hash", "dispatch", "decision",
    "candidate", "refinement", "narrow", "tall", "outside", "misaligned",
])
def test_only_compatible_revalidated_row_can_extend_an_empty_target(tmp_path, monkeypatch, change):
    scene = menu(tmp_path, monkeypatch)
    data = scene.data
    plan = data["recognition_plan"]
    candidate = plan["recommended_target"]
    if change == "source": plan["grounding_evidence"]["source"] = "external_api"
    elif change == "capture": candidate["capture_id"] = "other-view"
    elif change == "viewport": candidate["viewport_size"]["width"] += 1
    elif change == "freshness": candidate["freshness"]["status"] = "pending_semantic_review"
    elif change == "source-hash": candidate["freshness"]["source_sha256"] = "a" * 64
    elif change == "current-hash": candidate["freshness"]["current_sha256"] = "a" * 64
    elif change == "dispatch": data["click_result"]["window_point"]["x"] += 1
    elif change == "decision": data["pre_click_decision"]["selected_candidate_id"] = "other"
    elif change == "candidate": candidate["click_point"]["x"] += 1
    elif change == "refinement": candidate["refined_bbox"]["y"] += 1
    else:
        candidate["bbox"].update({"narrow": {"x": 120, "w": 80}, "tall": {"h": 75},
            "outside": {"w": 320}, "misaligned": {"y": 61}}[change])
        candidate["refined_bbox"] = deepcopy(candidate["bbox"])
    write_json_snapshot(scene.path, scene.terminal)
    result = suggest_runtime_click(scene.session, scene.execution, verified_plan_effect=True)
    assert result["status"] == "needs_review" and result["boxes"]["target_bbox"] is None
