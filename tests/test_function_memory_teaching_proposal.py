"""Offline proposals use actual matching and authenticated original PNGs."""
from copy import deepcopy
from hashlib import sha256

import numpy as np
from PIL import Image, ImageDraw
import pytest

from app.core.json_snapshot import write_json_snapshot
from app.function_memory.teaching_proposal import propose_recorded_click
from app.learning_memory.image_verification import match_image_check


@pytest.fixture
def recorded(tmp_path):
    session = tmp_path / "session-one"
    before = np.full((240, 360, 3), 235, np.uint8)
    rng = np.random.default_rng(11)
    before[60:80, 146:174] = rng.integers(0, 180, (20, 28, 3), dtype=np.uint8)
    before[60:80, 78:114] = rng.integers(0, 180, (20, 36, 3), dtype=np.uint8)
    after = before.copy()
    # The command exposes a separate, textured UI state rather than merely
    # changing its own hover/pressed highlight.
    after[60:84, 250:290] = rng.integers(30, 160, (24, 40, 3), dtype=np.uint8)
    identity = {"handle": 11, "process_id": 22, "process_create_time": 33.0}
    receipt = {"contract_version": "function_memory_demonstration_receipt.v1",
        "recording_id": "recording-one", "event_id": "click-one", "source": "manual_click",
        "status": "recorded", "action_executed": True, "dispatch_attempted": True,
        "observation_settled": True, "gaps": [], "error": None,
        "action": {"kind": "click", "click_kind": "single", "position": [160, 70]},
        "window_identity": identity, "window_rect": [30, 40, 390, 280],
        "native_identity": {"contract_version": "windows_native_identity_observation_v1",
            "provider": "windows_native_identity", "status": "observed", "target_window_handle": 11,
            "process_id": 22, "process_create_time": 33.0, "executable_path": r"C:\Apps\Records.exe"}}
    path = session / "function-recordings/recording-one/events/click-one.json"
    path.parent.mkdir(parents=True)

    def persist(first=before, second=after):
        for view, pixels in (("before", first), ("after", second)):
            image = session / (view + ".png")
            Image.fromarray(pixels).save(image)
            receipt[view] = {"status": "referenced", "capture_id": view,
                "image_path": str(image), "sha256": sha256(image.read_bytes()).hexdigest(),
                "image_size": {"width": 360, "height": 240}, "window_identity": deepcopy(identity),
                "window_rect": [30, 40, 390, 280], "application": {"executable_name": "records.exe"}}
        write_json_snapshot(path, receipt)

    persist()
    return session, path, receipt, before, after, persist


def test_suggestion_matches_original_target_and_independent_after_state_without_writes(recorded):
    session, path, receipt, _, _, _ = recorded
    originals = {str(file): file.read_bytes() for file in session.rglob("*") if file.is_file()}
    result = propose_recorded_click(session, "recording-one", "click-one")
    assert result["status"] == "suggested"
    boxes = result["boxes"]
    assert boxes["target_bbox"] == [144, 58, 32, 24]
    assert boxes["anchor_bbox"] != boxes["target_bbox"]
    tx, ty, tw, th = boxes["target_bbox"]
    assert [tx+tw//2, ty+th//2] == receipt["action"]["position"]
    assert boxes["after_bbox"][0] > tx+tw
    check = {"contract_version": "workflow_image_check.v1", "reference_sha256": receipt["after"]["sha256"],
        "reference_size": [360, 240], "template_bbox": boxes["after_bbox"],
        "search_roi": boxes["after_bbox"], "threshold": .95}
    reference = (session / "after.png").read_bytes()
    assert match_image_check(check, reference, receipt["after"])["matched"] is True
    assert match_image_check(check, reference, receipt["before"])["reason"] == "image_not_matched"
    assert {str(file): file.read_bytes() for file in session.rglob("*") if file.is_file()} == originals
    assert path.is_file()


@pytest.mark.parametrize("change", ["none", "highlight"])
def test_no_change_or_only_clicked_control_highlight_needs_agent(recorded, change):
    session, _, _, before, _, persist = recorded
    after = before.copy()
    if change == "highlight":
        after[58:82, 144:176] = 255-before[58:82, 144:176]
    persist(before, after)
    result = propose_recorded_click(session, "recording-one", "click-one")
    assert result["status"] == "needs_review"
    assert all(box is None for box in result["boxes"].values())
    assert "Agent" in result["reason"]


def test_distinctive_sheet_cell_still_needs_task_selection_semantics(recorded):
    session, path, receipt, before, _, persist = recorded
    grid = before.copy()
    grid[::20] = 60
    grid[:, ::50] = 60
    # Unique content does not turn this task-specific cell into a fixed button.
    grid[62:76, 152:170] = np.random.default_rng(99).integers(0, 255, (14, 18, 3), dtype=np.uint8)
    changed = grid.copy()
    changed[60:80, 150:200] = 90
    persist(grid, changed)
    write_json_snapshot(path, receipt)
    result = propose_recorded_click(session, "recording-one", "click-one")
    assert result["status"] == "needs_review"
    assert "单元格" in result["reason"]
    assert all(box is None for box in result["boxes"].values())


def test_control_highlight_plus_sheet_header_arrows_still_needs_agent(recorded):
    session, _, _, before, _, persist = recorded
    grid = before.copy()
    grid[150::20] = 80
    grid[150:, ::50] = 80
    after = grid.copy()
    after[58:82, 144:176] = 255-grid[58:82, 144:176]
    # A header arrow is task-dependent evidence, even though it is a real change
    # away from the clicked toolbar control.
    after[153:165, 236:248] = np.random.default_rng(9).integers(0, 200, (12, 12, 3), dtype=np.uint8)
    persist(grid, after)
    result = propose_recorded_click(session, "recording-one", "click-one")
    assert result["status"] == "needs_review"
    assert all(box is None for box in result["boxes"].values())


def test_repeating_visual_tiles_do_not_make_a_unique_target(recorded):
    session, _, _, _, _, persist = recorded
    tile = np.random.default_rng(5).integers(0, 220, (40, 48, 3), dtype=np.uint8)
    before = np.tile(tile, (6, 8, 1))[:, :360]
    after = before.copy()
    after[180:200, 250:290] = 250
    persist(before, after)
    result = propose_recorded_click(session, "recording-one", "click-one")
    assert result["status"] == "needs_review"
    assert "唯一定位" in result["reason"]


@pytest.mark.parametrize("change", ["pending", "not_executed", "unsettled", "gaps", "identity",
    "native", "digest", "size", "outside", "unproven_double", "geometry"])
def test_untrustworthy_original_evidence_never_returns_boxes(recorded, change, tmp_path):
    session, path, receipt, _, _, _ = recorded
    if change == "pending": receipt["status"] = "dispatching"
    elif change == "not_executed": receipt["action_executed"] = None
    elif change == "unsettled": receipt["observation_settled"] = False
    elif change == "gaps": receipt["gaps"] = ["missing_after"]
    elif change == "identity": receipt["after"]["window_identity"]["handle"] = 99
    elif change == "native": receipt["native_identity"]["process_create_time"] = 99.0
    elif change == "digest": receipt["before"]["sha256"] = "0"*64
    elif change == "size": receipt["before"]["image_size"]["width"] = 999
    elif change == "outside": receipt["before"]["image_path"] = str(tmp_path / "outside.png")
    elif change == "unproven_double": receipt["action"]["click_kind"] = "double"
    elif change == "geometry":
        receipt["window_rect"] = receipt["before"]["window_rect"] = receipt["after"]["window_rect"] = [0, 0, 1, 1]
    write_json_snapshot(path, receipt)
    result = propose_recorded_click(session, "recording-one", "click-one")
    assert result["status"] == "needs_review"
    assert all(box is None for box in result["boxes"].values())


def test_missing_source_is_a_review_request(tmp_path):
    assert propose_recorded_click(tmp_path, "recording-one", "absent")["status"] == "needs_review"


@pytest.mark.parametrize("click_kind", ["single", "double"])
def test_extracted_stable_context_is_preferred_using_original_click_evidence(recorded, monkeypatch, click_kind):
    session, path, receipt, _, _, _ = recorded
    if click_kind == "double":
        from tests.test_function_memory_demonstration import as_double
        as_double(receipt)
        write_json_snapshot(path, receipt)
    originals = {str(file): file.read_bytes() for file in session.rglob("*") if file.is_file()}
    calls = []
    anchor = {"x": 78, "y": 60, "w": 36, "h": 20}

    def extract(before_png, after_png, **options):
        calls.append((before_png, after_png, options))
        return {"status": "ready", "candidates": [{"bbox": anchor}]}

    monkeypatch.setattr("app.function_memory.teaching_proposal.extract_button_contexts", extract)
    result = propose_recorded_click(session, "recording-one", "click-one")
    assert result["status"] == "suggested"
    assert result["boxes"]["anchor_bbox"] == [78, 60, 36, 20]
    assert len(calls) == 1
    assert calls[0] == ((session / "before.png").read_bytes(), (session / "after.png").read_bytes(),
                        {"target_bbox": [144, 58, 32, 24], "limit": 3})
    assert {str(file): file.read_bytes() for file in session.rglob("*") if file.is_file()} == originals
    assert receipt["action"]["click_kind"] == click_kind


def test_extracted_candidates_still_require_independent_stable_production_match(recorded, monkeypatch):
    session, _, _, _, _, _ = recorded
    monkeypatch.setattr("app.function_memory.teaching_proposal.extract_button_contexts", lambda *args, **kwargs: {
        "status": "ready", "candidates": [
            {"bbox": {"x": 144, "y": 58, "w": 32, "h": 24}},  # clicked target
            {"bbox": {"x": 250, "y": 60, "w": 40, "h": 24}},  # changed after region
            {"bbox": {"x": 78, "y": 60, "w": 36, "h": 20}}]})
    result = propose_recorded_click(session, "recording-one", "click-one")
    assert result["status"] == "suggested"
    assert result["boxes"]["anchor_bbox"] == [78, 60, 36, 20]


def test_real_caption_extraction_flows_into_the_automatic_proposal(recorded):
    from app.learning_memory.button_contexts import extract_button_contexts
    session, _, _, before, after, persist = recorded
    for pixels in (before, after):
        pixels[60:80, 78:114] = 235
        image = Image.fromarray(pixels)
        ImageDraw.Draw(image).text((78, 12), "Record tools", fill=(20, 20, 20))
        pixels[:] = np.array(image)
    persist(before, after)
    contexts = extract_button_contexts((session / "before.png").read_bytes(), (session / "after.png").read_bytes(),
        target_bbox=[144, 58, 32, 24])
    assert contexts["status"] == "ready"
    result = propose_recorded_click(session, "recording-one", "click-one")
    assert result["status"] == "suggested"
    assert result["boxes"]["anchor_bbox"] == [contexts["candidates"][0]["bbox"][key]
        for key in ("x", "y", "w", "h")]
    x, y, width, height = result["boxes"]["anchor_bbox"]
    assert y+height < result["boxes"]["target_bbox"][1]
    assert np.array_equal(before[y:y+height, x:x+width], after[y:y+height, x:x+width])


@pytest.mark.parametrize("status", ["not_found", "unavailable"])
def test_extractor_miss_only_keeps_independently_verified_existing_context(recorded, monkeypatch, status):
    session, _, _, before, after, persist = recorded
    monkeypatch.setattr("app.function_memory.teaching_proposal.extract_button_contexts", lambda *args, **kwargs: {
        "status": status, "candidates": []})
    assert propose_recorded_click(session, "recording-one", "click-one")["status"] == "suggested"
    before[60:80, 78:114] = 235
    after[60:80, 78:114] = 235
    persist(before, after)
    result = propose_recorded_click(session, "recording-one", "click-one")
    assert result["status"] == "needs_review"
    assert all(value is None for value in result["boxes"].values())


@pytest.mark.parametrize("bbox", [None, [-1, 20, 20, 20], [350, 20, 30, 20],
    {"x": True, "y": 60, "w": 36, "h": 20}, [144, 58, 32, 24], [250, 60, 40, 24], [10, 10, 30, 20]])
def test_unusable_extracted_context_never_turns_missing_evidence_into_a_suggestion(recorded, monkeypatch, bbox):
    session, _, _, before, after, persist = recorded
    before[60:80, 78:114] = 235
    after[60:80, 78:114] = 235
    persist(before, after)
    monkeypatch.setattr("app.function_memory.teaching_proposal.extract_button_contexts", lambda *args, **kwargs: {
        "status": "ready", "candidates": [{"bbox": bbox}]})
    result = propose_recorded_click(session, "recording-one", "click-one")
    assert result["status"] == "needs_review"
    assert all(value is None for value in result["boxes"].values())


@pytest.mark.parametrize("change", ["receipt", "image"])
def test_source_rewritten_during_context_extraction_is_not_suggested(recorded, monkeypatch, change):
    session, path, receipt, _, _, _ = recorded

    def extract(*args, **kwargs):
        if change == "receipt":
            receipt["action"]["position"][0] += 1
            write_json_snapshot(path, receipt)
        else:
            (session / "before.png").write_bytes(b"rewritten")
        return {"status": "ready", "candidates": [{"bbox": [78, 60, 36, 20]}]}

    monkeypatch.setattr("app.function_memory.teaching_proposal.extract_button_contexts", extract)
    result = propose_recorded_click(session, "recording-one", "click-one")
    assert result["status"] == "needs_review"
    assert all(value is None for value in result["boxes"].values())
