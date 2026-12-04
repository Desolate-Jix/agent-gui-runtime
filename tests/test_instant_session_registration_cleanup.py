"""Parent settlement before forgetting an exited Windows launcher/runner pair."""
from pathlib import Path

import pytest

from app.instant_mcp import InstantSession, InstantStartError, write_json
from app import runtime_task_ledger as ledger
from tests.test_runtime_task_ledger import command, evidence_bytes, save, scene


class ExitedLauncher:
    def poll(self):
        return 0

    def wait(self, timeout=None):
        return 0


def _manager(scene, monkeypatch, reconnect=False):
    pointer = scene.session.parent / "latest-session.json"
    write_json(pointer, {"name": scene.session.name, "host_identity": scene.journal["host_identity"],
                         "recognition_source": "agent_current", "delegate_profile": None, "api_profile": None})
    manager = InstantSession(scene.root, scene.session.parent, allow_local_input=True,
                             recognition_source="agent_current", inherit_decision_profile=False)
    if not reconnect:
        manager.session = scene.session
        manager.process = ExitedLauncher()
        manager.host_identity = scene.journal["host_identity"]
    launched = []
    def launch(config):
        launched.append({"previous_entry_exists": ledger._entry(scene.root, scene.session).exists(),
                         "session": manager.session, "process": manager.process})
        return {"phase": "ready", "input_executed": False}
    monkeypatch.setattr(manager, "_launch_session", launch)
    monkeypatch.setattr(manager, "_live_submit", lambda *_: pytest.fail("restart replayed input"))
    return manager, launched, pointer


@pytest.mark.parametrize("reconnect", [False, True])
def test_parent_clears_verified_old_epoch_after_outer_launcher_exits(scene, monkeypatch, reconnect):
    scene.journal["host_identity"] = {"pid": 999992, "created": 123.0}
    save(scene.session / "session-resources.json", scene.journal)
    command(scene)
    ledger.register(scene.root, scene.session)
    entry = ledger._entry(scene.root, scene.session)
    # The inner runner's finally cannot clear while its Windows venv launcher
    # remains alive. Its registration must survive until the parent observes exit.
    scene.processes[999992] = 123.0
    with pytest.raises(ledger.RuntimeTaskLedgerError):
        ledger.clear(scene.root, scene.session)
    assert entry.is_file()
    scene.processes.pop(999992)
    before = evidence_bytes(scene)
    manager, launched, pointer = _manager(scene, monkeypatch, reconnect)
    pointer_raw = pointer.read_bytes()
    try:
        assert manager.status()["cleanup_verified"] is True if not reconnect else manager.session is None
        assert manager.start(new_session=True) == {"phase": "ready", "input_executed": False}
        assert launched == [{"previous_entry_exists": False, "session": None, "process": None}]
        assert not entry.exists()
        assert evidence_bytes(scene) == before and pointer.read_bytes() == pointer_raw
    finally:
        manager.close()


def test_unregistered_legacy_restart_does_not_create_or_claim_settlement(scene, monkeypatch):
    manager, launched, _ = _manager(scene, monkeypatch)
    try:
        proof = ledger.clear_registered(scene.root, scene.session)
        assert proof == {"cleared": False, "evidence": "not_registered", "session_path": str(scene.session)}
        assert "settled" not in proof and not ledger.registry_directory(scene.root).exists()
        assert manager.start(new_session=True)["input_executed"] is False
        assert len(launched) == 1
        assert not ledger.registry_directory(scene.root).exists()
    finally:
        manager.close()


@pytest.mark.parametrize("failure", ["unreadable_registration", "unknown_input", "missing_resources", "live_runner", "foreign_registration"])
def test_restart_never_forgets_registration_or_launches_on_unsettled_evidence(scene, monkeypatch, failure):
    original_command = command(scene)
    ledger.register(scene.root, scene.session)
    entry = ledger._entry(scene.root, scene.session)
    if failure == "unknown_input":
        save(scene.session / "responses/input.json", {"command": original_command, "status": "failed",
                                                       "result": {"phase": "result_unknown"}})
    elif failure == "missing_resources":
        (scene.session / "session-resources.json").unlink()
    elif failure == "live_runner":
        scene.processes[scene.journal["runner_identity"]["pid"]] = 123.0
    elif failure == "foreign_registration":
        value, _ = ledger._read(entry)
        value["installation_root"] = str(scene.root / "other")
        save(entry, value)
    manager, launched, pointer = _manager(scene, monkeypatch)
    before, registered, pointer_raw = evidence_bytes(scene), entry.read_bytes(), pointer.read_bytes()
    old_process, old_identity = manager.process, manager.host_identity
    read_bytes = Path.read_bytes
    if failure == "unreadable_registration":
        def denied(path):
            if path == entry:
                raise PermissionError("fixture exact registration is unreadable")
            return read_bytes(path)
        monkeypatch.setattr(Path, "read_bytes", denied)
    try:
        assert manager.status()["cleanup_verified"] is True and manager.status()["pending_ids"] == []
        for _ in range(2):
            with pytest.raises(InstantStartError) as caught:
                manager.start(new_session=True)
            assert caught.value.code == "previous_session_not_settled"
            assert manager.session == scene.session and manager.process is old_process
            assert manager.host_identity == old_identity
            assert launched == []
            assert read_bytes(entry) == registered and pointer.read_bytes() == pointer_raw
            assert evidence_bytes(scene) == before
    finally:
        manager.close()
