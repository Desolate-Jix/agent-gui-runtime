from copy import deepcopy

from app.function_memory.studio import FunctionStudio
from tests.test_function_memory_authoring import original
from tests.test_function_studio_runtime_import import action, import_steps, scene, update


def test_runtime_history_import_generates_pinned_boxes_without_overwriting_prior_edits(scene, monkeypatch):
    studio, session, boxes = scene
    proposals = []

    def suggest(source_session, request_id, *, expected_source_fingerprint):
        proposals.append((source_session, request_id, expected_source_fingerprint))
        return {"status": "suggested", "boxes": {key: deepcopy(boxes[key])
            for key in ("target_bbox", "anchor_bbox", "after_bbox")}}

    monkeypatch.setattr("app.function_memory.automatic.suggest_runtime_click", suggest)
    first = import_steps(studio, session, "input-one")["draft"]["steps"][0]
    assert first["boxes"]["anchor_bbox"] == boxes["anchor_bbox"]
    assert proposals == [(session, "input-one", first["source"]["source_fingerprint"])]
    edited = deepcopy(studio.draft["steps"])
    edited[0]["label"] = "保留人工文字"
    edited[0]["boxes"]["target_bbox"] = [11, 12, 19, 15]
    update(studio, edited)
    preserved = deepcopy(studio.draft["steps"][0])
    imported = import_steps(studio, session, "double-one")["draft"]["steps"]
    assert imported[0] == preserved
    assert imported[1]["boxes"]["anchor_bbox"] == boxes["anchor_bbox"]
    assert [row[1] for row in proposals] == ["input-one", "double-one"]
    restored = FunctionStudio(studio.root, studio.data_root).state()["draft"]["steps"]
    assert restored == imported
    assert studio.session is None


def test_earlier_runtime_draft_can_prepare_once_and_preserves_partial_manual_regions(scene, monkeypatch):
    studio, session, boxes = scene
    monkeypatch.setattr("app.function_memory.automatic.suggest_runtime_click",
        lambda *_a, **_k: {"status": "needs_review", "reason": "Original evidence needs review"})
    import_steps(studio, session, "input-one", "double-one")
    for row in studio.draft["steps"]:
        row.pop("teaching")
    partial = studio.draft["steps"][1]
    partial["boxes"]["target_bbox"] = [10, 12, 20, 15]
    partial["teaching_note"] = "人工只改过目标"
    preserved = deepcopy(partial)
    studio._persist()
    calls = []

    def suggest(source_session, request_id, *, expected_source_fingerprint):
        calls.append((source_session, request_id, expected_source_fingerprint))
        return {"status": "suggested", "boxes": {key: deepcopy(boxes[key])
            for key in ("target_bbox", "anchor_bbox", "after_bbox")}}

    monkeypatch.setattr("app.function_memory.automatic.suggest_runtime_click", suggest)
    assert "prepare_recording" in studio.state()["actions"]
    prepared = action(studio, "prepare_recording")
    assert prepared["draft"]["steps"][1] == preserved
    first = prepared["draft"]["steps"][0]
    assert calls == [(session, first["source"]["execution_request_id"], first["source"]["source_fingerprint"])]
    assert first["boxes"]["anchor_bbox"] == boxes["anchor_bbox"]
    assert "prepare_recording" not in prepared["actions"]
    for _ in range(3):
        studio.state()
    assert len(calls) == 1
