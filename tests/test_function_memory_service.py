"""Management stays offline; activation consumes authenticated session runs."""
import asyncio
from copy import deepcopy
from hashlib import sha256
import json
from types import SimpleNamespace

import pytest

from app.core.json_snapshot import read_json_snapshot, write_json_snapshot
from app.core.artifact_paths import artifact_io_path
from app.execution.task_plan_admission import TaskPlanRuntime
from app.execution.task_plan_backend import _digest
from app.function_memory.service import FunctionMemoryService
from app.learning_memory.workflow_runtime import WorkflowRuntime
from tests.test_function_memory_verification import complete_memory_original, memory_plan
from tests.test_image_verification import sample
from tests.test_task_plan_runner import TARGET
from tests.test_function_memory_authoring import original as authoring_original


def test_deep_trial_references_bind_original_data_and_session(tmp_path):
    session = tmp_path / "run"
    while len(str(session)) < 280:
        session /= "long-training-session"
    artifact_io_path(session).mkdir(parents=True)
    original = session / "original.png"
    raw = b"recorded evidence"
    artifact_io_path(original).write_bytes(raw)
    host = SimpleNamespace(data_root=tmp_path, session=artifact_io_path(session))
    manager = FunctionMemoryService(host)
    assert manager._session_directory() == session
    reference = {"path": original.name, "sha256": sha256(raw).hexdigest()}
    assert manager._evidence(session, [reference]) == {original}
    with pytest.raises(ValueError, match="outside_session"):
        manager._evidence(session, [{**reference, "path": "../original.png"}])
    with pytest.raises(ValueError, match="evidence_changed"):
        manager._evidence(session, [{**reference, "sha256": "0" * 64}])


def definition(check, *, count=1, independent_completion=False):
    template = memory_plan(check, count=count)
    template.pop("inputs")
    template.pop("function_memory")
    if independent_completion:
        goal_check = deepcopy(check)
        goal_check.update(template_bbox=[45, 35, 20, 15], search_roi=[45, 35, 20, 15])
        template["completion"]["verification"] = {"kind": "agent_judgment", "image_check": goal_check}
    return {"schema_version": "function_memory.v1", "memory_id": "open-details",
        "title": "Open remembered details", "application": {"executable_name": "synthetic.exe"},
        "parameters": {}, "plan": template}


def management(tmp_path, *, count=1, independent_completion=False):
    host = SimpleNamespace(data_root=tmp_path, session=None)
    service = FunctionMemoryService(host)
    check, raw, _, _ = sample(tmp_path / "memory-library")
    saved = service.handle({"action": "save", "definition": definition(check, count=count,
        independent_completion=independent_completion)})["memory"]
    binding = {"memory_id": saved["memory_id"], "revision_sha256": saved["revision_sha256"]}
    reviewed = service.handle({"action": "review", **binding, "reason": "Reviewed synthetic action and original-image rule"})
    assert reviewed["memory"]["review"]["reviewer_kind"] == "agent"
    assert reviewed["memory"]["review"]["reviewer_id"] == "runtime-client"
    compiled = service.handle({"action": "compile", **binding, "inputs": {}, "mode": "trial"})
    return SimpleNamespace(host=host, service=service, binding=binding, raw=raw, compiled=compiled)


def running(tmp_path, *, count=1, independent_completion=False):
    managed = management(tmp_path, count=count, independent_completion=independent_completion)
    session = tmp_path / ("session-" + "b" * 32)
    session.mkdir()
    for directory in ("commands", "responses", "captures", "agent-commands"):
        (session / directory).mkdir()
    managed.host.session = session
    co = SimpleNamespace(_memory_library_root=tmp_path / "memory-library", _decision_service=None)
    reviewed = WorkflowRuntime(session, co)
    runtime = TaskPlanRuntime(session, co, owner_id="service-test-owner", target_identity=lambda: deepcopy(TARGET),
        reviewed_runtime=reviewed)
    first = runtime.control(managed.compiled["start_command"]["request"], "service-trial-start")
    managed.s = SimpleNamespace(runtime=runtime, co=co, reviewed=reviewed, session=session,
        first=first, run_id=first["run_id"], memory_raw=managed.raw)
    return managed


def enable(managed, **extra):
    return managed.service.handle({"action": "enable", **managed.binding,
        "validation_run_id": managed.s.run_id, **extra})


def complete(managed, *, status="success", async_receipt=False):
    if async_receipt:
        # Exercise the original async terminal contract used by the real runner.
        from tests.test_task_plan_runner import complete_original
        s = managed.s
        original = complete_original(s, native=False, async_receipt=True)
        original.after.write_bytes(managed.raw)
        capture = {**original.capture, "sha256": sha256(managed.raw).hexdigest(),
            "image_size": {"width": 80, "height": 60}, "window_rect": [0, 0, 80, 60]}
        terminal_path = s.session / "agent-commands" / (original.command_id + ".json")
        terminal = read_json_snapshot(terminal_path)
        terminal["observation"]["capture"] = deepcopy(capture)
        terminal["result"]["observation"]["capture"] = deepcopy(capture)
        write_json_snapshot(terminal_path, terminal)
    else:
        original = complete_memory_original(managed.s, status=status)
    managed.s.runtime.tick(force=True)
    return original


def test_management_has_fixed_library_and_only_returns_a_start_command(tmp_path):
    managed = management(tmp_path)
    service = managed.service
    assert service.catalog.root == tmp_path / "memory-library" / "function-memory"
    assert service.handle({"action": "get", "memory_id": "open-details"})["memory"]["revision_sha256"] == managed.binding["revision_sha256"]
    assert len(service.handle({"action": "list", "application": "SYNTHETIC.EXE"})["memories"]) == 1
    assert service.handle({"action": "list", "application": "other.exe"})["memories"] == []
    assert managed.compiled["start_command"] == {"kind": "task_plan", "request": {
        "action": "start", "plan": managed.compiled["plan"]}}
    assert managed.compiled["plan"]["function_memory"]["mode"] == "trial"
    assert managed.host.session is None and not list(tmp_path.glob("**/commands/*.json"))
    with pytest.raises(ValueError, match="activation_required"):
        service.handle({"action": "compile", **managed.binding, "inputs": {}, "mode": "reuse"})
    disabled = service.handle({"action": "disable", **managed.binding})
    assert disabled["status"] == disabled["memory"]["status"] == "disabled"
    assert service.handle({"action": "get", **managed.binding})["memory"]["status"] == "disabled"


@pytest.mark.parametrize("extra", [{"root": "C:/other"}, {"reviewer_kind": "user"}, {"reviewer_id": "owner"},
    {"success": True}, {"evidence_refs": []}, {"session_directory": "C:/other"}])
def test_review_rejects_caller_identity_authority_and_arbitrary_paths(tmp_path, extra):
    managed = management(tmp_path)
    with pytest.raises(ValueError, match="request_fields_invalid"):
        managed.service.handle({"action": "review", **managed.binding, "reason": "checked", **extra})


@pytest.mark.parametrize("payload", [None, False, {}, {"action": True}, {"action": []},
    {"action": "unknown"}, {"action": "compile", "memory_id": "open-details"},
    {"action": "list", "path": "C:/other"}])
def test_management_request_shape_is_strict(tmp_path, payload):
    service = FunctionMemoryService(SimpleNamespace(data_root=tmp_path, session=None))
    with pytest.raises(ValueError):
        service.handle(payload)


def test_revision_update_requires_parent_and_returns_a_new_draft(tmp_path):
    managed = management(tmp_path)
    value = managed.service.handle({"action": "get", **managed.binding})["memory"]["definition"]
    value["title"] += " revised"
    with pytest.raises(ValueError, match="parent_revision_conflict"):
        managed.service.handle({"action": "save", "definition": value})
    revised = managed.service.handle({"action": "save", "definition": value,
        "parent_revision_sha256": managed.binding["revision_sha256"]})
    assert revised["memory"]["status"] == "draft"
    assert revised["memory"]["parent_revision_sha256"] == managed.binding["revision_sha256"]


@pytest.mark.parametrize("async_receipt", [False, True])
def test_real_completed_trial_and_original_evidence_can_enable_reuse(tmp_path, async_receipt):
    managed = running(tmp_path)
    complete(managed, async_receipt=async_receipt)
    assert managed.s.runtime.backend.status(managed.s.run_id)["status"] == "completed"
    result = enable(managed)
    assert result["status"] == result["memory"]["status"] == "enabled"
    assert result["memory"]["validation_run_id"] == managed.s.run_id
    reused = managed.service.handle({"action": "compile", **managed.binding, "inputs": {}, "mode": "reuse"})
    assert reused["plan"]["function_memory"]["mode"] == "reuse"
    assert len(list(managed.s.session.glob("commands/*.json"))) == 1


def test_independent_local_goal_proof_can_enable_only_its_authenticated_trial(tmp_path):
    managed = running(tmp_path, independent_completion=True)
    complete(managed)
    final = managed.s.runtime.backend.status(managed.s.run_id)
    assert final["status"] == "completed"
    assert final["history"][-1]["goal_completion"]["proof"] == "function_memory_image"
    assert enable(managed)["memory"]["status"] == "enabled"


@pytest.mark.parametrize("status", ["pending", "failure", "unknown", "partial"])
def test_incomplete_or_failed_original_execution_cannot_enable(tmp_path, status):
    managed = running(tmp_path)
    if status != "pending":
        complete(managed, status=status)
    with pytest.raises(ValueError, match="validation_run_not_completed"):
        enable(managed)
    assert managed.service.handle({"action": "get", **managed.binding})["memory"]["status"] == "reviewed"


@pytest.mark.parametrize("artifact", ["image", "response", "command", "verification", "source", "goal"])
def test_activation_reauthenticates_completed_history_and_every_original_file(tmp_path, artifact):
    managed = running(tmp_path)
    original = complete(managed)
    s = managed.s
    if artifact == "image":
        original.after.write_bytes(original.after.read_bytes() + b"changed")
    elif artifact in {"response", "command"}:
        directory = "responses" if artifact == "response" else "commands"
        path = s.session / directory / (original.command_id + ".json")
        path.write_bytes(path.read_bytes() + b"changed")
    elif artifact == "verification":
        path = next((s.session / "task-plan-verifications").glob("*.json"))
        path.write_bytes(path.read_bytes() + b"changed")
    elif artifact == "source":
        state = s.runtime.backend.status(s.run_id)
        path = s.runtime.backend._source_path(state["plan_id"])
        source = read_json_snapshot(path)
        source["plan"]["goal"] = "Substituted goal"
        write_json_snapshot(path, source)
    else:
        path = s.runtime.backend._path(s.run_id)
        state = read_json_snapshot(path)
        state["history"][-1].pop("goal_completion")
        write_json_snapshot(path, state)
    with pytest.raises(ValueError):
        enable(managed)


def test_even_consistently_rehashed_history_cannot_reference_outside_session(tmp_path):
    managed = running(tmp_path)
    complete(managed)
    s = managed.s
    outside = tmp_path / "outside-proof.png"
    outside.write_bytes(managed.raw)
    state = s.runtime.backend.status(s.run_id)
    row = state["history"][-1]
    request_id = row["verification_request_id"]
    result = state["verification_results"][request_id]
    result["evidence_refs"].append({"path": str(outside), "sha256": sha256(managed.raw).hexdigest()})
    row["evidence_refs"] = deepcopy(result["evidence_refs"])
    digest = _digest(result)
    row["verification_result_sha256"] = state["verification_requests"][request_id] = digest
    write_json_snapshot(s.runtime.backend._path(s.run_id), state)
    assert s.runtime.backend.status(s.run_id)["status"] == "completed"
    with pytest.raises(ValueError, match="evidence_outside_session"):
        enable(managed)


@pytest.mark.parametrize("extra", [{"success": True}, {"run_completed": True}, {"goal_completed": True},
    {"validate_run": True}, {"session": "other-session"}])
def test_enable_never_accepts_boolean_or_caller_supplied_proof(tmp_path, extra):
    managed = running(tmp_path)
    complete(managed)
    with pytest.raises(ValueError, match="request_fields_invalid"):
        enable(managed, **extra)


def test_enable_requires_the_current_host_session_and_matching_memory_revision(tmp_path):
    managed = running(tmp_path)
    complete(managed)
    managed.host.session = None
    with pytest.raises(ValueError, match="validation_session_required"):
        enable(managed)
    managed.host.session = tmp_path / ("session-" + "c" * 32)
    managed.host.session.mkdir()
    with pytest.raises(ValueError, match="validation_run_unavailable"):
        enable(managed)
    managed.host.session = managed.s.session
    entry = managed.service.handle({"action": "get", **managed.binding})["memory"]
    changed = deepcopy(entry["definition"])
    changed["plan"]["goal"] = "A different requested final goal"
    saved = managed.service.handle({"action": "save", "definition": changed,
        "parent_revision_sha256": managed.binding["revision_sha256"]})["memory"]
    other = {"memory_id": saved["memory_id"], "revision_sha256": saved["revision_sha256"]}
    managed.service.handle({"action": "review", **other, "reason": "Reviewed revised goal"})
    with pytest.raises(ValueError, match="validation_plan_mismatch"):
        managed.service.handle({"action": "enable", **other, "validation_run_id": managed.s.run_id})


def test_mcp_proposal_and_compiled_plan_share_the_current_sessions_fixed_library(authoring_original):
    from mcp.server.mcpserver.exceptions import UnexpectedToolError
    from app.execution.task_plan_backend import TaskPlanBackend
    from app.instant_mcp import build_server
    session, unused_root, receipt, _, _, proposal = authoring_original
    data_root = session.parent
    expected_library = data_root / "memory-library"
    host = SimpleNamespace(data_root=data_root, session=session)
    server = build_server(host)
    original_receipt = receipt.read_bytes()

    async def call(request):
        result = await server.call_tool("instant_memory", {"request": request})
        assert not result.is_error, result.content
        return json.loads(result.content[0].text)

    async def propose_and_compile():
        candidate = await call({"action": "propose_step", **proposal})
        definition = {"schema_version": "function_memory.v1", "memory_id": "mcp-import-fixed-root",
            "title": "Open a record from original session evidence", "application": candidate["application"],
            "parameters": candidate["parameters"], "plan": {"schema_version": "task_plan.v3",
                "title": "Open record", "goal": "The original requested record is visible.",
                "steps": [candidate["step"]], "completion": {"step_id": candidate["step"]["step_id"],
                    "verification": deepcopy(candidate["step"]["verification"])}}}
        saved = (await call({"action": "save", "definition": definition}))["memory"]
        binding = {"memory_id": saved["memory_id"], "revision_sha256": saved["revision_sha256"]}
        await call({"action": "review", **binding, "reason": "Reviewed receipt-bound target, anchor, and final image."})
        compiled = await call({"action": "compile", **binding, "inputs": {}, "mode": "trial"})
        return candidate, compiled

    candidate, compiled = asyncio.run(propose_and_compile())
    target = candidate["step"]["action"]["target_memory"]
    recipe_file = expected_library / "desktop-review" / "target-recipes" / (target["recipe_id"] + ".json")
    assert recipe_file.is_file()
    backend = TaskPlanBackend(session, function_memory_library_root=expected_library)
    backend.validate_function_memory_plan(compiled["plan"])
    assert compiled["start_command"]["request"]["plan"] == compiled["plan"]
    assert candidate["status"] == "draft" and candidate["input_executed"] is False
    assert receipt.read_bytes() == original_receipt
    assert not (data_root / "desktop-review").exists()
    assert not unused_root.exists()
    assert not list(session.glob("commands/*.json"))
    assert not list(session.glob("task-plans/trial-*.json"))

    with pytest.raises(UnexpectedToolError) as caught:
        asyncio.run(server.call_tool("instant_memory", {"request": {
            "action": "propose_step", **proposal, "library_root": str(data_root / "other-library")}}))
    assert isinstance(caught.value.__cause__, ValueError)
    assert str(caught.value.__cause__) == "function_memory_request_fields_invalid"
    assert not (data_root / "other-library").exists()
