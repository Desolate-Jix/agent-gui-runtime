"""Independent controller regressions; every runtime session below is fake."""
from copy import deepcopy

import pytest

from app.function_memory.studio import FunctionStudio
from app.function_memory.draft import propose_sequence
from tests.test_function_memory_authoring import original
from tests.test_function_memory_draft import sequence_request
from tests.test_function_memory_image_editor import _save_original


@pytest.fixture
def studio_memory(original, tmp_path):
    original = (original[0], tmp_path / "memory-library", *original[2:])
    catalog, entry, _candidate = _save_original(original)
    studio = FunctionStudio(tmp_path, tmp_path)
    return studio, catalog, entry, original[0]


def open_entry(studio, entry):
    return studio.action({"action": "open_memory", "memory_id": entry["memory_id"],
                          "revision_sha256": entry["revision_sha256"]})


def second_memory(catalog, entry, *, reviewed=False):
    definition = deepcopy(entry["definition"])
    definition.update(memory_id="second-record", title="A different fixed function")
    second = catalog.save(definition)
    if reviewed:
        second = catalog.review(second["memory_id"], second["revision_sha256"],
            reviewer_kind="user", reviewer_id="fixture", reason="Reviewed fixture B")
    return second


def test_saving_opened_memory_preserves_independent_final_completion(studio_memory):
    studio, catalog, entry, _session = studio_memory
    definition = deepcopy(entry["definition"])
    independent = {"step_id": definition["plan"]["steps"][-1]["step_id"],
        "verification": {"kind": "agent_judgment", "decision_condition":
            "The selected record number and requested account both match the current task."}}
    definition["plan"]["completion"] = independent
    current = catalog.save(definition, parent_revision_sha256=entry["revision_sha256"])
    state = open_entry(studio, current)
    studio.action({"action": "save_draft", "draft_id": state["draft"]["draft_id"],
                   "draft_edit_token": state["draft"]["draft_edit_token"],
                   "revision_sha256": state["draft"]["revision_sha256"]})
    assert studio.entry["definition"]["plan"]["completion"] == independent
    assert catalog.get(current["memory_id"], current["revision_sha256"])["definition"] == definition


def test_stale_user_review_does_not_review_a_different_opened_memory(studio_memory):
    studio, catalog, first, _session = studio_memory
    second = second_memory(catalog, first)
    shown_to_user = open_entry(studio, first)["draft"]
    open_entry(studio, second)  # Another browser tab changed the shared controller.
    with pytest.raises(ValueError):
        studio.action({"action": "review_draft", "draft_id": shown_to_user["draft_id"],
                       "draft_edit_token": shown_to_user["draft_edit_token"],
                       "revision_sha256": shown_to_user["revision_sha256"]})
    assert catalog.get(second["memory_id"], second["revision_sha256"])["review"] is None


class FakeSession:
    allow_local_input = True

    def __init__(self, data_root, session):
        self.data_root, self.session = data_root, session
        self.commands = []

    def status(self):
        return {"phase": "ready", "host_alive": True, "target": {"handle": 11, "process_id": 22,
                                               "process_create_time": 33.0}}

    def submit(self, request_id, command):
        self.commands.append((request_id, command))
        return {"status": "pending"}

    def result(self, request_id):
        return {"status": "pending"}


def test_stale_trial_never_submits_the_newly_opened_function(studio_memory):
    studio, catalog, first, session_dir = studio_memory
    second = second_memory(catalog, first, reviewed=True)
    shown_to_user = open_entry(studio, first)["draft"]
    open_entry(studio, second)
    fake = FakeSession(studio.data_root, session_dir)
    studio.session = fake
    with pytest.raises(ValueError):
        studio.action({"action": "trial", "draft_id": shown_to_user["draft_id"],
                       "draft_edit_token": shown_to_user["draft_edit_token"],
            "revision_sha256": shown_to_user["revision_sha256"], "inputs": {},
            "prepared_context": {"selection_summary": "Task data prepared for function A"}})
    assert fake.commands == []


def test_valid_existing_memory_id_case_does_not_replace_or_invalidate_function_contract(studio_memory):
    studio, catalog, original_entry, _session = studio_memory
    definition = deepcopy(original_entry["definition"])
    definition["memory_id"] = "OpenRecord"
    entry = catalog.save(definition)
    shown = open_entry(studio, entry)["draft"]
    studio.action({"action": "save_draft", "draft_id": shown["draft_id"],
                   "draft_edit_token": shown["draft_edit_token"],
                   "revision_sha256": shown["revision_sha256"]})
    assert studio.entry["definition"]["function_contract"]["function_id"] == definition["function_contract"]["function_id"]


@pytest.mark.parametrize("action,requested_run,requested_wait", [
    ("cancel", "run-a", "wait-a"), ("continue", "run-a", "wait-a"),
    ("continue", "run-b", "wait-a")])
def test_stale_run_controls_never_operate_on_a_different_current_run(studio_memory, action, requested_run, requested_wait):
    studio, _catalog, _entry, session_dir = studio_memory
    class RunningSession(FakeSession):
        def status(self):
            return {**super().status(), "task_plan_run": {"run_id": "run-b", "status": "running",
                "caller_controls": {"continue": {"request": {"action": "continue",
                    "run_id": "run-b", "wait_id": "wait-b"}}}}}
    fake = RunningSession(studio.data_root, session_dir)
    studio.session = fake
    with pytest.raises(ValueError):
        studio.action({"action": action, "run_id": requested_run, "wait_id": requested_wait})
    assert fake.commands == []


def test_multistep_preview_save_reopen_and_restore_use_archives_without_desktop(original, tmp_path):
    library = tmp_path / "memory-library"
    original = (original[0], library, *original[2:])
    studio = FunctionStudio(tmp_path, tmp_path)
    candidate = propose_sequence(original[0], library, sequence_request(original, count=2))
    entry = studio.catalog.save(candidate["definition"])
    shown = open_entry(studio, entry)["draft"]
    binding = {key: shown[key] for key in ("draft_id", "revision_sha256", "draft_edit_token")}
    for step in shown["steps"]:
        state = studio.action({"action": "preview_step", **binding, "step_id": step["step_id"]})
        preview = next(row for row in state["draft"]["steps"] if row["step_id"] == step["step_id"])["preview"]
        assert preview["target_resolution"]["status"] == "matched"
        assert preview["live_trial"] is False and preview["can_authorize_input"] is False
    rows = [{"step_id": row["step_id"], "label": "Stable step " + str(index),
             "boxes": row["boxes"], "parameter_name": None} for index, row in enumerate(shown["steps"])]
    updated = studio.action({"action": "update_draft", **binding, "title": "Two stable steps",
        "goal": shown["goal"], "agent_prepares": shown["agent_prepares"],
        "business_checklist": shown["business_checklist"], "steps": rows})
    binding["draft_edit_token"] = updated["draft"]["draft_edit_token"]
    saved = studio.action({"action": "save_draft", **binding})["draft"]
    assert saved["dirty"] is False and len(saved["steps"]) == 2
    assert [row["label"] for row in saved["steps"]] == ["Stable step 0", "Stable step 1"]
    for directory in (original[0] / "captures", original[0] / "responses"):
        for path in directory.iterdir():
            path.unlink()  # Disposable fixture originals, never workspace data.
    restored = FunctionStudio(tmp_path, tmp_path)
    recovered = restored.state()["draft"]
    assert recovered == saved
    for row in recovered["steps"]:
        assert restored.image_bytes(row["before"]["url"].rsplit("/", 1)[-1]).startswith(b"\x89PNG")
    re_saved = restored.action({"action": "save_draft", "draft_id": recovered["draft_id"],
                               "draft_edit_token": recovered["draft_edit_token"],
                               "revision_sha256": recovered["revision_sha256"]})["draft"]
    assert re_saved["revision_sha256"] == recovered["revision_sha256"]
    assert not (original[0] / "commands").exists()
