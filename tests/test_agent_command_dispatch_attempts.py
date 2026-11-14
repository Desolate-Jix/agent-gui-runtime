"""派发返回与落盘之间中断时，原动作事实不能被提前清除。"""
from copy import deepcopy
from hashlib import sha256
import json
from threading import Event
from time import monotonic, sleep

from PIL import Image
import pytest

import app.vision.agent_command_jobs as module
from app.vision.grounding_handoff import GroundingHandoffStore
from app.vision.recognition_source import RecognitionSourceConfig


def _wait(jobs, command_id, statuses):
    end = monotonic() + 3
    while monotonic() < end:
        state = jobs.get(command_id)
        if state['status'] in statuses:
            return state
        sleep(.005)
    pytest.fail('worker did not reach expected persisted state: ' + str(state))


def _found(pending):
    return {'schema_version':'grounding.v1', 'request_id':pending['request_id'],
        'capture_id':pending['capture']['capture_id'], 'status':'found',
        'coordinate_space':'capture_image_pixels', 'image_size':{'width':100,'height':80},
        'candidates':[{'id':'one','label':'Open','bbox':{'x':10,'y':10,'width':40,'height':30},
            'click_point':{'x':30,'y':20},'evidence_source':'agent_visual'}], 'selected_candidate_id':'one'}


def _exercise(tmp_path, monkeypatch, route, outcomes, *, fail_write=None, fail_writes=1,
              fail_attempt=1, worker_errors=None, inspect_done=None, fail_finish=False):
    image=tmp_path/'frame.png'
    Image.new('RGB',(100,80),'white').save(image)
    capture={'image_path':str(image),'sha256':sha256(image.read_bytes()).hexdigest(),
        'window_identity':{'handle':100,'process_id':200,'process_create_time':1.5}}
    store=GroundingHandoffStore(tmp_path,owner_id='attempt-owner')
    native_finished=Event()
    snapshots, before_calls, receipts = [], [], []
    path=tmp_path/'agent-commands/job-1.json'
    original_write=module.write_json_snapshot
    failed_write=[]
    def write(filename,value):
        attempts=value.get('dispatch_attempts',[])
        matching = (value.get('status') == 'completed' if fail_write == 'terminal' else
            bool(attempts) and attempts[-1]['index'] == fail_attempt and attempts[-1]['status'] == fail_write)
        if (filename==path and fail_write and matching
                and (fail_writes is None or len(failed_write) < fail_writes)):
            failed_write.append(fail_write)
            raise OSError('dispatch_snapshot_write_failed')
        original_write(filename,value)
        if filename==path:
            snapshots.append((native_finished.is_set(),json.loads(path.read_text(encoding='utf-8'))))
    monkeypatch.setattr(module,'write_json_snapshot',write)
    if worker_errors is not None:
        original_thread = module.Thread
        class CapturingThread(original_thread):
            def run(self):
                try:
                    super().run()
                except Exception as error:
                    worker_errors.append(error)
        monkeypatch.setattr(module, 'Thread', CapturingThread)
    if fail_finish:
        def finish(*args, **kwargs):
            raise OSError('grounding_completion_write_failed')
        monkeypatch.setattr(store, 'finish_execution', finish)
    class Owner:
        def call(self,callback):
            return callback()
    class Coordinator:
        _owner=Owner()
        def prepare_memory_grounding(self,**kwargs):
            return object(),{'status':'matched'}
        def execute_local_step(self,**kwargs):
            native_finished.clear()
            before_calls.append(json.loads(path.read_text(encoding='utf-8')))
            value=outcomes[len(before_calls)-1]
            if kwargs.get('grounding_target') is not None:
                # 合成调用模拟已领取输入边界，不调用真实原生动作。
                kwargs['grounding_target']._claimed = value is not False
            if isinstance(value,Exception):
                native_finished.set()
                raise value
            receipt={'phase':'returned','response':{'success':True,
                'data':{'result':{'execution_path':{'action_executed':value}}}},
                'observation':{'status':'captured','capture':{'sha256':'after-'+str(len(before_calls))}},
                'action_executed':value}
            receipts.append(deepcopy(receipt))
            native_finished.set()
            return receipt
    jobs=module.AgentCommandJobs(Coordinator(),store,lambda:capture,
        RecognitionSourceConfig(source='agent_current'))
    if route=='nonrecognition':
        def sequence(proxy,target,request,*,persist,**kwargs):
            for _ in outcomes:
                proxy.execute_local_step(target_window_handle=100,target_process_id=200,
                    operation='type_text',request={'text':'once'})
            return {'status':'completed','action_executed':any(value is True for value in outcomes)}
        monkeypatch.setattr(module,'run_input_sequence',sequence)
        command={'kind':'input_sequence','request':{'field_goal':'Open','text':'once','submit_search':False}}
    else:
        command={'kind':'step','operation':'execute_recognition_plan','request':{'goal':'Open'}}
        if route=='memory':
            command['request']['target_memory']={'recipe_id':'target-recipe-'+'a'*64,'interface_key':'desk','state_key':'home'}
    try:
        jobs.start('job-1',command,{'handle':100,'process_id':200},
            {'image_transport':'supported','current_vision':'supported'})
        if route=='vision':
            pending=_wait(jobs,'job-1',{'awaiting_grounding'})['pending_grounding']
            store.resolve(pending['request_id'],_found(pending))
            jobs.resume('job-1',pending['request_id'],'attempt-exec')
        if worker_errors is None:
            done=_wait(jobs,'job-1',{'completed','failed','cancelled'})
        else:
            jobs._jobs['job-1'].thread.join(timeout=2)
            assert not jobs._jobs['job-1'].thread.is_alive()
            done=jobs.get('job-1')
        if inspect_done is not None:
            inspect_done(jobs, done)
        assert jobs.close(timeout=2)
        return before_calls,snapshots,receipts,done
    finally:
        jobs.close(timeout=2)


@pytest.mark.parametrize('route',['memory','vision','nonrecognition'])
@pytest.mark.parametrize('executed',[True,False])
def test_real_return_is_recorded_before_dispatch_can_be_closed(tmp_path,monkeypatch,route,executed):
    before,writes,receipts,done=_exercise(tmp_path,monkeypatch,route,[executed])
    operation='type_text' if route=='nonrecognition' else 'execute_recognition_plan'
    # 检查实际派发前磁盘，以及每次真实原子写后的磁盘；提前清标志会暴露空回执窗口。
    for native_returned,state in writes:
        if native_returned and state['dispatch_in_progress'] is False:
            assert state['action_executed'] is executed
            assert state['observation']==receipts[0]['observation']
            assert state['dispatch_attempts'][-1]['status']=='returned'
            assert state['last_execution']=={'attempt_index':1,'operation':operation,'receipt':receipts[0]}
    assert before[0]['dispatch_attempts'][-1]['status']=='started'
    assert before[0]['dispatch_attempts'][-1]['operation']==operation
    assert before[0]['dispatch_attempts'][-1]['index']==1
    assert before[0]['dispatch_in_progress'] is True
    assert done['dispatch_attempts'][-1]['action_executed'] is executed
    assert done['action_executed'] is executed


@pytest.mark.parametrize('route',['memory','vision','nonrecognition'])
def test_native_exception_keeps_unknown_attempt_and_never_proves_no_input(tmp_path,monkeypatch,route):
    before,writes,receipts,done=_exercise(tmp_path,monkeypatch,route,[RuntimeError('native_outcome_unknown')])
    assert before[0]['dispatch_attempts'][-1]['status']=='started'
    assert done['status']=='failed' and done['action_executed'] is None
    assert done['dispatch_attempts'][-1]['status']=='unknown'
    assert done['dispatch_attempts'][-1]['action_executed'] is None
    assert done['observation']=={'status':'unavailable','reason':'execution_result_unknown'}
    assert done['automatic_retry_allowed'] is False


@pytest.mark.parametrize('second',[False,RuntimeError('second_unknown')])
def test_later_attempt_does_not_erase_previous_true(tmp_path,monkeypatch,second):
    before,writes,receipts,done=_exercise(tmp_path,monkeypatch,'nonrecognition',[True,second])
    assert [row['index'] for row in done['dispatch_attempts']]==[1,2]
    assert before[1]['action_executed'] is True
    assert done['action_executed'] is True
    assert done['dispatch_attempts'][0]['status']=='returned'
    assert done['dispatch_attempts'][1]['status']==('unknown' if isinstance(second,Exception) else 'returned')


@pytest.mark.parametrize('route',['memory','vision','nonrecognition'])
def test_failed_started_write_prevents_native_call(tmp_path,monkeypatch,route):
    before,writes,receipts,done=_exercise(tmp_path,monkeypatch,route,[True],fail_write='started')
    assert before==receipts==[]
    assert done['status']=='failed' and done['action_executed'] is False
    assert done['dispatch_attempts']==[] and done['dispatch_in_progress'] is False


@pytest.mark.parametrize('route',['memory','vision','nonrecognition'])
@pytest.mark.parametrize('executed',[True, False, None])
def test_failed_return_write_preserves_receipt_in_failed_terminal_without_replay(tmp_path,monkeypatch,route,executed):
    before,writes,receipts,done=_exercise(tmp_path,monkeypatch,route,[executed],fail_write='returned')
    assert len(before)==len(receipts)==1
    assert done['status']=='failed' and done['action_executed'] is executed
    assert done['error']=={'code':'dispatch_snapshot_write_failed','type':'OSError'}
    assert done['dispatch_attempts'][-1]['status']=='returned'
    assert done['dispatch_attempts'][-1]['action_executed'] is executed
    assert done['dispatch_in_progress'] is False
    assert done['last_execution']['receipt']==receipts[0]
    assert done['observation']==receipts[0]['observation']
    assert len(done['local_invocations'])==1
    assert done['automatic_retry_allowed'] is False
    assert json.loads((tmp_path/'agent-commands/job-1.json').read_text(encoding='utf-8'))==done
    for native_returned,state in writes:
        if native_returned and state['dispatch_in_progress'] is False:
            assert state['last_execution']['receipt']==receipts[0]
            assert state['action_executed'] is executed
    if route=='vision':
        handoff=json.loads(next((tmp_path/'grounding').glob('*.json')).read_text(encoding='utf-8'))
        assert handoff['execution_result']==receipts[0]


@pytest.mark.parametrize('route',['memory','vision','nonrecognition'])
def test_persistent_return_write_failure_keeps_unsettled_boundary_and_blocks_new_id(tmp_path,monkeypatch,route):
    errors=[]
    def blocked(jobs,done):
        assert jobs.active is True and jobs.is_finished('job-1') is False
        with pytest.raises(module.AgentCommandError,match='command_active'):
            jobs.start('new-input',{'kind':'step','operation':'execute_recognition_plan','request':{'goal':'Other'}},
                {'handle':100,'process_id':200},{'image_transport':'supported','current_vision':'supported'})
        with pytest.raises(module.AgentCommandError,match='not_awaiting'):
            jobs.resume('job-1','unused','do-not-replay')
        assert not (tmp_path/'agent-commands/new-input.json').exists()
    before,writes,receipts,done=_exercise(tmp_path,monkeypatch,route,[True],fail_write='returned',
        fail_writes=None,worker_errors=errors,inspect_done=blocked)
    assert len(before)==len(receipts)==len(errors)==1
    assert isinstance(errors[0],OSError)
    assert done['status']=='running' and done['action_executed'] is None
    assert done['dispatch_attempts'][-1]['status']=='started'
    assert done['dispatch_in_progress'] is True and done['last_execution'] is None
    durable=json.loads((tmp_path/'agent-commands/job-1.json').read_text(encoding='utf-8'))
    assert durable['dispatch_in_progress'] is True and durable['action_executed'] is None
    assert durable['automatic_retry_allowed'] is False


@pytest.mark.parametrize('route',['memory','vision','nonrecognition'])
def test_terminal_publication_failure_does_not_erase_already_published_true(tmp_path,monkeypatch,route):
    before,writes,receipts,done=_exercise(tmp_path,monkeypatch,route,[True],fail_write='terminal')
    assert len(before)==len(receipts)==1
    assert done['status']=='failed' and done['action_executed'] is True
    assert done['dispatch_attempts'][-1]['status']=='returned'
    assert done['last_execution']['receipt']==receipts[0]
    assert done['automatic_retry_allowed'] is False


@pytest.mark.parametrize('second',[False,None])
def test_later_receipt_publication_failure_preserves_prior_true_and_both_invocations(tmp_path,monkeypatch,second):
    before,writes,receipts,done=_exercise(tmp_path,monkeypatch,'nonrecognition',[True,second],
        fail_write='returned',fail_attempt=2)
    assert len(before)==len(receipts)==2
    assert done['status']=='failed' and done['action_executed'] is True
    assert [row['action_executed'] for row in done['dispatch_attempts']]==[True,second]
    assert done['last_execution']['receipt']==receipts[-1]
    assert len(done['local_invocations'])==2
    assert done['automatic_retry_allowed'] is False


def test_handoff_completion_failure_preserves_original_returned_true(tmp_path,monkeypatch):
    before,writes,receipts,done=_exercise(tmp_path,monkeypatch,'vision',[True],fail_finish=True)
    assert len(before)==len(receipts)==1
    assert done['status']=='failed' and done['action_executed'] is True
    assert done['last_execution']['receipt']==receipts[0]
    assert done['dispatch_attempts'][-1]['status']=='returned'
    assert done['error']['code']=='grounding_completion_write_failed'
    assert done['automatic_retry_allowed'] is False
