"""Historical automatic cards keep their source even without a live session."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from app.core.json_snapshot import read_json_snapshot, write_json_snapshot
from app.function_memory import automatic_step, invocation_admission
from app.function_memory.service import FunctionMemoryService
from app.learning_memory.workspace import MemoryWorkspace
from tests.test_automatic_standalone_step import recorded, standalone


WORKFLOW_TICKET = "trial-exec-" + "7" * 32
TARGET = {"handle": 11, "process_id": 22, "process_create_time": 33.0}


def prepare(state, entry):
    service = FunctionMemoryService(SimpleNamespace(data_root=state.session.parent, session=state.session))
    return service.handle({"action": "prepare", "memory_id": entry["memory_id"],
        "revision_sha256": entry["revision_sha256"], "application": entry["definition"]["application"],
        "mode": "reuse" if entry["status"] == "enabled" else "trial", "inputs": {},
        "current_task": {"goal": "Open tools", "business_checks": ["Current record selected"]},
        "start_request_id": "memory-intent-record-tools"})


@pytest.mark.parametrize("enabled", [False, True])
def test_historical_workflow_cards_stay_readable_but_cannot_teach_prepare_or_dispatch(standalone, monkeypatch, enabled):
    state = standalone
    # Simulate an old host which had no distinction between standalone and
    # workflow execution IDs. Keep the real catalog, archives and trial proof.
    with monkeypatch.context() as old:
        old.setattr(automatic_step, "_workflow_execution", lambda _request_id: False)
        original = state.run(WORKFLOW_TICKET)
        assert original["status"] == "learned"
        if enabled:
            assert state.run("old-trial")["status"] == "enabled"
        entry = state.catalog.get(original["memory_id"])
        pending = prepare(state, entry)
    originals = {file: file.read_bytes() for file in state.root.rglob("*") if file.is_file()}
    card, = state.catalog.discover()["cards"]
    assert card["eligibility"] == {"automatic_prepare": False, "trial": False, "reuse": False}
    assert card["recommended_mode"] is None and state.command["request"]["goal"] not in str(card)
    assert state.catalog.get(entry["memory_id"])["definition"]["title"] == state.command["request"]["goal"]
    with pytest.raises(ValueError, match="automatic_prepare_unavailable"):
        prepare(state, entry)
    backend = SimpleNamespace(session=state.session, function_memory_library_root=state.root)
    monkeypatch.setattr(invocation_admission, "_actual_application", lambda _target: pytest.fail("unexpected OS read"))
    call = pending["start_call"]
    with pytest.raises(ValueError, match="invocation_revision_unavailable"):
        invocation_admission.validate_prepared_start(backend, call["request_id"], call["command"]["request"], lambda: TARGET)
    if enabled:
        with pytest.raises(ValueError, match="standalone_binding_invalid"):
            automatic_step.validate_standalone_trial(state.root, entry, state.session, "old-trial")
    assert state.run("ordinary")["status"] == "needs_review"
    assert "memory_target" not in state.calls[-1] and state.catalog.get(entry["memory_id"]) == entry
    assert all(path.read_bytes() == raw for path, raw in originals.items())


@pytest.mark.parametrize("damage", [None, "recipe", "source"])
def test_discovery_reads_only_digest_pinned_metadata_without_workspace_reentry(standalone, monkeypatch, damage):
    state = standalone
    learned = state.run("trial-exec-public-call")
    entry = state.catalog.get(learned["memory_id"])
    reference = entry["definition"]["plan"]["steps"][0]["action"]["target_memory"]
    root = state.root / "desktop-review"
    recipe_path = root / "target-recipes" / (reference["recipe_id"] + ".json")
    recipe = read_json_snapshot(recipe_path)
    pinned = root / "interface-contents" / recipe["interface_id"] / "revisions" / (
        recipe["evidence_refs"][0]["content_sha256"] + ".json")
    if damage == "recipe":
        recipe["scope"]["application"]["executable_name"] = "another.exe"
        write_json_snapshot(recipe_path, recipe)
    if damage == "source":
        content = read_json_snapshot(pinned)
        content["source"]["event_id"] = "other-ordinary"
        write_json_snapshot(pinned, content)
    from app.learning_memory import target_recipe
    read = target_recipe.read_artifact_bytes
    reads = []

    def collect(path):
        reads.append(path)
        return read(path)

    monkeypatch.setattr(target_recipe, "read_artifact_bytes", collect)
    with MemoryWorkspace(state.root):
        card, = state.catalog.discover()["cards"]
        assert reads == ([recipe_path] if damage == "recipe" else [recipe_path, pinned])
        assert card["eligibility"]["automatic_prepare"] is (damage is None)
        if damage is None:
            assert prepare(state, entry)["status"] == "prepared"
            assert automatic_step.automatic_step_candidate(state.co, TARGET, state.command) == entry
        else:
            assert automatic_step.automatic_step_candidate(state.co, TARGET, state.command) is None
            with pytest.raises(ValueError, match="automatic_prepare_unavailable"):
                prepare(state, entry)


def test_manual_revision_with_the_same_memory_id_uses_its_own_review(standalone, monkeypatch):
    state = standalone
    with monkeypatch.context() as old:
        old.setattr(automatic_step, "_workflow_execution", lambda _request_id: False)
        learned = state.run(WORKFLOW_TICKET)
    entry = state.catalog.get(learned["memory_id"])
    revised = deepcopy(entry["definition"])
    revised["title"] = "Manually checked tools"
    draft = state.catalog.save(revised, parent_revision_sha256=entry["revision_sha256"])
    reviewed = state.catalog.review(draft["memory_id"], draft["revision_sha256"],
        reviewer_kind="user", reviewer_id="operator", reason="Reviewed the fixed action independently.")
    assert prepare(state, reviewed)["status"] == "prepared"
    assert automatic_step.automatic_step_candidate(state.co, TARGET, state.command) is None
