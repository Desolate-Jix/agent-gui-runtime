"""只投影已经落盘的执行事实，不重新观察、不推断任务成功。"""
from copy import deepcopy
import hashlib
import json
from pathlib import Path

from app.core.json_snapshot import read_json_snapshot
from app.core.artifact_paths import artifact_io_path, resolved_artifact_path


class ExecutionReceiptPending(ValueError):
    """异步执行尚未结束，不能固化为学习事件。"""


def resolve_execution_receipt(response, receipt_path, request_id, *, terminal_snapshot=None):
    if (response.get("command") or {}).get("kind") == "grounding_execute":
        return _grounding_execution_receipt(response, receipt_path, request_id, terminal_snapshot=terminal_snapshot)
    result = response.get("result") or {}
    if result.get("contract_version") != "agent_command.v1":
        return response, None
    if result.get("command_id") != request_id:
        raise ValueError("learning async receipt identity mismatch")
    session = resolved_artifact_path(Path(receipt_path).parent.parent)
    directory = session / "agent-commands"
    path = resolved_artifact_path(directory / (request_id + ".json"))
    if (not path.is_relative_to(session)
            or path.parent != resolved_artifact_path(directory)):
        raise ValueError("learning terminal receipt outside session")
    if terminal_snapshot is None and not artifact_io_path(path).is_file():
        raise ExecutionReceiptPending("awaiting_execution_result")
    terminal = read_json_snapshot(path) if terminal_snapshot is None else deepcopy(terminal_snapshot)
    if terminal.get("contract_version") != "agent_command.v1" or terminal.get("command_id") != request_id:
        raise ValueError("learning terminal receipt identity mismatch")
    if terminal.get("status") not in {"completed", "failed", "cancelled"}:
        raise ExecutionReceiptPending("awaiting_execution_result")
    effective = deepcopy(response)
    effective["result"] = deepcopy(terminal.get("result") or {})
    effective["observation"] = (terminal.get("observation") or {}).get("capture")
    effective["status"] = "returned" if terminal["status"] == "completed" else "failed"
    return effective, {"path": str(path), "sha256": content_hash(terminal),
                       "status": terminal["status"], "hash_scope": "canonical_json"}


def _grounding_execution_receipt(response, receipt_path, request_id, *, terminal_snapshot=None):
    """Bind the real public click to its original completed, single-use handoff."""
    from app.agent.native_identity import validate_native_identity_fact
    from app.core.artifact_paths import read_artifact_bytes
    from app.vision.grounding_contract import validate_grounding_result
    import re

    command, result = response.get("command") or {}, response.get("result") or {}
    request = command.get("request") or {}
    grounding_id = request.get("grounding_request_id")
    if (set(request) != {"grounding_request_id"} or not isinstance(grounding_id, str)
            or re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,79}", grounding_id) is None):
        raise ValueError("function_memory_grounding_reference_invalid")
    session = resolved_artifact_path(Path(receipt_path).parent.parent)
    path = resolved_artifact_path(session / "grounding" / (grounding_id + ".json"))
    if not path.is_relative_to(session) or path.parent != resolved_artifact_path(session / "grounding"):
        raise ValueError("function_memory_grounding_receipt_outside_session")
    state = read_json_snapshot(path) if terminal_snapshot is None else deepcopy(terminal_snapshot)
    if (response.get("status") != "returned" or state.get("contract_version") != "grounding_handoff.v1"
            or state.get("request_id") != grounding_id or state.get("execution_id") != request_id
            or state.get("phase") != "completed" or state.get("execution_result") != result
            or state.get("input_attempted") is not True or state.get("input_dispatched") is not None
            or result.get("grounding_request_id") != grounding_id
            or result.get("contract_version") != "local_direct_step_v1"
            or result.get("operation") != "execute_recognition_plan" or result.get("phase") != "returned"
            or result.get("local_input_scope_closed") is not True or result.get("automatic_retry_allowed") is not False
            or (result.get("response") or {}).get("success") is not True):
        raise ValueError("function_memory_grounding_execution_unproven")
    audited, capture = result.get("request") or {}, state.get("capture") or {}
    if (not isinstance(state.get("goal"), str) or not state["goal"].strip()
            or audited.get("goal") != state["goal"] or audited.get("click_kind", "single") != "single"
            or audited.get("selection_intent") is not None or audited.get("target_memory") is not None):
        raise ValueError("function_memory_grounding_action_changed")
    raw = result.get("target_identity")
    fact = validate_native_identity_fact(raw, target_window_handle=raw.get("target_window_handle")) if isinstance(raw, dict) else None
    expected = ({"handle": fact["target_window_handle"], "process_id": fact["process_id"],
        "process_create_time": fact["process_create_time"]} if fact is not None else None)
    if expected is None or capture.get("window_identity") != expected:
        raise ValueError("function_memory_grounding_window_changed")
    size = capture.get("image_size") or {}
    grounded = validate_grounding_result(state.get("result"), request_id=grounding_id,
        capture_id=capture.get("capture_id"), image_size=(size.get("width"), size.get("height")))
    candidate = next((row for row in grounded.candidates if row.id == grounded.selected_candidate_id), None)
    data = (result.get("response") or {}).get("data", {}).get("result", {})
    evidence = (data.get("recognition_plan") or {}).get("grounding_evidence") or {}
    click, point = data.get("click_result") or {}, data.get("selected_click_point")
    if (grounded.status != "found" or candidate is None or candidate.click_point.model_dump() != point
            or data.get("selected_click_point_coordinate_space") != "capture_image_pixels"
            or (data.get("execution_path") or {}).get("action_executed") is not True
            or click.get("clicked") is not True or click.get("window_point") != point
            or click.get("window_handle") != expected["handle"] or click.get("click_count", 1) != 1
            or click.get("button", "left") != "left"
            or evidence.get("request_id") != grounding_id or evidence.get("capture_id") != capture.get("capture_id")
            or evidence.get("source_sha256") != capture.get("sha256")
            or evidence.get("source") != (state.get("configuration") or {}).get("source")
            or evidence.get("evidence_source") != candidate.evidence_source):
        raise ValueError("function_memory_grounding_dispatch_unproven")
    source = resolved_artifact_path(capture.get("image_path", ""))
    if not source.is_relative_to(session) or hashlib.sha256(read_artifact_bytes(source)).hexdigest() != capture.get("sha256"):
        raise ValueError("function_memory_grounding_source_changed")
    return response, {"path": str(path), "sha256": content_hash(state), "status": "completed",
                      "hash_scope": "canonical_json"}


RECORDED_KINDS = frozenset({"launch", "select", "maximize", "capture", "read_text",
                             "step", "input_sequence", "close_launched_window"})


def content_hash(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                    separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()


def _frame(value):
    if not isinstance(value, dict) or not value.get("image_path"):
        return {"status": "missing"}
    # 这里只是原回执引用；未读取文件校验，不能宣称图像已验证。
    return {"status": "referenced", "bytes_verified": False,
            **{key: deepcopy(value[key]) for key in
               ("image_path", "sha256", "window_size", "capture_id", "frame_id", "observation_stage",
                "window_identity", "application", "window_rect")
               if key in value}}


def runtime_source_id(session_name, request_id, receipt_sha, projection=None):
    key = [session_name, request_id, receipt_sha]
    if projection is not None:
        key.append(projection)
    return "learning-" + content_hash(key)[:32]


SHARED_CAPTURE_PROJECTION = "same_invocation_capture_id.v1"


def _shared_before_capture_id(value):
    """Reuse an ID already recorded for this exact same-invocation PNG.

    A preparation frame, matching pixels alone, or ``frame_id`` cannot supply a
    capture ID. Keep independent capture IDs authoritative when they exist.
    This only reads the original receipt; callers still verify the PNG bytes.
    """
    from pathlib import PureWindowsPath
    from app.agent.native_identity import validate_native_identity_fact
    import re

    capture = value.get("capture") or {}
    if (type(capture) is not dict or capture.get("capture_id") is not None
            or value.get("contract_version") != "local_direct_step_v1"
            or capture.get("source") != "same_invocation_live_capture"):
        return None
    resolution = value.get("memory_resolution") or {}
    frame = resolution.get("frame") if type(resolution) is dict else None
    if type(frame) is not dict:
        return None
    identity = frame.get("capture_id")
    if type(identity) is not str or not identity.strip():
        return None
    path, digest = frame.get("image_path"), frame.get("sha256")
    if (type(path) is not str or not path or capture.get("source_image_path") != path
            or type(digest) is not str or re.fullmatch(r"[a-f0-9]{64}", digest) is None
            or capture.get("sha256") != digest):
        return None
    candidate, evidence = resolution.get("candidate"), resolution.get("evidence")
    for linked in (candidate, evidence):
        if type(linked) is dict and "capture_id" in linked and linked["capture_id"] != identity:
            return None
    if type(evidence) is dict and "sha256" in evidence and evidence["sha256"] != digest:
        return None
    size, rect = frame.get("image_size"), frame.get("window_rect")
    if (type(size) is not dict or set(size) != {"width", "height"}
            or any(type(v) is not int or v <= 0 for v in size.values())
            or type(rect) is not list or len(rect) != 4 or any(type(v) is not int for v in rect)
            or rect[2] - rect[0] != size["width"] or rect[3] - rect[1] != size["height"]
            or capture.get("window_rect") != rect
            or not any(capture.get(key) == size for key in ("image_size", "window_size"))
            or any(key in capture and capture[key] != size for key in ("image_size", "window_size"))
            or any(key in capture and capture[key] != size[dimension] for key, dimension in
                (("image_width", "width"), ("image_height", "height")))
            or type(candidate) is dict and "viewport_size" in candidate and candidate["viewport_size"] != size):
        return None
    native, window = value.get("target_identity"), frame.get("window_identity")
    fact = (validate_native_identity_fact(native, target_window_handle=native.get("target_window_handle"))
        if type(native) is dict else None)
    expected = ({"handle": fact["target_window_handle"], "process_id": fact["process_id"],
        "process_create_time": fact["process_create_time"]} if fact is not None else None)
    if (expected is None or type(window) is not dict
            or type(window.get("handle")) is not int or type(window.get("process_id")) is not int
            or type(window.get("process_create_time")) not in (int, float) or window != expected
            or "window_identity" in capture and capture["window_identity"] != expected):
        return None
    application = frame.get("application")
    from app.agent.packaged_application_identity import APPLICATION_FIELDS, PACKAGE_FIELDS, package_scope
    if (type(application) is not dict or not application or "executable_name" not in application
            or set(application) - APPLICATION_FIELDS
            or PACKAGE_FIELDS.intersection(application) and package_scope(application) is None
            or package_scope(application) != package_scope(fact.get("packaged_application") or {})
            or any(type(v) is not str or not v.strip() for v in application.values())
            or application["executable_name"].casefold() != PureWindowsPath(fact["executable_path"]).name.casefold()):
        return None
    if "application" in capture:
        declared = capture["application"]
        if (type(declared) is not dict or not declared
                or any(type(v) is not str or application.get(k, "").casefold() != v.casefold() for k, v in declared.items())):
            return None
    return identity


def _step(value, *, recover_shared_capture_id=False):
    api = value.get("response") or {}
    data = api.get("data") or {}
    action = data.get("result", data)
    dispatched = (action.get("execution_path") or {}).get("action_executed",
                  action.get("action_executed", action.get("pressed")))
    before = _frame(value.get("capture"))
    recovered = _shared_before_capture_id(value) if recover_shared_capture_id else None
    if recovered is not None:
        before["capture_id"] = recovered
    return {"phase": value.get("phase"),
            "action_executed": dispatched if type(dispatched) is bool else None,
            "before": before,
            **({"projection_version": SHARED_CAPTURE_PROJECTION} if recovered is not None else {}),
            "after": _frame((value.get("observation") or {}).get("capture"))}


def _target_observation(kind, result):
    if kind == "input_sequence":
        rows = result.get("steps", [])
        if not rows or rows[0].get("name") not in {"focus", "focus_type"} or rows[0].get("operation") != "execute_recognition_plan":
            return None
        result = rows[0].get("receipt") or {}
    elif kind != "step":
        return None
    data = (result.get("response") or {}).get("data") or {}
    return data.get("result", data).get("learning_observation")


def target_observation_from_receipt(response, receipt_path, request_id):
    effective, _ = resolve_execution_receipt(response, receipt_path, request_id)
    return _target_observation((effective.get("command") or {}).get("kind"), effective.get("result") or {})


def project_receipt(request_id, response, receipt_path, ticket, *, recover_shared_capture_id=False):
    original_hash = content_hash(response)
    response, terminal = resolve_execution_receipt(response, receipt_path, request_id)
    command = response.get("command") or {}
    if content_hash(command) != ticket["command_sha256"]:
        raise ValueError("learning command binding mismatch")
    kind = command.get("kind")
    result = response.get("result") or {}
    event = {"contract_version": "instant_learning_event_v1",
             "learning_id": ticket["learning_id"], "session_id": ticket["session_id"],
             "request_id": request_id, "kind": kind, "operation": command.get("operation"),
             "target_before": deepcopy(ticket.get("target_before")),
             "receipt": {"path": str(receipt_path), "sha256": original_hash,
                         "hash_scope": "canonical_json"},
             "command_sha256": ticket["command_sha256"],
             "status": response.get("status"), "started_at": response.get("started_at"),
             "finished_at": response.get("finished_at"), "command_wall_ms": response.get("command_wall_ms"),
             "agent_review": {"status": "awaiting_agent_review", "verdict": None},
             "task_effect_verified": None, "automatic_retry_allowed": False,
             "before": {"status": "missing"},
             "after": _frame(response.get("observation")), "action_executed": None,
             "action_hints": {key: deepcopy(value) for key, value in (command.get("request") or {}).items()
                              if key in {"goal", "field_goal", "click_kind", "template_memory", "target_memory", "key", "keys", "direction", "wheel_clicks",
                                         "clear_existing", "submit_search", "selection_intent"}
                              and (key != "selection_intent" or value is not None)},
             "steps": []}
    if terminal is not None:
        event["terminal_receipt"] = terminal
    if kind in {"step", "grounding_execute"}:
        event.update(_step(result, recover_shared_capture_id=recover_shared_capture_id))
        if kind == "grounding_execute":
            event["operation"] = result["operation"]
            event["action_hints"] = {"goal": result["request"]["goal"], "click_kind": "single"}
    elif kind == "input_sequence":
        event.update(sequence_status=result.get("status"), interrupted_at=result.get("interrupted_at"),
                     completed_steps=deepcopy(result.get("completed_steps", [])),
                     action_executed=result.get("action_executed"), before=_frame(result.get("capture")),
                     after=_frame((result.get("observation") or {}).get("capture")))
        for index, row in enumerate(result.get("steps", [])):
            event["steps"].append({"substep_id": f"{request_id}:{index}", "name": row.get("name"),
                "operation": row.get("operation"), "status": row.get("status"),
                **_step(row.get("receipt") or {}),
                "action_executed": row.get("action_executed"), "elapsed_ms": row.get("elapsed_ms")})
    # 保存文字的引用与摘要，而非把本次输入复制成永久界面知识。
    text = (command.get("request") or {}).get("text")
    if isinstance(text, str):
        event["input_text"] = {"length": len(text), "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
                               "value_stored_in": "original_local_receipt_only"}
    observation = _target_observation(kind, result)
    if observation is not None:
        if isinstance(observation, dict) and observation.get("status") == "unavailable":
            event["target_observation"] = deepcopy(observation)
        else:
            from .learning_observation_source import validate_learning_observation, learning_observation_reference
            frame = observation.get("frame") if isinstance(observation, dict) else None
            if not isinstance(frame, dict):
                raise ValueError("learning_observation_before_capture_invalid")
            # 原执行 API 的定位图才是候选来源；外层准备图仍保留在原回执中。
            event.pop("projection_version", None)
            event["before"] = _frame({**frame, "window_size": frame.get("image_size"),
                                      "frame_id": "before_input", "observation_stage": "before_input"})
            validated = validate_learning_observation(event, observation)
            event["target_observation"] = learning_observation_reference(validated)
    return event
