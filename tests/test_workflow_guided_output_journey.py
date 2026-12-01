"""保存重开读→填步骤；合成原回执验证当次输出流，不派发桌面输入。"""
from copy import deepcopy
from hashlib import sha256
import json
from types import SimpleNamespace

from PIL import Image

from app.core.json_snapshot import write_json_snapshot
from app.learning_memory.workflow_trial import TrialService
from app.learning_memory.workflow_runtime import WorkflowRuntime
from app.learning_memory.workspace import MemoryWorkspace
from tests.helpers.memory_evidence import _compile, observation_scene, repeated_state
from tests.test_workflow_trial import response


def _step(step_id, title, action, next_step=None, *, outputs=None):
    return {"step_id": step_id, "title": title, "source_node_id": None, "target_node_id": None,
            "action": action, "preconditions": [], "success_conditions": [],
            "branches": {"success": next_step, "failure": None, "uncertain": None},
            "outputs": outputs or [], "review_status": "pending", "provenance": "manual",
            "verification": {"kind": "agent_judgment"}}


def test_saved_output_binding_only_uses_current_read(repeated_state):
    store, root, started, _, _ = repeated_state
    session = store.session
    (session / "commands").mkdir(exist_ok=True)
    draft = _compile(store, started)
    reference = {"source": "output", "step_id": "read-status", "name": "status"}
    read = _step("read-status", "读取当前状态", {"kind": "read_text", "goal": "读取当前记录状态"},
                 "fill-status", outputs=[{"name": "status", "type": "text"}])
    read.pop("verification")
    read["read_spec"] = {"method": "agent_read", "target": {"control_type": "Text", "name": "当前状态"},
                         "output_name": "status"}
    fill = _step("fill-status", "填写本次状态", {"kind": "input_sequence", "field_goal": "状态接收字段",
        "text": reference, "clear_existing": True, "submit_search": False})
    definition = {"title": "读取并填写本次状态", "inputs": [], "outputs": [], "steps": [read, fill]}
    with MemoryWorkspace(root) as library:
        before = library.load_workflow_program(draft["workflow_id"])
        program = library.save_workflow_program(draft["workflow_id"], before["content_sha256"],
                                               definition, "save-output-binding")
    with MemoryWorkspace(root) as library:
        assert library.load_workflow_program(draft["workflow_id"]) == program
        assert program["definition"]["steps"][1]["action"]["text"] == reference
        trials = TrialService(library, session)
        blocked = trials.start(program["workflow_id"], program["program_id"], "fill-status", {}, "missing-start")
        result = trials.prepare(blocked["run_id"], "missing-prepare")
        assert result["status"] == "blocked" and result["input_executed"] is False
        assert result["reason"] == "workflow_trial_upstream_output_missing:read-status.status"
        assert trials.status(blocked["run_id"])["reason"] == result["reason"]
        assert not list((session / "commands").glob("*.json"))
        trials.cancel(blocked["run_id"], "cancel-missing")

    runtime = WorkflowRuntime(session, SimpleNamespace(_memory_library_root=root))
    command_ids = []
    for index, value in enumerate(("本次状态甲", "本次状态乙")):
        with MemoryWorkspace(root) as library:
            trials = TrialService(library, session)
            run = trials.start(program["workflow_id"], program["program_id"], "read-status", {}, f"read-start-{index}")
            assert run["outputs"] == {}
        reading = runtime.control({"action": "run", "run_id": run["run_id"], "mode": "until_wait"}, f"run-{index}")
        assert reading["wait_reason"] == "execution_pending"
        ticket = reading["pending"]
        assert ticket["step_id"] == "read-status"
        assert ticket["suggested_command"]["kind"] == "read_text"
        image_path = session / f"read-current-{index}.png"
        Image.new("RGB", (100, 80), (index * 70, 120, 240)).save(image_path)
        capture = {"image_path": str(image_path), "sha256": sha256(image_path.read_bytes()).hexdigest(),
                   "capture_id": f"synthetic-current-{index}"}
        command_id = ticket["execution_request_id"]
        command_ids.append(command_id)
        assert json.loads((session / "commands" / f"{command_id}.json").read_text(encoding="utf-8")) == ticket["suggested_command"]
        write_json_snapshot(session / "responses" / f"{command_id}.json", {
            "command": deepcopy(ticket["suggested_command"]), "status": "returned", "observation": capture,
            "result": {"status": "agent_read_required", "action_executed": False}})
        with MemoryWorkspace(root) as library:
            trials = TrialService(library, session)
            trials.review(run["run_id"], f"read-review-{index}", command_id, "success", {}, {"status": value})
        filling = runtime.tick(force=True)
        assert filling["wait_reason"] == "execution_pending"
        fill_ticket = filling["pending"]
        assert fill_ticket["step_id"] == "fill-status"
        command_ids.append(fill_ticket["execution_request_id"])
        queued = json.loads((session / "commands" / (fill_ticket["execution_request_id"] + ".json")).read_text(encoding="utf-8"))
        assert queued == fill_ticket["suggested_command"]
        assert queued["request"]["text"] == value
        assert queued["request"]["field_goal"] == "状态接收字段"
        # Only a synthetic receipt settles the queue; no host consumes these commands.
        response(session, fill_ticket)
        with MemoryWorkspace(root) as library:
            trials = TrialService(library, session)
            completed = trials.review(run["run_id"], f"fill-review-{index}",
                fill_ticket["execution_request_id"], "success", {}, {})
            assert completed["status"] == "completed"
            assert completed["outputs"] == {"read-status.status": value}
            assert completed["history"][0]["read_observation"] == capture
        final = runtime.tick(force=True)
        assert final["runner_state"] == "completed"
        assert final["outputs"] == {"read-status.status": value}
        assert len(final["history"]) == 2
        assert [entry["verdict"] for entry in final["history"]] == ["success", "success"]
        assert [entry["judged_by"] for entry in final["history"]] == ["agent", "agent"]
        assert [entry["step_id"] for entry in final["history"]] == ["read-status", "fill-status"]
        assert final["history"][0]["input_route_succeeded"] is None
        assert final["history"][1]["input_route_succeeded"] is True

    assert len(command_ids) == len(set(command_ids)) == 4
    assert {path.stem for path in (session / "commands").glob("*.json")} == set(command_ids)
    with MemoryWorkspace(root) as library:
        trials = TrialService(library, session)
        fresh = trials.start(program["workflow_id"], program["program_id"], "fill-status", {}, "fresh-missing")
        again = trials.prepare(fresh["run_id"], "fresh-prepare")
        assert again["status"] == "blocked" and fresh["outputs"] == {}
        assert again["reason"] == "workflow_trial_upstream_output_missing:read-status.status"
        trials.cancel(fresh["run_id"], "cancel-fresh")
    assert len(list((session / "commands").glob("*.json"))) == 4
