"""本地执行会话：保留原输入门禁，人工示范使用独立功能录制控制。"""
from datetime import datetime, timezone
from copy import deepcopy
import argparse
import hashlib
import json
import os
from pathlib import Path
import secrets
import sys
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.runtime_activity import (start_runtime_status, close_runtime_status,
    status_base, observe_plan_status, observe_direct_status, explain_status)


def now():
    return datetime.now(timezone.utc).isoformat()


def write(path, data):
    from app.core.json_snapshot import write_json_snapshot
    write_json_snapshot(path, data)


def sync_function_learning_status(report, library_root):
    """Function opt-in is separate from the retired recording-mode flag."""
    from app.function_memory.automation_settings import learning_enabled
    enabled = learning_enabled(library_root)
    changed = report.get("function_learning_enabled") is not enabled
    report["function_learning_enabled"] = enabled
    report["automatic_learning"] = {"enabled": enabled}
    return changed


def record_task_plan_snapshot(report, snapshot, *, clear_error=False):
    """Publish a detached view of the maintained execution plan, after success."""
    report["task_plan_run"] = deepcopy(snapshot)
    observe_plan_status(snapshot)
    if clear_error:
        report.pop("task_plan_runtime_error", None)


def record_task_plan_control(report, runtime, request, request_id, *, before_control=None):
    result = runtime.control(request, request_id, before_control=before_control)
    record_task_plan_snapshot(report, result,
        clear_error=request["action"] in {"start", "continue"})
    return result


def recording_session_idle(coordinator, workflow_runtime, task_plan_runtime, agent_jobs, target):
    """Read existing execution ownership; missing/unknown state is not idle."""
    if target is None or coordinator._busy or coordinator._phase != "idle":
        return False
    if agent_jobs is not None and agent_jobs.active:
        return False
    for runtime in (workflow_runtime, task_plan_runtime):
        if runtime is None:
            return False
        run_id = runtime.runner._active_run()
        if run_id is not None:
            state = runtime.runner._load(run_id)
            if state is None or state.get("runner_state") not in {"completed", "failed", "cancelled"}:
                return False
    return True


def admit_session_control(request_id, command, *, workflow_runtime, task_plan_runtime,
                          agent_jobs, recording_runtime):
    recording_runtime.admit(request_id, command)
    workflow_runtime.admit(request_id, command)
    task_plan_runtime.admit(request_id, command)
    check_agent_command_admission(agent_jobs, command["kind"], command)


def tick_function_recording(report, runtime):
    try:
        snapshot = runtime.tick()
    except Exception as error:
        runtime.interrupt("recording_tick_failed")
        status_base("needs_attention")
        report["function_recording_error"] = {"error_type": type(error).__name__,
            "message": str(error), "automatic_retry_allowed": False}
        snapshot = runtime.status()
    if snapshot is not None:
        report["function_recording"] = deepcopy(snapshot)
    return snapshot


def _read_recording_focus_target(coordinator, adapter):
    """Read on the original owner without clearing a paused adapter's cancel.

    This does not grant input or mutate the adapter's pinned target. The normal
    runtime start/resume still performs its own input checks after preparation.
    """
    from app.agent.native_identity import validate_native_identity_fact
    from app.core.local_input_policy import _window_rect

    def read():
        with coordinator._guard:
            if coordinator._busy or coordinator._phase != "idle":
                raise PermissionError("recording_coordinator_not_idle")
        if (coordinator._automatic_safety_interception is not False or coordinator._shutdown
                or coordinator._cancel_wait.is_set()):
            raise PermissionError("recording_input_not_authorized")
        coordinator._require_host_ready(require_unattached=True)
        if (coordinator._runtime is not None or coordinator._attached
                or coordinator._factory_outcome_unknown):
            raise PermissionError("recording_coordinator_not_idle")
        manager = coordinator._windows()
        bound = manager.get_bound_window()
        if bound is None:
            raise ValueError("recording_selected_window_required")
        fact = validate_native_identity_fact(adapter._reader(manager).read_identity(bound.handle),
            target_window_handle=bound.handle, expected_process_id=bound.process_id)
        if fact is None:
            raise ValueError("recording_native_identity_unavailable")
        return {"window_identity": {"handle": bound.handle, "process_id": bound.process_id,
                    "process_create_time": fact["process_create_time"]},
                "window_rect": list(_window_rect(bound)), "native_identity": fact}

    return coordinator._owner.call(read)


def _check_recording_focus_resume(runtime):
    """Reject unsettled/unknown teaching input before acquiring foreground."""
    snapshot = runtime.status()
    if snapshot["state"] != "paused":
        raise ValueError("function_memory_recording_cannot_resume")
    if (snapshot["settlement_pending"] or snapshot["processing"] or snapshot["queue_size"]
            or snapshot["active_event_id"] is not None):
        raise ValueError("function_memory_recording_unsettled_intent")
    hook = snapshot["hook"] or {}
    pair, gesture = hook.get("pending_pair"), hook.get("pending_gesture")
    if snapshot.get("click_kind") == "auto" and hook.get("passive") is True:
        pending = pair is not False or gesture is not False
    else:
        pending = pair is not None or gesture is not None
    if (hook.get("state") != "paused" or pending
            or hook.get("swallowed_down_pending_up") is True):
        raise ValueError("function_memory_hook_cannot_resume")
    if any(row.get("dispatch_attempted") is True and row.get("action_executed") is None
           for row in snapshot["events"]):
        raise ValueError("function_memory_recording_input_unknown")


def bind_recording_foreground(coordinator, command):
    """Bind the already foreground candidate on the owner without activating it."""
    from app.execution.task_plan_contract import validate_task_plan_target
    from app.function_memory.recording_runtime import require_recording_foreground

    expected = validate_task_plan_target(command["expected_window_identity"])
    if expected["handle"] != command["handle"] or expected["process_id"] != command["process_id"]:
        raise ValueError("function_memory_recording_selected_window_changed")

    def bind():
        manager = coordinator._windows()
        require_recording_foreground(expected)
        if not any(row["handle"] == expected["handle"] and row["process_id"] == expected["process_id"]
                   and row.get("window_kind") != "desktop" for row in manager.list_visible_windows()):
            raise ValueError("function_memory_recording_foreground_unavailable")
        def check_candidate(window):
            if window.handle != expected["handle"] or window.process_id != expected["process_id"]:
                raise ValueError("function_memory_recording_selected_window_changed")
            require_recording_foreground(expected)
        window = manager.bind_window_by_handle(expected["handle"], before_bind=check_candidate)
        return {"status": "bound_foreground", "window": {**expected, "title": window.title}}

    coordinator._begin("idle")
    try:
        coordinator._require_host_ready(require_unattached=True)
        return coordinator._owner.call(bind)
    finally:
        coordinator._end()


def run_function_recording_control(coordinator, runtime, target, request, request_id=None, *, response=None):
    """Prepare the original window for an explicit authorized start/resume.

    Reuse select's preview/confirmation route on the existing owner. A browser
    button can therefore yield focus before the strict native hook is installed;
    status/pause/stop do not acquire foreground implicitly. Preparation
    evidence survives a later failure in the original control response.
    """
    from app.function_memory.recording_runtime import require_recording_foreground, validate_recording_request
    request = validate_recording_request(request)
    action = request["action"]
    if action not in {"start", "resume"}:
        return runtime.handle(request, request_id)
    runtime._allowed()
    if action == "start":
        if runtime.owns_input:
            raise ValueError("function_memory_recording_already_active")
        if (runtime.session / "function-recordings" / request["recording_id"]).exists():
            raise ValueError("function_memory_recording_id_already_used")
    else:
        _check_recording_focus_resume(runtime)
    if (type(target) is not dict or type(target.get("handle")) is not int or target["handle"] <= 0
            or type(target.get("process_id")) is not int or target["process_id"] <= 0):
        raise ValueError("function_memory_recording_selected_window_required")
    before = _read_recording_focus_target(coordinator, runtime.adapter)
    if action == "resume" and not runtime.same_recording_target(before):
        raise ValueError("function_memory_recording_target_changed")
    identity = before["window_identity"]
    if identity["handle"] != target["handle"] or identity["process_id"] != target["process_id"]:
        raise ValueError("function_memory_recording_selected_window_changed")
    expected = request.get("expected_window_identity")
    if expected is not None:
        if (expected != identity or ("process_create_time" in target
                and target["process_create_time"] != expected["process_create_time"])):
            raise ValueError("function_memory_recording_selected_window_changed")
        require_recording_foreground(expected)
        return runtime.handle(request, request_id)
    preview = coordinator.preview_selected_window_preparation(
        target_window_handle=identity["handle"], target_process_id=identity["process_id"])
    if response is not None:
        response["preparation_preview"] = deepcopy(preview)
    if (preview.get("contract_version") != "native_window_preparation_v1"
            or preview.get("source") != "selected_window" or preview.get("mode") != "focus"
            or preview.get("identity") != before["native_identity"]):
        raise ValueError("function_memory_recording_preparation_identity_changed")
    runtime._allowed()
    if action == "resume":
        _check_recording_focus_resume(runtime)
    if _read_recording_focus_target(coordinator, runtime.adapter) != before:
        raise ValueError("function_memory_recording_prepared_target_changed")
    prepared = coordinator.confirm_window_preparation(preview["preparation_id"])
    if response is not None:
        response["recording_window_preparation"] = deepcopy(prepared)
    window = prepared.get("window") or {}
    if (prepared.get("status") != "focused" or window.get("handle") != identity["handle"]
            or window.get("process_id") != identity["process_id"]):
        raise ValueError("function_memory_recording_focus_unverified")
    if _read_recording_focus_target(coordinator, runtime.adapter) != before:
        raise ValueError("function_memory_recording_prepared_target_changed")
    runtime._allowed()
    if action == "resume":
        _check_recording_focus_resume(runtime)
    return runtime.handle(request, request_id)


def close_recording_retaining_owner(runtime, report, publish_report, retry_token, *, wait=time.sleep):
    """Reuse the maintained explicit cleanup retry loop for hook resources."""
    from types import SimpleNamespace
    from app.desktop_review.session_cleanup import shutdown_retaining_owner
    def shutdown():
        try:
            runtime.close()
        finally:
            report["function_recording"] = runtime.status()
    shutdown_retaining_owner(SimpleNamespace(shutdown=shutdown), report, publish_report, retry_token, wait=wait)


def configure_recognition_startup(coordinator, args, report):
    from app.vision.recognition_source import RecognitionSourceConfig
    config = RecognitionSourceConfig.model_validate({"source": args.recognition_source,
        "delegate_profile": args.delegate_profile, "api_profile": getattr(args, "api_profile", None)})
    api_profile = None
    if config.source == "external_api":
        from app.vision.external_grounding_api import load_api_grounding_profile, ApiGroundingError
        api_profile = load_api_grounding_profile(config.api_profile)
        if not os.environ.get(api_profile.api_key_env, "").strip():
            raise ApiGroundingError("api_key_missing")
    if config.source == "local" and (args.model_directory is None or not args.model_directory.is_dir()):
        raise ValueError("local recognition requires an existing --model-directory")
    report["recognition_source"] = config.source
    report["delegate_profile"] = config.delegate_profile
    report["api_profile"] = config.api_profile
    # Agent 视觉路线不配置、加载或预热本地 VISTA。
    report["model_configuration"] = (coordinator.configure_vista_model(
        model_directory=str(args.model_directory.resolve())) if config.source == "local" else None)
    return api_profile


def prepare_models_for_source(coordinator, recognition_source):
    return (coordinator.prepare_local_step_models(prepare_ocr=True)
        if recognition_source == "local" else
        {"status": "model_not_required", "recognition_source": recognition_source})


def run_step_command(coordinator, target, command, *, workflow_bindings=None,
                     execution_request_id=None, session_directory=None):
    operation = command["operation"]
    request = command["request"]
    decision_check = command.get("decision_check")
    if decision_check is None and isinstance(request.get("metadata"), dict):
        decision_check = request["metadata"].get("decision_check")
    drag_target = None
    if operation == "drag":
        from app.execution.local_drag_action import load_session_drag_target
        if session_directory is None or execution_request_id is None:
            raise ValueError("drag_session_source_required")
        drag_target = load_session_drag_target(session_directory, request, target, execution_request_id)
    from app.function_memory.automatic_step import prepare_automatic_step
    automatic = prepare_automatic_step(coordinator, target, command, execution_request_id)
    if automatic is not None:
        request = automatic.pop("request")
    # 本地模型不支持 Agent 专用的 local_transition。显式模式仍保留原有完整等待。
    wait_ms = command.get("observation_wait_ms")
    if wait_ms is None and command.get("observation_mode") is not None:
        from app.core.observation_policy import DEFAULT_NAVIGATION_RENDER_GRACE_MS
        wait_ms = DEFAULT_NAVIGATION_RENDER_GRACE_MS
    return coordinator.execute_local_step(
        target_window_handle=target["handle"], target_process_id=target["process_id"],
        operation=operation, request=request, include_observation=True,
        **(automatic or {}),
        **({"drag_target": drag_target}
           if drag_target is not None else {}),
        **({"decision_check": decision_check}
           if decision_check is not None else {}),
        **({"execution_request_id": execution_request_id}
           if decision_check is not None or drag_target is not None else {}),
        **({"action_review": command["action_review"]} if command.get("action_review") is not None else {}),
        observation_wait_ms=wait_ms,
        **({"memory_bindings": workflow_bindings} if workflow_bindings is not None else {}),
        **({"observation_condition": command["observation_condition"]}
           if command.get("observation_condition") is not None else {}))


def run_read_text_command(capture_current, command, *, recognition_source="local", evidence_dir=None,
                          coordinator=None, target=None):
    if coordinator is not None:
        if not isinstance(target, dict):
            raise ValueError("select a target window before reading")
        return coordinator._run_prepared_target_observation(target.get("handle"), target.get("process_id"),
            lambda: run_read_text_command(capture_current, command,
                recognition_source=recognition_source, evidence_dir=evidence_dir))
    observation = dict(capture_current())
    observation.setdefault('capture_id', 'text-' + secrets.token_hex(16))
    observation.setdefault('captured_at', now())
    if evidence_dir is not None:
        from io import BytesIO
        from PIL import Image
        original = Path(observation['image_path']).read_bytes()
        digest = hashlib.sha256(original).hexdigest()
        if digest != observation.get('sha256') or not original.startswith(b'\x89PNG\r\n\x1a\n'):
            raise ValueError('read_text original PNG digest does not match capture')
        with Image.open(BytesIO(original)) as image:
            image.verify()
        directory = Path(evidence_dir)
        directory.mkdir(parents=True, exist_ok=True)
        if directory.is_symlink() or getattr(directory.lstat(), 'st_file_attributes', 0) & 0x400:
            raise ValueError('read_text evidence directory must not be a reparse point')
        retained = directory / ('read-' + secrets.token_hex(16) + '.png')
        # 独立原件先完成并核验，再交付任何读取结果；不改变截图缓存保留策略。
        with retained.open('xb') as stream:
            stream.write(original)
            stream.flush()
            os.fsync(stream.fileno())
        if retained.read_bytes() != original:
            raise ValueError('read_text persisted PNG differs from original capture')
        observation['image_path'] = str(retained.resolve())
    if recognition_source != 'local':
        return {'status': 'agent_read_required', 'recognition_source': recognition_source,
            'text': None, 'next_action': 'read_returned_original_image',
            'max_chars': command.get('max_chars', 10000), 'action_executed': False}, observation
    from app.operation.screen_reading.captured_text import read_captured_text
    result = read_captured_text(observation, max_chars=command.get('max_chars', 10000))
    return result, observation


class AgentCommandAdmissionError(ValueError):
    """仅表示活动命令门控在输入派发前拒绝了新命令。"""

    def __init__(self):
        super().__init__('agent_command_in_progress: continue, inspect or cancel the original command')

    def before_dispatch_result(self, command_id):
        return {'contract_version': 'input_admission_rejection.v1', 'command_id': command_id,
                'status': 'rejected_before_dispatch', 'reason': 'agent_command_in_progress',
                'input_attempted': False, 'action_executed': False}


def preserve_input_admission_rejection(response, error, command_id):
    # 只附加来自派发前专用异常的事实，不把普通错误改写为零输入。
    from app.vision.agent_command_jobs import AgentCommandVisionAdmissionError
    if isinstance(error, (AgentCommandAdmissionError, AgentCommandVisionAdmissionError)):
        response['result'] = error.before_dispatch_result(command_id)
    from app.core.task_plan_control_receipt import preserve_control_rejection
    preserve_control_rejection(response, error, command_id)


def check_agent_command_admission(jobs, kind, command=None):
    from app.execution.agent_command_admission import requires_idle_agent
    if jobs is not None and jobs.active and requires_idle_agent(kind, command):
        raise AgentCommandAdmissionError()


def dispatch_agent_command(jobs, request_id, command, target, *, workflow_bindings=None):
    from app.vision.agent_command_contract import AGENT_COMMANDS
    kind = command['kind']
    if kind in AGENT_COMMANDS:
        if jobs is None:
            raise ValueError('agent_command_requires_agent_source')
        request = AGENT_COMMANDS[kind].model_validate(command['request'])
        if kind == 'agent_command_continue':
            return jobs.resume(request.command_id, request.grounding_request_id, request_id)
        return (jobs.cancel if kind == 'agent_command_cancel' else jobs.get)(request.command_id)
    if jobs is not None and (kind in {'form_fill', 'input_sequence'} or
            kind == 'step' and command.get('operation') == 'execute_recognition_plan'):
        return jobs.start(request_id, command, target, command.get('vision_capabilities') or {},
            **({'workflow_bindings': workflow_bindings} if workflow_bindings is not None else {}))
    return None


def run_grounding_command(store, capture_current, request_id, command, *, session_configuration=None):
    from app.vision.grounding_commands import validate_grounding_command
    from app.vision.grounding_contract import GroundingResult
    from app.vision.grounding_handoff import GroundingHandoffError
    from app.vision.recognition_source import resolve_recognition_route
    request = validate_grounding_command(command["kind"], command["request"])
    if session_configuration is not None and session_configuration.source == "external_api":
        raise GroundingHandoffError("api_grounding_managed_by_host: use step, input_sequence or form_fill")
    if command["kind"] == "grounding_execute":
        raise GroundingHandoffError("use_grounding_execution_dispatch")
    if command["kind"] == "grounding_prepare":
        if session_configuration is not None and request.configuration != session_configuration:
            raise GroundingHandoffError("session_recognition_source_mismatch")
        route = resolve_recognition_route(request.configuration, request.capabilities)
        if route.status != "eligible":
            raise GroundingHandoffError(route.code)
        if route.dispatch_owner != "agent_client":
            raise GroundingHandoffError("handoff_requires_agent_source")
        observation = {**capture_current(), "capture_id": "grounding-" + secrets.token_hex(16)}
        state = store.prepare(request_id, goal=request.goal, capture=observation,
                              configuration=request.configuration, capabilities=request.capabilities)
    elif command["kind"] == "grounding_resolve":
        state = store.resolve(request.grounding_request_id, request.result)
    elif command["kind"] == "grounding_cancel":
        state = store.cancel(request.grounding_request_id)
    else:
        state = store.get(request.grounding_request_id)
    result = {**state, "execution_available": state["phase"] == "grounding_ready"}
    if state["phase"] == "awaiting_grounding":
        result["output_schema"] = GroundingResult.model_json_schema()
    elif state["phase"] == "grounding_ready":
        result["next_action"] = "submit_grounding_execute_with_original_request_id"
    return result, state["capture"]


def run_grounding_execution(store, coordinator, selected, request_id, command):
    from app.core.agent_grounding_target import AgentGroundingTarget
    from app.vision.grounding_commands import validate_grounding_command
    from app.vision.grounding_handoff import GroundingHandoffError
    request = validate_grounding_command(command["kind"], command["request"])
    # Validate the optional result predicate before consuming a one-shot target.
    from app.core.observation_policy import DEFAULT_NAVIGATION_RENDER_GRACE_MS, grounding_observation_mode
    condition = command.get("observation_condition")
    mode = grounding_observation_mode(command.get("observation_mode"), condition)
    if condition is not None:
        from app.execution.conditional_observation import validate_condition
        condition = validate_condition(condition, DEFAULT_NAVIGATION_RENDER_GRACE_MS)
    state = store.get(request.grounding_request_id)
    identity = state["capture"]["window_identity"]
    if (not isinstance(selected, dict)
            or any(selected.get(key) != identity[key] for key in ("handle", "process_id"))):
        raise GroundingHandoffError("selected_target_changed")
    claimed = store.claim_execution(request.grounding_request_id, request_id)
    target = None
    try:
        target = AgentGroundingTarget(claimed)
        result = coordinator.execute_local_step(target_window_handle=identity["handle"],
            target_process_id=identity["process_id"], operation="execute_recognition_plan",
            request={"goal": target.goal}, grounding_target=target, include_observation=True,
            standalone_grounding=mode == "local_transition",
            **({"observation_wait_ms": DEFAULT_NAVIGATION_RENDER_GRACE_MS} if mode == "loading" else {}),
            **({"observation_condition": condition} if condition is not None else {}))
        result["grounding_request_id"] = request.grounding_request_id
    except Exception as error:
        # 输入异常可能发生在派发之后，记录不确定性，绝不退回可执行状态。
        store.finish_execution(request.grounding_request_id, request_id,
            {"phase": "result_unknown" if target and target.input_claimed else "failed",
             "error_type": type(error).__name__, "automatic_retry_allowed": False},
            input_attempted=bool(target and target.input_claimed))
        raise
    store.finish_execution(request.grounding_request_id, request_id, result,
                           input_attempted=target.input_claimed)
    return result


def initialize_session_resources(session_dir, recognition_source, *, parent_pid=None, timeout_seconds=5):
    """在原拥有权绑定完成后登记本 runner；不为旧会话补造清单。"""
    import math
    import psutil
    from app.core.json_snapshot import read_json_snapshot
    from app.execution.session_resources import SessionResourceJournal

    if (type(timeout_seconds) not in (int, float) or not math.isfinite(timeout_seconds)
            or not 0 <= timeout_seconds <= 10):
        raise ValueError("resource_owner_timeout_invalid")
    session = Path(session_dir).resolve()
    entry = Path(__file__).resolve()

    def process(pid):
        try:
            value = psutil.Process(pid)
            if not value.is_running() or value.status() == psutil.STATUS_ZOMBIE:
                raise ValueError("resource_process_not_running")
            created = value.create_time()
            if type(created) not in (int, float) or not math.isfinite(created) or created <= 0:
                raise ValueError("resource_process_identity_invalid")
            command = value.cmdline()
            outputs = [command[i+1] for i, part in enumerate(command[:-1]) if part == "--output"]
            if (not any(Path(part).resolve() == entry for part in command[1:])
                    or len(outputs) != 1 or Path(outputs[0]).resolve() != session):
                raise ValueError("resource_process_entry_mismatch")
            return value, created
        except (psutil.NoSuchProcess, psutil.ZombieProcess, psutil.AccessDenied) as error:
            raise ValueError("resource_process_unverifiable") from error

    runner, created = process(os.getpid())
    runner_identity = {"pid": runner.pid, "create_time_ns": int(round(created * 1_000_000_000))}
    host_identity = {"pid": runner.pid, "created": created}
    if parent_pid is not None:
        if type(parent_pid) is not int or parent_pid <= 0:
            raise ValueError("resource_parent_identity_invalid")
        pointer_path = session.parent / "latest-session.json"
        deadline = time.monotonic() + timeout_seconds
        while True:
            pointer = read_json_snapshot(pointer_path) if pointer_path.is_file() else None
            if isinstance(pointer, dict) and pointer.get("name") == session.name:
                break
            if time.monotonic() >= deadline:
                raise ValueError("resource_session_pointer_unavailable")
            # 只等待原 launcher 的启动发布，不重新拉起进程或改写指针。
            time.sleep(min(.025, max(0, deadline-time.monotonic())))
        host_identity = pointer.get("host_identity")
        if (pointer.get("recognition_source") != recognition_source
                or not isinstance(host_identity, dict) or set(host_identity) != {"pid", "created"}
                or type(host_identity["pid"]) is not int or host_identity["pid"] <= 0
                or type(host_identity["created"]) not in (int, float)):
            raise ValueError("resource_owner_binding_invalid")
        launcher, launcher_created = process(host_identity["pid"])
        if (launcher_created != host_identity["created"] or launcher.ppid() != parent_pid
                or runner.pid != launcher.pid and runner.ppid() != launcher.pid):
            raise ValueError("resource_owner_identity_changed")
        if read_json_snapshot(pointer_path) != pointer:
            raise ValueError("resource_session_pointer_changed")
    return SessionResourceJournal(session, recognition_source=recognition_source,
        host_identity=host_identity, runner_identity=runner_identity)


def _pending_command_paths(out, done):
    # A pre-submission cancellation writes its response first, then reserves
    # the command ID. Never dispatch it, including after a host restart.
    return sorted(p for p in (out / "commands").glob("*.json")
        if p.name not in done and not (out / "responses" / p.name).exists())


def _run_session():
    from app.core.json_snapshot import read_json_snapshot
    from app.function_memory.automatic_step import standalone_learning_command
    from app.function_memory.automation_settings import learning_enabled
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--model-directory", type=Path)
    parser.add_argument("--recognition-source", choices=["local", "agent_current", "agent_delegate", "external_api"],
                        default="local")
    parser.add_argument("--delegate-profile")
    parser.add_argument("--api-profile")
    parser.add_argument("--decision-profile", type=Path)
    parser.add_argument("--local-no-learning", action="store_true", required=True,
                        help="Retired learning workbench is unavailable; function demonstration uses separate controls")
    parser.add_argument("--observer", choices=["minimal", "original"], default="minimal")
    parser.add_argument("--parent-pid", type=int)
    args = parser.parse_args()
    from app.core.screenshot import ScreenshotService
    from app.core.process_sampler import ProcessSampler
    from app.desktop_review.host import DesktopReviewHost
    from app.desktop_review.single_step_coordinator import NativeSingleStepCoordinator
    import psutil
    parent_created = psutil.Process(args.parent_pid).create_time() if args.parent_pid else None

    out = args.output.resolve()
    from app.runtime_task_ledger import register
    register(ROOT, out)
    out.mkdir(parents=True, exist_ok=False)
    for name in ("commands", "responses"):
        (out / name).mkdir()
    host = None
    co = None
    agent_jobs = None
    workflow_runtime = None
    task_plan_runtime = None
    recording_runtime = None
    api_grounder = None
    decision_service = None
    target = None
    stop = threading.Event()
    sampler_thread = None
    errors = []
    report = {"started_at": now(), "phase": "starting", "runner_pid": os.getpid(),
              "learning_enabled": False,
              "observer": args.observer, "completed_commands": []}

    def publish_report():
        # 仅在既有发布点读取原账本，关闭后也保存最终用量和关闭状态。
        if decision_service is not None:
            report["decision_service"] = decision_service.status()
        sync_function_learning_status(report, out.parent / "memory-library")
        write(out / "report.json", report)

    import ctypes
    report["host_is_admin"] = bool(ctypes.windll.shell32.IsUserAnAdmin()) if os.name == "nt" else False
    sampler = ProcessSampler(os.getpid(), extra_root_getter=lambda: target, sample_interval=3)

    def sample_once():
        if args.observer == "minimal":
            return sampler.snapshot()
        started = time.perf_counter()
        root = psutil.Process()
        processes = {root.pid: root, **{p.pid: p for p in root.children(recursive=True)}}
        if target:
            try:
                browser = psutil.Process(target["process_id"])
                processes[browser.pid] = browser
                processes.update({p.pid: p for p in browser.children(recursive=True)})
            except psutil.NoSuchProcess:
                pass
        rows = []
        for p in processes.values():
            try:
                with p.oneshot():
                    cpu = p.cpu_times()
                    rows.append({"pid": p.pid, "ppid": p.ppid(), "name": p.name(), "exe": p.exe(),
                        "created_at_unix": p.create_time(), "threads": p.num_threads(),
                        "rss_bytes": p.memory_info().rss, "cpu_user_seconds": cpu.user,
                        "cpu_system_seconds": cpu.system, "status": p.status()})
            except (psutil.NoSuchProcess, psutil.AccessDenied) as error:
                rows.append({"pid": p.pid, "observation_error": type(error).__name__})
        return {"at": now(), "processes": rows,
                "collection_ms": round((time.perf_counter() - started) * 1000, 3)}

    def sample_loop():
        with (out / "process-samples.jsonl").open("a", encoding="utf-8") as stream:
            while not stop.is_set():
                try:
                    snapshot = sample_once()
                except Exception as error:
                    snapshot = {"at": now(), "processes": [], "collection_error": type(error).__name__}
                stream.write(json.dumps(snapshot, ensure_ascii=False) + "\n")
                stream.flush()
                stop.wait(3 if args.observer == "minimal" else 1)

    def selected_target_identity():
        if target is None:
            raise ValueError("select a target window before observing")
        bound = co._windows().bind_window_by_handle(target["handle"])
        if bound is None or bound.process_id != target["process_id"]:
            raise ValueError("target window identity changed")
        process_created = psutil.Process(bound.process_id).create_time()
        return {"handle": bound.handle, "process_id": bound.process_id, "process_create_time": process_created}

    def capture(*, bound_identity=None):
        identity = bound_identity if bound_identity is not None else selected_target_identity()
        if bound_identity is not None:
            bound = co._windows().get_bound_window()
            if (bound is None or bound.handle != identity["handle"] or bound.process_id != identity["process_id"]):
                raise ValueError("returned window binding changed")
        image = ScreenshotService(window_manager=co._windows(), capture_dir=out / "captures").capture_window(
            focus_window=False, purpose="live-latency-observation")
        if psutil.Process(identity["process_id"]).create_time() != identity["process_create_time"]:
            raise ValueError("target process identity changed during capture")
        return {**image, "window": {"handle": identity["handle"], "process_id": identity["process_id"]},
                "window_identity": identity,
                "sha256": hashlib.sha256(Path(image["image_path"]).read_bytes()).hexdigest()}

    def capture_returned_owner(parent):
        selected = bind_recording_foreground(co, {
            "handle": parent["handle"], "process_id": parent["process_id"],
            "expected_window_identity": parent})
        return selected["window"], co._owner.call(lambda: capture(bound_identity=parent))

    try:
        start_runtime_status(source=args.recognition_source)
        from app.core.decision_configuration import create_session_decision_service
        decision_service = create_session_decision_service(out, profile_path=args.decision_profile)
        resource_journal = initialize_session_resources(out, args.recognition_source, parent_pid=args.parent_pid)
        host = DesktopReviewHost(out / "inbox.json", out / "reviews", secrets.token_urlsafe(32))
        host.start()
        co = NativeSingleStepCoordinator(out / "reviews", host.facade, host, enable_agent_learning=False,
            runtime_output_root=out / "runtime-output", vision_config_path=out / "configs/vision.json",
            resource_journal=resource_journal, recognition_source=args.recognition_source)
        co._memory_library_root = out.parent / "memory-library"
        co._decision_service = decision_service
        co.set_automatic_safety_interception(False)
        co.set_keep_models_loaded(True)
        api_profile = configure_recognition_startup(co, args, report)
        resource_journal.mark_ready()
        report["phase"] = "ready"
        status_base("ready")
        publish_report()
        from app.vision.grounding_handoff import GroundingHandoffStore
        from app.vision.grounding_commands import GROUNDING_COMMANDS
        from app.vision.recognition_source import RecognitionSourceConfig
        session_configuration = RecognitionSourceConfig(source=args.recognition_source,
            delegate_profile=args.delegate_profile, api_profile=args.api_profile)
        grounding_store = GroundingHandoffStore(out, owner_id="host-" + secrets.token_hex(16))
        if args.recognition_source != 'local':
            from app.vision.agent_command_jobs import AgentCommandJobs
            if api_profile is not None:
                from app.vision.external_grounding_api import ChatCompletionsGrounder
                api_grounder = ChatCompletionsGrounder(api_profile)
            agent_jobs = AgentCommandJobs(co, grounding_store, capture, session_configuration,
                api_grounder=api_grounder)
        from app.learning_memory.workflow_runtime import WorkflowRuntime
        # 共享对象只保留执行准入互斥；本会话不开放学习控制或调度。
        workflow_runtime = WorkflowRuntime(out, co, agent_jobs=agent_jobs)
        from app.execution.task_plan_admission import TaskPlanRuntime
        task_plan_runtime = TaskPlanRuntime(out, co, agent_jobs=agent_jobs,
            owner_id=grounding_store.owner_id, reviewed_runtime=workflow_runtime,
            requires_client_vision=session_configuration.source in {"agent_current", "agent_delegate"},
            target_identity=lambda: co._owner.call(selected_target_identity))
        from app.function_memory.recording_runtime import RecordingRuntime
        from app.function_memory.recording_indicator import create_recording_indicator
        from app.function_memory.windows_click_hook import WindowsClickHook
        recording_runtime = RecordingRuntime(out, co, hook_factory=WindowsClickHook,
            indicator_factory=create_recording_indicator,
            input_authorized=lambda: co._automatic_safety_interception is False and not co._shutdown,
            idle=lambda: recording_session_idle(co, workflow_runtime, task_plan_runtime, agent_jobs, target))
        report["function_recording"] = recording_runtime.status()
        publish_report()
        sampler_thread = threading.Thread(target=sample_loop, daemon=True, name="live-process-sampler")
        sampler_thread.start()
        done = set()
        from app.execution.modal_return import ModalReturn
        modal_return = ModalReturn()
        pending_automatic_steps = set()
        def settle_automatic_steps():
            from app.function_memory.automatic_step import settle_automatic_step
            for original_id in tuple(pending_automatic_steps):
                outcome = settle_automatic_step(out, co._memory_library_root, original_id)
                if outcome["status"] != "pending":
                    pending_automatic_steps.remove(original_id)
                    report.setdefault("automatic_function_memory", {})[original_id] = outcome
                    publish_report()
        while True:
            if args.parent_pid:
                try:
                    if psutil.Process(args.parent_pid).create_time() != parent_created:
                        break
                except psutil.NoSuchProcess:
                    break
            settle_automatic_steps()
            if sync_function_learning_status(report, co._memory_library_root):
                publish_report()
            paths = _pending_command_paths(out, done)
            if not paths:
                if tick_function_recording(report, recording_runtime) is not None:
                    publish_report()
                try:
                    task_plan_snapshot = task_plan_runtime.tick()
                    if task_plan_snapshot is not None:
                        record_task_plan_snapshot(report, task_plan_snapshot, clear_error=True)
                        publish_report()
                except Exception as error:
                    status_base("needs_attention")
                    task_plan_runtime.stop()
                    report["task_plan_runtime_error"] = {"error_type": type(error).__name__,
                        "message": str(error), "automatic_retry_allowed": False,
                        "next": "Inspect the original plan and receipts; do not replay uncertain input."}
                    publish_report()
                paths = _pending_command_paths(out, done)
            if (out / "closing.json").is_file():
                closing_id = read_json_snapshot(out / "closing.json")["request_id"]
                paths.sort(key=lambda p: p.stem == closing_id)
            if not paths:
                stop.wait(.03)
                continue
            path = paths[0]
            command = {}
            response = {"command": command, "received_at": now()}
            if args.observer == "original":
                response["processes_before"] = sample_once()
            response["started_at"] = now()
            started = time.perf_counter()
            kind = None
            automatic_learning = False
            try:
                # Only the snapshot read may retry a transient Windows sharing violation.
                command = read_json_snapshot(path)
                response["command"] = command
                kind = command["kind"]
                automatic_learning = standalone_learning_command(command, path.stem) and learning_enabled(co._memory_library_root)
                display_readonly = kind in {"agent_command_status", "grounding_status",
                    "capture", "desktop_capture", "read_text", "discover"} or (
                    kind == "function_recording" and (command.get("request") or {}).get("action") == "status")
                if not display_readonly:
                    status_base("working")
                if (kind.startswith("learning_") or kind == "enable_agent_learning"
                        or "enable_agent_learning" in command):
                    raise ValueError("learning_mode_retired: use execution commands")
                def admit_control():
                    admit_session_control(path.stem, command, workflow_runtime=workflow_runtime,
                        task_plan_runtime=task_plan_runtime, agent_jobs=agent_jobs, recording_runtime=recording_runtime)
                if kind != "task_plan":
                    admit_control()
                workflow_bindings = None
                if kind != "task_plan" and (command.get("request") or {}).get("target_memory") is not None:
                    if "function_memory" in ((command.get("action_review") or {}).get("plan") or {}):
                        workflow_bindings = task_plan_runtime.function_memory_bindings(path.stem, command)
                    else:
                        from app.learning_memory.workflow_target_bindings import load_workflow_target_bindings
                        workflow_bindings = load_workflow_target_bindings(co._memory_library_root, out,
                            execution_request_id=path.stem, command=command)
                agent_result = (dispatch_agent_command(agent_jobs, path.stem, command, target,
                    workflow_bindings=workflow_bindings) if kind not in {"task_plan", "function_recording"} else None)
                if kind == "task_plan":
                    response["result"] = record_task_plan_control(report, task_plan_runtime,
                        command["request"], path.stem, before_control=admit_control)
                elif kind == "function_recording":
                    response["result"] = run_function_recording_control(co, recording_runtime, target,
                        command["request"], path.stem, response=response)
                    report["function_recording"] = recording_runtime.status()
                elif agent_result is not None:
                    response['result'] = agent_result
                    response['observation'] = (agent_result.get('observation') or {}).get('capture')
                elif kind == "grounding_execute":
                    response["result"] = run_grounding_execution(grounding_store, co, target, path.stem, command)
                    response["observation"] = response["result"].get("observation", {}).get("capture")
                elif kind in GROUNDING_COMMANDS:
                    response["result"], response["observation"] = co._owner.call(
                        lambda: run_grounding_command(grounding_store, capture, path.stem, command,
                                                      session_configuration=session_configuration))
                elif kind == "discover":
                    response["result"] = co.discover_applications()
                elif kind in {"desktop_capture", "desktop_click"}:
                    from app.desktop_review.desktop_command import prepare_desktop_target
                    # 丢弃旧应用选择，准备失败时不得误用旧坐标或旧目标。
                    modal_return = ModalReturn()
                    target = None
                    desktop = prepare_desktop_target(co)
                    target = desktop["window"]
                    response["desktop_context"] = desktop
                    if kind == "desktop_capture":
                        response["result"] = {"status": "focused", "window": target,
                                              "binding_mode": "automatic_desktop_host"}
                        response["observation"] = co._owner.call(capture)
                    else:
                        step = {**command, 'kind': 'step', "operation": "execute_recognition_plan"}
                        response["result"] = (dispatch_agent_command(agent_jobs, path.stem, step, target)
                            if agent_jobs is not None else run_step_command(co, target, step,
                            execution_request_id=path.stem))
                        response["observation"] = response["result"].get("observation", {}).get("capture")
                elif kind == "select":
                    previous = modal_return.before_select(target)
                    if "expected_window_identity" in command:
                        response["result"] = bind_recording_foreground(co, command)
                        target = response["result"]["window"]
                    else:
                        preview = co.preview_selected_window_preparation(
                            target_window_handle=command["handle"], target_process_id=command["process_id"])
                        response["preparation_preview"] = preview
                        response["result"] = co.confirm_window_preparation(preview["preparation_id"])
                        target = response["result"]["window"]
                        response["observation"] = co._owner.call(capture)
                    modal_return.on_selected(target, previous)
                elif kind == "launch":
                    modal_return = ModalReturn()
                    target = None
                    preview = co.preview_application_launch(prefer_existing=command.get('prefer_existing', True),
                        **{key: command[key] for key in ("app_id", "name", "path", "url") if key in command})
                    response["preparation_preview"] = preview
                    result = co.confirm_window_preparation(preview["preparation_id"])
                    target = result["window"]
                    response["result"] = result
                    modal_return.on_selected(target)
                elif kind == "maximize":
                    preview = co.preview_selected_window_maximize(target_window_handle=target["handle"],
                        target_process_id=target["process_id"])
                    response["preparation_preview"] = preview
                    response["result"] = co.confirm_window_preparation(preview["preparation_id"])
                    response["observation"] = co._owner.call(capture)
                elif kind == "close_launched_window":
                    return_ticket = modal_return.prepare(target, command)
                    recovery_proof = None
                    if "request" in command:
                        from app.execution.launched_window_ownership import verify_recovered_launch_ownership
                        recovery_proof = verify_recovered_launch_ownership(
                            out, Path(__file__).resolve().parents[1], session_configuration, command["request"], co,
                            model_directory=args.model_directory)
                    response["result"] = co.close_launched_window(
                        target_window_handle=command["handle"], target_process_id=command["process_id"],
                        recovery_proof=recovery_proof)
                    if (response["result"].get("status") == "window_closed" and target
                            and target["handle"] == command["handle"]
                            and target["process_id"] == command["process_id"]):
                        target = None
                        if return_ticket is not None:
                            target = modal_return.finish(return_ticket, response, capture_returned_owner)
                        if target is None:
                            modal_return = ModalReturn()
                elif kind == "prepare_models":
                    response["result"] = prepare_models_for_source(co, args.recognition_source)
                elif kind == "release_models":
                    response["result"] = co.release_resident_models()
                elif kind == "capture":
                    response["observation"] = co._owner.call(capture)
                elif kind == "read_text":
                    response["result"], response["observation"] = run_read_text_command(
                        capture, command, recognition_source=args.recognition_source,
                        evidence_dir=out / 'read-text-evidence', coordinator=co, target=target)
                elif kind == "step":
                    return_ticket = modal_return.prepare(target, command)
                    response["result"] = run_step_command(co, target, command,
                        execution_request_id=path.stem,
                        session_directory=out,
                        workflow_bindings=workflow_bindings)
                    observed = response["result"].get("observation", {})
                    response["observation"] = observed.get("capture")
                    if return_ticket is not None:
                        owner = modal_return.finish(return_ticket, response, capture_returned_owner)
                        if owner is not None:
                            target = owner
                elif kind == "form_fill":
                    from app.execution.form_fill import run_form_fill
                    progress = out / "sequence-progress"
                    progress.mkdir(exist_ok=True)
                    response["result"] = run_form_fill(co, target, command["request"],
                        persist=lambda value: write(progress / path.name, value))
                    response["observation"] = response["result"].get("observation", {}).get("capture")
                elif kind == "input_sequence":
                    from app.execution.input_sequence import run_input_sequence
                    from app.execution.input_review_options import build_input_review_options
                    progress = out / "sequence-progress"
                    progress.mkdir(exist_ok=True)
                    response["result"] = run_input_sequence(co, target, command["request"],
                        **build_input_review_options(co, command, path.stem),
                        **({"memory_bindings": workflow_bindings} if workflow_bindings is not None else {}),
                        observation_wait_ms=command.get("observation_wait_ms"),
                        observation_condition=command.get("observation_condition"),
                        persist=lambda value: write(progress / path.name, value))
                    response["observation"] = response["result"].get("observation", {}).get("capture")
                elif kind == "close":
                    response["result"] = {"closing": True}
                else:
                    raise ValueError("unsupported local session command")
                response["status"] = "returned"
                if kind == "task_plan":
                    observe_plan_status(response.get("result"))
                elif (response.get("result") or {}).get("phase") == "awaiting_grounding":
                    status_base("waiting_agent")
                elif not display_readonly and (response.get("result") or {}).get("contract_version") != "agent_command.v1":
                    observe_direct_status(response.get("result"))
            except Exception as error:
                status_base("needs_attention")
                response.update(status="failed", error_type=type(error).__name__, error=str(error),
                    automatic_retry_allowed=False)
                preserve_input_admission_rejection(response, error, path.stem)
                explain_status(response.get("result") or response)
                if isinstance(getattr(error, "diagnostics", None), dict):
                    response["diagnostics"] = error.diagnostics
                if kind == "function_recording" and recording_runtime is not None:
                    report["function_recording"] = recording_runtime.status()
            response["finished_at"] = now()
            response["command_wall_ms"] = round((time.perf_counter() - started) * 1000, 3)
            if args.observer == "original":
                response["processes_after"] = sample_once()
            response["response_available_at"] = now()
            response["function_learning_enabled"] = learning_enabled(co._memory_library_root)
            if standalone_learning_command(command, path.stem):
                response["automatic_learning"] = {"enabled": automatic_learning,
                    "status": "pending" if automatic_learning else "off", "scope": "standalone_step"}
            write(out / "responses" / path.name, response)
            if automatic_learning:
                pending_automatic_steps.add(path.stem)
            done.add(path.name)
            report["completed_commands"].append({"name": path.name, "status": response["status"]})
            report["target"] = target
            publish_report()
            if kind == "close":
                break
        report["phase"] = "stopped"
    except Exception as error:
        report.update(phase="failed", error_type=type(error).__name__, error=str(error))
        raise
    finally:
        status_base("stopping")
        terminal_phase = report.get('phase')
        def cleanup_retry_token():
            path = out / 'cleanup-retry.json'
            return read_json_snapshot(path).get('request_id') if path.is_file() else None
        def close_resource(operation, close):
            try:
                close()
                return True
            except Exception as error:
                errors.append({"operation": operation, "error_type": type(error).__name__})
                return False
        if recording_runtime is not None:
            close_recording_retaining_owner(recording_runtime, report, publish_report, cleanup_retry_token)
        if workflow_runtime is not None:
            close_resource("workflow_stop", workflow_runtime.stop)
        if task_plan_runtime is not None:
            close_resource("task_plan_stop", task_plan_runtime.stop)
        if agent_jobs is not None:
            # 先停止组合命令再销毁协调器，未退出的输入线程不算清理完成。
            from types import SimpleNamespace
            from app.desktop_review.session_cleanup import shutdown_retaining_owner
            def drain_jobs():
                report["agent_command_cleanup"] = {"status": "waiting_for_worker", "automatic_retry_allowed": False}
                while not agent_jobs.close(timeout=5):
                    report.update(phase="cleanup_pending", cleanup_verified=False)
                    publish_report()
            shutdown_retaining_owner(SimpleNamespace(shutdown=drain_jobs), report, publish_report, cleanup_retry_token)
            report['agent_command_cleanup'] = {'status': 'stopped'}
        if api_grounder is not None:
            close_resource("api_grounder_close", api_grounder.close)
        from app.core.decision_configuration import close_session_decision_service
        close_session_decision_service(decision_service, errors)
        if co is not None:
            from app.desktop_review.session_cleanup import shutdown_retaining_owner
            shutdown_retaining_owner(co, report, publish_report, cleanup_retry_token)
            report['phase'] = 'failed' if terminal_phase == 'failed' else 'stopped'
        if host is not None:
            close_resource("host_close", host.close)
        stop.set()
        if sampler_thread is not None:
            sampler_thread.join(timeout=10)
        # A final report must cover the HUD thread as well as the input owner.
        report["status_bar_closed"] = close_resource("status_bar_close", close_runtime_status)
        report.update(finished_at=now(), cleanup_errors=errors, host_phase=host.status()["phase"] if host else "not_created",
            sampler_stopped=sampler_thread is None or not sampler_thread.is_alive())
        publish_report()
        from app.runtime_task_ledger import clear, RuntimeTaskLedgerError
        try:
            clear(ROOT, out)
        except (OSError, ValueError, RuntimeTaskLedgerError):
            # A crash, unknown input or unverified cleanup continues to block
            # maintenance until the original session is explicitly settled.
            pass


def main():
    try:
        return _run_session()
    except BaseException as error:
        try:
            close_runtime_status()
        except Exception as cleanup_error:
            error.add_note("Status bar cleanup also failed: " + type(cleanup_error).__name__)
        raise


if __name__ == "__main__":
    from app.runtime_lifecycle import InstallationLease
    with InstallationLease(Path(__file__).resolve().parents[1]):
        main()
