"""Actual controller/storage/HTTP regressions; startup and input stay mocked."""
from copy import deepcopy
from hashlib import sha256
from types import SimpleNamespace

from fastapi.testclient import TestClient
from PIL import Image
import pytest

from app.core.json_snapshot import read_json_snapshot, write_json_snapshot
from app.function_memory.draft import propose_sequence
from app.function_memory.studio import FunctionStudio
from app.function_memory.studio_http import create_studio_app
from app.learning_memory.target_recipe import load_target_recipe
from app.learning_memory.templates import _root
from app.learning_memory.workspace import MemoryWorkspace
from tests.test_function_memory_authoring import original
from tests.test_function_memory_draft import sequence_request
from tests.test_function_memory_image_editor import _save_original, _files


def call(studio, action, *, shown=None, **values):
    shown = studio.state()["draft"] if shown is None else shown
    binding = {key: shown[key] for key in ("draft_id", "draft_edit_token")}
    binding["revision_sha256"] = shown.get("revision_sha256")
    return studio.action({"action": action, **binding, **values})


def update_values(shown, **changes):
    return {**{key: deepcopy(shown[key]) for key in (
        "title", "goal", "agent_prepares", "business_checklist", "steps")}, **changes}


@pytest.fixture
def memories(original, tmp_path):
    source = (original[0], tmp_path / "memory-library", *original[2:])
    catalog, first, _ = _save_original(source)
    request = sequence_request(source, count=2)
    # B's first image is unique, so a later-step failure also detects leaked
    # registration of an image from the partially constructed B.
    response = source[0] / "responses/source-0.json"
    value = read_json_snapshot(response)
    before = value["result"]["capture"]
    path = source[0] / "captures/second-memory-before.png"
    with Image.open(before["image_path"]) as image:
        image.putpixel((0, 0), (42, 43, 44))
        image.save(path)
    before.update(image_path=str(path), sha256=sha256(path.read_bytes()).hexdigest())
    write_json_snapshot(response, value)
    candidate = propose_sequence(source[0], source[1], request)
    second = catalog.save(candidate["definition"])
    studio = FunctionStudio(tmp_path, tmp_path,
        session_factory=lambda *a, **kw: pytest.fail("No Runtime may start"))
    studio.action({"action": "open_memory", "memory_id": first["memory_id"],
                   "revision_sha256": first["revision_sha256"]})
    return studio, catalog, first, second


def test_failed_later_step_open_preserves_selection_images_token_and_persist_then_reviews_and_saves_a(memories):
    studio, catalog, first, second = memories
    shown = studio.state()["draft"]
    old_entry, old_images = deepcopy(studio.entry), dict(studio.images)
    persisted = _files(studio.draft_root.parent)
    with MemoryWorkspace(studio.library_root) as library:
        action = second["definition"]["plan"]["steps"][-1]["action"]
        recipe = load_target_recipe(library, action["target_memory"])
        (_root(library) / (recipe["strategies"][0]["template_id"] + ".json")).unlink()
    with pytest.raises(FileNotFoundError):
        studio.action({"action": "open_memory", "memory_id": second["memory_id"],
                       "revision_sha256": second["revision_sha256"]})
    assert studio.state()["draft"] == shown
    assert studio.entry == old_entry and studio.images == old_images
    assert _files(studio.draft_root.parent) == persisted
    call(studio, "review_draft", shown=shown)
    assert catalog.get(first["memory_id"])["review"] is not None
    assert catalog.get(second["memory_id"])["review"] is None
    call(studio, "update_draft", **update_values(shown, title="A remains editable"))
    saved = call(studio, "save_draft")["draft"]
    assert saved["memory_id"] == first["memory_id"] and saved["title"] == "A remains editable"
    assert catalog.get(second["memory_id"])["revision_sha256"] == second["revision_sha256"]


def test_open_persist_failure_keeps_original_pointer_and_in_memory_selection(memories, monkeypatch):
    studio, _, _, second = memories
    shown, old_entry, old_images = studio.state()["draft"], deepcopy(studio.entry), dict(studio.images)
    persisted = _files(studio.draft_root.parent)
    import app.function_memory.studio as module
    original_write = module.write_json_snapshot

    def write(path, value):
        if path == studio.draft_root.parent / "current.json":
            raise OSError("simulated pointer write failure")
        return original_write(path, value)

    monkeypatch.setattr(module, "write_json_snapshot", write)
    with pytest.raises(OSError, match="pointer"):
        studio.action({"action": "open_memory", "memory_id": second["memory_id"],
                       "revision_sha256": second["revision_sha256"]})
    assert studio.state()["draft"] == shown
    assert studio.entry == old_entry and studio.images == old_images
    assert all((studio.draft_root.parent / name).read_bytes() == raw for name, raw in persisted.items())


def test_successful_open_publishes_one_binding_and_save_reopen_failure_keeps_old_memory_state(memories, monkeypatch):
    studio, catalog, _, second = memories
    opened = studio.action({"action": "open_memory", "memory_id": second["memory_id"],
        "revision_sha256": second["revision_sha256"]})["draft"]
    assert studio.entry["memory_id"] == opened["memory_id"] == second["memory_id"]
    assert studio.entry["revision_sha256"] == opened["revision_sha256"]
    call(studio, "update_draft", **update_values(opened, title="Saved catalog fact survives"))
    before, old_entry = studio.state()["draft"], deepcopy(studio.entry)
    monkeypatch.setattr(studio, "_open", lambda *a, **kw: (_ for _ in ()).throw(ValueError("reopen failed")))
    with pytest.raises(ValueError, match="reopen failed"):
        call(studio, "save_draft")
    assert studio.state()["draft"] == before
    assert {key: value for key, value in studio.entry.items() if key != "latest_revision_sha256"} == {
        key: value for key, value in old_entry.items() if key != "latest_revision_sha256"}
    assert catalog.get(second["memory_id"])["revision_sha256"] != second["revision_sha256"]
    assert catalog.get(second["memory_id"], second["revision_sha256"])["definition"] == second["definition"]


def test_actual_http_rejects_other_tab_old_edit_and_preserves_new_fields_and_pointer(tmp_path):
    studio = FunctionStudio(tmp_path, tmp_path / "data", session_factory=lambda *a, **kw: pytest.fail("No host"))
    with TestClient(create_studio_app(studio, origin="http://127.0.0.1:8123", token="test"),
                    base_url="http://127.0.0.1:8123") as client:
        headers = {"X-Studio-Token": "test"}
        old = client.post("/api/actions", headers=headers, json={"action": "new_draft", "title": "Original",
            "goal": "Original goal", "previous_draft": {"draft_id": None, "revision_sha256": None,
            "draft_edit_token": None}}).json()["draft"]
        request = {"action": "update_draft", "draft_id": old["draft_id"], "revision_sha256": None,
            "draft_edit_token": old["draft_edit_token"], **update_values(old, title="Tab A name")}
        first = client.post("/api/actions", headers=headers, json=request)
        assert first.status_code == 200
        current = first.json()["draft"]
        assert current["draft_id"] == old["draft_id"] and current["draft_edit_token"] != old["draft_edit_token"]
        persisted = _files(studio.draft_root.parent)
        request.update(**update_values(old, goal="Tab B goal"))
        failed = client.post("/api/actions", headers=headers, json=request)
        assert failed.status_code == 409 and failed.json()["detail"] == "studio_draft_edit_conflict"
        assert client.get("/api/state", headers=headers).json()["draft"] == current
        assert _files(studio.draft_root.parent) == persisted
        request.pop("draft_edit_token")
        assert client.post("/api/actions", headers=headers, json=request).status_code == 409
        request.update(draft_edit_token=current["draft_edit_token"], **update_values(current, goal="Tab B goal"))
        accepted = client.post("/api/actions", headers=headers, json=request)
        assert accepted.status_code == 200
        assert accepted.json()["draft"]["title"] == "Tab A name"
        assert accepted.json()["draft"]["goal"] == "Tab B goal"
    restored = FunctionStudio(studio.root, studio.data_root)
    assert restored.state()["draft"]["draft_edit_token"] == studio.state()["draft"]["draft_edit_token"]


def test_preview_and_poll_do_not_invalidate_editor_token_but_content_change_rejects_stale_save(memories):
    studio, _, _, _ = memories
    shown = studio.state()["draft"]
    for _ in range(2):
        call(studio, "preview_step", shown=shown, step_id=shown["steps"][0]["step_id"])
        assert studio.state()["draft"]["draft_edit_token"] == shown["draft_edit_token"]
    updated = call(studio, "update_draft", shown=shown, **update_values(shown, goal="Another page goal"))["draft"]
    with pytest.raises(ValueError, match="studio_draft_edit_conflict"):
        call(studio, "save_draft", shown=shown)
    assert studio.state()["draft"] == updated
    assert call(studio, "save_draft", shown=updated)["draft"]["goal"] == "Another page goal"


class ColdSession:
    allow_local_input = True

    def __init__(self, root, data_root, **kwargs):
        self.data_root = data_root
        self.session = self.process = self.host_identity = self.log_file = self.lock_file = None
        self.starts = []
        self.status_value = {"phase": "not_started", "host_alive": False, "pending_ids": []}

    def start(self, **kwargs):
        self.starts.append(kwargs)
        if len(self.starts) == 1:
            raise ValueError("another MCP owns this data directory")
        self.status_value.update(phase="ready", host_alive=True)

    def status(self):
        return deepcopy(self.status_value)


def cold_failure(tmp_path):
    created = []

    def factory(*args, **kwargs):
        created.append(ColdSession(*args, **kwargs))
        return created[-1]

    studio = FunctionStudio(tmp_path, tmp_path / "data", session_factory=factory)
    with pytest.raises(ValueError, match="another MCP"):
        studio.action({"action": "connect", "allow_actions": True})
    return studio, created


def test_failed_cold_connect_offers_explicit_retry_on_same_instance_only(tmp_path):
    studio, created = cold_failure(tmp_path)
    original = studio.session
    assert "connect" in studio.state()["actions"]
    assert len(original.starts) == 1  # Polling never retries startup.
    studio.action({"action": "connect", "allow_actions": True})
    assert created == [original] and studio.session is original
    assert original.starts == [{"new_session": True}, {"new_session": True}]
    assert "connect" not in studio.state()["actions"]


@pytest.mark.parametrize("hazard", ["session", "process", "host_identity", "log_file", "lock_file",
    "alive", "cleanup", "pending_ids", "pending_request", "unknown_run", "paused_recording", "shared"])
def test_failed_connect_never_retries_partial_launch_unknown_cleanup_or_shared_owner(tmp_path, hazard):
    studio, created = cold_failure(tmp_path)
    session = studio.session
    if hazard in {"session", "process", "host_identity", "log_file", "lock_file"}:
        setattr(session, hazard, object())
    elif hazard == "alive":
        session.status_value["host_alive"] = True
    elif hazard == "cleanup":
        session.status_value["phase"] = "cleanup_pending"
    elif hazard == "pending_ids":
        session.status_value["pending_ids"] = ["original-input"]
    elif hazard == "pending_request":
        studio.pending["original-input"] = "select"
        session.result = lambda request_id: {"status": "result_unknown"}
    elif hazard == "unknown_run":
        session.status_value["task_plan_run"] = {"run_id": "unknown", "status": "result_unknown"}
    elif hazard == "paused_recording":
        session.status_value["function_recording"] = {"state": "paused"}
    else:
        studio._shared_session = True
    assert "connect" not in studio.state()["actions"]
    with pytest.raises(ValueError, match="当前状态"):
        studio.action({"action": "connect", "allow_actions": True})
    assert created == [session] and len(session.starts) == 1


class RunSession:
    allow_local_input = True

    def __init__(self, data_root, session, run):
        self.data_root, self.session, self.run = data_root, session, run

    def status(self):
        return {"phase": "ready", "host_alive": True, "target": {"handle": 11, "process_id": 22},
                "task_plan_run": deepcopy(self.run)}


def completed_trial(studio):
    return {"run_id": "trial-" + "a" * 64, "status": "completed", "runner_state": "completed",
        "function_outcome": {"run_id": "trial-" + "a" * 64, "memory_id": studio.entry["memory_id"],
            "revision_sha256": studio.entry["revision_sha256"], "mode": "trial",
            "status": "fixed_ui_sequence_completed", "fixed_ui_sequence_completed": True}}


def test_enable_is_available_only_for_matching_fully_settled_trial_and_still_uses_final_validator(memories):
    studio, catalog, first, _ = memories
    catalog.review(first["memory_id"], first["revision_sha256"], reviewer_kind="agent", reviewer_id="test", reason="Reviewed fixture")
    run = completed_trial(studio)
    studio.session = RunSession(studio.data_root, studio.data_root / "session-original", run)
    state = studio.state()
    assert "enable" in state["actions"] and state["run"]["can_enable"] is True
    # Merely projecting a matching run cannot replace the original receipt,
    # final image and frozen-plan checks performed by FunctionMemoryService.
    with pytest.raises((ValueError, OSError)):
        call(studio, "enable")
    assert catalog.get(first["memory_id"])["enabled_revision_sha256"] is None


@pytest.mark.parametrize("hazard", ["memory", "revision", "reuse", "other_run", "no_outcome", "not_verified",
    "runner_waiting", "wait", "active_command", "continue", "pending"])
def test_other_function_revision_reuse_or_unsettled_completed_run_never_offers_enable(memories, hazard):
    studio, catalog, first, _ = memories
    catalog.review(first["memory_id"], first["revision_sha256"], reviewer_kind="agent", reviewer_id="test", reason="Reviewed fixture")
    run = completed_trial(studio)
    outcome = run["function_outcome"]
    if hazard in {"memory", "revision", "reuse", "other_run"}:
        key, value = {"memory": ("memory_id", "another-memory"), "revision": ("revision_sha256", "b" * 64),
            "reuse": ("mode", "reuse"), "other_run": ("run_id", "another-run")}[hazard]
        outcome[key] = value
    elif hazard == "no_outcome":
        run.pop("function_outcome")
    elif hazard == "not_verified":
        outcome["fixed_ui_sequence_completed"] = False
    else:
        run.update({"runner_waiting": {"runner_state": "waiting"}, "wait": {"wait": {"wait_id": "original"}},
            "active_command": {"active_command_id": "original"}, "continue": {"caller_controls": {"continue": {"request": {}}}},
            "pending": {"pending": {"execution_request_id": "original"}}}[hazard])
    studio.session = RunSession(studio.data_root, studio.data_root / "session-original", run)
    state = studio.state()
    assert "enable" not in state["actions"] and state["run"]["can_enable"] is False
    with pytest.raises(ValueError, match="当前状态"):
        call(studio, "enable")
    assert catalog.get(first["memory_id"])["enabled_revision_sha256"] is None


@pytest.mark.parametrize("version", ["function_memory.v1", "function_memory.v2"])
def test_actual_archived_trial_settlement_enables_only_its_selected_revision(original, tmp_path, version):
    from app.execution.task_plan_admission import TaskPlanRuntime
    from app.learning_memory.workflow_runtime import WorkflowRuntime
    from tests.test_function_memory_verification import complete_memory_original
    from tests.test_task_plan_runner import TARGET
    source = (original[0], tmp_path / "memory-library", *original[2:])
    catalog, entry, _ = _save_original(source, version=version)
    catalog.review(entry["memory_id"], entry["revision_sha256"], reviewer_kind="agent", reviewer_id="test", reason="Archived fixture review")
    plan = catalog.compile(entry["memory_id"], entry["revision_sha256"], {},
        prepared_context={"selection_summary": "Fixture data"} if version.endswith("v2") else None)
    session = tmp_path / ("session-" + "e" * 32)
    for name in ("commands", "responses", "captures", "agent-commands"):
        (session / name).mkdir(parents=True)
    co = SimpleNamespace(_memory_library_root=source[1], _decision_service=None)
    runtime = TaskPlanRuntime(session, co, owner_id="studio-offline-trial",
        target_identity=lambda: deepcopy(TARGET), reviewed_runtime=WorkflowRuntime(session, co))
    started = runtime.control({"action": "start", "plan": plan}, "studio-offline-start")
    fixture = SimpleNamespace(runtime=runtime, co=co, session=session, run_id=started["run_id"],
        memory_raw=(source[0] / "captures/after.png").read_bytes())
    complete_memory_original(fixture)
    completed = runtime.tick(force=True)
    assert completed["status"] == completed["runner_state"] == "completed"
    studio = FunctionStudio(tmp_path, tmp_path)
    studio.action({"action": "open_memory", "memory_id": entry["memory_id"], "revision_sha256": entry["revision_sha256"]})
    studio.session = RunSession(tmp_path, session, completed)
    assert "enable" in studio.state()["actions"]
    enabled = call(studio, "enable")
    assert studio.entry["status"] == "enabled"
    assert studio.entry["validation_run_id"] == started["run_id"]
    assert enabled["draft"]["revision_sha256"] == entry["revision_sha256"]
