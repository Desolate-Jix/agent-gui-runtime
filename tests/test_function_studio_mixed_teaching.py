"""Mixed recording teaching uses original offline PNGs and no desktop input."""
from copy import deepcopy

import pytest

from app.core.json_snapshot import write_json_snapshot
from app.function_memory.studio import FunctionStudio
from app.function_memory.teaching_proposal import propose_recorded_click
from tests.test_function_memory_teaching_proposal import recorded
from tests.test_function_studio_retake import RetakeSession, action


@pytest.fixture
def mixed_teaching_scene(recorded, tmp_path, monkeypatch):
    session, _, receipt, _, _, _ = recorded
    (session / "responses").mkdir()
    receipt.update(contract_version="function_memory_observed_input.v1", source="observed_input",
        status="observed", finalized=True, observed_order=1, action_executed=None, original_dispatch=None,
        task_effect_verified=None, replay_status="requires_review", dispatch_attempted=False,
        occurred_at=2, finished_at=2.1, physical_down_at=2, physical_up_at=2.1, intent_ready_at=2.1,
        physical_clicks=[{"down_at": 2, "up_at": 2.1, "down_position": [160, 70], "up_position": [160, 70],
                          "native_down_time_ms": 500, "native_up_time_ms": 600}])
    receipt["before"].update(capture_started_at=1.1, capture_finished_at=1.2)
    receipt["after"].update(capture_started_at=2.2, capture_finished_at=2.3)
    receipt["stability_witness"] = {**receipt["after"], "capture_id": "settled-first",
                                    "capture_started_at": 2.11, "capture_finished_at": 2.19}
    studio = FunctionStudio(tmp_path, tmp_path)
    host = studio.session = RetakeSession(session, receipt)
    calls = []

    def proposal(*arguments, **options):
        calls.append((arguments, options))
        return propose_recorded_click(*arguments, **options)

    monkeypatch.setattr("app.function_memory.teaching_proposal.propose_recorded_click", proposal)
    return studio, host, calls


def record_mixed(scene, *events, poll=True):
    studio, host, _ = scene
    studio.action({"action": "start_recording", "click_kind": "auto"})
    original = deepcopy(host.template)
    for index, (event_id, changes) in enumerate(events):
        row = deepcopy(original)
        delta = index * 2
        for key in ("occurred_at", "finished_at", "physical_down_at", "physical_up_at", "intent_ready_at"):
            row[key] += delta
        for frame in (row["before"], row["after"], row["stability_witness"]):
            frame["capture_id"] += "-" + str(index)
            frame["capture_started_at"] += delta
            frame["capture_finished_at"] += delta
        for pair in row["physical_clicks"]:
            for key in ("down_at", "up_at"):
                pair[key] += delta
            for key in ("native_down_time_ms", "native_up_time_ms"):
                pair[key] += delta * 1000
        row.update(observed_order=index + 1, **changes)
        host.template = row
        host.event(event_id)
    return studio.state() if poll else None


def settle_old_mixed(scene):
    studio, host, _ = scene
    host.recording.update(state="stopped", owns_input=False, hook_cleanup_verified=True)
    host.recording["hook"].update(state="stopped", cleanup_verified=True, native_thread_alive=False)
    host.persist()
    # This represents an old stopped timeline without an automatic-teaching marker.
    studio.recording = {"state": "idle", "events": []}
    return studio.state()


@pytest.mark.parametrize("entry", ["stop", "prepare", "restore"])
def test_mixed_candidate_gets_real_suggestion_while_agent_and_rebound_rows_stay_unboxed(mixed_teaching_scene, entry):
    studio, host, calls = mixed_teaching_scene
    record_mixed(mixed_teaching_scene, ("button", {}),
        ("selection", {"action": {"kind": "drag", "from": [10, 20], "to": [50, 70]}}), ("rebound", {}))
    studio.draft["steps"][0].update(label="用户按钮名称", note={"keep": True})
    studio.draft["steps"][2]["receipt_sha256"] = "0" * 64
    studio._persist()
    original_events = {path.name: path.read_bytes() for path in
        (host.session / "function-recordings" / host.recording["recording_id"] / "events").glob("*.json")}
    if entry == "stop":
        state = action(studio, "stop_recording")
    else:
        state = settle_old_mixed(mixed_teaching_scene)
        if entry == "restore":
            studio = FunctionStudio(studio.root, studio.data_root)
            state = studio.state()
            assert studio.session is None
        assert "prepare_recording" in state["actions"] and calls == []
        state = action(studio, "prepare_recording")
    button, selection, rebound = state["draft"]["steps"]
    assert button["teaching"]["status"] == "suggested"
    assert button["boxes"]["target_bbox"] == [144, 58, 32, 24]
    assert all(button["boxes"][key] is not None for key in ("anchor_bbox", "after_bbox"))
    assert button["label"] == "用户按钮名称" and button["note"] == {"keep": True}
    assert selection["replay_status"] == "needs_agent" and "teaching" not in selection
    assert rebound["teaching"]["status"] == "needs_review"
    assert all(value is None for row in (selection, rebound) for value in row["boxes"].values())
    assert len(calls) == 1 and calls[0][1] == {"observed": True}
    assert "prepare_recording" not in state["actions"]
    assert {path.name: path.read_bytes() for path in
        (host.session / "function-recordings" / host.recording["recording_id"] / "events").glob("*.json")} == original_events
    before = deepcopy(state["draft"])
    for _ in range(2):
        assert studio.state()["draft"] == before
    with pytest.raises(ValueError):
        action(studio, "prepare_recording")
    assert FunctionStudio(studio.root, studio.data_root).state()["draft"] == before
    assert len(calls) == 1 and len(host.commands) == (2 if entry == "stop" else 1)


def test_mixed_automatic_suggestion_uses_extracted_context_and_preserves_manual_boxes(mixed_teaching_scene, monkeypatch):
    studio, _, proposals = mixed_teaching_scene
    extracted = []

    def extract(before_png, after_png, **options):
        extracted.append((before_png, after_png, options))
        return {"status": "ready", "candidates": [{"bbox": {"x": 78, "y": 60, "w": 36, "h": 20}}]}

    monkeypatch.setattr("app.function_memory.teaching_proposal.extract_button_contexts", extract)
    record_mixed(mixed_teaching_scene, ("automatic", {}), ("manually-edited", {}))
    edited = studio.draft["steps"][1]
    edited["boxes"]["target_bbox"] = [145, 59, 30, 22]
    edited["teaching_note"] = "用户已校正目标，参照仍待人工补齐"
    preserved = deepcopy(edited)
    studio._persist()
    automatic, edited = action(studio, "stop_recording")["draft"]["steps"]
    assert automatic["teaching"]["status"] == "suggested"
    assert automatic["boxes"]["anchor_bbox"] == [78, 60, 36, 20]
    assert edited == preserved
    assert len(proposals) == len(extracted) == 1
    assert extracted[0][2] == {"target_bbox": [144, 58, 32, 24], "limit": 3}


@pytest.mark.parametrize("damage", ["modified_click", "missing_frame", "unsettled"])
def test_mixed_non_replayable_observations_never_receive_automatic_boxes(mixed_teaching_scene, damage):
    studio, _, calls = mixed_teaching_scene
    changes = ({"action": {"kind": "click", "click_kind": "single", "position": [160, 70], "modifiers": ["Ctrl"]}}
        if damage == "modified_click" else {"before": {"status": "missing", "reason": "not_captured"}}
        if damage == "missing_frame" else {"observation_settled": False})
    record_mixed(mixed_teaching_scene, ("good", {}), ("unsafe", changes))
    settle_old_mixed(mixed_teaching_scene)
    state = action(studio, "prepare_recording")
    row = state["draft"]["steps"][1]
    assert row["replay_status"] == "needs_agent" and "teaching" not in row
    assert all(value is None for value in row["boxes"].values())
    assert len(calls) == 1


def test_mixed_batch_cache_rechecks_selected_event_if_proposal_changes_its_source(mixed_teaching_scene, monkeypatch):
    studio, host, _ = mixed_teaching_scene
    record_mixed(mixed_teaching_scene, ("button", {}))
    settle_old_mixed(mixed_teaching_scene)

    def changed_proposal(*arguments, **options):
        proposal = propose_recorded_click(*arguments, **options)
        event = host.recording["events"][0]
        event["action"]["position"][0] += 1
        write_json_snapshot(host.session / "function-recordings" / event["recording_id"] / "events" / "button.json", event)
        return proposal

    monkeypatch.setattr("app.function_memory.teaching_proposal.propose_recorded_click", changed_proposal)
    row = action(studio, "prepare_recording")["draft"]["steps"][0]
    assert row["teaching"]["status"] == "needs_review" and all(value is None for value in row["boxes"].values())


def test_mixed_batch_cache_does_not_survive_the_next_prepare_request(mixed_teaching_scene):
    studio, host, calls = mixed_teaching_scene
    record_mixed(mixed_teaching_scene, ("button", {}))
    settle_old_mixed(mixed_teaching_scene)
    action(studio, "prepare_recording")
    row = studio.draft["steps"][0]
    row.pop("teaching")
    row["boxes"] = {key: None for key in row["boxes"]}
    studio._persist()
    before = deepcopy(studio.draft)
    event = host.recording["events"][0]
    event["action"]["position"][0] += 1
    write_json_snapshot(host.session / "function-recordings" / event["recording_id"] / "events" / "button.json", event)
    with pytest.raises(ValueError, match="时间线不一致"):
        action(studio, "prepare_recording")
    assert studio.draft == before and len(calls) == 1


@pytest.mark.parametrize("change", ["event_order", "cleanup_state"])
def test_mixed_batch_changes_to_recording_state_abort_before_any_suggestion_is_applied(mixed_teaching_scene, monkeypatch, change):
    studio, host, _ = mixed_teaching_scene
    record_mixed(mixed_teaching_scene, ("first", {}), ("second", {}))
    settle_old_mixed(mixed_teaching_scene)
    before = deepcopy(studio.draft)
    original_recording = deepcopy(host.recording)
    changed = False

    def mutate_state(*arguments, **options):
        nonlocal changed
        proposal = propose_recorded_click(*arguments, **options)
        if not changed:
            changed = True
            if change == "event_order":
                host.recording["events"].reverse()
            else:
                host.recording["hook_cleanup_verified"] = False
            host.persist()
        return proposal

    monkeypatch.setattr("app.function_memory.teaching_proposal.propose_recorded_click", mutate_state)
    with pytest.raises(ValueError, match="核对期间原示范证据已改变"):
        action(studio, "prepare_recording")
    assert changed and studio.draft == before
    restored = FunctionStudio(studio.root, studio.data_root)
    assert restored.draft == before
    host.recording = original_recording
    host.persist()
    monkeypatch.setattr("app.function_memory.teaching_proposal.propose_recorded_click", propose_recorded_click)
    retried = action(restored, "prepare_recording")
    assert [row["step_id"] for row in retried["draft"]["steps"]] == ["first", "second"]
    assert all(row["teaching"]["status"] == "suggested" for row in retried["draft"]["steps"])
    assert restored.state()["draft"] == retried["draft"]


def test_forty_mixed_candidates_validate_the_batch_once_and_each_selected_receipt_once(mixed_teaching_scene, monkeypatch):
    import app.function_memory.demonstration as demonstration

    studio, _, _ = mixed_teaching_scene
    count = 40
    record_mixed(mixed_teaching_scene, *(("button-" + str(index), {}) for index in range(count)))
    settle_old_mixed(mixed_teaching_scene)
    reads, proposals = [], []
    original_read = demonstration.read_demonstration

    def read(*arguments, **options):
        reads.append(arguments)
        return original_read(*arguments, **options)

    def review(*arguments, **options):
        proposals.append(options)
        return {"status": "needs_review", "reason": "请由 Agent 核对按钮语义。"}

    monkeypatch.setattr(demonstration, "read_demonstration", read)
    monkeypatch.setattr("app.function_memory.teaching_proposal.propose_recorded_click", review)
    state = action(studio, "prepare_recording")
    assert len(reads) == count * 2 and proposals == [{"observed": True}] * count
    assert all(row["teaching"]["status"] == "needs_review" for row in state["draft"]["steps"])


@pytest.mark.parametrize("entry", ["stop", "restore"])
@pytest.mark.parametrize("change", ["event_order", "cleanup_state", "missing_state"])
def test_automatic_teaching_stays_readable_and_retries_after_batch_evidence_recovers(mixed_teaching_scene, monkeypatch, entry, change):
    from fastapi.testclient import TestClient
    from app.function_memory.studio_http import create_studio_app

    studio, host, _ = mixed_teaching_scene
    record_mixed(mixed_teaching_scene, ("first", {}), ("second", {}), poll=entry == "stop")
    original_recording = None

    def mutate_state(*arguments, **options):
        nonlocal original_recording
        proposal = propose_recorded_click(*arguments, **options)
        if original_recording is None:
            original_recording = deepcopy(host.recording)
            if change == "missing_state":
                (host.session / "function-recordings" / host.recording["recording_id"] / "state.json").unlink()
            else:
                if change == "event_order":
                    host.recording["events"].reverse()
                else:
                    host.recording["hook_cleanup_verified"] = False
                host.persist()
        return proposal

    monkeypatch.setattr("app.function_memory.teaching_proposal.propose_recorded_click", mutate_state)
    if entry == "stop":
        state = action(studio, "stop_recording")
    else:
        host.submit("external-stop", {"kind": "function_recording", "request": {"action": "stop"}})
        studio = FunctionStudio(studio.root, studio.data_root)
        state = studio.state()
        assert studio.session is None
    assert original_recording is not None
    assert "teaching_pending_recording" in state["draft"]
    assert all("teaching" not in row and all(value is None for value in row["boxes"].values())
        for row in state["draft"]["steps"])
    assert "教学建议尚未应用" in state["recording"]["message"]
    studio.error = "需要保留的其他错误"
    app = create_studio_app(studio, origin="http://127.0.0.1:8123", token="test")
    with TestClient(app, base_url="http://127.0.0.1:8123") as client:
        response = client.get("/api/state", headers={"X-Studio-Token": "test"})
    assert response.status_code == 200
    assert "teaching_pending_recording" in response.json()["draft"]
    assert response.json()["error"] == "需要保留的其他错误"
    host.recording = original_recording
    host.persist()
    monkeypatch.setattr("app.function_memory.teaching_proposal.propose_recorded_click", propose_recorded_click)
    recovered = studio.state()
    assert "teaching_pending_recording" not in recovered["draft"]
    assert "教学建议尚未应用" not in recovered["recording"]["message"]
    assert recovered["error"] == "需要保留的其他错误"
    assert [row["step_id"] for row in recovered["draft"]["steps"]] == ["first", "second"]
    assert all(row["teaching"]["status"] == "suggested" for row in recovered["draft"]["steps"])
    assert studio.state()["draft"] == recovered["draft"]


def test_automatic_teaching_does_not_apply_source_mismatch_annotations_before_batch_commit(mixed_teaching_scene, monkeypatch, tmp_path):
    studio, host, _ = mixed_teaching_scene
    record_mixed(mixed_teaching_scene, ("first", {}), ("different-source", {}))
    studio.draft["steps"][1]["source"]["session_dir"] = str(tmp_path / "other-session")
    studio._persist()
    before = deepcopy(studio.draft["steps"])

    def mutate_state(*arguments, **options):
        proposal = propose_recorded_click(*arguments, **options)
        host.recording["hook_cleanup_verified"] = False
        host.persist()
        return proposal

    monkeypatch.setattr("app.function_memory.teaching_proposal.propose_recorded_click", mutate_state)
    state = action(studio, "stop_recording")
    assert state["draft"]["steps"] == before and "teaching_pending_recording" in state["draft"]
    host.recording["hook_cleanup_verified"] = True
    host.persist()
    monkeypatch.setattr("app.function_memory.teaching_proposal.propose_recorded_click", propose_recorded_click)
    recovered = studio.state()
    first, different = recovered["draft"]["steps"]
    assert first["teaching"]["status"] == "suggested"
    assert different["teaching"]["status"] == "needs_review" and "来源" in different["teaching"]["reason"]
    assert all(value is None for value in different["boxes"].values())


def test_automatic_teaching_save_failure_keeps_original_rows_and_pending_marker(mixed_teaching_scene, monkeypatch):
    import app.function_memory.studio as module

    studio, _, _ = mixed_teaching_scene
    record_mixed(mixed_teaching_scene, ("button", {}))
    before = deepcopy(studio.draft["steps"])
    original_write = module.write_json_snapshot

    def fail_teaching_save(path, value):
        draft = value.get("draft", {})
        if (path == studio.draft_root.parent / "current.json" and not draft.get("teaching_pending_recording")
                and any(row.get("teaching", {}).get("status") == "suggested" for row in draft.get("steps", []))):
            raise OSError("simulated teaching snapshot write failure")
        return original_write(path, value)

    monkeypatch.setattr(module, "write_json_snapshot", fail_teaching_save)
    state = action(studio, "stop_recording")
    assert state["draft"]["steps"] == before and "teaching_pending_recording" in state["draft"]
    assert studio.state()["draft"]["steps"] == before
    assert FunctionStudio(studio.root, studio.data_root).draft["steps"] == before
    monkeypatch.setattr(module, "write_json_snapshot", original_write)
    recovered = studio.state()
    assert "teaching_pending_recording" not in recovered["draft"]
    assert recovered["draft"]["steps"][0]["teaching"]["status"] == "suggested"
