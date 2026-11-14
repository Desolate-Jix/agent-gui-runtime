"""原回执发布失败与 Main 续接故障均只结算原调用，不重放桌面输入。"""
import builtins
from copy import deepcopy
from types import SimpleNamespace

from PIL import ImageDraw
import pytest

from app.core.json_snapshot import read_json_snapshot
import app.vision.agent_command_jobs as module
from tests.test_pre_action_main_review import scene, timed_scene, live_job, wait, approve


def test_healthy_capture_does_not_import_native_diagnostics(monkeypatch):
    original_import = builtins.__import__
    native = {"app.core.screenshot", "app.execution.local_direct_step"}
    def guarded(name, *args, **kwargs):
        if name in native:
            pytest.fail("healthy fake capture imported native/UIA diagnostics")
        return original_import(name, *args, **kwargs)
    monkeypatch.setattr(builtins, "__import__", guarded)
    capture = {"synthetic": True}
    proxy = module._CoordinatorProxy(SimpleNamespace(manager=SimpleNamespace(capture_current=lambda: capture)))
    assert proxy._capture_before_grounding({"goal": "Synthetic"}) is capture


@pytest.mark.parametrize("claim_state", ["claimed", "verified_zero", "unverified_zero"])
@pytest.mark.parametrize("fault", ["receipt", "handoff"])
def test_resumed_main_publication_failure_keeps_original_receipts_and_input_fact(live_job, monkeypatch, claim_state, fault):
    s = live_job
    claimed = claim_state == "claimed"
    reviewed = approve(s)
    original_zero = deepcopy(s.paused["last_execution"]["receipt"])
    resumed = []
    execute = s.co.execute_local_step
    def observed(**kwargs):
        receipt = execute(**kwargs)
        if claim_state == "unverified_zero":
            receipt.pop("contract_version")
        resumed.append(deepcopy(receipt))
        return receipt
    monkeypatch.setattr(s.co, "execute_local_step", observed)
    if not claimed:
        s.damage = lambda current, kwargs: ImageDraw.Draw(current.im).rectangle((30, 40, 100, 70), fill="red")
    failed = []
    command_path = s.root / "agent-commands" / (s.command_id + ".json")
    if fault == "receipt":
        write = module.write_json_snapshot
        def publish(path, value):
            if path == command_path and len(value.get("local_invocations", [])) == 2 and not failed:
                failed.append(True)
                raise OSError("resumed_receipt_publication_failed")
            return write(path, value)
        monkeypatch.setattr(module, "write_json_snapshot", publish)
    else:
        finish = s.store.finish_execution
        def publish(*args, **kwargs):
            if not failed:
                failed.append(True)
                raise OSError("resumed_handoff_publication_failed")
            return finish(*args, **kwargs)
        monkeypatch.setattr(s.store, "finish_execution", publish)
    continuation = reviewed["caller_controls"]["continue"]["request"]
    s.runtime.control(continuation, "continue-with-publication-fault")
    done = wait(s, "failed")
    assert failed == [True] and len(resumed) == 1
    assert s.targets[0].input_claimed is claimed
    assert done["action_executed"] is claimed
    assert done["dispatch_in_progress"] is False
    assert done["dispatch_attempts"][-1]["status"] == "returned"
    assert len(done["local_invocations"]) == 2
    assert done["error"]["code"] == "resumed_" + fault + "_publication_failed"
    assert done["automatic_retry_allowed"] is False
    if claimed:
        assert s.clicks == [(65, 55)]
        assert done["last_execution"]["receipt"] == resumed[0]
        assert done["pre_action_resolution"]["status"] == "dispatched"
    else:
        assert s.clicks == []
        if claim_state == "unverified_zero":
            assert done["last_execution"]["receipt"] == original_zero
            assert done["pre_action_resume_receipt"] == resumed[0]
        else:
            assert done["last_execution"]["receipt"] == resumed[0]
        assert done["pre_action_resolution"]["status"] == "stopped_before_input"
    assert read_json_snapshot(command_path) == done
    with pytest.raises(module.AgentCommandError, match="not_awaiting"):
        s.jobs.resume(s.command_id, "original-grounding-request", "do-not-repeat")
    assert len(s.targets) == 2
