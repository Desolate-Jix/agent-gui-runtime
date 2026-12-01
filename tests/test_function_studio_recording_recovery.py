"""Recover shutdown-finalized original events without a desktop or new session."""
from copy import deepcopy
from pathlib import Path

import pytest

from app.core.json_snapshot import read_json_snapshot, write_json_snapshot
from app.function_memory.studio import FunctionStudio
from tests.test_function_memory_authoring import original
from tests.test_function_memory_demonstration import demonstration
from tests.test_function_memory_observed_teaching import observation
from tests.test_function_studio_persistence import binding, edit_request, new_studio, RecordingSession, start_recording
from tests.test_function_studio_retake import RetakeSession, scene, begin


class ShutdownSession(RetakeSession):
    def close(self):
        # The host finishes the pending event while the UI is already closing.
        # This writes original evidence, but sends no result to the controller.
        tail = self.recording["events"][-1]
        if tail.get("source") == "observed_input":
            tail["finalized"] = True
        else:
            tail.update(status="recorded", action_executed=True)
        write_json_snapshot(self.session / "function-recordings" / self.recording["recording_id"]
                            / "events" / (tail["event_id"] + ".json"), tail)
        self.submit("host-shutdown", {"kind": "function_recording", "request": {"action": "stop"}})
        self.alive = False


def shift_observation(row, offset):
    for key in ("occurred_at", "finished_at", "physical_down_at", "physical_up_at", "intent_ready_at"):
        if key in row:
            row[key] += offset
    for key in ("before", "after", "stability_witness"):
        if key in row:
            for stamp in ("capture_started_at", "capture_finished_at"):
                if stamp in row[key]:
                    row[key][stamp] += offset
    for pair in row.get("physical_clicks", []):
        pair["down_at"] += offset
        pair["up_at"] += offset
        pair["native_down_time_ms"] += int(offset * 1000)
        pair["native_up_time_ms"] += int(offset * 1000)
    return row


def shutting_down(tmp_path, source, mode):
    session, _, receipt, _ = source
    studio = FunctionStudio(tmp_path, tmp_path)
    host = studio.session = ShutdownSession(session, receipt)
    studio.action({"action": "start_recording", "click_kind": mode})
    host.event("first", **({"observed_order": 1} if mode == "auto" else {}))
    shown = studio.state()
    assert [row["step_id"] for row in shown["draft"]["steps"]] == ["first"]
    host.template = shift_observation(deepcopy(receipt), 3)
    changes = {"observed_order": 2, "finalized": False} if mode == "auto" else {
        "status": "dispatching", "action_executed": None}
    host.event("last", **changes)
    assert [row["step_id"] for row in studio.state()["draft"]["steps"]] == ["first"]
    studio.close()
    pointer = studio.draft_root.parent / "current.json"
    assert [row["step_id"] for row in read_json_snapshot(pointer)["draft"]["steps"]] == ["first"]
    assert host.recording["state"] == "stopped"
    return studio, host, pointer


@pytest.mark.parametrize("mode", ["single", "auto"])
def test_reopen_adopts_shutdown_tail_before_releasing_claim_and_never_replays(
        tmp_path, request, mode):
    source = request.getfixturevalue("observation" if mode == "auto" else "demonstration")
    studio, host, pointer = shutting_down(tmp_path, source, mode)
    source_before = {str(path): path.read_bytes() for path in host.session.rglob("*") if path.is_file()}
    commands = deepcopy(host.commands)
    reopened = FunctionStudio(tmp_path, tmp_path,
        session_factory=lambda *a, **kw: pytest.fail("Offline recovery must not create a session"))
    recovered = reopened.state()
    assert [row["step_id"] for row in recovered["draft"]["steps"]] == ["first", "last"]
    assert recovered["recording"]["state"] == "stopped" and recovered["recording"]["event_count"] == 2
    assert "recording_session_dir" not in recovered["draft"] and "update_draft" in recovered["actions"]
    for row in recovered["draft"]["steps"]:
        assert row["source"]["session_dir"] == str(host.session.resolve())
        for role in ("before", "after"):
            assert reopened.image_bytes(row[role]["url"].rsplit("/", 1)[-1]).startswith(b"\x89PNG")
    assert [row["step_id"] for row in read_json_snapshot(pointer)["draft"]["steps"]] == ["first", "last"]
    assert "teaching_pending_recording" not in recovered["draft"]
    assert reopened.state()["draft"]["draft_edit_token"] == recovered["draft"]["draft_edit_token"]
    assert reopened.session is None and host.commands == commands
    assert all(Path(path).read_bytes() == raw for path, raw in source_before.items())

    # Multiple reads/controllers do not duplicate events, or restore a deleted row.
    again = FunctionStudio(tmp_path, tmp_path)
    baseline = again.state()["draft"]
    edited = again.action(edit_request(baseline, steps=[baseline["steps"][1]]))["draft"]
    assert [row["step_id"] for row in edited["steps"]] == ["last"]
    assert edited["adopted_recording_events"][host.recording["recording_id"]] == ["first", "last"]
    for editor in (reopened, again, FunctionStudio(tmp_path, tmp_path)):
        assert [row["step_id"] for row in editor.state()["draft"]["steps"]] == ["last"]
    assert host.commands == commands


@pytest.mark.parametrize("damage", ["active", "cleanup", "unknown_input", "missing_receipt",
    "receipt_mismatch", "malformed_state", "wrong_recording", "wrong_event", "outside_root"])
def test_unsettled_or_damaged_archive_retains_claim_and_never_imports_tail(
        tmp_path, demonstration, damage):
    studio, host, pointer = shutting_down(tmp_path, demonstration, "single")
    directory = host.session / "function-recordings" / host.recording["recording_id"]
    state = deepcopy(host.recording)
    receipt_path = directory / "events/last.json"
    if damage == "active":
        state.update(state="recording", owns_input=True, hook_cleanup_verified=False)
    elif damage == "cleanup":
        state["hook_cleanup_verified"] = False
    elif damage == "unknown_input":
        state["events"][-1]["action_executed"] = None
        write_json_snapshot(receipt_path, state["events"][-1])
    elif damage == "missing_receipt":
        receipt_path.unlink()
    elif damage == "receipt_mismatch":
        receipt = read_json_snapshot(receipt_path)
        receipt["action"]["position"] = [21, 20]
        write_json_snapshot(receipt_path, receipt)
    elif damage == "wrong_recording":
        state["recording_id"] = "another-recording"
    elif damage == "wrong_event":
        receipt = read_json_snapshot(receipt_path)
        receipt["event_id"] = "another-event"
        write_json_snapshot(receipt_path, receipt)
    elif damage == "outside_root":
        saved = read_json_snapshot(pointer)
        saved["draft"]["recording_session_dir"] = str(tmp_path.parent)
        write_json_snapshot(pointer, saved)
    write_json_snapshot(directory / "state.json", state)
    if damage == "malformed_state":
        (directory / "state.json").write_text("{broken", encoding="utf-8")
    before = pointer.read_bytes()
    reopened = FunctionStudio(tmp_path, tmp_path)
    for _ in range(2):
        recovered = reopened.state()
        assert [row["step_id"] for row in recovered["draft"]["steps"]] == ["first"]
        assert "recording_session_dir" in recovered["draft"]
        assert {"new_draft", "open_memory", "update_draft", "save_draft"}.isdisjoint(recovered["actions"])
        assert recovered["error"] and pointer.read_bytes() == before
    assert len(host.commands) == 2


@pytest.mark.parametrize("damage", ["unfinished", "out_of_order"])
def test_observed_archive_requires_finalized_original_event_boundaries(tmp_path, observation, damage):
    _, host, pointer = shutting_down(tmp_path, observation, "auto")
    if damage == "unfinished":
        host.recording["events"][-1]["finalized"] = False
    else:
        shift_observation(host.recording["events"][-1], -3)
    tail = host.recording["events"][-1]
    write_json_snapshot(host.session / "function-recordings" / host.recording["recording_id"]
                        / "events/last.json", tail)
    host.persist()
    before = pointer.read_bytes()
    state = FunctionStudio(tmp_path, tmp_path).state()
    assert "new_draft" not in state["actions"] and "recording_session_dir" in state["draft"]
    assert [row["step_id"] for row in state["draft"]["steps"]] == ["first"]
    assert pointer.read_bytes() == before


def test_archive_recovery_uses_saved_source_even_when_another_session_is_attached(tmp_path, observation):
    _, host, _ = shutting_down(tmp_path, observation, "auto")
    other_path = tmp_path / "session-unrelated"
    other_path.mkdir()
    other = RetakeSession(other_path, {})
    other.recording.update(recording_id=host.recording["recording_id"])
    reopened = FunctionStudio(tmp_path, tmp_path)
    reopened.session = other
    state = reopened.state()
    assert [row["step_id"] for row in state["draft"]["steps"]] == ["first", "last"]
    assert all(row["source"]["session_dir"] == str(host.session.resolve()) for row in state["draft"]["steps"])
    assert state["recording"]["state"] == "idle" and not other.commands
    assert len(host.commands) == 2


def test_legacy_relative_images_resolve_against_original_archive_not_current_session(tmp_path, demonstration):
    _, host, _ = shutting_down(tmp_path, demonstration, "single")
    tail = host.recording["events"][-1]
    for role in ("before", "after"):
        tail[role]["image_path"] = Path(tail[role]["image_path"]).relative_to(host.session).as_posix()
    write_json_snapshot(host.session / "function-recordings" / host.recording["recording_id"]
                        / "events/last.json", tail)
    host.persist()
    other_path = tmp_path / "session-unrelated"
    other_path.mkdir()
    reopened = FunctionStudio(tmp_path, tmp_path)
    reopened.session = RetakeSession(other_path, {})
    row = reopened.state()["draft"]["steps"][-1]
    assert row["step_id"] == "last" and row["source"]["session_dir"] == str(host.session.resolve())
    for role in ("before", "after"):
        assert reopened.image_bytes(row[role]["url"].rsplit("/", 1)[-1]).startswith(b"\x89PNG")
    assert not reopened.session.commands


def test_failed_recovery_save_retains_original_claim_for_idempotent_retry(tmp_path, observation, monkeypatch):
    _, host, pointer = shutting_down(tmp_path, observation, "auto")
    reopened = FunctionStudio(tmp_path, tmp_path)
    before = pointer.read_bytes()
    import app.function_memory.studio as module
    write = module.write_json_snapshot

    def fail_publication(path, value):
        if path == pointer:
            raise OSError("recovery write failed")
        return write(path, value)

    with monkeypatch.context() as patch:
        patch.setattr(module, "write_json_snapshot", fail_publication)
        with pytest.raises(OSError, match="recovery write failed"):
            reopened.state()
    assert pointer.read_bytes() == before
    assert [row["step_id"] for row in reopened.draft["steps"]] == ["first"]
    assert "recording_session_dir" in reopened.draft
    recovered = reopened.state()
    assert [row["step_id"] for row in recovered["draft"]["steps"]] == ["first", "last"]
    assert len(host.commands) == 2


def test_retake_restart_keeps_original_step_and_recovers_only_candidates(scene):
    studio, host, _, _ = scene
    original_rows = deepcopy(studio.draft["steps"])
    begin(studio)
    host.event("retake-final")
    host.submit("host-shutdown", {"kind": "function_recording", "request": {"action": "stop"}})
    reopened = FunctionStudio(studio.root, studio.data_root)
    state = reopened.state()
    assert state["draft"]["steps"] == original_rows
    assert state["draft"]["retake"]["ready"] is True
    assert [row["event_id"] for row in state["draft"]["retake"]["candidates"]] == ["retake-final"]
    assert "confirm_retake" in state["actions"] and len(host.commands) == 2


@pytest.mark.parametrize("damage", ["missing_receipt", "receipt_mismatch", "unknown_input", "unsettled_state"])
def test_original_controller_cannot_switch_after_stop_without_complete_settlement(
        tmp_path, demonstration, damage):
    session, _, receipt, _ = demonstration

    class StopSession(RetakeSession):
        def submit(self, request_id, command):
            result = super().submit(request_id, command)
            if command["request"]["action"] == "stop":
                directory = self.session / "function-recordings" / self.recording["recording_id"]
                event_path = directory / "events/last.json"
                if damage == "missing_receipt":
                    event_path.unlink()
                elif damage == "receipt_mismatch":
                    changed = read_json_snapshot(event_path)
                    changed["action"]["position"] = [21, 20]
                    write_json_snapshot(event_path, changed)
                elif damage == "unsettled_state":
                    write_json_snapshot(directory / "state.json", {**self.recording, "settlement_pending": True})
            return result

    studio = FunctionStudio(tmp_path, tmp_path)
    host = studio.session = StopSession(session, receipt)
    studio.action({"action": "start_recording", "click_kind": "single"})
    host.event("last", **({"status": "incomplete", "action_executed": None} if damage == "unknown_input" else {}))
    active = studio.state()
    assert "stop_recording" in active["actions"]
    assert studio.draft["recording_editor_id"] == studio._editor_id
    stopped = studio.action({"action": "stop_recording", **binding(active["draft"])})
    assert stopped["recording"]["state"] == "stopped"
    assert stopped["draft"]["recording_session_dir"] == str(session.resolve())
    assert {"new_draft", "open_memory", "update_draft", "save_draft"}.isdisjoint(stopped["actions"])
    assert stopped["error"]
    with pytest.raises(ValueError, match="当前状态"):
        studio.action({"action": "new_draft", "title": "Would lose original claim", "goal": "No"})
    assert len(host.commands) == 2

    # Once the original evidence is settled/repaired, the same owner unlocks
    # from those files without creating another input request.
    host.recording["events"][-1].update(status="recorded", action_executed=True)
    write_json_snapshot(session / "function-recordings" / host.recording["recording_id"]
                        / "events/last.json", host.recording["events"][-1])
    host.persist()
    ready = studio.state()
    assert "new_draft" in ready["actions"] and "recording_session_dir" not in ready["draft"]
    assert len(host.commands) == 2


@pytest.mark.parametrize("failure", ["failed", "admission"])
def test_original_owner_unlocks_only_when_start_is_explicitly_rejected(tmp_path, failure):
    studio = new_studio(tmp_path)
    host = RecordingSession(tmp_path / "session-rejected", failure=failure)
    if failure == "admission":
        with pytest.raises(ValueError, match="rejected before enqueue"):
            start_recording(studio, host)
    else:
        start_recording(studio, host)
    state = studio.state()
    assert "new_draft" in state["actions"] and "recording_session_dir" not in state["draft"]
    studio.action({"action": "new_draft", "title": "Safe new draft", "goal": "New goal"})
    assert studio.draft["title"] == "Safe new draft" and len(host.commands) == 1
