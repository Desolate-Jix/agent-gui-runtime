"""Independent label identities cannot prove a responsive table's pair geometry."""
from copy import deepcopy

import pytest

from app.learning_memory import target_resolution


@pytest.mark.parametrize("anchor_shift,target_shift,matched", [
    (14, 0, False),  # Actual 1104 -> 1184 W3C Company/First Name displacement.
    (14, 14, True),  # A true shared displacement still uses the current target.
    (0, 8, True),
    (0, 9, False),  # Preserve the existing boundary; do not widen for one page.
])
def test_independent_current_hits_still_require_the_recorded_pair_geometry(
        monkeypatch, anchor_shift, target_shift, matched):
    old_size = {"width": 1104, "height": 552}
    frame = {"capture_id": "current-original", "sha256": "a" * 64,
        "image_size": {"width": 1184, "height": 552}}
    anchor = {"x": 352, "y": 119, "w": 76, "h": 18}
    target = {"x": 92, "y": 119, "w": 87, "h": 18}
    pair = [("context_anchor", {"kind": "template", "template_id": "company"}, anchor, old_size),
            ("target", {"kind": "template", "template_id": "first-name"}, target, old_size)]
    calls = []

    def unique_current_identity(library, locator, reference, current_frame, **options):
        calls.append(locator["template_id"])
        original, shift = ((anchor, anchor_shift) if locator["template_id"] == "company"
                           else (target, target_shift))
        current = {**original, "x": original["x"] + shift}
        # Give both image/label matchers their strongest possible identity
        # result. The separate relational gate must remain authoritative.
        return {"status": "matched", "candidate": {"bbox": current, "score": 1.0},
            "pixels_exact": True, "exact_pixels_preserved": True, "match_method": "row_image",
            "label": locator["template_id"], "reference_geometry": {
                "recorded_bbox": deepcopy(original), "current_bbox": current,
                "translation": {"x": shift, "y": 0}}}

    monkeypatch.setattr(target_resolution, "_template_match", unique_current_identity)
    result = target_resolution._resolve_button_pair(None, {"recipe_id": "pinned"}, frame,
        "Sort by First Name", pair)
    assert calls == ["company", "first-name"]
    assert (result["status"] == "matched") is matched
    if matched:
        assert result["candidate"]["bbox"]["x"] == target["x"] + target_shift
        assert result["candidate"]["click_point"]["x"] == target["x"] + target_shift + target["w"] // 2
        assert result["context_verified"] is True
    else:
        assert result["reason"] == "button_pair_geometry_changed"
        assert result["candidate"] is None and result["context_verified"] is False
