"""Local translations are HTTP display data, never authored memory content."""
from copy import deepcopy
import json
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest

from app.function_memory.studio_http import (
    _CONTENT_TRANSLATIONS_LIMIT,
    create_studio_app,
)
from app.function_memory.studio import FunctionStudio


ORIGIN = "http://127.0.0.1:8123"


def client_for(studio):
    return TestClient(create_studio_app(studio, origin=ORIGIN, token="test"),
                      base_url=ORIGIN, headers={"X-Studio-Token": "test"})


def translation_file(tmp_path, contents):
    path = tmp_path / "function-studio" / "translations.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(contents if type(contents) is bytes else json.dumps(contents, ensure_ascii=False).encode("utf-8"))
    return path


def test_state_includes_only_relevant_memory_display_entries_without_mutation(tmp_path):
    state = {"draft": {"memory_id": "draft", "title": "原始标题", "goal": "原始目标"},
             "memories": [{"memory_id": "saved", "revisions": [{"memory_id": "old"}]}],
             "working_drafts": [{"memory_id": "working"}],
             "run": {"memory_id": "run", "choices": [{"memory_id": "choice"}]},
             "function_result": {"memory_id": "result"}}
    original = deepcopy(state)
    translations = {memory_id: {"原始标题": {"en": "Original title", "zh-CN": "原始标题"}}
                    for memory_id in ("draft", "saved", "old", "working", "run", "choice", "result", "unrelated")}
    path = translation_file(tmp_path, translations)
    before = path.read_bytes()
    with client_for(SimpleNamespace(data_root=tmp_path, state=lambda: state)) as client:
        response = client.get("/api/state")
    assert response.status_code == 200
    assert response.json()["content_translations"] == {
        key: value for key, value in translations.items() if key != "unrelated"}
    assert response.json()["draft"] == original["draft"]
    assert state == original
    assert path.read_bytes() == before


def test_actions_use_result_state_and_reload_changed_translation_file(tmp_path):
    result = {"draft": {"memory_id": "opened", "title": "原始标题"}}
    calls = []

    def action(value, *, require_switch_binding):
        calls.append((value, require_switch_binding))
        return result

    studio = SimpleNamespace(data_root=tmp_path, state=lambda: {"draft": {"memory_id": "previous"}}, action=action)
    translations = {"opened": {"原始标题": {"en": "First", "zh-CN": "原始标题"}},
                    "previous": {"旧标题": {"en": "Previous", "zh-CN": "旧标题"}}}
    translation_file(tmp_path, translations)
    with client_for(studio) as client:
        opened = client.post("/api/actions", json={"action": "open_memory", "memory_id": "opened"})
        assert opened.status_code == 200
        assert opened.json()["content_translations"] == {"opened": translations["opened"]}
        assert "content_translations" not in result
        translations["previous"]["旧标题"]["en"] = "Updated"
        translation_file(tmp_path, translations)
        assert client.get("/api/state").json()["content_translations"] == {"previous": translations["previous"]}
    assert calls == [({"action": "open_memory", "memory_id": "opened"}, True)]


def test_authored_edits_are_persisted_without_display_copy(tmp_path):
    studio = FunctionStudio(tmp_path, tmp_path / "data",
                            session_factory=lambda *args, **kwargs: pytest.fail("unexpected desktop"))
    studio._new_draft("原始标题", "原始目标")
    memory_id = studio.draft["memory_id"]
    translations = {memory_id: {"原始标题": {"en": "Display title", "zh-CN": "原始标题"}}}
    path = translation_file(studio.data_root, translations)
    original_file = path.read_bytes()
    with client_for(studio) as client:
        draft = client.get("/api/state").json()["draft"]
        assert draft["title"] == "原始标题"
        response = client.post("/api/actions", json={
            "action": "update_draft", "draft_id": draft["draft_id"],
            "draft_edit_token": draft["draft_edit_token"],
            "title": "用户新标题", "goal": "用户新目标", "agent_prepares": ["准备数据"],
            "business_checklist": ["核对结果"], "steps": [],
        })
        assert response.status_code == 200
        assert response.json()["draft"]["title"] == "用户新标题"
        assert response.json()["content_translations"] == translations
    restored = FunctionStudio(studio.root, studio.data_root).state()
    assert restored["draft"]["title"] == "用户新标题"
    assert restored["draft"]["goal"] == "用户新目标"
    assert "content_translations" not in restored
    assert path.read_bytes() == original_file


@pytest.mark.parametrize("raw", [
    b"not json", b"\xff", b"[]", b"null", b"{}", b'{"selected": null}',
    b"[" * 2000 + b"]" * 2000,
    b" " * (_CONTENT_TRANSLATIONS_LIMIT + 1),
], ids=["invalid-json", "invalid-utf8", "array", "null", "empty", "invalid-memory", "too-deep", "too-large"])
def test_malformed_empty_and_oversize_files_do_not_break_state(tmp_path, raw):
    state = {"draft": {"memory_id": "selected", "title": "Original"}}
    translation_file(tmp_path, raw)
    with client_for(SimpleNamespace(data_root=tmp_path, state=lambda: state)) as client:
        response = client.get("/api/state")
    assert response.status_code == 200
    assert response.json() == state


def test_invalid_translation_entries_are_ignored_individually(tmp_path):
    state = {"draft": {"memory_id": "selected"}}
    translation_file(tmp_path, {"selected": {
        "正常": {"en": "Valid", "zh-CN": "正常", "fr": "Autre"},
        "部分": {"en": "Partial", "zh-CN": 1},
        "空白": {"en": "", "zh-CN": None}, "错误": [], "": {"en": "No source"},
    }})
    with client_for(SimpleNamespace(data_root=tmp_path, state=lambda: state)) as client:
        response = client.get("/api/state")
    assert response.json()["content_translations"] == {"selected": {
        "正常": {"en": "Valid", "zh-CN": "正常"}, "部分": {"en": "Partial"}}}


@pytest.mark.parametrize("data_root", [None, "missing", "directory"])
def test_optional_file_or_studio_data_root_can_be_absent(tmp_path, data_root):
    state = {"draft": {"memory_id": "selected"}}
    studio = SimpleNamespace(state=lambda: state)
    if data_root is not None:
        studio.data_root = tmp_path
        if data_root == "directory":
            (tmp_path / "function-studio" / "translations.json").mkdir(parents=True)
    with client_for(studio) as client:
        response = client.get("/api/state")
    assert response.status_code == 200
    assert response.json() == state
