"""显式零输入恢复的证据与许可；不派发输入、不替代原动作门禁。"""
from copy import deepcopy
from hashlib import sha256
from math import isfinite

from app.core.json_snapshot import read_json_snapshot
from app.core.recognition_dispatch import local_receipt_zero_input_verified
from app.learning_memory.receipt_adapter import resolve_execution_receipt
from app.learning_memory.workflow_trial import _actual_action_executed, _execution_identity, _receipt_state
from .task_plan_review import pending_packet, validate_packet


def zero_input_verified(backend, state, pending):
    path = backend.session / 'responses' / (pending['execution_request_id'] + '.json')
    original = read_json_snapshot(path)
    command = pending['suggested_command']
    if original.get('command') != command:
        return False
    succeeded, terminal, _ = _receipt_state(original, path, pending['execution_request_id'], command)
    effective, resolved = resolve_execution_receipt(original, path, pending['execution_request_id'])
    result = effective.get('result')
    if succeeded or terminal != resolved or _actual_action_executed(result, terminal) is not False:
        return False
    if _execution_identity(effective) != state['target_identity']:
        return False
    def verified(receipt, operation):
        if isinstance(receipt, dict) and "function_memory_grounding_rejection" in receipt:
            from app.function_memory.grounding import memory_grounding_rejection_verified
            return memory_grounding_rejection_verified(receipt, operation,
                command=command, execution_id=pending['execution_request_id'])
        return local_receipt_zero_input_verified(receipt, operation)
    if command.get('kind') == 'step' and command.get('operation') == 'execute_recognition_plan':
        return verified(result, 'execute_recognition_plan')
    if command.get('kind') == 'input_sequence' and isinstance(result, dict):
        rows = result.get('steps')
        return bool(rows) and all(isinstance(row, dict) and row.get('action_executed') is False
            and row.get('status') == (row.get('receipt') or {}).get('phase')
            and verified(row.get('receipt'), row.get('operation', 'execute_recognition_plan'))
            for row in rows)
    return False


def checked_block(backend, state, request):
    pending = state.get('pending')
    if (state.get('recovery_policy', 'legacy') != 'intervention_v1' or state['status'] != 'pending'
            or state.get('cancel_requests') or (backend.session / 'closing.json').exists() or not pending):
        raise ValueError('task_plan_intervention_unavailable_or_cancelled')
    packet = pending_packet(state)
    if packet is None or packet.get('reason') not in {'blocked_before_dispatch', 'repeated_obstruction'}:
        raise ValueError('task_plan_intervention_zero_input_required')
    validate_packet(packet, state, backend.session)
    if (any(request.get(key) != packet.get(key) for key in
            ('run_id', 'wait_id', 'step_id', 'execution_request_id', 'evidence_set_sha256', 'assessment_round'))
            or request.get('review_packet_sha256') != packet['packet_sha256']):
        raise ValueError('task_plan_intervention_wait_binding_mismatch')
    result = next(value for value in state['verification_results'].values()
        if value.get('review_packet') == packet)
    backend._evidence(state, pending, result, request_id='intervention', decision_service=None)
    if not zero_input_verified(backend, state, pending):
        raise ValueError('task_plan_intervention_zero_input_unproven')
    if packet['reason'] == 'repeated_obstruction':
        raise ValueError('task_plan_intervention_repeated_obstruction_limit')
    return packet


def recovery_command(value):
    from app.instant_mcp import InstantCommand
    if (not isinstance(value, dict) or value.get('kind') != 'step'
            or value.get('operation') != 'execute_recognition_plan'):
        raise ValueError('task_plan_recovery_gated_click_required')
    checked = InstantCommand.model_validate(value).command()
    if checked != value:
        raise ValueError('task_plan_recovery_command_normalization_mismatch')
    # 此命令仍经过原识别、动作分类和授权门禁，不接受已有坐标的直接重放。
    if set(value.get('request') or {}) - {'goal', 'click_kind'}:
        raise ValueError('task_plan_recovery_fresh_grounding_required')
    return deepcopy(checked)


def assert_recovery_settled(backend, state, *, allow_no_dispatch=False):
    permit = state.get('intervention_recovery')
    if not permit:
        return
    execution_id = permit['recovery_request_id']
    path = backend.session / 'responses' / (execution_id + '.json')
    if not path.is_file():
        raise ValueError('task_plan_recovery_unsettled')
    original = read_json_snapshot(path)
    succeeded, terminal, _ = _receipt_state(original, path, execution_id, permit['command'])
    effective, resolved = resolve_execution_receipt(original, path, execution_id)
    result = effective.get('result')
    actual = _actual_action_executed(result, terminal)
    known_zero = allow_no_dispatch and actual is False and local_receipt_zero_input_verified(result)
    if (terminal != resolved or not (succeeded and actual is True or known_zero)
            or _execution_identity(effective) != state['target_identity']):
        raise ValueError('task_plan_recovery_unsettled_or_unknown')
    paths = [backend.session / 'commands' / (execution_id + '.json'), path]
    if terminal is not None:
        from pathlib import Path
        paths.append(Path(terminal['path']))
    refs = []
    for item in paths:
        if not item.resolve(strict=True).is_relative_to(backend.session):
            raise ValueError('task_plan_recovery_evidence_outside_session')
        refs.append({'path': item.relative_to(backend.session).as_posix(), 'sha256': sha256(item.read_bytes()).hexdigest()})
    return {'schema': 'task_plan_recovery_settlement.v1', 'recovery_request_id': execution_id,
        'action_executed': actual, 'evidence_refs': refs}


def _completed_key_input(command, effective, terminal):
    """Read the key route's completed dispatch contract, not a pressed flag alone."""
    from app.agent.native_identity import validate_native_identity_fact
    from app.core.editing_keys import EDITING_KEY_CHORDS
    from app.core.receipt_action import _receipt_action
    try:
        result = effective['result']
        request, recorded = command['request'], result['request']
        api = result['response']
        data = api.get('data') or {}
        data = data.get('result', data)
        identity, geometry = result['target_identity'], result['target_window_geometry']
        handle, rect = identity['target_window_handle'], geometry['rect']
        dispatch = data['key_dispatch']
        if (command.get('kind') != 'step' or command.get('operation') != 'press_key'
                or effective.get('status') != 'returned' or terminal is not None and terminal['status'] != 'completed'
                or result.get('contract_version') != 'local_direct_step_v1' or result.get('operation') != 'press_key'
                or result.get('phase') != 'returned' or result.get('status') not in (None, 'completed', 'returned', 'success')
                or result.get('local_input_scope_closed') is not True
                or not isinstance(result.get('finished_at'), str) or not result['finished_at']
                or api.get('success') is not True or _receipt_action(result, 'press_key') is not True
                or validate_native_identity_fact(identity, target_window_handle=handle,
                    expected_process_id=identity['process_id']) is None
                or geometry.get('coordinate_space') != 'screen_pixels' or geometry.get('rect_format') != 'ltrb'
                or not isinstance(rect, list) or len(rect) != 4 or any(type(n) is not int for n in rect)
                or rect[2] <= rect[0] or rect[3] <= rect[1]
                or request.get('key') not in EDITING_KEY_CHORDS
                or any(type(request.get(key)) is not int for key in ('x', 'y'))
                or not 0 <= request['x'] < rect[2] - rect[0] or not 0 <= request['y'] < rect[3] - rect[1]
                or any(recorded.get(key) != request[key] for key in ('key', 'x', 'y'))
                or data.get('key') != request['key'] or data.get('window_handle') != handle
                or data.get('text_retyped') is not False
                or dispatch.get('schema') != 'key_dispatch.v1' or dispatch.get('key') != request['key']
                or dispatch.get('point') != {'x': request['x'], 'y': request['y']}
                or dispatch.get('dispatch') != 'completed' or dispatch.get('input_started') is not True
                or dispatch.get('action_executed') is not True or dispatch.get('artifact_is_authorization') is not False):
            return False
        claims = [row['action_executed'] for row in (result, data, data.get('execution_path') or {})
                  if 'action_executed' in row]
        if terminal is not None:
            worker = read_json_snapshot(terminal['path'])
            if 'action_executed' in worker:
                claims.append(worker['action_executed'])
        if any(value is not True for value in claims):
            return False
        events = dispatch.get('events')
        if not isinstance(events, list) or len(events) != 2:
            return False
        previous = 0
        for event, status in zip(events, ('started', 'completed')):
            elapsed = event.get('elapsed_ms')
            if (set(event) != {'status', 'elapsed_ms'} or event.get('status') != status
                    or type(elapsed) not in (int, float) or not isfinite(elapsed) or elapsed < previous):
                return False
            previous = elapsed
        return True
    except (KeyError, TypeError, AttributeError, ValueError, OSError):
        return False


def assert_queue_quiet(runtime, *, ignore=()):
    from app.vision.agent_command_contract import AGENT_COMMANDS
    ignored = set(ignore)
    for path in (runtime.session / 'commands').glob('*.json'):
        if path.stem in ignored:
            continue
        if not (runtime.session / 'responses' / path.name).is_file():
            raise ValueError('task_plan_recovery_queue_not_quiescent')
        command = read_json_snapshot(path)
        if command.get('kind') in AGENT_COMMANDS:
            # 控制命令返回被查询 worker 的 envelope，其 command_id 合法地不同于
            # 本次外层查询 ID；只核对原控制回执及该 worker，不把查询当成新输入。
            receipt = read_json_snapshot(runtime.session / 'responses' / path.name)
            reference = AGENT_COMMANDS[command['kind']].model_validate(command.get('request'))
            if receipt.get('command') != command or reference.command_id == path.stem:
                raise ValueError('task_plan_recovery_control_binding_invalid')
            if receipt.get('status') not in {'returned', 'failed'}:
                raise ValueError('task_plan_recovery_queue_not_quiescent')
            if receipt['status'] == 'returned':
                result = receipt.get('result') or {}
                original = runtime.session / 'commands' / (reference.command_id + '.json')
                if (result.get('contract_version') != 'agent_command.v1'
                        or result.get('command_id') != reference.command_id
                        or not original.is_file() or read_json_snapshot(original).get('kind') in AGENT_COMMANDS):
                    raise ValueError('task_plan_recovery_control_binding_invalid')
                if runtime._read_result(reference.command_id)['status'] not in {'completed', 'failed', 'cancelled'}:
                    raise ValueError('task_plan_recovery_queue_not_quiescent')
            continue
        if runtime._read_result(path.stem)['status'] not in {'completed', 'failed', 'cancelled'}:
            raise ValueError('task_plan_recovery_queue_not_quiescent')
        if command.get('kind') in {'step', 'input_sequence', 'form_fill', 'grounding_execute'}:
            response_path = runtime.session / 'responses' / path.name
            receipt = read_json_snapshot(response_path)
            succeeded, terminal, _ = _receipt_state(receipt, response_path, path.stem, command)
            effective, resolved = resolve_execution_receipt(receipt, response_path, path.stem)
            if command.get('kind') == 'step' and command.get('operation') == 'press_key':
                # 通用 execution_path 不能覆盖按键自己的 partial/unknown 派发前沿。
                settled = (_completed_key_input(command, effective, terminal)
                    or local_receipt_zero_input_verified(effective.get('result'), 'press_key'))
            else:
                settled = succeeded or _actual_action_executed(effective.get('result'), terminal) is False
            if terminal != resolved or not settled:
                raise ValueError('task_plan_recovery_queue_input_unknown')
    for path in (runtime.session / 'agent-commands').glob('*.json'):
        if read_json_snapshot(path).get('status') not in {'completed', 'failed', 'cancelled'}:
            raise ValueError('task_plan_recovery_agent_job_not_quiescent')
