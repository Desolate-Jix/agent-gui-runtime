"""Refreshing original host pending state never replays input."""
import pytest

from app.core.instant_attachment_transport import InstantAdmissionError
from app.core.json_snapshot import write_json_snapshot
from tests.helpers.run_evidence import attachment, live_session, snapshots


def test_host_pending_refresh_reads_original_status_until_receipt_arrives(tmp_path):
    session, _, pointer, report = live_session(tmp_path)
    instant = attachment(tmp_path, session, pointer)
    command = {"kind": "step", "operation": "execute_recognition_plan", "request": {"goal": "Open original"}}
    write_json_snapshot(session / "commands/original-input-id.json", command)
    before = snapshots(session)
    for _ in range(2):
        state = instant.status()
        assert state["pending_ids"] == ["original-input-id"]
        assert state["task_plan_run"] is None
        assert instant.result("original-input-id")["status"] == "pending"
        assert snapshots(session) == before
    write_json_snapshot(session / "responses/original-input-id.json",
        {"status": "returned", "command": command, "result": {"phase": "returned", "action_executed": True}})
    settled = snapshots(session)
    assert instant.status()["pending_ids"] == []
    assert instant.status()["phase"] == "ready"
    assert snapshots(session) == settled
    assert list((session / "commands").glob("*.json")) == [session / "commands/original-input-id.json"]


@pytest.mark.parametrize("phase", ["starting", "closing", "exited"])
def test_unavailable_host_refresh_is_read_only_and_cannot_admit_new_input(tmp_path, phase):
    session, _, pointer, report = live_session(tmp_path)
    instant = attachment(tmp_path, session, pointer)
    if phase == "starting":
        report["phase"] = "starting"
        write_json_snapshot(session / "report.json", report)
    elif phase == "closing":
        write_json_snapshot(session / "closing.json", {"reason": "explicit close"})
    else:
        instant.host_identity["created"] += 1
    original_report = (session / "report.json").read_bytes()
    before = snapshots(session)
    state = instant.status()
    assert state["pending_ids"] == []
    with pytest.raises(InstantAdmissionError, match="host is not ready|session is closing"):
        instant.submit("new-input", {"kind": "step", "operation": "execute_recognition_plan",
                                     "request": {"goal": "New input"}})
    assert instant.status() == state
    assert snapshots(session) == before
    assert (session / "report.json").read_bytes() == original_report
