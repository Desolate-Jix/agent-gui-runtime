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
    if plan["schema_version"] == "task_plan.v2":
        # This is a new function template, never a rewrite of the original v2
        # execution. Keep its original result checks and derive only the fixed
        # sequence boundary which v2 itself does not declare.
        steps = deepcopy(plan["steps"])
        title = " → ".join(step["action"]["goal"] for step in steps if step["action"]["kind"] == "click")[:200]
        return {"schema_version": "task_plan.v3", "title": title or "Reviewed fixed UI sequence",
            "goal": "Complete the reviewed fixed UI sequence.", "steps": steps,
            "completion": {"step_id": steps[-1]["step_id"], "verification": deepcopy(steps[-1]["verification"])}}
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
    if (plan["schema_version"] not in {"task_plan.v2", "task_plan.v3"} or "function_memory" in plan
            or any(type(value) not in (bool, str, int) for value in plan["inputs"].values())):
        return False
    actions = [step["action"] for step in plan["steps"]]
    return (any(a["kind"] == "click" and "target" not in a for a in actions)
            and len(_parameterize(plan)["inputs"]) <= 128)


def _fixed_inputs(plan):
    """Project only referenced parameters. Keep the original request and evidence intact."""
    from .cards import _references
    names = set(_references(plan["steps"])) | set(_references(plan.get("completion")))
    return {**plan, "inputs": {k: v for k, v in plan["inputs"].items() if k in names}}


def pinned_invocation(plan, record):
    """Previously pinned runs can still require the complete original input set."""
    original = _parameterize(plan)
    fixed = _fixed_inputs(original)
    if fixed["inputs"].keys() == original["inputs"].keys():
        return original
    if record["memory_id"] in plan_memory_ids(record["executable"], original, record.get("application")):
        return original
    return fixed


def _contract(plan):
    template = _template(plan)
    for step in template["steps"]:
        action = step["action"]
        action.pop("target_memory", None)
        if action["kind"] == "click":
            action.setdefault("click_kind", "single")
    return template


def _id(executable, plan, *, application=None):
    from app.agent.packaged_application_identity import package_scope, shared_application_host
    identity = [executable, _contract(plan), _parameters(plan)]
    package = package_scope(application or {}) if shared_application_host(executable) else None
    if package is not None:
        identity.append(package)
    return "auto-plan-" + _digest(identity)


def plan_memory_ids(executable, plan, application=None):
    """Recognize a pinned old revision without treating its name as authority."""
    ids = {_id(executable, plan)}
    if application:
        ids.add(_id(executable, plan, application=application))
    return ids


def _shared_application(target, executable):
    from app.agent.packaged_application_identity import package_scope
    from .invocation_admission import _actual_application
    actual = _actual_application(target)
    package = package_scope(actual)
    if actual["executable_name"].casefold() != executable or package is None:
        raise ValueError("automatic_learning_package_unavailable")
    application = {"executable_name": executable, **package}
    if type(actual.get("window_class")) is str and actual["window_class"].strip():
        application["window_class"] = actual["window_class"]
    return application


def _shared_entry_matches(entry, application):
    from app.agent.packaged_application_identity import package_scope
    from .cards import application_matches
    review = entry.get("review") or {}
    return (package_scope(entry["definition"]["application"]) is not None
        and application_matches(entry["definition"]["application"], application)
        and review.get("reviewer_kind") == "runtime" and review.get("reviewer_id") == "verified-plan-learning")


def validate_automatic_plan_application(backend, run_id, plan, target):
    """Recheck shared-host scope for every queued action and original input claim."""
    from app.agent.packaged_application_identity import shared_application_host
    from .cards import application_filter, application_matches
    record = _read(_journal(backend, run_id))
    if record is None:
        return
    if (type(record) is not dict or not {"executable", "memory_id", "revision_sha256", "mode"} <= set(record)
            or type(record["executable"]) is not str or record["mode"] not in {"learn", "trial", "reuse"}):
        raise ValueError("automatic_learning_dispatch_journal_changed")
    shared = shared_application_host(record["executable"])
    if "application" in record and (not shared or type(record["application"]) is not dict
            or application_filter(record["application"]) != record["application"]
            or record["application"].get("executable_name") != record["executable"]):
        raise ValueError("automatic_learning_dispatch_journal_changed")
    if (_application(target) != record["executable"]
            or record["memory_id"] not in plan_memory_ids(record["executable"], pinned_invocation(plan, record), record.get("application"))):
        raise ValueError("automatic_learning_application_changed")
    memory = plan.get("function_memory") or {}
    if record["mode"] != "learn" and any(memory.get(key) != record[key] for key in ("memory_id", "revision_sha256", "mode")):
        raise ValueError("automatic_learning_dispatch_plan_changed")
    if not shared:
        return
    actual = _shared_application(target, record["executable"])
    if record.get("application") is not None and not application_matches(record["application"], actual):
        raise ValueError("automatic_learning_application_changed")
    if record["mode"] == "learn":
        if record.get("application") is None:
            raise ValueError("automatic_learning_package_unavailable")
        return
    entry = FunctionMemoryCatalog(backend.function_memory_library_root / "function-memory").get(
        record["memory_id"], record["revision_sha256"])
    if not _shared_entry_matches(entry, actual):
        raise ValueError("automatic_learning_application_changed")


def preserves_requested_verification(backend, plan):
    """Only Runtime-authored plans retain the live caller's original result checks."""
    binding = plan.get("function_memory") or {}
    if not binding.get("memory_id", "").startswith("auto-plan-"):
        return False
    catalog = FunctionMemoryCatalog(backend.function_memory_library_root / "function-memory")
    entry = catalog.get(binding["memory_id"], binding["revision_sha256"])
    review = entry.get("review") or {}
    return (review.get("reviewer_kind") == "runtime" and review.get("reviewer_id") == "verified-plan-learning"
            and binding["memory_id"] in plan_memory_ids(
                entry["definition"]["application"]["executable_name"].casefold(), plan,
                entry["definition"]["application"]))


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


def select_plan(backend, run_id, plan, read_target, *, pending_journal=None):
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
    if prior is None:
        parameterized = _parameterize(plan)
        invocation = _fixed_inputs(parameterized)
    else:
        invocation = pinned_invocation(plan, prior)
    catalog = FunctionMemoryCatalog(root / "function-memory")
    if prior is None:
        try:
            executable = _application(target)
            from app.agent.packaged_application_identity import shared_application_host
            application = _shared_application(target, executable) if shared_application_host(executable) else None
        except (OSError, psutil.Error, ValueError):
            return plan
        key = _id(executable, invocation, application=application)
        try:
            entry = catalog.get(key)
        except ValueError as error:
            if str(error) != "function_memory_not_found":
                raise
            entry = None
        if entry is None and application is not None:
            # Older automatic revisions may already carry real original package
            # proof under the former executable-only hash. Preserve only those.
            try:
                legacy = catalog.get(_id(executable, invocation))
            except ValueError as error:
                if str(error) != "function_memory_not_found":
                    raise
            else:
                if _shared_entry_matches(legacy, application):
                    entry, key = legacy, legacy["memory_id"]
        mode = "learn"
        if entry is not None:
            from .cards import _has_literal_binding, has_known_values_in_semantics
            if (_has_literal_binding(entry["definition"]["plan"])
                    or has_known_values_in_semantics(entry["definition"], parameterized["inputs"])):
                return plan
            if (entry["status"] not in {"reviewed", "enabled"}
                    or application is not None and not _shared_entry_matches(entry, application)):
                return plan
            mode = "reuse" if entry["status"] == "enabled" else "trial"
        prior = {"request_sha256": original, "target": target, "executable": executable,
                 "memory_id": key, "mode": mode, "revision_sha256": entry["revision_sha256"] if entry else None}
        if plan["schema_version"] == "task_plan.v2":
            prior["source_plan_schema_version"] = "task_plan.v2"
        if application is not None:
            prior["application"] = application
        if pending_journal is None:
            _record(path, prior)
        else:
            # Admission commits this only after rejecting invalid requests.
            pending_journal.update(prior)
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
        from .invocation_admission import bind_prepared_memory_admission
        bind_prepared_memory_admission(target, bindings, window_identity=window_identity, backend=backend)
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
        validate_automatic_plan_application(backend, run_id, plan, identity)
        memory = plan.get("function_memory") or {}
        steps = [step for step in plan["steps"] if step["step_id"] == pending["step_id"]]
        if (len(steps) != 1 or steps[0]["action"] != bound.get("action")
                or steps[0]["action"].get("target_memory") != reference
                or plan["inputs"] != bound.get("inputs") or bound.get("outputs") != {}
                or any(memory.get(key) != pinned.get(key)
                       for key in ("memory_id", "revision_sha256", "mode"))
                or memory.get("memory_id") not in plan_memory_ids(pinned["executable"], plan, pinned.get("application"))):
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
    from .cards import _has_literal_binding, has_known_values_in_semantics
    from app.execution.task_plan_contract import observable_completion

    plan = _parameterize(plan)
    template = _template(plan)
    source_version = plan["schema_version"]
    if source_version != "task_plan.v2" and (_has_literal_binding(template) or has_known_values_in_semantics(
            {"title": template["title"], "plan": template}, plan["inputs"])):
        raise ValueError("automatic_learning_task_values_in_fixed_semantics")
    learned = 0
    learned_ids, omitted = [], []
    application = None
    for step, row in zip(template["steps"], state["history"], strict=True):
        action = step["action"]
        if action["kind"] != "click" or "target" in action:
            omitted.append({"step_id": step["step_id"], "reason": "not_a_learned_fixed_click"})
            continue
        if source_version == "task_plan.v2":
            single = {**template, "title": action["goal"], "steps": [step],
                "completion": {"step_id": step["step_id"], "verification": step["verification"]}}
            if _has_literal_binding(single) or has_known_values_in_semantics(
                    {"title": single["title"], "plan": single}, plan["inputs"]):
                omitted.append({"step_id": step["step_id"], "reason": "current_task_values_in_fixed_semantics"})
                continue
        request_id = row["execution_request_id"]
        suggestion = suggest_runtime_click(backend.session, request_id, verified_plan_effect=True)
        if suggestion["status"] != "suggested":
            # A data-dependent selection stays on the original recognition path.
            omitted.append({"step_id": step["step_id"], "reason": suggestion.get("reason", "fixed_control_unproven")})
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
        from app.agent.packaged_application_identity import package_scope, shared_application_host
        if shared_application_host(record["executable"]):
            package = package_scope(app)
            if package is None or record.get("application") is not None and package != package_scope(record["application"]):
                raise ValueError("automatic_learning_application_changed")
        if learned and app != application:
            raise ValueError("automatic_learning_application_changed")
        application = app
        action["target_memory"] = candidate["step"]["action"]["target_memory"]
        learned_ids.append(step["step_id"])
        learned += 1
    if source_version == "task_plan.v2":
        # The final step of a reusable v3 sequence must have an observable
        # effect. Main-only checks remain valid inside a contiguous sequence.
        learned_set = set(learned_ids)
        begin = best_begin = best_end = 0
        for end, step in enumerate(template["steps"], 1):
            if step["step_id"] not in learned_set:
                begin = end
                continue
            if end - begin > best_end - best_begin and observable_completion(step["verification"]):
                best_begin, best_end = begin, end
        selected = template["steps"][best_begin:best_end]
        if not selected:
            omitted.extend({"step_id": key, "reason": "no_observable_completion"} for key in learned_ids)
            learned = 0
    if not learned:
        return {"status": "no_fixed_controls", **({"coverage": {
            "source_plan_schema_version": source_version,
            "source_step_ids": [step["step_id"] for step in template["steps"]],
            "learned_step_ids": [], "full_source_plan": False, "omitted_steps": omitted}}
            if source_version == "task_plan.v2" else {})}
    memory_id, coverage = record["memory_id"], None
    plan = pinned_invocation(plan, record)
    agent_prepares = ["Prepare the current task data and select the application."]
    if source_version == "task_plan.v2":
        agent_prepares.append("Prepare the application state before the first displayed fixed step. "
            "This function covers only its displayed steps; other task steps must be handled separately.")
        source_ids = [step["step_id"] for step in template["steps"]]
        # Removing a gap must never join actions whose intervening application
        # state is unknown. Save one contiguous fixed function and expose the
        # omitted source steps instead of upgrading a mixed plan silently.
        selected_ids = [step["step_id"] for step in selected]
        selected_set = set(selected_ids)
        full = selected_ids == source_ids
        omitted.extend({"step_id": step_id, "reason": "outside_selected_contiguous_function"}
            for step_id in learned_ids if step_id not in selected_set)
        coverage = {"source_plan_schema_version": source_version, "source_step_ids": source_ids,
            "learned_step_ids": selected_ids, "full_source_plan": full, "omitted_steps": omitted}
        if not full:
            template["steps"] = selected
            template["title"] = " → ".join(step["action"]["goal"] for step in selected)[:200]
            template["completion"] = {"step_id": selected[-1]["step_id"],
                "verification": deepcopy(selected[-1]["verification"])}
            plan = _fixed_inputs({**template, "inputs": plan["inputs"]})
            memory_id = _id(record["executable"], plan, application=application)
    definition = {"schema_version": "function_memory.v2", "memory_id": memory_id,
                  "title": template["title"], "parameters": _parameters(plan), "application": application,
                  "plan": template, "function_contract": {"function_id": "runtime.learned_function",
                  "completion_scope": "fixed_ui_sequence", "preparation": {},
                  "agent_prepares": agent_prepares,
                  "return_to_agent": {"verification_required": True, "checklist":
                      ["Check the current task's data and business result against this invocation's request."]
                      if source_version == "task_plan.v2" else [plan["goal"]]}}}
    review = {"reviewer_kind": "runtime", "reviewer_id": "verified-plan-learning",
        "reason": "Bound to successful original plan receipts and control regions."}
    entry = None
    if coverage is not None and not coverage["full_source_plan"]:
        try:
            previous = catalog.get(memory_id)
        except ValueError as error:
            if str(error) != "function_memory_not_found":
                raise
        else:
            # A shorter fixed function may already have its own original
            # reviewed assets. Keep that immutable revision; new receipt IDs
            # are not grounds to replace its templates or reset activation.
            old = previous["definition"]
            if (previous["status"] not in {"reviewed", "enabled"} or previous["review"] != review
                    or old["application"] != definition["application"]
                    or old["parameters"] != definition["parameters"]
                    or old.get("function_contract") != definition["function_contract"]
                    or _contract(old["plan"]) != _contract(template)):
                raise ValueError("automatic_learning_existing_fixed_function_changed")
            entry = previous
    if entry is None:
        from .service import FunctionMemoryService
        # Include all Main reviews, captures and terminal receipts in the
        # final source check for both plan versions.
        for row in state["history"]:
            FunctionMemoryService._evidence(backend.session, row["evidence_refs"])
        entry = catalog.save(definition, automatic_review=review)
    return {"status": "saved_for_trial", "revision_sha256": entry["revision_sha256"],
        "learned_clicks": len(coverage["learned_step_ids"]) if coverage else learned,
        **({"memory_id": entry["memory_id"], "coverage": coverage} if coverage else {})}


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
                    plan = (service._validated_run_plan(run_id, allow_reviewed_v2=True)
                        if record.get("source_plan_schema_version") == "task_plan.v2" else service._validated_run_plan(run_id))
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
        if "source_plan_schema_version" in record:
            snapshot["automatic_learning"]["source_plan_schema_version"] = record["source_plan_schema_version"]
        snapshot["automatic_learning"].update(record.get("outcome", {}))
