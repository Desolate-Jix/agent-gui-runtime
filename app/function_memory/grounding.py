"""Host-authenticated memory grounding and real pre-input rejection evidence.

This capability replaces model evidence only. Window identity, current captures,
the existing input route and its ownership gates remain mandatory.
"""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path

from app.desktop_review.external_mapping import canonical_json_bytes
from app.core.artifact_paths import read_artifact_bytes
from .binding import validate_function_memory_binding


_ISSUER = object()
_REJECTION = "function_memory_grounding_rejection.v1"
_MISSES = frozenset({"miss", "ambiguous", "unsupported"})


def _digest(value):
    return sha256(canonical_json_bytes(value)).hexdigest()


def _memory_context(context):
    if not isinstance(context, dict):
        return None
    plan = context.get("plan")
    if not isinstance(plan, dict) or "function_memory" not in plan:
        return None
    binding = validate_function_memory_binding(plan["function_memory"])
    if (plan.get("schema_version") != "task_plan.v3"
            or context.get("schema") != "action_review_context.v1"
            or not all(isinstance(context.get(key), str) and context[key]
                       for key in ("run_id", "step_id", "attempt_id"))):
        raise ValueError("function_memory_grounding_context_invalid")
    steps = [row for row in plan.get("steps", [])
             if isinstance(row, dict) and row.get("step_id") == context["step_id"]]
    if len(steps) != 1 or steps[0].get("action", {}).get("kind") not in {"click", "input_sequence"}:
        raise ValueError("function_memory_grounding_step_invalid")
    return binding, steps[0]


def _validate_grounding_request(request, context):
    memory = _memory_context(context)
    if memory is None:
        raise ValueError("function_memory_grounding_context_invalid")
    _binding, step = memory
    action = step["action"]
    goal = action.get("field_goal") if action["kind"] == "input_sequence" else action.get("goal")
    if (not isinstance(request, dict) or request.get("goal") != goal
            or request.get("target_memory") != action.get("target_memory")
            or request.get("target_memory") is None
            or request.get("click_kind", "single") != action.get("click_kind", "single")):
        raise ValueError("function_memory_grounding_request_mismatch")


class FunctionMemoryGrounding:
    def __init__(self, command, execution_id, *, _issuer):
        if _issuer is not _ISSUER:
            raise ValueError("function_memory_grounding_host_required")
        self._issuer = _issuer
        self._command = deepcopy(command)
        self._context = deepcopy(command["action_review"])
        self._execution_id = execution_id
        self._command_sha256 = _digest(command)

    def validate(self, request, context):
        if (self._issuer is not _ISSUER or _digest(self._command) != self._command_sha256
                or not isinstance(context, dict) or context != self._context
                or self._execution_id != context.get("attempt_id")):
            raise ValueError("function_memory_grounding_binding_changed")
        _validate_grounding_request(request, context)
        return True


def authenticate_function_memory_grounding(command, execution_id, validator):
    """Only the live plan's existing host validator can mint this capability."""
    context = command.get("action_review") if isinstance(command, dict) else None
    memory = _memory_context(context)
    if memory is None or memory[1]["action"].get("target_memory") is None:
        return None
    if (context["attempt_id"] != execution_id or not callable(validator)
            or validator(execution_id, context) is not True):
        raise ValueError("function_memory_grounding_original_plan_unverified")
    return FunctionMemoryGrounding(command, execution_id, _issuer=_ISSUER)


def reject_memory_grounding(report, capability, resolution):
    """Called on the owner after capture, before any input scope is entered.

    The caller's ordinary finally block closes and persists the local invocation.
    This is a distinct rejection contract, not a simulated recognition/capture error.
"""
    if type(capability) is not FunctionMemoryGrounding or resolution.get("status") not in _MISSES:
        raise ValueError("function_memory_grounding_rejection_invalid")
    capability.validate(report["request"], capability._context)
    capture = report["capture"]
    proof = {"schema_version": _REJECTION,
        "execution_request_id": capability._execution_id,
        "source_command_sha256": capability._command_sha256,
        "action_review": deepcopy(capability._context),
        "request_sha256": _digest(report["request"]),
        "capture_sha256": capture["sha256"],
        "identity_sha256": _digest(report["target_identity"]),
        "resolution_sha256": _digest(resolution),
        "input_dispatch_started": False}
    report.update(phase="not_dispatched", status="failed", action_executed=False,
        function_memory_grounding_rejection=proof,
        observation={"status": "captured", "capture": deepcopy(capture),
            "source": "function_memory_before_input", "authorizes_action": False,
            "automatic_retry_allowed": False},
        response={"success": False,
            "error": {"code": "function_memory_grounding_required", "details": resolution.get("reason")},
            "data": {"execution_path": {"action_executed": False, "vision_model_used": False,
                "local_model_used": resolution.get("evidence", {}).get("local_ocr_used") is True},
                "dispatch_status": "not_dispatched", "input_started": False}})
    return report


def memory_grounding_rejection_verified(receipt, operation=None, *, command=None, execution_id=None):
    """Read-only proof of this invocation's actual pre-input return path."""
    from app.agent.native_identity import validate_native_identity_fact
    try:
        if (not isinstance(receipt, dict) or receipt.get("contract_version") != "local_direct_step_v1"
                or receipt.get("operation") != "execute_recognition_plan"
                or operation not in (None, "execute_recognition_plan")
                or receipt.get("phase") != "not_dispatched" or receipt.get("status") != "failed"
                or receipt.get("action_executed") is not False
                or receipt.get("local_input_scope_closed") is not True
                or receipt.get("automatic_retry_allowed") is not False
                or not isinstance(receipt.get("finished_at"), str) or not receipt["finished_at"]):
            return False
        proof = receipt["function_memory_grounding_rejection"]
        if (set(proof) != {"schema_version", "execution_request_id", "source_command_sha256", "action_review",
                "request_sha256", "capture_sha256", "identity_sha256", "resolution_sha256", "input_dispatch_started"}
                or proof["schema_version"] != _REJECTION or proof["input_dispatch_started"] is not False
                or not isinstance(proof["source_command_sha256"], str)
                or len(proof["source_command_sha256"]) != 64
                or any(c not in "0123456789abcdef" for c in proof["source_command_sha256"])):
            return False
        context = proof["action_review"]
        if _memory_context(context) is None or proof["execution_request_id"] != context["attempt_id"]:
            return False
        if (execution_id is not None and execution_id != proof["execution_request_id"]
                or command is not None and (_digest(command) != proof["source_command_sha256"]
                    or command.get("action_review") != context)):
            return False
        _validate_grounding_request(receipt["request"], context)
        identity, capture, resolution = receipt["target_identity"], receipt["capture"], receipt["memory_resolution"]
        if validate_native_identity_fact(identity, target_window_handle=identity["target_window_handle"],
                expected_process_id=identity["process_id"]) is None:
            return False
        geometry = receipt["target_window_geometry"]
        rect = geometry.get("rect")
        if (geometry.get("coordinate_space") != "screen_pixels" or geometry.get("rect_format") != "ltrb"
                or not isinstance(rect, list) or len(rect) != 4 or any(type(v) is not int for v in rect)
                or rect[2] <= rect[0] or rect[3] <= rect[1]
                or resolution.get("status") not in _MISSES
                or proof["request_sha256"] != _digest(receipt["request"])
                or proof["identity_sha256"] != _digest(identity)
                or proof["resolution_sha256"] != _digest(resolution)
                or proof["capture_sha256"] != capture["sha256"]
                or sha256(read_artifact_bytes(capture["image_path"])).hexdigest() != capture["sha256"]):
            return False
        observed, response = receipt.get("observation"), receipt.get("response")
        return (isinstance(observed, dict) and observed.get("status") == "captured"
            and observed.get("capture") == capture and observed.get("source") == "function_memory_before_input"
            and observed.get("authorizes_action") is False and isinstance(response, dict)
            and response.get("success") is False
            and response.get("error", {}).get("code") == "function_memory_grounding_required"
            and response.get("data") == {"execution_path": {"action_executed": False,
                "vision_model_used": False, "local_model_used": resolution.get("evidence", {}).get("local_ocr_used") is True},
                "dispatch_status": "not_dispatched", "input_started": False})
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError, OSError):
        return False
