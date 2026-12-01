"""Learning drafts and saved revision baselines remain separate service values."""
from copy import deepcopy

import pytest

from app.learning_memory.workspace import MemoryWorkspace
from tests.helpers.learning_draft import read_learning, ready_learning, save_learning_draft
from tests.helpers.memory_evidence import repeated_state, observation_scene


def test_draft_save_and_reload_keep_distinct_revision_baselines(repeated_state):
    store, root, _, _, _ = repeated_state
    state = ready_learning(store, root)
    baseline = deepcopy(state['program'])
    definition = deepcopy(state['synthesis']['draft']['definition'])
    third = deepcopy(definition['steps'][0])
    third.update(step_id='read-step', title='读取新内容', action={'kind': 'read_text', 'goal': '读取新内容'},
        read_spec={'method': 'agent_read', 'target': {'name': '新内容', 'control_type': 'Text'},
                   'output_name': 'read_value'},
        outputs=[{'name': 'read_value', 'type': 'text'}])
    third.pop('verification', None)
    third['branches'] = {'success': None, 'failure': None, 'uncertain': None}
    definition['steps'].append(third)
    assert len(definition['steps']) == 3
    assert sum(step.get('verification', {}).get('kind') == 'agent_judgment' for step in definition['steps']) == 2
    assert read_learning(store, root)['program'] == baseline
    assert len(baseline['definition']['steps']) == 2
    saved = save_learning_draft(root, state, 'save-expanded-draft', definition=definition)
    assert len(saved['definition']['steps']) == 3
    assert saved['definition']['steps'][2]['read_spec'] == third['read_spec']
    assert saved['definition']['steps'][2]['outputs'] == third['outputs']
    assert all(step['review_status'] == 'pending' for step in saved['definition']['steps'])
    with MemoryWorkspace(root) as library:
        with pytest.raises(ValueError, match='task_program_stale_revision'):
            library.save_workflow_program(baseline['workflow_id'], baseline['content_sha256'],
                baseline['definition'], 'stale-baseline-save')
        unsaved = deepcopy(saved['definition'])
        unsaved['steps'][0]['review_status'] = 'reviewed'
        reloaded = library.load_workflow_program(saved['workflow_id'])
        assert reloaded == saved
        assert reloaded['definition'] != unsaved
        assert sum(step['review_status'] == 'reviewed' for step in reloaded['definition']['steps']) == 0
    assert read_learning(store, root)['program'] == saved
    assert not list((store.session / 'commands').glob('*.json'))
