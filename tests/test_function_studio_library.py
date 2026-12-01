"""Revision selection in the learning UI; fake input session, real catalog."""
from copy import deepcopy

import pytest

from tests.test_function_memory_authoring import original
from tests.test_function_studio_review import FakeSession, open_entry, studio_memory


def saved_versions(studio_memory):
    studio, catalog, first, session_dir = studio_memory
    first = catalog.review(first["memory_id"], first["revision_sha256"],
        reviewer_kind="user", reviewer_id="fixture", reason="Review archived function.")
    trial = catalog.compile(first["memory_id"], first["revision_sha256"], {},
        prepared_context={"selection_summary": "Offline fixture selection."})
    first = catalog.enable(first["memory_id"], first["revision_sha256"],
        validation_run_id="offline-library-trial", validate_run=lambda _: trial)
    edited = deepcopy(first["definition"])
    edited["title"] = "New draft of the same function"
    second = catalog.save(edited, parent_revision_sha256=first["revision_sha256"])
    return studio, catalog, first, second, session_dir


def test_library_keeps_enabled_revision_selectable_after_saving_new_draft(studio_memory):
    studio, catalog, first, second, _ = saved_versions(studio_memory)
    before = {p: p.read_bytes() for p in catalog.root.rglob("*") if p.is_file()}
    memories = studio.state()["memories"]
    assert len(memories) == 1
    row = memories[0]
    assert row["revision_sha256"] == second["revision_sha256"]
    assert row["status"] == "draft"
    assert row["enabled_revision_sha256"] == first["revision_sha256"]
    assert [(r["revision_sha256"], r["status"]) for r in row["revisions"]] == [
        (second["revision_sha256"], "draft"), (first["revision_sha256"], "enabled")]
    assert row["revisions"][1]["title"] == first["definition"]["title"]
    assert all(r["enabled_revision_sha256"] == first["revision_sha256"] for r in row["revisions"])
    assert studio.state()["memories"] == memories
    assert {p: p.read_bytes() for p in catalog.root.rglob("*") if p.is_file()} == before


def test_opening_enabled_revision_submits_that_revision_not_latest_draft(studio_memory):
    studio, catalog, first, second, session_dir = saved_versions(studio_memory)
    studio.session = fake = FakeSession(studio.data_root, session_dir)
    selected = next(r for r in studio.state()["memories"][0]["revisions"] if r["status"] == "enabled")
    state = open_entry(studio, selected)
    assert state["draft"]["revision_sha256"] == first["revision_sha256"]
    assert state["revision_read_only"] is True
    assert "最新保存" in state["revision_message"]
    assert "preview_step" in state["actions"]
    assert not {"save_draft", "update_draft", "import_runtime_steps", "start_recording", "begin_retake"} & set(state["actions"])
    assert "reuse" in state["actions"]
    studio.action({"action": "reuse", "draft_id": state["draft"]["draft_id"],
        "draft_edit_token": state["draft"]["draft_edit_token"],
        "revision_sha256": state["draft"]["revision_sha256"], "inputs": {},
        "prepared_context": {"selection_summary": "Different data for this invocation."}})
    assert len(fake.commands) == 1
    plan = fake.commands[0][1]["request"]["plan"]
    assert plan["function_memory"]["revision_sha256"] == first["revision_sha256"]
    assert plan["function_memory"]["mode"] == "reuse"
    assert plan["function_memory"]["prepared_context"] == {"selection_summary": "Different data for this invocation."}
    assert catalog.get(first["memory_id"])["revision_sha256"] == second["revision_sha256"]


def test_opening_new_draft_does_not_inherit_old_revision_activation(studio_memory):
    studio, _catalog, _first, second, session_dir = saved_versions(studio_memory)
    studio.session = fake = FakeSession(studio.data_root, session_dir)
    state = open_entry(studio, second)
    assert state["revision_read_only"] is False
    assert "save_draft" in state["actions"] and "update_draft" in state["actions"]
    assert "review_draft" in state["actions"]
    assert "reuse" not in state["actions"] and "trial" not in state["actions"]
    with pytest.raises(ValueError):
        studio.action({"action": "reuse", "draft_id": state["draft"]["draft_id"],
            "draft_edit_token": state["draft"]["draft_edit_token"],
            "revision_sha256": state["draft"]["revision_sha256"], "inputs": {},
            "prepared_context": {"selection_summary": "Current data."}})
    assert fake.commands == []


def test_external_activation_refreshes_open_revision_status_without_switching_draft(studio_memory):
    studio, catalog, first, second, session_dir = saved_versions(studio_memory)
    studio.session = FakeSession(studio.data_root, session_dir)
    opened = open_entry(studio, first)
    assert "reuse" in opened["actions"]
    second = catalog.review(second["memory_id"], second["revision_sha256"],
        reviewer_kind="user", reviewer_id="fixture", reason="Review from another client.")
    trial = catalog.compile(second["memory_id"], second["revision_sha256"], {},
        prepared_context={"selection_summary": "Current fixture data."})
    catalog.enable(second["memory_id"], second["revision_sha256"],
        validation_run_id="offline-external-trial", validate_run=lambda _: trial)
    refreshed = studio.state()
    assert refreshed["draft"]["draft_id"] == opened["draft"]["draft_id"]
    assert refreshed["draft"]["revision_sha256"] == first["revision_sha256"]
    assert "reuse" not in refreshed["actions"]
    assert studio.entry["status"] == "reviewed"


def test_history_edit_request_is_rejected_before_assets_or_revision_change(studio_memory):
    studio, catalog, first, second, _ = saved_versions(studio_memory)
    opened = open_entry(studio, first)
    before = {p: p.read_bytes() for p in studio.library_root.rglob("*") if p.is_file()}
    with pytest.raises(ValueError, match="当前状态"):
        studio.action({"action": "save_draft", "draft_id": opened["draft"]["draft_id"],
            "draft_edit_token": opened["draft"]["draft_edit_token"],
            "revision_sha256": first["revision_sha256"]})
    assert {p: p.read_bytes() for p in studio.library_root.rglob("*") if p.is_file()} == before
    assert catalog.get(first["memory_id"])["revision_sha256"] == second["revision_sha256"]


def test_new_activation_updates_choices_without_reactivating_previous_revision(studio_memory):
    studio, catalog, first, second, session_dir = saved_versions(studio_memory)
    second = catalog.review(second["memory_id"], second["revision_sha256"],
        reviewer_kind="user", reviewer_id="fixture", reason="Review next revision.")
    trial = catalog.compile(second["memory_id"], second["revision_sha256"], {},
        prepared_context={"selection_summary": "Second fixture selection."})
    catalog.enable(second["memory_id"], second["revision_sha256"],
        validation_run_id="offline-library-trial-2", validate_run=lambda _: trial)
    revisions = studio.state()["memories"][0]["revisions"]
    assert [r["status"] for r in revisions] == ["enabled", "reviewed"]
    assert len({r["revision_sha256"] for r in revisions}) == 2
    studio.session = fake = FakeSession(studio.data_root, session_dir)
    state = open_entry(studio, first)
    assert "reuse" not in state["actions"] and "trial" in state["actions"]
    assert fake.commands == []
