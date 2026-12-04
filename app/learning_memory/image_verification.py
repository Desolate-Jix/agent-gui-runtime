"""可选本地预期图像检查；只读观察，不重放输入。"""
from copy import deepcopy
from hashlib import sha256
from math import isfinite
from pathlib import Path
import re
from time import monotonic, sleep

import cv2
import numpy as np
from app.core.image_pixels import decode_pixels
from app.core.artifact_paths import read_artifact_bytes, resolved_artifact_path
from app.desktop_review.external_mapping import canonical_json_bytes


def validate_image_check(value) -> dict:
    fields = {"contract_version", "reference_sha256", "reference_size", "template_bbox", "search_roi", "threshold"}
    if (not isinstance(value, dict) or set(value) != fields
            or value["contract_version"] != "workflow_image_check.v1"
            or not isinstance(value["reference_sha256"], str)
            or re.fullmatch(r"[0-9a-f]{64}", value["reference_sha256"]) is None
            or type(value["threshold"]) is not float or not isfinite(value["threshold"])
            or not 0.5 <= value["threshold"] <= 1):
        raise ValueError("workflow_image_check_invalid")
    size = value["reference_size"]
    if not isinstance(size, list) or len(size) != 2 or any(type(n) is not int or n <= 0 for n in size):
        raise ValueError("workflow_image_size_invalid")
    for name in ("template_bbox", "search_roi"):
        box = value[name]
        if (not isinstance(box, list) or len(box) != 4 or any(type(n) is not int for n in box)
                or min(box[:2]) < 0 or min(box[2:]) <= 0
                or box[0] + box[2] > size[0] or box[1] + box[3] > size[1]):
            raise ValueError("workflow_image_bbox_invalid")
    if any(value["template_bbox"][i] > value["search_roi"][i] for i in (2, 3)):
        raise ValueError("workflow_image_search_roi_too_small")
    return deepcopy(value)


def _pixels(raw, check):
    decoded = decode_pixels(raw, expected_sha256=check["reference_sha256"],
                            changed_reason="workflow_image_reference_sha256_changed",
                            expected_format="PNG", expected_size=check["reference_size"],
                            metadata_reason="workflow_image_reference_size_invalid")
    pixels = decoded.pixels
    x, y, w, h = check["template_bbox"]
    template = pixels[y:y+h, x:x+w]
    if float(cv2.cvtColor(template, cv2.COLOR_RGB2GRAY).std()) < 5:
        raise ValueError("workflow_image_template_low_texture")
    return pixels


def load_reference_image(library, check) -> bytes:
    check = validate_image_check(check)
    root = getattr(library, "_artifact_root", None)
    if root is None:
        raise ValueError("workflow_image_artifact_root_missing")
    root = resolved_artifact_path(root)
    path = root / "desktop-review" / "evidence-objects" / (check["reference_sha256"] + ".png")
    if not resolved_artifact_path(path).is_relative_to(root):
        raise ValueError("workflow_image_reference_outside_library")
    raw = read_artifact_bytes(path)
    _pixels(raw, check)
    return raw


def _state_sensitive_scores(search, template):
    # Correlation removes channel means and contrast: a red failure state can
    # correlate perfectly with the same textured green success state. Restore
    # those statistics, retaining spatial correlation's tolerance for small
    # glyph/render offsets. Evaluate every location before ranking, so a
    # wrong-colour decoy cannot hide a genuine match elsewhere in the ROI.
    scores = cv2.matchTemplate(search, template, cv2.TM_CCOEFF_NORMED)
    rows, columns = scores.shape
    h, w = template.shape[:2]
    reference_mean = template.mean(axis=(0, 1))
    reference_deviation = template.std(axis=(0, 1))
    moment_error = np.zeros(scores.shape, dtype=np.float64)
    # Work one channel at a time; a large search ROI need not retain several
    # full-resolution float64 RGB intermediates. Never mutate cached pixels.
    for channel in range(3):
        means = cv2.boxFilter(search[:, :, channel], cv2.CV_64F, (w, h), anchor=(0, 0),
            normalize=True, borderType=cv2.BORDER_CONSTANT)[:rows, :columns]
        squares = cv2.sqrBoxFilter(search[:, :, channel], cv2.CV_64F, (w, h), anchor=(0, 0),
            normalize=True, borderType=cv2.BORDER_CONSTANT)[:rows, :columns]
        squares -= means * means
        np.maximum(squares, 0, out=squares)
        np.sqrt(squares, out=squares)
        squares -= reference_deviation[channel]
        np.square(squares, out=squares)
        means -= reference_mean[channel]
        np.square(means, out=means)
        moment_error += means
        moment_error += squares
    del means, squares
    moment_error /= 3
    np.sqrt(moment_error, out=moment_error)
    moment_error /= -255.0
    moment_error += 1.0
    # Both scores use the original configured threshold, with no relaxation.
    appearance = np.maximum(moment_error, 0).astype(scores.dtype)
    return np.minimum(scores, appearance)


def _search_roi(check, current_size):
    # A fixed-size result can stay put or move with the resized edge. Without
    # a verified layout anchor, search at most one template extent per axis.
    # A ribbon reflow or a different scale needs the Agent to inspect the frame.
    left, top, width, height = check["search_roi"]
    rw, rh = check["reference_size"]
    cw, ch = current_size
    tw, th = check["template_bbox"][2:]
    dx = max(-tw, min(tw, cw - rw))
    dy = max(-th, min(th, ch - rh))
    right = min(cw, left + width + max(0, dx))
    bottom = min(ch, top + height + max(0, dy))
    left = max(0, left + min(0, dx))
    top = max(0, top + min(0, dy))
    return [left, top, max(0, right - left), max(0, bottom - top)]


def _ambiguous_peaks(scores, threshold):
    peaks = (scores >= threshold) & (scores >= cv2.dilate(scores, np.ones((3, 3), np.uint8)))
    components, _ = cv2.connectedComponents(peaks.astype(np.uint8), connectivity=8)
    return components > 2


def match_image_check(check, reference_raw, current_frame, *, current_raw=None) -> dict:
    check = validate_image_check(check)
    proof = {"contract_version": "workflow_image_match.v1", "check_sha256": sha256(canonical_json_bytes(check)).hexdigest(),
             "reference_sha256": check["reference_sha256"], "capture_id": current_frame.get("capture_id"),
             "capture_sha256": current_frame.get("sha256"), "threshold": check["threshold"],
             "template_bbox": check["template_bbox"], "search_roi": check["search_roi"],
             "matched": False, "ambiguous": False, "bbox": None, "score": None, "reason": "image_unavailable"}
    try:
        reference = _pixels(reference_raw, check)
        raw = read_artifact_bytes(current_frame["image_path"]) if current_raw is None else current_raw
        size = [current_frame["image_size"][key] for key in ("width", "height")]
        if any(type(n) is not int or n <= 0 for n in size):
            raise ValueError("workflow_image_current_size_changed")
        decoded = decode_pixels(raw, expected_sha256=current_frame["sha256"],
                                changed_reason="workflow_image_capture_sha256_changed",
                                expected_format="PNG", expected_size=size,
                                metadata_reason="workflow_image_current_size_changed")
        current = decoded.pixels
        rect = current_frame["window_rect"]
        if (current_frame.get("roi") or len(rect) != 4 or any(type(n) is not int for n in rect)
                or [rect[2]-rect[0], rect[3]-rect[1]] != size):
            raise ValueError("workflow_image_window_geometry_changed")
        x, y, w, h = check["template_bbox"]
        rx, ry, rw, rh = _search_roi(check, size)
        if size != check["reference_size"]:
            proof.update(current_size=size, current_search_roi=[rx, ry, rw, rh])
        if rw < w or rh < h:
            raise ValueError("workflow_image_search_region_unavailable")
        template = reference[y:y+h, x:x+w]
        scores = _state_sensitive_scores(current[ry:ry+rh, rx:rx+rw], template)
        if not np.isfinite(scores).all():
            raise ValueError("workflow_image_score_invalid")
        _, score, _, location = cv2.minMaxLoc(scores)
        lx, ly = location
        proof.update(score=float(score), bbox=[rx+lx, ry+ly, w, h])
        # 仅合并相邻的同一峰；周期纹理中的重叠高分对象同样拒绝。
        proof["ambiguous"] = _ambiguous_peaks(scores, check["threshold"])
        if size != check["reference_size"] and score >= check["threshold"] and not proof["ambiguous"]:
            old_x, old_y, old_w, old_h = check["search_roi"]
            left, top = rx + lx, ry + ly
            if not (old_x <= left <= old_x + old_w - w and old_y <= top <= old_y + old_h - h):
                # A displaced match is inconclusive when an identical neighbour
                # already existed near the result in the teaching screenshot.
                ax, ay = max(0, x-w), max(0, y-h)
                reference_area = reference[ay:y+2*h, ax:x+2*w]
                proof["ambiguous"] = _ambiguous_peaks(_state_sensitive_scores(reference_area, template), check["threshold"])
        proof["matched"] = score >= check["threshold"] and not proof["ambiguous"]
        proof["reason"] = "image_matched" if proof["matched"] else "image_ambiguous" if proof["ambiguous"] else "image_not_matched"
    except (OSError, ValueError, KeyError, TypeError, cv2.error) as error:
        proof["reason"] = str(error)
    return proof


def image_proof_current(check, observation):
    check = validate_image_check(check)
    proof = observation.get("values", {}).get("image_check")
    if not isinstance(proof, dict):
        return False
    bbox = proof.get("bbox")
    roi = check["search_roi"]
    size = observation.get("image_size")
    if size is not None:
        if not isinstance(size, dict) or any(type(size.get(k)) is not int or size[k] <= 0 for k in ("width", "height")):
            return False
        size = [size["width"], size["height"]]
    if size is not None and size != check["reference_size"]:
        roi = _search_roi(check, size)
        if proof.get("current_size") != size or proof.get("current_search_roi") != roi:
            return False
    elif "current_search_roi" in proof or "current_size" in proof:
        return False
    return (observation.get("source") == "image_template"
            and proof.get("contract_version") == "workflow_image_match.v1"
            and proof.get("matched") is True and proof.get("ambiguous") is False
            and proof.get("check_sha256") == sha256(canonical_json_bytes(check)).hexdigest()
            and proof.get("reference_sha256") == check["reference_sha256"]
            and proof.get("capture_id") == observation.get("capture_id")
            and proof.get("capture_sha256") == observation.get("capture_sha256")
            and proof.get("threshold") == check["threshold"]
            and proof.get("template_bbox") == check["template_bbox"] and proof.get("search_roi") == check["search_roi"]
            and type(proof.get("score")) is float and isfinite(proof["score"])
            and check["threshold"] <= proof["score"] <= 1.000001
            and isinstance(bbox, list) and len(bbox) == 4 and all(type(n) is int for n in bbox)
            and bbox[2:] == check["template_bbox"][2:]
            and bbox[0] >= roi[0] and bbox[1] >= roi[1]
            and bbox[0]+bbox[2] <= roi[0]+roi[2] and bbox[1]+bbox[3] <= roi[1]+roi[3])


def observe_image_check(coordinator, *, target, identity, check, reference_raw):
    from .memory_observation import capture_memory_observation
    attempts = []
    frame = None
    anchor = None
    deadline = monotonic() + 2.0
    cancel = getattr(coordinator, '_cancel_wait', None)
    while True:
        if cancel is not None and cancel.is_set():
            attempts.append({'matched': False, 'reason': 'workflow_image_observation_cancelled'})
            break
        if monotonic() >= deadline:
            break
        try:
            frame, _ = capture_memory_observation(coordinator, target["handle"], target["process_id"], recipe=None)
            if cancel is not None and cancel.is_set():
                raise ValueError('workflow_image_observation_cancelled')
            if frame["window_identity"] != identity:
                raise ValueError("workflow_image_window_identity_changed")
            geometry = {key: deepcopy(frame.get(key)) for key in ("window_rect", "image_size", "window_identity", "application")}
            if anchor is not None and geometry != anchor:
                raise ValueError("workflow_image_observation_geometry_changed")
            anchor = geometry
            proof = match_image_check(check, reference_raw, frame)
            if cancel is not None and cancel.is_set():
                raise ValueError('workflow_image_observation_cancelled')
        except (OSError, ValueError) as error:
            attempts.append({"matched": False, "reason": str(error)})
            break
        attempts.append(proof)
        if proof["matched"] or proof["reason"] != "image_not_matched":
            break
        remaining = deadline - monotonic()
        if remaining <= 0:
            break
        # 等待可被既有取消事件唤醒，不新增动作或突破两秒捕获预算。
        delay = min(0.1, remaining)
        if cancel is not None:
            if cancel.wait(delay):
                attempts.append({'matched': False, 'reason': 'workflow_image_observation_cancelled'})
                break
        else:
            sleep(delay)
    if not attempts:
        attempts.append({'matched': False, 'reason': 'workflow_image_observation_timeout'})
    matched = bool(attempts[-1].get("matched"))
    return {"frame": frame, "scope_id": "image-check:" + sha256(canonical_json_bytes(check)).hexdigest(),
            "source": "image_template", "complete": matched, "reason": attempts[-1]["reason"],
            "values": {"image_check": attempts[-1]} if matched else {}, "evidence": {"attempts": attempts}}
