"""宿主报告只在运行时确实成功推进后清理旧错误。"""
from copy import deepcopy

import pytest


class Runtime:
    def __init__(self, result=None, error=None):
        self.result = result
        self.error = error
        self.calls = []

    def control(self, request, request_id, *, before_control=None):
        if before_control is not None:
            before_control()
        self.calls.append((request, request_id))
        if self.error is not None:
            raise self.error
        return deepcopy(self.result)


def _report():
    return {"task_plan_run": {"runner_state": "waiting"},
            "task_plan_runtime_error": {"error_type": "DesktopReviewError", "message": "old lock error"}}


@pytest.mark.parametrize("action", ["start", "continue"])
def test_successful_control_clears_stale_error_and_updates_run(action):
    from scripts.run_local_step_session import record_task_plan_control
    report = _report()
    runtime = Runtime({"runner_state": "completed", "run_id": "trial-current"})
    result = record_task_plan_control(report, runtime, {"action": action}, "control-original")
    assert result == {"runner_state": "completed", "run_id": "trial-current"}
    assert report["task_plan_run"] == result
    assert "task_plan_runtime_error" not in report
    assert runtime.calls == [({"action": action}, "control-original")]


@pytest.mark.parametrize("action", ["status", "cancel", "review", "observe", "recover", "resume_pre_dispatch"])
def test_read_or_nonprogress_control_preserves_prior_error(action):
    from scripts.run_local_step_session import record_task_plan_control
    report = _report()
    error = deepcopy(report["task_plan_runtime_error"])
    runtime = Runtime({"runner_state": "waiting", "run_id": "trial-current"})
    record_task_plan_control(report, runtime, {"action": action}, "control-original")
    assert report["task_plan_runtime_error"] == error


def test_failed_control_does_not_clear_error_or_replace_run():
    from scripts.run_local_step_session import record_task_plan_control
    report = _report()
    original = deepcopy(report)
    runtime = Runtime(error=ValueError("control failed"))
    with pytest.raises(ValueError, match="control failed"):
        record_task_plan_control(report, runtime, {"action": "continue"}, "control-original")
    assert report == original


def test_successful_tick_snapshot_clears_stale_error():
    from scripts.run_local_step_session import record_task_plan_snapshot
    report = _report()
    snapshot = {"runner_state": "completed", "run_id": "trial-current"}
    record_task_plan_snapshot(report, snapshot, clear_error=True)
    assert report["task_plan_run"] == snapshot
    assert "task_plan_runtime_error" not in report


def test_admission_failure_keeps_report_and_never_runs_control():
    from scripts.run_local_step_session import record_task_plan_control
    report = _report()
    original = deepcopy(report)
    runtime = Runtime({"runner_state": "running", "run_id": "current"})
    def reject():
        raise ValueError("another_command_still_active")
    with pytest.raises(ValueError, match="another_command_still_active"):
        record_task_plan_control(report, runtime, {"action": "start"}, "original",
                                 before_control=reject)
    assert report == original
    assert runtime.calls == []


def test_report_snapshot_does_not_alias_mutable_runtime_result():
    from scripts.run_local_step_session import record_task_plan_control
    report = _report()
    runtime = Runtime({"runner_state": "running", "history": [{"action_executed": True}]})
    result = record_task_plan_control(report, runtime, {"action": "start"}, "original")
    result["history"][0]["action_executed"] = False
    assert report["task_plan_run"]["history"][0]["action_executed"] is True


def test_runtime_control_uses_original_admission_callback_and_id(tmp_path, monkeypatch):
    from scripts.run_local_step_session import record_task_plan_control
    from tests.test_task_plan_runner import scene
    # Real control-receipt wrapper with a fake coordinator, no input owner.
    runtime = scene(tmp_path, monkeypatch).runtime
    events = []
    def reject():
        events.append("admission")
        raise ValueError("original_control_rejected")
    report = _report()
    original = deepcopy(report)
    with pytest.raises(ValueError, match="original_control_rejected"):
        record_task_plan_control(report, runtime, {"action": "status", "run_id": "original"},
                                 "control-original", before_control=reject)
    assert events == ["admission"]
    assert report == original
    assert runtime._control_receipt is None
