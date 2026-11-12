"""Structural function-memory binding; host catalog admission supplies authority."""
from copy import deepcopy
import re


def validate_function_memory_binding(value):
    version = value.get("schema_version") if isinstance(value, dict) else None
    fields = {"schema_version", "memory_id", "revision_sha256", "mode"}
    if version == "function_memory_binding.v2":
        fields.add("prepared_context")
    if (not isinstance(value, dict)
            or set(value) != fields
            or not isinstance(version, str) or version not in {"function_memory_binding.v1", "function_memory_binding.v2"}
            or not isinstance(value.get("memory_id"), str)
            or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,159}", value["memory_id"]) is None
            or not isinstance(value.get("revision_sha256"), str)
            or re.fullmatch(r"[0-9a-f]{64}", value["revision_sha256"]) is None
            or not isinstance(value.get("mode"), str) or value["mode"] not in {"trial", "reuse"}):
        raise ValueError("function_memory_binding_invalid")
    if version == "function_memory_binding.v2":
        from .capability import validate_prepared_context
        try:
            validate_prepared_context(value["prepared_context"])
        except ValueError as error:
            raise ValueError("function_memory_binding_invalid") from error
    return deepcopy(value)
