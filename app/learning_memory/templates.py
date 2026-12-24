"""固定控件的局部图像记忆；只返回绑定截图的定位结果，不派发输入。"""
from io import BytesIO
from pathlib import Path
import hashlib
import math
import re

from app.core.artifact_paths import artifact_io_path, read_artifact_bytes, resolved_artifact_path
from app.core.json_snapshot import read_json_snapshot
from app.desktop_review.external_mapping import canonical_json_bytes
from app.desktop_review.workspace import _write_immutable
from .receipt_adapter import content_hash


def validate_request(request):
    common = {"action", "learning_id"}
    fields = {"save": {"interface_id", "version_id", "region_id", "padding", "radius"},
              "list": {"interface_id", "version_id"},
              "locate": {"template_id", "event_id", "view", "frame_sha256",
                         "interface_key", "state_key"}}
    action = request.get("action")
    if not isinstance(action, str) or action not in fields or set(request) - common - fields[action]:
        raise ValueError("invalid learning_template action or fields")
    if action in {"save", "list"}:
        for field, pattern in (("interface_id", r"interface-[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"),
                               ("version_id", r"interface-version-[0-9a-f]{64}")):
            if not isinstance(request.get(field), str) or not re.fullmatch(pattern, request[field]):
                raise ValueError(field + " must identify a pinned interface version")
    if action == "save":
        if not isinstance(request.get("region_id"), str) or not request["region_id"].strip():
            raise ValueError("region_id is required")
        for field, default, lower, upper in (("padding", 6, 0, 32), ("radius", 80, 0, 512)):
            value = request.get(field, default)
            if type(value) is not int or not lower <= value <= upper:
                raise ValueError(f"{field} must be {lower}..{upper} pixels")
    if action == "locate":
        for field, pattern in (("template_id", r"template-[0-9a-f]{64}"),
                               ("event_id", r"[a-z0-9][a-z0-9_-]{0,79}"),
                               ("frame_sha256", r"[0-9a-f]{64}"),
                               ("interface_key", r"[a-z0-9][a-z0-9_-]{0,79}"),
                               ("state_key", r"[a-z0-9][a-z0-9_-]{0,79}")):
            if not isinstance(request.get(field), str) or not re.fullmatch(pattern, request[field]):
                raise ValueError("invalid " + field)
        if request.get("view") not in {"before", "after"}:
            raise ValueError("view must be before or after")
    return request


def _root(library):
    return library._artifact_root / "desktop-review" / "control-templates"


def _load(library, identity):
    if not re.fullmatch(r"template-[0-9a-f]{64}", identity):
        raise ValueError("invalid template_id")
    value = read_json_snapshot(_root(library) / (identity + ".json"))
    if "template-" + content_hash(value) != identity:
        raise ValueError("template descriptor digest mismatch")
    return value


def save_template(library, request):
    from PIL import Image
    from app.desktop_review.interface_content import InterfaceContentService
    InterfaceContentService(library)._require_active(request["interface_id"])
    content = library.load_interface_content(request["interface_id"], request["version_id"])
    if content["source"].get("kind") != "execution_memory_v1":
        raise ValueError("template learning requires receipt-backed interface content")
    matches = [row for row in content["content"]["regions"] if row["region_id"] == request["region_id"]]
    if len(matches) != 1:
        raise ValueError("region is absent or ambiguous in this interface version")
    evidence = library.load_interface_content_evidence(content["interface_id"], content["version_id"])
    raw = read_artifact_bytes(library._artifact_file(evidence["image_path"], "模板原图"))
    if hashlib.sha256(raw).hexdigest() != evidence["sha256"]:
        raise ValueError("template source image changed")
    x, y, w, h = matches[0]["bbox"]
    x0, y0, x1, y1 = math.floor(x), math.floor(y), math.ceil(x+w), math.ceil(y+h)
    with Image.open(BytesIO(raw)) as image:
        image = image.convert("RGB")
        if not (0 <= x0 < x1 <= image.width and 0 <= y0 < y1 <= image.height):
            raise ValueError("target region is outside its source image")
        pad = request.get("padding", 6)
        left, top = max(0, x0-pad), max(0, y0-pad)
        right, bottom = min(image.width, x1+pad), min(image.height, y1+pad)
        cropped = image.crop((left, top, right, bottom))
        stream = BytesIO()
        cropped.save(stream, format="PNG")
        png = stream.getvalue()
        value = {"contract_version": "memory_control_template_v1",
            "interface_id": content["interface_id"], "version_id": content["version_id"],
            "content_sha256": content["content_sha256"], "region_id": request["region_id"],
            "interface_key": content["source"]["interface_key"], "state_key": content["source"]["state_key"],
            "label": matches[0]["name"], "source_image_sha256": evidence["sha256"],
            "viewport_size": {"width": image.width, "height": image.height},
            "crop_bbox": [left, top, right-left, bottom-top],
            "target_offset": [x0-left, y0-top, x1-x0, y1-y0],
            "radius": request.get("radius", 80), "min_score": 0.92,
            "png_sha256": hashlib.sha256(png).hexdigest()}
    identity = "template-" + content_hash(value)
    _write_immutable(_root(library) / (value["png_sha256"] + ".png"), png)
    _write_immutable(_root(library) / (identity + ".json"), canonical_json_bytes(value) + b"\n")
    return {"template_id": identity, **value, "input_executed": False}


def list_templates(library, request):
    values = []
    for path in sorted(artifact_io_path(_root(library)).glob("template-*.json")):
        value = _load(library, path.stem)
        if (value["interface_id"], value["version_id"]) == (request["interface_id"], request["version_id"]):
            values.append({"template_id": path.stem, "region_id": value["region_id"], "label": value["label"]})
    return {"templates": values, "input_executed": False}


def template_evidence(library, identity):
    value = _load(library, identity)
    content = library.load_interface_content(value["interface_id"], value["version_id"])
    return _template_evidence(library, identity, value, content)


def _template_evidence(library, identity, value, content):
    """Check a descriptor against this locked read's already validated content.

    A recipe's target and anchors share one pinned interface version. Reusing
    that same authenticated content within its evidence check avoids loading
    the complete revision/source chain once more for every template. Nothing
    persists beyond this read; PNG bytes are still read and hashed each time.
    """
    if (content["interface_id"] != value["interface_id"] or content["version_id"] != value["version_id"]
            or content["content_sha256"] != value["content_sha256"]
            or content["source"]["screenshot_sha256"] != value["source_image_sha256"]):
        raise ValueError("template source version no longer matches its descriptor")
    digest = value["png_sha256"]
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError("invalid template image digest")
    path = _root(library) / (digest + ".png")
    raw = read_artifact_bytes(path)
    if not raw.startswith(b"\x89PNG\r\n\x1a\n") or hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError("template PNG changed or is invalid")
    return {"template_id": identity, **value,
            "image_path": path.relative_to(library._artifact_root).as_posix()}


def locate_template(library, events, learning_id, request):
    event = events._event(learning_id, request["event_id"])
    frame = event[request["view"]]
    if not frame.get("image_path"):
        raise ValueError("selected event has no image")
    path = Path(frame["image_path"])
    path = resolved_artifact_path(path if path.is_absolute() else events.session / path)
    path.relative_to(resolved_artifact_path(events.session))
    return match_template_frame(library, request, path, frame)


def _button_label_match(library, value, current_raw, band, *, row_shift=0, image_hit=None):
    """Return current label pixels and the same label's recorded correspondence."""
    from PIL import Image
    from .button_text import match_button_text

    ref = library.load_interface_content_evidence(value["interface_id"], value["version_id"])
    source = read_artifact_bytes(library._artifact_file(ref["image_path"], "按钮原图"))
    if hashlib.sha256(source).hexdigest() != value["source_image_sha256"]:
        raise ValueError("button label source image changed")
    cx, cy, _, _ = value["crop_bbox"]
    ox, oy, w, h = value["target_offset"]
    x, y = cx + ox, cy + oy
    with Image.open(BytesIO(source)) as original, Image.open(BytesIO(current_raw)) as current:
        left, top = max(0, x - 7), max(0, y - 7)
        original_region = (left, top, min(original.width, x+w+7), min(original.height, y+h+7))
        current_region = (band["x"], band["y"], band["x"]+band["w"], band["y"]+band["h"])
        before, now = BytesIO(), BytesIO()
        original.crop(original_region).save(before, format="PNG")
        current.crop(current_region).save(now, format="PNG")
        exact = None
        if image_hit is not None:
            bx, by = image_hit["x"], image_hit["y"]
            if (original.crop((x, y, x+w, y+h)).convert("RGB").tobytes()
                    == current.crop((bx, by, bx+w, by+h)).convert("RGB").tobytes()):
                exact = (bx-band["x"], by-band["y"], w, h)
    result = match_button_text(before.getvalue(), now.getvalue(), recorded_to_current_y=top+row_shift-band["y"],
                               exact_control_bbox=exact)
    if result["status"] != "matched":
        return result, None
    ax, ay, aw, ah = result["recorded_label_bbox"]
    bx, by, bw, bh = result["current_label_bbox"]
    # The margin helps read clipped glyphs, but a neighbouring label cannot
    # establish the recorded target's identity.
    lx, ly = left + ax, top + ay
    overlap = max(0, min(lx+aw, x+w) - max(lx, x)) * max(0, min(ly+ah, y+h) - max(ly, y))
    if aw <= 0 or ah <= 0 or overlap < .75 * aw * ah:
        return {**result, "status": "not_matched", "reason": "recorded_label_outside_target"}, None
    recorded = {"x": lx, "y": ly, "w": aw, "h": ah}
    current = {"x": band["x"]+bx, "y": band["y"]+by, "w": bw, "h": bh}
    if not (bw > 0 and bh > 0 and band["x"] <= current["x"] < current["x"]+bw <= band["x"]+band["w"]
            and band["y"] <= current["y"] < current["y"]+bh <= band["y"]+band["h"]):
        return {**result, "status": "not_matched", "reason": "current_label_geometry_invalid"}, None
    return result, {"bbox": current, "reference_geometry": _correspondence(recorded, current)}


def _correspondence(recorded, current):
    return {"recorded_bbox": dict(recorded), "current_bbox": dict(current),
        "translation": {"x": round(current["x"]+current["w"]/2-recorded["x"]-recorded["w"]/2),
                        "y": round(current["y"]+current["h"]/2-recorded["y"]-recorded["h"]/2)}}


def _label_agrees_with_image(geometry, recorded_target, current_target):
    """Two independently located identities must refer to the same current object."""
    current = geometry["current_bbox"]
    overlap = max(0, min(current["x"]+current["w"], current_target["x"]+current_target["w"])
                  - max(current["x"], current_target["x"])) * max(
        0, min(current["y"]+current["h"], current_target["y"]+current_target["h"])
        - max(current["y"], current_target["y"]))
    visual = _correspondence(recorded_target, current_target)["translation"]
    return (overlap >= .75 * current["w"] * current["h"]
            and abs(geometry["translation"]["x"]-visual["x"]) <= 8
            and abs(geometry["translation"]["y"]-visual["y"]) <= 8)


def match_template_frame(library, request, path, frame, *, button_row=False, near_button_row=False,
                         require_recorded_viewport=False, preserve_exact_pixels=False, shifted_button_row=False):
    from PIL import Image
    from app.core.image_pixels import decode_pixels
    from app.operation.visual_asset_matching import match_visual_asset
    from app.desktop_review.interface_content import InterfaceContentService
    value = _load(library, request["template_id"])
    InterfaceContentService(library)._require_active(value["interface_id"])
    content = library.load_interface_content(value["interface_id"], value["version_id"])
    if content["content_sha256"] != value["content_sha256"]:
        raise ValueError("template pinned content digest mismatch")
    base = {"template_id": request["template_id"], "label": value["label"], "input_executed": False,
            "can_authorize_click": False, "coordinate_space": "capture_image_pixels",
            "interface_identity_verified": False, "identity_basis": "agent_supplied",
            "search_scope": "near_recorded_window_position", "automatic_retry_allowed": False}
    if (value["interface_key"], value["state_key"]) != (request["interface_key"], request["state_key"]):
        return {**base, "status": "interface_mismatch", "candidate": None}
    if frame.get("sha256") != request["frame_sha256"] or not frame.get("image_path"):
        raise ValueError("frame binding is missing or differs from selected evidence")
    raw = read_artifact_bytes(path)
    if hashlib.sha256(raw).hexdigest() != request["frame_sha256"]:
        raise ValueError("current frame digest mismatch")
    template_path = _root(library) / (value["png_sha256"] + ".png")
    png = read_artifact_bytes(template_path)
    if hashlib.sha256(png).hexdigest() != value["png_sha256"]:
        raise ValueError("template PNG digest mismatch")
    with Image.open(BytesIO(raw)) as image:
        size = {"width": image.width, "height": image.height}
    base.update(frame_sha256=request["frame_sha256"], event_id=request.get("event_id"), viewport_size=size,
                expected_viewport_size=dict(value["viewport_size"]))
    if require_recorded_viewport and size != value["viewport_size"]:
        return {**base, "status": "viewport_changed_relearn_required", "candidate": None}
    try:
        gray = decode_pixels(png, mode="gray").pixels
    except ValueError:
        gray = None
    if gray is None or float(gray.std()) < 5.0:
        return {**base, "status": "template_has_insufficient_detail", "candidate": None}
    x, y, w, h = value["crop_bbox"]
    radius = value["radius"]
    left, top = max(0, x-radius), max(0, y-radius)
    roi = {"x": left, "y": top, "w": min(size["width"], x+w+radius)-left,
           "h": min(size["height"], y+h+radius)-top}
    if shifted_button_row:
        # Only a paired button resolver can authorize this search. Keep the
        # recorded vertical radius and check the full width for duplicates.
        if not button_row or near_button_row or preserve_exact_pixels or size != value["viewport_size"]:
            raise ValueError("shifted row requires an unchanged button viewport")
        roi.update(x=0, w=size["width"])
        base["search_scope"] = "nearby_control_rows"
    elif button_row or near_button_row:
        top = max(0, y-8)
        roi.update(y=top, h=min(size["height"], y+h+8)-top)
        # A resized window can expose a second copy outside the recorded
        # neighbourhood. Check the current row even for the exact-image pass.
        if button_row or size != value["viewport_size"]:
            roi.update(x=0, w=size["width"])
            base["search_scope"] = "demonstrated_control_row"
        else:
            base["search_scope"] = "near_demonstrated_control_row"
    if roi["w"] <= 0 or roi["h"] <= 0:
        # An empty intersection must not become an unconstrained visual search.
        return {**base, "status": "not_found", "candidate": None,
                "diagnostics": {"failure_reason": "search_region_outside_current_frame"}}
    result = match_visual_asset(asset_id=request["template_id"], template_path=template_path,
        target_image_path=path, label=value["label"], semantic_action="locate_control",
        allowed_region=roi, scales=(1.0,), methods=("gray_template",),
        min_score=value["min_score"], min_score_gap=0.04, viewport_size=size,
        template_raw=png, target_raw=raw)
    candidates = result.get("top_candidates", [])
    ambiguous = result.get("ambiguous", False) or sum(row["score"] >= value["min_score"] for row in candidates) > 1
    box = result["bbox"] if result.get("matched") and not ambiguous else None
    score = result.get("match_score", 0.0)
    ox, oy, tw, th = value["target_offset"]
    recorded_target = {"x": x+ox, "y": y+oy, "w": tw, "h": th}
    bbox = {"x": box["x"]+ox, "y": box["y"]+oy, "w": tw, "h": th} if box is not None else None
    if bbox is not None:
        base["reference_geometry"] = _correspondence(recorded_target, bbox)
    if near_button_row or button_row and preserve_exact_pixels and size != value["viewport_size"]:
        base["pixels_exact"] = False
        if box is not None:
            with Image.open(BytesIO(raw)) as current, Image.open(BytesIO(png)) as original:
                crop = current.crop((box["x"], box["y"], box["x"]+box["w"], box["y"]+box["h"]))
                base["pixels_exact"] = crop.convert("RGB").tobytes() == original.convert("RGB").tobytes()
    if button_row:
        base["match_method"] = "row_image"
        if not ambiguous and (not shifted_button_row or box is not None):
            shift = 0
            if shifted_button_row:
                # The visual hit proposes a row, never a click on its own.
                # Read the full width of that row with the usual OCR limits.
                base["row_translation"] = base["reference_geometry"]["translation"]
                shift = box["y"] - y
                top = max(0, box["y"]-8)
                roi.update(y=top, h=min(size["height"], box["y"]+h+8)-top)
            reading, label = _button_label_match(library, value, raw, roi, row_shift=shift, image_hit=bbox)
            base["local_ocr_used"] = reading.get("local_ocr_used", False)
            text_status = reading.get("recorded_text_status", "unknown")
            base["text_identity"] = {"status": reading["status"], "reason": reading.get("reason"),
                                     "recorded_text_status": text_status}
            if reading.get("control_reread"):
                base["text_identity"].update(control_reread=True, band_confidence=reading["band_confidence"])
            ambiguous = reading["status"] == "ambiguous"
            if text_status == "present" and label is not None:
                if bbox is not None and not _label_agrees_with_image(label["reference_geometry"], recorded_target, bbox):
                    base["text_identity"]["status"] = "not_matched"
                    base["text_identity"]["reason"] = "image_label_geometry_mismatch"
                    bbox = None
                else:
                    base["match_method"] = "row_image" if bbox is not None else "row_text"
                    bbox = label["bbox"]
                    base["reference_geometry"] = label["reference_geometry"]
                    score = min(score, reading["confidence"]) if box is not None else reading["confidence"]
                    base["label"] = reading["label"]
            elif shifted_button_row:
                bbox = None
            elif text_status != "absent" or reading["status"] != "not_matched":
                # An uncertain reading of the teaching image cannot disprove
                # a byte-identical current control. This evidence is available
                # only to resized function pairs: their caller must establish
                # two independent exact matches and unchanged relative geometry.
                # Never use it to override ambiguous text or a failed current
                # reading of a confidently established original label.
                source_unreadable = reading.get("reason") in {
                    "recorded_label_uncertain", "recorded_label_unreadable"} or (
                    reading.get("reason") == "local_ocr_failed" and text_status == "unknown")
                if preserve_exact_pixels and size != value["viewport_size"] and not ambiguous and source_unreadable:
                    from .button_glyphs import match_button_glyphs
                    with Image.open(BytesIO(raw)) as current:
                        band = BytesIO()
                        current.crop((roi["x"], roi["y"], roi["x"]+roi["w"], roi["y"]+roi["h"])).save(band, format="PNG")
                    glyphs = match_button_glyphs(png, band.getvalue(), recorded_to_current_y=y-roi["y"])
                    base["glyph_identity"] = {key: glyphs[key] for key in ("status", "reason")}
                    if glyphs["status"] == "matched":
                        gx, gy, gw, gh = glyphs["recorded_bbox"]
                        bx, by, bw, bh = glyphs["current_bbox"]
                        recorded_glyph = {"x": x+gx, "y": y+gy, "w": gw, "h": gh}
                        current_glyph = {"x": roi["x"]+bx, "y": roi["y"]+by, "w": bw, "h": bh}
                        if not (recorded_target["x"] <= recorded_glyph["x"]
                                and recorded_glyph["x"]+gw <= recorded_target["x"]+recorded_target["w"]
                                and recorded_target["y"] <= recorded_glyph["y"]
                                and recorded_glyph["y"]+gh <= recorded_target["y"]+recorded_target["h"]):
                            bbox = None
                        else:
                            base["glyphs_exact"] = True
                            if base.get("pixels_exact"):
                                base["exact_pixels_preserved"] = True
                            else:
                                bbox, score = current_glyph, 1.0
                                base["match_method"] = "row_glyphs"
                                base["reference_geometry"] = _correspondence(recorded_glyph, current_glyph)
                    else:
                        ambiguous = glyphs["status"] == "ambiguous"
                        if base.get("pixels_exact") and not ambiguous:
                            base["exact_pixels_preserved"] = True
                        else:
                            bbox = None
                else:
                    bbox = None
            if bbox is None:
                base.pop("reference_geometry", None)
            if label is not None:
                base["label"] = reading["label"]
    # 匹配使用已核验的 bytes 快照；结束后仍检查文件变化，不把过期结果绑定到原事件。
    if hashlib.sha256(read_artifact_bytes(path)).hexdigest() != request["frame_sha256"]:
        raise ValueError("frame changed during matching")
    if hashlib.sha256(read_artifact_bytes(template_path)).hexdigest() != value["png_sha256"]:
        raise ValueError("template changed during matching")
    candidate = None
    if bbox is not None:
        candidate = {"bbox": bbox, "click_point": {"x": bbox["x"]+bbox["w"]//2, "y": bbox["y"]+bbox["h"]//2},
            "capture_id": frame.get("capture_id") or frame.get("frame_id") or request["frame_sha256"],
            "viewport_size": size, "source": "memory_control_template_v1",
            "freshness": "recorded_capture_requires_live_recheck", "score": score}
    return {**base, "status": "matched" if candidate else "ambiguous" if ambiguous else "not_found",
        "candidate": candidate, "diagnostics": {key: result.get(key) for key in
            ("match_score", "score_gap_to_second", "top_candidates", "failure_reason", "elapsed_ms")},
        "next": "Agent must confirm current interface and recheck capture/window freshness before using the existing executor. No match: inspect evidence and decide whether fresh recognition is needed; never click stored coordinates."}
