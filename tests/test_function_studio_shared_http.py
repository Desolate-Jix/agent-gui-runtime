"""Real UI/native MCP transports share one harmless, non-desktop session."""
from copy import deepcopy
import base64
import json
from pathlib import Path
import re
import secrets
import socket

import pytest
from starlette.testclient import TestClient

from app.function_memory.studio_mcp import create_studio_mcp_app
from tests.test_function_memory_authoring import original
from tests.test_function_memory_demonstration import demonstration
from tests.test_function_memory_image_editor import _save_original
from tests.test_function_studio_retake import RetakeSession
from tests.test_instant_mcp_http import HarmlessSession, call, headers, initialize


ORIGIN = "http://127.0.0.1:8123"


class SharedSession(HarmlessSession):
    allow_local_input = True

    def __init__(self, data_root, session_dir=None):
        super().__init__(data_root)
        self.session = session_dir or data_root
        self.start_calls = 0
        self.state.update(phase="not_started")

    def start(self, new_session=False):
        self.start_calls += 1
        self.state.update(phase="ready", host_alive=True,
            target={"handle": 11, "process_id": 22, "process_create_time": 33.0})
        return self.status()

    def status(self):
        return deepcopy(self.state)

    def submit(self, request_id, command):
        assert request_id not in self.submissions, "No retries are expected"
        self.submissions[request_id] = deepcopy(command)
        if command["kind"] == "task_plan" and command["request"]["action"] == "start":
            run = {"run_id": "shared-original-run", "status": "running", "history": []}
            self.state["task_plan_run"] = run
            return {"request_id": request_id, "status": "returned", "result": run}
        return {"request_id": request_id, "status": "pending"}


def value(response):
    assert response.status_code == 200, response.text
    result = response.json()["result"]
    assert not result.get("isError"), result
    return result.get("structuredContent") or json.loads(result["content"][0]["text"])


def ui_headers(client):
    page = client.get("/")
    assert page.status_code == 200
    token = re.search(r'name="studio-token" content="([^"]+)"', page.text).group(1)
    return {"X-Studio-Token": token, "Origin": ORIGIN}


@pytest.fixture
def shared(tmp_path, monkeypatch):
    token = secrets.token_urlsafe(32)
    monkeypatch.setenv("SHARED_HTTP_TEST_TOKEN", token)
    session = SharedSession(tmp_path)
    app = create_studio_mcp_app(session, root=tmp_path, data_root=tmp_path,
        origin=ORIGIN, token_env="SHARED_HTTP_TEST_TOKEN")
    assert app.studio.session is session
    with TestClient(app, base_url=ORIGIN, client=("127.0.0.1", 51000)) as client:
        yield app, client, session, token
    assert session.closed == 1
    app.close()
    assert session.closed == 1


def test_ui_waits_for_original_mcp_start_and_ui_close_does_not_close_host(shared):
    app, client, session, token = shared
    ui = ui_headers(client)
    state = client.get("/api/state", headers=ui).json()
    assert state["session"]["shared_session"] is True
    assert "connect" not in state["actions"]
    assert session.start_calls == session.closed == 0
    assert client.post("/api/actions", headers=ui,
        json={"action": "connect", "allow_actions": True}).status_code == 409
    owner = initialize(client, token)
    assert value(call(client, token, owner, "instant_start"))["host_alive"] is True
    assert session.start_calls == 1
    assert client.get("/api/state", headers=ui).json()["session"]["status"] == "ready"
    app.studio.close()
    assert session.closed == session.stop_calls == 0
    assert value(call(client, token, owner, "instant_status"))["host_alive"] is True
    assert token not in client.get("/").text
    assert client.get("/studio.js").status_code == 200
    assert client.get("/studio.css").status_code == 200


def seeded_teaching_step(studio, demonstration):
    archived, _, receipt, _ = demonstration
    studio.action({"action": "new_draft", "title": "处理所选记录", "goal": "本轮记录已选中"})
    writer = RetakeSession(archived, receipt)
    writer.submit("fake-start", {"request": {"action": "start", "recording_id": "teaching-example"}})
    event = writer.event("record-one")
    writer.submit("fake-stop", {"request": {"action": "stop"}})
    row = studio._demonstration_candidate(archived, "teaching-example", "record-one", expected_mode="single")
    studio.draft["steps"].append({**row, "step_id": "record-one", "label": "操作 1",
        "boxes": dict.fromkeys(("target_bbox", "anchor_bbox", "after_bbox"))})
    studio._persist()
    return event


def test_original_agent_reads_both_teaching_images_and_generalizes_leading_selection(shared, demonstration):
    app, client, session, token = shared
    studio = app.studio
    event = seeded_teaching_step(studio, demonstration)
    owner = initialize(client, token)

    def ask(**request):
        return call(client, token, owner, "instant_teaching", {"request": request}).json()["result"]

    info = json.loads(ask(action="get")["content"][0]["text"])
    binding = {key: info[key] for key in ("draft_id", "revision_sha256", "draft_edit_token")}
    packet = ask(action="inspect", step_id="record-one", **binding)
    facts, before, after = packet["content"]
    facts = json.loads(facts["text"])
    assert facts["click"] == event["action"]
    for block, view in zip((before, after), ("before", "after")):
        assert block["type"] == "image" and block["mimeType"] == "image/png"
        assert base64.b64decode(block["data"]) == Path(event[view]["image_path"]).read_bytes()
    decision = {"action": "decide", **binding, "step_id": "record-one", "kind": "task_input",
                "preparation_instruction": "选择本次任务指定的记录。"}
    assert ask(**decision, receipt_sha256="0" * 64)["isError"]
    assert len(studio.state()["draft"]["steps"]) == 1
    result = ask(**decision, receipt_sha256=facts["receipt_sha256"])
    updated = json.loads(result["content"][0]["text"])
    assert updated["steps"] == [] and updated["agent_prepares"][-1] == decision["preparation_instruction"]
    assert "studio_teaching_draft_changed" in ask(action="inspect", step_id="record-one", **binding)["content"][0]["text"]
    context = {"action": "context", "preparation_instruction": decision["preparation_instruction"],
               "result_instruction": "核对当前选中记录的名称。", **{key: updated[key] for key in binding}}
    enriched = json.loads(ask(**context)["content"][0]["text"])
    assert enriched["agent_prepares"].count(context["preparation_instruction"]) == 1
    assert enriched["business_checklist"] == [*updated["business_checklist"], context["result_instruction"]]
    assert session.start_calls == 0 and session.submissions == {}


def test_agent_can_set_variable_result_then_inspect_the_saved_demonstration(shared, demonstration):
    app, client, session, token = shared
    event = seeded_teaching_step(app.studio, demonstration)
    owner = initialize(client, token)
    binding_keys = ("draft_id", "revision_sha256", "draft_edit_token")

    def ask(action, **fields):
        result = call(client, token, owner, "instant_teaching",
                      {"request": {"action": action, **fields}}).json()["result"]
        assert not result.get("isError"), result
        return json.loads(result["content"][0]["text"])

    binding = {key: val for key, val in ask("get").items() if key in binding_keys}
    evidence = ask("inspect", **binding, step_id="record-one")
    condition = "检查本次所选记录是否展开，不限定其在窗口中的位置。"
    boxes = {key: value for key, value in demonstration[-1].items() if key.endswith("_bbox")}
    updated = ask("decide", **binding, step_id="record-one", receipt_sha256=evidence["receipt_sha256"],
                  kind="fixed_control", label="展开记录", boxes=boxes, result_instruction=condition)
    assert updated["steps"][0]["result_instruction"] == condition
    saved = app.studio.action({"action": "save_draft", **{key: updated[key] for key in binding_keys}})["draft"]
    info = ask("get")
    assert info["can_decide"]
    evidence_again = ask("inspect", **{key: info[key] for key in binding_keys}, step_id=saved["steps"][0]["step_id"])
    assert evidence_again["click"] == event["action"]
    assert evidence_again["receipt_sha256"] == evidence["receipt_sha256"]
    assert app.studio.entry["definition"]["plan"]["steps"][0]["verification"] == {
        "kind": "agent_judgment", "decision_condition": condition, "review_policy": "always_main"}
    assert session.submissions == {}


def test_ui_trial_and_main_mcp_read_the_same_original_run(original, tmp_path, monkeypatch):
    source = (original[0], tmp_path / "memory-library", *original[2:])
    catalog, entry, _ = _save_original(source)
    entry = catalog.review(entry["memory_id"], entry["revision_sha256"],
        reviewer_kind="user", reviewer_id="fixture", reason="Offline archived step review")
    session = SharedSession(tmp_path, source[0])
    token = secrets.token_urlsafe(32)
    monkeypatch.setenv("SHARED_HTTP_TEST_TOKEN", token)
    app = create_studio_mcp_app(session, root=tmp_path, data_root=tmp_path,
        origin=ORIGIN, token_env="SHARED_HTTP_TEST_TOKEN")
    with TestClient(app, base_url=ORIGIN, client=("127.0.0.1", 51000)) as client:
        owner = initialize(client, token)
        value(call(client, token, owner, "instant_start"))
        ui = ui_headers(client)
        opened = client.post("/api/actions", headers=ui, json={"action": "open_memory",
            "memory_id": entry["memory_id"], "revision_sha256": entry["revision_sha256"],
            "previous_draft": {"draft_id": None, "revision_sha256": None, "draft_edit_token": None}})
        assert opened.status_code == 200, opened.text
        draft = opened.json()["draft"]
        submitted = client.post("/api/actions", headers=ui, json={"action": "trial",
            "draft_edit_token": draft["draft_edit_token"],
            "draft_id": draft["draft_id"], "revision_sha256": entry["revision_sha256"],
            "inputs": {}, "prepared_context": {"selection_summary": "This round's data"}})
        assert submitted.status_code == 200, submitted.text
        original_run = submitted.json()["run"]
        main = value(call(client, token, owner, "instant_status"))
        assert main["task_plan_run"] == {key: original_run[key]
            for key in ("run_id", "status", "history")}
        assert len(session.submissions) == 1
        request_id, command = next(iter(session.submissions.items()))
        assert request_id.startswith("studio-")
        assert command["request"]["plan"]["function_memory"]["revision_sha256"] == entry["revision_sha256"]
        session.state["task_plan_run"].update(status="completed", history=[{"step_id": "original-step", "status": "completed"}])
        refreshed = client.get("/api/state", headers=ui).json()["run"]
        assert refreshed["run_id"] == original_run["run_id"]
        assert refreshed["status"] == "completed"
        main = value(call(client, token, owner, "instant_status"))["task_plan_run"]
        assert main["run_id"] == refreshed["run_id"] and main["history"] == refreshed["history"]
        assert len(session.submissions) == session.start_calls == 1
    assert session.closed == 1


@pytest.mark.parametrize("path,extra,status", [
    ("/mcp", {"Authorization": "Bearer wrong"}, 401),
    ("/mcp", {"Origin": ORIGIN}, 403),
    ("/mcp", {"Host": "evil.example"}, 421),
    ("/mcp/other", {"Authorization": "Bearer wrong"}, 401),
])
def test_mcp_auth_and_origin_admission_are_not_rerouted_to_ui(shared, path, extra, status):
    app, client, session, token = shared
    response = client.post(path, headers={**headers(token), **extra}, content=b"not JSON")
    assert response.status_code == status
    assert app.mcp_app._owner is None and session.start_calls == 0
    assert session.submissions == {} and token not in response.text


def test_native_single_owner_and_separate_ui_token_still_apply(shared):
    app, client, session, token = shared
    ui = ui_headers(client)
    assert ui["X-Studio-Token"] != token
    assert client.get("/api/state", headers={"Authorization": "Bearer " + token}).status_code == 403
    assert client.get("/api/state", headers={**ui, "Origin": "https://evil.example"}).status_code == 403
    owner = initialize(client, token)
    denied = client.post("/mcp", headers=headers(token), json={"jsonrpc": "2.0", "id": 3,
        "method": "initialize", "params": {"protocolVersion": "2025-11-25", "capabilities": {},
        "clientInfo": {"name": "second-owner", "version": "1"}}})
    assert denied.status_code == 409
    assert app.mcp_app._owner == owner and session.start_calls == 0
    assert call(client, ui["X-Studio-Token"], owner, "instant_status").status_code == 401
    assert client.delete("/mcp", headers=headers(token, owner)).status_code == 200
    assert session.closed == 0


@pytest.mark.parametrize("fail", [False, True])
def test_cli_studio_port_zero_uses_actual_bound_origin_and_cleans_once(tmp_path, monkeypatch, capsys, fail):
    import uvicorn
    from app import instant_mcp
    from scripts import start_instant_mcp_http
    session = SharedSession(tmp_path)
    monkeypatch.setenv("SHARED_HTTP_TEST_TOKEN", secrets.token_urlsafe(32))
    monkeypatch.setattr(instant_mcp, "InstantSession", lambda *a, **k: session)
    listeners = []

    class Server:
        def __init__(self, config):
            self.config = config
            assert config.port > 0 and config.host == "127.0.0.1" and config.lifespan == "on"
            assert config.app.studio.session is session

        def run(self, *, sockets):
            listener, = sockets
            listeners.append(listener)
            assert listener.getsockname() == ("127.0.0.1", self.config.port)
            if fail:
                raise RuntimeError("synthetic server failure")
            origin = f"http://127.0.0.1:{self.config.port}"
            with TestClient(self.config.app, base_url=origin, client=("127.0.0.1", 51000)) as client:
                assert client.get("/").status_code == 200
                assert client.get("/", headers={"Host": "127.0.0.1:0"}).status_code == 403

    monkeypatch.setattr(uvicorn, "Server", Server)
    argv = ["--data-dir", str(tmp_path), "--port", "0", "--token-env", "SHARED_HTTP_TEST_TOKEN", "--learning-studio"]
    if fail:
        with pytest.raises(RuntimeError, match="synthetic server failure"):
            start_instant_mcp_http.main(argv)
    else:
        start_instant_mcp_http.main(argv)
    assert session.closed == 1 and session.start_calls == 0
    assert len(listeners) == 1 and listeners[0].fileno() == -1
    assert re.search(r"Learning Studio: http://127\.0\.0\.1:[1-9][0-9]*/", capsys.readouterr().out)


def test_cli_bind_failure_closes_unstarted_session(tmp_path, monkeypatch):
    from app import instant_mcp
    from scripts import start_instant_mcp_http
    session = SharedSession(tmp_path)
    monkeypatch.setenv("SHARED_HTTP_TEST_TOKEN", secrets.token_urlsafe(32))
    monkeypatch.setattr(instant_mcp, "InstantSession", lambda *a, **k: session)
    with socket.socket() as occupied:
        occupied.bind(("127.0.0.1", 0))
        occupied.listen(1)
        port = occupied.getsockname()[1]
        with pytest.raises(OSError):
            start_instant_mcp_http.main(["--data-dir", str(tmp_path), "--port", str(port),
                "--token-env", "SHARED_HTTP_TEST_TOKEN", "--learning-studio"])
    assert session.closed == 1 and session.start_calls == 0


def test_cli_without_opt_in_keeps_original_app_and_server_call(tmp_path, monkeypatch, capsys):
    import uvicorn
    from app import instant_mcp
    from app.instant_mcp_http import InstantHttpMcpApp
    from scripts import start_instant_mcp_http
    session = SharedSession(tmp_path)
    monkeypatch.setenv("SHARED_HTTP_TEST_TOKEN", secrets.token_urlsafe(32))
    monkeypatch.setattr(instant_mcp, "InstantSession", lambda *a, **k: session)

    class Server:
        def __init__(self, config):
            assert type(config.app) is InstantHttpMcpApp
            assert config.host == "127.0.0.1" and config.port == 0

        def run(self):
            pass  # The original no-sockets call stays unchanged.

    monkeypatch.setattr(uvicorn, "Server", Server)
    start_instant_mcp_http.main(["--data-dir", str(tmp_path), "--port", "0",
        "--token-env", "SHARED_HTTP_TEST_TOKEN"])
    assert session.closed == 1 and session.start_calls == 0
    assert "Learning Studio" not in capsys.readouterr().out
