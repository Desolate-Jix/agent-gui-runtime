"""Historical Runtime source browsing reads original fixtures without execution."""
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path

import pytest

from app.core.json_snapshot import read_json_snapshot, write_json_snapshot
from app.function_memory import authoring
from app.function_memory.authoring import inspect_runtime_step, propose_step
from app.function_memory.runtime_sources import (
    list_runtime_sessions, list_runtime_sources, read_runtime_source,
)
from tests.test_function_memory_authoring import original, _native_double_click_result, _double_source


def files(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def make_async(original, *, status="completed"):
    session, _, receipt, response, _, _ = original
    result = deepcopy(response["result"])
    response["result"] = {"contract_version": "agent_command.v1", "command_id": "input-one", "status": "running"}
    write_json_snapshot(receipt, response)
    terminal = {"contract_version": "agent_command.v1", "command_id": "input-one", "status": status,
        "finished_at": "2026-11-16T00:00:03+00:00", "result": result, "observation": result["observation"]}
    path = session / "agent-commands" / "input-one.json"
    write_json_snapshot(path, terminal)
    return path, terminal


def make_input(original):
    _, _, receipt, response, _, _ = original
    response["command"] = {"kind": "input_sequence", "request": {"field_goal": "Find current record",
        "text": "PRIVATE-RUNTIME-TEXT-123", "clear_existing": True, "submit_search": True}}
    result = response["result"]
    result.update(status="completed", interrupted_at=None, completed_steps=["focus", "type", "search"],
        steps=[{"name": "focus", "operation": "execute_recognition_plan", "status": "returned",
                "action_executed": True, "receipt": deepcopy(result)}])
    write_json_snapshot(receipt, response)


@pytest.mark.parametrize("kind", ["single", "double", "async_single", "async_double", "input", "async_input"])
def test_available_originals_are_read_only_text_free_and_match_authoring_pin(original, monkeypatch, kind):
    session, library, receipt, response, _, request = original
    if "double" in kind:
        _double_source(original, _native_double_click_result(monkeypatch))
    if "input" in kind:
        make_input(original)
    if kind.startswith("async"):
        make_async(original)
    before = files(session.parent)
    rows = list_runtime_sources(session.parent, session.name)
    row = read_runtime_source(session.parent, session.name, "input-one")
    assert rows == {"session_id": session.name, "sources": [row]}
    assert row["status"] == "available" and row["execution_request_id"] == "input-one"
    assert row["kind"] == ("input_sequence" if "input" in kind else "click")
    assert row["parameter_required"] is ("input" in kind)
    if "input" not in kind:
        assert row["click_kind"] == ("double" if "double" in kind else "single")
    assert set(row) <= {"execution_request_id", "status", "source_fingerprint", "kind", "click_kind", "label",
        "application", "window_identity", "before", "after", "parameter_required", "modified_at", "completed_at"}
    for view in ("before", "after"):
        assert set(row[view]) == {"image_path", "sha256", "width", "height"}
        assert Path(row[view]["image_path"]).is_absolute()
        assert (row[view]["width"], row[view]["height"]) == (80, 60)
    assert "PRIVATE-RUNTIME-TEXT-123" not in json.dumps(rows)
    assert files(session.parent) == before and not library.exists()
    assert not (session / "commands").exists()
    candidate = propose_step(session, library, request, expected_source_fingerprint=row["source_fingerprint"])
    assert candidate["source"]["source_fingerprint"] == row["source_fingerprint"]
    assert "PRIVATE-RUNTIME-TEXT-123" not in json.dumps(candidate)


def test_session_listing_uses_direct_confined_history_and_writes_nothing(original, tmp_path):
    session, library, receipt, _, _, _ = original
    (tmp_path / "not-a-session").mkdir()
    (tmp_path / "other" / "session-nested").mkdir(parents=True)
    empty = tmp_path / "session-empty"
    empty.mkdir()
    before = files(tmp_path)
    rows = list_runtime_sessions(tmp_path)
    assert {row["session_id"] for row in rows} == {session.name, empty.name}
    assert next(row for row in rows if row["session_id"] == session.name)["request_count"] == 1
    assert all(set(row) == {"session_id", "request_count", "modified_at"} for row in rows)
    assert files(tmp_path) == before and not library.exists()
    assert list_runtime_sessions(tmp_path / "missing") == []


@pytest.mark.parametrize("change", ["failed", "pending", "unknown", "wrong_operation", "partial_input",
    "missing_after", "changed_image", "foreign_image", "wrong_window", "bad_native", "malformed_json"])
def test_failed_partial_unsupported_and_changed_sources_are_unavailable_without_assets(original, tmp_path, change):
    session, library, receipt, response, _, _ = original
    if change == "failed": response["status"] = "failed"
    elif change == "pending": response["status"] = "pending"
    elif change == "unknown":
        response["result"]["response"]["data"]["result"]["execution_path"]["action_executed"] = None
    elif change == "wrong_operation": response["command"]["operation"] = "press_key"
    elif change == "partial_input":
        make_input(original)
        response["result"]["interrupted_at"] = "search"
    elif change == "missing_after": (session / "captures" / "after.png").unlink()
    elif change == "changed_image": (session / "captures" / "before.png").write_bytes(b"changed PNG")
    elif change == "foreign_image":
        outside = tmp_path / "foreign.png"
        outside.write_bytes((session / "captures" / "before.png").read_bytes())
        response["result"]["capture"]["image_path"] = str(outside)
    elif change == "wrong_window": response["result"]["observation"]["capture"]["window_identity"]["handle"] = 99
    elif change == "bad_native": response["result"]["target_identity"] = {"status": "unavailable"}
    write_json_snapshot(receipt, response)
    if change == "malformed_json": receipt.write_text('{"PRIVATE-RUNTIME-TEXT-123"', encoding="utf-8")
    before = files(tmp_path)
    row = list_runtime_sources(tmp_path, session.name)["sources"][0]
    assert row["status"] == "unavailable" and row["reason"]
    assert set(row) == {"execution_request_id", "status", "reason", "modified_at"}
    assert "PRIVATE-RUNTIME-TEXT-123" not in json.dumps(row)
    with pytest.raises(ValueError, match="runtime_source_unavailable"):
        read_runtime_source(tmp_path, session.name, "input-one")
    assert files(tmp_path) == before and not library.exists()


@pytest.mark.parametrize("status", ["running", "failed", "cancelled", "missing"])
def test_async_terminal_must_be_original_complete_success(original, status):
    session, library, _, _, _, _ = original
    path, _ = make_async(original, status=status)
    if status == "missing": path.unlink()
    row = list_runtime_sources(session.parent, session.name)["sources"][0]
    assert row["status"] == "unavailable"
    if status in {"running", "missing"}: assert row["reason"] == "awaiting_execution_result"
    assert not library.exists()


@pytest.mark.parametrize("session_id", ["../session-current", "session-current/..", "session-current\\..", "other", "session-", "C:\\session-current"])
def test_session_path_traversal_and_non_session_names_are_rejected(original, session_id):
    with pytest.raises(ValueError, match="runtime_session_invalid"):
        list_runtime_sources(original[0].parent, session_id)


@pytest.mark.parametrize("request_id", ["../input-one", "input-one/..", "input-one\\..", "C:\\input-one", ""])
def test_request_path_traversal_is_rejected_before_reading(original, request_id):
    with pytest.raises(ValueError, match="runtime_request_invalid"):
        read_runtime_source(original[0].parent, original[0].name, request_id)


@pytest.mark.parametrize("change", ["receipt", "terminal", "action", "window", "before", "after"])
def test_selected_source_fingerprint_cannot_be_reused_for_a_different_valid_original(original, change):
    session, library, receipt, response, _, request = original
    terminal_path, terminal = make_async(original)
    row = read_runtime_source(session.parent, session.name, "input-one")
    if change == "receipt": response["command_wall_ms"] = 123.0
    elif change == "terminal": terminal["command_wall_ms"] = 456.0
    elif change == "action": response["command"]["request"]["goal"] = "Different original action"
    elif change == "window":
        for frame in (terminal["result"]["capture"], terminal["result"]["observation"]["capture"]):
            frame["window_identity"]["process_create_time"] = 88.0
    else:
        from PIL import Image
        frame = terminal["result"]["capture"] if change == "before" else terminal["result"]["observation"]["capture"]
        path = Path(frame["image_path"])
        with Image.open(path) as image:
            image.putpixel((0, 0), (1, 2, 3))
            image.save(path)
        frame["sha256"] = sha256(path.read_bytes()).hexdigest()
    write_json_snapshot(receipt, response)
    write_json_snapshot(terminal_path, terminal)
    changed = read_runtime_source(session.parent, session.name, "input-one")
    assert changed["source_fingerprint"] != row["source_fingerprint"]
    with pytest.raises(ValueError, match="runtime_source_changed"):
        read_runtime_source(session.parent, session.name, "input-one", row["source_fingerprint"])
    with pytest.raises(ValueError, match="runtime_source_changed"):
        propose_step(session, library, request, expected_source_fingerprint=row["source_fingerprint"])
    assert not library.exists()


def test_inspection_rejects_terminal_changing_during_projection_without_writing(original, monkeypatch):
    session, library, _, _, _, _ = original
    path, terminal = make_async(original)
    project = authoring.project_receipt
    def changing(*args, **kwargs):
        event = project(*args, **kwargs)
        write_json_snapshot(path, {**terminal, "command_wall_ms": 100})
        return event
    monkeypatch.setattr(authoring, "project_receipt", changing)
    with pytest.raises(ValueError, match="original_receipt_changed"):
        inspect_runtime_step(session, "input-one")
    assert not library.exists()


def test_identical_receipt_bytes_for_another_request_cannot_borrow_the_selected_pin(original):
    session, library, receipt, _, _, _ = original
    (receipt.parent / "other-request.json").write_bytes(receipt.read_bytes())
    chosen = read_runtime_source(session.parent, session.name, "input-one")
    other = read_runtime_source(session.parent, session.name, "other-request")
    assert other["source_fingerprint"] != chosen["source_fingerprint"]
    with pytest.raises(ValueError, match="runtime_source_changed"):
        read_runtime_source(session.parent, session.name, "other-request", chosen["source_fingerprint"])
    assert not library.exists()


def test_display_order_uses_recorded_completion_then_modified_time_not_random_ids(original):
    session, _, receipt, response, _, _ = original
    response["finished_at"] = "2026-11-16T00:00:01+00:00"
    write_json_snapshot(receipt, response)
    earlier = session / "responses" / "z-earlier.json"
    later = session / "responses" / "a-later.json"
    write_json_snapshot(earlier, {**response, "finished_at": "2026-11-16T00:00:00+00:00"})
    fallback = deepcopy(response)
    fallback.pop("finished_at")
    write_json_snapshot(later, fallback)
    os.utime(later, (1794787202, 1794787202))
    rows = list_runtime_sources(session.parent, session.name)["sources"]
    assert [r["execution_request_id"] for r in rows] == ["z-earlier", "input-one", "a-later"]
    assert rows[0]["completed_at"] == "2026-11-16T00:00:00+00:00"
    assert "completed_at" not in rows[-1] and rows[-1]["modified_at"]


@pytest.mark.parametrize("location", ["session", "responses", "receipt", "frame", "terminal"])
def test_resolved_path_escape_does_not_import_or_expose_foreign_source(original, tmp_path, monkeypatch, location):
    session, library, receipt, response, _, _ = original
    outside = tmp_path.parent / (tmp_path.name + "-outside")
    outside.mkdir(exist_ok=True)
    link, target, directory = None, None, False
    if location == "session": link, target, directory = tmp_path / "session-escape", outside, True
    elif location == "responses":
        receipt.unlink(); receipt.parent.rmdir()
        link, target, directory = receipt.parent, outside, True
    elif location == "receipt":
        receipt.rename(outside / receipt.name)
        link, target = receipt, outside / receipt.name
    elif location == "frame":
        link = session / "captures" / "before.png"
        target = outside / "before.png"
        link.rename(target)
    else:
        terminal, _ = make_async(original)
        target = outside / "terminal.json"
        terminal.rename(target)
        link = terminal
    try:
        link.symlink_to(target, target_is_directory=directory)
    except OSError:
        if directory and os.name == "nt":
            # A real directory junction does not require symlink privilege.
            import _winapi
            _winapi.CreateJunction(str(target), str(link))
        else:
            # File links require privileges on Windows. This fallback is a
            # canonical-resolution unit test, not a real file-symlink test.
            link.write_bytes(target.read_bytes())
            resolve = Path.resolve
            def redirected(path, *args, **kwargs):
                return resolve(target, *args, **kwargs) if path == link else resolve(path, *args, **kwargs)
            monkeypatch.setattr(Path, "resolve", redirected)
    if location in {"session", "responses"}:
        with pytest.raises(ValueError): list_runtime_sources(tmp_path, "session-escape" if location == "session" else session.name)
    else:
        row = list_runtime_sources(tmp_path, session.name)["sources"][0]
        assert row["status"] == "unavailable"
    assert not library.exists()


@pytest.mark.parametrize("asynchronous", [False, True])
@pytest.mark.parametrize("proof", ["missing", "late"])
def test_unverified_double_is_listed_unavailable_and_cannot_be_read_as_a_teaching_source(original, monkeypatch, asynchronous, proof):
    raw = None if proof == "missing" else _native_double_click_result(monkeypatch, interval_ms=650)
    _double_source(original, raw, asynchronous=asynchronous)
    session, library, _, _, _, _ = original
    before = files(session.parent)
    row = list_runtime_sources(session.parent, session.name)["sources"][0]
    assert row["status"] == "unavailable"
    assert row["reason"] == "function_memory_original_double_click_unverified"
    with pytest.raises(ValueError, match="runtime_source_unavailable:function_memory_original_double_click_unverified"):
        read_runtime_source(session.parent, session.name, "input-one")
    assert files(session.parent) == before and not library.exists()
    assert not (session / "commands").exists()
