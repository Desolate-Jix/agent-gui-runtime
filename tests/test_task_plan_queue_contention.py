"""Read/verification lock contention polls the same original, never input again."""
from types import SimpleNamespace

import pytest

from app.core.instant_command_queue import CommandQueueBusy, command_queue_lock
from app.core.json_snapshot import read_json_snapshot, write_json_snapshot
from app.execution.task_plan_cancellation import TaskPlanCancelPending
from tests.test_task_plan_contract import plan
from tests.test_task_plan_runner import complete_original, scene


@pytest.mark.parametrize("async_receipt", [False, True])
def test_two_verification_lock_conflicts_keep_polling_original_id_with_existing_tick_backoff(
        tmp_path, monkeypatch, async_receipt):
    s = scene(tmp_path, monkeypatch, source=plan(count=1))
    original = complete_original(s, async_receipt=async_receipt)
    immutable = {path: path.read_bytes() for path in (s.session / "commands" / (original.command_id + ".json"),
        s.session / "responses" / (original.command_id + ".json"), original.before, original.after)}
    if async_receipt:
        path = s.session / "agent-commands" / (original.command_id + ".json")
        immutable[path] = path.read_bytes()
        assert read_json_snapshot(s.session / "responses" / path.name)["result"]["status"] == "running"
        assert read_json_snapshot(path)["status"] == "completed"
    discarded, aborted, verified = [], [], []
    s.runtime.agent_jobs = SimpleNamespace(task_grounding_prefetch=SimpleNamespace(
        discard=lambda *args, **kwargs: discarded.append(args), settled=lambda *args: None))
    monkeypatch.setattr("app.execution.task_plan_observation.abort_observation", lambda *args: aborted.append(args))
    monkeypatch.setattr("app.execution.video_playback_verification.abort_video_playback", lambda *args: aborted.append(args))
    monkeypatch.setattr("app.learning_memory.workflow_runtime.monotonic", lambda: 1000.0)
    verify = s.runtime.runner.verify_step
    def observed_verify(run_id, request_id, execution_id):
        verified.append((run_id, request_id, execution_id))
        return verify(run_id, request_id, execution_id)
    s.runtime.runner.verify_step = observed_verify
    s.runtime.runner.submit_command = lambda *args: pytest.fail("A completed original must never be submitted again")
    with command_queue_lock(s.session):
        for index in range(2):
            waiting = s.runtime.tick(force=True)
            assert waiting["wait_reason"] == "queue_busy"
            assert waiting["active_command_id"] == original.command_id
            assert waiting["history"] == []
            assert s.runtime._enabled_run == s.run_id
            assert s.runtime.runner._load(s.run_id)["verification_wait"] is None
            assert s.runtime.tick() is None  # Existing 200ms backoff, no tight spin.
            assert len(verified) == index + 1
    completed = s.runtime.tick(force=True)
    assert completed["status"] == completed["runner_state"] == "completed", completed.get("wait")
    assert completed["history"][0]["execution_request_id"] == original.command_id
    assert len(verified) == 3 and len(set(verified)) == 1
    assert discarded == aborted == []
    assert len(list((s.session / "commands").glob("*.json"))) == 1
    assert all(path.read_bytes() == raw for path, raw in immutable.items())


def test_read_contention_then_unknown_dispatched_result_never_resubmits_or_infers_success(tmp_path, monkeypatch):
    s = scene(tmp_path, monkeypatch, source=plan(count=1))
    original = complete_original(s, async_receipt=True)
    worker_path = s.session / "agent-commands" / (original.command_id + ".json")
    worker = read_json_snapshot(worker_path)
    worker.update(status="result_unknown", action_executed=None)
    write_json_snapshot(worker_path, worker)
    read = s.runtime.runner.read_result
    reads = []
    def contended_read(execution_id):
        reads.append(execution_id)
        if len(reads) <= 2:
            raise CommandQueueBusy()
        return read(execution_id)
    s.runtime.runner.read_result = contended_read
    s.runtime.runner.submit_command = lambda *args: pytest.fail("Unknown dispatched input must not be replayed")
    s.runtime.runner.verify_step = lambda *args: pytest.fail("Unknown input must not be inferred successful")
    for _ in range(2):
        waiting = s.runtime.tick(force=True)
        assert waiting["wait_reason"] == "queue_busy"
        assert waiting["pending"]["execution_request_id"] == original.command_id
    unknown = s.runtime.tick(force=True)
    assert unknown["wait_reason"] == "result_unknown" and unknown["history"] == []
    assert s.runtime._enabled_run is None
    assert s.runtime.runner.advance(s.run_id)["wait_reason"] == "result_unknown"
    assert set(reads) == {original.command_id}
    assert len(list((s.session / "commands").glob("*.json"))) == 1


def test_cancel_after_verification_contention_settles_original_and_never_dispatches_suffix(tmp_path, monkeypatch):
    s = scene(tmp_path, monkeypatch, source=plan(count=2))
    original = complete_original(s, async_receipt=True)
    with command_queue_lock(s.session):
        assert s.runtime.tick(force=True)["wait_reason"] == "queue_busy"
    s.runtime.runner.submit_command = lambda *args: pytest.fail("Cancellation must not dispatch the suffix")
    cancelled = s.runtime.control({"action": "cancel", "run_id": s.run_id}, "cancel-original-after-busy")
    assert cancelled["status"] == "cancel_requested"
    final = s.runtime.tick(force=True)
    assert final["status"] == final["runner_state"] == "cancelled"
    assert len(final["history"]) == 1 and final["history"][0]["execution_request_id"] == original.command_id
    assert final["history"][0]["action_executed"] is True
    assert len(list((s.session / "commands").glob("*.json"))) == 1


def test_busy_after_verified_commit_settles_from_original_ledger_without_another_verification(tmp_path, monkeypatch):
    s = scene(tmp_path, monkeypatch, source=plan(count=1))
    original = complete_original(s, async_receipt=True)
    verify = s.runtime.runner.verify_step
    calls = []
    def committed_then_busy(*args):
        calls.append(args)
        verify(*args)
        raise CommandQueueBusy()
    s.runtime.runner.verify_step = committed_then_busy
    s.runtime.runner.submit_command = lambda *args: pytest.fail("Committed input must not be replayed")
    busy = s.runtime.tick(force=True)
    assert busy["wait_reason"] == "queue_busy" and len(busy["history"]) == 1
    final = s.runtime.tick(force=True)
    assert final["status"] == final["runner_state"] == "completed"
    assert len(calls) == 1 and final["history"][0]["execution_request_id"] == original.command_id
    assert len(list((s.session / "commands").glob("*.json"))) == 1


def test_resolved_read_lock_does_not_hide_a_real_main_review_requirement(tmp_path, monkeypatch):
    s = scene(tmp_path, monkeypatch, source=plan(count=1, verification={"kind": "agent_judgment"}))
    original = complete_original(s, native=False)
    read = s.runtime.runner.read_result
    reads = []
    def once_busy(execution_id):
        reads.append(execution_id)
        if len(reads) == 1:
            raise CommandQueueBusy()
        return read(execution_id)
    s.runtime.runner.read_result = once_busy
    assert s.runtime.tick(force=True)["wait_reason"] == "queue_busy"
    review = s.runtime.tick(force=True)
    assert review["wait_reason"] == "verification_required"
    assert "error" not in review["wait"]
    assert review["pending"]["execution_request_id"] == original.command_id
    assert s.runtime._enabled_run is None


@pytest.mark.parametrize("stage", ["read", "verify"])
def test_cancel_pending_busy_subclass_is_not_relabelled_as_transient_lock_contention(tmp_path, monkeypatch, stage):
    s = scene(tmp_path, monkeypatch, source=plan(count=1))
    original = complete_original(s)
    def pending_cancel(*args):
        raise TaskPlanCancelPending("queued-original-cancel")
    if stage == "read":
        s.runtime.runner.read_result = pending_cancel
    else:
        s.runtime.runner.verify_step = pending_cancel
    waiting = s.runtime.tick(force=True)
    assert waiting["wait_reason"] == ("result_unknown" if stage == "read" else "verification_required")
    assert waiting["wait"]["error"]["error_type"] == "TaskPlanCancelPending"
    assert waiting["pending"]["execution_request_id"] == original.command_id
    assert waiting["history"] == [] and s.runtime._enabled_run is None
    assert len(list((s.session / "commands").glob("*.json"))) == 1
