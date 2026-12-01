"""Host control/tick/cleanup helpers with offline owners and hooks only."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from scripts.run_local_step_session import (
    admit_session_control, close_recording_retaining_owner, recording_session_idle, tick_function_recording,
)
from tests.test_function_memory_recording_runtime import runtime, start, receipt
from tests.test_recorded_click import setup_adapter, intent


def execution(state=None, *, present=True):
    calls = []
    runner = SimpleNamespace(_active_run=lambda: "prior" if state is not None else None,
        _load=lambda _identity: {"runner_state": state} if present else None)
    return SimpleNamespace(runner=runner, admit=lambda identity, command: calls.append((identity, deepcopy(command))), calls=calls)


@pytest.mark.parametrize("blocker", ["target", "coordinator", "agent", "workflow", "plan", "unknown_plan"])
def test_recording_start_requires_real_idle_execution_ownership(blocker):
    co = SimpleNamespace(_busy=blocker == "coordinator", _phase="idle")
    jobs = SimpleNamespace(active=blocker == "agent")
    workflow = execution("waiting" if blocker == "workflow" else None)
    plan = execution("waiting" if blocker in {"plan", "unknown_plan"} else None,
                     present=blocker != "unknown_plan")
    assert recording_session_idle(co, workflow, plan, jobs, None if blocker == "target" else {"handle": 7}) is False


@pytest.mark.parametrize("terminal", [None, "completed", "failed", "cancelled"])
def test_terminal_old_execution_does_not_claim_the_new_recording_owner(terminal):
    co = SimpleNamespace(_busy=False, _phase="idle")
    assert recording_session_idle(co, execution(terminal), execution(terminal), None, {"handle": 7}) is True


def test_host_admission_uses_recording_gate_before_existing_dispatch_and_keeps_controls(tmp_path, setup_adapter):
    engine, hooks, gates, clock, capture, controller = runtime(tmp_path, setup_adapter)
    start(engine)
    workflow, plan = execution(), execution()
    with pytest.raises(ValueError, match="recording_owns_input"):
        admit_session_control("select", {"kind": "select", "handle": 7, "process_id": 11},
            workflow_runtime=workflow, task_plan_runtime=plan, agent_jobs=None, recording_runtime=engine)
    assert workflow.calls == plan.calls == [] and not controller.calls
    for command in ({"kind": "function_recording", "request": {"action": "stop"}},
                    {"kind": "task_plan", "request": {"action": "cancel", "run_id": "old"}},
                    {"kind": "agent_command_cancel", "request": {"command_id": "old"}}):
        admit_session_control("control", command, workflow_runtime=workflow, task_plan_runtime=plan,
            agent_jobs=None, recording_runtime=engine)
    assert len(workflow.calls) == len(plan.calls) == 3
    engine.close()


def test_host_tick_publishes_original_manual_event_once_not_a_successful_trial(tmp_path, setup_adapter):
    engine, hooks, gates, clock, capture, controller = runtime(tmp_path, setup_adapter)
    start(engine)
    report = {}
    assert engine.offer_intent(intent(clock))
    assert tick_function_recording(report, engine) is not None
    assert len(controller.calls) == 1
    assert report["function_recording"]["events"][0]["action_executed"] is True
    assert report["function_recording"]["trial_passed"] is False
    assert receipt(tmp_path)["before"]["application"] == {"executable_name": "records.exe"}
    assert tick_function_recording(report, engine) is None and len(controller.calls) == 1
    engine.close()


def test_hook_cleanup_failure_retains_host_until_explicit_cleanup_retry(tmp_path, setup_adapter):
    engine, hooks, gates, clock, capture, controller = runtime(tmp_path, setup_adapter)
    start(engine)
    hooks[0].fail_close = True
    report, snapshots, token, waits = {"finished_at": "must-not-survive"}, [], [None], []
    def wait(amount):
        waits.append(amount)
        assert report["phase"] == "cleanup_pending" and "finished_at" not in report
        assert report["function_recording"]["hook_cleanup_verified"] is False
        assert report["function_recording"]["owns_input"] is True
        hooks[0].fail_close = False
        token[0] = "explicit-retry"
    close_recording_retaining_owner(engine, report, lambda: snapshots.append(deepcopy(report)), lambda: token[0], wait=wait)
    assert waits == [.25] and snapshots[0]["phase"] == "cleanup_pending"
    assert report["cleanup_errors"] == [] and report["function_recording"]["hook_cleanup_verified"] is True
    assert not controller.calls


def test_host_tick_error_is_diagnostic_and_never_becomes_zero_input_success():
    interrupted = []
    def tick(): raise OSError("receipt unavailable after possible input")
    engine = SimpleNamespace(tick=tick, interrupt=interrupted.append,
        status=lambda: {"events": [{"action_executed": None}], "owns_input": True})
    report = {}
    tick_function_recording(report, engine)
    assert interrupted == ["recording_tick_failed"]
    assert report["function_recording"]["events"][0]["action_executed"] is None
    assert report["function_recording_error"]["automatic_retry_allowed"] is False
