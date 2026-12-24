"""关闭本地安全策略时复用原动作路由，不建立学习段或另一个输入后端。"""
from copy import deepcopy
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
from datetime import datetime, timezone
from hashlib import sha256
import asyncio
import json
from pathlib import Path
from threading import get_ident
from time import perf_counter
from uuid import uuid4

from app.agent.native_identity import WindowsNativeIdentityReader, validate_native_identity_fact
from app.core.local_input_policy import _local_operator_input_scope, _local_operator_step_scope, _window_rect
from app.core.runtime_artifacts import RuntimeTimer
from app.core.artifact_paths import (artifact_io_path, read_artifact_bytes,
    resolved_artifact_path, unique_image_artifact_path)
from app.core.screenshot import ScreenshotService, CaptureVisibilityError
from app.core.observation_policy import automatic_click_candidate, local_action_observation_kind, resolve_render_grace_ms
from app.execution.conditional_observation import UIATextConditionProbe, observe_until_condition, validate_condition
from app.execution.local_action_contract import LocalActionFieldsError, _validated_request
from app.execution.decision_check import (execution_decision_scope, evaluate_post_action,
    validate_decision_check, validate_execution_request_id)
from .post_action_recovery import observe_recovery_windows


_TYPE_ROUTE_ISSUER = object()
_TYPE_ROUTE_SCOPE = ContextVar('local_typing_route_receipt', default=None)


@contextmanager
def _typing_route_scope(operation, report):
    from app.core.recognition_dispatch import _receipt_digest
    scope = ((_TYPE_ROUTE_ISSUER, object(), get_ident(), _receipt_digest(report['request']),
        _receipt_digest(report['target_identity']), _receipt_digest(report['target_window_geometry']))
        if operation in {'type_text', 'press_key'} else None)
    token = _TYPE_ROUTE_SCOPE.set(scope)
    try:
        yield scope
    finally:
        _TYPE_ROUTE_SCOPE.reset(token)


class _TypeTextRouteResponse(dict):
    def __init__(self, value, *, request, bound, _issuer):
        scope = _TYPE_ROUTE_SCOPE.get()
        if _issuer is not _TYPE_ROUTE_ISSUER or scope is None or scope[2] != get_ident():
            raise ValueError('local typing route issuer unavailable')
        super().__init__(value)
        from app.core.recognition_dispatch import _receipt_digest
        self._issuer, self._owner = _issuer, get_ident()
        self._scope = scope
        self._request_digest = _receipt_digest(_audit_request(request))
        self._binding = (bound.handle, bound.process_id, _window_rect(bound))
        self._response_digest, self._claimed = _receipt_digest(value), False


def _adopt_type_text_no_dispatch(report, request, window_rect, scope):
    from app.core.recognition_dispatch import _receipt_digest, _type_text_no_dispatch_proof, _key_no_dispatch_proof
    response, identity = report['response'], report['target_identity']
    if (scope is None or type(response) is not _TypeTextRouteResponse or response._issuer is not _TYPE_ROUTE_ISSUER
            or response._scope is not scope
            or response._owner != get_ident() or response._claimed
            or response._binding != (identity['target_window_handle'], identity['process_id'], window_rect)):
        return
    response._claimed = True
    try:
        if (scope[3] != response._request_digest or scope[4] != _receipt_digest(identity)
                or scope[5] != _receipt_digest(report['target_window_geometry'])
                or response._request_digest != _receipt_digest(_audit_request(request))
                or response._request_digest != _receipt_digest(report['request'])
                or response._response_digest != _receipt_digest(response)):
            return
        key = report['operation'] == 'press_key'
        proof = (_key_no_dispatch_proof if key else _type_text_no_dispatch_proof)(report)
        if proof is not None:
            report.update(phase='not_dispatched', action_executed=False,
                **{'key_no_dispatch' if key else 'type_text_no_dispatch': proof})
    except (ValueError, TypeError, OverflowError):
        return


class LocalDirectStepMixin:
    def _prepare_execution_window_on_owner(self, handle, pid, *, allow_owned_popup=False):
        from app.core.window_preparation import _mint_window_preparation_permit
        if type(handle) is not int or handle <= 0 or type(pid) is not int or pid <= 0:
            raise ValueError("execution_observation_target_invalid")
        manager = self._windows()
        bound = manager.bind_window_by_handle(handle)
        reader = WindowsNativeIdentityReader(window_manager=manager)
        identity = validate_native_identity_fact(reader.read_identity(handle),
            target_window_handle=handle, expected_process_id=pid)
        if identity is None or bound is None or bound.handle != handle or bound.process_id != pid:
            raise ValueError("memory_execution_target_identity_changed")
        geometry = _window_rect(bound)
        permit = _mint_window_preparation_permit(manager, identity, reader)
        manager.prepare_bound_window(permit)
        current = manager.get_bound_window()
        checked = validate_native_identity_fact(reader.read_identity(handle),
            target_window_handle=handle, expected_process_id=pid)
        if (current is None or current.handle != handle or current.process_id != pid
                or checked != identity or _window_rect(current) != geometry):
            raise ValueError("memory_execution_target_identity_or_geometry_changed")
        if (current.is_active is not True
                and not (allow_owned_popup and manager.get_owned_foreground_popup_handle(current) is not None)):
            raise PermissionError("memory_execution_target_focus_unverified")

    def prepare_memory_grounding(self, *, target_window_handle, target_process_id, request, action=None,
                                 memory_bindings=None):
        from app.learning_memory.runtime_target import prepare_memory_grounding
        declared_action = action
        if declared_action is None and isinstance(memory_bindings, dict):
            declared_action = memory_bindings.get("action")
        allow_owned_popup = declared_action is None or (
            isinstance(declared_action, dict) and declared_action.get("kind") == "click")
        def prepare():
            with _local_operator_step_scope():
                self._prepare_execution_window_on_owner(target_window_handle, target_process_id,
                    allow_owned_popup=allow_owned_popup)
                return prepare_memory_grounding(self, request=request,
                    handle=target_window_handle, pid=target_process_id, action=action,
                    memory_bindings=memory_bindings)
        return self._owner.call(prepare)

    def _run_prepared_target_observation(self, handle, pid, observe):
        # 只为明确执行读取准备目标，普通观察与验证不调用此入口。
        if not callable(observe):
            raise TypeError("execution observation callback required")
        def run():
            with _local_operator_step_scope():
                self._prepare_execution_window_on_owner(handle, pid)
                return observe()
        return self._owner.call(run)

    def prepare_local_step_models(self, *, prepare_ocr: bool = True) -> dict:
        """显式只读准备并复用既有驻留池，不附加运行时或赋予输入权限。"""
        if type(prepare_ocr) is not bool:
            raise TypeError("prepare_ocr must be bool")
        self._begin("idle")
        timer = RuntimeTimer(contract_version="local_model_preparation_timing_v1")
        owned = False
        result = {"status": "preparing", "input_dispatched": False, "learning_enabled": False}
        try:
            with self._guard:
                if not self._keep_models_loaded:
                    raise ValueError("enable model residency before explicit preparation")
                if self._runtime is not None or self._attached or self._learning_binding is not None or self._model_service is not None:
                    raise ValueError("cancel the current runtime before model preparation")
            self._require_host_ready(require_unattached=True)
            from app.vision.configuration import load_formal_vision_configuration
            from app.vision.model_service import freeze_model_service
            with timer.step("configuration_load"):
                configuration = freeze_model_service(load_formal_vision_configuration(self._vision_config_path))
            if configuration is not None:
                owned = True

                def prepare(stage):
                    stage["mode"] = "reuse" if configuration in self._resident_model_services else "prepare"
                    self._prepare_model_service_on_owner(configuration)

                _timed_owner_call(self._owner, timer, "model_prepare_or_reuse", prepare)
            if prepare_ocr:
                def prepare_local_ocr(stage):
                    from app.api.vision import ocr_service
                    return ocr_service.prepare()

                result["ocr"] = _timed_owner_call(self._owner, timer, "ocr_prepare", prepare_local_ocr)
            result["status"] = "ready"
            return result
        finally:
            try:
                if owned:
                    with timer.step("model_release_to_residency"):
                        self._release_model_service()
            finally:
                self._end()
                result["timings"] = {**timer.to_dict(), "inclusive": True, "nested_timings_additive": False}

    def execute_local_step(self, *, target_window_handle: int, target_process_id: int,
                           operation: str, request: dict, include_observation: bool = False,
                           observation_wait_ms: int | None = None, observation_condition: dict | None = None,
                           control_target=None, keyboard_target=None, focus_target=None, grounding_target=None,
                           standalone_grounding=False,
                           memory_target=None, memory_action=None, memory_resolution=None,
                           memory_bindings=None, learning_context=None, selection_dispatch_boundary=None,
                            decision_check=None, execution_request_id=None, action_review=None,
                             action_review_deadline_ns=None, input_cancelled=None,
                             function_memory_grounding=None, drag_target=None) -> dict:
        """仅本地协调器入口；不经 Agent JSON 关闭策略，也不要求一次性执行凭据。"""
        timer = RuntimeTimer(contract_version="local_step_invocation_timing_v1")
        timing_context = {"invocation_id": "local-invocation-" + uuid4().hex,
                          "include_observation": include_observation, "observation_wait_ms": observation_wait_ms}
        if selection_dispatch_boundary is not None:
            if not callable(selection_dispatch_boundary) or request.get('selection_intent') != 'ensure_selected':
                raise ValueError('selection_dispatch_boundary_invalid')
            timing_context['selection_dispatch_boundary'] = selection_dispatch_boundary
        learning_context = deepcopy(learning_context) if learning_context is not None else None
        failure = None
        try:
            with timer.step("request_validation"):
                if input_cancelled is not None:
                    if not callable(input_cancelled):
                        raise ValueError("input_cancel_predicate_invalid")
                    timing_context["input_cancelled"] = input_cancelled
                from .action_review import normalize_action_review_context
                action_review = normalize_action_review_context(action_review)
                from app.function_memory.grounding import FunctionMemoryGrounding
                if function_memory_grounding is not None:
                    if (type(function_memory_grounding) is not FunctionMemoryGrounding
                            or operation != "execute_recognition_plan"):
                        raise ValueError("function_memory_grounding_capability_invalid")
                    function_memory_grounding.validate(request, action_review)
                    timing_context["function_memory_grounding"] = function_memory_grounding
                elif (action_review is not None and "function_memory" in action_review["plan"]
                        and request.get("target_memory") is not None):
                    raise ValueError("function_memory_grounding_host_required")
                if action_review is not None:
                    if operation != "execute_recognition_plan":
                        raise ValueError("action_review_requires_recognition_action")
                    if action_review_deadline_ns is None:
                        from time import perf_counter_ns
                        action_review_deadline_ns = perf_counter_ns() + action_review["budget_ms"] * 1_000_000
                    if type(action_review_deadline_ns) is not int or action_review_deadline_ns <= 0:
                        raise ValueError("action_review_deadline_invalid")
                    timing_context.update(action_review=action_review,
                        action_review_deadline_ns=action_review_deadline_ns)
                declared = (request.get("metadata") or {}).get("decision_check") if isinstance(request.get("metadata", {}), dict) else None
                checked = validate_decision_check(decision_check)
                embedded = validate_decision_check(declared)
                if checked is not None and embedded is not None and checked != embedded:
                    raise ValueError("decision_check conflicts with request metadata")
                checked = checked if checked is not None else embedded
                if function_memory_grounding is not None and checked is not None:
                    raise ValueError("function_memory_grounding_decision_check_unsupported")
                if checked is not None:
                    validate_execution_request_id(execution_request_id)
                    if checked["phase"] == "before_action" and operation != "execute_recognition_plan":
                        raise ValueError("decision_check before_action only supports execute_recognition_plan")
                    timing_context.update(decision_check=checked, execution_request_id=execution_request_id)
                if request.get('selection_intent') is not None:
                    from app.learning_memory.selection_satisfaction import validate_selection_intent
                    validate_selection_intent({'kind': 'click', **request})
                    if learning_context is not None:
                        raise ValueError('selection_intent_learning_capture_unsupported')
                    if operation != 'execute_recognition_plan' or request.get('target_memory') is None:
                        raise ValueError('selection_row_name_reference_required')
                from app.core.agent_grounding_target import AgentGroundingTarget
                from app.core.visual_submit_target import VisualSubmitTarget
                from app.core.memory_grounding_target import MemoryGroundingTarget
                if memory_target is not None and (operation != "execute_recognition_plan"
                        or type(memory_target) is not MemoryGroundingTarget
                        or memory_target.goal != request.get("goal")
                        or grounding_target is not None or keyboard_target is not None):
                    raise ValueError("internal memory grounding target mismatch")
                if (memory_target is not None and request.get("target_memory") is not None
                        and memory_target.reference != request["target_memory"]):
                    raise ValueError("internal memory grounding reference mismatch")
                if memory_action is not None and (operation != "execute_recognition_plan"
                        or request.get("target_memory") is None or not isinstance(memory_action, dict)
                        or memory_action.get("field_goal", memory_action.get("goal")) != request.get("goal")):
                    raise ValueError("internal memory action mismatch")
                if memory_bindings is not None and (operation != "execute_recognition_plan"
                        or request.get("target_memory") is None or not isinstance(memory_bindings, dict)):
                    raise ValueError("internal memory bindings mismatch")
                if grounding_target is not None and (operation != "execute_recognition_plan"
                        or type(grounding_target) not in {AgentGroundingTarget, VisualSubmitTarget}
                        or grounding_target.goal != request.get("goal")
                        or keyboard_target is not None):
                    raise ValueError("internal agent grounding target mismatch")
                from app.core.local_control_target import LocalControlTarget
                if control_target is not None and (operation != "execute_recognition_plan"
                        or not isinstance(control_target, LocalControlTarget)):
                    raise ValueError("internal control target requires a recognition click")
                if focus_target is not None:
                    from app.core.local_text_focus import LocalTextFocusTarget, VisualTextFocusTarget
                    if (operation != "execute_recognition_plan" or type(focus_target) not in {LocalTextFocusTarget, VisualTextFocusTarget}
                            or focus_target.handle != target_window_handle or focus_target.pid != target_process_id):
                        raise ValueError("internal text focus target mismatch")
                if type(include_observation) is not bool:
                    raise TypeError("include_observation must be bool")
                if observation_wait_ms is not None:
                    resolve_render_grace_ms("", observation_wait_ms)
                if observation_wait_ms and not include_observation:
                    raise ValueError("observation wait requires include_observation")
                if type(target_window_handle) is not int or target_window_handle <= 0 or type(target_process_id) is not int or target_process_id <= 0:
                    raise ValueError("local step requires a valid HWND and PID")
                request = _validated_request(operation, request)
                if operation == "drag" or drag_target is not None:
                    from app.execution.local_drag_action import SessionDragTarget
                    if (operation != "drag" or type(drag_target) is not SessionDragTarget
                            or drag_target.request != request
                            or drag_target.target.get("handle") != target_window_handle
                            or drag_target.target.get("process_id") != target_process_id):
                        raise ValueError("drag_session_target_required")
                    timing_context["drag_target"] = drag_target
                if keyboard_target is not None:
                    from app.core.local_keyboard_target import LocalKeyboardTarget, VisualKeyboardTarget
                    if type(keyboard_target) not in {LocalKeyboardTarget, VisualKeyboardTarget}:
                        raise ValueError("internal keyboard field target mismatch")
                    actual_identity = (keyboard_target.window_identity if type(keyboard_target) is VisualKeyboardTarget else
                        {"handle": keyboard_target.snapshot.identity.window_handle,
                         "process_id": keyboard_target.snapshot.identity.process_id})
                    if actual_identity["handle"] != target_window_handle or actual_identity["process_id"] != target_process_id:
                        raise ValueError("internal keyboard field target mismatch")
                    keyboard_target.validate_command(operation, request)
                timing_context["observation_wait_ms"] = (resolve_render_grace_ms(
                    local_action_observation_kind(operation, request), observation_wait_ms)
                    if include_observation else 0)
                timing_context["observation_condition"] = validate_condition(
                    observation_condition, timing_context["observation_wait_ms"])
                review_step = (next(step for step in action_review["plan"]["steps"]
                    if step["step_id"] == action_review["step_id"]) if action_review is not None else None)
                submitted_visual = bool(review_step is not None
                    and review_step["action"]["kind"] == "input_sequence"
                    and review_step["action"].get("submit_search") is True
                    and type(grounding_target) is VisualSubmitTarget
                    and grounding_target._context == action_review)
                timing_context["memory_transition"] = (
                    function_memory_grounding is not None and observation_wait_ms is None
                    and observation_condition is None and learning_context is None)
                timing_context["adaptive_observation"] = bool(
                    observation_wait_ms is None and timing_context["observation_wait_ms"] >= 400
                    and observation_condition is None and action_review is not None
                    and action_review["plan"]["schema_version"] == "task_plan.v3"
                    and (review_step["action"]["kind"] == "click" or submitted_visual)
                    and review_step["verification"]["kind"] == "agent_judgment"
                    and "wait_policy" not in review_step["verification"]
                    and learning_context is None and memory_target is None
                    and not any(request.get(key) is not None for key in
                                ("capture_roi", "target_memory", "selection_intent")))
                timing_context["probe_toggle"] = (
                    include_observation and observation_wait_ms is None and observation_condition is None
                    and standalone_grounding is False and action_review is None and checked is None
                    and focus_target is None and control_target is None and keyboard_target is None
                    and learning_context is None and memory_target is None and function_memory_grounding is None
                    and automatic_click_candidate(operation, request))
                # 显式局部变化仍走原有逻辑，不依赖可访问性角色。
                if (standalone_grounding is True and type(grounding_target) is AgentGroundingTarget
                        and action_review is None and focus_target is None and observation_wait_ms is None
                        and timing_context["observation_wait_ms"] >= 400):
                    timing_context["standalone_grounding"] = grounding_target
                if submitted_visual and timing_context["adaptive_observation"]:
                    timing_context["adaptive_submit_target"] = grounding_target
            with timer.step("coordinator_begin"):
                self._begin("idle")
            configuration = None
            model_preparation_owned = False
            try:
                with timer.step("host_preparation"):
                    with self._guard:
                        if self._automatic_safety_interception:
                            raise self._error("one_time_authority_required",
                                "automatic safety interception is enabled; use the confirmed LiveController path")
                        if self._runtime is not None or self._attached or self._learning_binding is not None:
                            raise self._error("local_step_unavailable", "cancel the current runtime before a local non-learning step")
                        if self._model_service is not None:
                            raise self._error("model_service_cleanup_pending", "release the previous model owner before a local step")
                    self._require_host_ready(require_unattached=True)
                if (operation == "execute_recognition_plan" and request.get("target_memory") is not None
                        and grounding_target is None and memory_target is None
                        and not (function_memory_grounding is not None and memory_resolution is not None)):
                    with timer.step("memory_resolution"):
                        memory_target, memory_resolution = self.prepare_memory_grounding(
                            target_window_handle=target_window_handle, target_process_id=target_process_id,
                            request=request, action=memory_action, memory_bindings=memory_bindings)
                if memory_resolution is not None:
                    timing_context["memory_resolution"] = deepcopy(memory_resolution)
                    if memory_target is None and memory_resolution.get("status") in {"miss", "ambiguous", "unsupported"}:
                        if function_memory_grounding is not None:
                            timing_context["function_memory_grounding_blocked"] = True
                        else:
                            if request.get('selection_intent') is not None:
                                raise ValueError('selection_unique_current_row_required')
                            request = deepcopy(request)
                            request["goal"] = memory_resolution.get("grounding_goal", request["goal"])
                            request.pop("target_memory", None)
                prepare_model = (operation == "execute_recognition_plan" and self._uses_production_factory
                                 and grounding_target is None and memory_target is None
                                 and function_memory_grounding is None)
                if prepare_model:
                    with timer.step("configuration_load"):
                        from app.vision.configuration import load_formal_vision_configuration
                        from app.vision.model_service import freeze_model_service
                        configuration = load_formal_vision_configuration(self._vision_config_path)
                        frozen = freeze_model_service(configuration)
                    if frozen is not None:
                        model_preparation_owned = True

                        def prepare(stage):
                            with self._guard:
                                stage["mode"] = "reuse" if (self._keep_models_loaded
                                    and frozen in self._resident_model_services) else "prepare"
                            return self._prepare_model_service_on_owner(frozen)

                        _timed_owner_call(self._owner, timer, "model_prepare_or_reuse", prepare)
                return _timed_owner_call(self._owner, timer, "owner_dispatch",
                    lambda stage: self._execute_local_step_on_owner(target_window_handle,
                        target_process_id, operation, request, configuration, timing_context=timing_context,
                        control_target=control_target, keyboard_target=keyboard_target,
                        focus_target=focus_target, grounding_target=grounding_target, memory_target=memory_target,
                        learning_context=learning_context),
                    includes="local_step_timings")
            finally:
                try:
                    if model_preparation_owned:
                        with timer.step("model_release"):
                            self._release_model_service()
                finally:
                    with timer.step("coordinator_end"):
                        self._end()
        except BaseException as error:
            failure = error
            raise
        finally:
            try:
                _persist_invocation(self._runtime_output_root, timing_context, timer, operation, failure)
            except Exception as timing_error:
                # 计时落盘失败不得替换原动作或清理异常；不输出可能含私密内容的异常消息。
                if failure is None:
                    raise
                failure.add_note("local step timing persistence failed: " + type(timing_error).__name__)

    def _execute_local_step_on_owner(self, handle, pid, operation, request, configuration=None,
                                     *, timing_context, control_target=None, keyboard_target=None, focus_target=None,
                                     grounding_target=None, memory_target=None, learning_context=None):
        timer = RuntimeTimer(contract_version="local_step_owner_timing_v1")
        try:
            from app.vision.configuration import pinned_vision_configuration
            from app.core.local_control_target import local_control_target_scope
            from app.core.local_keyboard_target import local_keyboard_target_scope
            from app.core.local_text_focus import local_text_focus_scope, visual_text_focus_scope, VisualTextFocusTarget
            from app.core.agent_grounding_target import agent_grounding_scope
            from app.core.memory_grounding_target import memory_grounding_scope
            if request.get('selection_intent') is not None and not timing_context.get("function_memory_grounding_blocked"):
                if memory_target is None or not memory_target.selection_enabled or control_target is not None:
                    raise ValueError('selection_context_required')
                state = memory_target.selection_preflight()
                timing_context['selection_preflight'] = state
                if state['selected'] is False:
                    control_target = memory_target.selection_control()
            capture_scope = nullcontext()
            if learning_context is not None:
                from app.learning_memory.learning_observation_capture import learning_capture_scope
                capture_scope = learning_capture_scope(self, learning_context)
            focus_scope = (visual_text_focus_scope(focus_target) if type(focus_target) is VisualTextFocusTarget
                else local_text_focus_scope(focus_target))
            from app.core.settled_observation_scope import function_memory_observation_eligible
            shared_memory = (not timing_context.get('function_memory_grounding_blocked')
                and function_memory_observation_eligible(request,
                    timing_context.get('function_memory_grounding'), memory_target))
            shared_observation = (operation == 'execute_recognition_plan'
                and timing_context.get('include_observation') is True
                and timing_context.get('observation_condition') is None
                and timing_context.get('decision_check') is None and learning_context is None
                and control_target is None and keyboard_target is None and (memory_target is None or shared_memory)
                and (focus_target is None or type(focus_target) is VisualTextFocusTarget))
            with _local_operator_step_scope(), local_control_target_scope(control_target), local_keyboard_target_scope(keyboard_target), focus_scope, agent_grounding_scope(grounding_target), memory_grounding_scope(memory_target), (pinned_vision_configuration(configuration) if configuration else nullcontext()), capture_scope:
                return self._perform_local_step_on_owner(handle, pid, operation, request, timer, timing_context,
                    shared_observation=shared_observation)
        finally:
            timing_context["local_step_timings"] = {**timer.to_dict(), "scope": "owner_execution",
                "inclusive": True, "nested_timings_additive": False}

    def _perform_local_step_on_owner(self, handle, pid, operation, request, timer, timing_context,
                                    *, shared_observation=False):
        def cancelled():
            predicate = timing_context.get("input_cancelled")
            value = False if predicate is None else predicate()
            if type(value) is not bool:
                raise ValueError("input_cancel_state_unknown")
            return value or self._cancel_wait.is_set() or self._shutdown

        with timer.step("binding_identity"):
            manager = self._windows()
            bound = manager.bind_window_by_handle(handle)
            reader = WindowsNativeIdentityReader(window_manager=manager)
            identity = validate_native_identity_fact(reader.read_identity(handle),
                target_window_handle=handle, expected_process_id=pid)
            if identity is None or bound is None or bound.handle != handle or bound.process_id != pid:
                raise ValueError("local step target identity mismatch")
            window_rect = _window_rect(bound)
        step_id = "local-step-" + uuid4().hex
        output = self._runtime_output_root / "local-direct-steps" / step_id
        output.mkdir(parents=True, exist_ok=False)
        report = {"contract_version": "local_direct_step_v1", "step_id": step_id,
                  "started_at": _now(), "operation": operation, "target_identity": identity,
                  "target_window_geometry": {"coordinate_space": "screen_pixels", "rect_format": "ltrb",
                                             "rect": list(window_rect)},
                  "automatic_safety_interception": False, "one_time_authority_required": False,
                  "learning_enabled": False, "phase": "preparing", "request": _audit_request(request),
                  "effect_verified": False, "automatic_retry_allowed": False}
        if "memory_resolution" in timing_context:
            report["memory_resolution"] = deepcopy(timing_context["memory_resolution"])
        timing_context.update(report=report, output=output)
        failure = None
        from app.core.settled_observation_scope import before_capture_sharing_eligible
        shared_before = before_capture_sharing_eligible(request, shared_observation=shared_observation,
            function_memory_grounding=timing_context.get('function_memory_grounding'))
        roi = None

        def publish_before(captured):
            if cancelled():
                raise ValueError('before_capture cancelled')
            with timer.step('capture_hash', source='same_invocation_live_capture'):
                copied = _copy_before_capture(captured, output, request, identity, window_rect)
            if cancelled():
                raise ValueError('before_capture cancelled')
            report.update(capture=copied, before_capture_status='captured')
            with timer.step('report_persist', phase='before_input'):
                _write_report(output, report)

        try:
            if shared_before:
                report['before_capture_status'] = 'pending'
            else:
                with timer.step("capture_hash"):
                    from app.api.models.request import ROIModel
                    roi = ROIModel.model_validate(request["capture_roi"]) if request.get("capture_roi") else None
                    capture = ScreenshotService(window_manager=manager, capture_dir=output / "captures").capture_window(
                        roi=roi, focus_window=False, purpose="local-direct-no-learning")
                    _validate_coordinates(request, capture)
                    image_path = Path(capture["image_path"])
                    report["capture"] = {**capture, "sha256": sha256(read_artifact_bytes(image_path)).hexdigest(),
                        "frame_id": "before_input", "observation_stage": "before_input"}
            if timing_context.get("function_memory_grounding_blocked"):
                from app.function_memory.grounding import reject_memory_grounding
                return reject_memory_grounding(report, timing_context["function_memory_grounding"],
                    timing_context["memory_resolution"])
            condition = timing_context.get("observation_condition")
            if request.get('selection_intent') is not None and timing_context['selection_preflight']['selected'] is True:
                from app.core.memory_grounding_target import current_memory_grounding
                proof = current_memory_grounding().selection_effect(action_executed=False)
                report.update(phase='returned', status='completed', action_executed=False,
                    row_selection_proof=proof, capture=deepcopy(proof['before']['frame']),
                    observation={'status': 'captured', 'capture': deepcopy(proof['after']['frame']),
                                 'source': 'row_selection', 'authorizes_action': False},
                    response={'success': True, 'data': {'result': {'row_selection_proof': deepcopy(proof),
                              'execution_path': {'action_executed': False}}}})
                return report
            if condition is not None:
                with timer.step("observation_condition_baseline"):
                    probe = UIATextConditionProbe(condition, manager, reader, identity)
                    baseline = probe()
            # 范围内只有此会话的原路由可执行；无一次性凭据、无默认/跨会话放行。
            with _local_operator_input_scope(manager=manager, identity_reader=reader, identity=identity,
                    window_rect=window_rect,
                    enabled=lambda: not self._automatic_safety_interception and not self._shutdown
                                    and not cancelled()):
                report["phase"] = "dispatching"
                if 'selection_dispatch_boundary' in timing_context:
                    timing_context['selection_dispatch_boundary']()
                with timer.step("report_persist", phase="dispatching"):
                    _write_report(output, report)
                with timer.step("route_call", inclusive=True):
                    checked = timing_context.get("decision_check")
                    execution_id = timing_context.get("execution_request_id")
                    from app.execution.popup_decision import popup_decision_scope
                    from app.execution.action_review import action_review_scope
                    observation_scope = nullcontext()
                    toggle_probe = None
                    if shared_observation:
                        from app.api import action
                        from app.core.settled_observation_scope import _settled_observation_scope
                        if timing_context.get("probe_toggle"):
                            from .toggle_observation import ToggleProbe
                            toggle_probe = ToggleProbe(manager, handle, pid, window_rect)
                        observation_scope = _settled_observation_scope(owner=self, manager=manager,
                            identity=identity, window_rect=window_rect, step_id=step_id, request=request,
                            caller=action.execute_recognition_plan, verifier=action.verifier,
                            toggle_probe=toggle_probe,
                            before_capture=publish_before if shared_before else None,
                            function_memory_grounding=timing_context.get('function_memory_grounding') if shared_before else None)
                    drag_scope = nullcontext()
                    if operation == "drag":
                        from app.execution.local_drag_action import session_drag_scope
                        drag_scope = session_drag_scope(timing_context["drag_target"], manager, identity,
                            window_rect, report["capture"], cancelled)
                    with drag_scope, _typing_route_scope(operation, report) as typing_scope, \
                            execution_decision_scope(getattr(self, "_decision_service", None),
                            decision_check=checked, execution_request_id=execution_id,
                            request_id="decision-before-" + execution_id if execution_id else None,
                            step_id=step_id, evidence_root=output / "decision-evidence") as decision_scope, \
                            popup_decision_scope(None if timing_context.get("function_memory_grounding") is not None
                                else getattr(self, "_decision_service", None),
                                execution_request_id=execution_id or step_id, step_id=step_id,
                                evidence_root=output / "decision-evidence") as popup_scope, \
                            action_review_scope(getattr(self, "_decision_service", None),
                                context=(None if timing_context.get("function_memory_grounding") is not None
                                    else timing_context.get("action_review")),
                                deadline_ns=timing_context.get("action_review_deadline_ns"),
                                cancelled=cancelled) as review_scope, observation_scope:
                        report["response"] = _post_action(operation, request, manager)
                        if decision_scope is not None and decision_scope["result"] is not None:
                            report["decision_judgment"] = deepcopy(decision_scope["result"])
                        if popup_scope["result"] is not None:
                            report["popup_decision_judgment"] = deepcopy(popup_scope["result"])
                        if review_scope is not None and review_scope["assessment"] is not None:
                            report["action_assessment"] = deepcopy(review_scope["assessment"])
                            if review_scope.get('main_pre_action_review') is not None:
                                report['main_pre_action_review'] = deepcopy(review_scope['main_pre_action_review'])
            if shared_before and report.get('before_capture_status') != 'captured':
                report['before_capture_status'] = 'unavailable'
                if report['response'].get('success') is True:
                    raise ValueError('before_capture publication missing after route success')
            # 进入原路由后可能已产生部分输入，失败返回不能证明没有副作用。
            report["phase"] = "returned" if report["response"].get("success") is True else "result_unknown"
            if request.get('selection_intent') is not None:
                from app.core.memory_grounding_target import current_memory_grounding
                data = report['response'].get('data') or {}
                actual = data.get('result', data)
                report['action_executed'] = actual.get('execution_path', {}).get('action_executed', actual.get('action_executed'))
                if report['action_executed'] is True and report['phase'] == 'returned':
                    try:
                        proof = current_memory_grounding().selection_effect(action_executed=True)
                        report['row_selection_proof'] = proof
                        actual['row_selection_proof'] = deepcopy(proof)
                    except Exception as error:
                        # 已发生输入保持真实事实；效果未知不能重放。
                        report['status'] = 'failed'
                        report['selection_error'] = getattr(error, 'reason_code', str(error))
                else:
                    report['status'] = 'failed'
            response_data = report["response"].get("data") or {}
            from app.core.recognition_dispatch import recognition_plan_rejected_before_dispatch
            if (operation == "execute_recognition_plan"
                    and recognition_plan_rejected_before_dispatch(report["response"])):
                report.update(phase="not_dispatched", action_executed=False)
            elif operation in {'type_text', 'press_key'}:
                _adopt_type_text_no_dispatch(report, request, window_rect, typing_scope)
            elif operation == "drag":
                from app.execution.local_drag_action import drag_rejected_before_dispatch
                if drag_rejected_before_dispatch(report["response"]):
                    report.update(phase="not_dispatched", action_executed=False)
            elif (report["response"].get("success") is False and isinstance(response_data, dict)
                    and response_data.get("dispatch_status") == "not_dispatched"
                    and response_data.get("decision_judgment") is not None
                    and (response_data.get("execution_path") or {}).get("action_executed") is False):
                report["phase"] = "not_dispatched"
            elif (operation == "scroll" and report["response"].get("success") is False
                    and isinstance(response_data, dict)
                    and isinstance(report["response"].get("error"), dict)
                    and report["response"]["error"].get("code") == "scroll_precondition_rejected"
                    and response_data.get("dispatch_status") == "not_dispatched"
                    and response_data.get("scrolled") is False
                    and response_data.get("input_started") is False
                    and isinstance(response_data.get("precondition_decision"), dict)
                    and response_data["precondition_decision"].get("decision") == "REJECT"):
                report["phase"] = "not_dispatched"
            if timing_context.get("include_observation"):
                # 结果和后图同次回传；观察失败不能重放已经可能派发的动作。
                with timer.step("post_action_observation"):
                    try:
                        wait_ms = timing_context.get("observation_wait_ms", 0)
                        condition_result = None
                        adaptive_result = None
                        memory_result = None
                        memory_observation = None
                        capability = timing_context.get("function_memory_grounding")
                        memory_transition = False
                        standalone = timing_context.get("standalone_grounding")
                        # 使用同次路由发布的完整前图，只有已确认派发的点击适用。
                        standalone_transition = (shared_before and standalone is not None and standalone.input_claimed
                            and ((response_data.get("result") or {}).get("execution_path") or {}).get("action_executed") is True)
                        toggle_transition = (toggle_probe is not None and report["phase"] == "returned"
                            and toggle_probe.matches_dispatch(response_data.get("result") or {}))
                        if capability is not None and wait_ms > 0:
                            from app.function_memory.observation import (
                                memory_result_observation_context, memory_transition_matches, observe_memory_result,
                            )
                            memory_observation = memory_result_observation_context(capability, report)
                            if memory_observation is None and timing_context.get("memory_transition"):
                                memory_transition = memory_transition_matches(capability._command, report)
                        if condition is not None:
                            after, condition_result = observe_until_condition(probe,
                                lambda: _capture_observation(manager, reader, identity, handle, pid, output, roi),
                                baseline, timeout_ms=wait_ms, cancel=self._cancel_wait, clock=perf_counter, condition=condition)
                            condition_result["expected"] = condition
                        elif memory_observation is not None:
                            after, memory_result = observe_memory_result(
                                timing_context["function_memory_grounding"], report,
                                lambda: _capture_observation(manager, reader, identity, handle, pid, output, roi),
                                library_root=self._memory_library_root, timeout_ms=wait_ms,
                                cancelled=cancelled, wait=self._cancel_wait.wait, clock=perf_counter)
                        elif report["phase"] == "returned" and (standalone_transition or toggle_transition
                                or memory_transition or timing_context.get("adaptive_observation")):
                            from .adaptive_observation import observe_after_transition
                            submit_target = timing_context.get("adaptive_submit_target")
                            if submit_target is not None:
                                from .input_sequence import _completed_visual_submit
                                submit = _completed_visual_submit(report, timing_context["action_review"]["attempt_id"])
                                value = submit_target._value
                                if (not submit_target._performed or submit is None
                                        or submit.get("value_request_sha256") != value["assessment"]["request_sha256"]
                                        or submit.get("input_receipt_sha256") != value["request"]["action"]["input_receipt_sha256"]):
                                    raise ValueError("input_sequence_adaptive_submit_invalid")
                            after, adaptive_result = observe_after_transition(
                                lambda: _capture_observation(manager, reader, identity, handle, pid, output, roi),
                                before=report["capture"], timeout_ms=wait_ms, cancel=self._cancel_wait,
                                **({"toggle": toggle_probe} if toggle_transition else {}),
                                clock=perf_counter, cancelled=cancelled)
                        else:
                            if wait_ms and self._cancel_wait.wait(wait_ms / 1000):
                                raise ValueError("post-action observation cancelled")
                            after = _capture_observation(manager, reader, identity, handle, pid, output, roi)
                        after = {**after, "frame_id": "after_settled",
                            "observation_stage": ("after_condition_wait" if condition else
                                "after_function_memory_condition" if memory_result is not None else
                                "after_transition_observation" if adaptive_result is not None else "after_render_wait"),
                            "render_grace_ms": 0 if memory_result is not None else wait_ms,
                            "render_completion_verified": False}
                        report["observation"] = {"status": "captured", "capture": after,
                            "source": "post_action", "authorizes_action": False,
                            "readiness": "unassessed", "render_grace_ms": 0 if memory_result is not None else wait_ms,
                            "automatic_retry_allowed": False}
                        if condition_result is not None:
                            report["observation"].update(condition=condition_result, readiness=condition_result["status"])
                        if adaptive_result is not None:
                            report["observation"]["adaptive_wait"] = adaptive_result
                        if toggle_probe is not None and toggle_probe.diagnostics:
                            report["observation"]["toggle_diagnostics"] = toggle_probe.diagnostics
                        if memory_result is not None:
                            after["observation_budget_ms"] = wait_ms
                            report["observation"].update(function_memory_wait=memory_result,
                                observation_budget_ms=wait_ms, readiness=memory_result["status"])
                    except Exception as error:
                        if report["phase"] == "returned":
                            report["phase"] = "returned_observation_unavailable"
                        elif report["phase"] != "not_dispatched":
                            report["phase"] = "result_unknown"
                        report["observation"] = {"status": "unavailable", "error_type": type(error).__name__,
                            "error_code": error.reason if isinstance(error, CaptureVisibilityError) else
                                getattr(error, "reason_code", "post_action_observation_failed"),
                            "next_action": "capture_current_state_without_replaying_input",
                            "authorizes_action": False, "readiness": "unknown", "automatic_retry_allowed": False}
                        recovery = observe_recovery_windows(manager, identity)
                        report["observation"]["recovery"] = recovery
                        if recovery["status"] == "candidates_available":
                            report["observation"]["next_action"] = "inspect_recovery_windows_then_select_and_capture"
                        elif recovery["status"] == "process_not_running":
                            # 进程消失可解释缺图，但不证明正常退出或任务成功，也不能重放输入。
                            report["observation"]["error_code"] = "target_process_not_running"
                            report["observation"]["next_action"] = "review_task_effect_without_replaying_input"
            checked = timing_context.get("decision_check")
            if checked is not None and checked["phase"] == "after_action":
                with timer.step("post_action_decision_judgment"):
                    execution_id = timing_context["execution_request_id"]
                    report["decision_judgment"] = evaluate_post_action(getattr(self, "_decision_service", None),
                        request_id="decision-after-" + execution_id, execution_request_id=execution_id,
                        decision_check=checked, receipt=report)
                    report["effect_verified"] = report["decision_judgment"].get("effect_verified") is True
            return report
        except Exception as error:
            failure = error
            phase = "result_unknown" if report["phase"] == "dispatching" else "failed"
            report.update(phase=phase, error_type=type(error).__name__, error="local_step_failed")
            raise
        finally:
            if shared_before and report.get('before_capture_status') != 'captured':
                report['before_capture_status'] = 'unavailable'
            report.update(finished_at=_now(), local_input_scope_closed=True)
            try:
                with timer.step("report_persist", phase="finished"):
                    _write_report(output, report)
            except Exception as persistence_error:
                if failure is None:
                    raise
                failure.add_note("local step report persistence failed: " + type(persistence_error).__name__)


def _copy_before_capture(capture, output, request, identity, window_rect):
    from io import BytesIO
    import os
    from PIL import Image

    width, height = window_rect[2] - window_rect[0], window_rect[3] - window_rect[1]
    if (not isinstance(capture, dict) or not isinstance(capture.get('image_path'), str)
            or capture.get('window_rect') != list(window_rect) or capture.get('roi') is not None
            or capture.get('image_width') != width or capture.get('image_height') != height
            or (capture.get('capture_visibility') or {}).get('allowed') is not True
            or (capture.get('capture_visibility') or {}).get('coordinate_space') != 'window'
            or (capture.get('capture_visibility') or {}).get('bound_window_handle') != identity['target_window_handle']):
        raise ValueError('before_capture window binding invalid')
    _validate_coordinates(request, capture)
    source = resolved_artifact_path(capture['image_path'], strict=True)
    if artifact_io_path(source).stat().st_size > 20 * 1024 * 1024:
        raise ValueError('before_capture image too large')
    data = read_artifact_bytes(source)
    digest = sha256(data).hexdigest()
    if len(data) > 20 * 1024 * 1024 or capture.get('sha256') not in (None, digest):
        raise ValueError('before_capture hash mismatch')
    with Image.open(BytesIO(data)) as image:
        if image.format != 'PNG' or image.size != (width, height) or getattr(image, 'is_animated', False):
            raise ValueError('before_capture PNG binding invalid')
        image.verify()
    target = unique_image_artifact_path(output / 'captures', ['before-input', digest])
    artifact_io_path(target.parent).mkdir(parents=True, exist_ok=True)
    # 不重编码；独立步骤保留原字节，避免公共截图目录的保留上限删掉前图。
    with artifact_io_path(target).open('xb') as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    return {**deepcopy(capture), 'image_path': str(target), 'sha256': digest,
        'frame_id': 'before_input', 'observation_stage': 'before_input',
        'source_image_path': str(source), 'source': 'same_invocation_live_capture'}


def _capture_observation(manager, reader, identity, handle, pid, output, roi):
    def check_identity():
        current = validate_native_identity_fact(reader.read_identity(handle),
            target_window_handle=handle, expected_process_id=pid)
        if current is None or current != identity:
            raise ValueError("post-action observation target identity changed")

    check_identity()
    capture = ScreenshotService(window_manager=manager, capture_dir=output / "observations").capture_window(
        roi=roi, focus_window=False, purpose="local-direct-post-action")
    check_identity()
    return {**capture, "sha256": sha256(read_artifact_bytes(capture["image_path"])).hexdigest(),
            "observed_at": _now()}


def _timed_owner_call(owner, timer, name, callback, **metadata):
    with timer.step(name, inclusive=True, **metadata):
        stage = timer.steps[-1]
        queued_at = perf_counter()

        def run():
            stage["queue_wait_ms"] = round((perf_counter() - queued_at) * 1000, 3)
            return callback(stage)

        return owner.call(run)


def _persist_invocation(root, context, timer, operation, failure):
    # 外层包含 owner 和原路由的内层耗时，不能把两层 total 再相加。
    timings = {**timer.to_dict(), "scope": "execute_local_step", "inclusive": True,
        "nested_timings_additive": False, "final_timing_sync_excluded": True}
    fields = {"invocation_id": context["invocation_id"], "invocation_timings": timings,
        "invocation_status": "returned" if failure is None else "raised"}
    if failure is not None:
        fields["invocation_error_type"] = type(failure).__name__
    if "local_step_timings" in context:
        fields["local_step_timings"] = context["local_step_timings"]
    if "report" in context:
        context["report"].update(fields)
        # 最后一笔只同步已结束的计时，不递归测量自身的序列化与写入。
        _write_report(context["output"], context["report"])
    else:
        allowed = {"execute_recognition_plan", "type_text", "scroll", "press_key", "drag"}
        report = {"contract_version": "local_step_invocation_v1", **fields,
            "operation": operation if type(operation) is str and operation in allowed else "unsupported"}
        output = root / "local-direct-invocations" / context["invocation_id"]
        output.mkdir(parents=True, exist_ok=False)
        (output / "invocation.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _validate_coordinates(request, capture):
    size = capture.get("window_size") or {"width": capture["image_width"], "height": capture["image_height"]}
    roi = capture.get("roi") or {"x": 0, "y": 0, **size}
    for key, extent in (("x", "width"), ("y", "height")):
        point = request.get(key)
        if point is not None and (type(point) is not int or not 0 <= point < size[extent]
                or not roi[key] <= point < roi[key] + roi[extent]):
            raise ValueError("local action point is outside the current screenshot")
    for endpoint in ("start", "end"):
        if isinstance(request.get(endpoint), dict):
            _validate_coordinates(request[endpoint], capture)


def _post_action(operation, request, manager):
    from fastapi import FastAPI
    import httpx
    from app.api import action
    from app.api.models.request import ExecuteRecognitionPlanRequest, ScrollRequest, TypeTextRequest
    from app.execution.local_action_contract import LocalKeyRequest
    from app.execution.local_keyboard_action import press_local_key
    from app.execution.local_action_contract import LocalDragRequest
    from app.execution.local_drag_action import drag_local_action
    if action.window_manager is not manager:
        raise ValueError("local route and coordinator must share the bound window manager")
    model, handler = {"type_text": (TypeTextRequest, action.type_text),
                      "press_key": (LocalKeyRequest, press_local_key),
                      "scroll": (ScrollRequest, action.scroll),
                      "drag": (LocalDragRequest, drag_local_action),
                      "execute_recognition_plan": (ExecuteRecognitionPlanRequest, action.execute_recognition_plan)}[operation]
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    typing_route = {}

    @app.post("/action/" + operation)
    async def endpoint(payload: dict):
        # 保持 Windows COM/窗口访问在当前串行 owner，不让 FastAPI 切换到工作线程。
        validated = model.model_validate(payload)
        if operation not in {'type_text', 'press_key'}:
            return handler(validated).model_dump()
        # 仅实际原路由同次返回可产生凭证，公开 JSON 或替换 _post_action 不能重新盖章。
        before = manager.get_bound_window()
        binding = (before.handle, before.process_id, _window_rect(before)) if before is not None else None
        value = handler(validated).model_dump()
        after = manager.get_bound_window()
        if (_TYPE_ROUTE_SCOPE.get() is not None and binding is not None and after is not None
                and binding == (after.handle, after.process_id, _window_rect(after))):
            typing_route['response'] = _TypeTextRouteResponse(deepcopy(value), request=request,
                bound=after, _issuer=_TYPE_ROUTE_ISSUER)
        return value

    async def send():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://local-operator") as client:
            response = await client.post("/action/" + operation, json=request)
            response.raise_for_status()
            return response.json()

    response = asyncio.run(send())
    original = typing_route.get('response')
    return original if original is not None and original == response else response


def _audit_request(request):
    value = deepcopy(request)
    text = value.pop("text", None)
    if text is not None:
        value["text_length"] = len(text)
        value["text_sha256"] = sha256(text.encode("utf-8")).hexdigest()
    return value


def _now():
    return datetime.now(timezone.utc).isoformat()


def _write_report(output, report):
    (output / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
