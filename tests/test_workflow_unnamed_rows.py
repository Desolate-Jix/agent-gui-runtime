"""无名容器和记录专属 ID 仍须按当前唯一行绑定，歧义不能通过。"""
from copy import deepcopy

import pytest

from app.learning_memory.uia_rows import resolve_uia_row, validate_visible_row_strategy
from app.learning_memory.target_recipe import load_target_recipe, save_target_recipe
from app.learning_memory.target_resolution import resolve_target_recipe
from app.learning_memory.workflow_target_editor_service import read_target_edit_context, propose_target_edit
from app.learning_memory.workspace import MemoryWorkspace
from tests.helpers.memory_evidence import _compile
from tests.test_workflow_uia_rows import scene
from tests.test_workflow_target_editor_service import _draft, row_state


def unnamed_scene():
    snapshot, strategy, capture, bindings = scene()
    snapshot['controls'][0]['name'] = None
    strategy['container'].pop('name')
    for control in snapshot['controls'][1:]:
        if control.get('automation_id'):
            control['automation_id'] = control['ancestor_control_ids'][0] + '.' + control['automation_id']
    strategy['properties'][0].pop('automation_id')
    strategy['action'].pop('automation_id')
    return snapshot, strategy, capture, bindings


def test_unnamed_identified_container_resolves_different_current_rows():
    snapshot, strategy, capture, bindings = unnamed_scene()
    for value, expected in [('A-1', 'ab'), ('B-2', 'bb')]:
        bindings['inputs']['wanted_id'] = value
        result = resolve_uia_row(snapshot, strategy, capture=capture, bindings=bindings)
        assert result['candidate']['action_id'] == expected


@pytest.mark.parametrize('member,reason', [('list', 'container_ambiguous'),
    ('bid', 'property_ambiguous'), ('bb', 'ambiguous')])
def test_optional_child_ids_never_hide_container_property_or_action_ambiguity(member, reason):
    snapshot, strategy, capture, bindings = unnamed_scene()
    duplicate = deepcopy(next(row for row in snapshot['controls'] if row['control_id'] == member))
    duplicate['control_id'] += '-duplicate'
    snapshot['controls'].append(duplicate)
    with pytest.raises(ValueError, match=reason):
        resolve_uia_row(snapshot, strategy, capture=capture, bindings=bindings)


@pytest.mark.parametrize('selector', [{'control_type': 'Group'},
    {'control_type': 'Group', 'automation_id': ''},
    {'control_type': 'Group', 'automation_id': '  '}])
def test_unnamed_container_still_requires_nonempty_identity(selector):
    _, strategy, _, _ = unnamed_scene()
    strategy['container'] = selector
    with pytest.raises(ValueError, match='strategy'):
        validate_visible_row_strategy(strategy)


def _unnamed_rule():
    return {'kind': 'visible_row', 'container': {'control_type': 'List', 'automation_id': 'results'},
            'row': {'control_type': 'ListItem'},
            'properties': [{'property': 'title', 'control_type': 'Text', 'read': 'name'}],
            'constraints': [{'property': 'title', 'operator': 'eq',
                             'value': {'source': 'input', 'name': 'wanted'}}],
            'action': {'control_type': 'Button', 'name': 'Open'}}


def test_service_explicit_child_identity_choice_survives_reload(tmp_path):
    state = row_state(tmp_path, unnamed_dynamic=True)
    root, original = _draft(state)
    action = {'kind': 'click', 'goal': 'Open'}
    modified = _unnamed_rule()
    with MemoryWorkspace(root) as library:
        context = read_target_edit_context(library, original['reference'], proposed_recipe=original['recipe'])
        containers = [control for control in context['controls'] if control['control_type'] == 'List']
        assert len(containers) == 1
        assert containers[0]['name'] is None and containers[0]['automation_id'] == 'results'
        required = deepcopy(modified)
        required['properties'][0]['automation_id'] = 'row-a.recordLabel'
        required['action']['automation_id'] = 'row-a.openDetail'
        # A record-specific ID must not masquerade as a reusable selector for every row.
        with pytest.raises(ValueError, match='property_missing'):
            propose_target_edit(library, original['reference'], action, [required],
                                proposed_recipe=original['recipe'], preview_inputs={'wanted': 'Beta'})
        result = propose_target_edit(library, original['reference'], action, [modified],
                                     proposed_recipe=original['recipe'], preview_inputs={'wanted': 'Beta'})
        assert result['preview']['status'] == 'matched'
        assert result['preview']['candidate']['bbox']['y'] == 75
        assert result['recipe']['strategies'] == [modified]
        assert not list((root / 'desktop-review/target-recipes').glob('*.json'))
        save_target_recipe(library, result['recipe'])
    with MemoryWorkspace(root) as library:
        reopened = load_target_recipe(library, result['reference'])
        assert reopened == result['recipe']
        assert 'automation_id' not in reopened['strategies'][0]['properties'][0]
        assert reopened['strategies'][0]['action'] == {'control_type': 'Button', 'name': 'Open'}
        assert reopened['strategies'][0]['constraints'][0]['value'] == {'source': 'input', 'name': 'wanted'}
        missing = propose_target_edit(library, result['reference'], action, reopened['strategies'])
        assert missing['preview']['status'] == 'invalid' and missing['preview']['reason'] == 'missing_input'
        alpha = propose_target_edit(library, result['reference'], action, reopened['strategies'],
                                    preview_inputs={'wanted': 'Alpha'})
        assert alpha['preview']['candidate']['bbox']['y'] == 50
        assert alpha['recipe'] == reopened
    assert not list((state[0].session / 'commands').glob('*.json'))


def test_program_saves_unnamed_container_and_reopens_current_row_binding(tmp_path):
    state = row_state(tmp_path, unnamed_dynamic=True)
    store, root, started, _, observations = state
    draft = _compile(store, started)
    original, other = draft['proposed_target_recipes']
    action = {'kind': 'click', 'goal': 'Open'}
    with MemoryWorkspace(root) as library:
        current = library.load_workflow_program(draft['workflow_id'])
        baseline = library.save_workflow_program(draft['workflow_id'], current['content_sha256'],
            draft['definition'], 'save-original', target_recipes=[original['recipe'], other['recipe']])
        result = propose_target_edit(library, original['reference'], action, [_unnamed_rule()],
                                     preview_inputs={'wanted': 'Beta'})
        assert result['preview']['status'] == 'matched'
        assert result['preview']['candidate']['bbox']['y'] == 75
        definition = deepcopy(baseline['definition'])
        definition['inputs'] = [{'name': 'wanted', 'type': 'text', 'required': True}]
        definition['steps'][0]['action'] = {**action, 'target_memory': result['reference']}
        saved = library.save_workflow_program(draft['workflow_id'], baseline['content_sha256'],
            definition, 'save-unnamed-row', target_recipes=[result['recipe']])
        assert saved['program_id'] != baseline['program_id']
        assert library.load_workflow_program(draft['workflow_id'], baseline['program_id']) == baseline
    with MemoryWorkspace(root) as library:
        reopened = library.load_workflow_program(draft['workflow_id'])
        assert reopened == saved
        reopened_action = reopened['definition']['steps'][0]['action']
        recipe = load_target_recipe(library, reopened_action['target_memory'])
        assert recipe['strategies'] == [_unnamed_rule()]
        # Preview samples are not durable inputs; execution requires this run's binding.
        for value, y in [('Alpha', 50), ('Beta', 75)]:
            resolution = resolve_target_recipe(library, reopened_action['target_memory'],
                frame=observations[0]['frame'], observations={'uia': observations[0]['uia']},
                bindings={'action': reopened_action, 'run_id': 'current-' + value,
                          'inputs': {'wanted': value}, 'outputs': {}})
            assert resolution['status'] == 'matched'
            assert resolution['candidate']['bbox']['y'] == y
    assert not list((store.session / 'commands').glob('*.json'))
