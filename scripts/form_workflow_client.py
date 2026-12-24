"""Serial agent_current handoff for one explicit form or recognition step.

Use the local ExecutionClient (full receipts, readable original captures). The
worker prepares its own handoffs; a standalone grounding_prepare/execute would
start an unrelated operation. Polling belongs to ExecutionClient.execute.
"""
from copy import deepcopy
from hashlib import sha256
from inspect import isawaitable
from io import BytesIO
import re
from time import monotonic_ns
from uuid import uuid4

from PIL import Image

from app.core.artifact_paths import read_artifact_bytes
from app.vision.grounding_contract import validate_grounding_result


class GroundedWorkflowError(ValueError):
    """Malformed or conflicting evidence. Do not replay the command."""

    def __init__(self, code, receipt):
        super().__init__(code)
        self.receipt = receipt


def _id(value):
    return isinstance(value, str) and re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,79}", value)


def _command(command):
    if not isinstance(command, dict) or not isinstance(command.get("request"), dict):
        raise ValueError("form_workflow_command_invalid")
    req = command["request"]
    if command.get("kind") == "form_fill":
        from app.execution.form_fill import FormFillRequest
        try:
            FormFillRequest.model_validate(req)
        except ValueError:
            raise ValueError("form_workflow_request_invalid") from None
    elif (command.get("kind") != "step" or command.get("operation") != "execute_recognition_plan"
            or not isinstance(req.get("goal"), str) or not req["goal"].strip()):
        raise ValueError("form_workflow_command_invalid")
    caps = command.get("vision_capabilities")
    if not isinstance(caps, dict) or any(caps.get(k) != "supported" for k in ("image_transport", "current_vision")):
        raise ValueError("form_workflow_current_vision_required")


def _original(pending, receipt):
    cap = pending.get("capture")
    try:
        if (not isinstance(cap, dict) or not _id(cap.get("capture_id"))
                or not isinstance(cap.get("image_path"), str)):
            raise ValueError
        data = read_artifact_bytes(cap["image_path"])
        if sha256(data).hexdigest() != cap.get("sha256"):
            raise ValueError
        with Image.open(BytesIO(data)) as image:
            if image.format != "PNG" or cap.get("image_size") != {"width": image.width, "height": image.height}:
                raise ValueError
            image.verify()
            return image.size
    except (ValueError, OSError, SyntaxError, Image.DecompressionBombError):
        raise GroundedWorkflowError("form_workflow_original_invalid", receipt) from None


async def run_grounded(execute, command, locate, *, request_id, checkpoint=None):
    """Run once. Return the last unmodified full receipt, including any stop.

    locate(pending_grounding) is async and must inspect the original image.
    Returning None leaves the worker awaiting the caller, as do invalid answers.
    checkpoint(event) may be sync or async. Use opaque, non-personal request IDs.
    No task success, approval, cancellation or follow-on action is inferred.
    """
    if not _id(request_id) or not callable(execute) or not callable(locate) or (
            checkpoint is not None and not callable(checkpoint)):
        raise ValueError("form_workflow_arguments_invalid")
    _command(command)
    seen = set()
    captures = set()

    async def note(rid, status, start, gid=None, current=None):
        if checkpoint is not None:
            result = checkpoint({"command_id": request_id, "request_id": rid,
                "current_request_id": current, "grounding_request_id": gid,
                "status": status, "elapsed_ms": round((monotonic_ns() - start) / 1e6, 3)})
            if isawaitable(result):
                await result

    async def send(rid, cmd, gid=None):
        start = monotonic_ns()
        # Local session files carry the original PNG. Do not request another
        # encoded image for every poll, resolve or intermediate receipt.
        try:
            value = await execute({"request_id": rid, "command": deepcopy(cmd),
                                   "detail": "full", "images": "none"})
        except Exception:
            # Even if the transport failed after dispatch, the caller can
            # inspect this exact generated ID without resubmitting input.
            await note(rid, "execute_error", start, gid)
            raise
        if (not isinstance(value, dict) or value.get("original_request_id") != rid
                or not _id(value.get("request_id"))
                or value["request_id"] != (value.get("current_status_request_id") or rid)):
            raise GroundedWorkflowError("form_workflow_receipt_identity", value)
        status = value.get("client_state")
        await note(rid, status if status in ("pending", "terminal", "result_unknown",
                   "awaiting_grounding", "review_required") else "unknown", start, gid, value["request_id"])
        return value

    receipt = await send(request_id, command)
    while True:
        if (receipt.get("status") != "returned" or receipt.get("client_state") in ("pending", "result_unknown")
                or receipt.get("worker_status") or receipt.get("no_replay") is True):
            return receipt
        job = receipt.get("result")
        if (not isinstance(job, dict) or job.get("contract_version") != "agent_command.v1"
                or job.get("command_id") != request_id or receipt.get("command_id") != request_id):
            raise GroundedWorkflowError("form_workflow_worker_identity", receipt)
        if (receipt.get("client_state") != "awaiting_grounding" or job.get("status") != "awaiting_grounding"
                or receipt.get("operation_succeeded") is False or job.get("cancel_requested") is not False
                or job.get("dispatch_in_progress") is not False or type(job.get("action_executed")) is not bool
                or any(not isinstance(row, dict) or row.get("status") != "returned"
                       for row in job.get("dispatch_attempts", []))):
            return receipt
        pending = job.get("pending_grounding")
        if (not isinstance(pending, dict) or pending.get("contract_version") != "grounding_handoff.v1"
                or pending.get("phase") != "awaiting_grounding" or pending.get("input_dispatched") is not False
                or pending.get("requires_live_revalidation") is not True or "execution_id" in pending
                or not isinstance(pending.get("configuration"), dict)
                or pending["configuration"].get("source") != "agent_current"
                or not _id(pending.get("request_id")) or pending["request_id"] in seen):
            raise GroundedWorkflowError("form_workflow_pending_identity", receipt)
        gid = pending["request_id"]
        size = _original(pending, receipt)
        cid = pending["capture"]["capture_id"]
        wait = job.get("grounding_wait")
        if (cid in captures or not isinstance(wait, dict) or wait.get("request_id") != gid
                or wait.get("capture_id") != cid or wait.get("source") != "agent_current"):
            raise GroundedWorkflowError("form_workflow_capture_identity", receipt)
        seen.add(gid)
        captures.add(cid)
        start = monotonic_ns()
        answer = await locate(deepcopy(pending))
        if answer is None:
            await note(gid, "unverified", start, gid)
            return receipt
        try:
            if not isinstance(answer, dict):
                raise ValueError
            validated = validate_grounding_result(answer, request_id=gid, capture_id=cid, image_size=size)
            if any(item.evidence_source != "agent_visual" for item in validated.candidates):
                raise ValueError
        except ValueError:
            raise GroundedWorkflowError("form_workflow_grounding_invalid", receipt) from None
        await note(gid, validated.status, start, gid)
        answer = validated.model_dump()
        rid = "resolve-" + uuid4().hex
        receipt = await send(rid, {"kind": "grounding_resolve",
            "request": {"grounding_request_id": gid, "result": answer}}, gid)
        if (receipt.get("status") != "returned" or receipt.get("client_state") != "terminal"
                or receipt.get("operation_succeeded") is not True or receipt.get("action_executed") is not False
                or receipt.get("no_replay") is True or validated.status != "found"):
            return receipt
        result = receipt.get("result")
        if (receipt["request_id"] != rid or not isinstance(result, dict)
                or any(result.get(k) != pending.get(k) for k in ("contract_version", "request_id",
                       "configuration", "owner_id", "goal", "capture", "requires_live_revalidation"))
                or result.get("result") != answer or result.get("input_dispatched") is not False
                or "execution_id" in result):
            raise GroundedWorkflowError("form_workflow_resolve_identity", receipt)
        if result.get("phase") != "grounding_ready":
            return receipt
        receipt = await send("continue-" + uuid4().hex, {"kind": "agent_command_continue",
            "request": {"command_id": request_id, "grounding_request_id": gid}}, gid)
