"""Authenticated SDK calls and real queue files, with no desktop process or sockets."""
from concurrent.futures import ThreadPoolExecutor
import secrets
from subprocess import TimeoutExpired
from threading import Event
from types import SimpleNamespace

import pytest
from starlette.testclient import TestClient

from app.core.instant_command_queue import command_queue_lock
from app.core.json_snapshot import read_json_snapshot as read, write_json_snapshot as write
from app.execution.session_resources import SessionResourceJournal
from app.function_memory.studio_mcp import create_studio_mcp_app
from app.instant_mcp import InstantSession
from app.instant_mcp_http import create_instant_http_app
from tests.test_instant_mcp_http_initial_lifecycle import _call, _headers, _initialize, _tool_value


@pytest.fixture
def shared(tmp_path, monkeypatch, request):
    root, data = tmp_path / "runtime", tmp_path / "data"
    root.mkdir()
    origin = "http://127.0.0.1:8123"
    token = secrets.token_urlsafe(32)
    monkeypatch.setenv("AGENT_GUI_MCP_TOKEN", token)
    session = InstantSession(root, data, allow_local_input=True, recognition_source="agent_current",
                             inherit_decision_profile=False)
    process = SimpleNamespace(alive=True, pid=1001)
    process.poll = lambda: None if process.alive else 0
    state = SimpleNamespace(session=session, process=process)

    def launch(config):
        session.session = directory = data / ("session-" + "a" * 32)
        for folder in ("commands", "responses"):
            (directory / folder).mkdir(parents=True)
        session.host_identity = {"pid": process.pid, "created": 100.0}
        session.process = process
        SessionResourceJournal(directory, recognition_source=config.source, host_identity=session.host_identity,
            runner_identity={"pid": 1002, "create_time_ns": 100_000_000_000}).mark_ready()
        write(directory / "report.json", {"phase": "ready", "runner_pid": 1002, "completed_commands": [],
            "function_recording": {"state": "idle", "owns_input": False, "hook_cleanup_verified": True,
                "hook_start_attempted": False, "settlement_pending": False, "processing": False, "queue_size": 0}})
        write(data / "latest-session.json", {"name": directory.name, "host_identity": session.host_identity,
                                              "recognition_source": config.source})
        return session.status()

    def reply(key, **fields):
        directory = session.session
        command = read(directory / "commands" / (key + ".json"))
        write(directory / "responses" / (key + ".json"), {"status": "returned", "command": command, **fields})
        report = read(directory / "report.json")
        report["completed_commands"].append({"name": key + ".json", "status": "returned"})
        write(directory / "report.json", report)

    def finish(timeout):
        directory = session.session
        key = read(directory / "closing.json")["request_id"]
        assert read(directory / "commands" / (key + ".json")) == {"kind": "close"}
        reply(key, result={"closing": True})
        report = read(directory / "report.json")
        report.update(phase="stopped", host_phase="stopped", finished_at="done", cleanup_errors=[], sampler_stopped=True)
        write(directory / "report.json", report)
        process.alive = False

    state.reply, process.wait = reply, finish
    monkeypatch.setattr(session, "_launch_session", launch)
    monkeypatch.setattr("app.instant_mcp.subprocess.Popen", lambda *a, **kw: pytest.fail("unexpected process"))
    plain = getattr(request, "param", "") == "plain"
    app = (create_instant_http_app(session) if plain else
           create_studio_mcp_app(session, root=root, data_root=data, origin=origin))
    state.http = app if plain else app.mcp_app
    with TestClient(app, base_url=origin, client=("127.0.0.1", 51500)) as client:
        state.owner = _initialize(client, token)
        state.call = lambda name, **kw: _tool_value(_call(client, token, state.owner, name, kw))
        state.delete = lambda: client.delete("/mcp", headers=_headers(token, state.owner))
        state.reconnect = lambda: _initialize(client, token, request_id=20)
        try:
            yield state
        finally:
            process.alive = False
            process.wait = lambda timeout: 0


def observed(s, *, consume=True):
    assert s.call("instant_start")["host_alive"]
    s.call("instant_submit", request_id="inventory", command={"kind": "discover"})
    s.reply("inventory", result={"contract_version": "native_application_discovery_v1", "apps": [], "running_windows": []})
    if consume:
        assert s.call("instant_result", request_id="inventory")["operation_succeeded"]
    return s.session.session


def test_shared_cold_owner_does_not_start_or_issue_close(shared):
    assert shared.delete().status_code == 200
    assert shared.session.session is None and not shared.session.data_root.exists()
    assert shared.reconnect() != shared.owner


def test_explicit_shared_delete_finishes_only_original_observations(shared):
    s = shared
    directory = observed(s)
    window = {"handle": 7, "process_id": 8}
    for kind in ("desktop_capture", "select", "capture"):
        s.call("instant_submit", request_id=kind, command={"kind": kind, **(window if kind == "select" else {})})
        fields = {"observation": {"capture_id": kind, "sha256": "c" * 64, "window_identity": window}}
        if kind != "capture":
            fields["result"] = {"status": "focused", "window": window}
            if kind == "desktop_capture":
                fields["result"]["binding_mode"] = "automatic_desktop_host"
        s.reply(kind, **fields)
        s.call("instant_result", request_id=kind)
    before = {p: p.read_bytes() for d in ("commands", "responses") for p in (directory / d).glob("*.json")}
    assert s.delete().status_code == 200 and s.http._owner is None
    assert s.session.status()["cleanup_verified"] is True
    assert all(p.read_bytes() == data for p, data in before.items())
    assert s.delete().status_code == 409 and s.reconnect() != s.owner
    assert len(list((directory / "commands").glob("close-*.json"))) == 1


@pytest.mark.parametrize("case", ["unread", "pending", "studio", "changed", "missing", "orphan", "input",
    "unbound", "forged", "pointer", "worker", "recording", "plan", "prepared", "identity", "report",
    "outside_start", "queue_busy"])
def test_shared_delete_rejects_unsettled_or_foreign_evidence(shared, case):
    s = shared
    if case == "outside_start":
        s.session.start()
    root = observed(s, consume=case not in {"unread", "forged"})
    path = root / "responses/inventory.json"
    if case == "pending": s.call("instant_submit", request_id="pending", command={"kind": "capture"})
    if case == "studio":
        s.session.submit("studio", {"kind": "discover"})
        s.reply("studio", result=read(path)["result"])
    if case == "changed": write(path, {**read(path), "result": {**read(path)["result"], "apps": ["changed"]}})
    if case == "unbound": write(path, {**read(path), "command": {"kind": "capture"}})
    if case == "forged":
        write(path, {"command": {"kind": "discover"}, "status": "returned"})
        s.call("instant_result", request_id="inventory")
    if case == "pointer": write(root.parent / "latest-session.json", {"name": "session-other"})
    if case == "missing": path.unlink()
    if case == "orphan": write(root / "responses/orphan.json", read(path))
    if case == "input":
        s.call("instant_submit", request_id="key", command={"kind": "step", "operation": "press_key",
                                                            "request": {"key": "Enter", "x": 2, "y": 3}})
        s.reply("key", result={"action_executed": True})
    if case in ("worker", "plan", "prepared"):
        folder = {"worker": "agent-commands", "plan": "task-plans", "prepared": "function-invocations"}[case]
        (root / folder).mkdir()
        write(root / folder / "active.json", {})
    if case == "identity": s.session.host_identity["created"] += 1
    if case in ("report", "recording"):
        report = read(root / "report.json")
        if case == "recording": report["function_recording"]["owns_input"] = True
        else: report["completed_commands"] = []
        write(root / "report.json", report)
    before = {p: p.read_bytes() for p in root.rglob("*.json")}
    if case == "queue_busy":
        with command_queue_lock(root):
            assert s.delete().status_code == 409
    else:
        assert s.delete().status_code == 409
    assert s.http._owner == s.owner and s.process.alive
    assert before == {p: p.read_bytes() for p in root.rglob("*.json")}


@pytest.mark.parametrize("shared", ["plain"], indirect=True)
def test_non_studio_transport_still_requires_explicit_stop(shared):
    root = observed(shared)
    assert shared.delete().status_code == 409 and not (root / "closing.json").exists()


def test_timeout_never_requests_a_second_close_or_cleanup_retry(shared):
    root = observed(shared)
    finish = shared.process.wait
    def timeout(timeout):
        raise TimeoutExpired("synthetic", timeout)
    shared.process.wait = timeout
    assert shared.delete().status_code == shared.delete().status_code == 409
    assert shared.http._owner == shared.owner and not (root / "cleanup-retry.json").exists()
    assert len(list((root / "commands").glob("close-*.json"))) == 1
    finish(1)
    assert shared.delete().status_code == 200


@pytest.mark.parametrize("damage", ["unknown", "cleanup_error", "missing_receipt"])
def test_failed_or_uncertain_cleanup_retains_owner_across_delete_retries(shared, damage):
    root = observed(shared)
    finish = shared.process.wait
    def damaged(timeout):
        finish(timeout)
        key = read(root / "closing.json")["request_id"]
        if damage == "unknown": write(root / "responses" / (key + ".json"), {"status": "returned"})
        if damage == "missing_receipt": (root / "responses" / (key + ".json")).unlink()
        if damage == "cleanup_error":
            write(root / "report.json", {**read(root / "report.json"), "cleanup_errors": ["unresolved"]})
    shared.process.wait = damaged
    assert shared.delete().status_code == shared.delete().status_code == 409
    assert shared.http._owner == shared.owner
    assert len(list((root / "commands").glob("close-*.json"))) == 1


def test_concurrent_delete_cannot_double_close(shared):
    root = observed(shared)
    entered, release = Event(), Event()
    finish = shared.process.wait
    def blocked(timeout):
        entered.set()
        assert release.wait(3)
        finish(timeout)
    shared.process.wait = blocked
    with ThreadPoolExecutor(max_workers=1) as pool:
        deleting = pool.submit(shared.delete)
        try:
            assert entered.wait(2)
            assert shared.delete().json()["error"]["code"] == "owner_transition_pending"
        finally:
            release.set()
        assert deleting.result(timeout=4).status_code == 200
    assert len(list((root / "commands").glob("close-*.json"))) == 1
