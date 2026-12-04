"""Compose a fixed function from original session receipts, without execution.

The caller chooses the stable steps and their order. Source actions, images and
input facts still come from ``propose_step``; no caller-supplied success receipt
or recording snapshot is accepted here. Saving/reviewing/trial remain explicit.
"""
from copy import deepcopy

from .authoring import _automatic_anchor, _box, _distinct_target_anchor, _image, inspect_runtime_step, propose_step
from .capability import validate_function_contract
from .catalog import _copy, _definition, _identifier, _text
from .result_review import apply_result_instruction


def definition_graph(definition):
    """A view of the existing linear contract, not a second execution graph."""
    steps = definition["plan"]["steps"]
    labels = definition.get("presentation", {}).get("step_labels", {})
    return {"kind": "linear", "start_step_id": steps[0]["step_id"],
        "end_step_id": steps[-1]["step_id"],
        "nodes": [{"step_id": step["step_id"], "action_kind": step["action"]["kind"],
                   "label": labels.get(step["step_id"], step["action"].get("goal", step["action"].get("field_goal"))),
                   "verification": deepcopy(step["verification"])} for step in steps],
        "edges": [{"from": left["step_id"], "to": right["step_id"]}
                  for left, right in zip(steps, steps[1:])]}


def propose_sequence(session_dir, library_root, request):
    """Return an unsaved v2 definition with explicit parameters and provenance."""
    request = _copy(request)
    fields = {"memory_id", "title", "goal", "function_contract", "steps"}
    if type(request) is not dict or set(request) != fields:
        raise ValueError("function_memory_sequence_request_invalid")
    _identifier(request["memory_id"], "id")
    _text(request["title"], "title")
    _text(request["goal"], "goal")
    contract = validate_function_contract(request["function_contract"])
    rows = request["steps"]
    if type(rows) is not list or not rows:
        raise ValueError("function_memory_sequence_steps_required")
    sources, step_ids, input_names = set(), set(), set()
    for index, row in enumerate(rows):
        required = {"execution_request_id", "target_bbox"}
        if (type(row) is not dict or not required <= set(row)
                or set(row) - required - {"anchor_bbox", "after_bbox", "step_id", "parameter_name", "label", "result_instruction"}):
            raise ValueError("function_memory_sequence_step_invalid")
        # Let authoring enforce its narrower original-request ID grammar too.
        source = _identifier(row["execution_request_id"], "source_id")
        step_id = _identifier(row.get("step_id", "step-" + str(index + 1)), "step_id")
        if source in sources or step_id in step_ids:
            raise ValueError("function_memory_sequence_duplicate_step")
        sources.add(source)
        step_ids.add(step_id)
        if "parameter_name" in row:
            _identifier(row["parameter_name"], "parameter_name")
        if "label" in row:
            _text(row["label"], "step_label", 200)
        if "result_instruction" in row:
            _text(row["result_instruction"], "result_instruction")

    # Validate every source, region geometry and parameter binding before
    # importing the first image asset.
    # Recheck the pins while importing so a changed later receipt cannot silently
    # replace a source that passed this preflight.
    inspected_sources = []
    application, window_identity = None, None
    for index, row in enumerate(rows):
        inspected = inspect_runtime_step(session_dir, row["execution_request_id"])
        before = inspected["frames"]["before"]
        before_size = [before["width"], before["height"]]
        target = _box(row["target_bbox"], before_size, "target_bbox")
        if "anchor_bbox" in row:
            anchor = _box(row["anchor_bbox"], before_size, "anchor_bbox")
        else:
            before_raw, _ = _image(inspected["session"], inspected["event"]["before"])
            after_raw, _ = _image(inspected["session"], inspected["event"]["after"])
            anchor = _automatic_anchor(inspected["action"], target, before_raw, after_raw)
        _distinct_target_anchor(target, anchor)
        if "after_bbox" in row:
            after = inspected["frames"]["after"]
            _box(row["after_bbox"], [after["width"], after["height"]], "after_bbox")
        current_app = inspected["application"]
        if application is None:
            application = deepcopy(current_app)
        elif current_app != application:
            # Host certification compares each recipe's stored scope exactly.
            # Do not accept a draft here that the existing backend cannot run.
            raise ValueError("function_memory_sequence_application_mismatch")
        source_identity = inspected["window_identity"]
        if window_identity is None:
            window_identity = deepcopy(source_identity)
        elif window_identity != source_identity:
            raise ValueError("function_memory_sequence_window_mismatch")
        if inspected["parameters"]:
            # Do not accidentally tie two fields to the same recorded text.
            name = row.get("parameter_name", "text_" + str(index + 1))
            if name in input_names:
                raise ValueError("function_memory_sequence_parameter_conflict")
            input_names.add(name)
        elif "parameter_name" in row:
            raise ValueError("function_memory_sequence_parameter_without_input")
        if "result_instruction" in row and (inspected["action"]["kind"] != "click" or "after_bbox" not in row):
            raise ValueError("function_memory_result_instruction_requires_click_after_evidence")
        inspected_sources.append((inspected, anchor))

    candidates, steps, parameters, provenance, unresolved = [], [], {}, [], []
    labels, step_evidence = {}, {}
    for index, (row, (inspected, anchor)) in enumerate(zip(rows, inspected_sources)):
        candidate = propose_step(session_dir, library_root,
            {key: value for key, value in row.items() if key not in {"step_id", "parameter_name", "label", "result_instruction"}},
            expected_source_fingerprint=inspected["source_fingerprint"],
            **({"prepared_anchor": anchor} if "anchor_bbox" not in row else {}))
        step = deepcopy(candidate["step"])
        step["step_id"] = row.get("step_id", "step-" + str(index + 1))
        if "label" in row:
            labels[step["step_id"]] = row["label"]
        if "result_instruction" in row:
            step_evidence[step["step_id"]] = apply_result_instruction(step, row["result_instruction"])
        if candidate["parameters"]:
            name = row.get("parameter_name", "text_" + str(index + 1))
            parameters[name] = deepcopy(candidate["parameters"]["text"])
            step["action"]["text"] = {"source": "input", "name": name}
        steps.append(step)
        candidates.append(candidate)
        provenance.append({"step_id": step["step_id"], **deepcopy(candidate["source"])})
        unresolved.extend({"step_id": step["step_id"], "reason": reason}
                          for reason in candidate["unresolved_items"])

    final_rule = deepcopy(steps[-1]["verification"])
    if "image_check" not in final_rule and "decision_condition" not in final_rule:
        # The user's explicit goal is a Main review condition, never an inferred
        # visual rule or proof of success. The missing image condition remains
        # visible in unresolved_items.
        final_rule["decision_condition"] = request["goal"]
    definition = _definition({"schema_version": "function_memory.v2",
        "memory_id": request["memory_id"], "title": request["title"],
        "application": application, "parameters": parameters, "function_contract": contract,
        **({"presentation": {"step_labels": labels,
            **({"step_evidence": step_evidence} if step_evidence else {})}} if labels or step_evidence else {}),
        "plan": {"schema_version": "task_plan.v3", "title": request["title"], "goal": request["goal"],
                 "steps": steps, "completion": {"step_id": steps[-1]["step_id"], "verification": final_rule}}})
    return {"schema_version": "function_memory_sequence_candidate.v1", "status": "draft",
        "input_executed": False, "review_required": True, "definition": definition,
        "graph": definition_graph(definition), "sources": provenance,
        "candidates": candidates, "unresolved_items": unresolved,
        "task_effect_verified": None, "ordering": "caller_selected"}


__all__ = ["definition_graph", "propose_sequence"]
