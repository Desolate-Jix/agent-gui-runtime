from copy import deepcopy
from hashlib import sha256
from io import BytesIO

import numpy as np
from PIL import Image
import pytest

from app.function_memory.verification import (
    build_local_image_proof, local_completion_image_proven, validate_local_image_proof,
)
from app.learning_memory.image_verification import image_proof_current, match_image_check
from tests.test_function_memory_verification import memory_plan
from tests.test_image_verification import sample


def png(array):
    stream = BytesIO()
    Image.fromarray(array).save(stream, format="PNG")
    return stream.getvalue()


def resized(tmp_path, size, boxes, *, recorded_duplicate=False):
    check, reference_raw, reference, frame = sample(tmp_path)
    check["search_roi"] = list(check["template_bbox"])
    width, height = size
    patch = reference[10:30, 10:30].copy()
    if recorded_duplicate:
        reference[10:30, 30:50] = patch
        reference_raw = png(reference)
        check["reference_sha256"] = sha256(reference_raw).hexdigest()
    current = np.random.default_rng(81).integers(0, 256, (height, width, 3), dtype=np.uint8)
    for x, y in boxes:
        current[y:y+20, x:x+20] = patch
    path = tmp_path / "current.png"
    raw = png(current)
    path.write_bytes(raw)
    frame.update(role="after", capture_id="new-result", sha256=sha256(raw).hexdigest(), image_path=str(path),
                 image_size={"width": width, "height": height}, window_rect=[35, -4, 35+width, height-4])
    return check, reference_raw, frame


@pytest.mark.parametrize(("size", "position"), [
    ((80, 57), (10, 10)), ((80, 57), (10, 7)), ((94, 60), (24, 10)), ((80, 60), (10, 10)),
])
def test_pinned_result_survives_resize_and_settles_from_original_after(tmp_path, size, position):
    check, _, frame = resized(tmp_path, size, [position])
    plan = memory_plan(check)
    step = plan["steps"][0]
    proof = build_local_image_proof(plan, step, frame, library_root=tmp_path)
    assert proof["image_match"]["bbox"] == [*position, 20, 20]
    result = {"function_memory_proof": proof, "judged_by": "function_memory", "verdict": "success"}
    assert validate_local_image_proof(plan, step, frame, result, library_root=tmp_path) == proof
    assert ("current_size" in proof["image_match"]) == (list(size) != check["reference_size"])


@pytest.mark.parametrize(("boxes", "old_duplicate", "reason"), [
    ([], False, "image_not_matched"), ([(65, 10)], False, "image_not_matched"),
    ([(10, 10), (30, 10)], False, "image_ambiguous"), ([(30, 10)], True, "image_ambiguous"),
])
def test_missing_distant_or_ambiguous_result_stays_unconfirmed(tmp_path, boxes, old_duplicate, reason):
    check, raw, frame = resized(tmp_path, (115, 60), boxes, recorded_duplicate=old_duplicate)
    result = match_image_check(check, raw, frame)
    assert not result["matched"] and result["reason"] == reason


@pytest.mark.parametrize(("change", "reason"), [
    ({"window_rect": [0, 0, 80, 60]}, "workflow_image_window_geometry_changed"),
    ({"roi": {"x": 2, "y": 0, "w": 94, "h": 60}}, "workflow_image_window_geometry_changed"),
    ({"image_size": {"width": 100, "height": 60}}, "workflow_image_current_size_changed"),
    ({"sha256": "a"*64}, "workflow_image_capture_sha256_changed"),
])
def test_current_window_must_agree_with_its_own_full_capture(tmp_path, change, reason):
    check, raw, frame = resized(tmp_path, (94, 60), [(24, 10)])
    result = match_image_check(check, raw, {**frame, **change})
    assert not result["matched"] and result["reason"] == reason


def test_stale_resized_capture_and_forged_search_region_are_rejected(tmp_path):
    check, raw, frame = resized(tmp_path, (94, 60), [(24, 10)])
    proof = match_image_check(check, raw, frame)
    obs = {"source": "image_template", "capture_id": frame["capture_id"], "capture_sha256": frame["sha256"],
           "image_size": frame["image_size"], "values": {"image_check": proof}}
    assert image_proof_current(check, obs)
    for change in ({"capture_id": "previous"}, {"capture_sha256": "b"*64},
                   {"image_size": {"width": 80, "height": 60}}, {"image_size": None}):
        assert not image_proof_current(check, {**obs, **change})
    changed = deepcopy(obs)
    changed["values"]["image_check"]["current_search_roi"] = [0, 0, 94, 60]
    assert not image_proof_current(check, changed)


def test_current_frame_too_small_for_original_patch(tmp_path):
    check, raw, frame = resized(tmp_path, (15, 14), [])
    result = match_image_check(check, raw, frame)
    assert result["matched"] is False and result["reason"] == "workflow_image_search_region_unavailable"


def test_distinct_final_goal_and_step_share_authenticated_resized_frame(tmp_path):
    check, _, frame = resized(tmp_path, (94, 60), [(24, 10)])
    plan = memory_plan(check)
    goal = plan["completion"]["verification"]["image_check"]
    goal["search_roi"] = [8, 9, 24, 22]
    proof = build_local_image_proof(plan, plan["steps"][0], frame, library_root=tmp_path)
    result = {"function_memory_proof": proof, "judged_by": "function_memory", "verdict": "success",
              "original_input_status": "completed", "step_id": plan["steps"][0]["step_id"],
              "target_identity": frame["window_identity"]}
    assert local_completion_image_proven(plan, result)
    validate_local_image_proof(plan, plan["steps"][0], frame, result, library_root=tmp_path)
    fake = deepcopy(result)
    fake["function_memory_proof"]["frame"]["image_size"] = {"width": 95, "height": 60}
    assert not local_completion_image_proven(plan, fake)
    with pytest.raises(ValueError, match="proof_changed"):
        validate_local_image_proof(plan, plan["steps"][0], frame, fake, library_root=tmp_path)


def test_replay_old_size_rejection_cannot_promote_it_to_success(tmp_path):
    check, _, frame = resized(tmp_path, (94, 60), [(24, 10)])
    plan = memory_plan(check)
    step = plan["steps"][0]
    old = build_local_image_proof(plan, step, frame, library_root=tmp_path)
    match = old["image_match"]
    assert match.pop("current_size") == [94, 60]
    match.pop("current_search_roi")
    match.update(matched=False, ambiguous=False, bbox=None, score=None, reason="workflow_image_current_size_changed")
    result = {"function_memory_proof": old, "judged_by": "runtime", "verdict": "uncertain"}
    assert validate_local_image_proof(plan, step, frame, result, library_root=tmp_path) == old
    with pytest.raises(ValueError, match="proof_changed"):
        validate_local_image_proof(plan, step, frame, {**result, "judged_by": "function_memory", "verdict": "success"},
                                   library_root=tmp_path)
