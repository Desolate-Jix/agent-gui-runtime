"""Offline editor transactions, independent callers and restart recovery."""
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys
import time

from fastapi.testclient import TestClient
import pytest

from app.core.json_snapshot import read_json_snapshot, write_json_snapshot
from app.function_memory.studio import FunctionStudio
from app.function_memory.studio_http import create_studio_app
from tests.test_function_memory_authoring import original
from tests.test_function_memory_image_editor import _save_original


def binding(draft):
    return {key: (draft or {}).get(key) for key in ("draft_id", "revision_sha256", "draft_edit_token")}


def edit_request(draft, **changes):
    return {"action": "update_draft", **binding(draft), **{
        key: deepcopy(draft[key]) for key in ("title", "goal", "agent_prepares", "business_checklist", "steps")}, **changes}


def new_studio(tmp_path):
    studio = FunctionStudio(tmp_path, tmp_path)
    studio.action({"action": "new_draft", "title": "Original", "goal": "Original goal"})
    return studio


def test_independent_controllers_reject_stale_edit_then_offer_latest_baseline(tmp_path):
    first = new_studio(tmp_path)
    second = FunctionStudio(tmp_path, tmp_path)
    old = second.state()["draft"]
    latest = first.action(edit_request(first.state()["draft"], title="First editor"))["draft"]
    with pytest.raises(ValueError, match="studio_draft_edit_conflict"):
        second.action(edit_request(old, goal="Must not overwrite"))
    assert second.state()["draft"] == latest
    changed = second.action(edit_request(latest, goal="Second editor after reload"))["draft"]
    assert first.state()["draft"] == changed
    assert changed["title"] == "First editor"
    assert FunctionStudio(tmp_path, tmp_path).state()["draft"] == changed


def test_external_draft_refresh_preserves_local_session_pending_and_recording(tmp_path):
    first = new_studio(tmp_path)
    second = FunctionStudio(tmp_path, tmp_path)

    class Session:
        allow_local_input = True

        def result(self, request_id):
            assert request_id == "original-request"
            return {"status": "pending"}

        def status(self):
            return {"phase": "ready", "host_alive": True}

    session = second.session = Session()
    second.pending["original-request"] = "select"
    second.recording = {"state": "paused", "recording_id": "original-recording", "events": []}
    latest = first.action(edit_request(first.state()["draft"], title="External edit"))["draft"]
    assert second.state()["draft"] == latest
    assert second.session is session and second.pending == {"original-request": "select"}
    assert second.recording["recording_id"] == "original-recording" and second.recording["state"] == "paused"


def test_os_lock_serializes_simultaneous_process_edits_with_the_same_baseline(tmp_path):
    studio = new_studio(tmp_path)
    old = studio.state()["draft"]
    code = """
from pathlib import Path
import json, sys, time
from app.function_memory.studio import FunctionStudio
root, name, request = Path(sys.argv[1]), sys.argv[2], json.loads(sys.argv[3])
studio = FunctionStudio(root, root)
(root / (name + '.ready')).write_text('ready')
deadline = time.monotonic() + 10
while not (root / 'release').exists():
    if time.monotonic() > deadline: raise RuntimeError('barrier timeout')
    time.sleep(.01)
try:
    result = studio.action(request)
    print(json.dumps({'title': result['draft']['title']}))
except ValueError as error:
    print(json.dumps({'error': str(error)}))
"""
    processes = [subprocess.Popen([sys.executable, "-B", "-c", code, str(tmp_path), name,
        json.dumps(edit_request(old, title=name))], cwd=Path(__file__).resolve().parents[1],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8") for name in ("first", "second")]
    try:
        deadline = time.monotonic() + 10
        while not all((tmp_path / (name + ".ready")).exists() for name in ("first", "second")):
            assert time.monotonic() < deadline, "independent editors did not reach the barrier"
            time.sleep(.01)
        (tmp_path / "release").write_text("release")
        results = []
        for process in processes:
            output, error = process.communicate(timeout=10)
            assert process.returncode == 0, error
            results.append(json.loads(output))
        assert sum("title" in result for result in results) == 1
        assert [result["error"] for result in results if "error" in result] == ["studio_draft_edit_conflict"]
        winner = next(result["title"] for result in results if "title" in result)
        assert studio.state()["draft"]["title"] == winner
    finally:
        for process in processes:
            if process.poll() is None:
                process.kill()
                process.communicate()


def test_update_write_failure_keeps_memory_edit_token_disk_and_restart_in_agreement(tmp_path, monkeypatch):
    studio = new_studio(tmp_path)
    old = studio.state()["draft"]
    pointer = studio.draft_root.parent / "current.json"
    before = pointer.read_bytes()
    import app.function_memory.studio as module

    def reject(*args, **kwargs):
        raise OSError("simulated replacement failure")

    with monkeypatch.context() as patch:
        patch.setattr(module, "write_json_snapshot", reject)
        with pytest.raises(OSError, match="replacement"):
            studio.action(edit_request(old, title="Must remain local"))
    assert studio.state()["draft"] == old
    assert pointer.read_bytes() == before
    assert FunctionStudio(tmp_path, tmp_path).state()["draft"] == old
    assert studio.action(edit_request(old, title="Retry after storage recovers"))["draft"]["title"] == "Retry after storage recovers"


def test_transient_snapshot_read_error_never_becomes_an_empty_switch_baseline(tmp_path, monkeypatch):
    studio = new_studio(tmp_path)
    old = studio.state()["draft"]
    import app.function_memory.studio as module
    reader = module.read_json_snapshot

    def unavailable(path):
        if path == studio.draft_root.parent / "current.json":
            raise PermissionError("simulated read denial")
        return reader(path)

    with monkeypatch.context() as patch:
        patch.setattr(module, "read_json_snapshot", unavailable)
        with pytest.raises(PermissionError, match="read denial"):
            studio.state()
        with pytest.raises(PermissionError, match="read denial"):
            studio.action({"action": "new_draft", "title": "Wrong", "goal": "Goal", "previous_draft": binding(None)})
        assert studio.draft["draft_id"] == old["draft_id"]
    assert studio.state()["draft"] == old


def test_first_save_publish_failure_keeps_original_images_and_restart_draft(original, tmp_path, monkeypatch):
    session, _, _, _, _, boxes = original
    studio = new_studio(tmp_path)
    old = studio.state()["draft"]
    listing = studio.action({"action": "list_runtime_sources", **binding(old), "session_id": session.name})
    source = next(row for row in listing["runtime_import"]["sources"] if row["execution_request_id"] == "input-one")
    imported = studio.action({"action": "import_runtime_steps", **binding(old), "session_id": session.name,
        "sources": [{key: source[key] for key in ("execution_request_id", "source_fingerprint")} ]})["draft"]
    rows = deepcopy(imported["steps"])
    rows[0]["boxes"] = {key: boxes[key] for key in ("target_bbox", "anchor_bbox", "after_bbox")}
    old = studio.action(edit_request(imported, steps=rows))["draft"]
    pointer = studio.draft_root.parent / "current.json"
    before = pointer.read_bytes()
    import app.function_memory.studio as module

    with monkeypatch.context() as patch:
        patch.setattr(module, "write_json_snapshot", lambda *a, **kw: (_ for _ in ()).throw(OSError("publish failed")))
        with pytest.raises(OSError, match="publish"):
            studio.action({"action": "save_draft", **binding(old)})
    assert studio.catalog.get(old["memory_id"])["revision_sha256"]  # The catalog save already succeeded.
    assert studio.state()["draft"] == old and pointer.read_bytes() == before
    restored = FunctionStudio(tmp_path, tmp_path)
    assert restored.state()["draft"] == old
    for role in ("before", "after"):
        assert restored.image_bytes(old["steps"][0][role]["url"].rsplit("/", 1)[-1]).startswith(b"\x89PNG")
    saved = restored.action({"action": "save_draft", **binding(old)})["draft"]
    assert not saved["dirty"] and saved["revision_sha256"]
    final = FunctionStudio(tmp_path, tmp_path)
    assert final.state()["draft"] == saved
    for role in ("before", "after"):
        assert final.image_bytes(saved["steps"][0][role]["url"].rsplit("/", 1)[-1]).startswith(b"\x89PNG")


def test_legacy_split_draft_restores_and_migrates_without_growing_snapshot_files(tmp_path):
    studio = new_studio(tmp_path)
    pointer = studio.draft_root.parent / "current.json"
    saved = read_json_snapshot(pointer)
    legacy_draft = saved.pop("draft")
    studio.draft_root.mkdir(parents=True)
    legacy_path = studio.draft_root / (legacy_draft["draft_id"] + ".json")
    write_json_snapshot(legacy_path, legacy_draft)
    write_json_snapshot(pointer, saved)
    before = legacy_path.read_bytes()
    restored = FunctionStudio(tmp_path, tmp_path)
    assert restored.state()["draft"] == studio.state()["draft"]
    for index in range(4):
        restored.action(edit_request(restored.state()["draft"], title="Edit " + str(index)))
        restored.state()
    assert read_json_snapshot(pointer)["draft"]["title"] == "Edit 3"
    assert legacy_path.read_bytes() == before
    assert len(list(studio.draft_root.parent.rglob("*.json"))) == 2


@pytest.mark.parametrize("contents", ["{broken", "[]", '{"draft_id":"draft-' + "a" * 32 + '","draft":{}}'])
def test_corrupt_current_snapshot_still_allows_explicit_new_draft(tmp_path, contents):
    studio = new_studio(tmp_path)
    pointer = studio.draft_root.parent / "current.json"
    pointer.write_text(contents, encoding="utf-8")
    restored = FunctionStudio(tmp_path, tmp_path)
    for _ in range(2):
        state = restored.state()
        assert state["draft"] is None and "new_draft" in state["actions"] and state["error"]
        assert pointer.read_text(encoding="utf-8") == contents
    result = restored.action({"action": "new_draft", "title": "Recovered", "goal": "Goal",
        "previous_draft": binding(None)})
    assert result["draft"]["title"] == "Recovered"
    assert FunctionStudio(tmp_path, tmp_path).state()["draft"] == result["draft"]


@pytest.fixture
def saved_studio(original, tmp_path):
    source = (original[0], tmp_path / "memory-library", *original[2:])
    _, entry, _ = _save_original(source)
    studio = FunctionStudio(tmp_path, tmp_path)
    studio.action({"action": "open_memory", "memory_id": entry["memory_id"], "revision_sha256": entry["revision_sha256"]})
    return studio, entry


@pytest.mark.parametrize("field", ["title", "goal"])
def test_invalid_new_draft_preserves_selected_entry_and_allows_original_review(saved_studio, field):
    studio, entry = saved_studio
    old = studio.state()["draft"]
    pointer = (studio.draft_root.parent / "current.json").read_bytes()
    request = {"action": "new_draft", "title": "New function", "goal": "New goal", field: "  "}
    with pytest.raises(ValueError):
        studio.action(request)
    assert studio.state()["draft"] == old and studio.entry["memory_id"] == entry["memory_id"]
    assert (studio.draft_root.parent / "current.json").read_bytes() == pointer
    studio.action({"action": "review_draft", **binding(old)})
    assert studio.entry["review"] is not None


@pytest.mark.parametrize("action", ["new_draft", "open_memory"])
def test_http_switch_requires_the_confirmed_baseline_and_preserves_newer_edits(saved_studio, action):
    studio, entry = saved_studio
    old = studio.state()["draft"]
    latest = studio.action(edit_request(old, title="Another page already edited"))["draft"]
    request = {"action": action, **({"title": "New", "goal": "Goal"} if action == "new_draft" else {
        "memory_id": entry["memory_id"], "revision_sha256": entry["revision_sha256"]})}
    pointer = studio.draft_root.parent / "current.json"
    before = pointer.read_bytes()
    with TestClient(create_studio_app(studio, origin="http://127.0.0.1:8123", token="test"),
                    base_url="http://127.0.0.1:8123") as client:
        headers = {"X-Studio-Token": "test"}
        for previous in ("missing", None, {}, binding(None), binding(old)):
            value = dict(request)
            if previous != "missing":
                value["previous_draft"] = previous
            response = client.post("/api/actions", headers=headers, json=value)
            assert response.status_code == 409 and response.json()["detail"] == "studio_draft_edit_conflict"
            assert studio.state()["draft"] == latest and pointer.read_bytes() == before
        accepted = client.post("/api/actions", headers=headers, json={**request, "previous_draft": binding(latest)})
        assert accepted.status_code == 200, accepted.text
        assert accepted.json()["draft"]["title"] != latest["title"]


def test_http_initial_new_draft_requires_explicit_empty_baseline(tmp_path):
    studio = FunctionStudio(tmp_path, tmp_path)
    with TestClient(create_studio_app(studio, origin="http://127.0.0.1:8123", token="test"),
                    base_url="http://127.0.0.1:8123") as client:
        headers = {"X-Studio-Token": "test"}
        request = {"action": "new_draft", "title": "First", "goal": "Goal"}
        assert client.post("/api/actions", headers=headers, json=request).status_code == 409
        response = client.post("/api/actions", headers=headers, json={**request, "previous_draft": binding(None)})
        assert response.status_code == 200 and response.json()["draft"]["title"] == "First"


def recording_state(state, recording_id=None):
    return {"contract_version": "function_memory_recording_runtime.v1", "state": state,
        "recording_id": recording_id, "events": [], "owns_input": state not in {"idle", "stopped"},
        "processing": False, "settlement_pending": False, "queue_size": 0, "active_event_id": None,
        "hook_cleanup_verified": state in {"idle", "stopped"}, "hook_start_attempted": False, "hook": None}


class RecordingSession:
    allow_local_input = True

    def __init__(self, path, *, failure=None, asynchronous=False):
        self.session, self.failure, self.asynchronous = path, failure, asynchronous
        self.recording = recording_state("idle")
        self.commands, self.receipts = [], {}

    def status(self):
        return {"phase": "ready", "host_alive": True, "target": {"handle": 11, "process_id": 22},
            "function_recording": deepcopy(self.recording)}

    def submit(self, request_id, command):
        self.commands.append(deepcopy(command))
        if self.failure == "admission":
            from app.core.instant_attachment_transport import InstantAdmissionError
            raise InstantAdmissionError("busy", "rejected before enqueue", "instant_status")
        request = command["request"]
        if self.failure == "unknown":
            raise OSError("submission result unknown")
        if self.failure == "failed":
            response = {"status": "failed", "command": command, "error": "rejected before recorder start"}
            (self.session / "responses").mkdir(parents=True, exist_ok=True)
            write_json_snapshot(self.session / "responses" / (request_id + ".json"), response)
            write_json_snapshot(self.session / "report.json", {"function_recording": self.recording})
        else:
            if request["action"] == "start":
                self.recording = recording_state("recording", request["recording_id"])
            elif request["action"] == "stop":
                self.recording = recording_state("stopped", self.recording["recording_id"])
            directory = self.session / "function-recordings" / self.recording["recording_id"]
            directory.mkdir(parents=True, exist_ok=True)
            write_json_snapshot(directory / "state.json", self.recording)
            response = {"status": "returned", "command": command, "result": deepcopy(self.recording)}
        self.receipts[request_id] = response
        return {"status": "pending"} if self.asynchronous else response

    def result(self, request_id):
        return deepcopy(self.receipts[request_id])


def start_recording(studio, session):
    studio.session = session
    return studio.action({"action": "start_recording", **binding(studio.state()["draft"])})


def test_other_service_cannot_switch_active_recording_and_original_stop_unlocks_it(tmp_path):
    first = new_studio(tmp_path)
    session = RecordingSession(tmp_path / "session-original")
    start_recording(first, session)
    second = FunctionStudio(tmp_path, tmp_path)
    state = second.state()
    assert not {"new_draft", "open_memory", "update_draft", "save_draft", "start_recording"} & set(state["actions"])
    with pytest.raises(ValueError, match="当前状态"):
        second.action({"action": "new_draft", "title": "Wrong", "goal": "Goal"})
    assert "stop_recording" in first.state()["actions"]
    first.action({"action": "stop_recording", **binding(first.state()["draft"])})
    assert first.draft["recording_id"] and "recording_session_dir" not in first.draft
    (session.session / "function-recordings").rename(session.session / "moved-recordings")
    assert "new_draft" in second.state()["actions"]
    assert "new_draft" in FunctionStudio(tmp_path, tmp_path).state()["actions"]
    assert [row["request"]["action"] for row in session.commands] == ["start", "stop"]


def test_cold_editor_keeps_unknown_recording_blocked_but_existing_session_can_stop_it(tmp_path):
    first = new_studio(tmp_path)
    session = RecordingSession(tmp_path / "session-original")
    start_recording(first, session)
    cold = FunctionStudio(tmp_path, tmp_path)
    assert "new_draft" not in cold.state()["actions"]
    # Same path alone grants no editing authority, even with an idle-looking substitute.
    cold.session = RecordingSession(session.session)
    assert "new_draft" not in cold.state()["actions"]
    # A maintained attachment to the original recorder exposes its original stop.
    cold.session = session
    assert "stop_recording" in cold.state()["actions"]
    cold.action({"action": "stop_recording", **binding(cold.state()["draft"])})
    assert "new_draft" in cold.state()["actions"]
    assert [row["request"]["action"] for row in session.commands] == ["start", "stop"]


@pytest.mark.parametrize("asynchronous", [False, True])
def test_known_failed_start_without_recorder_directory_does_not_lock_other_editors(tmp_path, asynchronous):
    first = new_studio(tmp_path)
    session = RecordingSession(tmp_path / "session-original", failure="failed", asynchronous=asynchronous)
    start_recording(first, session)
    assert len(session.commands) == 1
    assert "new_draft" in FunctionStudio(tmp_path, tmp_path).state()["actions"]


def test_pre_enqueue_recording_rejection_releases_claim_but_unknown_submission_does_not(tmp_path):
    first = new_studio(tmp_path)
    with pytest.raises(ValueError, match="rejected before enqueue"):
        start_recording(first, RecordingSession(tmp_path / "session-rejected", failure="admission"))
    assert "new_draft" in FunctionStudio(tmp_path, tmp_path).state()["actions"]
    with pytest.raises(OSError, match="submission result unknown"):
        start_recording(first, RecordingSession(tmp_path / "session-unknown", failure="unknown"))
    assert "new_draft" not in FunctionStudio(tmp_path, tmp_path).state()["actions"]


def recovery_scene(tmp_path):
    first = new_studio(tmp_path)
    source = RecordingSession(tmp_path / ("session-" + "e" * 32))
    source.host_identity = {"pid": 123, "created": 45.0}
    start_recording(first, source)
    pointer = {"name": source.session.name, "host_identity": {"pid": 123, "created": 45.0},
        "recognition_source": "agent_current"}
    write_json_snapshot(tmp_path / "latest-session.json", pointer)
    return first, source, pointer


@pytest.mark.skipif(os.name != "nt", reason="InstantSession's maintained owner lock is Windows-only")
@pytest.mark.parametrize("finish_before_retry", [False, True])
def test_actual_connect_reattaches_only_after_original_owner_releases_its_lock(tmp_path, monkeypatch, finish_before_retry):
    from app.instant_mcp import InstantSession
    _, source, pointer = recovery_scene(tmp_path)
    original = InstantSession(tmp_path, tmp_path, recognition_source="agent_current", allow_local_input=True)
    original._lock()
    starts, clients = [], []
    real_start = InstantSession.start

    def status(self):
        return {**source.status(), "cleanup_verified": False, "pending_ids": []}

    def start(self, *, new_session=False):
        starts.append(new_session)
        return real_start(self, new_session=new_session)

    def factory(*args, **kwargs):
        clients.append(InstantSession(*args, **kwargs))
        return clients[-1]

    monkeypatch.setattr(InstantSession, "status", status)
    monkeypatch.setattr(InstantSession, "start", start)
    monkeypatch.setattr(InstantSession, "_launch_session", lambda *a, **kw: pytest.fail("Recovery cannot launch a host"))
    monkeypatch.setattr(InstantSession, "submit", lambda self, request_id, command: source.submit(request_id, command))
    monkeypatch.setattr(InstantSession, "result", lambda self, request_id: source.result(request_id))
    cold = FunctionStudio(tmp_path, tmp_path, session_factory=factory)
    try:
        with pytest.raises(ValueError, match="another MCP owns"):
            cold.action({"action": "connect", "allow_actions": True})
        for _ in range(2):
            state = cold.state()
            assert "connect" in state["actions"]
            assert not {"stop_recording", "pause_recording", "start_recording", "cancel", "continue"} & set(state["actions"])
        assert starts == [False] and len(clients) == 1
        with pytest.raises(ValueError, match="当前状态"):
            cold.action({"action": "stop_recording", **binding(state["draft"])})
        assert len(source.commands) == 1 and original.lock_file is not None
        if finish_before_retry:
            source.submit("original-owner-stop", {"kind": "function_recording", "request": {"action": "stop"}})
            assert "recording_session_dir" not in cold.state()["draft"]
        original.release_attachment()  # Original client disconnects; its host and recording are unchanged.
        connected = cold.action({"action": "connect", "allow_actions": True})
        assert starts == [False, False] and len(clients) == 1
        assert cold.session.session == source.session and cold.session.host_identity == pointer["host_identity"]
        if not finish_before_retry:
            assert "stop_recording" in connected["actions"]
            cold.action({"action": "stop_recording", **binding(connected["draft"])})
        assert [row["request"]["action"] for row in source.commands] == ["start", "stop"]
        assert "new_draft" in cold.state()["actions"]
    finally:
        original.release_attachment()
        cold.close()


@pytest.mark.skipif(os.name != "nt", reason="InstantSession's maintained owner lock is Windows-only")
def test_rejected_actual_attachment_close_never_stops_or_cleans_the_original_host(tmp_path, monkeypatch):
    from app.instant_mcp import InstantSession
    _, source, _ = recovery_scene(tmp_path)
    original = InstantSession(tmp_path, tmp_path, recognition_source="agent_current", allow_local_input=True)
    original._lock()
    monkeypatch.setattr(InstantSession, "status", lambda self: {**source.status(), "cleanup_verified": False, "pending_ids": []})
    monkeypatch.setattr(InstantSession, "stop", lambda self: pytest.fail("Rejected attachment cannot stop the original host"))
    cold = FunctionStudio(tmp_path, tmp_path)
    try:
        with pytest.raises(ValueError, match="another MCP owns"):
            cold.action({"action": "connect", "allow_actions": True})
        cold.state()
        cold.close()
        assert original.lock_file is not None and not original.lock_file.closed
        assert cold.session.lock_file is None
        assert not (source.session / "closing.json").exists() and len(source.commands) == 1
    finally:
        original.release_attachment()


@pytest.mark.parametrize("change", ["path", "host_identity"])
def test_cold_recording_connect_rejects_changed_latest_before_creating_a_client(tmp_path, change):
    _, _, pointer = recovery_scene(tmp_path)
    pointer["name" if change == "path" else "host_identity"] = (
        "session-" + "a" * 32 if change == "path" else {"pid": 789, "created": 32.0})
    write_json_snapshot(tmp_path / "latest-session.json", pointer)
    cold = FunctionStudio(tmp_path, tmp_path,
        session_factory=lambda *a, **kw: pytest.fail("Changed latest pointer cannot create an attachment"))
    with pytest.raises(ValueError, match="原示范会话已改变"):
        cold.action({"action": "connect", "allow_actions": True})
    assert cold.session is None


@pytest.mark.parametrize("change", ["path", "host_identity"])
def test_pointer_change_during_reattach_blocks_controls_and_only_detaches_on_exit(tmp_path, change):
    _, source, pointer = recovery_scene(tmp_path)

    class Attachment(RecordingSession):
        process = log_file = lock_file = host_identity = None
        detached = 0

        def start(self, *, new_session):
            assert new_session is False and self.session == source.session
            altered = deepcopy(pointer)
            altered["name" if change == "path" else "host_identity"] = (
                "session-" + "b" * 32 if change == "path" else {"pid": 456, "created": 78.0})
            write_json_snapshot(tmp_path / "latest-session.json", altered)

        def status(self):
            return source.status()

        def close(self):
            pytest.fail("Unconfirmed reattachment cannot close the original session")

        def release_attachment(self):
            self.detached += 1

    attachment = Attachment(source.session)
    cold = FunctionStudio(tmp_path, tmp_path, session_factory=lambda *a, **kw: attachment)
    with pytest.raises(ValueError, match="原示范会话已改变"):
        cold.action({"action": "connect", "allow_actions": True})
    state = cold.state()
    assert not {"connect", "stop_recording", "pause_recording", "start_recording"} & set(state["actions"])
    cold.close()
    assert attachment.detached == 1 and len(source.commands) == 1
