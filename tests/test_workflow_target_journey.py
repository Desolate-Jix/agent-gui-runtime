"""Target preview, revision save and reopen use archived evidence without UI."""
from copy import deepcopy

import pytest

from app.learning_memory.target_resolution import resolve_target_recipe
from app.learning_memory.workspace import MemoryWorkspace
from tests.helpers.learning_draft import read_learning, ready_learning, save_learning_draft
from tests.helpers.memory_evidence import repeated_state, observation_scene
from tests.test_workflow_target_editor_service import row_state


def test_target_preview_save_reopen_preserves_original_evidence_and_revision(repeated_state):
    store, root, _, _, _ = repeated_state
    state = ready_learning(store, root)
    baseline = save_learning_draft(root, state, 'save-before-target-edit')
    original_recipes = {path: path.read_bytes() for path in (root / 'desktop-review/target-recipes').glob('*.json')}
    before = baseline['definition']['steps'][0]['action']['target_memory']
    action = {'kind': 'click', 'goal': 'Other action', 'click_kind': 'single'}
    with MemoryWorkspace(root) as library:
        original = library.read_target_edit_context(before)
        assert any(control['name'] == 'Other action' for control in original['controls'])
        proposal = library.propose_target_edit(before, action,
            [{'kind': 'uia', 'name': 'Other action', 'control_type': 'Button'}])
        assert proposal['preview']['status'] == 'matched'
        assert proposal['preview']['candidate']['freshness'] == 'learning_capture'
        assert proposal['preview_scope'] == 'learning_capture' and proposal['validation'] == 'unverified'
        assert {path: path.read_bytes() for path in original_recipes} == original_recipes
        assert len(list((root / 'desktop-review/target-recipes').glob('*.json'))) == len(original_recipes)
        assert library.load_workflow_program(baseline['workflow_id']) == baseline
        definition = deepcopy(baseline['definition'])
        definition['steps'][0]['action'] = {**action, 'target_memory': proposal['reference']}
        edited = library.save_workflow_program(baseline['workflow_id'], baseline['content_sha256'],
            definition, 'save-target-edit', target_recipes=[proposal['recipe']])
        assert edited['program_id'] != baseline['program_id']
        assert edited['definition']['steps'][0]['provenance'] == 'editorial'
        assert edited['definition']['steps'][0]['review_status'] == 'pending'
        assert library.load_workflow_program(baseline['workflow_id'], baseline['program_id']) == baseline
        context = library.read_target_edit_context(proposal['reference'])
        assert context['recipe']['strategies'][0]['name'] == 'Other action'
        assert context['recipe']['editorial']['validation'] == 'unverified'
        assert context['recipe']['editorial']['context_recipe'] == original['recipe']
        assert context['recipe']['evidence_refs'] == original['recipe']['evidence_refs']
    assert read_learning(store, root)['program'] == edited
    assert {path: path.read_bytes() for path in original_recipes} == original_recipes
    assert not list((store.session / 'commands').glob('*.json'))


@pytest.mark.parametrize('compound', [False, True])
def test_visible_row_input_and_conditions_reopen_without_preview_value(tmp_path, compound):
    store, root, _, _, _ = row_state(tmp_path)
    baseline = save_learning_draft(root, ready_learning(store, root), 'save-row-baseline')
    reference = baseline['definition']['steps'][0]['action']['target_memory']
    action = {'kind': 'click', 'goal': 'Open selected record', 'click_kind': 'single'}
    rule = {'kind': 'visible_row', 'container': {'name': 'Results', 'control_type': 'List'},
        'row': {'control_type': 'ListItem'},
        'properties': [{'property': 'title', 'control_type': 'Text', 'read': 'name'}],
        'constraints': [{'property': 'title', 'operator': 'eq', 'value': {'source': 'input', 'name': 'wanted'}}],
        'action': {'name': 'Open', 'control_type': 'Button'}}
    if compound:
        rule['constraints'].append({'property': 'title', 'operator': 'contains',
            'value': {'source': 'constant', 'value': 'Al'}})
    with MemoryWorkspace(root) as library:
        missing = library.propose_target_edit(reference, action, [rule])
        assert missing['preview']['status'] == 'invalid' and missing['preview']['reason'] == 'missing_input'
        proposal = library.propose_target_edit(reference, action, [rule], preview_inputs={'wanted': 'Alpha'})
        assert proposal['preview']['status'] == 'matched'
        definition = deepcopy(baseline['definition'])
        definition['inputs'].append({'name': 'wanted', 'type': 'text', 'required': True})
        definition['steps'][0]['action'] = {**action, 'target_memory': proposal['reference']}
        saved = library.save_workflow_program(baseline['workflow_id'], baseline['content_sha256'],
            definition, 'save-row-edit', target_recipes=[proposal['recipe']])
    reopened = read_learning(store, root)['program']
    assert reopened == saved
    assert reopened['definition']['inputs'] == [{'name': 'wanted', 'type': 'text', 'required': True}]
    with MemoryWorkspace(root) as library:
        context = library.read_target_edit_context(saved['definition']['steps'][0]['action']['target_memory'])
        recipe = context['recipe']
        assert recipe['contract_version'] == 'target_recipe.v3'
        assert recipe['strategies'] == [rule]
        assert 'preview_inputs' not in recipe and 'Alpha' not in str(rule)
        assert recipe['strategies'][0]['constraints'][0]['value'] == {'source': 'input', 'name': 'wanted'}
        assert len(recipe['strategies'][0]['constraints']) == (2 if compound else 1)
        if compound:
            assert recipe['strategies'][0]['constraints'][1] == rule['constraints'][1]
        current = resolve_target_recipe(library, proposal['reference'], frame=context['frame'],
            observations={'uia': context['uia']}, bindings={'action': action, 'run_id': 'reopened-preview',
                'inputs': {'wanted': 'Alpha'}, 'outputs': {}})
        assert current['status'] == 'matched'
        assert current['candidate']['bbox'] == {'x': 120, 'y': 50, 'w': 30, 'h': 20}
    assert not list((store.session / 'commands').glob('*.json'))
