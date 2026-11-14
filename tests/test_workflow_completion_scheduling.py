"""异步完成提示只缩短调度等待，真实结算仍使用原持久回执。"""
from threading import Condition
from types import SimpleNamespace

import pytest

from app.core.json_snapshot import read_json_snapshot
from app.vision.agent_command_jobs import AgentCommandError, AgentCommandJobs
from tests.test_task_plan_runner import complete_original, scene


def jobs_hint(session):
    # 不启动 worker、宿主或桌面；仅使用正式的内存完成查询。
    jobs = AgentCommandJobs.__new__(AgentCommandJobs)
    jobs._condition = Condition()
    jobs._root = session / "agent-commands"
    jobs._snapshots = {}
    jobs._jobs = {}
    jobs._active_id = None
    return jobs


def finish(jobs, command_id):
    with jobs._condition:
        jobs._snapshots[command_id] = {"status": "completed"}
        jobs._active_id = None


def scheduled_scene(tmp_path, monkeypatch):
    clock = SimpleNamespace(now=10.0)
    monkeypatch.setattr("app.learning_memory.workflow_runtime.monotonic", lambda: clock.now)
    s = scene(tmp_path, monkeypatch)
    s.runtime.agent_jobs = jobs_hint(tmp_path)
    original = s.first["active_command_id"]
    s.runtime.agent_jobs._snapshots[original] = {"status": "running"}
    s.runtime.agent_jobs._active_id = original
    assert s.runtime.tick()["wait_reason"] == "execution_pending"
    assert s.runtime._next_tick == pytest.approx(10.2)
    return s, clock


@pytest.mark.parametrize("status", ["running", "awaiting_grounding", "awaiting_field_review",
    "awaiting_pre_action_review", "completed", "failed", "cancelled"])
def test_finished_hint_requires_terminal_state_and_released_input_owner(tmp_path, monkeypatch, status):
    jobs = jobs_hint(tmp_path)
    class NoCopy:
        def __deepcopy__(self, memo):
            pytest.fail("completion query must not copy the execution snapshot")
    jobs._snapshots["original"] = {"status": status, "result": NoCopy()}
    monkeypatch.setattr("pathlib.Path.open",
        lambda *a, **kw: pytest.fail("completion query must not read disk"))
    jobs._active_id = "original"
    assert jobs.is_finished("original") is False
    jobs._active_id = None
    assert jobs.is_finished("original") is (status in {"completed", "failed", "cancelled"})
    assert jobs.is_finished("unknown-original") is False
    with pytest.raises(AgentCommandError, match="command_id_invalid"):
        jobs.is_finished("../invalid")


def test_pending_tick_uses_only_memory_and_completion_advances_before_deadline(tmp_path, monkeypatch):
    s, clock = scheduled_scene(tmp_path, monkeypatch)
    clock.now = 10.03
    with monkeypatch.context() as pending:
        pending.setattr("app.learning_memory.workflow_runtime.read_json_snapshot",
            lambda *a, **kw: pytest.fail("pending tick must remain throttled"))
        pending.setattr(s.runtime.runner, "advance",
            lambda *a, **kw: pytest.fail("pending tick must not advance"))
        assert s.runtime.tick() is None

    original = complete_original(s, async_receipt=True)
    finish(s.runtime.agent_jobs, original.command_id)
    clock.now = 10.04
    second = s.runtime.tick()
    assert second["pending"]["step_id"] == "step-1"
    assert second["history"][0]["execution_request_id"] == original.command_id
    assert len(list(tmp_path.glob("commands/*.json"))) == 2
    assert s.runtime._next_tick == pytest.approx(10.24)

    clock.now = 10.05
    assert s.runtime.tick() is None  # 旧命令的完成状态不能唤醒新票据。
    last = complete_original(s, async_receipt=True)
    finish(s.runtime.agent_jobs, last.command_id)
    clock.now = 10.06
    final = s.runtime.tick()
    assert final["runner_state"] == "completed"
    assert [row["execution_request_id"] for row in final["history"]] == [original.command_id, last.command_id]
    assert len(list(tmp_path.glob("commands/*.json"))) == 2


def test_finished_hint_without_receipt_is_consumed_once_and_never_replays(tmp_path, monkeypatch):
    s, clock = scheduled_scene(tmp_path, monkeypatch)
    original = s.first["active_command_id"]
    finish(s.runtime.agent_jobs, original)
    clock.now = 10.03
    waiting = s.runtime.tick()
    assert waiting["wait_reason"] == "execution_pending"
    assert waiting["active_command_id"] == original
    for instant in (10.04, 10.06, 10.1, 10.22):
        clock.now = instant
        assert s.runtime.tick() is None
    clock.now = 10.24
    assert s.runtime.tick()["active_command_id"] == original
    clock.now = 10.25
    assert s.runtime.tick() is None
    assert len(list(tmp_path.glob("commands/*.json"))) == 1


def test_finished_hint_does_not_bypass_unknown_original_settlement(tmp_path, monkeypatch):
    s, clock = scheduled_scene(tmp_path, monkeypatch)
    original = complete_original(s, status="unknown")
    finish(s.runtime.agent_jobs, original.command_id)
    clock.now = 10.03
    unknown = s.runtime.tick()
    assert unknown["wait_reason"] == "verification_required"
    assert unknown["active_command_id"] == original.command_id
    assert unknown["history"] == []
    assert s.runtime.tick() is None
    assert len(list(tmp_path.glob("commands/*.json"))) == 1


def test_finished_hint_after_cancel_settles_only_original_without_next_input(tmp_path, monkeypatch):
    s, clock = scheduled_scene(tmp_path, monkeypatch)
    original = complete_original(s, async_receipt=True)
    finish(s.runtime.agent_jobs, original.command_id)
    cancelling = s.runtime.control({"action": "cancel", "run_id": s.run_id}, "cancel-original")
    assert cancelling["status"] == "cancel_requested"
    clock.now = 10.03
    final = s.runtime.tick()
    assert final["runner_state"] == "cancelled"
    assert final["pending"] is None
    assert [row["execution_request_id"] for row in final["history"]] == [original.command_id]
    assert final["history"][0]["action_executed"] is True
    assert read_json_snapshot(tmp_path / "responses" / (original.command_id + ".json")) == original.receipt
    assert len(list(tmp_path.glob("commands/*.json"))) == 1
