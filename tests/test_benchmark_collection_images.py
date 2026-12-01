"""Archived evidence replays independently of its original source files.

The retired benchmark collector is not restored. Its image/JSON snapshot and
tamper-rejection assertions use the maintained authoring, observation archive
and result-proof consumers instead; these are not benchmark scores.
"""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import shutil

import pytest
from PIL import Image

from app.desktop_review.external_mapping import canonical_json_bytes
from app.function_memory.authoring import propose_step
from app.function_memory.verification import build_local_image_proof, validate_local_image_proof
from app.learning_memory.image_verification import load_reference_image, match_image_check
from app.learning_memory.learning_observation_source import (
    archive_learning_observation, load_learning_observation,
)
from app.learning_memory.workspace import MemoryWorkspace
from tests.helpers.memory_evidence import observation_scene
from tests.test_function_memory_authoring import original
from tests.test_function_memory_verification import memory_plan


def _archived_result(original):
    session, root, receipt, _response, frames, request = original
    source_bytes = Path(frames["after"]["image_path"]).read_bytes()
    candidate = propose_step(session, root, request)
    check = candidate["step"]["verification"]["image_check"]
    path = session / "replay-after.png"
    path.write_bytes(source_bytes)
    frame = {**deepcopy(frames["after"]), "image_path": str(path), "role": "after",
        "image_size": frames["after"]["window_size"]}
    return root, candidate, check, frame, source_bytes


def test_image_reference_is_archived_from_original_receipt_and_replayed(original):
    root, candidate, check, frame, expected = _archived_result(original)
    with MemoryWorkspace(root) as library:
        reference = load_reference_image(library, check)
        before = match_image_check(check, reference, frame)
    assert reference == expected
    assert before["matched"] is True and before["ambiguous"] is False
    assert candidate["status"] == "draft" and candidate["review_required"] is True
    assert candidate["source"]["task_effect_verified"] is None
    assert candidate["input_executed"] is False

    session, _root, receipt, _response, frames, _request = original
    receipt.write_bytes(b"original receipt is no longer available")
    Path(frames["before"]["image_path"]).write_bytes(b"changed before capture")
    Path(frames["after"]["image_path"]).write_bytes(b"changed after capture")
    with MemoryWorkspace(root) as library:
        reference = load_reference_image(library, check)
        assert match_image_check(check, reference, frame) == before
        assert library.load_interface_content(candidate["after"]["interface_id"],
            candidate["after"]["version_id"]) == candidate["after"]
    assert reference == expected
    assert not (session / "commands").exists()


def test_original_observation_json_and_png_replay_from_relocated_archive(observation_scene, tmp_path):
    root, event, observation = observation_scene
    png = Path(observation["frame"]["image_path"]).read_bytes()
    with MemoryWorkspace(root) as library:
        reference = archive_learning_observation(library, event=event, observation=observation)
        original = load_learning_observation(library, reference)
    descriptor = Path("desktop-review/learning-observations") / (reference["sha256"] + ".json")
    stored_json = (root / descriptor).read_bytes()
    stored = json.loads(stored_json)
    assert sha256(canonical_json_bytes(stored)).hexdigest() == reference["sha256"]
    assert stored["command_sha256"] == event["command_sha256"]
    assert stored["frame"]["image_path"] == "desktop-review/evidence-objects/" + observation["frame"]["sha256"] + ".png"

    copied = tmp_path / "relocated-archive"
    shutil.copytree(root, copied)
    Path(observation["frame"]["image_path"]).write_bytes(b"source PNG changed")
    (root / descriptor).write_bytes(b"source JSON changed")
    Path(original["frame"]["image_path"]).write_bytes(b"source archive PNG changed")
    observation["candidate"]["click_point"]["x"] += 1
    with MemoryWorkspace(copied) as library:
        replayed = load_learning_observation(library, reference)
    expected = deepcopy(original)
    expected["frame"]["image_path"] = str(copied / stored["frame"]["image_path"])
    assert replayed == expected
    assert (copied / descriptor).read_bytes() == stored_json
    assert Path(replayed["frame"]["image_path"]).read_bytes() == png
    assert not (copied / "commands").exists()


@pytest.mark.parametrize("change", ["reference_pixels", "claimed_capture_hash", "observation_json"])
def test_changed_archive_cannot_keep_a_prior_image_or_observation_proof(original, observation_scene, change):
    if change == "observation_json":
        root, event, observation = observation_scene
        with MemoryWorkspace(root) as library:
            reference = archive_learning_observation(library, event=event, observation=observation)
            path = root / "desktop-review/learning-observations" / (reference["sha256"] + ".json")
            value = json.loads(path.read_text(encoding="utf-8"))
            value["candidate"]["click_point"]["x"] += 1
            path.write_bytes(canonical_json_bytes(value) + b"\n")
            with pytest.raises(ValueError, match="learning_observation_archive_changed"):
                load_learning_observation(library, reference)
        return
    root, _candidate, check, frame, _raw = _archived_result(original)
    plan = memory_plan(check, count=1)
    step = plan["steps"][0]
    proof = build_local_image_proof(plan, step, frame, library_root=root)
    assert proof["image_match"]["matched"] is True
    result = {"judged_by": "function_memory", "verdict": "success", "function_memory_proof": proof}
    assert validate_local_image_proof(plan, step, frame, result, library_root=root) == proof
    reference_path = root / "desktop-review/evidence-objects" / (check["reference_sha256"] + ".png")
    image_path = reference_path if change == "reference_pixels" else Path(frame["image_path"])
    with Image.open(image_path) as image:
        replacement = image.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    replacement.save(image_path)
    replacement.close()
    if change == "claimed_capture_hash":
        # Rehashing a replacement and its outer declaration cannot grant the
        # frozen reference identity or preserve the previous success label.
        frame["sha256"] = sha256(image_path.read_bytes()).hexdigest()
        result["function_memory_proof"]["frame"]["sha256"] = frame["sha256"]
        result["function_memory_proof"]["image_match"]["capture_sha256"] = frame["sha256"]
        assert sha256(reference_path.read_bytes()).hexdigest() == check["reference_sha256"]
    else:
        assert sha256(Path(frame["image_path"]).read_bytes()).hexdigest() == frame["sha256"]
    with pytest.raises(ValueError, match="function_memory_image_proof_changed"):
        validate_local_image_proof(plan, step, frame, result, library_root=root)
