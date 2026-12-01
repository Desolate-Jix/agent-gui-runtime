"""Nonempty system states translate both ways without rewriting authored data."""
import json

import pytest

from test_function_studio_frontend import dom_harness, function_result_harness, javascript


LANGUAGE_HELPERS = """
const setLanguage=value=>{byId.get('recording-language').value=value;byId.get('recording-language').fire('change')};
const content=element=>[element.textContent,...element.children.map(content)].join(' ');
const noChinese=ids=>ids.forEach(id=>assert.doesNotMatch(content(byId.get(id)),/[\\u3400-\\u9fff]/,id));
"""


def test_nonempty_server_status_sources_run_and_preview_translate_in_both_directions():
    javascript(dom_harness() + LANGUAGE_HELPERS + """
state.session={status:'cleanup_pending',allow_actions:false,
 message:'固定功能使用本地截图匹配；遇到无法确认的结果会交回原 Agent。'};
state.recording={state:'stopped',event_count:3,
 message:'教学建议尚未应用。请核对原示范记录后刷新，系统会继续处理。 有 2 步没有记全，已从可重复执行的步骤中排除。'};
state.revision_message='正在查看历史版本；已启用的版本仍可运行。需要修改时，请选择最新保存的版本。';
state.draft.steps[0].preview={message:'原示范图像或物理点击绑定已改变。'};
state.run={run_id:'original-run',status:'awaiting_field_review',history:[
 {step_id:'a',verdict:'uncertain',original_input_status:'result_unknown'}],
 message:'function_memory_validation_evidence_changed'};
state.runtime_import={sessions:[{session_id:'session-original',request_count:2}],session_id:'session-original',sources:[
 {execution_request_id:'original-click',source_fingerprint:'a'.repeat(64),status:'available',kind:'click',label:'客户 原始标题'},
 {execution_request_id:'unavailable-click',status:'unavailable',reason:'function_memory_original_frame_missing'}]};
await studio.refresh();
assert.equal(byId.get('connection-badge').textContent,'等待资源清理');
assert.equal(byId.get('run-badge').textContent,'等待结果核对');
assert.match(byId.get('run-message').textContent,/试运行的原始证据已改变.*诊断：function_memory_validation_evidence_changed/);
assert.match(content(byId.get('runtime-unavailable-list')),/缺少原始截图/);
for(const language of ['en','zh-CN','en']){
 setLanguage(language);
 if(language==='en'){
  noChinese(['connection-badge','session-message','recording-message','run-badge','run-message','preview-result','runtime-unavailable-list']);
  assert.match(byId.get('session-message').textContent,/local screenshot matching.*original Agent/);
  assert.match(byId.get('recording-message').textContent,/2 incomplete steps have/);
  assert.match(byId.get('run-message').textContent,/original evidence has changed.*Diagnostic:/);
  assert.match(content(byId.get('run-history')),/Uncertain.*Result needs review/);
 }else{
  assert.match(byId.get('recording-message').textContent,/有 2 步没有记全/);
  assert.match(byId.get('run-message').textContent,/试运行的原始证据已改变/);
 }
 assert.match(content(byId.get('runtime-source-list')),/客户 原始标题/);
 assert.equal(byId.get('function-title').value,'原名称');
}
assert.equal(posts.length,0);assert.equal(byId.get('allow-actions').checked,false);
""")


def test_old_and_current_host_recording_descriptions_preserve_their_actual_capabilities():
    javascript(dom_harness() + LANGUAGE_HELPERS + """
state.recording.message='选择应用和单击／双击模式，再开始示范。拖动和其他未支持操作会暂停。';
await studio.refresh();setLanguage('en');
assert.match(byId.get('recording-message').textContent,/single-click or double-click.*Dragging and other unsupported actions pause/);
setLanguage('zh-CN');assert.equal(byId.get('recording-message').textContent,state.recording.message);
state.recording.message='正在记录操作。可以继续示范。';
await studio.refresh();setLanguage('en');
assert.match(byId.get('recording-message').textContent,/Recording your operations.*continue/);
assert.doesNotMatch(byId.get('recording-message').textContent,/unsupported|pause/);
state.error='原示范尚未完成核对。请检查原会话是否已结束录制，并在原始记录完整后继续编辑。';
await studio.refresh();assert.match(byId.get('error-text').textContent,/verified.*original session.*complete before editing/);
""")


def test_cached_original_result_image_and_handoff_change_language_without_reloading_or_rewriting_user_text():
    javascript(dom_harness() + function_result_harness() + LANGUAGE_HELPERS + """
state.function_result.evidence_message='这是本轮操作保留的原结果图，不代表应用此刻的画面。';
state.function_result.title='固定功能使用本地截图匹配；遇到无法确认的结果会交回原 Agent。';
state.function_result.checklist=['function_memory_not_found','用户核对 原文'];
state.function_result.prepared_context={custom:'原示范尚未结算，请先结束示范并确认资源释放。'};
state.function_result.handoff={source_run_id:'source-run',allowed_decisions:['next','wait'],choices:[
 {memory_id:'next-memory',title:'用户候选',choice_id:'choice-1',revision_sha256:'c'.repeat(64),status:'unavailable',reason:'function_memory_disabled'}],
 decision_history:[{decision:'wait',status:'wait',reason:'原示范尚未结算，请先结束示范并确认资源释放。'}]};
await studio.refresh();await waitForImage();
const reads=imageReads.length, imageSource=byId.get('function-after-image').src;
for(const language of ['en','zh-CN','en']){
 setLanguage(language);
 const evidence=byId.get('function-evidence-status').textContent;
 assert.match(evidence,language==='en'?/original result image saved from this run/:/这是本轮操作保留的原结果图/);
 assert.match(content(byId.get('function-next-choices')),language==='en'?/This function is disabled.*Diagnostic: function_memory_disabled/:/该功能已停用.*诊断：function_memory_disabled/);
 assert.equal(byId.get('function-result-title').textContent,state.function_result.title);
 assert.deepEqual(byId.get('function-result-checklist').children.map(row=>row.textContent),state.function_result.checklist);
 assert.equal(byId.get('function-result-prepared').children[1].textContent,state.function_result.prepared_context.custom);
 assert.equal(byId.get('function-decision-history').children[0].children[1].textContent,state.function_result.handoff.decision_history[0].reason);
 assert.equal(byId.get('function-after-image').src,imageSource);
}
assert.equal(imageReads.length,reads);assert.equal(posts.length,0);
""")


def test_handoff_error_and_original_evidence_failure_are_readable_in_both_languages():
    javascript(dom_harness() + function_result_harness() + LANGUAGE_HELPERS + """
state.function_result.handoff_error='function_memory_handoff_source_changed';
state.function_result.after=null;state.function_result.evidence_status='unavailable';
state.function_result.evidence_message='本轮原结果图不可用，请由原 Agent 读取原回执核对。';
await studio.refresh();
for(const language of ['en','zh-CN']){
 setLanguage(language);
 assert.match(byId.get('function-handoff-error').textContent,language==='en'?/original handoff source has changed.*Diagnostic:/:/原交接来源已改变.*诊断：/);
 assert.match(byId.get('function-evidence-status').textContent,language==='en'?/original result image is unavailable/:/本轮原结果图不可用/);
}
assert.equal(imageReads.length,0);assert.equal(byId.get('function-after-figure').hidden,true);
""")


def test_error_diagnostics_preserve_parameters_and_unknown_text_without_translating_user_data():
    javascript(dom_harness() + LANGUAGE_HELPERS + r"""
const suffix='客户字段:C:\\资料\\订单.json:request-abc';
state.error='function_memory_required_input_missing:'+suffix;
await studio.refresh();
for(const language of ['en','zh-CN','en']){
 setLanguage(language);
 const text=byId.get('error-text').textContent;
 assert.match(text,language==='en'?/required input value is missing.*Diagnostic:/:/缺少必填的输入值.*诊断：/);
 assert.ok(text.endsWith(state.error));
}
const translator=window.StudioMessages;
for(const language of ['en','zh-CN']){
 const future='function_memory_future_validation:'+suffix;
 const translated=translator.text(future,language);
 assert.notEqual(translated,future);assert.ok(translated.endsWith(future));
 for(const authored of ['客户任意批注','custom_unknown_code','Unmatched customer prose','这是我的 studio_image_changed 说明'])
  assert.equal(translator.text(authored,language),authored);
 assert.equal(translator.text(null,language),null);
}
const label='订单 “客户自填” C:\\资料\\订单.json';
const template='“'+label+'”仍需助手处理；已保留原始操作，不能直接回放。';
assert.ok(translator.text(template,'en').includes(label));
assert.match(translator.text(template,'en'),/assistant.*preserved.*cannot be replayed/);
assert.equal(translator.text(template,'zh-CN'),template);
assert.equal(translator.text(translator.text(template,'en'),'zh-CN'),template);
assert.equal(posts.length,0);
""")


@pytest.mark.parametrize("missing_function_id", [False, True])
def test_actual_controller_result_snapshot_translates_system_fallback_and_retains_identifiers(tmp_path, missing_function_id):
    from app.function_memory.studio import FunctionStudio
    from tests.test_function_studio_handoff import SharedSession, source_result

    session = SharedSession(tmp_path)
    studio = FunctionStudio(tmp_path, tmp_path, shared_session=session)
    image, outcome = source_result(session)
    if missing_function_id:
        del outcome["function_id"]
    else:
        # Even text identical to a generated title remains an authored identifier.
        outcome["function_id"] = "本轮固定功能"
    outcome["prepared_context"] = {"user_note": "这是本轮操作保留的原结果图，不代表应用此刻的画面。"}
    available = studio.state()
    image.unlink()
    unavailable = studio.state()
    assert available["function_result"]["evidence_status"] == "available"
    assert unavailable["function_result"]["evidence_status"] == "unavailable"
    assert bool(available["function_result"].get("title_generated")) is missing_function_id
    javascript(dom_harness() + function_result_harness() + LANGUAGE_HELPERS + """
const snapshots=SNAPSHOTS;
globalThis.Image=class{constructor(){this.naturalWidth=40;this.naturalHeight=20;}set src(value){queueMicrotask(()=>this.onload())}};
Object.assign(state,snapshots[0]);await studio.refresh();await waitForImage();
for(const language of ['en','zh-CN']){
 setLanguage(language);
 assert.match(byId.get('session-message').textContent,language==='en'?/assistant's current desktop task/:/助手当前的桌面任务/);
 assert.match(byId.get('function-evidence-status').textContent,language==='en'?/original result image saved from this run/:/这是本轮操作保留的原结果图/);
 assert.equal(byId.get('function-result-title').textContent,language==='en'&&GENERATED?'Function for this run':'本轮固定功能');
 assert.equal(byId.get('function-result-prepared').children[1].textContent,snapshots[0].function_result.prepared_context.user_note);
}
Object.assign(state,snapshots[1]);await studio.refresh();setLanguage('en');
assert.equal(byId.get('function-after-figure').hidden,true);
assert.match(byId.get('function-evidence-status').textContent,/original result image is unavailable/);
assert.equal(posts.length,0);
""".replace("SNAPSHOTS", json.dumps([available, unavailable], ensure_ascii=False))
       .replace("GENERATED", json.dumps(missing_function_id)))
    assert session.started == session.closed == 0


@pytest.mark.parametrize("count", [1, 2])
def test_teaching_summary_uses_singular_and_plural_for_saved_regions_and_agent_checks(count):
    javascript(dom_harness() + LANGUAGE_HELPERS + """
state.draft.definition={};
const frame={width:80,height:60};
state.draft.steps=Array.from({length:COUNT},(_,index)=>({step_id:'agent-'+index,kind:'click',label:'原核验步骤',result_instruction:'核对本轮客户数据'}))
 .concat(Array.from({length:COUNT},(_,index)=>({step_id:'saved-'+index,kind:'click',label:'原固定步骤',before:frame,after:frame,
 boxes:{target_bbox:[1,1,10,10],anchor_bbox:[20,1,10,10],after_bbox:[1,1,20,20]}})));
await studio.refresh();setLanguage('en');
assert.equal(byId.get('teaching-summary').textContent,COUNT===1?'1 agent check · 1 saved target':'2 agent checks · 2 saved targets');
setLanguage('zh-CN');assert.equal(byId.get('teaching-summary').textContent,'COUNT 步复用时由 Agent 核对 · COUNT 步已有保存选框');
""".replace("COUNT", str(count)))
