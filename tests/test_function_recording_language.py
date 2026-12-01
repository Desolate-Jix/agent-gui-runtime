"""Recording locale propagation with offscreen images and temporary offline hosts."""
from copy import deepcopy
import ast
import json
from pathlib import Path
import re

from fastapi.testclient import TestClient
import pytest

from app.core.json_snapshot import read_json_snapshot, write_json_snapshot
from app.function_memory import recording_indicator as indicator
from app.function_memory.recording_runtime import validate_recording_request
from app.function_memory.studio import FunctionStudio
from app.function_memory.studio_http import create_studio_app
from tests.test_function_memory_authoring import original
from tests.test_function_memory_demonstration import demonstration
from tests.test_function_studio_frontend import dom_harness, javascript
from tests.test_function_studio_retake import action, scene
from tests.test_function_studio_shortcut import desktop, EXCEL
from tests.test_mixed_recording_runtime import mixed
from tests.test_recorded_click import setup_adapter


@pytest.mark.parametrize("language,heading,progress", [
    ("en", "Recording", "1 step recorded"),
    ("zh-CN", "正在录制", "已记录 1 步"),
])
def test_indicator_draws_only_the_selected_language_and_keeps_all_text_inside_card(monkeypatch, language, heading, progress):
    texts = []
    original_draw = indicator.ImageDraw.Draw

    def capture(image):
        draw = original_draw(image)
        original_text = draw.text
        def text(xy, value, **options):
            texts.append(value)
            bounds = draw.textbbox(xy, value, font=options["font"])
            assert bounds[0] >= 0 and bounds[2] <= image.width and bounds[3] <= image.height
            return original_text(xy, value, **options)
        draw.text = text
        return draw

    monkeypatch.setattr(indicator.ImageDraw, "Draw", capture)
    image = indicator.render_indicator({"application": "Excel", "steps": 1}, _language=language)
    assert image.mode == "RGBA" and image.size == (330, 63)
    assert texts == [heading, "Excel", progress]
    texts.clear()
    indicator.render_indicator({"application": "A very long application name that must fit", "steps": 10000,
                                "ui_language": language}, _language="zh-CN" if language == "en" else "en", scale=2)
    assert texts[0] == heading
    assert texts[-1] == ("10000 steps recorded" if language == "en" else "已记录 10000 步")


def test_runtime_updates_an_existing_indicator_without_new_hook_or_input_and_preserves_resume_language(mixed):
    engine, _, _, controller, _, _ = mixed
    engine.close()
    cards = []
    class Card:
        def __init__(self, snapshot):
            self.snapshot = snapshot
            cards.append(self)
        def start(self): return True
        def close(self): pass
    engine._indicator_factory = Card
    state = engine.handle({"action": "start", "recording_id": "english", "click_kind": "auto", "ui_language": "en"})
    assert state["display_language_supported"] is True
    hook = engine._hook
    assert cards[-1].snapshot()["ui_language"] == "en"
    path = engine.session / "function-recording-display.json"
    write_json_snapshot(path, {"recording_id": "english", "ui_language": "zh-CN"})
    assert cards[-1].snapshot()["ui_language"] == "zh-CN"
    assert engine._hook is hook and len(cards) == 1
    engine.handle({"action": "pause"})
    engine.handle({"action": "resume"})
    assert cards[-1].snapshot()["ui_language"] == "zh-CN"
    engine.handle({"action": "pause"})
    engine.handle({"action": "resume", "ui_language": "en"})
    assert cards[-1].snapshot()["ui_language"] == "en"  # Earlier live settings cannot override this explicit resume.
    engine.close()
    engine.handle({"action": "start", "recording_id": "default", "click_kind": "auto"})
    assert cards[-1].snapshot()["ui_language"] == "zh-CN"
    assert not controller.calls


def test_display_preferences_are_advertised_and_offline_changes_do_not_touch_drafts_or_submit(tmp_path):
    studio = FunctionStudio(tmp_path, tmp_path / "data", session_factory=lambda *a, **k: pytest.fail("desktop started"))
    app = create_studio_app(studio, origin="http://127.0.0.1:8123", token="display-token")
    client = TestClient(app, base_url="http://127.0.0.1:8123")
    assert 'name="studio-preferences" content="recording-display-v1"' in client.get("/").text
    before = sorted(path for path in studio.data_root.rglob("*") if path.is_file())
    headers = {"X-Studio-Token": "display-token"}
    assert client.post("/api/preferences", headers=headers, json={"ui_language": "en"}).json() == {
        "ui_language": "en", "recording_indicator_updated": False}
    assert studio._ui_language == "en" and studio.session is studio.draft is None and not studio.pending
    assert sorted(path for path in studio.data_root.rglob("*") if path.is_file()) == before
    assert client.post("/api/preferences", json={"ui_language": "zh-CN"}).status_code == 403
    for payload in ({"ui_language": "de"}, {"ui_language": "en", "action": "start"}, {"ui_language": "en", "recording_id": 1}):
        assert client.post("/api/preferences", headers=headers, json=payload).status_code == 409
    assert client.post("/api/preferences", headers=headers, content=b"x" * 1025).status_code == 413


def enable_host_language(host, monkeypatch):
    status = host.status
    def current():
        value = status()
        value["function_recording"] = {**value["function_recording"], "display_language_supported": True}
        return value
    monkeypatch.setattr(host, "status", current)


def test_only_current_recording_owner_can_update_the_visible_card_without_draft_or_pending_changes(scene, monkeypatch):
    studio, host, *_ = scene
    enable_host_language(host, monkeypatch)
    action(studio, "start_recording", click_kind="auto", ui_language="en")
    assert host.commands[-1][1]["request"]["ui_language"] == "en"
    host.recording["recording_indicator"] = "visible"
    studio.state()
    rid = studio.recording["recording_id"]
    draft = deepcopy(studio.draft)
    snapshot = (studio.draft_root.parent / "current.json").read_bytes()
    pending, commands = deepcopy(studio.pending), deepcopy(host.commands)
    assert studio.set_ui_language("zh-CN", recording_id=rid)["recording_indicator_updated"]
    path = Path(host.session) / "function-recording-display.json"
    assert read_json_snapshot(path) == {"recording_id": rid, "ui_language": "zh-CN"}
    assert studio.draft == draft and (studio.draft_root.parent / "current.json").read_bytes() == snapshot
    assert studio.pending == pending and host.commands == commands
    other = FunctionStudio(studio.root, studio.data_root)
    other.session, other.recording = host, deepcopy(studio.recording)
    assert not other.set_ui_language("en", recording_id=rid)["recording_indicator_updated"]
    assert not studio.set_ui_language("en", recording_id="stale")["recording_indicator_updated"]
    assert read_json_snapshot(path)["ui_language"] == "zh-CN"
    studio.recording["recording_indicator"] = "inactive"
    assert not studio.set_ui_language("en", recording_id=rid)["recording_indicator_updated"]
    assert read_json_snapshot(path)["ui_language"] == "zh-CN"


def test_armed_shortcut_uses_the_latest_explicit_language_without_extra_commands(desktop, monkeypatch):
    studio, host, _ = desktop
    enable_host_language(host, monkeypatch)
    action(studio, "arm_recording_shortcut", click_kind="auto", ui_language="en")
    key = studio._recording_shortcut.registration
    assert not host.commands and not (Path(host.session) / "function-recording-display.json").exists()
    studio.set_ui_language("zh-CN")
    assert not host.commands
    key.callback(EXCEL)
    assert host.commands[-1][1]["request"]["ui_language"] == "zh-CN"
    assert [command["request"]["action"] for _, command in host.commands] == ["start"]


def test_older_host_keeps_its_original_recording_protocol(scene):
    studio, host, *_ = scene
    action(studio, "start_recording", ui_language="en")
    assert "ui_language" not in host.commands[-1][1]["request"]
    assert studio._ui_language == "en"


@pytest.mark.parametrize("language", ["en", "zh-CN"])
def test_recording_protocol_accepts_language_only_on_start_or_resume(language):
    from app.instant_mcp import InstantCommand
    command = {"kind": "function_recording", "request": {"action": "start", "recording_id": "one", "ui_language": language}}
    assert InstantCommand.model_validate(command).command() == command
    assert validate_recording_request({"action": "resume", "ui_language": language})["ui_language"] == language
    with pytest.raises(ValueError): validate_recording_request({"action": "status", "ui_language": language})
    with pytest.raises(ValueError): validate_recording_request({"action": "start", "recording_id": "one", "ui_language": "de"})


def test_every_native_shortcut_prompt_has_complete_english_and_chinese_presentation():
    path = Path(__file__).resolve().parents[1] / "app/function_memory/studio_shortcuts.py"
    messages = sorted({node.value for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and re.search(r"[\u3400-\u9fff]", node.value)
        and "Agent GUI Runtime" not in node.value})
    javascript("""
for(const value of MESSAGES){
  const english=ui.StudioMessages.text(value,'en');
  assert.doesNotMatch(english,/[\u3400-\u9fff]/,value);
  assert.match(ui.StudioMessages.text(english,'zh-CN'),/[\u3400-\u9fff]/,value);
}
""".replace("MESSAGES", json.dumps(messages, ensure_ascii=False)))


def display_harness(capability, *, response_status=200):
    source = dom_harness().replace("const posts=[];", "const preferences=[];const posts=[];")
    source = source.replace("selector.includes('studio-token')?{content:'offline-test-token'}:null",
        "selector.includes('studio-token')?{content:'offline-test-token'}:selector.includes('studio-preferences')?{content:'" + capability + "'}:null")
    source = source.replace("assert.equal(options.headers['X-Studio-Token'],'offline-test-token');",
        "assert.equal(options.headers['X-Studio-Token'],'offline-test-token');"
        "if(url==='/api/preferences'){preferences.push(JSON.parse(options.body));return {status:" + str(response_status)
        + ",ok:" + str(response_status == 200).lower() + "}}")
    return source


@pytest.mark.parametrize("capability", ["__STUDIO_PREFERENCES__", "recording-display-v1"])
def test_explicit_language_change_uses_only_the_advertised_presentation_channel(capability):
    javascript(display_harness(capability) + """
assert.equal(preferences.length,0);assert.equal(posts.length,0);
studio.model.busy=true;const originalDraft=JSON.stringify(studio.model.draft);
byId.get('recording-language').value='en';byId.get('recording-language').fire('change');
await tick();await tick();
assert.equal(preferences.length,EXPECTED);assert.equal(posts.length,0);
assert.equal(studio.model.busy,true);assert.equal(JSON.stringify(studio.model.draft),originalDraft);
if(preferences.length)assert.deepEqual(preferences[0],{ui_language:'en',recording_id:null});
""".replace("EXPECTED", "1" if capability == "recording-display-v1" else "0"))


def test_unavailable_preference_endpoint_is_not_retried_and_does_not_show_a_recording_error():
    javascript(display_harness("recording-display-v1", response_status=404) + """
for(const language of ['en','zh-CN','en']){byId.get('recording-language').value=language;byId.get('recording-language').fire('change');}
await tick();await tick();assert.equal(preferences.length,1);assert.equal(posts.length,0);
assert.equal(studio.model.error,null);
""")


def test_passive_tabs_do_not_publish_display_settings_on_storage_or_focus():
    source = display_harness("recording-display-v1").replace("globalThis.window={", "const events={};globalThis.window={")
    source = source.replace("addEventListener(){}};", "addEventListener(name,listener){events[name]=listener}};")
    javascript(source + """
events.storage({key:'function-studio-recording-language',newValue:'en'});
documentState.cookie='agent_gui_runtime_function_studio_language=zh-CN';events.focus();
await tick();await tick();assert.equal(preferences.length,0);assert.equal(posts.length,0);
""")


@pytest.mark.parametrize("language", ["en", "zh-CN"])
@pytest.mark.parametrize("armed", [False, True])
def test_shortcut_help_describes_the_registered_flow_in_both_languages(language, armed):
    javascript(display_harness("__STUDIO_PREFERENCES__") + r"""
state.recording={state:ARMED?'recording':'idle',event_count:1};
state.recording_shortcut={armed:ARMED,shortcut:'Ctrl+Alt+F8',message:ARMED?'按 Ctrl+Alt+F8 结束本次录制。':''};
await studio.refresh();byId.get('recording-language').value='LANGUAGE';byId.get('recording-language').fire('change');
const help=byId.get('recording-shortcut-help').textContent,status=byId.get('recording-shortcut-status').textContent;
assert.match(help,/Ctrl\+Alt\+F8/);
if('LANGUAGE'==='en'){assert.doesNotMatch(help+status,/[\u3400-\u9fff]/);assert.match(help,/stop/i)}
else{assert.match(help,/结束/);if(ARMED)assert.match(status,/结束本次录制/)}
assert.equal(byId.get('recording-shortcut-status').hidden,!ARMED);assert.equal(posts.length,0);
""".replace("ARMED", str(armed).lower()).replace("LANGUAGE", language))


@pytest.mark.parametrize("shared", [False, True])
def test_browser_default_language_reaches_existing_draft_recording_for_both_clients(shared):
    source = display_harness("recording-display-v1").replace("const studio=ui.mountStudio(documentState);",
        "window.navigator={languages:['en-NZ']};state.session.shared=" + str(shared).lower() + ";const studio=ui.mountStudio(documentState);")
    javascript(source + """
state.actions=['refresh','arm_recording_shortcut'];await studio.refresh();
button('arm_recording_shortcut').fire('click');await finish();
assert.equal(posts.at(-1).ui_language,'en');assert.equal(studio.model.draft.title,'原名称');
assert.equal(preferences.length,0);
""")
