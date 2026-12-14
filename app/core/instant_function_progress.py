"""Read the next Main review for one prepared function. Never submit any command."""
import asyncio
from hashlib import sha256
import time

from app.execution.task_plan_review import caller_controls, validate_packet


def _bound_step(request_id, request, plan):
    if not isinstance(plan, dict) or not isinstance(plan.get("function_invocation"), dict):
        return False
    invocation = plan.get("function_invocation") or {}
    if (plan.get("schema") != "task_plan_trial.v1" or plan.get("source_kind") != "caller_plan"
            or not plan.get("function_invocation_sha256") or invocation.get("source_status") != "bound"
            or not plan.get("current_step_id") or plan.get("status") not in ("ready", "pending")
            or any(not plan.get(k) or invocation.get(k) != plan[k] for k in
                   ("run_id", "plan_sha256", "start_request_id"))):
        return False
    if request["action"] == "start":
        return (request_id == plan["start_request_id"]
                and request.get("function_invocation_sha256") == plan["function_invocation_sha256"])
    return (request["action"] == "continue" and request.get("run_id") == plan["run_id"]
            and plan.get("wait") is None)


def _snapshot(session, original, request):
    status = session.status()
    if (status.get("phase") != "ready" or status.get("host_alive") is not True
            or status.get("task_plan_runtime_error") or status.get("error_type")
            or status.get("session_directory") != original["session_directory"]
            or (session.session / "closing.json").exists()):
        return "unavailable", None
    plan = status.get("task_plan_run")
    if not plan:
        return "waiting" if request["action"] == "start" else "unavailable", None
    keys = ("session_directory", "owner_id", "run_id", "start_request_id", "plan_sha256",
            "function_invocation_sha256", "target_identity")
    if any(plan.get(k) != original[k] for k in keys):
        return "changed", None
    if plan.get("status") not in ("ready", "pending"):
        return "inspect_status", None
    wait = plan.get("wait") or {}
    # The report may still show the reviewed wait while continue is being published.
    if request["action"] == "continue" and wait.get("wait_id") == request["wait_id"]:
        return "waiting", None
    if plan.get("current_step_id") != original["current_step_id"]:
        return "changed", None
    if (plan.get("runner_state") == "ready" and not wait
            or plan.get("runner_state") == "waiting" and plan.get("wait_reason") == "execution_pending"):
        return "waiting", None
    packet = plan.get("review_packet") or {}
    if (plan.get("status") != "pending" or plan.get("runner_state") != "waiting"
            or plan.get("wait_reason") != "verification_required" or plan.get("review_required") is not True
            or packet.get("schema") != "review_packet.v1" or packet.get("action_executed") is not True
            or packet.get("original_input_status") != "completed" or status.get("pending_ids") != []):
        return "inspect_status", None
    pending = plan.get("pending") or {}
    execution = packet["execution_request_id"]
    if (not execution or not wait.get("wait_id") or wait["wait_id"] != packet["wait_id"]
            or wait.get("reason") != "verification_required" or wait.get("run_id") != plan["run_id"]
            or not (plan.get("active_command_id") == pending.get("execution_request_id")
                    == wait.get("command_id") == execution)
            or original.get("active_command_id") not in (None, execution)
            or not (plan["current_step_id"] == pending.get("step_id") == wait.get("step_id") == packet["step_id"])
            or packet["after"].get("window_identity") != plan["target_identity"]
            or "review" not in (plan.get("caller_controls") or {})
            or caller_controls(plan) != plan["caller_controls"]):
        return "changed", None
    return "review", plan


def _verified_image(session, original, request, plan):
    packet = plan["review_packet"]
    validate_packet(packet, plan, session.session)
    data = session.image(packet["execution_request_id"], view="after")
    if sha256(data).hexdigest() != packet["after"]["sha256"]:
        raise ValueError("review_image_changed")
    # Neither a changed wait nor a concurrently cancelled run may inherit this image.
    _, latest = _snapshot(session, original, request)
    if latest is None or latest["review_packet"] != packet:
        raise ValueError("review_wait_changed")
    return data


async def next_function_review(session, receipt, request, deadline):
    """Use only the remaining instant_run wait budget. The control receipt stays immutable."""
    original = receipt.get("result") or {}
    if (receipt.get("status") != "returned" or receipt.get("operation_succeeded") is not True
            or receipt.get("operation_success_scope") != "task_plan_control"
            or not _bound_step(receipt["request_id"], request, original)):
        return None
    started = time.monotonic()
    state = "timeout"
    picture = None
    try:
        while time.monotonic() < deadline:
            state, plan = await asyncio.to_thread(_snapshot, session, original, request)
            if state == "review":
                if time.monotonic() < deadline:
                    picture = await asyncio.to_thread(_verified_image, session, original, request, plan)
                if picture is None or time.monotonic() >= deadline:
                    state, picture = "timeout", None
                break
            if state != "waiting":
                break
            await asyncio.sleep(min(.1, max(0, deadline - time.monotonic())))
        else:
            state = "timeout"
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        state = "unavailable"
    info = {"status": state, "run_id": original["run_id"], "step_id": original["current_step_id"],
            "wait_ms": round((time.monotonic() - started) * 1000, 1), "automatic_retry_allowed": False}
    if picture is None:
        info["next"] = {"tool": "instant_status", "arguments": {}}
    else:
        info.update(review_packet=plan["review_packet"], caller_controls=plan["caller_controls"])
    return info, picture
