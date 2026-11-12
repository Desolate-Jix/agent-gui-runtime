"""Structural function-memory binding; host catalog admission supplies authority."""
from copy import deepcopy
import re


def validate_function_memory_binding(value):
    if (not isinstance(value, dict)
            or set(value) != {"schema_version", "memory_id", "revision_sha256", "mode"}
            or value.get("schema_version") != "function_memory_binding.v1"
            or not isinstance(value.get("memory_id"), str)
            or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,159}", value["memory_id"]) is None
            or not isinstance(value.get("revision_sha256"), str)
            or re.fullmatch(r"[0-9a-f]{64}", value["revision_sha256"]) is None
            or value.get("mode") not in {"trial", "reuse"}):
        raise ValueError("function_memory_binding_invalid")
    return deepcopy(value)
