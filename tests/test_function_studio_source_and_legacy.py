"""Real Studio entrypoints with fixture recordings and no desktop/API owner."""
from copy import deepcopy

import pytest

from app.core.json_snapshot import write_json_snapshot
from app.function_memory.studio import FunctionStudio
from scripts.build_function_learning_examples import build_examples
from tests.test_function_memory_authoring import original
from tests.test_function_memory_demonstration import demonstration
from tests.test_function_memory_image_editor import _files, _save_original
from tests.test_function_studio_retake import RetakeSession, action
from tests.test_function_studio_review import FakeSession


def _new_manual_studio(tmp_path, demonstration):
    session, _, receipt, _ = demonstration
    studio = FunctionStudio(tmp_path, tmp_path)
    studio.action({"action": "new_draft", "title": "Fixture function", "goal": "The result is visible."})
    studio.session = RetakeSession(session, receipt)
    return studio


def _record(studio, event_id, *, changed_identity=None):
    template = deepcopy(studio.session.template)
    if changed_identity:
        field, value = changed_identity
        template["window_identity"][field] = value
        native_field = "target_window_handle" if field == "handle" else field
        template["native_identity"][native_field] = value
        for role in ("before", "after"):
            template[role]["window_identity"][field] = value
    studio.session.template = template
    action(studio, "start_recording")
    studio.session.event(event_id)
    action(studio, "stop_recording")


def _box(studio, boxes):
    rows = deepcopy(studio.draft["steps"])
    for row in rows:
        row["boxes"] = {key: boxes[key] for key in ("target_bbox", "anchor_bbox", "after_bbox")}
    return action(studio, "update_draft", title=studio.draft["title"], goal=studio.draft["goal"],
        agent_prepares=studio.draft["agent_prepares"], business_checklist=studio.draft["business_checklist"],
        steps=rows)


@pytest.mark.parametrize("changed_identity", [None, ("handle", 99), ("process_id", 99),
    ("process_create_time", 99.0)])
def test_manual_rounds_require_one_original_window_before_creating_assets(
        original, demonstration, tmp_path, changed_identity):
    studio = _new_manual_studio(tmp_path, demonstration)
    _record(studio, "window-a")
    _record(studio, "window-b", changed_identity=changed_identity)
    _box(studio, original[-1])
    before, files = deepcopy(studio.draft), _files(studio.library_root)
    if changed_identity:
        with pytest.raises(ValueError, match="原窗口身份"):
            action(studio, "save_draft")
        assert studio.draft == before and _files(studio.library_root) == files
    else:
        saved = action(studio, "save_draft")["draft"]
        assert [row["step_id"] for row in saved["steps"]] == ["window-a", "window-b"]
        assert studio.entry["status"] == "draft"
    assert [command[1]["request"]["action"] for command in studio.session.commands] == [
        "start", "stop", "start", "stop"]


@pytest.mark.parametrize("different_window", [False, True])
def test_manual_and_runtime_sources_use_the_same_original_window_gate(
        original, demonstration, tmp_path, different_window):
    session, _, _, response, _, boxes = original
    studio = _new_manual_studio(tmp_path, demonstration)
    _record(studio, "manual-one")
    runtime = deepcopy(response)
    for frame in (runtime["result"]["capture"], runtime["result"]["observation"]["capture"], runtime["observation"]):
        frame["application"] = {"executable_name": "records.exe"}
        if different_window:
            frame["window_identity"]["handle"] = 99
    write_json_snapshot(session / "responses/runtime-one.json", runtime)
    listing = action(studio, "list_runtime_sources", session_id=session.name)["runtime_import"]["sources"]
    source = next(row for row in listing if row["execution_request_id"] == "runtime-one")
    request = {"session_id": session.name, "sources": [{key: source[key]
        for key in ("execution_request_id", "source_fingerprint")}]}
    before, files = deepcopy(studio.draft), _files(studio.library_root)
    if different_window:
        with pytest.raises(ValueError, match="原窗口身份"):
            action(studio, "import_runtime_steps", **request)
        assert studio.draft == before and _files(studio.library_root) == files
    else:
        action(studio, "import_runtime_steps", **request)
        _box(studio, boxes)
        assert len(action(studio, "save_draft")["draft"]["steps"]) == 2


def test_portable_archived_example_can_save_without_original_session_files(original, tmp_path):
    session, library, *_ = original
    _, entry, _ = _save_original(original)
    portable = tmp_path / "portable"
    build_examples(library, [{key: entry[key] for key in ("memory_id", "revision_sha256")}], portable)
    session.rename(tmp_path / "retired-fixture-session")
    library.rename(tmp_path / "retired-fixture-library")
    studio = FunctionStudio(tmp_path, portable,
        session_factory=lambda *a, **k: pytest.fail("archived edits cannot start a host"))
    studio.action({"action": "open_memory", "memory_id": entry["memory_id"],
        "revision_sha256": entry["revision_sha256"]})
    saved = action(studio, "save_draft")["draft"]
    assert saved["dirty"] is False and len(saved["steps"]) == 1
    assert studio.entry["definition"]["plan"]["steps"] == entry["definition"]["plan"]["steps"]
    assert studio.catalog.get(entry["memory_id"], entry["revision_sha256"])["definition"] == entry["definition"]
    assert studio.session is None


@pytest.mark.parametrize("version", ["function_memory.v1", "function_memory.v2"])
@pytest.mark.parametrize("mode", ["trial", "reuse"])
def test_studio_run_buttons_compile_legacy_and_current_memories(original, tmp_path, version, mode):
    source = (original[0], tmp_path / "memory-library", *original[2:])
    catalog, entry, _ = _save_original(source, version=version)
    entry = catalog.review(entry["memory_id"], entry["revision_sha256"],
        reviewer_kind="user", reviewer_id="fixture", reason="Check original fixture images.")
    context = {"selection_summary": "Current task data prepared."} if version.endswith("v2") else None
    if mode == "reuse":
        plan = catalog.compile(entry["memory_id"], entry["revision_sha256"], {}, prepared_context=context)
        catalog.enable(entry["memory_id"], entry["revision_sha256"],
            validation_run_id="offline-trial", validate_run=lambda _: plan)
    studio = FunctionStudio(tmp_path, tmp_path)
    fake = FakeSession(tmp_path, original[0])
    studio.session = fake
    studio.action({"action": "open_memory", "memory_id": entry["memory_id"],
        "revision_sha256": entry["revision_sha256"]})
    # The browser submits an empty dictionary when the legacy memory has no preparation fields.
    action(studio, mode, inputs={}, prepared_context=context or {})
    assert len(fake.commands) == 1
    plan = fake.commands[0][1]["request"]["plan"]
    assert plan["function_memory"]["mode"] == mode
    assert plan["function_memory"]["revision_sha256"] == entry["revision_sha256"]
    if version.endswith("v2"):
        assert plan["function_memory"]["prepared_context"] == context
    else:
        assert "prepared_context" not in plan["function_memory"]


@pytest.mark.parametrize("version,context", [("function_memory.v1", {"unknown": "do not ignore"}),
    ("function_memory.v2", {})])
def test_studio_keeps_unsupported_or_missing_preparation_rejected(original, tmp_path, version, context):
    source = (original[0], tmp_path / "memory-library", *original[2:])
    catalog, entry, _ = _save_original(source, version=version)
    catalog.review(entry["memory_id"], entry["revision_sha256"],
        reviewer_kind="user", reviewer_id="fixture", reason="Check fixture.")
    studio = FunctionStudio(tmp_path, tmp_path)
    studio.session = FakeSession(tmp_path, original[0])
    studio.action({"action": "open_memory", "memory_id": entry["memory_id"],
        "revision_sha256": entry["revision_sha256"]})
    with pytest.raises(ValueError):
        action(studio, "trial", inputs={}, prepared_context=context)
    assert studio.session.commands == []
