"""Selection edits preserve captured teaching rules through maintained services."""
from copy import deepcopy

import pytest

from app.learning_memory.workflow_target_editor_service import propose_target_edit
from app.learning_memory.workspace import MemoryWorkspace
from tests.helpers.memory_evidence import observation_scene, repeated_state, _compile
from tests.test_workflow_target_editor_service import _FullControls


@pytest.fixture
def selection_program(tmp_path):
    scene = observation_scene.__wrapped__(tmp_path)
    snapshot = scene[2]["uia"]["snapshot"]
    snapshot.update(provider="windows_uia", provider_tree_valid=True)
    for index, control in enumerate(snapshot["controls"]):
        control.update(control_id=f"original-{index}", ancestor_control_ids=[])
    snapshot["controls"].extend([
        {"control_id": "list", "ancestor_control_ids": [], "name": "Results", "control_type": "List",
         "bbox": {"x": 80, "y": 20, "w": 75, "h": 75}, "visible": True, "enabled": True},
        {"control_id": "row", "ancestor_control_ids": ["list"], "name": "Alpha", "control_type": "ListItem",
         "bbox": {"x": 82, "y": 25, "w": 70, "h": 45}, "visible": True, "enabled": True},
        {"control_id": "edit", "ancestor_control_ids": ["list", "row"], "name": "Alpha", "control_type": "Edit",
         "bbox": {"x": 85, "y": 28, "w": 30, "h": 10}, "visible": True, "enabled": True},
    ])
    snapshot["controls"] = _FullControls(snapshot["controls"])
    store, root, started, _, _ = repeated_state.__wrapped__(scene)
    draft = _compile(store, started)
    return store, root, draft


def _save(library, draft, definition, request_id, *, target_recipes=None):
    current = library.load_workflow_program(draft["workflow_id"])
    return library.save_workflow_program(draft["workflow_id"], current["content_sha256"],
        definition, request_id, target_recipes=target_recipes)


def _row_rule():
    return {"kind": "visible_row", "container": {"name": "Results", "control_type": "List"},
            "row": {"control_type": "ListItem"},
            "properties": [{"property": "title", "source": "row", "control_type": "ListItem", "read": "name"}],
            "constraints": [{"property": "title", "operator": "eq",
                             "value": {"source": "constant", "value": "Alpha"}}],
            "action": {"source": "row_name", "control_type": "Edit"}}


@pytest.mark.parametrize("combined", [False, True])
def test_selection_edit_requires_matching_recipe_and_preserves_reviewed_reopen(selection_program, combined):
    store, root, draft = selection_program
    original, other = draft["proposed_target_recipes"]
    action = {"kind": "click", "goal": "Select Alpha"}
    if combined:
        action["selection_intent"] = "ensure_selected"
    with MemoryWorkspace(root) as library:
        first = propose_target_edit(library, original["reference"], action, [_row_rule()],
                                    proposed_recipe=original["recipe"])
        assert first["preview"]["status"] == "matched"
        definition = deepcopy(draft["definition"])
        definition["steps"][0].update(provenance="editorial", review_status="pending",
            action={**action, "target_memory": first["reference"]})
        baseline = _save(library, draft, definition, "row-target",
                         target_recipes=[first["recipe"], other["recipe"]])
        teaching_recipe = first["recipe"]["editorial"]["context_recipe"]
        selected = {**action, "selection_intent": "ensure_selected"}
        pending = deepcopy(baseline["definition"])
        pending["steps"][0]["action"]["selection_intent"] = "ensure_selected"
        if not combined:
            with pytest.raises(ValueError, match="selection_row_name_reference_required"):
                _save(library, draft, pending, "intent-with-old-rule")
            assert library.load_workflow_program(draft["workflow_id"]) == baseline
        edited = propose_target_edit(library, first["reference"], selected, [_row_rule()],
                                     proposed_recipe=first["recipe"])
        assert edited["preview"]["status"] == "matched"
        assert edited["recipe"]["editorial"]["context_recipe"] == teaching_recipe
        assert teaching_recipe["contract_version"] == "target_recipe.v2"
        assert edited["recipe"]["action_semantics_sha256"] != teaching_recipe["action_semantics_sha256"]
        if not combined:
            assert edited["reference"] != first["reference"]
        pending["steps"][0]["action"]["target_memory"] = edited["reference"]
        revised = _save(library, draft, pending, "apply-selection",
                        target_recipes=[edited["recipe"]])
        if not combined:
            assert revised["program_id"] != baseline["program_id"]
        assert revised["definition"]["steps"][0]["review_status"] == "pending"
        reviewed = deepcopy(revised["definition"])
        reviewed["steps"][0]["review_status"] = "reviewed"
        saved = _save(library, draft, reviewed, "review-selection")
        assert library.load_workflow_program(baseline["workflow_id"], baseline["program_id"]) == baseline
    with MemoryWorkspace(root) as library:
        assert library.load_workflow_program(saved["workflow_id"]) == saved
        reopened = saved["definition"]["steps"][0]["action"]
        assert reopened["selection_intent"] == "ensure_selected"
        assert saved["definition"]["steps"][0]["review_status"] == "reviewed"
        invalid = deepcopy(saved["definition"])
        invalid["steps"][0]["action"]["click_kind"] = "double"
        with pytest.raises(ValueError, match="selection"):
            _save(library, draft, invalid, "invalid-double-selection")
        assert library.load_workflow_program(saved["workflow_id"]) == saved
    assert not list((store.session / "commands").glob("*.json"))


def test_ordinary_control_rejects_selection_intent_without_saving(selection_program):
    store, root, draft = selection_program
    original, other = draft["proposed_target_recipes"]
    action = {"kind": "click", "goal": "Select ordinary control"}
    strategies = [{"kind": "uia", "name": "Search", "control_type": "Button"}]
    with MemoryWorkspace(root) as library:
        edit = propose_target_edit(library, original["reference"], action, strategies,
                                   proposed_recipe=original["recipe"])
        assert edit["preview"]["status"] == "matched"
        definition = deepcopy(draft["definition"])
        definition["steps"][0].update(provenance="editorial", review_status="pending",
            action={**action, "target_memory": edit["reference"]})
        baseline = _save(library, draft, definition, "ordinary-target",
                         target_recipes=[edit["recipe"], other["recipe"]])
        assert all("selection_intent" not in step["action"] for step in baseline["definition"]["steps"])
        with pytest.raises(ValueError, match="selection_row_name_rule_required"):
            propose_target_edit(library, edit["reference"],
                {**action, "selection_intent": "ensure_selected"}, strategies, proposed_recipe=edit["recipe"])
        assert library.load_workflow_program(baseline["workflow_id"]) == baseline
    assert not list((store.session / "commands").glob("*.json"))
