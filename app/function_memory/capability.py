"""Fixed software-function contracts and per-invocation Agent declarations.

Prepared context records what the Agent says it prepared. It never proves the
selection, data, or business result correct, and never supplies UI action input.
"""
from copy import deepcopy
import re


_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,159}\Z")
_FUNCTION = re.compile(r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+\Z")
_TYPES = {"string": str, "boolean": bool, "integer": int}
_CONTRACT_FIELDS = {"function_id", "agent_prepares", "preparation", "completion_scope", "return_to_agent"}
_INVOCATION_FIELDS = _CONTRACT_FIELDS | {"schema_version", "prepared_context", "preparation_verified"}


def _texts(value, label):
    if (type(value) is not list or not 1 <= len(value) <= 32
            or any(type(item) is not str or not item.strip() or len(item) > 4000 for item in value)):
        raise ValueError("function_memory_" + label + "_invalid")


def validate_function_contract(value):
    """Validate the permanent function boundary, independent from a run."""
    if type(value) is not dict or set(value) != _CONTRACT_FIELDS:
        raise ValueError("function_memory_function_contract_fields_invalid")
    if (type(value["function_id"]) is not str or len(value["function_id"]) > 160
            or not _FUNCTION.fullmatch(value["function_id"])):
        raise ValueError("function_memory_function_id_invalid")
    _texts(value["agent_prepares"], "agent_prepares")
    if value["completion_scope"] != "fixed_ui_sequence":
        raise ValueError("function_memory_completion_scope_invalid")
    preparation = value["preparation"]
    if type(preparation) is not dict or len(preparation) > 128:
        raise ValueError("function_memory_preparation_invalid")
    for name, spec in preparation.items():
        if (type(name) is not str or not _NAME.fullmatch(name) or type(spec) is not dict
                or set(spec) != {"type", "required"} or type(spec["type"]) is not str
                or spec["type"] not in _TYPES or type(spec["required"]) is not bool):
            raise ValueError("function_memory_preparation_field_invalid")
    handoff = value["return_to_agent"]
    if (type(handoff) is not dict or set(handoff) != {"verification_required", "checklist"}
            or handoff["verification_required"] is not True):
        raise ValueError("function_memory_return_to_agent_invalid")
    _texts(handoff["checklist"], "business_checklist")
    return deepcopy(value)


def validate_prepared_context(value):
    """Validate declaration shape; the catalog also checks the pinned schema."""
    if type(value) is not dict or len(value) > 128:
        raise ValueError("function_memory_prepared_context_invalid")
    for name, item in value.items():
        if (type(name) is not str or not _NAME.fullmatch(name)
                or type(item) not in (str, bool, int)
                or type(item) is str and (not item.strip() or len(item) > 4000)):
            raise ValueError("function_memory_prepared_context_invalid")
    return deepcopy(value)


def bind_prepared_context(contract, prepared_context):
    """Bind explicit, current declarations without inferred/default readiness."""
    preparation = contract["preparation"]
    required = {name for name, spec in preparation.items() if spec["required"]}
    if prepared_context is None:
        if required:
            error = ValueError("function_memory_prepared_context_required")
            error.missing_fields = sorted(required)
            raise error
        prepared_context = {}
    context = validate_prepared_context(prepared_context)
    if set(context) - set(preparation):
        error = ValueError("function_memory_prepared_context_unknown")
        error.unknown_fields = sorted(set(context) - set(preparation))
        raise error
    if required - set(context):
        error = ValueError("function_memory_prepared_context_missing")
        error.missing_fields = sorted(required - set(context))
        raise error
    invalid = [name for name in context if type(context[name]) is not _TYPES[preparation[name]["type"]]]
    if invalid:
        error = ValueError("function_memory_prepared_context_type_invalid")
        error.invalid_fields = sorted(invalid)
        raise error
    return context


def invocation_contract(definition, *, prepared_context=None):
    """Return a declarative handoff descriptor, never a completion/result flag.

    v1 has no software-function contract and returns None. The caller supplies
    the pinned definition for a frozen plan; bindings do not duplicate it.
    """
    if (type(definition) is not dict or type(definition.get("schema_version")) is not str
            or definition["schema_version"] not in {"function_memory.v1", "function_memory.v2"}):
        raise ValueError("function_memory_definition_schema_invalid")
    if definition["schema_version"] == "function_memory.v1":
        if prepared_context is not None:
            raise ValueError("function_memory_prepared_context_unsupported")
        return None
    contract = validate_function_contract(definition.get("function_contract"))
    context = None if prepared_context is None else bind_prepared_context(contract, prepared_context)
    return {"schema_version": "function_invocation_contract.v1", **contract,
            "prepared_context": context, "preparation_verified": False}


def validate_invocation_contract(value, *, require_prepared=False):
    """Validate a descriptor snapshot; its containing source supplies authority."""
    if (type(value) is not dict or set(value) != _INVOCATION_FIELDS
            or value["schema_version"] != "function_invocation_contract.v1"
            or value["preparation_verified"] is not False):
        raise ValueError("function_memory_invocation_contract_invalid")
    contract = validate_function_contract({key: value[key] for key in _CONTRACT_FIELDS})
    context = value["prepared_context"]
    # Omission is normalized during compilation only. The stored invocation
    # must have the explicit object that was bound to its original plan.
    if context is None and require_prepared:
        raise ValueError("function_memory_prepared_context_required")
    if context is not None:
        context = bind_prepared_context(contract, context)
    return {"schema_version": value["schema_version"], **contract,
            "prepared_context": context, "preparation_verified": False}


__all__ = ["validate_function_contract", "validate_prepared_context", "bind_prepared_context",
           "invocation_contract", "validate_invocation_contract"]
