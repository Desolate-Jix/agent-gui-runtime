"""Offline Studio import with real receipt inspection, archives and catalog."""
from copy import deepcopy
import json
import os

import pytest

from app.core.json_snapshot import read_json_snapshot, write_json_snapshot
from app.execution.task_plan_backend import TaskPlanBackend
from app.function_memory.studio import FunctionStudio
from tests.test_function_memory_authoring import original
from tests.test_function_memory_draft import sequence_request
from tests.test_function_memory_image_editor import _files
from tests.test_function_memory_demonstration import demonstration


@pytest.fixture
def scene(original, tmp_path):
    session, _, receipt, response, _, boxes = original
    sequence_request(original, count=2, inputs=True)
    double = deepcopy(response)
    double["command"]["request"].update(goal="Repeated Runtime goal " + "原动作" * 100, click_kind="double")
    from tests.test_function_studio_click_mode import double_receipt
    double["result"]["response"]["data"]["result"]["click_result"] = double_receipt(
        {"action": {"kind": "click", "click_kind": "single", "position": [20, 20]}})["original_dispatch"]
    write_json_snapshot(session / "responses" / "double-one.json", double)
    failed = deepcopy(response)
    failed["status"] = "failed"
    failed["result"]["action_executed"] = False
    write_json_snapshot(session / "responses" / "failed-one.json", failed)
    for index, name in enumerate(("source-1", "double-one", "source-0", "input-one", "failed-one")):
        os.utime(session / "responses" / (name + ".json"), (1000 + index, 1000 + index))
    studio = FunctionStudio(tmp_path, tmp_path,
        session_factory=lambda *args, **kwargs: pytest.fail("offline import cannot create a host"))
    studio.action({"action": "new_draft", "title": "从 Runtime 整理功能", "goal": "固定功能已完成"})
    studio._test_initial_library_files = _files(studio.library_root)
    return studio, session, boxes


def action(studio, name, **values):
    draft = studio.draft
    return studio.action({"action": name, "draft_id": draft["draft_id"],
        "revision_sha256": draft.get("revision_sha256"), "draft_edit_token": studio._draft_edit_token(), **values})


def listing(studio, session):
    action(studio, "list_runtime_sessions")
    return action(studio, "list_runtime_sources", session_id=session.name)["runtime_import"]["sources"]


def selected(studio, session, *names):
    rows = listing(studio, session)
    return [{"execution_request_id": row["execution_request_id"], "source_fingerprint": row["source_fingerprint"]}
        for name in names for row in rows if row["execution_request_id"] == name]


def import_steps(studio, session, *names):
    return action(studio, "import_runtime_steps", session_id=session.name, sources=selected(studio, session, *names))


def update(studio, rows=None):
    draft = studio.draft
    return action(studio, "update_draft", title=draft["title"], goal=draft["goal"],
        agent_prepares=draft["agent_prepares"], business_checklist=draft["business_checklist"],
        steps=rows if rows is not None else draft["steps"])


def box_rows(studio, boxes):
    rows = deepcopy(studio.draft["steps"])
    for row in rows:
        row["boxes"] = {key: boxes[key] for key in ("target_bbox", "anchor_bbox", "after_bbox")}
    return rows


def test_offline_list_import_display_order_edit_save_review_compile_and_archived_restore(scene):
    studio, session, boxes = scene
    before = _files(session)
    original_id = studio.draft["draft_id"]
    state = action(studio, "list_runtime_sessions")
    assert studio.session is None and state["session"]["allow_actions"] is False
    assert state["runtime_import"]["sessions"][0]["session_id"] == session.name
    rows = listing(studio, session)
    assert [row["execution_request_id"] for row in rows] == ["source-1", "double-one", "source-0", "input-one", "failed-one"]
    assert rows[-1]["status"] == "unavailable" and rows[-1]["reason"]
    assert "image_path" not in rows[0]["before"] and rows[0]["before"]["url"].startswith("/api/images/")
    assert studio.image_bytes(rows[0]["before"]["url"].rsplit("/", 1)[-1]).startswith(b"\x89PNG")
    assert _files(studio.library_root) == studio._test_initial_library_files and _files(session) == before
    state = import_steps(studio, session, "source-0", "double-one", "source-1")
    draft = state["draft"]
    assert draft["draft_id"] != original_id
    assert [row["source"]["execution_request_id"] for row in draft["steps"]] == ["source-1", "double-one", "source-0"]
    assert [row.get("parameter_name") for row in draft["steps"]] == ["text_1", None, "text_2"]
    assert all(row["source"]["kind"] == "runtime_receipt" for row in draft["steps"])
    assert len(draft["steps"][1]["label"]) <= 200 and draft["steps"][1]["click_kind"] == "double"
    assert _files(studio.library_root) == studio._test_initial_library_files and _files(session) == before
    assert "PRIVATE-SAMPLE" not in json.dumps(state)
    editable = box_rows(studio, boxes)
    editable[0]["label"], editable[0]["parameter_name"] = "展示名不改原动作", "first_query"
    editable[-1]["parameter_name"] = "second_query"
    update(studio, editable)
    for row in studio.draft["steps"]:
        action(studio, "preview_step", step_id=row["step_id"])
    saved = action(studio, "save_draft")["draft"]
    assert studio.entry["status"] == "draft" and studio.entry["review"] is None
    definition = studio.entry["definition"]
    assert definition["plan"]["steps"][0]["action"]["field_goal"] == "Field 1"
    assert definition["presentation"]["step_labels"][saved["steps"][0]["step_id"]] == "展示名不改原动作"
    assert definition["plan"]["steps"][1]["action"]["goal"] == read_json_snapshot(session / "responses/double-one.json")["command"]["request"]["goal"]
    assert set(definition["parameters"]) == {"first_query", "second_query"}
    assert "PRIVATE-SAMPLE" not in json.dumps(definition)
    action(studio, "review_draft")
    plan = studio.catalog.compile(saved["memory_id"], saved["revision_sha256"],
        {"first_query": "Current first", "second_query": "Different current"}, prepared_context={"preparation_summary": "本次数据已准备"})
    TaskPlanBackend(session, function_memory_library_root=studio.library_root).validate_function_memory_plan(plan)
    assert _files(session) == before
    for name in ("source-0", "source-1", "double-one"):
        (session / "responses" / (name + ".json")).unlink()
    for path in (session / "captures").glob("*.png"):
        path.unlink()
    restored = FunctionStudio(studio.root, studio.data_root)
    assert restored.state()["draft"]["steps"] == saved["steps"]
    for row in saved["steps"]:
        assert restored.image_bytes(row["before"]["url"].rsplit("/", 1)[-1]).startswith(b"\x89PNG")
        action(restored, "preview_step", step_id=row["step_id"])
    assert action(restored, "save_draft")["draft"]["revision_sha256"] == saved["revision_sha256"]


def test_source_lists_are_explicit_and_state_poll_never_rescans_images(scene, monkeypatch):
    studio, session, _ = scene
    listing(studio, session)
    from app.function_memory import runtime_sources
    monkeypatch.setattr(runtime_sources, "list_runtime_sessions", lambda *a: pytest.fail("poll scanned historical sessions"))
    monkeypatch.setattr(runtime_sources, "list_runtime_sources", lambda *a: pytest.fail("poll scanned historical PNGs"))
    for _ in range(3): studio.state()
    row = studio.runtime_import["sources"][0]
    action(studio, "import_runtime_steps", session_id=session.name,
        sources=[{key: row[key] for key in ("execution_request_id", "source_fingerprint")}])


@pytest.mark.parametrize("problem", ["duplicate_selection", "duplicate_existing", "wrong_pin", "missing_pin", "unavailable", "session", "stale_draft"])
def test_import_rejects_invalid_or_stale_sources_atomically_without_catalog_assets(scene, problem):
    studio, session, _ = scene
    sources = selected(studio, session, "source-1")
    values = {"session_id": session.name, "sources": deepcopy(sources)}
    if problem == "duplicate_existing":
        action(studio, "import_runtime_steps", **values)
    elif problem == "duplicate_selection": values["sources"] *= 2
    elif problem == "wrong_pin": values["sources"][0]["source_fingerprint"] = "0" * 64
    elif problem == "missing_pin": values["sources"][0]["source_fingerprint"] = None
    elif problem == "unavailable": values["sources"] = [{"execution_request_id": "failed-one", "source_fingerprint": "0" * 64}]
    elif problem == "session": values["session_id"] = "../session-current"
    elif problem == "stale_draft": values["draft_id"] = "draft-" + "0" * 32
    before, files = deepcopy(studio.draft), _files(studio.data_root)
    with pytest.raises(ValueError): action(studio, "import_runtime_steps", **values)
    assert studio.draft == before and _files(studio.data_root) == files
    assert _files(studio.library_root) == studio._test_initial_library_files


@pytest.mark.parametrize("changed", ["application", "window"])
def test_cross_application_or_original_window_sources_cannot_be_combined(scene, changed):
    studio, session, _ = scene
    source = read_json_snapshot(session / "responses/input-one.json")
    for frame in (source["result"]["capture"], source["result"]["observation"]["capture"], source["observation"]):
        if changed == "application": frame["application"]["executable_name"] = "Other.exe"
        else: frame["window_identity"]["process_create_time"] += 10
    write_json_snapshot(session / "responses/other.json", source)
    sources = selected(studio, session, "source-1", "other")
    before, files = deepcopy(studio.draft), _files(studio.data_root)
    with pytest.raises(ValueError): action(studio, "import_runtime_steps", session_id=session.name, sources=sources)
    assert studio.draft == before and _files(studio.data_root) == files


def test_changed_source_after_listing_or_import_is_rejected_before_template_creation(scene, monkeypatch):
    studio, session, boxes = scene
    sources = selected(studio, session, "source-1", "source-0")
    action(studio, "import_runtime_steps", session_id=session.name, sources=sources)
    update(studio, box_rows(studio, boxes))
    source = read_json_snapshot(session / "responses/source-0.json")
    source["command"]["request"]["field_goal"] = "A changed valid action"
    write_json_snapshot(session / "responses/source-0.json", source)
    from app.function_memory import authoring
    monkeypatch.setattr(authoring, "propose_step", lambda *a, **k: pytest.fail("must precheck all sources before writing"))
    before = deepcopy(studio.draft)
    with pytest.raises(ValueError): action(studio, "save_draft")
    assert studio.draft == before and _files(studio.library_root) == studio._test_initial_library_files


def test_expected_fingerprint_reaches_propose_step_and_closes_read_to_build_race(scene, monkeypatch):
    studio, session, boxes = scene
    import_steps(studio, session, "input-one")
    update(studio, box_rows(studio, boxes))
    from app.function_memory import authoring
    original_propose = authoring.propose_step
    calls = []
    def change_before_propose(*args, **kwargs):
        calls.append(kwargs["expected_source_fingerprint"])
        path = session / "responses/input-one.json"
        source = read_json_snapshot(path)
        source["command"]["request"]["goal"] = "Changed after the UI read"
        write_json_snapshot(path, source)
        return original_propose(*args, **kwargs)
    monkeypatch.setattr(authoring, "propose_step", change_before_propose)
    with pytest.raises(ValueError): action(studio, "save_draft")
    assert calls == [studio.draft["steps"][0]["source"]["source_fingerprint"]]
    assert _files(studio.library_root) == studio._test_initial_library_files


def test_deleted_imported_steps_do_not_reappear_on_poll_or_restart_and_old_tab_is_rejected(scene):
    studio, session, _ = scene
    old = deepcopy(studio.draft)
    import_steps(studio, session, "input-one")
    with pytest.raises(ValueError):
        action(studio, "update_draft", draft_id=old["draft_id"], title=old["title"], goal=old["goal"],
            agent_prepares=old["agent_prepares"], business_checklist=old["business_checklist"], steps=[])
    update(studio, [])
    for _ in range(3): assert studio.state()["draft"]["steps"] == []
    assert FunctionStudio(studio.root, studio.data_root).state()["draft"]["steps"] == []


@pytest.mark.parametrize("gate", ["pending", "retake", "recording", "running"])
def test_runtime_import_requires_idle_without_pending_or_retake(scene, gate):
    studio, session, _ = scene
    sources = selected(studio, session, "input-one")
    if gate == "pending": studio.pending["original"] = "select"
    elif gate == "retake": studio.draft["retake"] = {"retake_id": "current", "step_id": "old", "recording_id": "current", "session_dir": str(session)}
    elif gate == "recording": studio.recording["state"] = "recording"
    else: studio.run = {"status": "running", "run_id": "original"}
    before = deepcopy(studio.draft)
    with pytest.raises(ValueError): action(studio, "import_runtime_steps", session_id=session.name, sources=sources)
    assert studio.draft == before and _files(studio.library_root) == studio._test_initial_library_files




def test_changed_but_valid_new_pin_cannot_bypass_the_pin_in_the_displayed_list(scene, monkeypatch):
    studio, session, _ = scene
    old = selected(studio, session, "input-one")[0]
    path = session / "responses/input-one.json"
    source = read_json_snapshot(path)
    source["command_wall_ms"] = 42
    write_json_snapshot(path, source)
    from app.function_memory import runtime_sources
    fresh = runtime_sources.read_runtime_source(studio.data_root, session.name, "input-one")
    assert fresh["source_fingerprint"] != old["source_fingerprint"]
    monkeypatch.setattr(runtime_sources, "read_runtime_source", lambda *a, **k: pytest.fail("compare the displayed pin before reading"))
    before, files = deepcopy(studio.draft), _files(studio.data_root)
    with pytest.raises(ValueError):
        action(studio, "import_runtime_steps", session_id=session.name,
            sources=[{"execution_request_id": "input-one", "source_fingerprint": fresh["source_fingerprint"]}])
    assert studio.draft == before and _files(studio.data_root) == files


def test_browsing_then_cancelling_does_not_change_the_persisted_draft_or_catalog(scene):
    studio, session, _ = scene
    before, files = deepcopy(studio.draft), _files(studio.data_root)
    listing(studio, session)
    assert studio.draft == before and _files(studio.data_root) == files


def test_archived_runtime_source_cannot_be_imported_twice_after_save_and_reopen(scene):
    studio, session, boxes = scene
    import_steps(studio, session, "input-one")
    update(studio, box_rows(studio, boxes))
    action(studio, "save_draft")
    before, files = deepcopy(studio.draft), _files(studio.data_root)
    with pytest.raises(ValueError): import_steps(studio, session, "input-one")
    assert studio.draft == before and _files(studio.data_root) == files


@pytest.mark.parametrize("source", ["source-1"])
def test_imported_input_is_not_offered_as_click_retake(scene, source):
    from types import SimpleNamespace
    studio, session, _ = scene
    import_steps(studio, session, source)
    studio.session = SimpleNamespace(session=session, allow_local_input=True,
        status=lambda: {"phase": "ready", "host_alive": True, "target": {"handle": 11, "process_id": 22}},
        submit=lambda *a: pytest.fail("unsupported retake cannot submit recording input"))
    before = deepcopy(studio.draft)
    with pytest.raises(ValueError): action(studio, "begin_retake", step_id=before["steps"][0]["step_id"])
    assert studio.draft == before


def test_missing_historical_capture_id_keeps_archived_preview_unavailable(scene):
    studio, session, boxes = scene
    path = session / "responses/input-one.json"
    source = read_json_snapshot(path)
    for frame in (source["result"]["capture"], source["result"]["observation"]["capture"], source["observation"]):
        frame.pop("capture_id", None)
    write_json_snapshot(path, source)
    import_steps(studio, session, "input-one")
    update(studio, box_rows(studio, boxes))
    step = studio.draft["steps"][0]
    preview = action(studio, "preview_step", step_id=step["step_id"])["draft"]["steps"][0]["preview"]
    assert preview["target_resolution"]["status"] == "unavailable"
    assert preview["can_authorize_input"] is False and preview["live_trial"] is False


def test_existing_manual_source_can_be_combined_with_a_matching_runtime_source(original, demonstration, tmp_path):
    session, _, _, response, frames, boxes = original
    _, _, receipt, _ = demonstration
    runtime = deepcopy(response)
    for frame in (runtime["result"]["capture"], runtime["result"]["observation"]["capture"], runtime["observation"]):
        frame["application"] = {"executable_name": "records.exe"}
    write_json_snapshot(session / "responses/compatible.json", runtime)
    studio = FunctionStudio(tmp_path, tmp_path)
    studio.action({"action": "new_draft", "title": "手工与 Runtime 组合", "goal": "固定操作完成"})
    studio.draft["steps"] = [{"step_id": "manual-step", "label": "手工单击", "kind": "click", "click_kind": "single",
        "source": {"session_dir": str(session), "recording_id": receipt["recording_id"], "event_id": receipt["event_id"]},
        "before": studio._image(frames["before"]), "after": studio._image(frames["after"]),
        "boxes": {key: boxes[key] for key in ("target_bbox", "anchor_bbox", "after_bbox")}}]
    import_steps(studio, session, "compatible")
    update(studio, box_rows(studio, boxes))
    saved = action(studio, "save_draft")["draft"]
    assert len(saved["steps"]) == 2 and studio.entry["status"] == "draft"


def test_imported_double_click_retake_starts_original_double_mode(scene):
    from tests.test_function_studio_retake import RetakeSession
    studio, session, _ = scene
    import_steps(studio, session, "double-one")
    fake = RetakeSession(session, {})
    studio.session = fake
    step = studio.draft["steps"][0]
    action(studio, "begin_retake", step_id=step["step_id"])
    assert fake.commands[-1][1]["request"]["click_kind"] == "double"
    assert studio.draft["retake"]["click_kind"] == "double"
