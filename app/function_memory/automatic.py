"""Derive reusable control regions from the original successful Runtime click."""
from io import BytesIO
from pathlib import Path

from app.core.json_snapshot import read_json_snapshot
from app.learning_memory.receipt_adapter import content_hash, resolve_execution_receipt
from .authoring import _image, inspect_runtime_step


def dispatched_point(data, source):
    """Return the actual window-relative click recorded by the input backend."""
    click = data.get("click_result") or {}
    point = data.get("selected_click_point")
    if (not isinstance(point, dict) or set(point) != {"x", "y"}
            or any(type(value) is not int for value in point.values())
            or data.get("selected_click_point_coordinate_space") != "capture_image_pixels"
            or click.get("clicked") is not True or click.get("window_point") != point
            or click.get("window_handle") != source["window_identity"]["handle"]):
        return None
    return point


def suggest_runtime_click(session_dir, execution_request_id, *, expected_source_fingerprint=None,
                          verified_plan_effect=False):
    """Use the dispatched window-pixel point, never an Agent's proposed point alone."""
    import cv2
    import numpy as np
    from PIL import Image
    from .teaching_proposal import _after_box, _anchor, _grid_at, _review, _target

    session = Path(session_dir)
    try:
        source = inspect_runtime_step(session, execution_request_id)
        if expected_source_fingerprint is not None and source["source_fingerprint"] != expected_source_fingerprint:
            return _review("runtime_click_source_changed")
        if source["action"]["kind"] != "click":
            return _review("runtime_action_is_variable")
        path = session / "responses" / (execution_request_id + ".json")
        original_receipt = read_json_snapshot(path)
        if content_hash(original_receipt) != source["receipt_sha256"]:
            return _review("runtime_click_source_changed")
        receipt, terminal = resolve_execution_receipt(original_receipt, path, execution_request_id)
        if terminal != source["terminal_receipt"]:
            return _review("runtime_click_source_changed")
        result = receipt["result"]
        data = result["response"]["data"]["result"]
        selected = dispatched_point(data, source)
        if selected is None:
            return _review("runtime_dispatched_point_unproven")
        frames = {view: {**source["event"][view], "image_size": {
            "width": source["frames"][view]["width"], "height": source["frames"][view]["height"]}}
            for view in ("before", "after")}
        live = data.get("live_capture") or {}
        before = frames["before"]
        if (not before.get("capture_id") or live.get("capture_id") != before["capture_id"]
                or live.get("image_size") != before.get("image_size")
                or live.get("window_rect") != before.get("window_rect")):
            return _review("runtime_click_capture_changed")
        raws, pixels = {}, {}
        for view, frame in frames.items():
            raws[view], _ = _image(session, frame)
            with Image.open(BytesIO(raws[view])) as image:
                pixels[view] = np.asarray(image.convert("RGB"))
        point = (selected["x"], selected["y"])
        original, after = pixels["before"], pixels["after"]
        if (original.shape != after.shape or not 0 <= point[0] < original.shape[1]
                or not 0 <= point[1] < original.shape[0] or _grid_at(original, point)):
            return _review("runtime_click_requires_current_selection")
        target = _target(original, raws["before"], before, point)
        if target is None:
            return _review("runtime_click_target_ambiguous")
        anchor = _anchor(original, after, raws["before"], before, point, target, after_raw=raws["after"])
        if anchor is None:
            return _review("runtime_click_context_ambiguous")
        completion = _after_box(frames, raws, pixels, point, target)
        if completion is None and not verified_plan_effect:
            return _review("runtime_click_result_unproven")
        if inspect_runtime_step(session, execution_request_id)["source_fingerprint"] != source["source_fingerprint"]:
            return _review("runtime_click_source_changed")
        return {"status": "suggested", "reason": "runtime_click_regions_verified",
                "boxes": {"target_bbox": target, "anchor_bbox": anchor, "after_bbox": completion},
                "source_fingerprint": source["source_fingerprint"]}
    except (OSError, KeyError, ValueError, TypeError, cv2.error):
        return _review("runtime_click_evidence_unavailable")
