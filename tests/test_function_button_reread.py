"""A tightly cropped OCR reread may confirm, never replace, the full-row evidence."""
from io import BytesIO

from PIL import Image
import pytest

from tests.test_function_button_fallback import button_scene


def _resolve(button_scene, monkeypatch, y=118, change=None):
    rereads = []

    def read(png, *bounds):
        with Image.open(BytesIO(png)) as image:
            if image.width in (54, 48):
                score = .94 if change == "weak_reference" else .99
                name = "Menu" if image.width == 54 else "Open"
                return ((name, score, (10., 12., 24., 11.)),)
            if image.size == (40, 24):
                rereads.append(True)
                if change == "unavailable":
                    raise ImportError("offline OCR unavailable")
                label = "Other" if change == "disagreement" else "Menu"
                score = .949 if change == "still_weak" else .997
                x = -2. if change == "clipped" else 3.
                width = 8. if change == "fragment" else 24.
                return ((label, score, (x, 5., width, 11.)),)
            assert image.size == (640, 40)
            rows = [("Menu", .94435, (124., 13., 24., 11.)),
                    ("Open", .99, (212., 13., 24., 11.))]
            if change == "duplicate":
                rows.append(("Menu", .99, (440., 13., 24., 11.)))
            if change == "conflict":
                rows.append(("Other", .99, rows[0][2]))
            return rows

    monkeypatch.setattr("app.learning_memory.button_text._read_rows", read)
    current = button_scene["pixels"](anchors=((121, y),), targets=((209, y),))
    if change == "altered_pixels":
        current[y:y+24, 121:161] += 1
    result, _ = button_scene["resolve"](current)
    return result, bool(rereads)


@pytest.mark.parametrize("y", [54, 118])
def test_confirm_identical_control_after_low_band_score(button_scene, monkeypatch, y):
    result, retried = _resolve(button_scene, monkeypatch, y)
    assert retried and result["status"] == "matched" and result["context_verified"]
    assert result["candidate"]["click_point"] == {"x": 224, "y": y+10}


@pytest.mark.parametrize("change", [
    "duplicate", "conflict", "weak_reference", "altered_pixels",
    "still_weak", "disagreement", "clipped", "unavailable", "fragment",
])
def test_reread_cannot_override_missing_evidence(button_scene, monkeypatch, change):
    result, retried = _resolve(button_scene, monkeypatch, change=change)
    assert retried == (change in {"still_weak", "disagreement", "clipped", "unavailable", "fragment"})
    assert result["candidate"] is None and not result["context_verified"]
