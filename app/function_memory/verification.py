"""Approved function-memory image proofs over the original execution after-frame.

This module only reads pinned evidence. It never captures the desktop, repeats
input, or invokes a judgment service. The settling consumer recomputes the pixels.
"""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import re
from types import SimpleNamespace

from app.desktop_review.external_mapping import canonical_json_bytes
from app.learning_memory.image_verification import (
    image_proof_current, load_reference_image, match_image_check, validate_image_check,
)
from .binding import validate_function_memory_binding


_HASH = re.compile(r"[0-9a-f]{64}\Z")
_FRAME_FIELDS = ("capture_id", "sha256", "image_path", "window_identity", "role",
                 "image_size", "window_rect")


def _digest(value):
    return sha256(canonical_json_bytes(value)).hexdigest()


def _rule(plan, step):
    binding = validate_function_memory_binding(plan.get("function_memory"))
    if plan.get("schema_version") != "task_plan.v3" or step not in plan.get("steps", []):
        raise ValueError("function_memory_image_source_binding_invalid")
    rule = step.get("verification") or {}
    if (rule.get("kind") != "agent_judgment" or "image_check" not in rule
            or "decision_condition" in rule or "condition_binding" in rule
            or step.get("action", {}).get("kind") == "read_text"):
        raise ValueError("function_memory_image_rule_invalid")
    return binding, rule, validate_image_check(rule["image_check"])


def _unavailable(check, frame, reason):
    return {"contract_version": "workflow_image_match.v1", "check_sha256": _digest(check),
        "reference_sha256": check["reference_sha256"], "capture_id": frame.get("capture_id"),
        "capture_sha256": frame.get("sha256"), "threshold": check["threshold"],
        "template_bbox": deepcopy(check["template_bbox"]), "search_roi": deepcopy(check["search_roi"]),
        "matched": False, "ambiguous": False, "bbox": None, "score": None, "reason": reason}


def _geometry_available(frame):
    size, rect = frame.get("image_size"), frame.get("window_rect")
    return (isinstance(size, dict) and set(size) == {"width", "height"}
        and all(type(size[key]) is int and size[key] > 0 for key in size)
        and isinstance(rect, list) and len(rect) == 4 and all(type(n) is int for n in rect)
        and rect[2] > rect[0] and rect[3] > rect[1])


def _completion_rule(plan, step):
    completion = plan.get("completion") or {}
    rule = completion.get("verification") or {}
    if (completion.get("step_id") != step["step_id"] or rule == step["verification"]
            or rule.get("kind") != "agent_judgment" or "image_check" not in rule
            or {"decision_condition", "condition_binding", "wait_policy", "render_grace_ms"}.intersection(rule)):
        return None
    return rule, validate_image_check(rule["image_check"])


def local_image_checks(plan, step):
    """Return the validated same-frame step and independent final-goal checks."""
    _binding, _verification, check = _rule(plan, step)
    checks = {"step": check}
    completion = _completion_rule(plan, step)
    if completion is not None:
        checks["completion"] = completion[1]
    return checks


def _match(check, frame, library_root):
    if not _geometry_available(frame):
        return _unavailable(check, frame, "function_memory_frame_geometry_missing")
    if library_root is None:
        return _unavailable(check, frame, "function_memory_reference_unavailable")
    try:
        reference = load_reference_image(SimpleNamespace(_artifact_root=Path(library_root)), check)
    except (OSError, ValueError):
        return _unavailable(check, frame, "function_memory_reference_unavailable")
    return match_image_check(check, reference, frame)


def build_local_image_proof(plan, step, frame, *, library_root):
    """Match a pinned rule against its authenticated original after-frame.

    ``frame`` is ``{**capture, **verified_observation, **decision_frame}``, so
    geometry comes from the original receipt rather than a new observation.
    Unavailable evidence produces an explicit non-match for Main review.
    """
    binding, rule, check = _rule(plan, step)
    if (not isinstance(frame, dict) or frame.get("role") != "after"
            or not isinstance(frame.get("capture_id"), str) or not frame["capture_id"]
            or not isinstance(frame.get("image_path"), str) or not frame["image_path"]
            or not isinstance(frame.get("sha256"), str) or _HASH.fullmatch(frame["sha256"]) is None
            or not isinstance(frame.get("window_identity"), dict)):
        raise ValueError("function_memory_image_frame_invalid")
    frozen_frame = {key: deepcopy(frame.get(key)) for key in _FRAME_FIELDS}
    proof = {"schema_version": "function_memory_image_proof.v1", "function_memory": deepcopy(binding),
        "step_id": step["step_id"], "rule_sha256": _digest(rule), "frame": frozen_frame,
        "image_match": _match(check, frame, library_root)}
    completion = _completion_rule(plan, step)
    if completion is not None:
        from app.execution.task_plan_contract import completion_snapshot
        completion_rule, completion_check = completion
        proof["completion"] = {"schema_version": "function_memory_completion_image_proof.v1",
            "completion_snapshot_sha256": _digest(completion_snapshot(plan)),
            "rule_sha256": _digest(completion_rule),
            "image_match": _match(completion_check, frame, library_root)}
    return proof


def local_completion_image_proven(plan, result):
    """Project both bound image proofs; the settling backend rechecks pixels.

    This projection never substitutes step success for a different final goal.
    It cannot authenticate pixels by itself and is consumed only together with
    ``validate_local_image_proof`` in the original evidence settlement path.
    """
    if (result.get("judged_by") != "function_memory" or result.get("verdict") != "success"
            or result.get("original_input_status") != "completed"):
        return False
    try:
        step = plan["steps"][-1]
        binding, rule, check = _rule(plan, step)
        completion = _completion_rule(plan, step)
        if completion is None:
            return False
        completion_rule, completion_check = completion
        from app.execution.task_plan_contract import completion_snapshot
        proof = result.get("function_memory_proof") or {}
        goal = proof.get("completion") or {}
        frame = proof.get("frame") or {}
        if (result.get("step_id") != step["step_id"] or proof.get("step_id") != step["step_id"]
                or proof.get("schema_version") != "function_memory_image_proof.v1"
                or proof.get("function_memory") != binding or proof.get("rule_sha256") != _digest(rule)
                or frame.get("role") != "after" or frame.get("window_identity") != result.get("target_identity")
                or rule.get("review_policy") == "always_main" or completion_rule.get("review_policy") == "always_main"
                or goal.get("schema_version") != "function_memory_completion_image_proof.v1"
                or goal.get("completion_snapshot_sha256") != _digest(completion_snapshot(plan))
                or goal.get("rule_sha256") != _digest(completion_rule)):
            return False
        def current(check, matched):
            return image_proof_current(check, {"source": "image_template", "capture_id": frame.get("capture_id"),
                "capture_sha256": frame.get("sha256"), "image_size": frame.get("image_size"),
                "values": {"image_check": matched}})
        return current(check, proof.get("image_match")) and current(completion_check, goal.get("image_match"))
    except (KeyError, TypeError, ValueError, AttributeError):
        return False


def validate_local_image_proof(plan, step, frame, result, *, library_root, always_main=False):
    """Reauthenticate a saved proof at settlement, including its actual pixels.

    Returns the freshly computed proof. A caller may accept a non-match only as
    an uncertain runtime result; local success requires a complete unique match.
    """
    expected = build_local_image_proof(plan, step, frame, library_root=library_root)
    stored = result.get("function_memory_proof")
    if (stored != expected and isinstance(stored, dict) and result.get("judged_by") == "runtime"
            and result.get("verdict") == "uncertain"):
        # Earlier versions recorded a non-match for every changed viewport.
        # Replay only that exact negative receipt over the authenticated frame.
        for role, check in local_image_checks(plan, step).items():
            old = stored if role == "step" else stored.get("completion")
            new = expected if role == "step" else expected["completion"]
            if isinstance(old, dict) and "current_size" in new["image_match"]:
                previous_miss = _unavailable(check, frame, "workflow_image_current_size_changed")
                if old.get("image_match") == previous_miss:
                    new["image_match"] = previous_miss
    if stored != expected:
        raise ValueError("function_memory_image_proof_changed")
    if result.get("judged_by") == "function_memory":
        if (result.get("verdict") != "success" or expected["image_match"].get("matched") is not True
                or expected["image_match"].get("ambiguous") is not False
                or always_main or step["verification"].get("review_policy") == "always_main"
                or "completion" in expected and not local_completion_image_proven(plan, result)):
            raise ValueError("function_memory_image_success_proof_invalid")
    elif result.get("judged_by") != "runtime" or result.get("verdict") != "uncertain":
        raise ValueError("function_memory_image_result_binding_invalid")
    return expected


__all__ = ["build_local_image_proof", "validate_local_image_proof", "local_completion_image_proven", "local_image_checks"]
