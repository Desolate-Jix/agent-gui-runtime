"""Synthetic session and receipt evidence for maintained, offline run tests."""
from copy import deepcopy
import os
from pathlib import Path
from types import SimpleNamespace

import psutil

from app.core.json_snapshot import write_json_snapshot
from app.execution.task_plan_admission import TaskPlanRuntime
from app.instant_mcp import InstantSession
from app.learning_memory.workflow_runtime import WorkflowRuntime


def live_session(tmp_path):
    session = tmp_path / ("session-" + "a" * 32)
    for directory in ("commands", "responses"):
        (session / directory).mkdir(parents=True)
    library = tmp_path / "memory-library"
    library.mkdir()
    identity = {"pid": os.getpid(), "created": psutil.Process().create_time()}
    pointer = {"name": session.name, "host_identity": identity,
               "recognition_source": "agent_current", "delegate_profile": None, "api_profile": None}
    report = {"runner_pid": identity["pid"], "phase": "ready", "started_at": "synthetic-fixture"}
    write_json_snapshot(tmp_path / "latest-session.json", pointer)
    write_json_snapshot(session / "report.json", report)
    return session, library, pointer, report


def attachment(root, session, pointer):
    instant = InstantSession(Path(__file__).resolve().parents[2], root, recognition_source="agent_current")
    instant.session = session
    instant.host_identity = deepcopy(pointer["host_identity"])
    return instant


def snapshots(session, folders=("commands", "responses", "agent-commands", "workflow-runners")):
    return {str(path.relative_to(session)): path.read_bytes()
            for folder in folders for path in (session / folder).glob("*.json")}


def query_plan(*, read_only=False):
    action = ({"kind": "read_text", "goal": "Read current result"} if read_only else
              {"kind": "input_sequence", "field_goal": "Current query", "text": {"source": "input", "name": "query"},
               "clear_existing": True, "submit_search": True})
    return {"schema_version": "task_plan.v1", "title": "Original prepared task", "inputs": {"query": "original query"},
            "steps": [{"step_id": "search", "action": action, "verification": {"kind": "agent_judgment"}}]}


def task_runtime(session, *, owner="run-evidence-owner"):
    for directory in ("commands", "responses", "captures", "agent-commands"):
        (session / directory).mkdir(exist_ok=True)
    coordinator = SimpleNamespace(_memory_library_root=session.parent / "memory-library", _decision_service=None)
    reviewed = WorkflowRuntime(session, coordinator)
    identity = {"handle": 11, "process_id": 22, "process_create_time": 33.0}
    return TaskPlanRuntime(session, coordinator, owner_id=owner,
        target_identity=lambda: deepcopy(identity), reviewed_runtime=reviewed)


def recovery_scene(runtime_scene, monkeypatch):
    """Use the original runner/trial ledger; simulate only departed process IDs."""
    from app.learning_memory.workflow_terminal_recovery import WorkflowTerminalRecovery
    runtime, trials, run, session, _ = runtime_scene
    runtime.control({"action": "run", "run_id": run["run_id"], "mode": "until_wait"}, "run-start")
    ticket = trials.status(run["run_id"])["pending"]
    host = {"pid": 123456789, "created": 1.0}
    runner_pid = 123456790
    actual_process = psutil.Process

    def process(pid):
        if pid in (host["pid"], runner_pid):
            raise psutil.NoSuchProcess(pid)
        return actual_process(pid)

    monkeypatch.setattr("app.learning_memory.workflow_terminal_recovery.psutil.Process", process)
    write_json_snapshot(session.parent / "latest-session.json", {"name": session.name, "host_identity": host})
    write_json_snapshot(session / "report.json", {"runner_pid": runner_pid, "phase": "ready"})
    service = WorkflowTerminalRecovery(trials, host_identity=host, runner_pid=runner_pid)
    return SimpleNamespace(runtime=runtime, trials=trials, run=run, session=session, ticket=ticket,
                           host=host, runner_pid=runner_pid, recovery=service)


def terminal(scene, *, status="completed", action=True):
    eid = scene.ticket["execution_request_id"]
    initial = {"contract_version": "agent_command.v1", "command_id": eid, "status": "running", "action_executed": False}
    write_json_snapshot(scene.session / "responses" / (eid + ".json"),
        {"command": scene.ticket["suggested_command"], "status": "returned", "result": initial})
    worker = {**initial, "status": status, "action_executed": action,
              "result": {"contract_version": "input_sequence_v1", "status": status, "action_executed": action}}
    (scene.session / "agent-commands").mkdir(exist_ok=True)
    write_json_snapshot(scene.session / "agent-commands" / (eid + ".json"), worker)
    return worker
