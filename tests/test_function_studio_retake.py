"""Retaking uses offline source fixtures, never a desktop or native hook."""
from copy import deepcopy

import pytest

from app.core.json_snapshot import write_json_snapshot
from app.function_memory.studio import FunctionStudio
from tests.test_function_memory_authoring import original
from tests.test_function_memory_demonstration import demonstration
from tests.test_function_memory_image_editor import _save_original, _files


class RetakeSession:
    allow_local_input = True

    def __init__(self, session, receipt):
        self.session, self.template = session, deepcopy(receipt)
        (session / "commands").mkdir(exist_ok=True)
        self.commands, self.responses = [], {}
        self.recording = {"state": "idle", "recording_id": None, "events": []}
        self.delayed = False
        self.alive = True

    def status(self):
        return {"phase": "ready", "host_alive": self.alive,
            "target": {"handle": 11, "process_id": 22}, "function_recording": deepcopy(self.recording)}

    def submit(self, request_id, command):
        self.commands.append((request_id, deepcopy(command)))
        write_json_snapshot(self.session / "commands" / (request_id + ".json"), command)
        request = command["request"]
        if request["action"] == "start":
            self.recording = {"contract_version": "function_memory_recording_runtime.v1",
                "recording_id": request["recording_id"], "click_kind": request.get("click_kind", "single"),
                "state": "recording", "events": [],
                "owns_input": True, "processing": False, "settlement_pending": False, "queue_size": 0,
                "active_event_id": None, "hook_cleanup_verified": False, "hook_start_attempted": True,
                "hook": {"state": "recording", "cleanup_verified": False, "native_thread_alive": True}}
            (self.session / "function-recordings" / request["recording_id"] / "events").mkdir(parents=True)
        else:
            state = {"pause": "paused", "resume": "recording", "stop": "stopped"}[request["action"]]
            self.recording["state"] = state
            if request["action"] == "resume" and "click_kind" in request:
                self.recording["click_kind"] = request["click_kind"]
            self.recording["can_change_click_kind"] = state == "paused"
            self.recording["hook"]["state"] = state
            if state == "stopped":
                self.recording.update(owns_input=False, hook_cleanup_verified=True)
                self.recording["hook"].update(cleanup_verified=True, native_thread_alive=False)
        self.persist()
        response = {"status": "returned", "result": deepcopy(self.recording)}
        self.responses[request_id] = response
        if not self.delayed:
            write_json_snapshot(self.session / "responses" / (request_id + ".json"), response)
            return response
        return {"status": "pending"}

    def result(self, request_id):
        return {"status": "pending"} if self.delayed else deepcopy(self.responses[request_id])

    def persist(self):
        write_json_snapshot(self.session / "function-recordings" / self.recording["recording_id"] / "state.json", self.recording)

    def event(self, event_id, **changes):
        receipt = deepcopy(self.template)
        receipt.update(recording_id=self.recording["recording_id"], event_id=event_id, **changes)
        write_json_snapshot(self.session / "function-recordings" / receipt["recording_id"] / "events" / (event_id + ".json"), receipt)
        self.recording["events"].append(deepcopy(receipt))
        self.persist()
        return receipt


@pytest.fixture
def scene(original, demonstration, tmp_path):
    session, _, receipt, _ = demonstration
    fixture = (original[0], tmp_path / "memory-library", *original[2:])
    catalog, entry, _ = _save_original(fixture)
    studio = FunctionStudio(tmp_path, tmp_path)
    studio.action({"action": "open_memory", "memory_id": entry["memory_id"], "revision_sha256": entry["revision_sha256"]})
    fake = RetakeSession(session, receipt)
    studio.session = fake
    return studio, fake, entry, original[-1]


def action(studio, name, **values):
    draft = studio.draft
    request = {"action": name, "draft_id": draft["draft_id"], "revision_sha256": draft.get("revision_sha256"),
               "draft_edit_token": studio._draft_edit_token(), **values}
    if draft.get("retake") and name != "begin_retake":
        request.setdefault("retake_id", draft["retake"]["retake_id"])
        request.setdefault("step_id", draft["retake"]["step_id"])
    return studio.action(request)


def begin(studio):
    return action(studio, "begin_retake", step_id=studio.draft["steps"][0]["step_id"])


def choose(studio, event_id):
    candidate = next(row for row in studio.state()["draft"]["retake"]["candidates"] if row["event_id"] == event_id)
    return action(studio, "confirm_retake", event_id=event_id, receipt_sha256=candidate["receipt_sha256"])


def test_retake_keeps_original_until_explicit_choice_then_roundtrips_a_new_unreviewed_revision(scene):
    studio, fake, old_entry, boxes = scene
    old_rows = deepcopy(studio.draft["steps"])
    original_files = _files(studio.library_root)
    begin(studio)
    assert fake.commands[0][1]["request"]["action"] == "start"
    fake.event("new-first")
    fake.event("new-second")
    assert studio.state()["draft"]["steps"] == old_rows
    stopped = action(studio, "stop_recording")
    assert [row["event_id"] for row in stopped["draft"]["retake"]["candidates"]] == ["new-first", "new-second"]
    assert stopped["draft"]["steps"] == old_rows
    with pytest.raises(ValueError):
        action(studio, "confirm_retake")  # Never silently choose the first event.
    changed = choose(studio, "new-second")
    row = changed["draft"]["steps"][0]
    assert (row["step_id"], row["label"]) == (old_rows[0]["step_id"], old_rows[0]["label"])
    assert row["source"]["event_id"] == "new-second" and row["source"]["recording_id"] != "teaching-one"
    assert row["boxes"] == {"target_bbox": None, "anchor_bbox": None, "after_bbox": None}
    assert "preview" not in row and changed["draft"]["dirty"] is True
    assert not {"review_draft", "trial", "reuse", "enable"} & set(changed["actions"])
    assert _files(studio.library_root) == original_files  # Choosing does not write template/catalog assets.
    row["boxes"] = {key: boxes[key] for key in ("target_bbox", "anchor_bbox", "after_bbox")}
    draft = studio.draft
    action(studio, "update_draft", title=draft["title"], goal=draft["goal"], agent_prepares=draft["agent_prepares"],
        business_checklist=draft["business_checklist"], steps=[row])
    saved = action(studio, "save_draft")["draft"]
    assert saved["revision_sha256"] != old_entry["revision_sha256"]
    assert studio.entry["status"] == "draft" and studio.entry["review"] is None
    assert studio.catalog.get(old_entry["memory_id"], old_entry["revision_sha256"])["definition"] == old_entry["definition"]
    for path, raw in original_files.items():
        if (not path.endswith(("current.json", "catalog.json", "registry.json"))
                and not (path.startswith("function-memory/") and path.endswith("state.json"))):
            assert (studio.library_root / path).read_bytes() == raw, path
    definition = studio.entry["definition"]
    assert definition["plan"]["completion"]["verification"] == definition["plan"]["steps"][-1]["verification"]
    restored = FunctionStudio(studio.root, studio.data_root)
    assert restored.state()["draft"] == saved
    assert [command[1]["request"]["action"] for command in fake.commands] == ["start", "stop"]


def test_cancel_discards_candidates_keeps_original_order_labels_boxes_and_catalog(scene):
    studio, fake, entry, _ = scene
    old_draft, old_files = studio.state()["draft"], _files(studio.library_root)
    begin(studio)
    fake.event("new-click")
    action(studio, "stop_recording")
    state = action(studio, "cancel_retake")
    assert state["draft"] == old_draft
    assert _files(studio.library_root) == old_files
    assert len(fake.commands) == 2


def test_restart_restores_multiple_candidates_and_cancel_without_starting_or_replaying(scene):
    studio, fake, entry, _ = scene
    old = deepcopy(studio.draft["steps"])
    begin(studio)
    fake.event("one")
    fake.event("two")
    action(studio, "stop_recording")
    restarted = FunctionStudio(studio.root, studio.data_root,
        session_factory=lambda *a, **kw: pytest.fail("offline recovery must not start a host"))
    state = restarted.state()
    assert state["draft"]["steps"] == old and state["draft"]["retake"]["ready"] is True
    assert [row["event_id"] for row in state["draft"]["retake"]["candidates"]] == ["one", "two"]
    assert "confirm_retake" in state["actions"]
    choose(restarted, "two")
    assert restarted.draft["steps"][0]["source"]["event_id"] == "two"
    assert len(fake.commands) == 2


@pytest.mark.parametrize("change", ["unknown", "pending", "missing_after", "unsettled", "gaps", "image_changed", "not_executed"])
def test_incomplete_or_changed_record_is_never_a_candidate_and_unknown_keeps_gates_closed(scene, change):
    studio, fake, entry, _ = scene
    old = deepcopy(studio.draft["steps"])
    begin(studio)
    changes = {}
    if change == "unknown": changes.update(action_executed=None, status="incomplete")
    elif change == "pending": changes.update(status="dispatching")
    elif change == "missing_after": changes["after"] = {"status": "missing"}
    elif change == "unsettled": changes["observation_settled"] = False
    elif change == "gaps": changes["gaps"] = ["paused"]
    elif change == "not_executed": changes.update(action_executed=False, status="not_recorded")
    elif change == "image_changed":
        changes["after"] = {**fake.template["after"], "sha256": "0" * 64}
    fake.event("bad", **changes)
    state = action(studio, "stop_recording")
    assert state["draft"]["retake"]["candidates"] == [] and state["draft"]["steps"] == old
    assert "confirm_retake" not in state["actions"]
    if change in {"unknown", "pending"}:
        assert "cancel_retake" not in state["actions"] and "begin_retake" not in state["actions"]
        restarted = FunctionStudio(studio.root, studio.data_root)
        assert restarted.state()["draft"]["steps"] == old
        assert "confirm_retake" not in restarted.state()["actions"]
    else:
        action(studio, "cancel_retake")
    assert len(fake.commands) == 2


@pytest.mark.parametrize("change", ["draft", "revision", "step", "retake", "event", "digest"])
def test_stale_or_wrong_identity_cannot_start_or_replace_another_step(scene, change):
    studio, fake, entry, _ = scene
    before = deepcopy(studio.draft)
    if change in {"draft", "revision", "step"}:
        request = {"step_id": before["steps"][0]["step_id"], "draft_id": before["draft_id"], "revision_sha256": before["revision_sha256"]}
        request[{"draft": "draft_id", "revision": "revision_sha256", "step": "step_id"}[change]] = "other"
        with pytest.raises(ValueError): action(studio, "begin_retake", **request)
        assert studio.draft == before and not fake.commands
        return
    begin(studio)
    fake.event("good")
    state = action(studio, "stop_recording")
    candidate = state["draft"]["retake"]["candidates"][0]
    request = {"event_id": candidate["event_id"], "receipt_sha256": candidate["receipt_sha256"]}
    request[{"retake": "retake_id", "event": "event_id", "digest": "receipt_sha256"}[change]] = "other"
    with pytest.raises(ValueError): action(studio, "confirm_retake", **request)
    assert studio.draft["steps"] == before["steps"] and len(fake.commands) == 2


def test_old_retake_confirmation_does_not_apply_after_cancel_and_a_new_round(scene):
    studio, fake, entry, _ = scene
    begin(studio)
    fake.event("old")
    state = action(studio, "stop_recording")
    old_retake = state["draft"]["retake"]
    action(studio, "cancel_retake")
    begin(studio)
    fake.event("new")
    action(studio, "stop_recording")
    with pytest.raises(ValueError):
        action(studio, "confirm_retake", retake_id=old_retake["retake_id"], event_id="old",
            receipt_sha256=old_retake["candidates"][0]["receipt_sha256"])
    assert studio.draft["steps"][0].get("source") is None
    choose(studio, "new")


def test_success_candidate_beside_unknown_input_is_visible_but_cannot_be_applied(scene):
    studio, fake, entry, _ = scene
    begin(studio)
    fake.event("good")
    fake.event("unknown", action_executed=None, status="incomplete")
    state = action(studio, "stop_recording")
    assert [row["event_id"] for row in state["draft"]["retake"]["candidates"]] == ["good"]
    assert not {"confirm_retake", "cancel_retake", "begin_retake", "save_draft"} & set(state["actions"])
    with pytest.raises(ValueError): choose(studio, "good")


def test_current_retake_blocks_normal_append_edit_save_and_recording_switch(scene):
    studio, fake, entry, _ = scene
    begin(studio)
    fake.event("candidate")
    for forbidden in ("new_draft", "open_memory", "update_draft", "save_draft", "start_recording", "begin_retake"):
        with pytest.raises(ValueError): action(studio, forbidden)
    assert len(studio.state()["draft"]["steps"]) == 1
    with pytest.raises(ValueError): action(studio, "stop_recording", retake_id="previous-round")
    assert len(fake.commands) == 1


def test_source_event_id_is_seen_even_when_retake_preserves_a_different_step_id(scene):
    studio, fake, entry, _ = scene
    begin(studio)
    receipt = fake.event("new-source-event")
    action(studio, "stop_recording")
    choose(studio, "new-source-event")
    # Import history is independent of step IDs, including restored older drafts.
    studio.draft["recording_id"] = receipt["recording_id"]
    studio.draft["adopted_recording_events"] = {}
    studio._persist()
    for _ in range(3):
        assert len(studio.state()["draft"]["steps"]) == 1
    studio.draft["steps"] = []
    studio._persist()
    restarted = FunctionStudio(studio.root, studio.data_root)
    restarted.session = fake
    assert restarted.state()["draft"]["steps"] == []


def test_retake_replaces_middle_position_only_and_keeps_independent_completion(scene):
    studio, fake, entry, boxes = scene
    definition = deepcopy(entry["definition"])
    first = deepcopy(definition["plan"]["steps"][0])
    first["step_id"] = "first"
    last = deepcopy(first)
    last["step_id"] = "last"
    definition["plan"]["steps"] = [first, definition["plan"]["steps"][0], last]
    independent = {"step_id": "last", "verification": {"kind": "agent_judgment",
        "decision_condition": "Check the business record and task-specific values."}}
    definition["plan"]["completion"] = independent
    saved = studio.catalog.save(definition, parent_revision_sha256=entry["revision_sha256"])
    studio._open(saved["memory_id"], saved["revision_sha256"])
    previous = deepcopy(studio.draft["steps"])
    action(studio, "begin_retake", step_id=previous[1]["step_id"])
    fake.event("replacement")
    action(studio, "stop_recording")
    choose(studio, "replacement")
    assert studio.draft["steps"][0] == previous[0] and studio.draft["steps"][2] == previous[2]
    assert studio.draft["steps"][1]["step_id"] == previous[1]["step_id"]
    studio.draft["steps"][1]["boxes"] = {key: boxes[key] for key in ("target_bbox", "anchor_bbox", "after_bbox")}
    definition, _ = studio._build()
    assert definition["plan"]["completion"] == independent


@pytest.mark.parametrize("pending_action", ["start", "stop"])
def test_original_pending_control_survives_restart_and_only_original_receipt_settles_it(scene, pending_action):
    studio, fake, entry, _ = scene
    if pending_action == "start":
        fake.delayed = True
        begin(studio)
    else:
        begin(studio)
        fake.event("success")
        fake.delayed = True
        action(studio, "stop_recording")
    original_id = fake.commands[-1][0]
    assert original_id in studio.pending
    restarted = FunctionStudio(studio.root, studio.data_root)
    for _ in range(3):
        state = restarted.state()
        assert original_id in restarted.pending
        assert "confirm_retake" not in state["actions"]
    write_json_snapshot(fake.session / "responses" / (original_id + ".json"), fake.responses[original_id])
    state = restarted.state()
    assert not restarted.pending
    assert ("confirm_retake" in state["actions"]) is (pending_action == "stop")
    assert len(fake.commands) == (1 if pending_action == "start" else 2)


def test_reconnect_active_retake_only_reattaches_original_session_without_new_start(scene):
    studio, fake, entry, _ = scene
    begin(studio)
    write_json_snapshot(studio.data_root / "latest-session.json", {"name": fake.session.name})
    starts = []
    fake.start = lambda **kwargs: starts.append(kwargs)
    restarted = FunctionStudio(studio.root, studio.data_root, session_factory=lambda *args, **kwargs: fake)
    state = restarted.action({"action": "connect", "allow_actions": True})
    assert starts == [{"new_session": False}] and len(fake.commands) == 1
    assert "stop_recording" in state["actions"] and "begin_retake" not in state["actions"]
    assert state["draft"]["steps"] == studio.draft["steps"]


def test_changed_original_session_pointer_cannot_start_or_attach_a_new_owner(scene):
    studio, fake, entry, _ = scene
    begin(studio)
    write_json_snapshot(studio.data_root / "latest-session.json", {"name": "different-session"})
    restarted = FunctionStudio(studio.root, studio.data_root,
        session_factory=lambda *args, **kwargs: pytest.fail("must check original identity before connecting"))
    with pytest.raises(ValueError):
        restarted.action({"action": "connect", "allow_actions": True})
    assert restarted.draft["steps"] == studio.draft["steps"] and len(fake.commands) == 1


def test_candidate_changed_after_user_selection_rejects_old_digest_and_keeps_original(scene):
    studio, fake, entry, _ = scene
    begin(studio)
    receipt = fake.event("selected")
    state = action(studio, "stop_recording")
    candidate = state["draft"]["retake"]["candidates"][0]
    receipt["goal"] = "Changed source annotation"
    write_json_snapshot(fake.session / "function-recordings" / receipt["recording_id"] / "events" / "selected.json", receipt)
    with pytest.raises(ValueError):
        action(studio, "confirm_retake", event_id="selected", receipt_sha256=candidate["receipt_sha256"])
    assert "source" not in studio.draft["steps"][0]


def test_corrupt_retake_state_keeps_restored_original_draft_without_claiming_ready(scene):
    studio, fake, entry, _ = scene
    begin(studio)
    fake.event("candidate")
    action(studio, "stop_recording")
    path = fake.session / "function-recordings" / studio.draft["retake"]["recording_id"] / "state.json"
    path.write_text("broken json", encoding="utf-8")
    restarted = FunctionStudio(studio.root, studio.data_root)
    state = restarted.state()
    assert state["draft"]["steps"] == studio.draft["steps"]
    assert state["draft"]["retake"]["ready"] is False and "confirm_retake" not in state["actions"]
    assert state["error"]


def test_no_input_authorization_never_begins_a_retake_or_changes_the_old_draft(scene):
    studio, fake, entry, _ = scene
    old = deepcopy(studio.draft)
    fake.allow_local_input = False
    with pytest.raises((ValueError, PermissionError)):
        begin(studio)
    assert studio.draft == old and not fake.commands


def test_reconnect_failure_retains_original_owner_and_pins_before_start(scene):
    studio, fake, entry, _ = scene
    begin(studio)
    write_json_snapshot(studio.data_root / "latest-session.json", {"name": fake.session.name,
        "host_identity": {"pid": 123, "created": 456}})
    original_session = fake.session
    def fail(**kwargs):
        assert kwargs == {"new_session": False}
        assert fake.session == original_session and fake.host_identity == {"pid": 123, "created": 456}
        raise RuntimeError("original host result remains unknown")
    fake.start = fail
    restarted = FunctionStudio(studio.root, studio.data_root, session_factory=lambda *a, **k: fake)
    with pytest.raises(RuntimeError): restarted.action({"action": "connect", "allow_actions": True})
    assert restarted.session is fake and len(fake.commands) == 1
    assert restarted.draft["steps"] == studio.draft["steps"]


def test_same_source_event_already_used_by_another_step_cannot_be_claimed_twice(scene):
    studio, fake, entry, _ = scene
    begin(studio)
    fake.event("used-source")
    action(studio, "stop_recording")
    candidate = studio.draft["retake"]["candidates"][0]
    other = deepcopy(studio.draft["steps"][0])
    other.update(step_id="other", source={**candidate["source"], "extra_annotation": "same immutable source"})
    studio.draft["steps"].append(other)
    with pytest.raises(ValueError): choose(studio, "used-source")
    assert "source" not in studio.draft["steps"][0]


def test_old_tab_cannot_restore_old_boxes_after_retake_confirmation(scene):
    studio, fake, entry, _ = scene
    old_tab = deepcopy(studio.draft)
    old_token = studio.state()["draft"]["draft_edit_token"]
    old_catalog = _files(studio.library_root)
    begin(studio)
    fake.event("replacement")
    action(studio, "stop_recording")
    changed = choose(studio, "replacement")["draft"]
    with pytest.raises(ValueError):
        studio.action({"action": "update_draft", "draft_id": old_tab["draft_id"],
            "draft_edit_token": old_token,
            "revision_sha256": old_tab["revision_sha256"], "title": old_tab["title"], "goal": old_tab["goal"],
            "agent_prepares": old_tab["agent_prepares"], "business_checklist": old_tab["business_checklist"],
            "steps": old_tab["steps"]})
    assert changed["draft_id"] != old_tab["draft_id"]
    assert changed["memory_id"] == old_tab["memory_id"] and changed["revision_sha256"] == old_tab["revision_sha256"]
    assert changed["steps"][0]["step_id"] == old_tab["steps"][0]["step_id"]
    assert changed["steps"][0]["label"] == old_tab["steps"][0]["label"]
    for stale_action in ("save_draft", "review_draft", "trial"):
        with pytest.raises(ValueError):
            studio.action({"action": stale_action, "draft_id": old_tab["draft_id"],
                "draft_edit_token": old_token,
                "revision_sha256": old_tab["revision_sha256"], "inputs": {}, "prepared_context": {}})
    assert studio.state()["draft"] == changed and _files(studio.library_root) == old_catalog
    with pytest.raises((ValueError, TypeError)):
        action(studio, "save_draft")  # Adopting the new ID cannot restore old boxes.
    restored = FunctionStudio(studio.root, studio.data_root)
    assert restored.state()["draft"] == changed


@pytest.mark.parametrize("kind", ["input_sequence"])
def test_non_click_memory_cannot_be_retaken_and_keeps_original_parameters(original, tmp_path, kind):
    session, _, path, response, _, _ = original
    if kind == "double":
        response["command"]["request"]["click_kind"] = "double"
    else:
        response["command"] = {"kind": "input_sequence", "request": {"field_goal": "Record search",
            "text": "PRIVATE-123", "clear_existing": True, "submit_search": True}}
        result = response["result"]
        result.update(status="completed", interrupted_at=None, completed_steps=["focus", "type", "search"],
            steps=[{"name": "focus", "operation": "execute_recognition_plan", "status": "returned",
                "action_executed": True, "receipt": deepcopy(result)}])
    write_json_snapshot(path, response)
    _, entry, _ = _save_original((session, tmp_path / "memory-library", *original[2:]))
    studio = FunctionStudio(tmp_path, tmp_path)
    studio.action({"action": "open_memory", "memory_id": entry["memory_id"], "revision_sha256": entry["revision_sha256"]})
    fake = RetakeSession(session, {})
    studio.session = fake
    before = deepcopy(studio.draft)
    if kind == "double":
        studio.draft["steps"][0].pop("click_kind")  # Legacy persisted UI metadata uses the pinned action.
        before = deepcopy(studio.draft)
    with pytest.raises(ValueError, match="单击"):
        begin(studio)
    assert studio.draft == before and not fake.commands
    assert studio.draft["definition"]["parameters"] == entry["definition"]["parameters"]
