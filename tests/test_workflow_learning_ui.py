"""Retired UI journeys retain their learning/revision assertions via services."""
from copy import deepcopy

import pytest

from app.learning_memory.workspace import MemoryWorkspace
from tests.helpers.learning_draft import read_learning, ready_learning, save_learning_draft
from tests.helpers.memory_evidence import _reply, _stop, repeated_state, observation_scene


def test_learning_draft_saves_recipes_and_reopens_without_input(repeated_state):
    store, root, _, _, _ = repeated_state
    waiting = read_learning(store, root)
    assert waiting['status'] == 'awaiting_agent'
    assert 'draft' not in waiting['synthesis']
    receipts = {path: path.read_bytes() for path in (store.session / 'responses').glob('*.json')}
    state = ready_learning(store, root)
    assert state['status'] == 'draft_ready'
    draft = state['synthesis']['draft']
    assert [step['title'] for step in draft['definition']['steps']] == ['查询', '刷新']
    assert len(draft['proposed_target_recipes']) == 2
    assert state['synthesis']['input_executed'] is False
    definition = deepcopy(draft['definition'])
    definition['title'] = '人工修订标题'
    saved = save_learning_draft(root, state, 'save-generated-draft', definition=definition)
    assert saved['program_id'] is not None
    assert all('target_memory' in step['action'] for step in saved['definition']['steps'])
    reopened = read_learning(store, root)
    assert reopened['status'] == 'existing_program_preserved'
    assert reopened['program'] == saved
    assert reopened['program']['definition']['title'] == '人工修订标题'
    assert len(list((root / 'desktop-review/target-recipes').glob('*.json'))) == 2
    assert {path: path.read_bytes() for path in receipts} == receipts
    assert not list((store.session / 'commands').glob('*.json'))


def test_learning_refresh_keeps_unsaved_definition_and_saved_baseline_separate(repeated_state):
    store, root, _, _, _ = repeated_state
    state = ready_learning(store, root)
    unsaved = deepcopy(state['synthesis']['draft']['definition'])
    unsaved['title'] = '保留当前修改'
    refreshed = read_learning(store, root)
    assert unsaved['title'] == '保留当前修改'
    assert refreshed['program'] == state['program']
    assert refreshed['synthesis']['draft']['definition']['title'] != unsaved['title']
    assert refreshed['program']['program_id'] is None
    saved = save_learning_draft(root, refreshed, 'save-preserved-edit', definition=unsaved)
    assert read_learning(store, root)['program'] == saved
    assert saved['definition']['title'] == '保留当前修改'
    assert not list((store.session / 'commands').glob('*.json'))


def test_wrong_library_session_is_rejected_without_creating_a_host(repeated_state, tmp_path):
    store, _, _, _, _ = repeated_state
    other = tmp_path / 'other-library'
    with MemoryWorkspace(other) as library:
        with pytest.raises(ValueError, match='workflow_learning_library_mismatch'):
            library.read_workflow_learning(store.session)
    assert not list(other.glob('session-*'))
    assert not list((store.session / 'commands').glob('*.json'))


def test_correction_reopens_with_original_event_reason_and_clears_after_reply(repeated_state):
    store, root, _, _, _ = repeated_state
    request = _stop(store)['synthesis_request']
    bad = _reply(request, annotations={'click-1': {'verification': {
        'kind': 'target_present', 'target': {'name': 'Refresh'}}}})
    failure = store.control('learning_workflow', bad, 'bad-reply')
    assert failure['status'] == 'needs_correction'
    expected_error = {'event_id': 'click-1', 'field': 'annotations.click-1', 'code': 'verification_target_invalid'}
    for _ in range(2):
        reopened = read_learning(store, root)
        assert reopened['status'] == 'awaiting_agent'
        correction = reopened['synthesis']['last_correction']
        assert correction['reply_request_id'] == 'bad-reply'
        assert correction['result']['errors'] == [expected_error]
        assert reopened['synthesis']['synthesis_request'] == request
        event = next(row for row in request['events'] if row['event_id'] == 'click-1')
        assert event['action_hints']['goal'] == 'Refresh'
        assert 'draft' not in reopened['synthesis']
    corrected = store.control('learning_workflow', _reply(request), 'corrected-reply')
    assert corrected['status'] == 'draft_ready'
    reopened = read_learning(store, root)
    assert reopened['status'] == 'draft_ready' and 'last_correction' not in reopened['synthesis']
    assert reopened['synthesis']['draft']['evidence_refs'] == corrected['draft']['evidence_refs']
    assert not list((store.session / 'commands').glob('*.json'))


def test_exhausted_correction_requires_user_resume_before_draft_save(repeated_state):
    store, root, _, _, _ = repeated_state
    request = _stop(store)['synthesis_request']
    bad = _reply(request, annotations={'click-1': {'verification': {
        'kind': 'target_present', 'target': {'name': 'Refresh'}}}})
    for request_id in ('bad-first', 'bad-second'):
        failure = store.control('learning_workflow', bad, request_id)
        assert failure['status'] == 'needs_correction'
    for _ in range(2):
        waiting = read_learning(store, root)
        assert waiting['status'] == 'awaiting_user'
        assert waiting['synthesis']['conversation']['replies_remaining'] == 0
        assert waiting['synthesis']['conversation']['next_action'] == 'synthesis_resume'
        assert waiting['synthesis']['last_correction']['reply_request_id'] == 'bad-second'
    with pytest.raises(ValueError, match='synthesis_user_input_required'):
        store.control('learning_workflow', _reply(request), 'unapproved-third-reply')
    resumed = store.control('learning_workflow', {'action': 'synthesis_resume',
        'synthesis_id': request['synthesis_id'], 'source_sha256': request['source_sha256'],
        'after_reply_request_id': 'bad-second', 'user_instruction': '请保留原查询与刷新动作，成功条件交给 Agent 判断。'}, 'user-resume')
    assert resumed['conversation']['resume_request_id'] == 'user-resume'
    assert read_learning(store, root)['synthesis']['conversation']['user_instruction'] == resumed['conversation']['user_instruction']
    final = store.control('learning_workflow', _reply(request, resume_request_id='user-resume'), 'final-correction')
    assert final['status'] == 'draft_ready'
    state = read_learning(store, root)
    definition = deepcopy(state['synthesis']['draft']['definition'])
    definition['title'] = '人工确认后的流程'
    saved = save_learning_draft(root, state, 'save-corrected-draft', definition=definition)
    reopened = read_learning(store, root)
    assert reopened['program'] == saved
    assert reopened['program']['definition']['title'] == '人工确认后的流程'
    assert reopened['status'] == 'existing_program_preserved'
    assert not list((store.session / 'commands').glob('*.json'))
