"""原始截图须带本次稳定窗口几何，不能用输入前的位置补作后图证据。"""
from types import SimpleNamespace

import pytest

from app.core import screenshot


@pytest.fixture
def captured_scene(monkeypatch):
    bound = SimpleNamespace(handle=101, process_id=12, is_active=True,
        rect=SimpleNamespace(left=-30, top=40, right=50, bottom=100))
    state = SimpleNamespace(bound=bound, drift=False, grabs=[])
    manager = SimpleNamespace(get_bound_window=lambda: state.bound,
        validate_bound_capture_visibility=lambda **kwargs: {"allowed": True})
    service = screenshot.ScreenshotService(window_manager=manager)
    monkeypatch.setattr(service, "_ensure_capture_backend", lambda: None)

    class Screen:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def grab(self, monitor):
            from mss.screenshot import ScreenShot

            state.grabs.append(dict(monitor))
            if state.drift:
                state.bound.rect.left += 1
                state.bound.rect.right += 1
            size = (monitor["width"], monitor["height"])
            return ScreenShot.from_size(bytearray(b"\x30\x20\x10\x00" * (size[0] * size[1])), *size)

    monkeypatch.setattr(screenshot, "mss", Screen)
    return service, state


@pytest.mark.parametrize("cropped", [False, True])
def test_capture_records_stable_screen_rect_and_actual_pixel_size(captured_scene, cropped):
    service, state = captured_scene
    roi = SimpleNamespace(x=5, y=7, width=20, height=10,
        model_dump=lambda: {"x": 5, "y": 7, "width": 20, "height": 10}) if cropped else None
    result = service.capture_window(roi=roi, save_image=False, focus_window=False)
    assert result["window_rect"] == [-30, 40, 50, 100]
    assert result["image_size"] == ({"width": 20, "height": 10} if cropped else {"width": 80, "height": 60})
    assert result["window_size"] == {"width": 80, "height": 60}
    assert result["image_size"] == {"width": result["image_width"], "height": result["image_height"]}
    assert len(state.grabs) == 1


def test_drifting_capture_cannot_publish_current_or_previous_geometry(captured_scene):
    service, state = captured_scene
    state.drift = True
    with pytest.raises(ValueError, match="capture_binding_changed"):
        service.capture_window(save_image=False, focus_window=False)
    assert len(state.grabs) == 1


@pytest.mark.parametrize("saved", [False, True])
def test_separate_successful_acquisitions_have_distinct_ids_even_with_identical_pixels(captured_scene, tmp_path, saved):
    from pathlib import Path
    service, state = captured_scene
    state.bound.title, state.bound.process_name = "Same pixels", "fixture.exe"
    service._capture_dir = tmp_path
    first = service.capture_window(save_image=saved, focus_window=False)
    second = service.capture_window(save_image=saved, focus_window=False)
    assert first["capture_id"].startswith("capture-") and len(first["capture_id"]) == 40
    assert first["capture_id"] != second["capture_id"]
    assert len(state.grabs) == 2
    if saved:
        assert Path(first["image_path"]).read_bytes() == Path(second["image_path"]).read_bytes()


@pytest.mark.parametrize("failure", ["binding", "visibility", "backend"])
def test_failed_acquisition_does_not_issue_a_successful_capture_id(captured_scene, monkeypatch, failure):
    service, state = captured_scene
    issued = []
    monkeypatch.setattr(screenshot, "uuid4", lambda: issued.append(True))
    if failure == "binding":
        state.drift = True
    elif failure == "visibility":
        service._window_manager.validate_bound_capture_visibility = lambda **kwargs: {"allowed": False}
    else:
        def unavailable():
            raise OSError("capture backend unavailable")
        monkeypatch.setattr(service, "_ensure_capture_backend", unavailable)
    with pytest.raises((ValueError, OSError)):
        service.capture_window(save_image=False, focus_window=False)
    assert issued == []


@pytest.mark.parametrize("size", [(1, 1), (3, 2), (7, 5)])
def test_capture_decodes_bgra_without_intermediate_rgb_copy(captured_scene, monkeypatch, tmp_path, size):
    from io import BytesIO
    from pathlib import Path

    from mss.screenshot import ScreenShot
    from PIL import Image

    service, state = captured_scene
    width, height = size
    state.bound.rect.right = state.bound.rect.left + width
    state.bound.rect.bottom = state.bound.rect.top + height
    state.bound.title, state.bound.process_name = "Pixel fixture", "test.exe"
    service._capture_dir = tmp_path
    pixels = [((i * 31) % 256, (i * 73 + 7) % 256, (i * 109 + 13) % 256)
              for i in range(width * height)]
    raw_bytes = bytearray(channel for i, (r, g, b) in enumerate(pixels)
                          for channel in (b, g, r, (i * 43) % 256))

    class RawShot(ScreenShot):
        @property
        def rgb(self):
            raise AssertionError("intermediate RGB conversion must not be requested")

    raw = RawShot.from_size(raw_bytes, width, height)
    class Screen:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def grab(self, monitor):
            assert monitor["width"] == width and monitor["height"] == height
            return raw

    monkeypatch.setattr(screenshot, "mss", Screen)
    capture = service.capture_window(focus_window=False)
    expected = Image.new("RGB", size)
    expected.putdata(pixels)
    with Image.open(capture["image_path"]) as actual:
        assert actual.mode == "RGB" and actual.size == size
        assert actual.tobytes() == expected.tobytes()
    encoded = BytesIO()
    expected.save(encoded, format="PNG", compress_level=3)
    assert Path(capture["image_path"]).read_bytes() == encoded.getvalue()
    assert capture["window_rect"] == [-30, 40, -30 + width, 40 + height]


@pytest.mark.parametrize("before,after,accepted", [
    ([{"x": 40, "y": 44, "width": 40, "height": 16}],
     [{"x": 40, "y": 52, "width": 40, "height": 8}], True),
    ([{"x": 40, "y": 44, "width": 40, "height": 16}], [], True),
    ([{"x": 10, "y": 10, "width": 10, "height": 10},
      {"x": 20, "y": 10, "width": 10, "height": 10}],
     [{"x": 15, "y": 10, "width": 10, "height": 10}], True),
    ([{"x": 40, "y": 44, "width": 40, "height": 8}],
     [{"x": 40, "y": 44, "width": 40, "height": 16}], False),
    ([{"x": 40, "y": 44, "width": 20, "height": 8}],
     [{"x": 41, "y": 44, "width": 20, "height": 8}], False),
])
def test_capture_accepts_only_shrinking_occlusion_and_keeps_original_mask(
        captured_scene, tmp_path, before, after, accepted):
    from PIL import Image
    from app.core.screenshot import CaptureVisibilityError

    service, state = captured_scene
    state.bound.title, state.bound.process_name = "Test capture", "test.exe"
    service._capture_dir = tmp_path
    observations = iter((before, after))
    service._window_manager.validate_bound_capture_visibility = lambda **kwargs: {
        "contract_version": "bound_capture_visibility_v2", "allowed": True,
        "reason": "capture_window_partially_visible", "bound_window_handle": state.bound.handle,
        "occluded_regions": next(observations)}
    if not accepted:
        with pytest.raises(CaptureVisibilityError, match="capture_visibility_changed"):
            service.capture_window(save_image=False, focus_window=False)
    else:
        capture = service.capture_window(save_image=True, focus_window=False)
        assert capture["capture_visibility"]["occluded_regions"] == before
        assert capture["capture_visibility"]["masked"] is True
        with Image.open(capture["image_path"]) as image:
            assert image.getpixel((10, 30)) == (16, 32, 48)
            x, y = before[0]["x"], before[0]["y"]
            assert image.getpixel((x, y)) == (32, 32, 32)
    assert len(state.grabs) == 1


@pytest.mark.parametrize("partial", [False, True])
def test_real_capture_visibility_survives_into_startup(captured_scene, tmp_path, partial):
    from hashlib import sha256
    from pathlib import Path
    from scripts.execution_startup import selection_ready
    from tests.test_execution_startup import scenario
    service, state = captured_scene
    state.bound.handle, state.bound.process_id = 10, 20
    state.bound.title, state.bound.process_name = "Test capture", "test.exe"
    visibility = {"contract_version": "bound_capture_visibility_v2", "allowed": True,
        "reason": "capture_window_partially_visible" if partial else "capture_window_visible",
        "bound_window_handle": 10}
    if partial:
        visibility["occluded_regions"] = [{"x": 0, "y": 0, "width": 1, "height": 1}]
    service._window_manager.validate_bound_capture_visibility = lambda **kwargs: dict(visibility)
    service._capture_dir = tmp_path
    capture = service.capture_window(focus_window=False)
    # 直接消费真实截图返回值，不能由测试补造可见性证明。
    assert capture["capture_visibility"]["allowed"] is True
    assert capture["capture_visibility"]["masked"] is partial
    client, select, plan, response, calls, image = scenario(tmp_path)
    capture["window_identity"] = response["observation"]["window_identity"]
    capture["sha256"] = sha256(Path(capture["image_path"]).read_bytes()).hexdigest()
    response["observation"] = capture
    assert selection_ready(response, select) is True
