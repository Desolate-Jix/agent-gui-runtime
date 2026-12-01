"""Maintained terminal recovery settles original facts without input or success claims."""
from copy import deepcopy

import pytest

from app.core.json_snapshot import write_json_snapshot
from app.learning_memory.workflow_terminal_recovery import WorkflowTerminalRecovery
from tests.helpers.run_evidence import recovery_scene, terminal, snapshots
from tests.test_workflow_trial import services
from tests.test_workflow_runtime import runtime_scene


@pytest.mark.parametrize("action", [True, False, None])
def test_explicit_preview_then_settlement_preserves_original_input_facts(runtime_scene, monkeypatch, action):
    scene = recovery_scene(runtime_scene, monkeypatch)
    terminal(scene, action=action)
    before = scene.trials.status(scene.run["run_id"])
    raw = snapshots(scene.session)
    preview = scene.recovery.preview(scene.run["run_id"])
    assert preview["execution_request_id"] == scene.ticket["execution_request_id"]
    assert preview["action_executed"] is action
    assert preview["task_effect_verified"] is None
    assert scene.trials.status(scene.run["run_id"]) == before
    settled = scene.recovery.settle(preview, "original-settlement")
    record = settled.pop("recovery_settlement")
    assert settled == before
    assert record["action_executed"] is action and record["status"] == "recovery_paused"
    assert record["task_effect_verified"] is None and record["automatic_retry_allowed"] is False
    assert scene.recovery.status(scene.run["run_id"])["recovery_settlement"] == record
    assert scene.runtime.runner.status(scene.run["run_id"])["wait_reason"] == "recovery_paused"
    assert snapshots(scene.session) == raw


def test_settlement_write_failure_retries_the_same_preview_and_request_id(runtime_scene, monkeypatch):
    scene = recovery_scene(runtime_scene, monkeypatch)
    terminal(scene)
    preview = scene.recovery.preview(scene.run["run_id"])
    before = scene.trials._path(scene.run["run_id"]).read_bytes()
    raw = snapshots(scene.session)
    import app.learning_memory.workflow_terminal_recovery as module
    write = module._write
    attempts = []
    def unavailable(path, value):
        attempts.append(deepcopy(value["recovery_settlement"]))
        raise OSError("saved outcome unavailable")
    monkeypatch.setattr(module, "_write", unavailable)
    for _ in range(2):
        with pytest.raises(OSError, match="saved outcome unavailable"):
            scene.recovery.settle(preview, "original-settlement")
        assert scene.trials._path(scene.run["run_id"]).read_bytes() == before
    assert attempts[0] == attempts[1]
    assert snapshots(scene.session) == raw
    monkeypatch.setattr(module, "_write", write)
    settled = scene.recovery.settle(preview, "original-settlement")
    assert settled["recovery_settlement"]["request_id"] == "original-settlement"
    assert scene.recovery.settle(preview, "original-settlement") == settled
    assert snapshots(scene.session) == raw


def test_nonterminal_original_cannot_produce_preview_or_settlement(runtime_scene, monkeypatch):
    scene = recovery_scene(runtime_scene, monkeypatch)
    terminal(scene, status="running", action=None)
    raw = snapshots(scene.session)
    before = scene.trials._path(scene.run["run_id"]).read_bytes()
    with pytest.raises(ValueError, match="not_terminal"):
        scene.recovery.preview(scene.run["run_id"])
    assert scene.trials._path(scene.run["run_id"]).read_bytes() == before
    assert "recovery_settlement" not in scene.trials.status(scene.run["run_id"])
    assert snapshots(scene.session) == raw


@pytest.mark.parametrize("key,value", [
    ("run_id", "trial-" + "b" * 64), ("step_id", "other"),
    ("execution_request_id", "other"), ("terminal_status", "result_unknown"),
    ("action_executed", 0), ("task_effect_verified", True)])
def test_changed_preview_never_becomes_settlement(runtime_scene, monkeypatch, key, value):
    scene = recovery_scene(runtime_scene, monkeypatch)
    terminal(scene)
    preview = scene.recovery.preview(scene.run["run_id"])
    preview[key] = value
    raw = snapshots(scene.session)
    before = scene.trials._path(scene.run["run_id"]).read_bytes()
    reason = "workflow_trial_file_invalid" if key == "run_id" else "workflow_recovery_preview_changed"
    with pytest.raises(ValueError, match=reason):
        scene.recovery.settle(preview, "changed-preview")
    assert scene.trials._path(scene.run["run_id"]).read_bytes() == before
    assert "recovery_settlement" not in scene.trials.status(scene.run["run_id"])
    assert snapshots(scene.session) == raw


def test_reopened_settlement_blocks_input_and_controls_even_with_ready_report(runtime_scene, monkeypatch):
    scene = recovery_scene(runtime_scene, monkeypatch)
    terminal(scene)
    preview = scene.recovery.preview(scene.run["run_id"])
    settled = scene.recovery.settle(preview, "original-settlement")
    write_json_snapshot(scene.session / "report.json", {"runner_pid": scene.runner_pid,
        "phase": "ready", "workflow_run": {"run_id": scene.run["run_id"], "runner_state": "ready"}})
    reopened = WorkflowTerminalRecovery(scene.trials, host_identity=scene.host, runner_pid=scene.runner_pid)
    assert reopened.status(scene.run["run_id"]) == settled
    raw = snapshots(scene.session)
    original = scene.runtime.control({"action": "run", "run_id": scene.run["run_id"],
        "mode": "until_wait"}, "run-start")
    assert original["wait_reason"] == "recovery_paused"
    actions = [
        {"action": "continue", "run_id": scene.run["run_id"], "wait_id": "original-wait"},
        {"action": "cancel", "run_id": scene.run["run_id"]},
    ]
    for index, request in enumerate(actions):
        with pytest.raises(ValueError, match="recovery_paused"):
            scene.runtime.control(request, "blocked-control-" + str(index))
    with pytest.raises(ValueError, match="start_conflict"):
        scene.runtime.control({"action": "run", "run_id": scene.run["run_id"],
            "mode": "single"}, "different-run")
    with pytest.raises(ValueError, match="recovery_paused"):
        scene.runtime.admit(scene.ticket["execution_request_id"], scene.ticket["suggested_command"])
    assert scene.trials.status(scene.run["run_id"]) == settled
    assert snapshots(scene.session) == raw
