"""The nearby fast path and the expanded search must refer to the same row."""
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
