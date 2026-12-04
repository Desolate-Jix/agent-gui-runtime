"""Read-only visual box proposals for original manual click demonstrations.

These boxes describe pixels, not the meaning of the command or its business
result. The caller must still review the function and run the archived target
resolver before accepting them. No capture, input, OCR or model call is made.
"""
from copy import deepcopy
from io import BytesIO
from pathlib import Path, PureWindowsPath

import cv2
import numpy as np
from PIL import Image

from app.agent.native_identity import validate_native_identity_fact
from app.core.json_snapshot import read_json_snapshot
from app.learning_memory.button_contexts import _grid_at, extract_button_contexts
from app.learning_memory.image_verification import match_image_check
from app.operation.visual_asset_matching import match_visual_asset
from .authoring import _box, _image
from .demonstration import read_demonstration, validate_demonstration_action, validate_observed_click
from .recording import _identity


def _review(reason):
    return {"status": "needs_review", "reason": reason,
            "boxes": {"target_bbox": None, "anchor_bbox": None, "after_bbox": None}}


def _source(session, recording_id, event_id, *, observed=False):
    receipt, path = read_demonstration(session, recording_id, event_id, observed=observed)
    if not observed and (receipt.get("status") != "recorded" or receipt.get("action_executed") is not True
            or receipt.get("dispatch_attempted") is not True
            or receipt.get("observation_settled") is not True or receipt.get("gaps") != []
            or receipt.get("error") is not None):
        raise ValueError("incomplete_demonstration")
    identity = _identity(receipt.get("window_identity"))
    fact = validate_native_identity_fact(receipt.get("native_identity"),
        target_window_handle=identity["handle"], expected_process_id=identity["process_id"])
    if fact is None or fact["process_create_time"] != identity["process_create_time"]:
        raise ValueError("native_identity_invalid")
    application = {"executable_name": PureWindowsPath(fact["executable_path"]).name.casefold()}
    physical = validate_observed_click(receipt) if observed else validate_demonstration_action(receipt)
    frames, raws, pixels = {}, {}, {}
    for view in ("before", "after"):
        frame = deepcopy(receipt.get(view))
        if (type(frame) is not dict or frame.get("window_identity") != identity
                or frame.get("window_rect") != receipt.get("window_rect")
                or frame.get("application") != application):
            raise ValueError("frame_identity_changed")
        # _image verifies the original PNG digest and its session containment.
        frame["status"] = "referenced"
        raw, size = _image(session, frame)
        rect = frame["window_rect"]
        if (frame.get("image_size") != {"width": size[0], "height": size[1]}
                or type(rect) is not list or len(rect) != 4
                or any(type(value) is not int for value in rect)
                or [rect[2] - rect[0], rect[3] - rect[1]] != size):
            raise ValueError("frame_geometry_changed")
        with Image.open(BytesIO(raw)) as image:
            pixels[view] = np.array(image.convert("RGB"))
        frames[view], raws[view] = frame, raw
    if pixels["before"].shape != pixels["after"].shape:
        raise ValueError("frame_size_changed")
    x, y = physical["position"]
    height, width = pixels["before"].shape[:2]
    if not (0 <= x < width and 0 <= y < height):
        raise ValueError("click_outside_frame")
    return receipt, path, frames, raws, pixels, (x, y)


def _centered(point, size, shape):
    height, width = shape[:2]
    w, h = size
    x, y = point[0] - w // 2, point[1] - h // 2
    # Keep the center at the recorded click. Clipping a target at an edge would
    # silently move the production resolver's eventual click point.
    if x < 0 or y < 0 or x + w > width or y + h > height:
        return None
    return [int(x), int(y), int(w), int(h)]


def _crop(pixels, box):
    x, y, w, h = box
    return pixels[y:y+h, x:x+w]


def _unique(before, raw, frame, box):
    template = _crop(before, box)
    if float(cv2.cvtColor(template, cv2.COLOR_RGB2GRAY).std()) < 5:
        return False
    stream = BytesIO()
    Image.fromarray(template).save(stream, format="PNG")
    x, y, w, h = box
    height, width = before.shape[:2]
    left, top = max(0, x-80), max(0, y-80)
    # Use the maintained template matcher's production radius, score and gap.
    match = match_visual_asset(asset_id="teaching-proposal", template_path="proposal.png",
        target_image_path=frame["image_path"], label="", semantic_action="locate_control",
        template_raw=stream.getvalue(), target_raw=raw,
        allowed_region={"x": left, "y": top, "w": min(width, x+w+80)-left,
                        "h": min(height, y+h+80)-top},
        scales=(1.0,), methods=("gray_template",), min_score=.92, min_score_gap=.04)
    bbox = match.get("bbox") or {}
    return (match.get("matched") is True and match.get("ambiguous") is False
            and [bbox.get(key) for key in ("x", "y", "w", "h")] == box
            and sum(row["score"] >= .92 for row in match.get("top_candidates", [])) == 1)


def _target(before, raw, frame, point):
    for size in ((32, 24), (48, 32), (64, 48), (80, 56)):
        box = _centered(point, size, before.shape)
        if box is not None and _unique(before, raw, frame, box):
            return box
    return None


def _overlap(first, second):
    x, y, w, h = first
    sx, sy, sw, sh = second
    return x < sx+sw and sx < x+w and y < sy+sh and sy < y+h


def _verified_anchor(before, after, raw, frame, target, value):
    """Recheck extracted geometry against the proposal's original safeguards."""
    if type(value) is dict and set(value) == {"x", "y", "w", "h"}:
        value = [value[key] for key in ("x", "y", "w", "h")]
    try:
        box = _box(value, [before.shape[1], before.shape[0]], "anchor_bbox")
    except ValueError:
        return None
    center = (box[0]+box[2]//2, box[1]+box[3]//2)
    if _overlap(box, target) or _grid_at(before, center):
        return None
    delta = np.abs(_crop(before, box).astype(np.int16) - _crop(after, box).astype(np.int16))
    if float((delta.max(axis=2) > 12).mean()) > .005:
        return None
    return box if _unique(before, raw, frame, box) else None


def _anchor(before, after, raw, frame, point, target, *, after_raw):
    # The extractor only proposes source-pixel context, never command meaning.
    # Its candidates still pass the same stability and production uniqueness
    # checks as the existing local search before being shown to the Agent.
    contexts = extract_button_contexts(raw, after_raw, target_bbox=target, limit=3)
    if type(contexts) is dict and contexts.get("status") == "ready":
        candidates = contexts.get("candidates")
        if type(candidates) is list:
            for candidate in candidates[:3]:
                if type(candidate) is not dict:
                    continue
                box = _verified_anchor(before, after, raw, frame, target, candidate.get("bbox"))
                if box is not None:
                    return box
    # Nearby independent visual context, ordered by distance from the command.
    # Preserve a previously supported proposal only when it independently
    # passes all original checks; an extractor miss is never evidence itself.
    offsets = ((-64, 0), (64, 0), (0, -48), (0, 48), (-112, 0), (112, 0),
               (-80, -48), (80, -48), (-80, 48), (80, 48), (0, -96), (0, 96))
    for size in ((40, 24), (64, 32), (80, 48)):
        for dx, dy in offsets:
            center = (point[0]+dx, point[1]+dy)
            box = _centered(center, size, before.shape)
            if box is not None:
                verified = _verified_anchor(before, after, raw, frame, target, box)
                if verified is not None:
                    return verified
    return None


def _after_box(frames, raws, pixels, point, target):
    before, after = pixels["before"], pixels["after"]
    changed = np.abs(before.astype(np.int16) - after.astype(np.int16)).max(axis=2) > 24
    if int(changed.sum()) < 12:
        return None
    # A hover/focus/pressed highlight on the command itself is not a completion
    # witness. Keep the whole immediate control neighborhood out of this search.
    half_w, half_h = max(48, target[2]), max(48, target[3])
    excluded = [point[0]-half_w, point[1]-half_h, half_w*2, half_h*2]
    boxes = []
    connected = cv2.dilate(changed.astype(np.uint8), np.ones((3, 3), np.uint8))
    count, _, stats, _ = cv2.connectedComponentsWithStats(connected, 8)
    components = sorted(stats[1:count], key=lambda row:
        (max(int(row[0])-point[0], 0, point[0]-int(row[0]+row[2])) ** 2
         + max(int(row[1])-point[1], 0, point[1]-int(row[1]+row[3])) ** 2))
    for x, y, w, h, area in components[:20]:
        if area < 12 or w > 160 or h > 120:
            continue
        left, top = max(0, int(x)-4), max(0, int(y)-4)
        right, bottom = min(after.shape[1], int(x+w)+4), min(after.shape[0], int(y+h)+4)
        boxes.append([left, top, right-left, bottom-top])
    for box in boxes:
        if min(box[2:]) < 12 or int(_crop(changed, box).sum()) < 12 or _overlap(box, excluded):
            continue
        center = (box[0]+box[2]//2, box[1]+box[3]//2)
        if (center[0]-point[0])**2 + (center[1]-point[1])**2 > 240**2:
            continue
        if _grid_at(before, center) or _grid_at(after, center):
            continue
        check = {"contract_version": "workflow_image_check.v1",
            "reference_sha256": frames["after"]["sha256"],
            "reference_size": [after.shape[1], after.shape[0]],
            "template_bbox": box, "search_roi": box, "threshold": .95}
        proofs = [match_image_check(check, raws["after"], frames[view], current_raw=raws[view])
                  for view in ("before", "after")]
        if proofs[1]["matched"] and proofs[0]["reason"] == "image_not_matched":
            return box
    return None


def propose_recorded_click(session_dir, recording_id, event_id, *, observed=False):
    """Suggest three visual boxes, or explicitly ask for Agent interpretation.

    ``suggested`` is an offline proposal only: it cannot prove command semantics,
    activate a memory or authorize input. Invalid/missing source evidence and
    ambiguous images leave every box unset; no source or library file is written.
    """
    session = Path(session_dir).resolve()
    try:
        receipt, path, frames, raws, pixels, point = _source(session, recording_id, event_id, observed=observed)
        before, after = pixels["before"], pixels["after"]
        if _grid_at(before, point):
            return _review("点击位于重复表格或单元格区域，需 Agent 确认本次数据与选区，不能按固定功能按钮学习。")
        target = _target(before, raws["before"], frames["before"], point)
        if target is None:
            return _review("点击附近图像缺少可唯一定位的稳定细节，需 Agent 判断目标控件。")
        anchor = _anchor(before, after, raws["before"], frames["before"], point, target,
            after_raw=raws["after"])
        if anchor is None:
            return _review("未找到与目标分离且前后稳定的局部参照，需 Agent 选择功能上下文。")
        completion = _after_box(frames, raws, pixels, point, target)
        if completion is None:
            return _review("未找到目标之外可复用的局部完成证据；悬停高亮或表格变化需 Agent 确认功能效果与完成条件。")
        # Do not bind a computed proposal to a receipt rewritten during analysis.
        if read_json_snapshot(path) != receipt:
            raise ValueError("demonstration_changed")
        for view in ("before", "after"):
            if _image(session, frames[view])[0] != raws[view]:
                raise ValueError("image_changed")
        return {"status": "suggested",
            "reason": "已找到点击附近的唯一目标、独立稳定参照和局部状态变化；功能含义仍需 Agent 核对。",
            "boxes": {"target_bbox": target, "anchor_bbox": anchor, "after_bbox": completion}}
    except (OSError, ValueError, KeyError, TypeError, cv2.error):
        return _review("原始点击记录或前后图像无法核验，需 Agent 检查录制证据。")


__all__ = ["propose_recorded_click"]
