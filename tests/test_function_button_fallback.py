"""Replay receipt-authored button recipes through the public, input-free resolver."""
from copy import deepcopy
from hashlib import sha256
from io import BytesIO
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw
import pytest

from app.core.json_snapshot import write_json_snapshot
from app.function_memory.authoring import propose_step
from app.learning_memory.target_resolution import resolve_target_recipe
from app.learning_memory.templates import match_template_frame
from app.learning_memory.workspace import MemoryWorkspace


@pytest.fixture
def button_scene(tmp_path, request, monkeypatch):
    session, root = tmp_path / "session", tmp_path / "library"
    for name in ("responses", "captures", "agent-commands"):
        (session / name).mkdir(parents=True)
    identity = {"handle": 11, "process_id": 22, "process_create_time": 33.0}
    application = {"executable_name": "Records.exe"}
    mode = getattr(request, "param", None)
    wide = mode == "wide_labelled"
    target_box = [160, 54, 120, 32] if wide else [118, 54, 34, 24]
    anchor_box = [30, 105 if mode == "different_rows" else 54, 40, 32 if wide else 24]
    viewport = (800 if wide else 640, 240)
    rng = np.random.default_rng(278)
    target = rng.integers(0, 180, (target_box[3], target_box[2], 3), dtype=np.uint8)
    anchor = rng.integers(0, 180, (anchor_box[3], anchor_box[2], 3), dtype=np.uint8)
    if mode in {"labelled", "wide_labelled"}:
        label = Image.new("RGB", tuple(target_box[2:]), (235, 235, 235))
        if wide:
            label.paste(Image.fromarray(target[:, :82]), (0, 0))
        ImageDraw.Draw(label).text((85, 10) if wide else (3, 5), "Open", fill=(20, 20, 20))
        target = np.asarray(label).copy()
    else:
        monkeypatch.setattr("app.learning_memory.button_text._read_rows", lambda *_: ())

    def pixels(*, targets=None, anchors=None, target_patch=None, size=None):
        size = size or viewport
        targets = (tuple(target_box[:2]),) if targets is None else targets
        anchors = (tuple(anchor_box[:2]),) if anchors is None else anchors
        image = np.full((size[1], size[0], 3), 235, np.uint8)
        for x, y in targets:
            patch = target if target_patch is None else target_patch
            image[y:y+patch.shape[0], x:x+patch.shape[1]] = patch
        for x, y in anchors:
            image[y:y+anchor.shape[0], x:x+anchor.shape[1]] = anchor
        return image

    def frame(name, image):
        path = session / "captures" / (name + ".png")
        Image.fromarray(image).save(path)
        return {"capture_id": name, "image_path": str(path),
            "sha256": sha256(path.read_bytes()).hexdigest(),
            "image_size": {"width": image.shape[1], "height": image.shape[0]},
            "window_size": {"width": image.shape[1], "height": image.shape[0]},
            "window_identity": deepcopy(identity), "window_rect": [0, 0, image.shape[1], image.shape[0]],
            "application": deepcopy(application)}

    before_pixels = pixels()
    after_pixels = before_pixels.copy()
    after_pixels[150:174, 400:440] = rng.integers(0, 180, (24, 40, 3), dtype=np.uint8)
    before, after = frame("before", before_pixels), frame("after", after_pixels)
    receipt = {"status": "returned", "command": {"kind": "step", "operation": "execute_recognition_plan",
        "request": {"goal": "Open record", "click_kind": "single"}},
        "result": {"contract_version": "local_direct_step_v1", "phase": "returned", "action_executed": True,
            "capture": deepcopy(before), "observation": {"status": "captured", "capture": deepcopy(after)},
            "response": {"success": True, "data": {"result": {"execution_path": {"action_executed": True}}}}},
        "observation": deepcopy(after)}
    write_json_snapshot(session / "responses" / "input-one.json", receipt)
    candidate = propose_step(session, root, {"execution_request_id": "input-one",
        "target_bbox": target_box, "anchor_bbox": anchor_box, "after_bbox": [400, 150, 40, 24]})
    action = candidate["step"]["action"]
    reference = action["target_memory"]

    def resolve(image, *, observations=None):
        current = frame("current", image)
        with MemoryWorkspace(root) as library:
            result = resolve_target_recipe(library, reference, frame=current,
                observations=observations or {}, bindings={"action": deepcopy(action)})
        return result, current

    return {"root": root, "candidate": candidate, "action": action, "reference": reference,
        "pixels": pixels, "frame": frame, "resolve": resolve, "target": target, "anchor": anchor,
        "target_box": target_box, "anchor_box": anchor_box}


def test_same_size_hover_keeps_ocr_failure_and_image_score_without_click(button_scene, monkeypatch):
    scene = button_scene
    hover = scene["target"] + 7
    pixels = scene["pixels"](target_patch=hover)
    def unavailable(*args):
        raise ImportError("backend not installed")
    monkeypatch.setattr("app.learning_memory.button_text._read_rows", unavailable)
    result, _ = scene["resolve"](pixels)
    assert result["status"] == "miss" and result["candidate"] is None
    detail, = result["evidence"]["matcher_diagnostics"]
    assert detail["text_reason"] == "local_ocr_failed"
    assert detail["role"] == "context_anchor" and detail["image_match_score"] > .99
    assert "backend not installed" not in str(detail)
    # The normal path still accepts these exact unchanged source pixels without OCR.
    exact, _ = scene["resolve"](scene["pixels"]())
    assert exact["status"] == "matched" and exact["context_verified"]


@pytest.mark.parametrize("offset", [170, 300])
def test_receipt_authored_same_row_buttons_relocate_beyond_original_radius(button_scene, offset, monkeypatch):
    reads = []
    def no_label(png, *_):
        with Image.open(BytesIO(png)) as image:
            reads.append(image.size)
        return ()
    monkeypatch.setattr("app.learning_memory.button_text._read_rows", no_label)
    scene = button_scene
    image = scene["pixels"](targets=((118+offset, 54),), anchors=((30+offset, 54),))
    result, frame = scene["resolve"](image)
    # Replaying the unchanged stored template demonstrates why the fallback
    # is necessary; the learned radius and viewport remain exactly as authored.
    with MemoryWorkspace(scene["root"]) as library:
        legacy = match_template_frame(library, {"template_id": scene["candidate"]["templates"]["target"]["template_id"],
            "interface_key": scene["reference"]["interface_key"], "state_key": "before",
            "frame_sha256": frame["sha256"]}, Path(frame["image_path"]), frame)
    assert legacy["status"] == "not_found"
    assert result["status"] == "matched"
    assert result["context_verified"] is True
    assert result["candidate"]["bbox"] == {"x": 118+offset, "y": 54, "w": 34, "h": 24}
    assert result["candidate"]["click_point"] == {"x": 135+offset, "y": 66}
    assert result["candidate"]["capture_id"] == frame["capture_id"]
    assert result["candidate"]["freshness"] == "current_capture"
    assert result["frame"]["sha256"] == frame["sha256"]
    assert result["evidence"]["button_row_methods"] == {"context_anchor": "row_image", "target": "row_image"}
    assert reads == [(54, 38), (48, 38)]  # No current-band reading for confirmed icons.


def test_target_far_move_without_corresponding_anchor_move_is_not_authorized(button_scene):
    result, _ = button_scene["resolve"](button_scene["pixels"](targets=((418, 54),)))
    assert result["status"] != "matched"
    assert result["candidate"] is None


@pytest.mark.parametrize("duplicate", ["target", "anchor"])
def test_duplicate_relocated_visual_never_returns_a_click_candidate(button_scene, duplicate):
    targets = ((418, 54), (518, 54)) if duplicate == "target" else ((418, 54),)
    anchors = ((330, 54), (230, 54)) if duplicate == "anchor" else ((330, 54),)
    result, _ = button_scene["resolve"](button_scene["pixels"](targets=targets, anchors=anchors))
    assert result["status"] == "ambiguous"
    assert result["candidate"] is None
    assert result["context_verified"] is False


def test_missing_original_anchor_blocks_even_unique_relocated_button(button_scene):
    result, _ = button_scene["resolve"](button_scene["pixels"](targets=((418, 54),), anchors=()))
    assert result["status"] == "miss"
    assert result["reason"] == "context_anchor_miss"
    assert result["candidate"] is None


def test_same_visual_on_another_row_does_not_expand_search_to_the_window(button_scene):
    result, _ = button_scene["resolve"](button_scene["pixels"](targets=((418, 174),), anchors=((330, 174),)))
    assert result["status"] != "matched"
    assert result["candidate"] is None


@pytest.mark.parametrize(("size", "offset"), [
    ((640, 237), 0), ((500, 240), 120), ((800, 245), 540),
])
def test_resized_window_resolves_current_button_and_anchor(button_scene, size, offset):
    result, frame = button_scene["resolve"](button_scene["pixels"](
        targets=((118+offset, 54),), anchors=((30+offset, 54),), size=size))
    assert result["status"] == "matched" and result["context_verified"]
    candidate = result["candidate"]
    assert candidate["bbox"] == {"x": 118+offset, "y": 54, "w": 34, "h": 24}
    assert candidate["viewport_size"] == frame["image_size"]
    assert result["evidence"]["sha256"] == frame["sha256"]


@pytest.mark.parametrize("button_scene", ["labelled"], indirect=True)
@pytest.mark.parametrize("offset", [0, 300])
@pytest.mark.parametrize("source", ["uncertain", "unsupported", "unavailable"])
def test_resize_preserves_unique_exact_pair_without_promoting_uncertain_source_text(
        button_scene, monkeypatch, offset, source):
    def read_rows(png, *_):
        with Image.open(BytesIO(png)) as image:
            if image.width == 54:
                return ()
            assert image.width == 48  # Untrusted teaching text never authorizes a current label.
        if source == "unavailable":
            raise RuntimeError("local OCR unavailable")
        return (("Open" if source == "uncertain" else "AZ", .70 if source == "uncertain" else .99,
                 (10., 12., 24., 11.)),)

    monkeypatch.setattr("app.learning_memory.button_text._read_rows", read_rows)
    scene = button_scene
    result, _ = scene["resolve"](scene["pixels"](
        targets=((118+offset, 54),), anchors=((30+offset, 54),), size=(800, 240)))
    assert result["status"] == "matched" and result["context_verified"]
    assert result["candidate"]["bbox"] == {"x": 118+offset, "y": 54, "w": 34, "h": 24}
    assert result["candidate"]["source"] == "memory_row_image"
    assert result["evidence"]["exact_pixel_pair_verified"] is True


@pytest.mark.parametrize("button_scene", ["labelled"], indirect=True)
@pytest.mark.parametrize("change", ["target_pixels", "anchor_pixels", "inconsistent_shift", "duplicate", "missing"])
def test_resized_uncertain_text_requires_both_exact_independent_images(button_scene, monkeypatch, change):
    def read_rows(png, *_):
        with Image.open(BytesIO(png)) as image:
            return () if image.width == 54 else (("Open", .70, (10., 12., 24., 11.)),)
    monkeypatch.setattr("app.learning_memory.button_text._read_rows", read_rows)
    scene = button_scene
    image = scene["pixels"](targets=((418, 54), (518, 54)) if change == "duplicate" else ((418, 54),),
        anchors=() if change == "missing" else ((230 if change == "inconsistent_shift" else 330, 54),),
        target_patch=scene["target"]//2 if change == "target_pixels" else None, size=(800, 240))
    if change == "anchor_pixels":
        image[54:78, 330:370] = scene["anchor"]//2  # Same correlation; different RGB pixels.
    result, _ = scene["resolve"](image)
    assert result["status"] != "matched"
    assert result["candidate"] is None and not result["context_verified"]


@pytest.mark.parametrize("button_scene", ["labelled"], indirect=True)
def test_resized_exact_images_cannot_override_failed_current_text_read(button_scene, monkeypatch):
    def read_rows(png, *_):
        with Image.open(BytesIO(png)) as image:
            if image.width == 54:
                return ()
            if image.width == 48:
                return (("Open", .99, (10., 12., 24., 11.)),)
        raise RuntimeError("current label coverage unavailable")
    monkeypatch.setattr("app.learning_memory.button_text._read_rows", read_rows)
    result, _ = button_scene["resolve"](button_scene["pixels"](size=(800, 240)))
    assert result["reason"] == "target_not_found" and result["candidate"] is None


@pytest.mark.parametrize(("targets", "anchors", "size", "reason", "status"), [
    (((118, 54), (720, 54)), ((30, 54),), (800, 240), "target_ambiguous", "ambiguous"),
    (((118, 54),), ((30, 54), (700, 54)), (800, 240), "context_anchor_ambiguous", "ambiguous"),
    ((), ((30, 54),), (640, 237), "target_not_found", "not_found"),
    ((), (), (320, 24), "context_anchor_miss", "not_found"),
    ((), (), (20, 52), "context_anchor_miss", "not_found"),
    (((418, 54),), ((30, 54),), (800, 240), "button_pair_geometry_changed", "button_pair_geometry_changed"),
    (((418, 174),), ((330, 174),), (800, 300), "context_anchor_miss", "not_found"),
])
def test_resized_window_keeps_unproven_or_duplicate_buttons_blocked(button_scene, targets, anchors,
        size, reason, status):
    result, _ = button_scene["resolve"](button_scene["pixels"](targets=targets, anchors=anchors, size=size))
    assert result["candidate"] is None and not result["context_verified"]
    assert result["reason"] == reason
    detail, = result["evidence"]["matcher_diagnostics"]
    assert detail["matcher_status"] == status
    assert detail["expected_viewport"] == [640, 240]
    assert detail["actual_viewport"] == list(size)


def test_resized_match_does_not_cross_application_identity(button_scene):
    scene = button_scene
    frame = scene["frame"]("foreign-window", scene["pixels"](size=(710, 239)))
    frame["application"] = {"executable_name": "Another.exe"}
    with MemoryWorkspace(scene["root"]) as library:
        result = resolve_target_recipe(library, scene["reference"], frame=frame,
            observations={}, bindings={"action": scene["action"]})
    assert result["reason"] == "application_identity_mismatch" and result["candidate"] is None


@pytest.mark.parametrize("button_scene", ["different_rows"], indirect=True)
@pytest.mark.parametrize("target_x,expected", [(438, "matched"), (540, "miss")])
def test_resized_separate_rows_require_consistent_anchor_translation(button_scene, target_x, expected):
    result, _ = button_scene["resolve"](button_scene["pixels"](
        anchors=((350, 105),), targets=((target_x, 54),), size=(780, 241)))
    assert result["status"] == expected
    if expected == "matched":
        assert result["candidate"]["bbox"]["x"] == target_x
    else:
        assert result["reason"] == "button_pair_geometry_changed" and result["candidate"] is None


@pytest.mark.parametrize("button_scene", ["different_rows"], indirect=True)
@pytest.mark.parametrize("anchor_shift,target_shift", [
    ((0, 0), (0, 0)), ((20, 20), (20, 20)), ((20, 0), (28, 0)),
    ((20, 0), (29, 0)), ((40, 0), (0, 0)), ((0, 0), (0, 20)),
])
def test_same_viewport_existing_off_row_revision_binds_both_current_positions(
        button_scene, anchor_shift, target_shift):
    scene = button_scene
    result, _ = scene["resolve"](scene["pixels"](
        anchors=((30+anchor_shift[0], 105+anchor_shift[1]),),
        targets=((118+target_shift[0], 54+target_shift[1]),)))
    matched = all(abs(anchor_shift[axis]-target_shift[axis]) <= 8 for axis in (0, 1))
    assert (result["status"] == "matched") is matched
    if matched:
        assert result["candidate"]["bbox"] == {
            "x": 118+target_shift[0], "y": 54+target_shift[1], "w": 34, "h": 24}
        assert result["context_verified"] is True
    else:
        assert result["reason"] == "button_pair_geometry_changed"
        assert result["candidate"] is None and not result["context_verified"]


@pytest.mark.parametrize("case", ["mixed", "self"])
def test_resized_recipe_needs_an_independent_supported_anchor(button_scene, case):
    from app.desktop_review.external_mapping import canonical_json_bytes
    from app.learning_memory.target_recipe import action_semantics_sha256, load_target_recipe, save_target_recipe

    scene = button_scene
    frame = scene["frame"]("mixed-current", scene["pixels"](size=(650, 240)))
    uia = {"status": "ok", "capture_id": frame["capture_id"], "window_identity": frame["window_identity"],
           "snapshot": {"status": "ok", "window": frame["window_identity"], "scan_complete": True,
                        "truncated": False, "controls": []}}
    with MemoryWorkspace(scene["root"]) as library:
        recipe = load_target_recipe(library, scene["reference"])
        if case == "mixed":
            recipe["scope"]["anchors"].append({"kind": "uia", "control_type": "Button", "name": "Other"})
        else:
            recipe["scope"]["anchors"] = deepcopy(recipe["strategies"])
        recipe["action_semantics_sha256"] = action_semantics_sha256(scene["action"],
            scope=recipe["scope"], strategies=recipe["strategies"])
        del recipe["recipe_id"]
        recipe["recipe_id"] = "target-recipe-" + sha256(canonical_json_bytes(recipe)).hexdigest()
        save_target_recipe(library, recipe)
        reference = {**scene["reference"], "recipe_id": recipe["recipe_id"]}
        result = resolve_target_recipe(library, reference, frame=frame, observations={"uia": uia},
            bindings={"action": {**scene["action"], "target_memory": reference}})
    assert result["candidate"] is None
    if case == "mixed":
        detail, = result["evidence"]["matcher_diagnostics"]
        assert detail["matcher_status"] == "viewport_changed_relearn_required"
    else:
        assert result["reason"] == "context_anchor_is_target"


@pytest.mark.parametrize("button_scene", ["labelled"], indirect=True)
def test_unique_original_button_label_recovers_changed_button_appearance(button_scene, monkeypatch):
    reads = []

    def read_rows(png, *_):
        with Image.open(BytesIO(png)) as image:
            reads.append(image.size)
            # OCR itself is the local optional boundary. The real matching,
            # crop-to-frame projection and independent anchor checks all run.
            if image.width == 54:
                return ()
            if image.width == 48:
                return (("Open", .99, (10., 12., 24., 11.)),)
            return (("Open", .99, (121., 13., 24., 11.)),)

    monkeypatch.setattr("app.learning_memory.button_text._read_rows", read_rows)
    scene = button_scene
    image = scene["pixels"](target_patch=255-scene["target"])
    result, _ = scene["resolve"](image)
    assert reads == [(54, 38), (48, 38), (640, 40)]
    assert result["status"] == "matched"
    assert result["candidate"]["bbox"] == {"x": 121, "y": 59, "w": 24, "h": 11}
    assert result["candidate"]["source"] == "memory_row_text"
    assert result["candidate"]["label"] == "open"
    assert result["evidence"]["button_row_methods"] == {"context_anchor": "row_image", "target": "row_text"}
    assert result["evidence"]["local_ocr_used"] is True


def _match_target(scene, image, **options):
    current = scene["frame"]("direct-match", image)
    with MemoryWorkspace(scene["root"]) as library:
        return match_template_frame(library, {
            "template_id": scene["candidate"]["templates"]["target"]["template_id"],
            "interface_key": scene["reference"]["interface_key"], "state_key": "before",
            "frame_sha256": current["sha256"]}, Path(current["image_path"]), current, **options)


@pytest.mark.parametrize("button_scene", ["labelled"], indirect=True)
@pytest.mark.parametrize("show_duplicate", [False, True])
def test_wider_row_checks_labels_in_the_newly_visible_area(button_scene, monkeypatch, show_duplicate):
    def read_rows(png, *_):
        with Image.open(BytesIO(png)) as image:
            if image.width == 54:
                return ()
            if image.width == 48:
                return (("Open", .99, (10., 12., 24., 11.)),)
            labels = [("Open", .99, (721., 13., 24., 11.))]
            if show_duplicate:
                labels.append(("Open", .95, (121., 13., 24., 11.)))
            return labels

    monkeypatch.setattr("app.learning_memory.button_text._read_rows", read_rows)
    scene = button_scene
    mask = 255-scene["target"]
    if show_duplicate:
        image = scene["pixels"](size=(800, 240))
        image[54:78, 718:752] = mask
    else:
        image = scene["pixels"](targets=((718, 54),), anchors=((630, 54),), target_patch=mask, size=(800, 240))
    result, _ = scene["resolve"](image)
    if show_duplicate:
        assert result["reason"] == "target_ambiguous" and result["candidate"] is None
    else:
        assert result["status"] == "matched" and result["candidate"]["source"] == "memory_row_text"
        assert result["candidate"]["bbox"]["x"] == 721


def test_near_row_match_reports_real_pixel_equality_without_ocr(button_scene, monkeypatch):
    monkeypatch.setattr("app.learning_memory.button_text.match_button_text",
        lambda *_: pytest.fail("near image search cannot read text"))
    scene = button_scene
    exact = _match_target(scene, scene["pixels"](), near_button_row=True)
    assert exact["status"] == "matched" and exact["pixels_exact"] is True
    tinted = _match_target(scene, scene["pixels"](target_patch=scene["target"]//2), near_button_row=True)
    assert tinted["status"] == "matched"
    assert tinted["candidate"]["score"] > .99  # Correlation does not establish identical pixels.
    assert tinted["pixels_exact"] is False


@pytest.mark.parametrize("button_scene", ["wide_labelled"], indirect=True)
def test_shrunk_button_uses_current_label_instead_of_projecting_the_old_click_area(button_scene, monkeypatch):
    def read_rows(png, *_):
        with Image.open(BytesIO(png)) as image:
            if image.width == 54:
                return ()
            if image.width == 134:
                return (("Open", .99, (92., 17., 24., 11.)),)
            return (("Help", .99, (470., 18., 24., 11.)), ("Open", .99, (545., 18., 24., 11.)))

    monkeypatch.setattr("app.learning_memory.button_text._read_rows", read_rows)
    scene = button_scene
    image = Image.fromarray(scene["pixels"](targets=(), anchors=((330, 54),)))
    draw = ImageDraw.Draw(image)
    draw.rectangle((460, 54, 541, 85), fill=(180, 200, 230))
    draw.text((470, 64), "Help", fill=(0, 0, 0))
    draw.rectangle((542, 54, 579, 85), fill=(30, 50, 70))
    draw.text((545, 64), "Open", fill=(255, 255, 255))
    match = _match_target(scene, np.asarray(image), button_row=True)
    assert match["status"] == "matched"
    assert match["candidate"]["bbox"] == {"x": 545, "y": 64, "w": 24, "h": 11}
    assert match["candidate"]["click_point"] == {"x": 557, "y": 69}
    assert match["reference_geometry"] == {
        "recorded_bbox": {"x": 245, "y": 64, "w": 24, "h": 11},
        "current_bbox": {"x": 545, "y": 64, "w": 24, "h": 11},
        "translation": {"x": 300, "y": 0}}
    result, _ = scene["resolve"](np.asarray(image))
    assert result["status"] == "matched"
    assert result["candidate"]["click_point"] == {"x": 557, "y": 69}
    assert not 460 <= result["candidate"]["click_point"]["x"] < 542


@pytest.mark.parametrize("button_scene", ["wide_labelled"], indirect=True)
@pytest.mark.parametrize("original_label_elsewhere", [False, True])
def test_similar_image_cannot_override_changed_text_or_a_label_on_another_object(
        button_scene, monkeypatch, original_label_elsewhere):
    def read_rows(png, *_):
        with Image.open(BytesIO(png)) as image:
            if image.width == 54:
                return ()
            if image.width == 134:
                return (("Open", .99, (92., 17., 24., 11.)),)
            rows = (("Save", .99, (545., 18., 24., 11.)),)
            return rows + (("Open", .99, (725., 18., 24., 11.)),) if original_label_elsewhere else rows

    monkeypatch.setattr("app.learning_memory.button_text._read_rows", read_rows)
    scene = button_scene
    wrong = Image.fromarray(scene["target"])
    draw = ImageDraw.Draw(wrong)
    draw.rectangle((82, 0, 119, 31), fill=(235, 235, 235))
    draw.text((85, 10), "Save", fill=(20, 20, 20))
    image = scene["pixels"](targets=((460, 54),), anchors=((330, 54),), target_patch=np.asarray(wrong))
    if original_label_elsewhere:
        image[54:86, 640:760] = 255-scene["target"]
    match = _match_target(scene, image, button_row=True)
    assert match["diagnostics"]["match_score"] >= .92
    assert match["status"] == "not_found"
    assert match["candidate"] is None
    if original_label_elsewhere:
        assert match["text_identity"]["reason"] == "image_label_geometry_mismatch"
    result, _ = scene["resolve"](image)
    assert result["status"] == "miss" and result["candidate"] is None


@pytest.mark.parametrize("button_scene", ["wide_labelled"], indirect=True)
@pytest.mark.parametrize("source", ["uncertain", "unsupported", "unavailable"])
def test_unproven_recorded_text_cannot_authorize_a_wider_image_match(button_scene, monkeypatch, source):
    def read_rows(png, *_):
        with Image.open(BytesIO(png)) as image:
            if image.width == 54:
                return ()
        if source == "unavailable":
            raise RuntimeError("local OCR unavailable")
        return (("Open" if source == "uncertain" else "AZ", .70 if source == "uncertain" else .99,
                 (92., 17., 24., 11.)),)

    monkeypatch.setattr("app.learning_memory.button_text._read_rows", read_rows)
    scene = button_scene
    image = scene["pixels"](targets=((460, 54),), anchors=((330, 54),))
    match = _match_target(scene, image, button_row=True)
    assert match["diagnostics"]["match_score"] == 1.0
    assert match["candidate"] is None and match["status"] == "not_found"
    assert match["text_identity"]["recorded_text_status"] == ("unknown" if source == "unavailable" else "present")


@pytest.mark.parametrize("button_scene", ["labelled"], indirect=True)
@pytest.mark.parametrize("first_image_matches", [False, True])
def test_same_name_different_appearance_is_ambiguous_instead_of_clicking(button_scene, monkeypatch, first_image_matches):
    def read_rows(png, *_):
        with Image.open(BytesIO(png)) as image:
            if image.width == 54:
                return ()
            if image.width == 48:
                return (("Open", .99, (10., 12., 24., 11.)),)
            return (("Open", .99, (421., 13., 24., 11.)),
                    ("Open", .70, (521., 13., 24., 11.)))

    monkeypatch.setattr("app.learning_memory.button_text._read_rows", read_rows)
    scene = button_scene
    image = scene["pixels"](targets=((418, 54), (518, 54)), anchors=((330, 54),), target_patch=255-scene["target"])
    if first_image_matches:
        image[54:78, 418:452] = scene["target"]
    # Both labels are visible with distinct hover/theme appearances. Even a
    # less confident second reading must prevent the first from authorizing it.
    image[54:78, 518:552, 1] //= 2
    result, _ = scene["resolve"](image)
    assert result["status"] == "ambiguous"
    assert result["reason"] == "target_ambiguous"
    assert result["candidate"] is None
    assert result["context_verified"] is False
    assert result["evidence"]["local_ocr_used"] is True


@pytest.mark.parametrize("button_scene", ["labelled"], indirect=True)
@pytest.mark.parametrize("obstruction", ["other_row", "same_row", "duplicate"])
def test_only_the_recorded_physical_text_row_participates_in_wide_coverage(
        button_scene, monkeypatch, obstruction):
    from app.learning_memory import button_text

    calls = []
    def scan_tile(image):
        if image.width == 54:
            return ()
        if image.width == 48:
            return (("Open", .99, (10., 12., 24., 11.)),)
        assert image.width == 600 and image.height in {27, 40}
        y = 13. if image.height == 40 else 8.
        index = len(calls) % 2
        calls.append(image.size)
        rows = [("Open", .99, (421. if index == 0 else 381., y, 24., 11.))]
        if obstruction == "duplicate":
            rows.append(("Open", .99, (521. if index == 0 else 481., y, 24., 11.)))
        elif index == 0:
            # An unresolved seam observation is relevant only on the physical
            # caption row. Other toolbar artwork must not block this row.
            rows.append(("?", .99, (590., 34. if obstruction == "other_row" else y,
                                     20., 4. if obstruction == "other_row" else 11.)))
        return tuple(rows)

    monkeypatch.setattr(button_text, "_scan_tile", scan_tile)
    button_text._read_rows.cache_clear()
    try:
        scene = button_scene
        result, _ = scene["resolve"](scene["pixels"](targets=((418, 54),), anchors=((330, 54),)))
    finally:
        button_text._read_rows.cache_clear()
    assert len(calls) == (4 if obstruction == "same_row" else 2)
    assert result["status"] == ("matched" if obstruction == "other_row" else "ambiguous")
    if obstruction != "other_row":
        assert result["candidate"] is None
