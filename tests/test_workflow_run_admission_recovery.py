"""Rejected queue admission preserves the prepared task until explicit submission."""
from copy import deepcopy

import pytest

from app.core.instant_attachment_transport import InstantAdmissionError
from app.core.json_snapshot import read_json_snapshot, write_json_snapshot
from tests.helpers.run_evidence import attachment, live_session, query_plan, snapshots, task_runtime


@pytest.mark.parametrize("read_only", [False, True])
@pytest.mark.parametrize("reason", ["command_pending", "host_not_ready"])
def test_unsubmitted_prepared_plan_requires_explicit_admission_with_original_inputs(tmp_path, read_only, reason):
    session, _, pointer, report = live_session(tmp_path)
    instant = attachment(tmp_path, session, pointer)
    source = query_plan(read_only=read_only)
    command = {"kind": "task_plan", "request": {"action": "start", "plan": deepcopy(source)}}
    if reason == "command_pending":
        write_json_snapshot(session / "commands/other-command.json", {"kind": "capture"})
    else:
        report["phase"] = "starting"
        write_json_snapshot(session / "report.json", report)
    before = snapshots(session)
    with pytest.raises(InstantAdmissionError) as rejected:
        instant.submit("unsubmitted-start", command)
    assert rejected.value.code == reason
    assert snapshots(session) == before
    assert not (session / "commands/unsubmitted-start.json").exists()
    assert not list(session.glob("task-plans/trial-*.json"))
    if reason == "command_pending":
        write_json_snapshot(session / "responses/other-command.json",
            {"status": "returned", "command": {"kind": "capture"}, "result": {}})
    else:
        report["phase"] = "ready"
        write_json_snapshot(session / "report.json", report)
    recovered = snapshots(session)
    for _ in range(2):
        assert instant.status()["pending_ids"] == []
    assert snapshots(session) == recovered
    assert not list(session.glob("task-plans/trial-*.json"))
    source["inputs"]["query"] = "another task's query"
    assert instant.submit("explicit-start", command)["status"] == "pending"
    assert read_json_snapshot(session / "commands/explicit-start.json") == command
    runtime = task_runtime(session)
    started = runtime.control(command["request"], "explicit-start")
    command["request"]["plan"]["inputs"]["query"] = "edited after admission"
    state = runtime.backend.status(started["run_id"])
    assert state["inputs"] == {"query": "original query"}
    if not read_only:
        assert state["pending"]["suggested_command"]["request"]["text"] == "original query"
    before_poll = snapshots(session)
    assert instant.result("explicit-start")["status"] == "pending"
    assert snapshots(session) == before_poll
    other = task_runtime(session, owner="another-owner")
    assert other.control({"action": "status", "run_id": started["run_id"]},
        "other-owner-status")["inputs"] == {"query": "original query"}
    with pytest.raises(ValueError, match="owner_mismatch"):
        other.control({"action": "continue", "run_id": started["run_id"],
            "wait_id": started["wait"]["wait_id"]}, "other-owner-continue")
    assert snapshots(session) == before_poll
    assert len(list(session.glob("task-plans/trial-*.json"))) == 1
    assert len([path for path in (session / "commands").glob("*.json")
                if read_json_snapshot(path).get("kind") == "task_plan"]) == 1
