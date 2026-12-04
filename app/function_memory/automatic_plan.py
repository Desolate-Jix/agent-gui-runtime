"""Learn a verified function from normal plan execution; keep the caller's checks."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import PureWindowsPath
from types import SimpleNamespace

import psutil

from app.core.artifact_paths import artifact_io_path, read_artifact_bytes, resolved_artifact_path
from app.core.json_snapshot import read_json_snapshot, write_json_snapshot
from app.execution.task_plan_backend import _digest
from .automation_settings import learning_enabled
from .catalog import FunctionMemoryCatalog


def _application(target):
    process = psutil.Process(target["process_id"])
    if process.create_time() != target["process_create_time"]:
        raise ValueError("automatic_learning_target_changed")
    return PureWindowsPath(process.exe()).name.casefold()


def _parameters(plan):
    types = {str: "string", int: "integer", bool: "boolean"}
    return {name: {"type": types[type(value)], "required": True} for name, value in plan["inputs"].items()}


def _template(plan):
    return {key: deepcopy(plan[key]) for key in ("schema_version", "title", "goal", "steps", "completion")}


def _parameterize(plan):
    """Keep inline field values on this invocation, including on future calls."""
    from app.execution.task_plan_contract import resolve_action_text
    plan = deepcopy(plan)
    for index, step in enumerate(plan["steps"], 1):
        action = step["action"]
        if action["kind"] != "input_sequence":
            continue
        text = action["text"]
        if isinstance(text, dict) and text.get("source") == "input":
            continue
        name = f"field_{index}"
        while name in plan["inputs"]:
            name += "_"
        plan["inputs"][name] = resolve_action_text(text, plan["inputs"])
        action["text"] = {"source": "input", "name": name}
    return plan


def _eligible(plan):
    if (plan["schema_version"] != "task_plan.v3" or "function_memory" in plan
            or any(type(value) not in (bool, str, int) for value in plan["inputs"].values())):
        return False
    actions = [step["action"] for step in plan["steps"]]
    return (any(a["kind"] == "click" and "target" not in a for a in actions)
            and len(_parameterize(plan)["inputs"]) <= 128)


def _contract(plan):
    template = _template(plan)
    for step in template["steps"]:
        action = step["action"]
        action.pop("target_memory", None)
        if action["kind"] == "click":
            action.setdefault("click_kind", "single")
    return template


def _id(executable, plan):
    return "auto-plan-" + _digest([executable, _contract(plan), _parameters(plan)])


def preserves_requested_verification(backend, plan):
    """Only Runtime-authored plans retain the live caller's original result checks."""
    binding = plan.get("function_memory") or {}
    if not binding.get("memory_id", "").startswith("auto-plan-"):
        return False
    catalog = FunctionMemoryCatalog(backend.function_memory_library_root / "function-memory")
    entry = catalog.get(binding["memory_id"], binding["revision_sha256"])
    review = entry.get("review") or {}
    return (review.get("reviewer_kind") == "runtime" and review.get("reviewer_id") == "verified-plan-learning"
            and binding["memory_id"] == _id(entry["definition"]["application"]["executable_name"].casefold(), plan))


def _journal(backend, run_id):
    # The backend validates the run ID before we use it in a filesystem path.
    return backend._path(run_id).parent / "automatic-learning" / (run_id + ".json")


def _record(path, value):
    artifact_io_path(path.parent).mkdir(parents=True, exist_ok=True)
    write_json_snapshot(path, value)


def _read(path):
    try:
        return read_json_snapshot(path)
    except FileNotFoundError:
        return None


def select_plan(backend, run_id, plan, read_target):
    """Pin opt-in and routing before any input; retrying the same ID cannot switch routes."""
    path = _journal(backend, run_id)
    original = _digest(plan)
    prior = _read(path)
    root = backend.function_memory_library_root
    if prior is None and (not learning_enabled(root) or not _eligible(plan)
                          or artifact_io_path(backend._path(run_id)).is_file()):
        return plan
    target = read_target() if callable(read_target) else read_target
    if prior is not None:
        if prior["request_sha256"] != original or prior["target"] != target:
            raise ValueError("automatic_learning_request_changed")
        if artifact_io_path(backend._path(run_id)).is_file():
            return backend._source(backend.status(run_id))["plan"]
    invocation = _parameterize(plan)
    catalog = FunctionMemoryCatalog(root / "function-memory")
    if prior is None:
        try:
            executable = _application(target)
        except (OSError, psutil.Error, ValueError):
            return plan
        key = _id(executable, invocation)
        try:
            entry = catalog.get(key)
        except ValueError as error:
            if str(error) != "function_memory_not_found":
                raise
            entry = None
        mode = "learn"
        if entry is not None:
            if entry["status"] not in {"reviewed", "enabled"}:
                return plan
            mode = "reuse" if entry["status"] == "enabled" else "trial"
        prior = {"request_sha256": original, "target": target, "executable": executable,
                 "memory_id": key, "mode": mode, "revision_sha256": entry["revision_sha256"] if entry else None}
        _record(path, prior)
    if prior["mode"] == "learn":
        return plan
    selected = catalog.compile(prior["memory_id"], prior["revision_sha256"], invocation["inputs"],
                               mode=prior["mode"], prepared_context={})
    if _contract(selected) != _contract(invocation):
        raise ValueError("automatic_learning_contract_changed")
    return selected


def bind_automatic_plan_admission(coordinator, target, bindings, *, window_identity):
    """Revoke an automatic plan's actual target before any local input claim.

    Host workflow bindings identify the current session's existing journal.
    Manually invoked recipes and legacy workflows have no automatic journal and
    keep their original admission contract.
    """
    output = getattr(coordinator, "_runtime_output_root", None)
    if (target is None or output is None or not isinstance(bindings, dict)
            or not isinstance(bindings.get("run_id"), str)):
        return
    from app.execution.task_plan_backend import TaskPlanBackend, _RUN
    from app.execution.task_plan_cancellation import assert_no_queued_plan_cancel

    if _RUN.fullmatch(bindings["run_id"]) is None:
        return  # Legacy workflow IDs are not automatic task-plan journals.
    session = resolved_artifact_path(output).parent
    root = resolved_artifact_path(coordinator._memory_library_root)
    backend = TaskPlanBackend(session, function_memory_library_root=root)
    run_id = bindings["run_id"]
    journal = _journal(backend, run_id)
    record = _read(journal)
    if record is None:
        return
    pinned = deepcopy(record)
    bound = deepcopy(bindings)
    identity = deepcopy(window_identity)
    reference = deepcopy(target.reference)

    def validate():
        if not learning_enabled(root):
            raise ValueError("function_memory_automatic_learning_disabled")
        if _read(journal) != pinned or pinned.get("mode") not in {"trial", "reuse"}:
            raise ValueError("automatic_learning_dispatch_journal_changed")
        if artifact_io_path(session / "closing.json").exists():
            raise ValueError("automatic_learning_session_closing")
        assert_no_queued_plan_cancel(session, run_id)
        state = backend.status(run_id)
        pending = state.get("pending") or {}
        if (state["status"] != "pending" or state["target_identity"] != identity
                or state["target_identity"] != pinned.get("target")
                or pending.get("execution_request_id") != bound.get("execution_request_id")
                or pending.get("step_id") != bound.get("step_id")
                or pending.get("command_sha256") != bound.get("command_sha256")):
            raise ValueError("automatic_learning_dispatch_ticket_changed")
        command_path = session / "commands" / (pending["execution_request_id"] + ".json")
        if read_json_snapshot(command_path) != pending["suggested_command"]:
            raise ValueError("automatic_learning_dispatch_command_changed")
        plan = backend._source(state)["plan"]
        memory = plan.get("function_memory") or {}
        steps = [step for step in plan["steps"] if step["step_id"] == pending["step_id"]]
        if (len(steps) != 1 or steps[0]["action"] != bound.get("action")
                or steps[0]["action"].get("target_memory") != reference
                or plan["inputs"] != bound.get("inputs") or bound.get("outputs") != {}
                or any(memory.get(key) != pinned.get(key)
                       for key in ("memory_id", "revision_sha256", "mode"))
                or memory.get("memory_id") != _id(pinned["executable"], plan)):
            raise ValueError("automatic_learning_dispatch_plan_changed")
        entry = FunctionMemoryCatalog(root / "function-memory").get(memory["memory_id"])
        if (entry["revision_sha256"] != memory["revision_sha256"]
                or entry["latest_revision_sha256"] != memory["revision_sha256"]
                or entry["status"] not in {"reviewed", "enabled"}
                or (entry.get("review") or {}).get("reviewer_kind") != "runtime"
                or (entry.get("review") or {}).get("reviewer_id") != "verified-plan-learning"
                or memory["mode"] == "reuse" and (entry["status"] != "enabled"
                    or entry["enabled_revision_sha256"] != memory["revision_sha256"])):
            raise ValueError("automatic_learning_dispatch_revision_changed")

    target.bind_admission_validator(validate)


def _save_verified(backend, record, plan, state, catalog):
    from .authoring import propose_step
    from .automatic import suggest_runtime_click

    plan = _parameterize(plan)
    template = _template(plan)
    learned = 0
    application = None
    for step, row in zip(template["steps"], state["history"], strict=True):
        action = step["action"]
        if action["kind"] != "click" or "target" in action:
            continue
        request_id = row["execution_request_id"]
        suggestion = suggest_runtime_click(backend.session, request_id, verified_plan_effect=True)
        if suggestion["status"] != "suggested":
            # A data-dependent selection stays on the original recognition path.
            continue
        boxes = {name: box for name, box in suggestion["boxes"].items() if box is not None}
        candidate = propose_step(backend.session, backend.function_memory_library_root,
                                 {"execution_request_id": request_id, **boxes},
                                 expected_source_fingerprint=suggestion["source_fingerprint"])
        # The plan ledger pins raw JSON bytes. The authoring API pins canonical JSON.
        # Check both digests against the same read before accepting these control regions.
        original = candidate["source"]
        pinned = {item["path"]: item["sha256"] for item in row["evidence_refs"]}
        receipts = {f"responses/{request_id}.json": original["receipt_sha256"]}
        if original["terminal_receipt"] is not None:
            receipts[f"agent-commands/{request_id}.json"] = original["terminal_receipt"]["sha256"]
        for relative, canonical_hash in receipts.items():
            path = resolved_artifact_path(backend.session / relative)
            if not path.is_relative_to(backend.session):
                raise ValueError("automatic_learning_source_outside_session")
            raw = read_artifact_bytes(path)
            if sha256(raw).hexdigest() != pinned.get(relative) or _digest(json.loads(raw)) != canonical_hash:
                raise ValueError("automatic_learning_settled_receipt_changed")
        if candidate["application"]["executable_name"].casefold() != record["executable"]:
            raise ValueError("automatic_learning_application_changed")
        app = candidate["application"]
        if learned and app != application:
            raise ValueError("automatic_learning_application_changed")
        application = app
        action["target_memory"] = candidate["step"]["action"]["target_memory"]
        learned += 1
    if not learned:
        return {"status": "no_fixed_controls"}
    definition = {"schema_version": "function_memory.v2", "memory_id": record["memory_id"],
                  "title": plan["title"], "parameters": _parameters(plan), "application": application,
                  "plan": template, "function_contract": {"function_id": "runtime.learned_function",
                  "completion_scope": "fixed_ui_sequence", "preparation": {},
                  "agent_prepares": ["Prepare the current task data and select the application."],
                  "return_to_agent": {"verification_required": True, "checklist": [plan["goal"]]}}}
    entry = catalog.save(definition, automatic_review={"reviewer_kind": "runtime",
        "reviewer_id": "verified-plan-learning", "reason": "Bound to successful original plan receipts and control regions."})
    return {"status": "saved_for_trial", "revision_sha256": entry["revision_sha256"], "learned_clicks": learned}


def finish_plan(backend, snapshot):
    """Publish learning after settlement. Learning failures never repeat a finished input."""
    path = _journal(backend, snapshot["run_id"])
    record = _read(path)
    if record is None:
        return
    if "outcome" not in record and snapshot.get("status") == "completed":
        from .service import FunctionMemoryService
        try:
            root = backend.function_memory_library_root
            if not learning_enabled(root):
                outcome = {"status": "turned_off"}
            else:
                service = FunctionMemoryService(SimpleNamespace(session=backend.session, data_root=backend.session.parent),
                                                library_root=root)
                run_id = snapshot["run_id"]
                if record["mode"] == "learn":
                    plan = service._validated_run_plan(run_id)
                    if _digest(plan) != record["request_sha256"]:
                        raise ValueError("automatic_learning_original_plan_changed")
                    outcome = _save_verified(backend, record, plan, backend.status(run_id), service.catalog)
                elif record["mode"] == "trial":
                    service.catalog.enable(record["memory_id"], record["revision_sha256"],
                                           validation_run_id=run_id, validate_run=service._validated_run_plan,
                                           require_learning_enabled=True)
                    outcome = {"status": "trial_passed_enabled"}
                else:
                    outcome = {"status": "reused"}
        except (KeyError, OSError, ValueError, TypeError) as error:
            outcome = {"status": "learning_incomplete", "reason": str(error)[:240]}
        record["outcome"] = outcome
        _record(path, record)
    project_learning(backend, snapshot, record=record)


def project_learning(backend, snapshot, *, record=None):
    if record is None:
        record = _read(_journal(backend, snapshot["run_id"]))
    if record is not None:
        snapshot["automatic_learning"] = {key: record[key] for key in ("memory_id", "revision_sha256", "mode")}
        snapshot["automatic_learning"].update(record.get("outcome", {}))
