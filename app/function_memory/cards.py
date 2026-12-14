"""Small, read-only function descriptions for the connected caller's judgment.

Cards are data for the main Agent, never a semantic matcher or input authority.
Only explicitly selected fields leave the catalog; replay assets and old input
values remain behind the existing exact-revision compile boundary.
"""
from copy import deepcopy
import re

from app.agent.packaged_application_identity import (
    APPLICATION_FIELDS, PACKAGE_FIELDS, package_scope, shared_application_host,
)


def application_filter(value):
    if type(value) is str:
        value = {"executable_name": value}
    if value is not None:
        if (type(value) is not dict or not value or "executable_name" not in value
                or set(value) - APPLICATION_FIELDS
                or any(type(item) is not str or not item.strip() or len(item) > 1000
                       for item in value.values())
                or PACKAGE_FIELDS.intersection(value) and package_scope(value) is None):
            raise ValueError("function_memory_application_filter_invalid")
        return deepcopy(value)
    return None


def application_matches(stored, current, *, allow_unknown_package=False):
    """A supplied current identity must satisfy every saved application scope."""
    if current is None:
        return allow_unknown_package
    if not all(type(current.get(key)) is str and current[key].casefold() == value.casefold()
               for key, value in stored.items() if key not in PACKAGE_FIELDS):
        return False
    if not PACKAGE_FIELDS.intersection(stored):
        return True
    saved, actual = package_scope(stored), package_scope(current)
    if saved is None:
        return False
    if actual is not None:
        return saved == actual
    return allow_unknown_package and not PACKAGE_FIELDS.intersection(current)


def _references(value):
    if type(value) is dict:
        if value.get("source") == "input":
            yield value["name"]
        for child in value.values():
            yield from _references(child)
    elif type(value) is list:
        for child in value:
            yield from _references(child)


def _has_literal_binding(value):
    if type(value) is dict:
        return (value.get("source") in ("literal", "constant")
                or any(_has_literal_binding(child) for child in value.values()))
    return type(value) is list and any(_has_literal_binding(child) for child in value)


def _redactor(definition):
    # Defaults never become this invocation's inputs. Also remove copies of
    # those known values if an old title or condition happened to include them.
    return _value_redactor({name: spec["default"] for name, spec in definition["parameters"].items()
                            if "default" in spec})


def _value_redactor(values):
    literals = {}
    spellings = set()
    for name, value in values.items():
        if type(value) in (str, int, bool) and str(value):
            literals[str(value).casefold()] = "{input:" + name + "}"
            spellings.update((str(value), str(value).casefold()))
    if not literals:
        return lambda text: text
    pattern = re.compile("|".join(re.escape(value) for value in sorted(spellings, key=len, reverse=True)), re.I)
    return lambda text: pattern.sub(lambda match: literals.get(match.group().casefold(), "{input}"), text)


def _semantic_texts(definition):
    """Inspect displayed labels and caller-authored step IDs, not binding syntax or hashes."""
    plan = definition["plan"]
    yield definition["title"]
    yield plan["title"]
    yield plan["goal"]
    for step in plan["steps"]:
        yield step["step_id"]
        action = step["action"]
        yield action.get("goal", action.get("field_goal"))
        for choice in action.get("target_identity", {}).get("choices", []):
            yield choice["description"]
    for rule in [step["verification"] for step in plan["steps"]] + [plan["completion"]["verification"]]:
        for key in ("decision_condition", "target_description"):
            if key in rule:
                yield rule[key]
        yield from rule.get("allowed_states", [])
        if "condition" in rule:
            yield rule["condition"]["text"]
        if "wait_policy" in rule:
            yield rule["wait_policy"]["loading_condition"]
        if "condition_binding" in rule:
            template = rule["condition_binding"]["template"]
            # This validated placeholder is syntax, not an old input value.
            yield from template["text_template"].split("{record_id}")
            yield from template["allowed_states"]
    contract = definition.get("function_contract")
    if contract:
        yield from contract["agent_prepares"]
        yield from contract["return_to_agent"]["checklist"]


def _contains_semantic_values(definition, redact):
    return any(redact(text) != text for text in _semantic_texts(definition))


def has_known_values_in_semantics(definition, values):
    """Detect known invocation data in permanent prose, excluding input syntax."""
    return _contains_semantic_values(definition, _value_redactor(values))


def _verification(rule, redact):
    result = {"kind": rule["kind"]}
    if "decision_condition" in rule:
        result["effect"] = redact(rule["decision_condition"])
    elif "condition_binding" in rule:
        binding = rule["condition_binding"]
        result["effect"] = "{record_id}".join(
            redact(part) for part in binding["template"]["text_template"].split("{record_id}"))
        result["condition_inputs"] = sorted(set(_references(binding)))
    if "image_check" in rule:
        result["local_image_check"] = True
    if "target_description" in rule:
        result["target_description"] = redact(rule["target_description"])
    if "condition" in rule:
        # Two revisions can use the same control with distinct visible results.
        # Preserve the native condition even when a separate Decision check exists.
        condition = rule["condition"]
        result["native_condition"] = True
        result["condition"] = {"text": redact(condition["text"]), "control_type": condition["control_type"]}
        result.setdefault("effect", result["condition"]["text"])
    if "review_policy" in rule:
        result["review_policy"] = rule["review_policy"]
    return result


def function_card(entry, *, library_root=None):
    """Project a validated immutable entry, or omit a legacy fixed-value plan.

    A card describes every action, including recognition, reads and submissions.
    A partly learned plan is explicitly mixed rather than a pure fixed function.
    """
    definition = entry["definition"]
    plan = definition["plan"]
    if entry["status"] not in {"reviewed", "enabled"} or _has_literal_binding(plan):
        return None
    for step in plan["steps"]:
        action = step["action"]
        if action["kind"] == "input_sequence" and not (
                type(action["text"]) is dict and action["text"].get("source") == "input"):
            return None
    from .automatic_step import standalone_source_allowed
    trusted_source = standalone_source_allowed(library_root, entry)
    # Historical standalone cards created from plan tickets have no input
    # map. Their titles and action labels may contain the original task data.
    redact = _redactor(definition) if trusted_source else lambda _: "[unverified source]"
    steps = []
    for step in plan["steps"]:
        action = step["action"]
        item = {"step_id": redact(step["step_id"]), "kind": action["kind"],
            "goal": redact(action.get("goal", action.get("field_goal"))),
            "grounding": "stored_template" if "target_memory" in action else
                         "current_selector" if "target" in action else "current_recognition",
            "verification": _verification(step["verification"], redact)}
        if action["kind"] == "click":
            item["click_kind"] = action.get("click_kind", "single")
        elif action["kind"] == "input_sequence":
            item.update(input_parameter=action["text"]["name"],
                clear_existing=action["clear_existing"], submit_search=action["submit_search"])
        steps.append(item)
    contract = definition.get("function_contract")
    fixed = (any(step["kind"] in {"click", "input_sequence"} for step in steps)
             and all(step["kind"] == "read_text" or step["grounding"] == "stored_template" for step in steps))
    # Redacting a card cannot change an authenticated compiled plan. A known
    # old value in stored prose could still direct a side effect or validate an
    # old object, so keep that card as reference material until it is revised.
    current_semantics = not _contains_semantic_values(definition, redact)
    package_identified = (not shared_application_host(definition["application"]["executable_name"])
                          or package_scope(definition["application"]) is not None)
    automatic = fixed and current_semantics and package_identified and trusted_source
    completion = _verification(plan["completion"]["verification"], redact)
    return {
        "schema_version": "function_card.v1",
        "memory_id": entry["memory_id"], "revision_sha256": entry["revision_sha256"],
        "application": deepcopy(definition["application"]), "status": entry["status"],
        "eligibility": {"reuse": trusted_source and entry["status"] == "enabled"
            and entry["enabled_revision_sha256"] == entry["revision_sha256"], "trial": trusted_source,
            "automatic_prepare": automatic},
        "recommended_mode": ("reuse" if entry["status"] == "enabled"
            and entry["enabled_revision_sha256"] == entry["revision_sha256"] else "trial")
            if automatic else None,
        "function_id": contract["function_id"] if contract else None,
        "title": redact(definition["title"]), "goal": redact(plan["goal"]),
        "execution_scope": "fixed_ui_sequence" if fixed else "mixed_plan",
        "preconditions": [redact(text) for text in contract["agent_prepares"]] if contract else [],
        "preconditions_recorded": contract is not None,
        "parameters": {name: {"type": spec["type"], "required": spec["required"]}
                       for name, spec in definition["parameters"].items()},
        "current_inputs_required": sorted(set(_references(plan)) | {
            name for name, spec in definition["parameters"].items() if spec["required"] or "default" in spec}),
        "preparation": deepcopy(contract["preparation"]) if contract else {},
        "preparation_verified": False,
        "effects": [completion["effect"]] if "effect" in completion else [],
        "completion": completion,
        "business_verification_required": True,
        "business_checks": [redact(text) for text in contract["return_to_agent"]["checklist"]]
                           if contract else [],
        "steps": steps,
    }


__all__ = ["application_filter", "application_matches", "function_card", "has_known_values_in_semantics"]
