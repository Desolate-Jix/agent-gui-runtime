"""Automatic captions use only the original before/after evidence."""
from copy import deepcopy
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import shutil

from PIL import Image, ImageDraw, ImageFont
import pytest

from app.learning_memory import button_contexts


FIXTURES = Path(__file__).parent / "fixtures" / "function_button_contexts"
TARGET = [30, 100, 90, 22]
ANCHOR = [180, 100, 90, 22]


def _png(image):
    stream = BytesIO()
    image.save(stream, format="PNG")
    return stream.getvalue()


def _menu_with_note(text, *, labels=("File", "Edit", "View"), duplicate=False):
    image = Image.new("RGB", (640, 330), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=14)
    for x, item in zip((14, 64, 115), labels):
        draw.text((x, 49), item, fill="black", font=font)
    draw.text((17, 109), text, fill="black", font=font)
    if duplicate:
        draw.text((64, 210), "Edit", fill="black", font=font)
    return image


def _menu_choices(before, after):
    return button_contexts.extract_button_contexts(_png(before), _png(after),
        target_bbox=[113, 45, 32, 24])["candidates"]


@pytest.mark.parametrize("label", ["Inventory count", "Dispatch load report"])
def test_automatic_menu_neighbour_outranks_unchanged_document_text(label):
    before = _menu_with_note(label)
    after = before.copy()
    ImageDraw.Draw(after).rectangle((120, 74, 310, 94), fill="gray")
    box = _menu_choices(before, after)[0]["bbox"]
    assert 60 <= box["x"] < 70 and 45 <= box["y"] <= 60
    assert box["x"] + box["w"] < 113


@pytest.mark.parametrize("case", ["changed", "duplicate", "two_labels"])
def test_unproven_neighbour_is_not_used_as_a_menu_anchor(case):
    labels = ("", "Edit", "View") if case == "two_labels" else ("File", "Edit", "View")
    before = _menu_with_note("Inventory count", labels=labels, duplicate=case == "duplicate")
    after = before.copy()
    if case == "changed":
        ImageDraw.Draw(after).rectangle((64, 46, 94, 68), fill="white")
    for candidate in _menu_choices(before, after):
        box = candidate["bbox"]
        assert not (60 <= box["x"] < 70 and 45 <= box["y"] <= 60)


def _page(*, duplicate=False, inverse=False):
    image = Image.new("RGB", (640, 330), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=16)
    draw.text((30, 60), "Customer records", fill="black", font=font)
    draw.text((30, 100), "First name", fill="black", font=font)
    draw.text((180, 100), "Company", fill="black", font=font)
    if duplicate:
        if inverse:
            draw.rectangle((390, 47, 620, 95), fill="black")
        draw.text((410, 60), "Customer records", fill="white" if inverse else "black", font=font)
    return image


def _extract(before, after=None, **kwargs):
    return button_contexts.extract_button_contexts(_png(before), _png(after or before),
        target_bbox=TARGET, anchor_bbox=ANCHOR, **kwargs)


def test_nearby_complete_phrase_is_deterministic_and_never_uses_the_target():
    page = _page()
    after = page.copy()
    ImageDraw.Draw(after).rectangle((10, 150, 400, 250), fill="#eeeeee")
    first = _extract(page, after)
    assert first == _extract(page, after)
    assert first["status"] == "ready" and len(first["candidates"]) == 1
    box = first["candidates"][0]["bbox"]
    assert 29 <= box["x"] <= 32 and 58 <= box["y"] <= 66
    assert box["w"] > 110  # Whole phrase, including both complete words.
    assert box["y"] + box["h"] < TARGET[1]-10
    assert first["candidates"][0]["kind"] == "stable_caption_pixels"


@pytest.mark.parametrize("inverse", [False, True])
def test_duplicate_same_or_opposite_polarity_caption_is_not_unique(inverse):
    assert _extract(_page(duplicate=True, inverse=inverse))["candidates"] == []


def test_uniqueness_cannot_depend_on_pixels_outside_the_saved_crop():
    image = Image.new("RGB", (640, 330), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=16)
    draw.text((30, 40), "Customer records", fill="black", font=font)
    draw.text((30, 72), "Customer records.", fill="black", font=font)
    draw.text((30, 120), "First name", fill="black", font=font)
    # The sentence-ending period lies only in the old proof's extra margin;
    # both actual template crops are identical and cannot be saved as unique.
    raw = _png(image)
    result = button_contexts.extract_button_contexts(raw, raw, target_bbox=[30, 120, 90, 22])
    assert result["status"] == "not_found" and result["candidates"] == []


def test_changes_anywhere_inside_caption_invalidate_the_whole_phrase():
    before, after = _page(), _page()
    ImageDraw.Draw(after).rectangle((30, 60, 38, 80), fill="white")
    assert _extract(before, after)["candidates"] == []


def test_missing_old_anchor_is_allowed_but_supplied_anchor_is_excluded():
    raw = _png(_page())
    result = button_contexts.extract_button_contexts(raw, raw, target_bbox=TARGET)
    assert result["status"] == "ready"
    candidate = result["candidates"][0]["bbox"]
    assert button_contexts.extract_button_contexts(raw, raw, target_bbox=TARGET,
        anchor_bbox=candidate)["candidates"] == []


def test_far_away_unrelated_heading_does_not_replace_missing_local_context():
    page = Image.new("RGB", (640, 500), "white")
    ImageDraw.Draw(page).text((30, 380), "Other chapter", fill="black", font=ImageFont.load_default(size=24))
    assert _extract(page)["candidates"] == []


def test_source_transition_to_another_application_cannot_supply_old_context():
    other = Image.new("RGB", _page().size, "#2c343c")
    ImageDraw.Draw(other).text((30, 60), "Calendar agenda", fill="white", font=ImageFont.load_default(size=16))
    assert _extract(_page(), other)["candidates"] == []


def test_grid_data_is_not_an_automatic_context_when_anchor_is_omitted():
    import numpy as np
    image = Image.new("RGB", (640, 330), "white")
    draw = ImageDraw.Draw(image)
    for x in (10, 170, 330, 490):
        draw.line((x, 120, x, 300), fill="#777777")
    for y in range(120, 301, 30):
        draw.line((10, y, 490, y), fill="#777777")
    draw.text((30, 155), "Customer records", fill="black", font=ImageFont.load_default(size=16))
    raw = _png(image)
    pixels = np.asarray(image)
    assert not button_contexts._grid_at(pixels, (75, 31))
    assert button_contexts._grid_at(pixels, (90, 165))
    result = button_contexts.extract_button_contexts(raw, raw, target_bbox=[30, 20, 90, 22])
    assert result["candidates"] == []


def test_grid_target_cannot_use_a_nearby_caption_without_selection_semantics():
    import numpy as np
    image = Image.new("RGB", (640, 330), "white")
    draw = ImageDraw.Draw(image)
    for x in (10, 170, 330, 490):
        draw.line((x, 70, x, 300), fill="#777777")
    for y in range(70, 301, 30):
        draw.line((10, y, 490, y), fill="#777777")
    draw.text((30, 30), "Customer records", fill="black", font=ImageFont.load_default(size=16))
    raw = _png(image)
    assert button_contexts._grid_at(np.asarray(image), (75, 141))
    result = button_contexts.extract_button_contexts(raw, raw, target_bbox=[30, 130, 90, 22])
    assert result["reason"] == "target_requires_grid_semantics" and result["candidates"] == []


def test_nearby_table_does_not_turn_the_toolbar_above_it_into_grid_data():
    import numpy as np
    image = Image.new("RGB", (640, 330), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=16)
    draw.text((30, 20), "Customer records", fill="black", font=font)
    draw.text((30, 60), "First name", fill="black", font=font)
    for x in (10, 170, 330, 490):
        draw.line((x, 100, x, 300), fill="#777777")
    for y in range(100, 301, 30):
        draw.line((10, y, 490, y), fill="#777777")
    pixels = np.asarray(image)
    assert not button_contexts._grid_at(pixels, (75, 71))
    # The first grid row, including a potential header, still needs semantics.
    assert button_contexts._grid_at(pixels, (75, 111))
    raw = _png(image)
    result = button_contexts.extract_button_contexts(raw, raw, target_bbox=[30, 60, 90, 22])
    assert result["status"] == "ready"
    assert result["candidates"][0]["bbox"]["y"] < 40
    assert button_contexts.extract_button_contexts(raw, raw,
        target_bbox=[30, 100, 90, 22])["reason"] == "target_requires_grid_semantics"


def test_partially_visible_first_grid_row_still_requires_task_semantics():
    import numpy as np
    image = Image.new("RGB", (640, 330), "white")
    draw = ImageDraw.Draw(image)
    # The top border is scrolled out of view. Two-axis grid evidence still
    # crosses this first visible cell; it cannot become a fixed UI function.
    for x in (10, 170, 330, 490):
        draw.line((x, 0, x, 300), fill="#777777")
    for y in range(70, 301, 30):
        draw.line((10, y, 490, y), fill="#777777")
    draw.text((30, 40), "Customer records", fill="black", font=ImageFont.load_default(size=16))
    assert button_contexts._grid_at(np.asarray(image), (75, 51))
    raw = _png(image)
    assert button_contexts.extract_button_contexts(raw, raw,
        target_bbox=[30, 40, 90, 22])["reason"] == "target_requires_grid_semantics"


@pytest.mark.parametrize("field,value,reason", [
    ("limit", 0, "invalid_candidate_limit"),
    ("limit", True, "invalid_candidate_limit"),
    ("target_bbox", [0, 0, -1, 20], "invalid_source_bbox"),
    ("target_bbox", [0, 0, float("nan"), 20], "invalid_source_bbox"),
    ("anchor_bbox", [0, 0, 800, 20], "invalid_source_bbox"),
])
def test_invalid_geometry_and_limits_fail_closed(field, value, reason):
    raw = _png(_page())
    args = {"target_bbox": TARGET, "anchor_bbox": ANCHOR, field: value}
    result = button_contexts.extract_button_contexts(raw, raw, **args)
    assert result["reason"] == reason and result["candidates"] == []


@pytest.mark.parametrize("raw", [b"", b"not a PNG", b"x"*(32*1024*1024+1)],
    ids=["empty", "not-png", "oversize"])
def test_invalid_or_oversize_encoded_images_are_bounded(raw):
    result = button_contexts.extract_button_contexts(raw, _png(_page()), target_bbox=TARGET)
    assert result["status"] == "not_found" and result["candidates"] == []


def test_image_bounds_and_different_source_viewports_fail_closed():
    oversized = _png(Image.new("RGB", (4097, 1024), "white"))
    assert button_contexts.extract_button_contexts(oversized, oversized,
        target_bbox=TARGET)["reason"] == "invalid_image"
    assert button_contexts.extract_button_contexts(_png(_page()), _png(_page().resize((700, 330))),
        target_bbox=TARGET)["reason"] == "source_viewport_changed"


@pytest.mark.parametrize("duplicate", [False, True])
def test_original_4k_pixels_keep_global_caption_uniqueness(duplicate):
    image = Image.new("RGB", (3840, 2160), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=16)
    draw.text((3000, 1660), "Customer records", fill="black", font=font)
    draw.text((3000, 1700), "First name", fill="black", font=font)
    if duplicate:
        # Far outside the bounded proposal rows; global identity must see it.
        draw.text((800, 800), "Customer records", fill="black", font=font)
    raw = _png(image)
    result = button_contexts.extract_button_contexts(raw, raw, target_bbox=[3000, 1700, 90, 22])
    assert result["status"] == ("not_found" if duplicate else "ready")
    if not duplicate:
        assert result["candidates"][0]["bbox"] == {"x": 3001, "y": 1662, "w": 129, "h": 16}


def test_bounded_normalization_preserves_the_original_pixels_at_strip_edges():
    import numpy as np
    from app.learning_memory.button_glyphs import _foreground
    image = Image.fromarray(np.random.default_rng(12).integers(0, 256, (530, 110, 3), dtype=np.uint8))
    masks = button_contexts._foreground_masks(image, _foreground, np)
    for polarity, mask in enumerate(masks):
        assert np.array_equal(mask, _foreground(image.convert("L"), bool(polarity)))


def test_optional_backend_failure_is_unavailable(monkeypatch):
    import builtins
    original = builtins.__import__
    def unavailable(name, *args, **kwargs):
        if name == "cv2":
            raise ImportError("optional backend absent")
        return original(name, *args, **kwargs)
    monkeypatch.setattr(builtins, "__import__", unavailable)
    result = _extract(_page())
    assert result["status"] == "unavailable" and result["candidates"] == []


@pytest.mark.parametrize("attempt", ["attempt23", "attempt24"])
def test_original_source_selects_the_complete_nearest_caption_without_hints(attempt):
    result = button_contexts.extract_button_contexts(
        (FIXTURES / f"{attempt}-before.png").read_bytes(),
        (FIXTURES / f"{attempt}-after.png").read_bytes(),
        target_bbox=[92, 119, 87, 18], anchor_bbox=[352, 119, 76, 18])
    assert result["status"] == "ready"
    assert result["candidates"][0]["bbox"] == {"x": 85, "y": 83, "w": 274, "h": 18}


def _real_pair(tmp_path, attempt, current_name):
    from app.core.json_snapshot import write_json_snapshot
    from app.function_memory.authoring import propose_step
    session, root = tmp_path / "session", tmp_path / "library"
    for name in ("responses", "captures", "agent-commands"):
        (session / name).mkdir(parents=True)
    identity = {"handle": 11, "process_id": 22, "process_create_time": 33.0}
    def frame(name):
        path = session / "captures" / f"{name}.png"
        shutil.copyfile(FIXTURES / f"{attempt}-{name}.png", path)
        with Image.open(path) as image:
            width, height = image.size
        return {"capture_id": name, "image_path": str(path), "sha256": sha256(path.read_bytes()).hexdigest(),
            "image_size": {"width": width, "height": height}, "window_rect": [0, 0, width, height],
            "window_identity": deepcopy(identity), "application": {"executable_name": "msedge.exe"}}
    before, after, current = (frame(name) for name in ("before", "after", current_name))
    receipt = {"status": "returned", "command": {"kind": "step", "operation": "execute_recognition_plan",
        "request": {"goal": "Sort by First Name", "click_kind": "single"}},
        "result": {"contract_version": "local_direct_step_v1", "phase": "returned", "action_executed": True,
            "capture": before, "observation": {"status": "captured", "capture": after},
            "response": {"success": True, "data": {"result": {"execution_path": {"action_executed": True}}}}},
        "observation": after}
    write_json_snapshot(session / "responses" / "original-click.json", receipt)
    choices = button_contexts.extract_button_contexts(Path(before["image_path"]).read_bytes(),
        Path(after["image_path"]).read_bytes(), target_bbox=[92, 119, 87, 18], anchor_bbox=[352, 119, 76, 18])
    # Freeze the first source-only suggestion, then perform real authoring and
    # resolution; current pixels are never used for candidate selection.
    anchor = choices["candidates"][0]["bbox"]
    candidate = propose_step(session, root, {"execution_request_id": "original-click",
        "target_bbox": [92, 119, 87, 18], "after_bbox": [92, 119, 87, 18]})
    expected = [anchor[key] for key in ("x", "y", "w", "h")]
    assert candidate["source"]["automatic_anchor_bbox"] == expected
    assert candidate["templates"]["anchor"]["crop_bbox"] == expected
    return root, candidate, current


@pytest.mark.parametrize("attempt,current_name", [
    ("attempt23", "wide"), ("attempt24", "wide"), ("attempt24", "narrow")])
@pytest.mark.parametrize("ocr_disabled", [False, True], ids=["installed-backend", "no-ocr"])
def test_frozen_top_candidate_resolves_real_resize_pair(tmp_path, monkeypatch, attempt, current_name, ocr_disabled):
    from app.learning_memory.target_resolution import resolve_target_recipe
    from app.learning_memory.workspace import MemoryWorkspace
    root, candidate, current = _real_pair(tmp_path, attempt, current_name)
    def unavailable(*_args, **_kwargs):
        raise ImportError("optional OCR absent")
    if ocr_disabled:
        monkeypatch.setattr("app.learning_memory.button_text._read_rows", unavailable)
    action = candidate["step"]["action"]
    with MemoryWorkspace(root) as library:
        result = resolve_target_recipe(library, action["target_memory"], frame=current,
            observations={}, bindings={"action": action})
    assert result["status"] == "matched", result
    assert result["context_verified"] is True
    box = result["candidate"]["bbox"]
    assert abs(box["x"]-92) <= 5 and abs(box["y"]-119) <= 5
    assert box["w"] >= 70 and box["h"] >= 10
    if ocr_disabled:
        assert not result["evidence"].get("local_ocr_used")


@pytest.mark.parametrize("anchor_shift,target_shift", [(0, 0), (20, 20), (20, 0), (0, 20)])
def test_persisted_automatic_off_row_anchor_keeps_pair_geometry_in_original_viewport(
        tmp_path, monkeypatch, anchor_shift, target_shift):
    from app.learning_memory.target_resolution import resolve_target_recipe
    from app.learning_memory.workspace import MemoryWorkspace
    root, candidate, current = _real_pair(tmp_path, "attempt23", "wide")
    with Image.open(FIXTURES / "attempt23-before.png") as original:
        image = original.convert("RGB")
    boxes = ((candidate["source"]["automatic_anchor_bbox"], anchor_shift),
             ([92, 119, 87, 18], target_shift))
    for (x, y, width, height), shift in boxes:
        if shift:
            patch = image.crop((x, y, x+width, y+height))
            image.paste("white", (x, y, x+width, y+height))
            image.paste(patch, (x+shift, y))
    image.save(current["image_path"])
    current.update(sha256=sha256(Path(current["image_path"]).read_bytes()).hexdigest(),
        image_size={"width": image.width, "height": image.height}, window_rect=[0, 0, image.width, image.height])
    def unavailable(*_args, **_kwargs):
        raise ImportError("optional OCR absent")
    monkeypatch.setattr("app.learning_memory.button_text._read_rows", unavailable)
    with MemoryWorkspace(root) as library:
        action = candidate["step"]["action"]
        result = resolve_target_recipe(library, action["target_memory"], frame=current,
            observations={}, bindings={"action": action})
    if anchor_shift == target_shift:
        assert result["status"] == "matched" and result["context_verified"] is True
        assert result["candidate"]["bbox"] == {"x": 92+target_shift, "y": 119, "w": 87, "h": 18}
    else:
        assert result["reason"] == "button_pair_geometry_changed"
        assert result["candidate"] is None and not result["context_verified"]


@pytest.mark.parametrize("mutation", ["context_duplicate", "target_duplicate", "missing_caption", "cross_app"])
def test_real_automatic_context_preserves_current_ambiguity_and_application_gates(tmp_path, monkeypatch, mutation):
    from app.learning_memory.target_resolution import resolve_target_recipe
    from app.learning_memory.workspace import MemoryWorkspace
    root, candidate, current = _real_pair(tmp_path, "attempt23", "wide")
    def unavailable(*_args, **_kwargs):
        raise ImportError("optional OCR absent")
    monkeypatch.setattr("app.learning_memory.button_text._read_rows", unavailable)
    if mutation == "cross_app":
        current["application"] = {"executable_name": "excel.exe"}
    else:
        with Image.open(current["image_path"]) as original:
            image = original.convert("RGB")
        if mutation == "context_duplicate":
            image.paste(image.crop((85, 83, 359, 97)), (600, 83))
        elif mutation == "target_duplicate":
            image.paste(image.crop((92, 119, 179, 137)), (900, 119))
        else:
            ImageDraw.Draw(image).rectangle((85, 83, 359, 97), fill="white")
        image.save(current["image_path"])
        current["sha256"] = sha256(Path(current["image_path"]).read_bytes()).hexdigest()
    action = candidate["step"]["action"]
    with MemoryWorkspace(root) as library:
        result = resolve_target_recipe(library, action["target_memory"], frame=current,
            observations={}, bindings={"action": action})
    assert result["status"] != "matched", result
    assert result["candidate"] is None and not result["context_verified"]
