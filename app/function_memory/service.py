"""Session-bound function-memory management without desktop or input actions."""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import re

from app.core.artifact_paths import artifact_io_path, read_artifact_bytes, resolved_artifact_path
from app.execution.task_plan_backend import TaskPlanBackend, _digest, _read
from app.execution.task_plan_contract import goal_completion_proof
from app.learning_memory.receipt_adapter import resolve_execution_receipt
from app.learning_memory.workflow_trial import (
    _actual_action_executed, _execution_identity, _receipt_state, _verified_observation,
)
from .catalog import FunctionMemoryCatalog


_HASH = re.compile(r"[0-9a-f]{64}\Z")
_FIELDS = {
    "handoff_create": ({"action", "task_id", "source_run_id", "allowed_next"}, set()),
    "handoff_get": ({"action"}, {"handoff_id", "source_run_id"}),
    "handoff_decide": ({"action", "handoff_id", "decision_id", "basis_sha256", "decision", "reason"},
                       {"choice_id", "agent_values"}),
    "propose_demonstration_step": ({"action", "recording_id", "event_id", "goal", "target_bbox"}, {"anchor_bbox", "after_bbox"}),
    "propose_step": ({"action", "execution_request_id", "target_bbox"}, {"anchor_bbox", "after_bbox", "application"}),
    "propose_sequence": ({"action", "memory_id", "title", "goal", "function_contract", "steps"}, set()),
    "remember_sequence": ({"action", "memory_id", "title", "goal", "function_contract", "steps"}, {"parent_revision_sha256"}),
    "read_step_edit": ({"action", "memory_id", "revision_sha256", "step_id"}, set()),
    "propose_step_edit": ({"action", "memory_id", "revision_sha256", "step_id", "target_bbox", "anchor_bbox"}, {"after_bbox"}),
    "save": ({"action", "definition"}, {"parent_revision_sha256"}),
    "get": ({"action", "memory_id"}, {"revision_sha256"}),
    "list": ({"action"}, {"application"}),
    "review": ({"action", "memory_id", "revision_sha256", "reason"}, set()),
    "disable": ({"action", "memory_id", "revision_sha256"}, set()),
    "compile": ({"action", "memory_id", "revision_sha256", "inputs", "mode"}, {"prepared_context"}),
    "enable": ({"action", "memory_id", "revision_sha256", "validation_run_id"}, set()),
}


class FunctionMemoryService:
    def __init__(self, session, *, library_root=None):
        self.session = session
        self.data_root = resolved_artifact_path(session.data_root)
        self.library_root = resolved_artifact_path(library_root) if library_root is not None else self.data_root / "memory-library"
        self.catalog = FunctionMemoryCatalog(self.library_root / "function-memory")

    def handle(self, request):
        if type(request) is not dict or type(request.get("action")) is not str or request["action"] not in _FIELDS:
            raise ValueError("function_memory_action_invalid")
        action = request["action"]
        required, optional = _FIELDS[action]
        if not required <= set(request) or set(request) - required - optional:
            raise ValueError("function_memory_request_fields_invalid")
        if action.startswith("handoff_"):
            from .handoff import handle_handoff
            return handle_handoff(self, request)
        if action == "propose_demonstration_step":
            from .demonstration import propose_demonstration_step
            return propose_demonstration_step(self._session_directory(), self.library_root,
                {key: value for key, value in request.items() if key != "action"})
        if action == "propose_step":
            from .authoring import propose_step
            return propose_step(self._session_directory(), self.library_root,
                {key: value for key, value in request.items() if key != "action"})
        if action in {"propose_sequence", "remember_sequence"}:
            from .draft import propose_sequence
            candidate = propose_sequence(self._session_directory(), self.library_root,
                {key: value for key, value in request.items() if key not in {"action", "parent_revision_sha256"}})
            if action == "propose_sequence":
                return candidate
            entry = self.catalog.save(candidate["definition"],
                parent_revision_sha256=request.get("parent_revision_sha256"))
            return {**candidate, "status": "saved", "memory": entry,
                    "review_required": entry["review"] is None}
        if action in {"read_step_edit", "propose_step_edit"}:
            from .image_editor import read_step_edit_context, propose_step_edit
            if (type(request["revision_sha256"]) is not str or not _HASH.fullmatch(request["revision_sha256"])
                    or "after_bbox" in request and request["after_bbox"] is None):
                raise ValueError("function_memory_edit_binding_invalid")
            entry = self.catalog.get(request["memory_id"], request["revision_sha256"])
            if action == "read_step_edit":
                result = read_step_edit_context(self.library_root, entry["definition"], request["step_id"])
            else:
                result = propose_step_edit(self.library_root, entry["definition"], request["step_id"],
                    **{key: value for key, value in request.items() if key in {"target_bbox", "anchor_bbox", "after_bbox"}})
            return {**result, "base_memory": {"memory_id": entry["memory_id"],
                                             "revision_sha256": entry["revision_sha256"]}}
        if action == "save":
            entry = self.catalog.save(request["definition"],
                parent_revision_sha256=request.get("parent_revision_sha256"))
            return {"status": "saved", "memory": entry}
        if action == "get":
            return {"status": "ok", "memory": self.catalog.get(request["memory_id"], request.get("revision_sha256"))}
        if action == "list":
            return {"status": "ok", "memories": self.catalog.list(request.get("application"))}
        if action == "review":
            entry = self.catalog.review(request["memory_id"], request["revision_sha256"],
                reviewer_kind="agent", reviewer_id="runtime-client", reason=request["reason"])
            return {"status": "reviewed", "memory": entry}
        if action == "disable":
            return {"status": "disabled", "memory": self.catalog.disable(request["memory_id"], request["revision_sha256"])}
        if action == "compile":
            plan = self.catalog.compile(request["memory_id"], request["revision_sha256"], request["inputs"],
                mode=request["mode"], prepared_context=request.get("prepared_context"))
            result = {"status": "compiled", "plan": plan,
                "start_command": {"kind": "task_plan", "request": {"action": "start", "plan": deepcopy(plan)}}}
            from .capability import invocation_contract
            entry = self.catalog.get(request["memory_id"], request["revision_sha256"])
            contract = invocation_contract(entry["definition"],
                prepared_context=plan["function_memory"].get("prepared_context"))
            if contract is not None:
                result["invocation_contract"] = contract
            return result
        entry = self.catalog.enable(request["memory_id"], request["revision_sha256"],
            validation_run_id=request["validation_run_id"], validate_run=self._validated_run_plan)
        return {"status": "enabled", "memory": entry}

    def _session_directory(self):
        current = getattr(self.session, "session", None)
        if current is None:
            raise ValueError("function_memory_validation_session_required")
        try:
            path = resolved_artifact_path(current, strict=True)
        except (OSError, TypeError) as error:
            raise ValueError("function_memory_validation_session_unavailable") from error
        if path == self.data_root or not path.is_relative_to(self.data_root) or not artifact_io_path(path).is_dir():
            raise ValueError("function_memory_validation_session_outside_data_root")
        return path

    @staticmethod
    def _evidence(session, references):
        if not isinstance(references, list) or not references:
            raise ValueError("function_memory_validation_evidence_missing")
        seen = set()
        for reference in references:
            if (type(reference) is not dict or set(reference) != {"path", "sha256"}
                    or type(reference.get("path")) is not str or not reference["path"]
                    or type(reference.get("sha256")) is not str or _HASH.fullmatch(reference["sha256"]) is None):
                raise ValueError("function_memory_validation_evidence_invalid")
            relative = Path(reference["path"])
            path = resolved_artifact_path(session / relative)
            if relative.is_absolute() or relative.drive or path == session or not path.is_relative_to(session) or path in seen:
                raise ValueError("function_memory_validation_evidence_outside_session")
            try:
                digest = sha256(read_artifact_bytes(path)).hexdigest()
            except OSError as error:
                raise ValueError("function_memory_validation_evidence_unavailable") from error
            if digest != reference["sha256"]:
                raise ValueError("function_memory_validation_evidence_changed")
            seen.add(path)
        return seen

    def _validated_run_plan(self, run_id):
        """Catalog callback: read the current session only, without catalog locks.

        Catalog.enable owns its catalog lock. This callback must not reopen the
        catalog or acquire a backend mutation lock in the reverse lock order.
        """
        from app.core.input_sequence_partial import original_input_status
        session = self._session_directory()
        backend = TaskPlanBackend(session, function_memory_library_root=self.library_root)
        try:
            state = backend.status(run_id)
            source = backend._source(state)
        except OSError as error:
            raise ValueError("function_memory_validation_run_unavailable") from error
        plan = source["plan"]
        history = state["history"]
        if (state["status"] != "completed" or state.get("pending") is not None
                or plan.get("schema_version") != "task_plan.v3" or not history
                or len(history) != len(plan["steps"])):
            raise ValueError("function_memory_validation_run_not_completed")
        for step, row in zip(plan["steps"], history):
            if row.get("verdict") != "success" or row.get("original_input_status") != "completed":
                raise ValueError("function_memory_validation_step_not_successful")
            result = state["verification_results"][row["verification_request_id"]]
            seen = self._evidence(session, row.get("evidence_refs"))
            execution_id = row["execution_request_id"]
            command_path = session / "commands" / (execution_id + ".json")
            response_path = session / "responses" / (execution_id + ".json")
            if resolved_artifact_path(command_path) not in seen or resolved_artifact_path(response_path) not in seen:
                raise ValueError("function_memory_validation_original_evidence_missing")
            command, response = _read(command_path), _read(response_path)
            if _digest(command) != row["command_sha256"]:
                raise ValueError("function_memory_validation_command_changed")
            succeeded, terminal, _ = _receipt_state(response, response_path, execution_id, command)
            effective, resolved = resolve_execution_receipt(response, response_path, execution_id)
            if (not succeeded or terminal != resolved
                    or terminal is not None and resolved_artifact_path(terminal["path"]) not in seen):
                raise ValueError("function_memory_validation_original_receipt_unproven")
            actual = False if step["action"]["kind"] == "read_text" else _actual_action_executed(effective.get("result"), terminal)
            status = original_input_status(effective, command, succeeded=succeeded,
                action_executed=actual, target_identity=state["target_identity"])
            if (status != "completed" or result.get("action_executed") is not actual
                    or _execution_identity(effective) != state["target_identity"]):
                raise ValueError("function_memory_validation_original_input_unproven")
            after = _verified_observation(effective, session)
            if resolved_artifact_path(after["image_path"]) not in seen:
                raise ValueError("function_memory_validation_original_frame_missing")
            if "function_memory_proof" in result or result["judged_by"] == "function_memory":
                from app.execution.decision_check import decision_frame
                from .verification import validate_local_image_proof
                capture = effective.get("observation") or (effective.get("result") or {}).get("capture")
                frame = decision_frame({**capture, **after}, state["target_identity"], role="after")
                validate_local_image_proof(plan, step, {**capture, **after, **frame}, result,
                    library_root=self.library_root)
        final_result = state["verification_results"][history[-1]["verification_request_id"]]
        goal = goal_completion_proof(plan, final_result)
        if (goal is None or goal.get("proof") not in {"final_step", "main_review", "function_memory_image"}
                or final_result.get("goal_completion") != goal or history[-1].get("goal_completion") != goal):
            raise ValueError("function_memory_validation_goal_not_proven")
        if backend.status(run_id) != state or self._session_directory() != session:
            raise ValueError("function_memory_validation_run_changed")
        return deepcopy(plan)


__all__ = ["FunctionMemoryService"]
