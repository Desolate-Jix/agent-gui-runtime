import pytest
from fastapi.testclient import TestClient
from app.function_memory.studio import FunctionStudio
from app.function_memory.studio_http import create_studio_app


@pytest.fixture
def ui(tmp_path):
    studio = FunctionStudio(tmp_path, tmp_path / "data", session_factory=lambda *a, **k: pytest.fail("unexpected desktop"))
    app = create_studio_app(studio, origin="http://127.0.0.1:8123", token="test-token")
    return studio, TestClient(app, base_url="http://127.0.0.1:8123")


def test_ui_and_offline_draft_without_starting_desktop(ui):
    studio, client = ui
    index = client.get("/")
    assert index.status_code == 200 and 'content="test-token"' in index.text
    headers = {"X-Studio-Token": "test-token"}
    state = client.get("/api/state", headers=headers).json()
    assert state["session"]["allow_actions"] is False
    created = client.post("/api/actions", headers=headers,
        json={"action": "new_draft", "title": "插入图表", "goal": "图表已出现",
              "previous_draft": {"draft_id": None, "revision_sha256": None, "draft_edit_token": None}})
    assert created.status_code == 200 and created.json()["draft"]["dirty"]
    connected = client.post("/api/actions", headers=headers, json={"action": "connect", "allow_actions": False})
    assert connected.json()["session"]["status"] == "read_only"
    assert studio.session is None
    assert client.post("/api/actions", headers=headers, json={"action": "select_window", "handle": 1, "process_id": 1}).status_code == 409


def test_editing_a_generated_name_to_the_same_text_preserves_authorship(ui):
    studio, _ = ui
    studio._new_draft("未命名示范", "核对", generated_title=True)
    studio.draft["steps"] = [{"step_id": "one", "kind": "click", "label": "单击", "label_generated": True}]
    edit = {"draft_id": studio.draft["draft_id"], "title": "未命名示范", "goal": "核对",
            "agent_prepares": ["准备"], "business_checklist": ["核对"],
            "steps": [{"step_id": "one", "label": "单击"}]}
    studio._update(edit)
    assert studio.draft["generated_title"] and studio.draft["steps"][0]["label_generated"]
    for marker in (False, True):
        edit["generated_title"] = edit["steps"][0]["label_generated"] = marker
        studio._update(edit)
        restored = FunctionStudio(studio.root, studio.data_root).state()["draft"]
        assert restored["title"] == "未命名示范" and restored["steps"][0]["label"] == "单击"
        assert not restored.get("generated_title") and not restored["steps"][0].get("label_generated")


def test_english_draft_defaults_keep_authored_fields_across_reload(ui):
    studio, client = ui
    headers = {"X-Studio-Token": "test-token"}
    response = client.post("/api/actions", headers=headers, json={
        "action": "new_draft", "ui_language": "en", "title": "未命名示范", "goal": "核对本月数据",
        "previous_draft": dict.fromkeys(("draft_id", "revision_sha256", "draft_edit_token"))})
    assert response.status_code == 200
    draft = response.json()["draft"]
    assert (draft["title"], draft["goal"]) == ("未命名示范", "核对本月数据")
    assert not draft.get("generated_title")
    assert draft["agent_prepares"] == ["Prepare the data for this task and open the feature’s starting screen."]
    assert draft["business_checklist"] == ["Check the data and results for this task."]
    restored = FunctionStudio(studio.root, studio.data_root).state()["draft"]
    assert restored["goal"] == draft["goal"] and restored["agent_prepares"] == draft["agent_prepares"]


@pytest.mark.parametrize("headers", [{}, {"X-Studio-Token": "wrong"},
    {"X-Studio-Token": "test-token", "Origin": "https://example.org"},
    {"X-Studio-Token": "test-token", "Host": "evil.example:8123"}])
def test_cross_origin_or_unbound_requests_cannot_read_or_mutate(ui, headers):
    studio, client = ui
    assert client.get("/api/state", headers=headers).status_code == 403
    assert client.post("/api/actions", headers=headers, json={"action": "connect", "allow_actions": True}).status_code == 403
    assert studio.session is None


def test_unknown_images_and_oversize_requests_are_rejected(ui):
    _, client = ui
    headers = {"X-Studio-Token": "test-token"}
    assert client.get("/api/images/unknown", headers=headers).status_code == 404
    assert client.post("/api/actions", headers=headers, content=b"x" * (1024 * 1024 + 1)).status_code == 413


def test_explicit_connection_disables_ambient_model_profile_and_polls_original_request(tmp_path):
    calls, receipts, options = [], {}, {}
    class Session:
        allow_local_input = True
        session = None
        def __init__(self, root, data_root, **kwargs): options.update(kwargs)
        def start(self, **kwargs): pass
        def submit(self, request_id, command):
            calls.append((request_id, command))
            return {"status": "pending"}
        def result(self, request_id): return receipts.get(request_id, {"status": "pending"})
        def status(self): return {"phase": "ready", "host_alive": True}
    studio = FunctionStudio(tmp_path, tmp_path / "data", session_factory=Session)
    studio.action({"action": "connect", "allow_actions": True})
    assert options == {"allow_local_input": True, "recognition_source": "agent_current", "inherit_decision_profile": False}
    first = studio.action({"action": "refresh_windows"})
    assert "select_window" not in first["actions"]
    studio.state()
    studio.state()
    assert len(calls) == 1
    original_id = calls[0][0]
    receipts[original_id] = {"status": "returned", "result": {"running_windows": [{"handle": 1, "process_id": 2, "title": "Test"}]}}
    assert studio.state()["windows"][0]["title"] == "Test"
    assert not studio.pending and len(calls) == 1


def test_unknown_input_receipt_keeps_original_pending_and_blocks_further_input(tmp_path):
    class Session:
        allow_local_input = True
        session = None
        def result(self, request_id): return {"status": "result_unknown"}
        def status(self): return {"phase": "ready", "host_alive": True}
    studio = FunctionStudio(tmp_path, tmp_path / "data")
    studio.session = Session()
    studio.pending["original"] = "select"
    state = studio.state()
    assert studio.pending == {"original": "select"}
    assert "select_window" not in state["actions"] and "start_recording" not in state["actions"]
    assert state["error"]


def test_current_request_contract_validates_recording_without_legacy_learning():
    from app.instant_mcp import InstantCommand
    command = {"kind": "function_recording", "request": {"action": "start", "recording_id": "teaching-1"}}
    assert InstantCommand.model_validate(command).command() == command
    for request in ({"action": "start", "recording_id": "../outside"},
                    {"action": "stop", "position": [20, 30]}, {"action": "replay"}):
        with pytest.raises(ValueError):
            InstantCommand.model_validate({"kind": "function_recording", "request": request}).command()
