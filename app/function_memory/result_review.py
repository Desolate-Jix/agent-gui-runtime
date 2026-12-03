"""Preserve teaching pixels while requiring Main to judge a variable result."""
from copy import deepcopy

from app.learning_memory.image_verification import validate_image_check
from .catalog import _text


def apply_result_instruction(step, instruction, *, archived_check=None):
    """Replace a click's fixed image proof with an explicit Main condition.

    The returned presentation evidence remains editable and inspectable, but is
    excluded from runtime verification. Existing archived evidence supports
    editing an already semantic step without restoring image-based success.
    """
    instruction = _text(instruction, "result_instruction")
    check = step["verification"].get("image_check")
    if check is None:
        check = archived_check
    if step["action"]["kind"] != "click" or check is None:
        raise ValueError("function_memory_result_instruction_requires_click_after_evidence")
    evidence = {"after_image_check": deepcopy(validate_image_check(check))}
    step["verification"] = {"kind": "agent_judgment", "decision_condition": instruction,
                            "review_policy": "always_main"}
    return evidence


__all__ = ["apply_result_instruction"]
