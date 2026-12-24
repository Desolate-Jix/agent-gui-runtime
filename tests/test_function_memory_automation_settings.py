from copy import deepcopy

from fastapi.testclient import TestClient
import pytest

from app.core.json_snapshot import read_json_snapshot
from app.function_memory.automation_settings import (learning_enabled, live_assistance_enabled,
                                                      set_learning_enabled, set_live_assistance_enabled)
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
    with pytest.raises(ValueError, match="live_assistance_enabled_invalid"):
        set_live_assistance_enabled(tmp_path, value)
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
    assert live_assistance_enabled(tmp_path) is False
    assert path.read_bytes() == contents


def test_live_assistance_needs_a_separate_opt_in_and_master_off_revokes_it(tmp_path):
    assert not live_assistance_enabled(tmp_path)
    with pytest.raises(ValueError, match="learning_required"):
        set_live_assistance_enabled(tmp_path, True)
    path = tmp_path / "function-memory" / "automation-settings.json"
    for key in ("", ',"live_assistance_enabled":1', ',"live_assistance_enabled":"true"'):
        path.write_text('{"schema_version":"function_memory_automation.v1","learning_enabled":true' + key + "}")
        assert learning_enabled(tmp_path) and not live_assistance_enabled(tmp_path)
    set_live_assistance_enabled(tmp_path, True)
    set_learning_enabled(tmp_path, True)
    assert live_assistance_enabled(tmp_path)
    set_live_assistance_enabled(tmp_path, False)
    assert learning_enabled(tmp_path) and not live_assistance_enabled(tmp_path)
    set_live_assistance_enabled(tmp_path, True)
    set_learning_enabled(tmp_path, False)
    assert not live_assistance_enabled(tmp_path)
    set_learning_enabled(tmp_path, True)
    assert not live_assistance_enabled(tmp_path)


def test_studio_live_setting_is_authenticated_independent_and_starts_nothing(tmp_path):
    studio = FunctionStudio(tmp_path, tmp_path, session_factory=lambda *_a, **_k: pytest.fail("desktop started"))
    studio.action({"action": "new_draft", "title": "Keep", "goal": "No recording"})
    draft = deepcopy(studio.draft)
    url = "http://127.0.0.1:8123"
    client = TestClient(create_studio_app(studio, origin=url, token="test"), base_url=url)
    route = "/api/automation-settings"
    payload = {"live_assistance_enabled": True}
    assert client.post(route, json=payload).status_code == 403
    client.headers.update({"X-Studio-Token": "test"})
    assert client.post(route, json=payload).status_code == 409
    assert client.post(route, json={"learning_enabled": True}).status_code == 200
    for value in ({"live_assistance_enabled": 1}, {**payload, "allow_actions": True},
                  {**payload, "learning_enabled": True}):
        assert client.post(route, json=value).status_code == 409
    assert not client.get("/api/state").json()["live_assistance_enabled"]
    assert client.post(route, json=payload).json() == {"automation": {"learning_enabled": True}, **payload}
    assert FunctionStudio(tmp_path, tmp_path).state()["live_assistance_enabled"]
    assert client.post(route, json={"learning_enabled": False}).status_code == 200
    assert not client.get("/api/state").json()["live_assistance_enabled"]
    assert studio.draft == draft and studio.session is None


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


def test_live_checkbox_requires_learning_and_an_explicit_save_and_keeps_unsaved_edits():
    javascript(dom_harness() + """
const live=byId.get('live-assistance-enabled'), master=byId.get('learning-enabled');
state.automation={learning_enabled:true};await studio.refresh();
assert.equal(live.disabled,true); // Older studio
state.live_assistance_enabled=false;state.automation.learning_enabled=false;await studio.refresh();
assert.equal(live.disabled,true);assert.equal(live.checked,false);
byId.get('function-title').value='Keep my edits';byId.get('function-title').fire('input');
async function choose(box,value){
 box.checked=value;box.fire('change');assert.equal(live.disabled,true);assert.equal(master.disabled,true);
 for(let i=0;i<20&&studio.model.automationPending!==null;i++)await tick();
}
postHandler=body=>({automation:body});await choose(master,true);
assert.equal(live.disabled,false);assert.equal(live.checked,false);
postHandler=()=>{throw new Error('failure')};await choose(live,true);
assert.equal(live.checked,false);assert.equal(master.checked,true);
postHandler=body=>({automation:{learning_enabled:true},...body});await choose(live,true);
assert.equal(live.checked,true);assert.equal(master.checked,true);
postHandler=body=>({automation:body});await choose(master,false);assert.equal(live.checked,false);
await choose(master,true);assert.equal(live.checked,false);
assert.deepEqual(posts,[{learning_enabled:true},{live_assistance_enabled:true},{live_assistance_enabled:true},
 {learning_enabled:false},{learning_enabled:true}]);
assert.equal(studio.model.localDirty,true);assert.equal(studio.model.draft.title,'Keep my edits');
""")


def test_learning_result_shows_each_new_revision_without_replacing_other_edits_or_sending_input():
    javascript(dom_harness() + """
const note=byId.get('learned-functions'),select=byId.get('memory-select');
state.memories=['old','sort','chart'].map(id=>({memory_id:id,title:id,revisions:['previous','current'].map(version=>({
 memory_id:id,title:id,revision_sha256:version,status:'reviewed',step_count:2,
 latest_revision_sha256:'current',enabled_revision_sha256:'previous'}))}));
state.learning_result={status:'saved',recording_id:'recording-one',functions:[
 {memory_id:'chart',revision_sha256:'current'},{memory_id:'sort',revision_sha256:'current'}]};
await studio.refresh();
assert.equal(note.hidden,false);assert.match(note.textContent,/2 个功能/);
byId.get('recording-language').value='en';byId.get('recording-language').fire('change');
assert.match(note.textContent,/Learned 2 functions/);
assert.deepEqual(select.options.slice(1).map(o=>o.textContent),['This recording · chart','This recording · sort','old']);
for(const id of ['sort','chart','old']){
 select.value=id;select.fire('change');assert.equal(byId.get('memory-version').value,id==='old'?'previous':'current');
}
state.learning_result={status:'live_assistance_required',recording_id:'recording-next'};
state.automation={learning_enabled:true};state.live_assistance_enabled=true;await studio.refresh();
assert.match(note.textContent,/sent no images/);assert.match(note.textContent,/separately authorized/);
state.learning_result=null;await studio.refresh();assert.equal(note.hidden,true);assert.deepEqual(posts,[]);
""")
