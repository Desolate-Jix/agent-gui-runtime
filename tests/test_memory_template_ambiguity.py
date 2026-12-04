"""Real saved memory templates must preserve distinct current target peaks."""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path

import cv2
import numpy as np
from PIL import Image
import pytest

from app.core.json_snapshot import write_json_snapshot
from app.function_memory.authoring import propose_step
from app.learning_memory.target_resolution import resolve_target_recipe
from app.learning_memory.workspace import MemoryWorkspace
from app.operation.visual_asset_matching import match_visual_asset
from tests.test_function_memory_authoring import original


def remember(original, tmp_path, patch, box):
    session, root, receipt, response, _frames, request = original
    background = np.random.default_rng(7).integers(0, 256, (60, 80, 3), dtype=np.uint8)
    source = background.copy()
    x, y, width, height = box
    source[y:y + height, x:x + width] = patch
    before = response["result"]["capture"]
    Image.fromarray(source).save(before["image_path"])
    before["sha256"] = sha256(Path(before["image_path"]).read_bytes()).hexdigest()
    write_json_snapshot(receipt, response)
    request["target_bbox"] = box
    candidate = propose_step(session, root, request)
    current = tmp_path / "current.png"

    def resolve(pixels):
        Image.fromarray(pixels).save(current)
        frame = {**deepcopy(before), "capture_id": "current", "image_path": str(current),
            "sha256": sha256(current.read_bytes()).hexdigest(), "image_size": {"width": 80, "height": 60}}
        action = candidate["step"]["action"]
        with MemoryWorkspace(root) as library:
            return resolve_target_recipe(library, action["target_memory"], frame=frame,
                observations={}, bindings={"action": action})

    return background, source, resolve


def test_adjacent_identical_targets_are_ambiguous_not_actionable(original, tmp_path):
    icon = np.random.default_rng(9).integers(0, 256, (12, 12, 3), dtype=np.uint8)
    _background, pixels, resolve = remember(original, tmp_path, icon, [30, 20, 12, 12])
    pixels[20:32, 42:54] = icon
    result = resolve(pixels)
    assert result["status"] == "ambiguous" and result["reason"] == "target_ambiguous"
    assert result["candidate"] is None and result["context_verified"] is False


def test_overlapping_periodic_targets_are_not_merged_by_bbox_overlap(original, tmp_path):
    stripe = np.random.default_rng(11).integers(0, 256, (20, 16, 3), dtype=np.uint8)
    repeated = np.tile(stripe, (1, 4, 1))
    _background, pixels, resolve = remember(original, tmp_path, repeated[:, :40], [10, 20, 40, 20])
    # Full matches at x=10 and x=26 have IoU=24/56 (>0.4), but are separate peaks.
    pixels[20:40, 10:66] = repeated[:, :56]
    result = resolve(pixels)
    assert result["status"] == "ambiguous" and result["candidate"] is None


@pytest.mark.parametrize("move", [0, 8, 13])
def test_independent_target_movement_stays_within_its_fixed_context(original, tmp_path, move):
    icon = np.random.default_rng(9).integers(0, 256, (12, 12, 3), dtype=np.uint8)
    background, _source, resolve = remember(original, tmp_path, icon, [30, 20, 12, 12])
    background[20:32, 30 + move:42 + move] = icon
    result = resolve(background)
    if move <= 8:
        assert result["status"] == "matched" and result["context_verified"] is True
        assert result["candidate"]["bbox"] == {"x": 30 + move, "y": 20, "w": 12, "h": 12}
    else:
        assert result["reason"] == "button_pair_geometry_changed"
        assert result["candidate"] is None and result["context_verified"] is False


def test_shared_context_and_target_translation_still_matches(original, tmp_path):
    icon = np.random.default_rng(9).integers(0, 256, (12, 12, 3), dtype=np.uint8)
    _, source, resolve = remember(original, tmp_path, icon, [30, 20, 12, 12])
    current = np.full_like(source, 235)
    current[:, 13:] = source[:, :-13]
    result = resolve(current)
    assert result["status"] == "matched" and result["context_verified"] is True
    assert result["candidate"]["bbox"] == {"x": 43, "y": 20, "w": 12, "h": 12}


def test_one_target_across_methods_and_scales_is_not_ambiguous(tmp_path):
    template = np.zeros((40, 40, 3), dtype=np.uint8)
    cv2.rectangle(template, (5, 5), (34, 34), (220, 220, 220), -1)
    cv2.circle(template, (20, 20), 8, (80, 80, 80), -1)
    pixels = np.zeros((90, 120, 3), dtype=np.uint8)
    pixels[25:65, 35:75] = template
    source, current = tmp_path / "template.png", tmp_path / "current.png"
    Image.fromarray(template).save(source)
    Image.fromarray(pixels).save(current)
    request = dict(asset_id="control", template_path=source, target_image_path=current,
        label="control", semantic_action="locate_control", min_score=0.92, min_score_gap=0.04)
    scales = (0.975, 1.0, 1.025)
    # Each slightly different size really clears the threshold on this target;
    # their combined results must still describe one control.
    for scale in scales:
        assert match_visual_asset(**request, scales=(scale,), methods=("gray_template",))["matched"] is True
    result = match_visual_asset(**request, scales=scales, methods=("gray_template", "edge_template"))
    assert result["matched"] is True and result["ambiguous"] is False
    assert result["bbox"] == {"x": 35, "y": 25, "w": 40, "h": 40}
    assert sum(row["score"] >= 0.92 for row in result["top_candidates"]) == 1
