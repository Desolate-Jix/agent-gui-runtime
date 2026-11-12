"""Real async job envelopes keep query IDs distinct from their input IDs."""
from copy import deepcopy
from hashlib import sha256
from types import SimpleNamespace

from PIL import Image
import pytest

from app.core.json_snapshot import read_json_snapshot, write_json_snapshot
from app.vision.agent_command_jobs import AgentCommandJobs
from app.vision.grounding_handoff import GroundingHandoffStore
from app.vision.recognition_source import RecognitionSourceConfig
from tests.test_agent_command_jobs import _Owner, _found, _wait
from tests.test_point_visibility_no_dispatch import visibility_route
from tests.test_task_plan_pre_dispatch_review import TARGET, intervention, recover, reject, resume


def asynchronous_recovery(s, waiting, *, control_kind="agent_command_status"):
    _, command = recover(s, waiting)
    frame_path = s.session / "recovery-grounding.png"
    Image.new("RGB", (100, 80), "white").save(frame_path)
    frame = {"image_path": str(frame_path), "sha256": sha256(frame_path.read_bytes()).hexdigest(),
        "window_identity": deepcopy(TARGET)}
    calls = []
    def execute(**kwargs):
        calls.append(kwargs)
        return {"contract_version": "local_direct_step_v1", "operation": "execute_recognition_plan",
            "phase": "returned", "status": "completed", "action_executed": True,
            "target_identity": {"target_window_handle": TARGET["handle"], "process_id": TARGET["process_id"],
                "process_create_time": TARGET["process_create_time"]},
            "response": {"success": True, "data": {"result": {"execution_path": {"action_executed": True}}}}}
    coordinator = SimpleNamespace(_owner=_Owner(), execute_local_step=execute)
    store = GroundingHandoffStore(s.session, owner_id="recovery-owner")
    jobs = AgentCommandJobs(coordinator, store, lambda: deepcopy(frame), RecognitionSourceConfig(source="agent_current"))
    accepted = jobs.start("recovery-click", command, deepcopy(TARGET),
        {"image_transport": "supported", "current_vision": "supported"})
    write_json_snapshot(s.session / "responses" / "recovery-click.json",
        {"status": "returned", "command": command, "result": accepted})
    pending = _wait(jobs, "recovery-click", "awaiting_grounding")["pending_grounding"]
    query = {"kind": control_kind, "request": {"command_id": "recovery-click"}}
    # Keep a genuine earlier status snapshot while the original job completes.
    queried = jobs.get("recovery-click")
    store.resolve(pending["request_id"], _found(pending))
    continued = jobs.resume("recovery-click", pending["request_id"], "recovery-grounding-continue")
    if control_kind == "agent_command_continue":
        query["request"]["grounding_request_id"] = pending["request_id"]
        queried = continued
    terminal = _wait(jobs, "recovery-click", "completed")
    if control_kind == "agent_command_cancel":
        queried = jobs.cancel("recovery-click")
    query_id = "recovery-observer"
    write_json_snapshot(s.session / "commands" / (query_id + ".json"), query)
    write_json_snapshot(s.session / "responses" / (query_id + ".json"),
        {"status": "returned", "command": deepcopy(query), "result": queried})
    return SimpleNamespace(jobs=jobs, command=command, query=query, query_id=query_id,
        terminal=terminal, calls=calls)


@pytest.mark.parametrize("control_kind", ["agent_command_status", "agent_command_continue", "agent_command_cancel"])
def test_original_async_recovery_can_resume_after_a_separate_control_receipt(intervention, control_kind):
    s = intervention.create()
    old, path, before = reject(s, intervention)
    waiting = s.runtime.tick(force=True)
    recovered = asynchronous_recovery(s, waiting, control_kind=control_kind)
    try:
        original_terminal = (s.session / "agent-commands" / "recovery-click.json").read_bytes()
        fresh = resume(s, waiting)
        assert fresh["pending"]["execution_request_id"] != old["execution_request_id"]
        assert path.read_bytes() == before
        assert (s.session / "agent-commands" / "recovery-click.json").read_bytes() == original_terminal
        assert len(recovered.calls) == 1
        assert len(list(s.session.glob("commands/*.json"))) == 4
        settlement = fresh["intervention_resumes"]["resume-original"]["recovery_settlement"]
        assert settlement["recovery_request_id"] == "recovery-click" and settlement["action_executed"] is True
    finally:
        recovered.jobs.close()


@pytest.mark.parametrize("tamper", ["query_result_id", "query_original_command", "query_pending",
    "worker_id", "acceptance_id", "worker_running", "worker_missing"])
def test_status_query_does_not_weaken_original_async_input_authentication(intervention, tamper):
    s = intervention.create()
    old, _, _ = reject(s, intervention)
    waiting = s.runtime.tick(force=True)
    recovered = asynchronous_recovery(s, waiting)
    try:
        query_path = s.session / "responses" / (recovered.query_id + ".json")
        worker_path = s.session / "agent-commands" / "recovery-click.json"
        acceptance_path = s.session / "responses" / "recovery-click.json"
        if tamper.startswith("query_"):
            value = read_json_snapshot(query_path)
            if tamper == "query_result_id":
                value["result"]["command_id"] = "another-input"
            elif tamper == "query_original_command":
                value["command"]["request"]["command_id"] = "another-input"
            else:
                value["status"] = "pending"
            write_json_snapshot(query_path, value)
        elif tamper == "worker_missing":
            worker_path.unlink()
        elif tamper == "acceptance_id":
            value = read_json_snapshot(acceptance_path)
            value["result"]["command_id"] = "another-input"
            write_json_snapshot(acceptance_path, value)
        else:
            value = read_json_snapshot(worker_path)
            value["command_id" if tamper == "worker_id" else "status"] = "another-input" if tamper == "worker_id" else "running"
            write_json_snapshot(worker_path, value)
        with pytest.raises(ValueError):
            resume(s, waiting)
        assert s.runtime.backend.status(s.run_id)["pending"]["execution_request_id"] == old["execution_request_id"]
        assert len(recovered.calls) == 1 and len(list(s.session.glob("commands/*.json"))) == 3
    finally:
        recovered.jobs.close()
