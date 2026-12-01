"""Offline Studio mode controls; no hook or real input is started."""
from copy import deepcopy

import pytest

from tests.test_function_studio_retake import scene, action
from tests.test_function_memory_authoring import original
from tests.test_function_memory_demonstration import demonstration


@pytest.mark.parametrize("requested,expected", [(None, "single"), ("single", "single"), ("double", "double")])
def test_start_submits_explicit_mode_and_keeps_default_single(scene, requested, expected):
    studio, fake, _, _ = scene
    action(studio, "start_recording", **({} if requested is None else {"click_kind": requested}))
    assert fake.commands[-1][1]["request"]["click_kind"] == expected


@pytest.mark.parametrize("mode", ["right", "", None, True])
def test_invalid_start_mode_is_rejected_before_recording_or_draft_changes(scene, mode):
    studio, fake, _, _ = scene
    before = deepcopy(studio.draft)
    with pytest.raises(ValueError, match="单击|双击"):
        action(studio, "start_recording", click_kind=mode)
    assert not fake.commands and studio.draft == before


@pytest.mark.parametrize("requested,expected", [(None, "double"), ("single", "single"), ("double", "double")])
def test_paused_settled_resume_can_keep_or_choose_mode(scene, requested, expected):
    studio, fake, _, _ = scene
    fake.recording.update(state="paused", click_kind="double", can_change_click_kind=True,
                         recording_id="recording-fixture", hook={"state": "paused"})
    (fake.session / "function-recordings" / "recording-fixture").mkdir(parents=True)
    action(studio, "resume_recording", **({} if requested is None else {"click_kind": requested}))
    assert fake.commands[-1][1]["request"]["click_kind"] == expected


def test_paused_unsettled_mode_change_is_rejected_without_submitting(scene):
    studio, fake, _, _ = scene
    fake.recording.update(state="paused", click_kind="double", can_change_click_kind=False,
                         settlement_pending=True, active_event_id="unknown-original",
                         recording_id="recording-fixture", hook={"state": "paused"})
    with pytest.raises(ValueError, match="结算"):
        action(studio, "resume_recording", click_kind="single")
    assert not fake.commands and fake.recording["click_kind"] == "double"


# Complete offline physical/controller facts are fixture evidence, never a claim
# that the Windows hook or real mouse input has been accepted on this machine.
def double_receipt(single):
    receipt = deepcopy(single)
    receipt["action"]["click_kind"] = "double"
    position = deepcopy(receipt["action"]["position"])
    receipt.update(occurred_at=1.0, physical_down_at=1.0, physical_up_at=1.11,
                   intent_ready_at=1.11, queued_at=1.12)
    receipt["physical_clicks"] = [
        {"down_at": 1.0, "up_at": 1.01, "down_position": position, "up_position": position,
         "native_down_time_ms": 1000, "native_up_time_ms": 1010},
        {"down_at": 1.1, "up_at": 1.11, "down_position": position, "up_position": position,
         "native_down_time_ms": 1100, "native_up_time_ms": 1110}]
    receipt["double_click_settings"] = {"time_ms": 500, "width_px": 4, "height_px": 4}
    receipt["original_dispatch"] = {"clicked": True, "click_count": 2,
        "double_click_within_system_interval": True, "double_click_time_ms": 500,
        "double_click_dispatch_interval_ms": 100,
        "click_events": [{"index": i, "down": {"state": "down", "button": "left",
            "dispatched_monotonic_ns": stamp}, "up": {"state": "up", "button": "left"}}
            for i, stamp in [(1, 1000000000), (2, 1100000000)]]}
    return receipt


def test_manual_double_adoption_save_review_compile_edit_and_retake_preserve_original_mode(scene):
    from tests.test_function_studio_retake import begin, choose
    from app.function_memory.image_editor import read_step_edit_context, propose_step_edit
    from app.function_memory.studio import FunctionStudio
    studio, fake, old_entry, boxes = scene
    fake.template = double_receipt(fake.template)
    action(studio, "start_recording", click_kind="double")
    receipt = fake.event("double-source")
    action(studio, "stop_recording")
    row = deepcopy(studio.draft["steps"][-1])
    assert row["click_kind"] == "double"
    row["boxes"] = {key: boxes[key] for key in ("target_bbox", "anchor_bbox", "after_bbox")}
    draft = studio.draft
    action(studio, "update_draft", title=draft["title"], goal=draft["goal"], agent_prepares=draft["agent_prepares"],
           business_checklist=draft["business_checklist"], steps=[row], replace_completion=True)
    saved = action(studio, "save_draft")["draft"]
    action(studio, "review_draft")
    definition = studio.entry["definition"]
    compiled = studio.catalog.compile(saved["memory_id"], saved["revision_sha256"], {},
                                      prepared_context={"selection_summary": "Current data."})
    assert compiled["steps"][0]["action"]["click_kind"] == "double"
    assert studio.catalog.get(old_entry["memory_id"], old_entry["revision_sha256"])["definition"] == old_entry["definition"]
    context = read_step_edit_context(studio.library_root, definition, row["step_id"])
    edited = propose_step_edit(studio.library_root, definition, row["step_id"],
        target_bbox=context["target_bbox"], anchor_bbox=context["anchor_bbox"], after_bbox=[31, 21, 14, 10])
    assert edited["definition"]["plan"]["steps"][0]["action"]["click_kind"] == "double"
    assert edited["preview"]["target_resolution"]["status"] == "matched"
    restored = FunctionStudio(studio.root, studio.data_root)
    assert restored.draft["steps"][0]["click_kind"] == "double"
    # Begin on the selected archived double step: the original mode is locked.
    begin(studio)
    assert fake.commands[-1][1]["request"]["click_kind"] == "double"
    action(studio, "pause_recording")
    count = len(fake.commands)
    with pytest.raises(ValueError, match="保留原步骤"):
        action(studio, "resume_recording", click_kind="single")
    assert len(fake.commands) == count
    action(studio, "resume_recording")
    assert fake.commands[-1][1]["request"]["click_kind"] == "double"
    fake.event("retaken-double")
    action(studio, "stop_recording")
    changed = choose(studio, "retaken-double")["draft"]
    assert changed["steps"][0]["step_id"] == row["step_id"]
    assert changed["steps"][0]["click_kind"] == "double"
    assert changed["steps"][0]["source"]["event_id"] == "retaken-double"
    assert changed["steps"][0]["boxes"] == {"target_bbox": None, "anchor_bbox": None, "after_bbox": None}


@pytest.mark.parametrize("change", ["unknown", "missing_pair", "partial_dispatch", "unsettled", "gaps", "error", "missing_image"])
def test_bad_double_is_not_adopted_or_offered_for_retake(scene, change):
    from tests.test_function_studio_retake import begin
    studio, fake, _, _ = scene
    fake.template = double_receipt(fake.template)
    if change == "unknown": fake.template.update(action_executed=None, status="incomplete")
    elif change == "missing_pair": fake.template["physical_clicks"].pop()
    elif change == "partial_dispatch": fake.template["original_dispatch"]["click_count"] = 1
    elif change == "unsettled": fake.template["observation_settled"] = False
    elif change == "gaps": fake.template["gaps"] = ["paused"]
    elif change == "error": fake.template["error"] = {"message": "Original capture failed"}
    elif change == "missing_image": fake.template["after"] = {"status": "missing"}
    begin(studio)  # The original step is single; any double candidate mismatches it.
    fake.event("bad-double")
    stopped = action(studio, "stop_recording")
    assert stopped["draft"]["retake"]["candidates"] == []
    if change == "unknown":
        assert "cancel_retake" not in stopped["actions"]
        return  # Unknown input retains the original gate; never start over it.
    action(studio, "cancel_retake")
    before = len(studio.draft["steps"])
    action(studio, "start_recording", click_kind="double")
    fake.event("bad-import")
    action(studio, "stop_recording")
    # Original double evidence is re-read before importing a teachable step.
    assert len(studio.draft["steps"]) == before


@pytest.mark.parametrize("missing_metadata", [False, True])
def test_pinned_double_retake_keeps_mode_even_when_old_ui_metadata_is_missing(original, demonstration, tmp_path, missing_metadata):
    from app.core.json_snapshot import write_json_snapshot
    from app.function_memory.studio import FunctionStudio
    from tests.test_function_memory_image_editor import _save_original
    from tests.test_function_studio_retake import RetakeSession, begin
    session, _, path, response, _, _ = original
    response["command"]["request"]["click_kind"] = "double"
    response["result"]["response"]["data"]["result"]["click_result"] = double_receipt(demonstration[2])["original_dispatch"]
    write_json_snapshot(path, response)
    _, entry, _ = _save_original((session, tmp_path / "memory-library", *original[2:]))
    studio = FunctionStudio(tmp_path, tmp_path)
    studio.action({"action": "open_memory", "memory_id": entry["memory_id"], "revision_sha256": entry["revision_sha256"]})
    if missing_metadata:
        studio.draft["steps"][0].pop("click_kind")
    fake = RetakeSession(session, double_receipt(demonstration[2]))
    studio.session = fake
    begin(studio)
    assert fake.commands[-1][1]["request"]["click_kind"] == "double"
    assert studio.draft["retake"]["click_kind"] == "double"
    fake.event("wrong-single", action={"kind": "click", "click_kind": "single", "position": [20, 20]})
    stopped = action(studio, "stop_recording")
    assert stopped["draft"]["retake"]["candidates"] == []
    assert studio.draft["steps"][0]["step_id"] == entry["definition"]["plan"]["steps"][0]["step_id"]
