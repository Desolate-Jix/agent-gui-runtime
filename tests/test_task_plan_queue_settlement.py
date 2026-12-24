"""Offline plan admission, observation, cancellation and stopped-owner settlement."""
import asyncio
from types import SimpleNamespace

import pytest

from app.core.instant_command_queue import command_queue_lock
from app.core.json_snapshot import read_json_snapshot, write_json_snapshot
from app.execution import task_plan_observation as observation
from app.execution.session_resources import SessionResourceJournal
from app.instant_mcp import InstantSession
from scripts.run_local_step_session import _pending_command_paths
from tests.test_adaptive_grace_completion import grace_scene
from tests.test_automatic_plan_learning import _scene
from tests.test_automatic_plan_v2_learning import v2_plan
from tests.test_function_invocation_admission import invocation, original, prepare_function, queued_inputs, start_function
from tests.test_session_input_task_plan import control
from tests.test_session_input_terminal import inspect, save
from tests.test_task_plan_adaptive_review import cancelled_parent, successor_request
from tests.test_task_plan_contract import plan
from tests.test_task_plan_control_rejection_terminal import empty_runtime, recorded_failure
from tests.test_task_plan_observation import observation_scene
from tests.test_task_plan_pre_dispatch_review import intervention, reject, visibility_route


def test_visual_refusal_does_not_orphan_an_automatic_plan_journal(tmp_path, monkeypatch):
    s = _scene(tmp_path, monkeypatch)
    s.runtime.requires_client_vision = True
    failure = recorded_failure(s.runtime, {"action": "start", "plan": v2_plan(1)}, "no-vision")
    assert "client_vision_capabilities_required" in failure["error"]
    assert not list(s.runtime.backend.root.glob("automatic-learning/*.json"))
    assert inspect(s.session)["commands"]["no-vision"]["terminal_status"] == "not_dispatched"


def test_reserved_successor_does_not_consume_parent_generation(tmp_path, monkeypatch):
    s, _ = cancelled_parent(tmp_path, monkeypatch)
    before = s.runtime.backend._lineage()
    with pytest.raises(ValueError, match="successor_request_id_reserved"):
        s.runtime.control(successor_request(s, logical_id="memory-intent-reserved"), "transport")
    assert s.runtime.backend._lineage() == before
    child = s.runtime.control(successor_request(s), "other-transport")
    assert child["successor_of"] == s.run_id


def test_changed_application_during_deferred_submission_can_cancel_without_input(invocation):
    s = invocation
    prepared = prepare_function(s)
    with command_queue_lock(s.session):
        first = start_function(s, prepared)
    assert first["wait_reason"] == "queue_busy"
    s.native_application["window_class"] = "Foreign"
    stopped = s.runtime.tick(force=True)
    assert stopped["wait_reason"] == "submission_rejected"
    assert "application_changed" in stopped["wait"]["error"]["message"]
    assert s.runtime.tick(force=True) is None and queued_inputs(s) == []
    with pytest.raises(ValueError, match="task_plan_command_not_submitted"):
        s.runtime.admit(first["active_command_id"], first["pending"]["suggested_command"])
    s.runtime.control({"action": "cancel", "run_id": first["run_id"]}, "cancel-original")
    cancelled = s.runtime.tick(force=True)
    assert cancelled["runner_state"] == "cancelled" and cancelled["history"][0]["action_executed"] is False
    assert not _pending_command_paths(s.session, set())


@pytest.mark.parametrize("damage", [None, "dispatch", "worker", "progress", "proof"])
def test_unsubmitted_cancel_requires_the_original_ticket_and_no_worker(tmp_path, damage):
    root = tmp_path / "session"
    s = SimpleNamespace(runtime=empty_runtime(root), session=root)
    with command_queue_lock(root):
        first = control(s, {"action": "start", "plan": plan(count=1)}, "start")
    execution_id, run_id = first["active_command_id"], first["run_id"]
    control(s, {"action": "cancel", "run_id": run_id}, "cancel")
    assert s.runtime.tick(force=True)["runner_state"] == "cancelled"
    assert _pending_command_paths(root, set()) == []
    if damage is None:
        assert inspect(root)["commands"][execution_id]["terminal_status"] == "not_dispatched"
        return
    if damage in {"worker", "progress"}:
        save(root, "agent-commands" if damage == "worker" else "sequence-progress", execution_id, {})
    else:
        runner = s.runtime.runner._load(run_id)
        if damage == "dispatch":
            runner["cancelled_submission"]["dispatch_state"] = "dispatching"
        else:
            del runner["cancelled_submission"]
        save(root, "task-plan-runners", run_id, runner)
    with pytest.raises(ValueError):
        inspect(root)


def test_ambiguous_submission_is_never_inferred_cancelled_or_retried(tmp_path, monkeypatch):
    root = tmp_path / "session"
    s = SimpleNamespace(runtime=empty_runtime(root), session=root)
    calls = []
    def ambiguous(execution_id, command):
        calls.append(execution_id)
        raise ValueError("unknown_enqueue_outcome")
    monkeypatch.setattr(s.runtime.runner, "submit_command", ambiguous)
    first = control(s, {"action": "start", "plan": plan(count=1)}, "start")
    control(s, {"action": "cancel", "run_id": first["run_id"]}, "cancel")
    assert s.runtime.tick(force=True)["status"] == "cancel_requested"
    assert s.runtime.tick(force=True) is None
    assert calls == [first["active_command_id"]]
    assert not (root / "responses" / (calls[0] + ".json")).exists()
    with pytest.raises(ValueError):
        inspect(root)


def test_adaptive_grace_survives_busy_queue_without_extending_deadline(tmp_path, monkeypatch):
    s, receipt, clock, captures = grace_scene(tmp_path, monkeypatch)
    assert s.runtime.tick(force=True)["observation_pending"] is True
    original = observation.assert_no_queued_plan_cancel
    def busy(*args):
        with command_queue_lock(s.session):
            original(*args)
    with monkeypatch.context() as local:
        local.setattr(observation, "assert_no_queued_plan_cancel", busy)
        clock.seconds = 2.7
        assert s.runtime.tick(force=True)["wait_reason"] == "queue_busy"
    clock.seconds = 3.0
    final = s.runtime.tick(force=True)
    assert final["runner_state"] == "completed" and final["history"][0]["execution_request_id"] == receipt.command_id
    assert len(captures) == 1 and len(s.co._decision_service.calls) == 2


@pytest.mark.parametrize("stage", ["initial_api", "waiting", "before_capture", "after_capture", "final_api"])
def test_observation_lock_contention_reuses_original_budget_and_results(tmp_path, monkeypatch, stage):
    s, original_step, clock, captures = observation_scene(tmp_path, monkeypatch)
    if stage != "initial_api":
        assert s.runtime.tick(force=True)["observation_pending"] is True
        clock.seconds = .1 if stage == "waiting" else 1.6
    ledger = observation.ObservationLedger(s.runtime.backend, original_step.command_id)
    check = observation.assert_no_queued_plan_cancel
    calls = []
    def busy(*args):
        calls.append(1)
        target = {"initial_api": 3, "waiting": 1, "before_capture": 2, "after_capture": 4, "final_api": 6}
        if len(calls) == target[stage]:
            with command_queue_lock(s.session):
                return check(*args)
        return check(*args)
    with monkeypatch.context() as local:
        local.setattr(observation, "assert_no_queued_plan_cancel", busy)
        blocked = s.runtime.tick(force=True)
    assert blocked["wait_reason"] == "queue_busy" and ledger.finished() is None
    started = ledger.header()["started_ns"]
    if stage == "initial_api":
        assert s.runtime.tick(force=True)["observation_pending"] is True
    clock.seconds = 1.6
    advanced = s.runtime.tick(force=True)
    assert advanced["history"][0]["execution_request_id"] == original_step.command_id
    assert len(captures) == 1 and len(s.co._decision_service.calls) == 2
    assert ledger.header()["started_ns"] == started


@pytest.mark.parametrize("grace", [False, True])
@pytest.mark.parametrize("after_native", [False, True])
def test_capture_adapter_busy_on_owner_thread_never_replays_a_claim(tmp_path, monkeypatch, grace, after_native):
    from hashlib import sha256
    from PIL import Image
    from app.execution import task_plan_observation_capture as helper
    from tests.test_task_plan_observation_capture import Owner
    s, original_step, clock, _ = (grace_scene if grace else observation_scene)(tmp_path, monkeypatch)
    s.co._owner = Owner()
    native = []
    def synthetic_capture(*args, **kwargs):
        native.append(True)
        path = tmp_path / "captures" / "owner-capture.png"
        Image.new("RGB", (80, 60), "red").save(path)
        return {"capture_id": "fresh", "image_path": str(path), "sha256": sha256(path.read_bytes()).hexdigest(),
            "image_size": {"width": 80, "height": 60}, "window_identity": s.target,
            "window_rect": [0, 0, 80, 60]}, {}
    monkeypatch.setattr(helper, "capture_memory_observation", synthetic_capture)
    monkeypatch.setattr(observation, "capture_followup", helper.capture_followup)
    assert s.runtime.tick(force=True)["observation_pending"] is True
    clock.seconds = 3.0 if grace else 1.6
    original_check = observation.assert_no_queued_plan_cancel
    def contended(*args):
        if s.co._owner.active and bool(native) == after_native:
            with command_queue_lock(s.session):
                original_check(*args)
        original_check(*args)
    with monkeypatch.context() as local:
        local.setattr(observation, "assert_no_queued_plan_cancel", contended)
        assert s.runtime.tick(force=True)["wait_reason"] == "queue_busy"
    ledger = observation.ObservationLedger(s.runtime.backend, original_step.command_id)
    assert ledger.finished() is None
    assert sum(event["event"] == "capture_claimed" for event in ledger.read()) == int(after_native)
    final = s.runtime.tick(force=True)
    if after_native:
        assert final["review_required"] is True and "unknown" in final["review_packet"]["reason"]
        assert final["history"] == [] and len(s.co._decision_service.calls) == 1
    else:
        assert final["history"][0]["execution_request_id"] == original_step.command_id
        assert len(s.co._decision_service.calls) == 2
    assert len(native) == 1


@pytest.fixture
def stopped_scene(tmp_path, monkeypatch):
    root = tmp_path / ("session-" + "a" * 32)
    root.mkdir()
    fixture = intervention.__wrapped__(root, monkeypatch, visibility_route.__wrapped__(root, monkeypatch))
    def create(*, asynchronous=True, kind="zero"):
        s = fixture.create()
        command = {"kind": "task_plan", "request": s.start_request}
        save(root, "commands", "start-original", command)
        save(root, "responses", "start-original", {"command": command, "status": "returned", "result": s.first})
        pending, path, _ = reject(s, fixture, kind=kind)
        s.eid = pending["execution_request_id"]
        if asynchronous:
            receipt = read_json_snapshot(path)
            acceptance = {"contract_version": "agent_command.v1", "command_id": s.eid, "status": "running",
                "action_executed": False}
            save(root, "responses", s.eid, {**receipt, "result": acceptance})
            save(root, "agent-commands", s.eid, {**acceptance, "status": "failed",
                "action_executed": receipt["result"]["action_executed"],
                "dispatch_in_progress": False, "dispatch_attempts": [], "result": receipt["result"]})
        s.waiting = s.runtime.tick(force=True)
        if kind == "zero":
            assert s.waiting["review_packet"]["reason"] == "blocked_before_dispatch"
        write_json_snapshot(root / "report.json", {"phase": "ready", "task_plan_run": s.waiting})
        return s
    return create


def _finish_stopped_session(s):
    root = s.session
    host = {"pid": 101, "created": 123.0}
    write_json_snapshot(root.parent / "latest-session.json", {"name": root.name,
        "host_identity": host, "recognition_source": "agent_current"})
    SessionResourceJournal(root, recognition_source="agent_current", host_identity=host,
        runner_identity={"pid": 101, "create_time_ns": 123000000000}).mark_ready()
    write_json_snapshot(root / "closing.json", {"request_id": "close-original"})
    save(root, "commands", "close-original", {"kind": "close"})
    save(root, "responses", "close-original", {"command": {"kind": "close"}, "status": "returned",
        "result": {"closing": True}})
    write_json_snapshot(root / "report.json", {"runner_pid": 101, "phase": "stopped", "host_phase": "stopped",
        "sampler_stopped": True, "finished_at": "2026-12-05", "cleanup_errors": [], "task_plan_run": s.waiting})


@pytest.fixture
def instant(tmp_path, monkeypatch):
    session = InstantSession(tmp_path, tmp_path, recognition_source="agent_current")
    session.session = tmp_path / ("session-" + "a" * 32)
    monkeypatch.setattr(session, "_host_alive", lambda: True)
    try:
        yield session
    finally:
        session.release_attachment()


def test_live_stop_queues_one_original_owner_cancel_and_waits_for_both_terminal_states(stopped_scene, instant):
    s = stopped_scene()
    waiting = instant.stop()
    assert waiting["stop_requested"] is False
    cancel_id = waiting["task_plan_cancel_request_id"]
    assert instant.stop()["task_plan_cancel_request_id"] == cancel_id
    assert not (s.session / "closing.json").exists()
    command = read_json_snapshot(s.session / "commands" / (cancel_id + ".json"))
    assert command == {"kind": "task_plan", "request": {"action": "cancel", "run_id": s.run_id}}
    cancelled = control(s, command["request"], cancel_id)
    assert cancelled["status"] == "cancel_requested" and instant.stop()["stop_requested"] is False
    assert not (s.session / "closing.json").exists()
    assert s.runtime.tick(force=True)["runner_state"] == "cancelled"
    assert inspect(s.session)["commands"][cancel_id]["terminal_status"] == "cancelled"
    assert instant.stop()["stop_requested"] is True
    assert [read_json_snapshot(p)["kind"] for p in _pending_command_paths(s.session, set())] == ["close"]


def test_stop_does_not_overtake_queued_plan_start(instant):
    root = instant.session
    root.mkdir()
    save(root, "commands", "start", {"kind": "task_plan", "request": {"action": "start", "plan": plan(count=1)}})
    assert instant.stop()["stop_requested"] is False
    assert not (root / "closing.json").exists()


@pytest.mark.parametrize("kind", ["partial", "unknown"])
def test_stop_keeps_the_owner_when_the_original_dispatch_is_unresolved(stopped_scene, instant, kind):
    s = stopped_scene(kind=kind)
    stop = instant.stop()
    cancel_id = stop["task_plan_cancel_request_id"]
    command = read_json_snapshot(s.session / "commands" / (cancel_id + ".json"))
    control(s, command["request"], cancel_id)
    assert s.runtime.tick(force=True)["status"] == "cancel_requested"
    waiting = instant.stop()
    assert waiting["stop_requested"] is False and waiting["task_plan_cancel_request_id"] == cancel_id
    assert not (s.session / "closing.json").exists() and not _pending_command_paths(s.session, set())
    _finish_stopped_session(s)
    with pytest.raises(ValueError):
        inspect(s.session)


@pytest.mark.parametrize("sync", [True, False])
def test_client_reads_original_cancel_and_retries_only_stop(stopped_scene, instant, sync):
    from scripts.learning_benchmark_client import LearningBenchmarkClient
    from scripts.session_cleanup import stop_and_wait
    s = stopped_scene()
    receipts = []
    def invoke(tool, arguments):
        if tool == "instant_stop":
            return instant.stop()
        if tool == "instant_result":
            receipts.append(arguments["request_id"])
            return instant.result(receipts[-1])
        assert tool == "instant_status"
        for path in _pending_command_paths(s.session, set()):
            command = read_json_snapshot(path)
            if command["kind"] == "close":
                assert s.runtime.runner.status(s.run_id)["runner_state"] == "cancelled"
                return {"cleanup_verified": True, "host_alive": False, "pending_ids": []}
            assert command["request"]["action"] == "cancel"
            control(s, command["request"], path.stem)
        if receipts:
            assert s.runtime.tick(force=True)["status"] == "cancelled"
        return instant.status()
    if sync:
        state = stop_and_wait(invoke, timeout=5, interval=.001)
    else:
        async def async_invoke(tool, arguments):
            return invoke(tool, arguments)
        client = SimpleNamespace(_invoke=async_invoke, cleanup_timeout=5, poll_interval=.001)
        asyncio.run(LearningBenchmarkClient._stop_and_wait(client))
        state = client._status
    assert len(receipts) == 1 and receipts[0].startswith("stop-cancel-")
    assert state["task_plan_cancel_request_id"] == receipts[0]
    assert state["stop_attempts"] >= 2 and state["cleanup_verified"] is True


@pytest.mark.parametrize("kind", ["partial", "unknown"])
def test_sync_caller_preserves_unresolved_original_dispatch(stopped_scene, instant, kind, monkeypatch):
    from scripts import session_cleanup
    s = stopped_scene(kind=kind)
    receipts = []
    # Advance only the caller clock. The real runner still has to decide if
    # cancellation can settle against the original worker evidence.
    now = 0
    monkeypatch.setattr(session_cleanup, "monotonic", lambda: now)

    def invoke(tool, arguments):
        nonlocal now
        if tool == "instant_stop":
            return instant.stop()
        if tool == "instant_result":
            receipts.append(arguments["request_id"])
            return instant.result(receipts[-1])
        assert tool == "instant_status"
        now += 1
        for path in _pending_command_paths(s.session, set()):
            command = read_json_snapshot(path)
            assert command["request"]["action"] == "cancel"
            control(s, command["request"], path.stem)
        s.runtime.tick(force=True)
        return instant.status()

    with pytest.raises(TimeoutError, match="benchmark_cleanup_not_verified"):
        session_cleanup.stop_and_wait(invoke, timeout=4, interval=.001)
    assert len(receipts) == 1
    assert not (s.session / "closing.json").exists()
    assert s.runtime.runner.status(s.run_id)["status"] == "cancel_requested"


@pytest.mark.parametrize("asynchronous", [False, True])
def test_dead_owner_can_prove_only_zero_dispatch_without_changing_the_plan(stopped_scene, instant, asynchronous):
    from app.execution.session_epoch_admission import SessionEpochAdmission
    from app.runtime_task_ledger import read_session_status
    s = stopped_scene(asynchronous=asynchronous)
    with pytest.raises(ValueError, match="unsettled"):
        inspect(s.session)
    _finish_stopped_session(s)
    before = {p: p.read_bytes() for p in s.session.rglob("*") if p.is_file()}
    preview = SessionEpochAdmission(instant).preview()
    assert read_session_status(instant.root, s.session)["input_catalog_sha256"] == preview["input_proof"]["catalog_sha256"]
    start = preview["input_proof"]["commands"]["start-original"]
    assert start["terminal_status"] == "not_dispatched" and start["action_executed"] is False
    assert s.runtime.backend.status(s.run_id)["status"] == "pending"
    assert before == {p: p.read_bytes() for p in s.session.rglob("*") if p.is_file()}


@pytest.mark.parametrize("damage", ["owner", "runner", "unknown", "partial", "binding", "live", "progress"])
def test_dead_owner_settlement_rejects_incomplete_or_ambiguous_evidence(stopped_scene, damage, monkeypatch):
    s = stopped_scene()
    _finish_stopped_session(s)
    if damage == "live":
        def active(*args, **kwargs):
            raise ValueError("resource_original_process_active")
        monkeypatch.setattr("app.execution.session_resource_recovery._inactive", active)
    elif damage == "owner":
        path = s.session / "report.json"
        write_json_snapshot(path, {**read_json_snapshot(path), "cleanup_errors": ["unverified"]})
    elif damage in {"runner", "binding"}:
        runner = s.runtime.runner._load(s.run_id)
        if damage == "runner":
            runner["ticket"]["dispatch_state"] = "dispatching"
        else:
            runner["wait"]["wait_id"] = "foreign"
        s.runtime.runner._save(runner)
    else:
        worker = read_json_snapshot(s.session / "agent-commands" / (s.eid + ".json"))
        if damage == "progress":
            worker["dispatch_in_progress"] = True
        else:
            worker["action_executed"] = True if damage == "partial" else None
        save(s.session, "agent-commands", s.eid, worker)
    with pytest.raises(ValueError):
        inspect(s.session)
