"""Regression from the original 1104 -> 1184 Edge capture failure, without input.

The PNGs are the unmodified web-local teaching/trial captures from
appweb-20261204-182710-7c2fca/attempt-09-fe53db6bebed. The after-action
composition below is synthetic; no browser result is inferred from it.
"""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import shutil
from types import SimpleNamespace

from PIL import Image
import pytest

from app.core.json_snapshot import write_json_snapshot
from app.core.artifact_paths import artifact_io_path, read_artifact_bytes
from app.function_memory.authoring import propose_step
from app.learning_memory.image_verification import image_proof_current, match_image_check
from app.learning_memory.target_resolution import resolve_target_recipe
from app.learning_memory.templates import locate_template
from app.learning_memory.workspace import MemoryWorkspace


FIXTURES = Path(__file__).parent / "fixtures" / "function_memory_resize"


def _browser_pair(tmp_path, names=("learn-before", "learn-after", "resized-before")):
    session, root = tmp_path / "session", tmp_path / "library"
    for name in ("responses", "captures", "agent-commands"):
        (session / name).mkdir(parents=True)
    identity = {"handle": 11, "process_id": 22, "process_create_time": 33.0}

    def frame(name):
        path = session / "captures" / (name + ".png")
        shutil.copyfile(FIXTURES / (name + ".png"), path)
        with Image.open(path) as image:
            width, height = image.size
        return {"capture_id": name, "image_path": str(path), "sha256": sha256(path.read_bytes()).hexdigest(),
            "image_size": {"width": width, "height": height}, "window_rect": [0, 0, width, height],
            "window_identity": deepcopy(identity), "application": {"executable_name": "msedge.exe"}}

    before, after, current = (frame(name) for name in names)
    receipt = {"status": "returned", "command": {"kind": "step", "operation": "execute_recognition_plan",
        "request": {"goal": "Sort by Name", "click_kind": "single"}},
        "result": {"contract_version": "local_direct_step_v1", "phase": "returned", "action_executed": True,
            "capture": before, "observation": {"status": "captured", "capture": after},
            "response": {"success": True, "data": {"result": {"execution_path": {"action_executed": True}}}}},
        "observation": after}
    write_json_snapshot(session / "responses" / "original-click.json", receipt)
    candidate = propose_step(session, root, {"execution_request_id": "original-click",
        "target_bbox": [47, 268, 252, 49], "anchor_bbox": [299, 267, 254, 50],
        "after_bbox": [47, 268, 252, 49]})
    return root, candidate, before, after, current


@pytest.fixture
def original_browser_pair(tmp_path):
    return _browser_pair(tmp_path)


def test_unchanged_exact_image_without_ocr_still_checks_inverted_caption_duplicates(original_browser_pair, monkeypatch):
    from PIL import ImageOps
    root, candidate, _, _, current = original_browser_pair
    def no_ocr(*_args):
        raise ImportError("No module named rapidocr_onnxruntime")
    monkeypatch.setattr("app.learning_memory.button_text._read_rows", no_ocr)
    with Image.open(current["image_path"]) as image:
        image.paste(ImageOps.invert(image.crop((47, 267, 299, 317)).convert("RGB")), (850, 267))
        image.save(current["image_path"])
    current["sha256"] = sha256(Path(current["image_path"]).read_bytes()).hexdigest()
    action = candidate["step"]["action"]
    with MemoryWorkspace(root) as library:
        result = resolve_target_recipe(library, action["target_memory"], frame=current,
            observations={}, bindings={"action": action})
    assert result["status"] == "ambiguous" and result["reason"] == "target_ambiguous"
    assert result["candidate"] is None and not result["context_verified"]


@pytest.fixture
def hovered_browser_pair(tmp_path):
    return _browser_pair(tmp_path, ("hover-learn-before", "hover-learn-after", "hover-resized-before"))


@pytest.mark.parametrize("mutation", [None, "translated", "target_duplicate", "target_inverse_duplicate",
    "anchor_duplicate", "missing_anchor", "glyph_changed", "another_row"])
def test_original_hover_captions_resolve_without_an_ocr_backend(hovered_browser_pair, monkeypatch, mutation):
    root, candidate, _, _, current = hovered_browser_pair
    def no_ocr(*_args):
        raise ImportError("No module named rapidocr_onnxruntime")
    monkeypatch.setattr("app.learning_memory.button_text._read_rows", no_ocr)
    if mutation is not None:
        with Image.open(current["image_path"]) as image:
            if mutation in {"target_duplicate", "target_inverse_duplicate", "anchor_duplicate"}:
                left, right = (299, 553) if mutation == "anchor_duplicate" else (47, 299)
                duplicate = image.crop((left, 267, right, 317))
                if mutation == "target_inverse_duplicate":
                    from PIL import ImageOps
                    duplicate = ImageOps.invert(duplicate.convert("RGB"))
                image.paste(duplicate, (850, 267))
            elif mutation == "translated":
                header = image.crop((46, 267, 806, 318))
                image.paste((245, 248, 251), (46, 267, 886, 318))
                image.paste(header, (126, 267))
            elif mutation == "missing_anchor":
                image.paste((217, 231, 243), (299, 267, 553, 317))
            elif mutation == "glyph_changed":
                # Add a new stroke beside the actual Name glyph, within its
                # matched background margin. Even one changed bit is refused.
                image.putpixel((114, 290), (0, 0, 0))
            else:
                image.paste(image.crop((46, 267, 806, 318)), (46, 400))
                image.paste((245, 248, 251), (46, 267, 806, 318))
            image.save(current["image_path"])
        current["sha256"] = sha256(Path(current["image_path"]).read_bytes()).hexdigest()
    action = candidate["step"]["action"]
    with MemoryWorkspace(root) as library:
        result = resolve_target_recipe(library, action["target_memory"], frame=current,
            observations={}, bindings={"action": action})
    if mutation in {None, "translated"}:
        assert result["status"] == "matched" and result["context_verified"] is True
        assert result["candidate"]["bbox"] == {"x": 147 if mutation == "translated" else 67, "y": 285, "w": 45, "h": 13}
        assert result["candidate"]["source"] == "memory_row_glyphs"
        assert result["evidence"]["glyph_pixel_pair_verified"] is True
        assert not result["evidence"].get("local_ocr_used")
    else:
        assert result["status"] != "matched" and result["candidate"] is None
        assert not result["context_verified"]


@pytest.mark.parametrize("translation", [0, 80])
def test_original_png_pair_replays_unchanged_pixels_on_resized_canvas(original_browser_pair, monkeypatch, translation):
    root, candidate, before, _, current = original_browser_pair
    # Actual installed OCR returned .739 for both source captions. Keep the
    # regression independent of optional model availability and future outputs.
    monkeypatch.setattr("app.learning_memory.button_text._read_rows",
        lambda *_: (("Region", .7388431515012469, (5.66, 21., 67., 23.67)),))
    if translation:
        with Image.open(current["image_path"]) as image, Image.open(before["image_path"]) as source:
            image.paste((245, 248, 251), (45, 265, 808, 320))
            image.paste(source.crop((46, 267, 806, 318)), (46+translation, 267))
            image.save(current["image_path"])
        current["sha256"] = sha256(Path(current["image_path"]).read_bytes()).hexdigest()
    action = candidate["step"]["action"]
    # Reload the persisted v1 recipe and descriptors, as an existing memory is
    # replayed. No new descriptor fields or re-authoring are needed for resize.
    with MemoryWorkspace(root) as library:
        result = resolve_target_recipe(library, action["target_memory"], frame=current,
            observations={}, bindings={"action": action})
    assert result["status"] == "matched" and result["context_verified"] is True
    assert result["candidate"]["bbox"] == {"x": 47+translation, "y": 268, "w": 252, "h": 49}
    assert result["candidate"]["viewport_size"] == {"width": 1184, "height": 692}
    assert result["evidence"]["exact_pixel_pair_verified"] is True


@pytest.mark.parametrize("after_state", [False, True])
def test_original_header_after_check_remains_state_sensitive_on_resized_canvas(original_browser_pair, after_state):
    _, candidate, _, after, current = original_browser_pair
    if after_state:
        # Simulate only the learned header state, retaining the independent new
        # trial rows. Business sorting is deliberately outside this image test.
        with Image.open(current["image_path"]) as image, Image.open(after["image_path"]) as source:
            image.paste(source.crop((44, 265, 303, 320)), (44, 265))
            image.save(current["image_path"])
        current["sha256"] = sha256(Path(current["image_path"]).read_bytes()).hexdigest()
    check = candidate["step"]["verification"]["image_check"]
    proof = match_image_check(check, Path(after["image_path"]).read_bytes(), current)
    assert proof["matched"] is after_state
    assert proof["threshold"] == .95
    observation = {"source": "image_template", "capture_id": current["capture_id"],
        "capture_sha256": current["sha256"], "image_size": current["image_size"],
        "values": {"image_check": proof}}
    assert image_proof_current(check, observation) is after_state


def test_persisted_pair_and_template_reopen_an_ordinary_deep_capture_path(original_browser_pair, monkeypatch, tmp_path):
    root, candidate, _, _, current = original_browser_pair
    directory = tmp_path / "deep-session"
    while len(str(directory)) < 300:
        directory /= "capture-directory-segment"
    artifact_io_path(directory).mkdir(parents=True)
    path = directory / "original-resized-current.png"
    artifact_io_path(path).write_bytes(read_artifact_bytes(current["image_path"]))
    current["image_path"] = str(path)
    monkeypatch.setattr("app.learning_memory.button_text._read_rows",
        lambda *_: (("Region", .7388431515012469, (5.66, 21., 67., 23.67)),))
    action = candidate["step"]["action"]
    reference = action["target_memory"]
    events = SimpleNamespace(session=artifact_io_path(directory), _event=lambda *_: {"before": current})
    with MemoryWorkspace(root) as library:
        result = resolve_target_recipe(library, reference, frame=current, observations={}, bindings={"action": action})
        match = locate_template(library, events, "original", {**reference, "view": "before", "event_id": "original",
            "template_id": candidate["templates"]["target"]["template_id"], "frame_sha256": current["sha256"]})
        assert result["status"] == match["status"] == "matched"
        assert result["evidence"]["exact_pixel_pair_verified"] is True
        current["sha256"] = "0" * 64
        assert resolve_target_recipe(library, reference, frame=current, observations={},
            bindings={"action": action})["reason"] == "current_frame_invalid"
