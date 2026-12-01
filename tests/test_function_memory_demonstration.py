from copy import deepcopy

import pytest

from app.core.json_snapshot import write_json_snapshot
from app.function_memory.demonstration import propose_demonstration_step
from app.function_memory.studio import FunctionStudio
from app.function_memory.image_editor import read_step_edit_context, propose_step_edit
from test_function_memory_authoring import original


@pytest.fixture
def demonstration(original):
    session, _, _, _, frames, boxes = original
    for frame in frames.values():
        frame.update(status="referenced", image_size=frame["window_size"], application={"executable_name": "records.exe"})
    receipt = {"contract_version": "function_memory_demonstration_receipt.v1", "recording_id": "teaching-one",
        "event_id": "click-one", "source": "manual_click", "status": "recorded", "gaps": [], "error": None,
        "action_executed": True, "dispatch_attempted": True, "observation_settled": True,
        "window_identity": frames["before"]["window_identity"], "window_rect": [0, 0, 80, 60],
        "native_identity": {"contract_version": "windows_native_identity_observation_v1",
            "provider": "windows_native_identity", "status": "observed", "target_window_handle": 11,
            "process_id": 22, "process_create_time": 33.0, "executable_path": r"C:\Apps\Records.exe"},
        "action": {"kind": "click", "click_kind": "single", "position": [20, 20]}, **frames}
    path = session / "function-recordings" / "teaching-one" / "events" / "click-one.json"
    path.parent.mkdir(parents=True)
    write_json_snapshot(path, receipt)
    request = {"recording_id": "teaching-one", "event_id": "click-one", "goal": "打开记录",
               **{key: value for key, value in boxes.items() if key.endswith("bbox")}}
    return session, path, receipt, request


def test_manual_source_roundtrips_user_review_and_image_editor_without_recognition_receipt(demonstration, tmp_path):
    session, path, receipt, request = demonstration
    studio = FunctionStudio(tmp_path, tmp_path)
    result = studio.action({"action": "new_draft", "title": "打开记录", "goal": "记录详情可见"})
    studio.draft["steps"] = [{"step_id": "click-one", "kind": "click", "label": "打开记录",
        "source": {"session_dir": str(session), "recording_id": "teaching-one", "event_id": "click-one"},
        "before": studio._image(receipt["before"]), "after": studio._image(receipt["after"]),
        "boxes": {key: request[key] for key in ("target_bbox", "anchor_bbox", "after_bbox")}}]
    draft_id = studio.draft["draft_id"]
    preview = studio.action({"action": "preview_step", "draft_id": draft_id, "step_id": "click-one",
                             "draft_edit_token": studio.state()["draft"]["draft_edit_token"]})
    assert preview["draft"]["steps"][0]["preview"]["target_resolution"]["status"] == "matched"
    saved = studio.action({"action": "save_draft", "draft_id": draft_id,
                           "draft_edit_token": preview["draft"]["draft_edit_token"]})
    assert not saved["draft"]["dirty"]
    reviewed = studio.action({"action": "review_draft", "draft_id": draft_id,
                             "draft_edit_token": saved["draft"]["draft_edit_token"],
                             "revision_sha256": saved["draft"]["revision_sha256"]})
    assert studio.entry["review"]["reviewer_kind"] == "user"
    assert "trial" not in reviewed["actions"]  # no live connection
    definition = studio.entry["definition"]
    context = read_step_edit_context(studio.library_root, definition, "click-one")
    edit = propose_step_edit(studio.library_root, definition, "click-one",
        target_bbox=context["target_bbox"], anchor_bbox=context["anchor_bbox"], after_bbox=[31, 21, 14, 10])
    assert edit["assets_persisted"] is False
    assert edit["preview"]["target_resolution"]["archived_context_verified"] is True
    from app.learning_memory.workspace import MemoryWorkspace
    from app.learning_memory.content_source import descriptor_path
    from app.core.json_snapshot import read_json_snapshot
    with MemoryWorkspace(studio.library_root) as library:
        desc = read_json_snapshot(library._artifact_file(descriptor_path(context["source_refs"]["source"]), "source"))
    assert desc["event"]["kind"] == "manual_demonstration"
    assert desc["event"]["original_demonstration"] == receipt
    assert path.read_bytes() and not (session / "commands").exists()


@pytest.mark.parametrize("change", ["pending", "unknown", "not_executed", "unsettled", "gaps", "identity", "changed_image", "outside", "native", "size"])
def test_manual_incomplete_or_changed_sources_do_not_create_candidates(demonstration, tmp_path, change):
    session, path, receipt, request = demonstration
    if change == "pending": receipt["status"] = "dispatching"
    elif change == "unknown": receipt["action_executed"] = None
    elif change == "not_executed": receipt["action_executed"] = False
    elif change == "unsettled": receipt["observation_settled"] = False
    elif change == "gaps": receipt["gaps"] = ["cancelled"]
    elif change == "identity": receipt["after"]["window_identity"] = {"handle": 15}
    elif change == "native": receipt["native_identity"]["process_create_time"] = 44.0
    elif change == "changed_image": receipt["before"]["sha256"] = "0" * 64
    elif change == "outside": receipt["before"]["image_path"] = str(tmp_path / "elsewhere.png")
    elif change == "size": receipt["before"]["image_size"] = {"width": 99, "height": 60}
    write_json_snapshot(path, receipt)
    library = tmp_path / "manual-library"
    with pytest.raises((ValueError, OSError)):
        propose_demonstration_step(session, library, request)
    assert not library.exists()


def test_authoring_goal_is_annotation_and_changes_recipe_without_overwriting_receipt(demonstration, tmp_path):
    session, path, _, request = demonstration
    before = path.read_bytes()
    first = propose_demonstration_step(session, tmp_path / "manual-library", request)
    second = propose_demonstration_step(session, tmp_path / "manual-library", {**request, "goal": "打开本次选择"})
    assert first["step"]["action"]["target_memory"] != second["step"]["action"]["target_memory"]
    assert first["source"]["receipt_sha256"] == second["source"]["receipt_sha256"]
    assert path.read_bytes() == before


def as_double(receipt):
    from tests.test_recorded_click import double_intent, double_dispatch, Clock
    event = double_intent(Clock())
    receipt.update({key: deepcopy(event[key]) for key in
        ("occurred_at", "physical_down_at", "physical_up_at", "intent_ready_at", "physical_clicks", "double_click_settings")})
    receipt["action"]["click_kind"] = "double"
    for pair in receipt["physical_clicks"]:
        pair["down_position"] = pair["up_position"] = list(receipt["action"]["position"])
    receipt["original_dispatch"] = double_dispatch()
    receipt["click_semantics_preserved"] = True
    return receipt


def test_manual_double_candidate_preserves_original_kind_and_does_not_dispatch(demonstration, tmp_path):
    session, path, receipt, request = demonstration
    as_double(receipt)
    write_json_snapshot(path, receipt)
    before = path.read_bytes()
    candidate = propose_demonstration_step(session, tmp_path / "double-library", request)
    assert candidate["step"]["action"]["click_kind"] == "double"
    assert candidate["source"]["source"] == "manual_click"
    assert path.read_bytes() == before and not (session / "commands").exists()


@pytest.mark.parametrize("change", ["late_dispatch", "missing_native", "up_after_second_down", "full_width_radius",
    "missing_samples", "missing_down_stamp", "contradictory_interval", "partial", "downgraded"])
def test_manual_double_requires_both_physical_pairs_and_original_dispatch_proof(demonstration, tmp_path, change):
    session, path, receipt, request = demonstration
    as_double(receipt)
    if change == "late_dispatch":
        from tests.test_recorded_click import double_dispatch
        receipt["original_dispatch"] = double_dispatch(650)
    elif change == "missing_native": receipt["physical_clicks"][0].pop("native_down_time_ms")
    elif change == "up_after_second_down": receipt["physical_clicks"][0]["native_up_time_ms"] = 1090
    elif change == "full_width_radius": receipt["physical_clicks"][1]["down_position"][0] += 2
    elif change == "missing_samples": receipt["physical_clicks"] = receipt["physical_clicks"][:1]
    elif change == "missing_down_stamp": receipt["original_dispatch"]["click_events"][1]["down"].pop("dispatched_monotonic_ns")
    elif change == "contradictory_interval": receipt["original_dispatch"]["double_click_dispatch_interval_ms"] = 650
    elif change == "downgraded": receipt["action"]["click_kind"] = "single"
    else: receipt["action_executed"] = None
    write_json_snapshot(path, receipt)
    library = tmp_path / "rejected-double"
    with pytest.raises(ValueError):
        propose_demonstration_step(session, library, request)
    assert not library.exists()
