from copy import deepcopy

from app.function_memory.studio import FunctionStudio


class RecordedSession:
    allow_local_input = True

    def __init__(self, path, events):
        self.session = path
        self.recording = {"state": "stopped", "recording_id": "recording-one", "events": events}

    def status(self):
        return {"phase": "ready", "host_alive": True, "function_recording": deepcopy(self.recording)}


def recorded_step(event_id, *, status="recorded"):
    return {"event_id": event_id, "status": status, "before": None, "after": None,
            "action": {"kind": "click", "click_kind": "single", "position": [1, 1]}}


def make_studio(tmp_path, events):
    data = tmp_path / "data"
    studio = FunctionStudio(tmp_path, data)
    studio.action({"action": "new_draft", "title": "卡片样式", "goal": "卡片已变蓝"})
    studio.draft["recording_id"] = "recording-one"
    session = RecordedSession(data / "session-test", events)
    studio.session = session
    return studio, session


def update(studio, rows):
    draft = studio.state()["draft"]
    return studio.action({"action": "update_draft", "draft_id": draft["draft_id"],
        "revision_sha256": draft.get("revision_sha256"), "draft_edit_token": draft["draft_edit_token"],
        "title": draft["title"], "goal": draft["goal"],
        "agent_prepares": draft["agent_prepares"], "business_checklist": draft["business_checklist"],
        "steps": rows})


def test_removed_recorded_step_stays_removed_during_poll_and_restore(tmp_path):
    studio, session = make_studio(tmp_path, [recorded_step("first"), recorded_step("second")])
    steps = studio.state()["draft"]["steps"]
    assert [s["step_id"] for s in steps] == ["first", "second"]
    changed = update(studio, [steps[1]])
    assert [s["step_id"] for s in changed["draft"]["steps"]] == ["second"]
    for _ in range(3):
        assert [s["step_id"] for s in studio.state()["draft"]["steps"]] == ["second"]
    restored = FunctionStudio(tmp_path, tmp_path / "data")
    assert restored.session is None
    restored.session = session  # Resume reading the original recording, never dispatch input.
    assert [s["step_id"] for s in restored.state()["draft"]["steps"]] == ["second"]


def test_newly_completed_event_is_added_once_without_restoring_deleted_events(tmp_path):
    studio, session = make_studio(tmp_path, [recorded_step("first"), recorded_step("later", status="incomplete")])
    assert len(studio.state()["draft"]["steps"]) == 1
    assert update(studio, [])["draft"]["steps"] == []
    session.recording["events"][1]["status"] = "recorded"
    for _ in range(3):
        rows = studio.state()["draft"]["steps"]
        assert [row["step_id"] for row in rows] == ["later"]


def test_order_and_labels_survive_repeated_original_recording_snapshots(tmp_path):
    studio, _ = make_studio(tmp_path, [recorded_step("first"), recorded_step("second")])
    rows = list(reversed(studio.state()["draft"]["steps"]))
    rows[0]["label"] = "先应用样式"
    update(studio, rows)
    for _ in range(3):
        actual = studio.state()["draft"]["steps"]
        assert [row["step_id"] for row in actual] == ["second", "first"]
        assert actual[0]["label"] == "先应用样式"
