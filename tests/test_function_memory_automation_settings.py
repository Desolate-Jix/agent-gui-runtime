from copy import deepcopy

from fastapi.testclient import TestClient
import pytest

from app.core.json_snapshot import read_json_snapshot
from app.function_memory.automation_settings import learning_enabled, set_learning_enabled
from app.function_memory.studio import FunctionStudio
from app.function_memory.studio_http import create_studio_app
from tests.test_function_studio_frontend import dom_harness, javascript, page


def test_opt_in_is_off_without_storage_and_persists_for_other_controllers(tmp_path):
    library = tmp_path / "memory-library"
    assert learning_enabled(library) is False and not library.exists()
    set_learning_enabled(library, True)
    assert learning_enabled(library) is True
    assert FunctionStudio(tmp_path, tmp_path).state()["automation"] == {"learning_enabled": True}
    set_learning_enabled(library, False)
    assert FunctionStudio(tmp_path, tmp_path).state()["automation"] == {"learning_enabled": False}


@pytest.mark.parametrize("value", [1, 0, "true", None, [], {}])
def test_only_an_explicit_boolean_can_change_the_opt_in(tmp_path, value):
    with pytest.raises(ValueError, match="learning_enabled_invalid"):
        set_learning_enabled(tmp_path, value)
    assert not (tmp_path / "function-memory").exists()


@pytest.mark.parametrize("contents", [b"{broken", b'"true"',
    b'{"schema_version":"other","learning_enabled":true}',
    b'{"schema_version":"function_memory_automation.v1","learning_enabled":1}'])
def test_unreadable_or_unrecognized_settings_never_enable_learning(tmp_path, contents):
    directory = tmp_path / "function-memory"
    directory.mkdir()
    path = directory / "automation-settings.json"
    path.write_bytes(contents)
    assert learning_enabled(tmp_path) is False
    assert path.read_bytes() == contents


def test_settings_http_roundtrip_is_authenticated_and_independent_of_input_and_draft(tmp_path):
    studio = FunctionStudio(tmp_path, tmp_path, session_factory=lambda *_a, **_k: pytest.fail("settings started desktop"))
    studio.action({"action": "new_draft", "title": "未保存的修改", "goal": "保留原目标"})
    draft = deepcopy(studio.draft)
    client = TestClient(create_studio_app(studio, origin="http://127.0.0.1:8123", token="test"),
                        base_url="http://127.0.0.1:8123")
    assert client.post("/api/automation-settings", json={"learning_enabled": True}).status_code == 403
    headers = {"X-Studio-Token": "test"}
    for enabled in (True, False):
        result = client.post("/api/automation-settings", headers=headers, json={"learning_enabled": enabled})
        assert result.status_code == 200 and result.json() == {"automation": {"learning_enabled": enabled}}
        state = client.get("/api/state", headers=headers).json()
        assert state["automation"]["learning_enabled"] is enabled
        assert state["session"]["allow_actions"] is False and studio.session is None
        assert studio.draft == draft
    for value in ({"learning_enabled": 1}, {"learning_enabled": True, "allow_actions": True}, {}, []):
        assert client.post("/api/automation-settings", headers=headers, json=value).status_code == 409
    assert client.post("/api/automation-settings", headers=headers, content=b"x" * 1025).status_code == 413
    assert learning_enabled(studio.library_root) is False
    assert read_json_snapshot(studio.library_root / "function-memory" / "automation-settings.json")["learning_enabled"] is False


def test_checkbox_saves_shared_opt_in_preserves_local_edits_and_rolls_back_on_failure():
    initial = next(tag for tag in page().tags if tag.get("id") == "learning-enabled")
    assert "disabled" in initial  # The first click must wait for the persisted preference.
    javascript(dom_harness() + """
state.automation={learning_enabled:false};await studio.refresh();
const checkbox=byId.get('learning-enabled');assert.equal(checkbox.disabled,false);assert.equal(checkbox.checked,false);
byId.get('function-title').value='用户尚未保存';byId.get('function-title').fire('input');
postHandler=async body=>{assert.deepEqual(body,{learning_enabled:true});state.automation.learning_enabled=true;return {automation:structuredClone(state.automation)}};
checkbox.checked=true;checkbox.fire('change');assert.equal(checkbox.disabled,true);
for(let i=0;i<20&&studio.model.automationPending!==null;i++)await tick();
assert.equal(checkbox.checked,true);assert.equal(checkbox.disabled,false);
assert.equal(studio.model.draft.title,'用户尚未保存');assert.equal(studio.model.localDirty,true);
assert.deepEqual(posts,[{learning_enabled:true}]);
byId.get('recording-language').value='en';byId.get('recording-language').fire('change');
assert.match(byId.get('learning-status').textContent,/Enabled/);
assert.doesNotMatch(byId.get('learning-status').textContent,/[\u3400-\u9fff]/);
postHandler=async()=>{throw new Error('学习设置未保存，请刷新后重试。')};
checkbox.checked=false;checkbox.fire('change');
for(let i=0;i<20&&studio.model.automationPending!==null;i++)await tick();
assert.equal(checkbox.checked,true);assert.equal(studio.model.draft.title,'用户尚未保存');
assert.match(byId.get('error-text').textContent,/Could not confirm whether the learning setting was saved/);
assert.equal(posts.length,2);assert.equal(studio.model.localDirty,true);
state.automation.learning_enabled=false;await studio.refresh();assert.equal(checkbox.checked,false);
assert.equal(studio.model.localDirty,true);assert.equal(studio.model.draft.title,'用户尚未保存');
""")
