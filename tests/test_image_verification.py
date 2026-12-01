from hashlib import sha256
from io import BytesIO
from types import SimpleNamespace

import numpy as np
from PIL import Image
import pytest


def sample(tmp_path):
    pixels = np.random.default_rng(42).integers(0, 256, (60, 80, 3), dtype=np.uint8)
    stream = BytesIO()
    Image.fromarray(pixels).save(stream, format="PNG")
    raw = stream.getvalue()
    digest = sha256(raw).hexdigest()
    check = dict(contract_version="workflow_image_check.v1", reference_sha256=digest,
                 reference_size=[80, 60], template_bbox=[10, 10, 20, 20],
                 search_roi=[0, 0, 80, 60], threshold=0.95)
    path = tmp_path / "desktop-review" / "evidence-objects" / (digest + ".png")
    path.parent.mkdir(parents=True)
    path.write_bytes(raw)
    frame = dict(image_path=str(path), sha256=digest, image_size={"width": 80, "height": 60},
                 capture_id="fresh", window_identity={"handle": 1, "process_id": 2, "process_create_time": 3},
                 window_rect=[0, 0, 80, 60])
    return check, raw, pixels, frame


def test_unique_template_matches_and_binds_original_bytes(tmp_path):
    from app.learning_memory.image_verification import load_reference_image, match_image_check
    check, raw, _, frame = sample(tmp_path)
    assert load_reference_image(SimpleNamespace(_artifact_root=tmp_path), check) == raw
    proof = match_image_check(check, raw, frame)
    assert proof["matched"] is True
    assert proof["bbox"] == [10, 10, 20, 20]
    assert proof["capture_sha256"] == frame["sha256"]


def test_repeated_template_is_ambiguous(tmp_path):
    from app.learning_memory.image_verification import match_image_check
    check, raw, pixels, frame = sample(tmp_path)
    pixels[35:55, 45:65] = pixels[10:30, 10:30]
    Image.fromarray(pixels).save(frame["image_path"], format="PNG")
    frame["sha256"] = sha256(open(frame["image_path"], "rb").read()).hexdigest()
    result = match_image_check(check, raw, frame)
    assert result["matched"] is False and result["ambiguous"] is True


@pytest.mark.parametrize("field,value", [("threshold", True), ("threshold", 0.49),
    ("template_bbox", [-1, 0, 5, 5]), ("search_roi", [0, 0, 81, 60]), ("enabled", True)])
def test_invalid_configuration_rejected(tmp_path, field, value):
    from app.learning_memory.image_verification import validate_image_check
    check, _, _, _ = sample(tmp_path)
    check[field] = value
    with pytest.raises(ValueError):
        validate_image_check(check)


def test_reference_tampering_and_low_texture_rejected(tmp_path):
    from app.learning_memory.image_verification import load_reference_image
    check, raw, _, frame = sample(tmp_path)
    open(frame["image_path"], "wb").write(raw + b"changed")
    with pytest.raises(ValueError, match="sha256"):
        load_reference_image(SimpleNamespace(_artifact_root=tmp_path), check)


def test_polling_is_bounded_and_does_not_require_uia(tmp_path, monkeypatch):
    from app.learning_memory.image_verification import observe_image_check
    check, raw, pixels, frame = sample(tmp_path)
    pixels[:] = np.random.default_rng(99).integers(0, 256, pixels.shape, dtype=np.uint8)
    Image.fromarray(pixels).save(frame["image_path"], format="PNG")
    frame["sha256"] = sha256(open(frame["image_path"], "rb").read()).hexdigest()
    calls = []
    def capture(coordinator, handle, pid, *, recipe):
        assert recipe is None
        calls.append(True)
        return dict(frame, capture_id="fresh-" + str(len(calls))), {"uia": {"status": "not_required"}}
    monkeypatch.setattr("app.learning_memory.memory_observation.capture_memory_observation", capture)
    from tests.test_image_wait_early_exit import Clock
    clock = Clock()
    monkeypatch.setattr("app.learning_memory.image_verification.monotonic", clock.monotonic)
    monkeypatch.setattr("app.learning_memory.image_verification.sleep", clock.wait)
    result = observe_image_check(object(), target={"handle": 1, "process_id": 2},
        identity=frame["window_identity"], check=check, reference_raw=raw)
    assert result["complete"] is False
    assert len(result["evidence"]["attempts"]) == 20
    assert clock.now == 2


def test_polling_rejects_window_geometry_drift_between_attempts(tmp_path, monkeypatch):
    from app.learning_memory.image_verification import observe_image_check
    check, raw, _, frame = sample(tmp_path)
    count = []
    def capture(*args, **kwargs):
        count.append(True)
        return dict(frame, window_rect=[5, 5, 85, 65] if len(count) > 1 else frame["window_rect"]), {}
    def match(*args):
        return {"matched": False, "reason": "image_not_matched"}
    monkeypatch.setattr("app.learning_memory.memory_observation.capture_memory_observation", capture)
    monkeypatch.setattr("app.learning_memory.image_verification.match_image_check", match)
    monkeypatch.setattr("app.learning_memory.image_verification.sleep", lambda _: None)
    result = observe_image_check(object(), target={"handle": 1, "process_id": 2},
        identity=frame["window_identity"], check=check, reference_raw=raw)
    assert result["reason"] == "workflow_image_observation_geometry_changed"
    assert len(count) == 2


def test_low_texture_reference_is_rejected(tmp_path):
    from app.learning_memory.image_verification import load_reference_image
    check, _, _, _ = sample(tmp_path)
    stream = BytesIO()
    Image.new("RGB", (80, 60), "white").save(stream, format="PNG")
    raw = stream.getvalue()
    check["reference_sha256"] = sha256(raw).hexdigest()
    path = tmp_path / "desktop-review/evidence-objects" / (check["reference_sha256"] + ".png")
    path.write_bytes(raw)
    with pytest.raises(ValueError, match="texture"):
        load_reference_image(SimpleNamespace(_artifact_root=tmp_path), check)


def test_overlapping_distinct_matches_are_not_suppressed(tmp_path):
    from app.learning_memory.image_verification import match_image_check
    check, _, pixels, frame = sample(tmp_path)
    stripe = np.random.default_rng(5).integers(0, 256, (20, 10, 3), dtype=np.uint8)
    pixels[:20, :30] = np.tile(stripe, (1, 3, 1))
    Image.fromarray(pixels).save(frame["image_path"], format="PNG")
    raw = open(frame["image_path"], "rb").read()
    check.update(reference_sha256=sha256(raw).hexdigest(), template_bbox=[0, 0, 20, 20], search_roi=[0, 0, 30, 20])
    frame["sha256"] = check["reference_sha256"]
    result = match_image_check(check, raw, frame)
    assert result["ambiguous"] is True and result["matched"] is False


def color_state_sample(tmp_path):
    """A textured status region whose state is encoded by its RGB offset."""
    check, _, pixels, frame = sample(tmp_path)
    texture = np.random.default_rng(531).integers(0, 64, (20, 20, 1), dtype=np.uint8)
    texture = np.repeat(texture, 3, axis=2)
    pixels[10:30, 10:30] = texture + np.array([0, 128, 0], dtype=np.uint8)
    stream = BytesIO()
    Image.fromarray(pixels).save(stream, format="PNG")
    raw = stream.getvalue()
    digest = sha256(raw).hexdigest()
    path = tmp_path / "desktop-review" / "evidence-objects" / (digest + ".png")
    path.write_bytes(raw)
    check.update(reference_sha256=digest)
    frame.update(image_path=str(path), sha256=digest)
    return check, raw, pixels, frame


@pytest.mark.parametrize("change", ["red", "brightness", "contrast"])
def test_color_or_intensity_state_change_cannot_pass_on_structure_alone(tmp_path, change):
    from app.learning_memory.image_verification import match_image_check
    check, raw, pixels, frame = color_state_sample(tmp_path)
    template = pixels[10:30, 10:30].copy()
    if change == "red":
        pixels[10:30, 10:30] = template[:, :, [1, 0, 2]]
    elif change == "brightness":
        pixels[10:30, 10:30] = template + 60
    else:
        pixels[10:30, 10:30] = template // 2
    stream = BytesIO()
    Image.fromarray(pixels).save(stream, format="PNG")
    current = stream.getvalue()
    frame["sha256"] = sha256(current).hexdigest()
    result = match_image_check(check, raw, frame, current_raw=current)
    assert result["matched"] is False
    assert result["score"] < check["threshold"]


@pytest.mark.parametrize("change", ["identical", "small_noise", "moved", "wrong_color_decoy"])
def test_color_preserving_result_still_matches_the_right_location(tmp_path, change):
    from app.learning_memory.image_verification import match_image_check
    check, raw, pixels, frame = color_state_sample(tmp_path)
    expected = [10, 10, 20, 20]
    if change == "small_noise":
        pixels[10:30, 10:30] = np.clip(pixels[10:30, 10:30].astype(int) +
            np.random.default_rng(9).integers(-2, 3, (20, 20, 3)), 0, 255).astype(np.uint8)
    elif change in {"moved", "wrong_color_decoy"}:
        pixels[35:55, 45:65] = pixels[10:30, 10:30]
        pixels[10:30, 10:30] = (pixels[10:30, 10:30][:, :, [1, 0, 2]]
            if change == "wrong_color_decoy" else 0)
        expected = [45, 35, 20, 20]
    stream = BytesIO()
    Image.fromarray(pixels).save(stream, format="PNG")
    current = stream.getvalue()
    frame["sha256"] = sha256(current).hexdigest()
    result = match_image_check(check, raw, frame, current_raw=current)
    assert result["matched"] is True and result["ambiguous"] is False
    assert result["bbox"] == expected


def test_identical_colored_result_can_meet_an_exact_threshold(tmp_path):
    from app.learning_memory.image_verification import match_image_check
    check, raw, _, frame = color_state_sample(tmp_path)
    check["threshold"] = 1.0
    result = match_image_check(check, raw, frame)
    assert result["matched"] is True and result["score"] == 1.0


@pytest.mark.parametrize("glyph_offset", [1, 2])
def test_small_glyph_render_offsets_keep_the_same_colored_ui_state(tmp_path, glyph_offset):
    import cv2
    from app.learning_memory.image_verification import match_image_check
    reference = np.full((63, 124, 3), (25, 92, 59), dtype=np.uint8)
    reference[35:, :72] = 240
    current = reference.copy()
    for pixels, offset in ((reference, 0), (current, glyph_offset)):
        cv2.putText(pixels, "Chart Tools", (22, 18 + offset), cv2.FONT_HERSHEY_SIMPLEX,
            .4, (215, 231, 222), 1, cv2.LINE_AA)
        cv2.putText(pixels, "Design", (4, 53), cv2.FONT_HERSHEY_SIMPLEX,
            .5, (25, 92, 59), 1, cv2.LINE_AA)
    encoded = []
    for pixels in (reference, current):
        stream = BytesIO()
        Image.fromarray(pixels).save(stream, format="PNG")
        encoded.append(stream.getvalue())
    raw, now = encoded
    check = {"contract_version": "workflow_image_check.v1", "reference_sha256": sha256(raw).hexdigest(),
        "reference_size": [124, 63], "template_bbox": [0, 0, 124, 63],
        "search_roi": [0, 0, 124, 63], "threshold": 0.95}
    frame = {"capture_id": "render-offset", "sha256": sha256(now).hexdigest(),
        "image_size": {"width": 124, "height": 63}, "window_rect": [0, 0, 124, 63]}
    result = match_image_check(check, raw, frame, current_raw=now)
    assert result["matched"] is True and result["ambiguous"] is False
