"""Bounded read-only image observation after a known returned memory click.

The caller supplies the existing owner capture and cancellation gates. This
module never sends input, changes the before-frame, or settles a task step.
"""
from copy import deepcopy
from pathlib import Path
from time import perf_counter
from types import SimpleNamespace

from app.core.receipt_action import _receipt_action
from app.execution.decision_check import decision_frame
from app.learning_memory.image_verification import load_reference_image, match_image_check
from .binding import validate_function_memory_binding
from .grounding import FunctionMemoryGrounding
from .verification import local_image_checks


class MemoryObservationError(ValueError):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason_code = reason


def _returned_click(report):
    return (isinstance(report, dict) and report.get("contract_version") == "local_direct_step_v1"
            and report.get("operation") == "execute_recognition_plan" and report.get("phase") == "returned"
            and report.get("status") in (None, "completed", "returned", "success")
            and report.get("action_executed", True) is True and (report.get("response") or {}).get("success") is True
            and _receipt_action(report, "execute_recognition_plan") is True)


def memory_transition_matches(command, report):
    """Check the same click evidence at capture time and on receipt readback.

    A stable change can shorten the time to a Main review, never settle it.
    Compare the actual dispatch scene with the original before-frame so that
    an unrelated transition before dispatch cannot start the early path.
    """
    if (not _returned_click(report) or report.get("effect_verified") is not False
            or command.get("kind") != "step" or command.get("operation") != report["operation"]
            or command.get("observation_wait_ms") is not None or command.get("observation_condition") is not None):
        return False
    review = command.get("action_review") or {}
    plan = review.get("plan") or {}
    if review.get("schema") != "action_review_context.v1" or plan.get("schema_version") != "task_plan.v3":
        return False
    try:
        validate_function_memory_binding(plan.get("function_memory"))
    except ValueError:
        return False
    steps = [row for row in plan.get("steps", ()) if row.get("step_id") == review.get("step_id")]
    if len(steps) != 1:
        return False
    action, rule = steps[0]["action"], steps[0]["verification"]
    reference = action.get("target_memory")
    if not reference or action.get("kind") != "click" or action.get("click_kind", "single") != "single":
        return False
    rules = [rule]
    completion = plan.get("completion") or {}
    if completion.get("step_id") == review["step_id"]:
        rules.append(completion.get("verification") or {})
    if any(item.get("kind") != "agent_judgment" or item.get("review_policy") != "always_main"
           or {"image_check", "render_grace_ms", "wait_policy"}.intersection(item) for item in rules):
        return False
    for request in (command.get("request") or {}, report.get("request") or {}):
        if (request.get("target_memory") != reference or request.get("goal") != action["goal"]
                or request.get("click_kind", "single") != "single" or request.get("selection_intent") is not None
                or request.get("capture_roi") is not None):
            return False
    resolution = report.get("memory_resolution") or {}
    data = report["response"].get("data") or {}
    scene = data.get("result", data).get("memory_grounding_dispatch_scene") or {}
    before = report.get("capture") or {}
    return (resolution.get("status") == "matched" and resolution.get("context_verified") is True
            and scene.get("context_verified") is True and resolution.get("reference") == reference == scene.get("reference")
            and before.get("frame_id") == "before_input" and before.get("sha256") is not None
            and before["sha256"] == scene.get("sha256") and before.get("roi") is None)


def memory_result_observation_context(capability, report):
    """Only the host capability and a confirmed returned click enable polling.

An input_sequence's focus click is not its completed text/submit action; it
retains the existing observation path until a final-action contract exists.
"""
    if type(capability) is not FunctionMemoryGrounding or not _returned_click(report):
        return None
    context = capability._context
    capability.validate(report.get("request"), context)
    step = next(row for row in context["plan"]["steps"] if row["step_id"] == context["step_id"])
    if (step["action"]["kind"] != "click" or step["verification"].get("kind") != "agent_judgment"
            or "image_check" not in step["verification"]):
        return None
    return deepcopy(context["plan"]), deepcopy(step)


def observe_memory_result(capability, report, capture, *, library_root, timeout_ms,
                          cancelled, wait, clock=perf_counter, interval_ms=100):
    """Return a real after-frame as soon as every pinned local check matches.

The deadline includes reference loading, captures and matching. Synchronous
capture I/O cannot be interrupted: a late frame is returned truthfully, but is
never labelled an in-budget condition match. Timeout returns the last actual
frame, without a speculative extra capture or any input retry.
"""
    context = memory_result_observation_context(capability, report)
    if context is None:
        raise ValueError("function_memory_result_observation_unavailable")
    if (type(timeout_ms) is not int or not 0 < timeout_ms <= 2000
            or type(interval_ms) is not int or not 1 <= interval_ms <= 250
            or not all(callable(value) for value in (capture, cancelled, wait, clock))):
        raise ValueError("function_memory_result_observation_budget_invalid")
    started = clock()
    deadline = started + timeout_ms / 1000
    plan, step = context
    checks = local_image_checks(plan, step)
    references = {}
    samples = []
    last = None
    capture_ms = match_ms = 0.0

    def check_cancel():
        state = cancelled()
        if type(state) is not bool:
            raise MemoryObservationError("function_memory_observation_cancel_state_unknown")
        if state:
            raise MemoryObservationError("function_memory_observation_cancelled")

    def finish(status):
        if last is None:
            raise MemoryObservationError("function_memory_observation_budget_before_capture")
        return last, {"schema_version": "function_memory_result_observation.v1",
            "status": status, "source": "function_memory_image", "timeout_ms": timeout_ms,
            "elapsed_ms": round((clock() - started) * 1000, 3),
            "capture_elapsed_ms": round(capture_ms, 3), "match_elapsed_ms": round(match_ms, 3),
            "interval_ms": interval_ms, "samples": samples, "after_sha256": last["sha256"],
            "deadline_exceeded": clock() > deadline,
            "deadline_scope": "sampling_budget_not_io_timeout", "fixed_render_wait_ms": 0,
            "task_effect_verified": None, "automatic_retry_allowed": False}

    check_cancel()
    library = SimpleNamespace(_artifact_root=Path(library_root))
    for name, check in checks.items():
        if clock() >= deadline:
            return finish("timed_out")
        references[name] = load_reference_image(library, check)
        check_cancel()
    while clock() < deadline:
        check_cancel()
        at = clock()
        last = capture()
        capture_ms += (clock() - at) * 1000
        check_cancel()
        if clock() >= deadline:
            samples.append({"elapsed_ms": round((clock() - started) * 1000, 3),
                "capture_sha256": last["sha256"], "status": "capture_finished_after_deadline"})
            return finish("timed_out")
        # Reuse the exact capture identity/hash binding used by settlement.
        frame = {**last, **decision_frame(last, report["target_identity"], role="after")}
        matches = {}
        for name, check in checks.items():
            check_cancel()
            if clock() >= deadline:
                break
            at = clock()
            proof = match_image_check(check, references[name], frame)
            match_ms += (clock() - at) * 1000
            matches[name] = {key: proof.get(key) for key in ("matched", "ambiguous", "score", "reason")}
        check_cancel()
        matched = (clock() < deadline and set(matches) == set(checks)
            and all(row["matched"] is True and row["ambiguous"] is False for row in matches.values()))
        samples.append({"elapsed_ms": round((clock() - started) * 1000, 3),
            "capture_id": frame["capture_id"], "capture_sha256": frame["sha256"],
            "status": ("condition_met" if matched else "matching_finished_after_deadline"
                if clock() >= deadline else "not_matched"), "matches": matches})
        if matched:
            return finish("condition_met")
        remaining = deadline - clock()
        if remaining <= 0:
            break
        if wait(min(interval_ms / 1000, remaining)):
            raise MemoryObservationError("function_memory_observation_cancelled")
        check_cancel()
    return finish("timed_out")
