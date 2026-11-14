"""Offline content reuse must not weaken byte, frame, or descriptor binding."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
from time import sleep
from types import SimpleNamespace

import cv2
import numpy as np
from PIL import Image
import pytest

from app.core import image_pixels
from app.learning_memory.image_verification import match_image_check
from app.operation.visual_asset_matching import match_visual_asset
from tests.test_image_verification import sample


def png_bytes(pixels):
    stream = BytesIO()
    Image.fromarray(pixels).save(stream, format="PNG", compress_level=0)
    return stream.getvalue()


@pytest.fixture(autouse=True)
def empty_cache():
    image_pixels.PIXEL_CACHE.clear()
    yield
    image_pixels.PIXEL_CACHE.clear()


def test_content_reuse_decodes_once_and_keeps_each_frame_binding(tmp_path, monkeypatch):
    check, raw, _, frame = sample(tmp_path)
    original = image_pixels.Image.open
    calls = []
    def open_image(*args, **kwargs):
        calls.append(True)
        return original(*args, **kwargs)
    monkeypatch.setattr(image_pixels.Image, "open", open_image)
    first = match_image_check(check, raw, frame)
    second = match_image_check(check, raw, dict(frame, capture_id="new-capture"))
    assert first["matched"] and second["matched"]
    assert first["capture_id"] == "fresh" and second["capture_id"] == "new-capture"
    assert len(calls) == 1  # Same content is reference and current, across captures.


def test_same_path_size_and_mtime_never_hide_changed_bytes(tmp_path):
    check, _, pixels, frame = sample(tmp_path)
    raw = png_bytes(pixels)
    path = Path(frame["image_path"])
    path.write_bytes(raw)
    check["reference_sha256"] = frame["sha256"] = sha256(raw).hexdigest()
    assert match_image_check(check, raw, frame)["matched"]
    before = path.stat()
    changed = png_bytes(np.bitwise_xor(pixels, 255))
    assert len(changed) == len(raw)
    path.write_bytes(changed)
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    assert path.stat().st_size == before.st_size
    assert path.stat().st_mtime_ns == before.st_mtime_ns
    assert match_image_check(check, raw, frame)["reason"] == "workflow_image_capture_sha256_changed"
    frame["sha256"] = sha256(changed).hexdigest()
    assert match_image_check(check, raw, frame)["reason"] == "image_not_matched"
    assert match_image_check(check, changed, frame)["reason"] == "workflow_image_reference_sha256_changed"


@pytest.mark.parametrize("mutation,reason", [
    ("size", "workflow_image_current_size_changed"),
    ("window", "workflow_image_window_geometry_changed"),
    ("reference", "workflow_image_reference_size_invalid"),
])
def test_warm_pixels_still_validate_frame_and_check_geometry(tmp_path, mutation, reason):
    check, raw, _, frame = sample(tmp_path)
    assert match_image_check(check, raw, frame)["matched"]
    if mutation == "size":
        frame["image_size"]["width"] += 1
    elif mutation == "window":
        frame["window_rect"][2] += 1
    else:
        check["reference_size"][0] += 1
    assert match_image_check(check, raw, frame)["reason"] == reason


def test_warm_image_does_not_skip_texture_validation_for_another_bbox(tmp_path):
    check, _, pixels, frame = sample(tmp_path)
    pixels[35:55, 45:65] = 128
    raw = png_bytes(pixels)
    check["reference_sha256"] = frame["sha256"] = sha256(raw).hexdigest()
    assert match_image_check(check, raw, frame, current_raw=raw)["matched"]
    check["template_bbox"] = [45, 35, 20, 20]
    assert match_image_check(check, raw, frame, current_raw=raw)["reason"] == "workflow_image_template_low_texture"


@pytest.mark.parametrize("stage", ["reference", "current"])
@pytest.mark.parametrize("fault", ["size", "format"])
@pytest.mark.parametrize("warm", [False, True])
def test_invalid_headers_never_convert_insert_or_evict_pixels(tmp_path, monkeypatch, stage, fault, warm):
    check, reference_raw, pixels, frame = sample(tmp_path)
    cache = image_pixels.PixelCache(max_bytes=1_000_000, max_entries=3)
    monkeypatch.setattr(image_pixels, "PIXEL_CACHE", cache)
    stream = BytesIO()
    invalid = Image.fromarray(pixels)
    if fault == "size":
        invalid = invalid.resize((invalid.width + 1, invalid.height))
    invalid.save(stream, format="JPEG" if fault == "format" else "PNG")
    invalid_raw = stream.getvalue()
    if stage == "reference":
        reference_raw = invalid_raw
        check["reference_sha256"] = sha256(invalid_raw).hexdigest()
    else:
        # Only the current frame should miss the pixel cache during this check.
        image_pixels.decode_pixels(reference_raw)
        Path(frame["image_path"]).write_bytes(invalid_raw)
        frame["sha256"] = sha256(invalid_raw).hexdigest()
    if warm:
        image_pixels.decode_pixels(invalid_raw)
    while len(cache._entries) < cache.max_entries:
        cache.get_or_create(("hot", len(cache._entries)), lambda: np.zeros(16, np.uint8))
    before = {key: id(value) for key, (value, _) in cache._entries.items()}
    before_bytes = cache._bytes
    converts = []
    original_convert = Image.Image.convert

    def convert(image, *args, **kwargs):
        converts.append(image.size)
        return original_convert(image, *args, **kwargs)

    monkeypatch.setattr(Image.Image, "convert", convert)
    result = match_image_check(check, reference_raw, frame)
    reason = "workflow_image_reference_size_invalid" if stage == "reference" else "workflow_image_current_size_changed"
    assert result["matched"] is False and result["reason"] == reason
    assert converts == []
    assert {key: id(value) for key, (value, _) in cache._entries.items()} == before
    assert cache._bytes == before_bytes


def test_invalid_declared_current_size_never_decodes_new_frame(tmp_path, monkeypatch):
    check, reference_raw, pixels, frame = sample(tmp_path)
    image_pixels.decode_pixels(reference_raw)
    changed = png_bytes(np.bitwise_xor(pixels, 255))
    Path(frame["image_path"]).write_bytes(changed)
    frame["sha256"] = sha256(changed).hexdigest()
    frame["image_size"]["width"] += 1
    before = set(image_pixels.PIXEL_CACHE._entries)
    monkeypatch.setattr(Image.Image, "convert", lambda *_args, **_kwargs: pytest.fail("invalid frame decoded"))
    assert match_image_check(check, reference_raw, frame)["reason"] == "workflow_image_current_size_changed"
    assert set(image_pixels.PIXEL_CACHE._entries) == before


@pytest.mark.parametrize("mode", ["pil_rgb", "bgr", "gray"])
def test_cached_decoders_keep_original_pixel_values_and_reject_writes(mode):
    raw = png_bytes(np.random.default_rng(7).integers(0, 256, (31, 29, 3), dtype=np.uint8))
    actual = image_pixels.decode_pixels(raw, mode=mode)
    if mode == "pil_rgb":
        with Image.open(BytesIO(raw)) as image:
            expected = np.array(image.convert("RGB"))
    else:
        expected = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR if mode == "bgr" else cv2.IMREAD_GRAYSCALE)
    np.testing.assert_array_equal(actual.pixels, expected)
    with pytest.raises(ValueError):
        actual.pixels.flat[0] = 0


def test_pixel_cache_is_bounded_and_evicts_least_recent_content():
    cache = image_pixels.PixelCache(max_bytes=8, max_entries=2)
    calls = []
    def get(key, size=4):
        def create():
            calls.append(key)
            return np.zeros(size, np.uint8)
        return cache.get_or_create(key, create)
    first = get("first")
    get("second")
    assert get("first") is first
    get("third")
    get("second")
    assert calls == ["first", "second", "third", "second"]
    assert len(cache._entries) == 2 and cache._bytes == 8
    get("oversized", 9)
    get("oversized", 9)
    assert calls[-2:] == ["oversized", "oversized"]
    assert cache._bytes == 8 and len(cache._entries) == 2


def test_concurrent_requests_share_one_decode_and_failed_decode_is_not_cached(monkeypatch):
    raw = png_bytes(np.random.default_rng(8).integers(0, 256, (40, 60, 3), dtype=np.uint8))
    original = cv2.imdecode
    calls = []
    def decode(*args):
        calls.append(True)
        sleep(0.01)
        return original(*args)
    monkeypatch.setattr(cv2, "imdecode", decode)
    with ThreadPoolExecutor(max_workers=8) as executor:
        results = list(executor.map(lambda _: image_pixels.decode_pixels(raw, mode="bgr"), range(8)))
    assert len(calls) == 1 and all(result is results[0] for result in results)
    for _ in range(2):
        with pytest.raises(ValueError, match="image_unreadable"):
            image_pixels.decode_pixels(b"not an image", mode="bgr")
    assert len(calls) == 3


def visual_scene(tmp_path):
    pixels = np.random.default_rng(13).integers(0, 256, (90, 120, 3), dtype=np.uint8)
    template_path, target_path = tmp_path / "template.png", tmp_path / "target.png"
    template_path.write_bytes(png_bytes(pixels[30:50, 35:55]))
    target_path.write_bytes(png_bytes(pixels))
    kwargs = dict(asset_id="fixture", template_path=template_path, target_image_path=target_path,
                  label="control", semantic_action="locate_control", scales=(1.0,),
                  methods=("gray_template",), min_score=0.95)
    return pixels, kwargs


def test_visual_match_reuses_preparation_but_changed_file_moves_candidate(tmp_path, monkeypatch):
    pixels, kwargs = visual_scene(tmp_path)
    original_decode = cv2.imdecode
    calls = []
    def decode(*args):
        calls.append(True)
        return original_decode(*args)
    monkeypatch.setattr(cv2, "imdecode", decode)
    first = match_visual_asset(**kwargs, capture_id="capture-one")
    second = match_visual_asset(**kwargs, capture_id="capture-two")
    assert len(calls) == 2
    assert first["matched"] and second["matched"]
    assert second["candidate_freshness"]["capture_id"] == "capture-two"
    assert second["bbox"] == dict(x=35, y=30, w=20, h=20)
    path = kwargs["template_path"]
    metadata = path.stat()
    old_len = len(path.read_bytes())
    path.write_bytes(png_bytes(pixels[60:80, 75:95]))
    os.utime(path, ns=(metadata.st_atime_ns, metadata.st_mtime_ns))
    assert len(path.read_bytes()) == old_len
    third = match_visual_asset(**kwargs)
    assert len(calls) == 3
    assert third["matched"] and third["bbox"] == dict(x=75, y=60, w=20, h=20)
    assert first["can_authorize_click"] is third["can_authorize_click"] is False


def template_scene(tmp_path, monkeypatch):
    from app.learning_memory import templates
    pixels, kwargs = visual_scene(tmp_path)
    raw = kwargs["target_image_path"].read_bytes()
    png = kwargs["template_path"].read_bytes()
    digest = sha256(png).hexdigest()
    library = SimpleNamespace(_artifact_root=tmp_path, _workspace_root=tmp_path,
                              load_interface_content=lambda *_: {"content_sha256": "pinned"})
    value = dict(interface_id="interface", version_id="version", content_sha256="pinned",
                 label="control", interface_key="screen", state_key="ready", png_sha256=digest,
                 viewport_size=dict(width=120, height=90), crop_bbox=[35, 30, 20, 20],
                 target_offset=[0, 0, 20, 20], radius=25, min_score=0.92)
    template_path = templates._root(library) / (digest + ".png")
    template_path.parent.mkdir(parents=True)
    template_path.write_bytes(png)
    monkeypatch.setattr(templates, "_load", lambda *_: deepcopy(value))
    monkeypatch.setattr("app.desktop_review.interface_content.InterfaceContentService._require_active", lambda *_: None)
    request = dict(template_id="template-fixture", frame_sha256=sha256(raw).hexdigest(),
                   interface_key="screen", state_key="ready")
    frame = dict(image_path=str(kwargs["target_image_path"]), sha256=request["frame_sha256"], capture_id="fresh")
    return library, request, kwargs["target_image_path"], frame, template_path


def test_template_passes_verified_bytes_and_still_reads_files_after_matching(tmp_path, monkeypatch):
    from app.learning_memory.templates import match_template_frame
    library, request, path, frame, template_path = template_scene(tmp_path, monkeypatch)
    original = Path.read_bytes
    calls = []
    def read_bytes(file):
        calls.append(file)
        return original(file)
    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    result = match_template_frame(library, request, path, frame)
    assert result["status"] == "matched" and result["candidate"]["capture_id"] == "fresh"
    assert calls.count(path) == calls.count(template_path) == 2
    assert result["can_authorize_click"] is False


@pytest.mark.parametrize("changed_file,reason", [("frame", "frame changed during matching"),
                                                 ("template", "template changed during matching")])
def test_template_keeps_post_match_file_change_checks(tmp_path, monkeypatch, changed_file, reason):
    from app.learning_memory.templates import match_template_frame
    from app.operation import visual_asset_matching
    library, request, path, frame, template_path = template_scene(tmp_path, monkeypatch)
    original = visual_asset_matching.match_visual_asset
    def change_during_match(**kwargs):
        result = original(**kwargs)
        changed_path = path if changed_file == "frame" else template_path
        changed_path.write_bytes(changed_path.read_bytes() + b"changed")
        return result
    monkeypatch.setattr(visual_asset_matching, "match_visual_asset", change_during_match)
    with pytest.raises(ValueError, match=reason):
        match_template_frame(library, request, path, frame)
