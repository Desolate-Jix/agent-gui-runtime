"""Restore only an already recorded, same-invocation capture ID; no live I/O."""
from copy import deepcopy
from pathlib import Path

import pytest

from app.core.json_snapshot import write_json_snapshot
from app.execution.task_plan_backend import TaskPlanBackend
from app.function_memory import authoring
from app.function_memory.authoring import inspect_runtime_step, propose_step
from app.function_memory.image_editor import _context, _archived_resolution
from app.learning_memory.receipt_adapter import content_hash, project_receipt, SHARED_CAPTURE_PROJECTION
from app.learning_memory.workspace import MemoryWorkspace
from tests.test_function_memory_authoring import original
from tests.test_function_memory_image_editor import _save_original, _files
from tests.test_function_memory_runtime_sources import make_async


CAPTURE_ID = "memory-capture-existing-original-id"


@pytest.fixture
def shared(original):
    session, library, path, response, _, request = original
    result = response["result"]
    capture = result["capture"]
    shared_path = session / "captures/shared-original.png"
    shared_path.write_bytes(Path(capture["image_path"]).read_bytes())
    result["target_identity"] = {"contract_version": "windows_native_identity_observation_v1",
        "provider": "windows_native_identity", "status": "observed", "target_window_handle": 11,
        "process_id": 22, "process_create_time": 33.0, "executable_path": r"C:\Apps\Records.exe"}
    frame = {"capture_id": CAPTURE_ID, "image_path": str(shared_path), "sha256": capture["sha256"],
        "image_size": {"width": 80, "height": 60}, "window_rect": [0, 0, 80, 60],
        "window_identity": {"handle": 11, "process_id": 22, "process_create_time": 33.0},
        "application": {"executable_name": "records.exe", "window_class": "RecordsMain"}}
    result["memory_resolution"] = {"status": "matched", "frame": frame,
        "candidate": {"capture_id": CAPTURE_ID, "viewport_size": {"width": 80, "height": 60}},
        "evidence": {"capture_id": CAPTURE_ID, "sha256": frame["sha256"]}}
    capture.pop("capture_id")
    capture.update(source="same_invocation_live_capture", source_image_path=str(shared_path),
        image_size={"width": 80, "height": 60}, frame_id="before_input", observation_stage="before_input")
    for image in (capture, result["observation"]["capture"]):
        image.pop("window_identity")
        image.pop("application")
        image["capture_visibility"] = {"allowed": True, "bound_window_handle": 11}
    write_json_snapshot(path, response)
    return original


def projected(shared, *, recover=True):
    session, _, path, response, _, _ = shared
    result = response["result"]
    ticket = {"learning_id": "learning-fixture", "session_id": session.name, "request_id": "input-one",
        "command_sha256": content_hash(response["command"]), "target_before": result.get("target_identity")}
    return project_receipt("input-one", response, path, ticket, recover_shared_capture_id=recover)


def preview(library_root, definition):
    step = definition["plan"]["steps"][0]
    with MemoryWorkspace(library_root) as library:
        context = _context(library, definition, step["step_id"])
        return _archived_resolution(library, context, step["action"]["target_memory"], step["action"])


@pytest.mark.parametrize("asynchronous", [False, True])
def test_original_shared_capture_id_is_opt_in_and_preserves_pixels_action_scope_and_input_facts(shared, asynchronous):
    session, library, path, response, _, request = shared
    old = projected(shared, recover=False)
    recovered = projected(shared)
    assert "capture_id" not in old["before"] and "projection_version" not in old
    assert recovered["before"] == {**old["before"], "capture_id": CAPTURE_ID}
    assert recovered["projection_version"] == SHARED_CAPTURE_PROJECTION
    assert {key: value for key, value in recovered.items() if key not in {"before", "projection_version"}} == {key: value for key, value in old.items() if key != "before"}
    assert recovered["before"]["image_path"] != response["result"]["memory_resolution"]["frame"]["image_path"]
    if asynchronous:
        make_async(shared)
    original_files = _files(session)
    inspected = inspect_runtime_step(session, "input-one")
    candidate = propose_step(session, library, request, expected_source_fingerprint=inspected["source_fingerprint"])
    assert candidate["source"]["projection_version"] == SHARED_CAPTURE_PROJECTION
    assert candidate["source"]["window_identity"] == {"handle": 11, "process_id": 22, "process_create_time": 33.0}
    assert candidate["application"] == {"executable_name": "records.exe"}  # Do not inject the shared frame's window_class.
    assert candidate["step"]["action"]["goal"] == "Open record" and candidate["step"]["action"]["click_kind"] == "single"
    catalog, entry, _ = _save_original(shared)
    assert preview(library, entry["definition"])["status"] == "matched"
    archived = preview(library, entry["definition"])
    assert archived["frame"]["capture_id"] == CAPTURE_ID
    assert archived["context_verified"] is False and archived["archived_context_verified"] is True
    assert archived["can_authorize_input"] is False and archived["scope"] == "original_archived_images"
    catalog.review(entry["memory_id"], entry["revision_sha256"], reviewer_kind="user", reviewer_id="fixture", reason="Check source facts")
    plan = catalog.compile(entry["memory_id"], entry["revision_sha256"], {}, prepared_context={"selection_summary": "本次数据已准备"})
    TaskPlanBackend(session, function_memory_library_root=library).validate_function_memory_plan(plan)
    assert _files(session) == original_files and not (session / "commands").exists()


@pytest.mark.parametrize("change", ["source", "path", "path_alias", "hash", "frame_rect", "capture_rect", "size", "capture_size", "width",
    "window", "pid", "birth", "native_exe", "frame_exe", "capture_exe", "capture_window", "missing_native", "missing_id", "frame_id_only", "empty_id",
    "candidate_id", "evidence_id", "evidence_hash", "candidate_size"])
def test_inconsistent_or_missing_shared_evidence_cannot_supply_a_capture_id(shared, change):
    _, _, _, response, _, _ = shared
    result, capture = response["result"], response["result"]["capture"]
    frame = result["memory_resolution"]["frame"]
    if change == "source": capture["source"] = "earlier_preparation"
    elif change == "path": capture["source_image_path"] = capture["image_path"]
    elif change == "path_alias": capture["source_image_path"] = str(Path(frame["image_path"]).parent) + "\\.\\" + Path(frame["image_path"]).name
    elif change == "hash": frame["sha256"] = "0" * 64
    elif change == "frame_rect": frame["window_rect"][0] = 1
    elif change == "capture_rect": capture["window_rect"][0] = 1
    elif change == "size": frame["image_size"]["width"] = 81
    elif change == "capture_size": capture["window_size"]["width"] = 81
    elif change == "width": capture["image_width"] = 81
    elif change == "window": frame["window_identity"]["handle"] = 99
    elif change == "pid": frame["window_identity"]["process_id"] = 99
    elif change == "birth": frame["window_identity"]["process_create_time"] = 99.0
    elif change == "native_exe": result["target_identity"]["executable_path"] = r"C:\Other.exe"
    elif change == "frame_exe": frame["application"]["executable_name"] = "Other.exe"
    elif change == "capture_exe": capture["application"] = {"executable_name": "Other.exe"}
    elif change == "capture_window": capture["window_identity"] = {**frame["window_identity"], "handle": 99}
    elif change == "missing_native": result.pop("target_identity")
    elif change == "empty_id": frame["capture_id"] = ""
    elif change == "candidate_id": result["memory_resolution"]["candidate"]["capture_id"] = "different"
    elif change == "evidence_id": result["memory_resolution"]["evidence"]["capture_id"] = "different"
    elif change == "evidence_hash": result["memory_resolution"]["evidence"]["sha256"] = "0" * 64
    elif change == "candidate_size": result["memory_resolution"]["candidate"]["viewport_size"]["width"] = 81
    else:
        frame.pop("capture_id")
        if change == "frame_id_only": frame["frame_id"] = "before_input"
    event = projected(shared)
    assert "capture_id" not in event["before"] and "projection_version" not in event
    assert event["before"].get("frame_id") == "before_input"


def test_existing_capture_id_is_authoritative_and_does_not_acquire_a_projection_version(shared):
    response = shared[3]
    response["result"]["capture"]["capture_id"] = "actual-new-capture-id"
    event = projected(shared)
    assert event["before"]["capture_id"] == "actual-new-capture-id"
    assert "projection_version" not in event
    assert event == projected(shared, recover=False)


def test_default_projection_remains_legacy_for_existing_learning_consumers(shared):
    session, _, path, response, _, _ = shared
    ticket = {"learning_id": "learning-fixture", "session_id": session.name, "request_id": "input-one",
        "command_sha256": content_hash(response["command"]), "target_before": response["result"]["target_identity"]}
    assert project_receipt("input-one", response, path, ticket) == projected(shared, recover=False)


def test_insufficient_shared_proof_does_not_change_legacy_source_candidate_or_fingerprint_keys(shared, monkeypatch):
    session, library, path, response, _, request = shared
    response["result"]["memory_resolution"]["evidence"]["sha256"] = "0" * 64
    write_json_snapshot(path, response)
    real_project = authoring.project_receipt
    def legacy_project(*args, **kwargs):
        kwargs["recover_shared_capture_id"] = False
        return real_project(*args, **kwargs)
    with monkeypatch.context() as patch:
        patch.setattr(authoring, "project_receipt", legacy_project)
        old = inspect_runtime_step(session, "input-one")
        candidate = propose_step(session, library, request)
    unchanged = inspect_runtime_step(session, "input-one")
    assert unchanged["source_id"] == old["source_id"]
    assert unchanged["source_fingerprint"] == old["source_fingerprint"]
    assert "projection_version" not in unchanged["event"]
    files = _files(library)
    assert propose_step(session, library, request) == candidate
    assert _files(library) == files


def test_shared_metadata_does_not_bypass_original_png_byte_verification(shared):
    session, library, _, response, _, request = shared
    Path(response["result"]["capture"]["image_path"]).write_bytes(b"changed original pixels")
    with pytest.raises(ValueError, match="original_frame_changed"):
        propose_step(session, library, request)
    assert not library.exists()


def test_old_projection_assets_and_saved_revision_coexist_with_new_projection_without_deletion(shared, monkeypatch):
    session, library, _, _, _, request = shared
    real_project = authoring.project_receipt
    def legacy_project(*args, **kwargs):
        kwargs["recover_shared_capture_id"] = False
        return real_project(*args, **kwargs)
    with monkeypatch.context() as patch:
        patch.setattr(authoring, "project_receipt", legacy_project)
        legacy_inspected = inspect_runtime_step(session, "input-one")
        catalog, old_entry, old_candidate = _save_original(shared)
    assert preview(library, old_entry["definition"])["status"] == "unavailable"
    old_assets, original_files = _files(library), _files(session)
    current = inspect_runtime_step(session, "input-one")
    assert current["source_id"] != legacy_inspected["source_id"]
    assert current["source_fingerprint"] != legacy_inspected["source_fingerprint"]
    candidate = propose_step(session, library, request, expected_source_fingerprint=current["source_fingerprint"])
    assert candidate["step"]["action"]["target_memory"] != old_candidate["step"]["action"]["target_memory"]
    assert candidate["before"]["interface_id"] != old_candidate["before"]["interface_id"]
    for name, raw in old_assets.items():
        if name != "desktop-review/interface-contents/registry.json":
            assert (library / name).read_bytes() == raw, name
    assert catalog.get(old_entry["memory_id"], old_entry["revision_sha256"])["definition"] == old_entry["definition"]
    assert preview(library, old_entry["definition"])["status"] == "unavailable"
    newer = deepcopy(old_entry["definition"])
    newer["plan"]["steps"] = [candidate["step"]]
    newer["plan"]["completion"] = {"step_id": candidate["step"]["step_id"], "verification": candidate["step"]["verification"]}
    entry = catalog.save(newer, parent_revision_sha256=old_entry["revision_sha256"])
    assert entry["revision_sha256"] != old_entry["revision_sha256"] and entry["status"] == "draft"
    catalog.review(entry["memory_id"], entry["revision_sha256"], reviewer_kind="user", reviewer_id="fixture", reason="Review new source projection")
    plan = catalog.compile(entry["memory_id"], entry["revision_sha256"], {}, prepared_context={"selection_summary": "准备本次数据"})
    TaskPlanBackend(session, function_memory_library_root=library).validate_function_memory_plan(plan)
    assert preview(library, entry["definition"])["status"] == "matched"
    assert _files(session) == original_files
    assert propose_step(session, library, request) == candidate
