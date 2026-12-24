"""The nearby fast path and the expanded search must refer to the same row."""
from io import BytesIO

from PIL import Image
import pytest

from tests.test_function_button_fallback import button_scene


def test_nearby_icons_on_next_row_cannot_win_over_original_toolbar(button_scene):
    scene = button_scene
    current = scene["pixels"](anchors=((30, 114), (230, 54)), targets=((118, 114), (318, 54)))
    result, _ = scene["resolve"](current)
    assert result["status"] == "matched"
    assert result["candidate"]["click_point"] == {"x": 335, "y": 66}


def test_only_a_nearby_copy_on_another_row_returns_no_candidate(button_scene):
    scene = button_scene
    result, _ = scene["resolve"](scene["pixels"](anchors=((30, 114),), targets=((118, 114),)))
    assert result["status"] == "miss"
    assert result["candidate"] is None


def test_unchanged_original_buttons_keep_the_image_only_fast_path(button_scene, monkeypatch):
    def unexpected_ocr(*args, **kwargs):
        raise AssertionError("unchanged demonstrated pixels should not start OCR")

    monkeypatch.setattr("app.learning_memory.button_text.match_button_text", unexpected_ocr)
    result, _ = button_scene["resolve"](button_scene["pixels"]())
    assert result["status"] == "matched"
    assert result["candidate"]["source"] == "memory_template"
    assert result["candidate"]["click_point"] == {"x": 135, "y": 66}


def _labelled_pair(monkeypatch, *, change=None):
    # The test fixture supplies unique image templates. Replace only the
    # optional OCR engine, preserving its row filter and the real matcher.
    def read(png, *bounds):
        with Image.open(BytesIO(png)) as image:
            if image.width in (54, 48):
                name = "Menu" if image.width == 54 else "Open"
                return ((name, .99, (10., 12., 24., 11.)),)
            assert image.size == (640, 40)
            assert bounds == ((10.5, 26.5),)
            if change == "ocr_failure":
                raise ImportError("offline OCR unavailable")
            rows = [("Menu", .99, (124., 13., 24., 11.)),
                    ("Open", .99, (212., 13., 24., 11.))]
            if change == "duplicate_label":
                rows.append(("Open", .99, (440., 13., 24., 11.)))
            if change == "other_label":
                rows[1] = ("Close", .99, rows[1][2])
            if change == "different_control":
                rows[1] = ("Open", .99, (440., 13., 24., 11.))
            return rows

    monkeypatch.setattr("app.learning_memory.button_text._read_rows", read)


@pytest.mark.parametrize("dy", [-40, 64, 80])
def test_labelled_pair_can_move_together_within_the_recorded_radius(button_scene, monkeypatch, dy):
    _labelled_pair(monkeypatch)
    scene = button_scene
    current = scene["pixels"](anchors=((121, 54+dy),), targets=((209, 54+dy),))
    result, frame = scene["resolve"](current)
    assert result["status"] == "matched" and result["context_verified"]
    assert result["evidence"]["row_translation"] == {"x": 91, "y": dy}
    assert result["candidate"]["capture_id"] == frame["capture_id"]
    assert result["candidate"]["click_point"] == {"x": 224, "y": 64+dy}


@pytest.mark.parametrize("change", [
    "missing_anchor", "missing_target", "duplicate_anchor", "duplicate_target",
    "duplicate_label", "other_label", "different_control", "ocr_failure",
    "independent_shift", "beyond_radius",
])
def test_relocation_needs_two_unique_images_and_labels_with_the_same_shift(
        button_scene, monkeypatch, change):
    _labelled_pair(monkeypatch, change=change)
    y = 135 if change == "beyond_radius" else 118
    anchors = [] if change == "missing_anchor" else [(121, y)]
    targets = [] if change == "missing_target" else [(211 if change == "independent_shift" else 209, y)]
    if change == "duplicate_anchor":
        anchors.append((430, 15))
    if change == "duplicate_target":
        targets.append((440, 15))
    result, _ = button_scene["resolve"](button_scene["pixels"](anchors=anchors, targets=targets))
    assert result["status"] in {"miss", "ambiguous"}
    assert result["candidate"] is None and not result["context_verified"]
    if change.startswith("duplicate"):
        assert result["status"] == "ambiguous"
    if change == "independent_shift":
        assert result["reason"] == "button_pair_geometry_changed"
