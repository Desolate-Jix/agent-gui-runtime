"""Offline frontend contracts; no browser, HTTP server or desktop is started."""
from html.parser import HTMLParser
import json
from pathlib import Path
import shutil
import subprocess

import pytest


WEB = Path(__file__).resolve().parents[1] / "app/function_memory/web"
NODE = shutil.which("node")


class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags = []

    def handle_starttag(self, tag, attributes):
        self.tags.append({"tag": tag, **dict(attributes)})


def page():
    result = Page()
    result.feed((WEB / "index.html").read_text(encoding="utf-8"))
    return result


def javascript(source):
    if NODE is None:
        pytest.skip("Node is unavailable; frontend pure-function checks need a JS engine")
    prelude = f"""
import fs from 'node:fs';
import assert from 'node:assert/strict';
const source = fs.readFileSync({json.dumps(str(WEB / 'studio.js'))}, 'utf8');
const ui = await import('data:text/javascript;base64,' + Buffer.from(source).toString('base64'));
"""
    result = subprocess.run([NODE, "--input-type=module", "-"], input=prelude + source,
                            text=True, encoding="utf-8", capture_output=True, timeout=15)
    assert result.returncode == 0, result.stdout + result.stderr


def test_page_loads_local_assets_has_valid_labels_and_defaults_input_authorization_off():
    tags = page().tags
    identifiers = [tag["id"] for tag in tags if "id" in tag]
    assert len(identifiers) == len(set(identifiers))
    assert all(tag["for"] in identifiers for tag in tags if tag["tag"] == "label" and "for" in tag)
    authorization = next(tag for tag in tags if tag.get("id") == "allow-actions")
    assert authorization["type"] == "checkbox" and "checked" not in authorization
    assert next(tag for tag in tags if tag.get("name") == "studio-token")["content"] == "__STUDIO_TOKEN__"
    scripts = [tag for tag in tags if tag["tag"] == "script"]
    assert [script["src"] for script in scripts] == ["/studio.js"]
    assert scripts[-1]["type"] == "module"
    stylesheet = next(tag for tag in tags if tag.get("rel") == "stylesheet")
    assert stylesheet["href"] == "/studio.css"
    for asset in [script["src"] for script in scripts] + [stylesheet["href"]]:
        assert (WEB / asset.removeprefix("/")).is_file()


def test_discard_confirmation_is_a_named_page_dialog_with_safe_default_focus():
    tags = page().tags
    dialog = next(tag for tag in tags if tag.get("id") == "discard-confirm-dialog")
    assert dialog["tag"] == "dialog"
    assert dialog["aria-labelledby"] == "discard-confirm-title"
    assert dialog["aria-describedby"] == "discard-confirm-message"
    cancel = next(tag for tag in tags if tag.get("id") == "discard-confirm-cancel")
    assert cancel["type"] == "button" and "autofocus" in cancel
    assert next(tag for tag in tags if tag.get("id") == "discard-confirm-accept")["type"] == "submit"
    assert "!confirm(" not in (WEB / "studio.js").read_text(encoding="utf-8")


@pytest.mark.parametrize("scale", [.25, .5, 1, 2, 3])
def test_drag_coordinates_roundtrip_to_same_original_pixels_at_display_scales(scale):
    javascript(f"""
const rect = {{left:83, top:49, width:1600*{scale}, height:1200*{scale}}};
const start = ui.imagePoint(83+123.25*{scale},49+201.5*{scale},rect,1600,1200);
const end = ui.imagePoint(83+537.1*{scale},49+803.2*{scale},rect,1600,1200);
assert.deepEqual(ui.boxFromPoints(start,end,1600,1200),[123,201,415,603]);
assert.deepEqual(ui.boxFromPoints(end,start,1600,1200),[123,201,415,603]);
""")


def test_canvas_edges_zero_area_and_keyboard_movement_preserve_image_bounds():
    javascript("""
const rect={left:100,top:100,width:400,height:300};
assert.deepEqual(ui.imagePoint(-50,999,rect,1600,1200),[0,1200]);
assert.deepEqual(ui.boxFromPoints([-20,0],[1700,1300],1600,1200),[0,0,1600,1200]);
assert.equal(ui.boxFromPoints([10,10],[10,10],80,60),null);
assert.equal(ui.validBox([1.5,0,20,20],80,60),false);
assert.equal(ui.validBox([true,0,20,20],80,60),false);
assert.equal(ui.validBox([70,50,20,20],80,60),false);
assert.deepEqual(ui.translateBox([10,12,20,15],-100,100,80,60),[0,45,20,15]);
assert.equal(ui.translateBox([10,12,200,15],1,1,80,60),null);
assert.throws(()=>ui.imagePoint(1,1,{left:0,top:0,width:0,height:10},80,60));
""")


def test_one_queue_serializes_reads_and_writes_and_never_retries_a_failed_action():
    javascript("""
const queue=ui.createRequestQueue(), trace=[];
let active=0, peak=0;
const operation=(name,fail=false)=>queue(async()=>{
  active++;peak=Math.max(peak,active);trace.push(name);
  await new Promise(resolve=>setTimeout(resolve,2));
  active--; if(fail)throw new Error('unknown result');return name;
});
const results=await Promise.allSettled([operation('state'),operation('submit',true),operation('read-original')]);
assert.equal(peak,1);assert.deepEqual(trace,['state','submit','read-original']);
assert.equal(results[1].status,'rejected');assert.equal(results[2].status,'fulfilled');
""")


def test_poll_merge_preserves_local_name_order_boxes_and_removal_but_accepts_new_recorded_steps():
    javascript("""
const original={draft_id:'one',title:'原名',goal:'原目标',agent_prepares:['旧准备'],business_checklist:['旧核对'],steps:[
  {step_id:'a',label:'a',boxes:{target_bbox:[1,1,5,5]}},
  {step_id:'b',label:'b',boxes:{target_bbox:[10,10,5,5]}}
]};
const local=structuredClone(original);local.title='本地名称';local.agent_prepares=['本地准备'];
local.steps=[local.steps[1]];local.steps[0].label='本地步骤';local.steps[0].boxes.target_bbox=[12,12,5,5];
const incoming=structuredClone(original);incoming.steps[1].after={url:'/real-after',width:80,height:60};
incoming.steps[1].preview={status:'matched'};incoming.steps.push({step_id:'c',label:'新示范',boxes:{}});
const merged=ui.mergeDraft(local,incoming,{dirty:true,editedSteps:['b'],removedSteps:['a']});
assert.equal(merged.title,'本地名称');assert.deepEqual(merged.agent_prepares,['本地准备']);
assert.deepEqual(merged.steps.map(s=>s.step_id),['b','c']);
assert.equal(merged.steps[0].label,'本地步骤');assert.deepEqual(merged.steps[0].boxes.target_bbox,[12,12,5,5]);
assert.equal(merged.steps[0].preview,undefined);assert.equal(merged.steps[0].after.url,'/real-after');
assert.deepEqual(original.steps[1].boxes.target_bbox,[10,10,5,5]);
assert.equal(ui.mergeDraft(local,{...incoming,draft_id:'other'},{dirty:true}).title,'原名');
""")


def test_run_values_use_declared_types_preserve_false_and_do_not_invent_missing_preparation():
    javascript("""
const specs=[{name:'text',label:'本次文字',type:'string',required:true},
 {name:'confirmed',type:'boolean',required:true},{name:'count',type:'integer',required:false}];
assert.deepEqual(ui.collectFieldValues(specs,{text:'  本次内容  ',confirmed:'false',count:'0'}),
 {text:'  本次内容  ',confirmed:false,count:0});
assert.throws(()=>ui.collectFieldValues(specs,{text:'内容'}),/confirmed/);
assert.throws(()=>ui.collectFieldValues(specs,{text:'内容',confirmed:'yes'}));
assert.throws(()=>ui.collectFieldValues(specs,{text:'内容',confirmed:true,count:'1.2'}));
assert.deepEqual(ui.collectFieldValues([],{}),{});
""")


def dom_harness():
    elements = [tag for tag in page().tags if "id" in tag or "data-action" in tag or "data-box" in tag]
    return """
const elements=ELEMENTS;
class Element {
  constructor(tag='div',attrs={}){this.tagName=tag;this.id=attrs.id||'';this.value='';this.content=attrs.content||'';
    this.checked=false;this.hidden=false;this.disabled=false;this.open=false;this.dataset={};this.children=[];this.listeners={};
    this.clientWidth=700;this.textContent='';Object.keys(attrs).filter(k=>k.startsWith('data-')).forEach(k=>this.dataset[k.slice(5)]=attrs[k]);}
  addEventListener(type,callback){(this.listeners[type]||=[]).push(callback)}
  fire(type){for(const callback of this.listeners[type]||[])callback({currentTarget:this,preventDefault(){}})}
  append(...children){this.children.push(...children)} replaceChildren(...children){this.children=[...children]}
  setAttribute(name,value){this[name]=value} removeAttribute(name){delete this[name]} get options(){return this.children}
  querySelector(selector){this.queries||={};return this.queries[selector]||=new Element(selector)}
  querySelectorAll(selector){const tags=selector.split(',').map(s=>s.trim().toLowerCase()),found=[];
    const visit=element=>{for(const child of element.children){if(tags.includes(child.tagName.toLowerCase()))found.push(child);visit(child)}};
    visit(this);return found} reportValidity(){return true} focus(){documentState.activeElement=this}
  showModal(){if(this.open)throw new Error('dialog already open');this.open=true}
  close(){if(!this.open)return;this.open=false;this.fire('close')}
  getContext(){return {clearRect(){},drawImage(){},fillRect(){},strokeRect(){},fillText(){},measureText(){return {width:30}}}}
}
const all=elements.map(attrs=>new Element(attrs.tag,attrs)), byId=new Map(all.filter(e=>e.id).map(e=>[e.id,e]));
const documentState={activeElement:null,getElementById:id=>byId.get(id),createElement:tag=>new Element(tag),
 querySelector:selector=>selector.includes('studio-token')?{content:'offline-test-token'}:null,
 querySelectorAll:selector=>selector==='[data-action]'?all.filter(e=>e.dataset.action):selector==='[data-box]'?all.filter(e=>e.dataset.box):[]};
globalThis.window={location:{href:'http://127.0.0.1:17670/',origin:'http://127.0.0.1:17670'},addEventListener(){}};
window.StudioCopy=ui.StudioCopy;
window.StudioMessages=ui.StudioMessages;
globalThis.confirm=()=>{throw new Error('native confirmation must never be used')};
const state={session:{status:'read_only',allow_actions:false},windows:[],memories:[],
 draft:{draft_id:'one',title:'原名称',goal:'真实完成状态',agent_prepares:['准备数据'],business_checklist:['核对结果'],dirty:false,
  steps:[{step_id:'a',label:'原步骤',kind:'click',click_kind:'single',before:null,after:null,boxes:{target_bbox:null,anchor_bbox:null,after_bbox:null}}]},
 recording:{state:'idle',event_count:0},run:null,actions:['connect','refresh','update_draft','save_draft'],
 run_fields:{inputs:[],prepared_context:[]}};
const posts=[];let postHandler=async body=>structuredClone(state);
globalThis.fetch=async(url,options={})=>{
 assert.equal(options.headers['X-Studio-Token'],'offline-test-token');
 if(options.method==='POST'){const body=JSON.parse(options.body);posts.push(body);return {ok:true,json:async()=>postHandler(body)}}
 assert.equal(url,'/api/state');return {ok:true,json:async()=>structuredClone(state)};
};
const studio=ui.mountStudio(documentState);
const tick=()=>new Promise(resolve=>setTimeout(resolve,0));
await tick();await tick();studio.stopPolling();
const button=action=>all.find(e=>e.dataset.action===action);
const finish=async()=>{for(let i=0;i<30&&studio.model.busy;i++)await tick();assert.equal(studio.model.busy,false)};
""".replace("ELEMENTS", json.dumps(elements, ensure_ascii=False))


def test_directory_warning_lists_unreadable_entries_then_clears_on_recovery():
    javascript(dom_harness() + """
state.unavailable_memories=[{memory_id:'broken'},{memory_id:'other',revision_sha256:'a'.repeat(64)}];
await studio.refresh();
const warning=byId.get('catalog-warning');
assert.equal(warning.hidden,false);assert.match(warning.textContent,/broken/);assert.match(warning.textContent,/other · aaaaaaaa/);
state.unavailable_memories=[];await studio.refresh();assert.equal(warning.hidden,true);assert.equal(warning.textContent,'');
""")


def test_actual_handlers_keep_unsaved_form_through_poll_and_manual_refresh():
    javascript(dom_harness() + """
byId.get('function-title').value='用户未保存的新名称';byId.get('function-title').fire('input');
assert.equal(studio.model.localDirty,true);
state.draft.title='服务器旧名称';state.recording.event_count=3;
await studio.refresh();
assert.equal(studio.model.draft.title,'用户未保存的新名称');
assert.equal(byId.get('function-title').value,'用户未保存的新名称');
assert.equal(byId.get('event-count').textContent,'3 个操作');
button('refresh').fire('click');await finish();
assert.deepEqual(posts.map(p=>p.action),['refresh']);
assert.equal(studio.model.draft.title,'用户未保存的新名称');assert.equal(studio.model.localDirty,true);
""")


def test_actual_handlers_do_not_resubmit_pending_actions_and_authorization_stays_explicit():
    javascript(dom_harness() + """
let release;postHandler=()=>new Promise(resolve=>release=resolve);
button('connect').fire('click');button('connect').fire('click');await tick();
assert.equal(posts.length,1);assert.equal(posts[0].allow_actions,false);
assert.equal(byId.get('allow-actions').checked,false);assert.equal(button('connect').disabled,true);
release(structuredClone(state));await finish();
state.actions=['refresh'];await studio.refresh();
assert.equal(button('connect').disabled,true);button('connect').fire('click');await tick();
assert.equal(posts.length,1);
""")


def test_failed_update_preserves_edits_and_reads_state_without_retrying_update_or_sending_save():
    javascript(dom_harness() + """
byId.get('function-title').value='需要保留的编辑';byId.get('function-title').fire('input');
postHandler=()=>{throw new Error('response unknown')};
button('save_draft').fire('click');await finish();
assert.deepEqual(posts.map(p=>p.action),['update_draft']);
assert.equal(studio.model.localDirty,true);assert.equal(studio.model.draft.title,'需要保留的编辑');
assert.equal(byId.get('function-title').value,'需要保留的编辑');assert.equal(byId.get('error-banner').hidden,false);
""")


def test_successful_flush_precedes_save_and_uses_latest_returned_draft_revision_binding():
    javascript(dom_harness() + """
state.draft.revision_sha256='a'.repeat(64);await studio.refresh();
byId.get('function-title').value='保存这个编辑';byId.get('function-title').fire('input');
postHandler=body=>{
 if(body.action==='update_draft'){
  assert.equal(body.draft_id,'one');assert.equal(body.revision_sha256,'a'.repeat(64));
  state.draft.title=body.title;state.draft.revision_sha256='b'.repeat(64);state.draft.dirty=true;
 }else if(body.action==='save_draft'){
  assert.equal(body.draft_id,'one');assert.equal(body.revision_sha256,'b'.repeat(64));state.draft.dirty=false;
 }else assert.fail('unexpected action');
 return structuredClone(state);
};
button('save_draft').fire('click');await finish();
assert.deepEqual(posts.map(p=>p.action),['update_draft','save_draft']);
assert.equal(studio.model.localDirty,false);assert.equal(studio.model.draft.title,'保存这个编辑');
""")


def test_completion_replacement_is_explicit_only_for_existing_definition_and_survives_poll():
    javascript(dom_harness() + """
assert.equal(byId.get('completion-choice').hidden,true);assert.equal(byId.get('replace-completion').checked,false);
state.draft.definition={schema_version:'function_memory.v2'};state.draft.revision_sha256='c'.repeat(64);
await studio.refresh();
assert.equal(byId.get('completion-choice').hidden,false);assert.equal(byId.get('replace-completion').checked,false);
byId.get('replace-completion').checked=true;byId.get('replace-completion').fire('change');await studio.refresh();
assert.equal(studio.model.draft.replace_completion,true);assert.equal(byId.get('replace-completion').checked,true);
button('update_draft').fire('click');await finish();
assert.equal(posts.length,1);assert.equal(posts[0].replace_completion,true);
assert.equal(posts[0].draft_id,'one');assert.equal(posts[0].revision_sha256,'c'.repeat(64));
""")


def test_recording_control_uses_current_draft_binding_with_null_revision_for_new_draft():
    javascript(dom_harness() + """
state.actions=['refresh','pause_recording'];state.recording.state='recording';await studio.refresh();
button('pause_recording').fire('click');await finish();
assert.deepEqual(posts,[{action:'pause_recording',draft_id:'one',revision_sha256:null}]);
""")


def test_other_tab_draft_change_keeps_unsaved_text_but_blocks_mutation_of_wrong_memory():
    javascript(dom_harness() + """
byId.get('function-title').value='A 的本地编辑';byId.get('function-title').fire('input');
state.draft={...state.draft,draft_id:'other',title:'B 功能'};await studio.refresh();
assert.equal(studio.model.draft.draft_id,'one');assert.equal(studio.model.draft.title,'A 的本地编辑');
assert.equal(button('save_draft').disabled,true);assert.equal(button('update_draft').disabled,true);
button('save_draft').fire('click');await finish();assert.deepEqual(posts,[]);
assert.equal(studio.model.localDirty,true);
""")


@pytest.mark.parametrize("action", ["cancel", "continue"])
def test_run_controls_bind_original_run_and_continue_wait_when_user_clicks(action):
    javascript(dom_harness() + f"""
state.actions=['refresh','{action}'];
state.run={{run_id:'original-run',status:'waiting',current_step_id:'a',history:[],wait:{{wait_id:'original-wait'}}}};
await studio.refresh();button('{action}').fire('click');
state.run={{run_id:'another-run',status:'running',history:[]}};
await finish();
assert.equal(posts.length,1);assert.equal(posts[0].run_id,'original-run');
assert.equal(posts[0].wait_id,{'"original-wait"' if action == 'continue' else 'undefined'});
""")


def test_continue_uses_original_caller_control_ticket_and_rejects_missing_ticket():
    javascript(dom_harness() + """
state.actions=['refresh','continue'];
state.run={run_id:'run',status:'waiting',caller_controls:{continue:{request:{wait_id:'ticket'}}}};
await studio.refresh();button('continue').fire('click');await finish();
assert.equal(posts[0].wait_id,'ticket');
state.run={run_id:'run',status:'waiting'};await studio.refresh();
assert.equal(button('continue').disabled,true);button('continue').fire('click');await finish();
assert.equal(posts.length,1);
""")


def diagnostic_run():
    return """
state.run={run_id:'original-run',status:'pending',runner_state:'waiting',current_step_id:'a',
 wait_reason:'verification_required',history:[],pending:{execution_request_id:'original-execution'},
 review_packet:{execution_request_id:'original-execution'},
 memory_diagnostic:{run_id:'original-run',step_id:'a',execution_request_id:'original-execution',
 action_executed:false,reason:'context_anchor_miss',details:[{role:'context_anchor',template_id:'original-template',
 matcher_status:'viewport_changed_relearn_required',expected_viewport:[1090,1368],actual_viewport:[2560,1377]}]}};
state.actions=['refresh','cancel'];
"""


def test_waiting_run_displays_bound_viewport_diagnostic_without_authorizing_or_submitting_input():
    javascript(dom_harness() + diagnostic_run() + """
await studio.refresh();
const message=byId.get('run-message').textContent;
assert.match(message,/窗口大小与教学时不同/);
assert.match(message,/1090×1368/);assert.match(message,/2560×1377/);
assert.match(message,/本步未输入/);assert.match(message,/原 Agent/);
assert.equal(button('continue').disabled,true);assert.equal(button('cancel').disabled,false);
assert.deepEqual(posts,[]);
state.run.status='cancelled';state.run.runner_state='cancelled';
state.run.pending=null;state.run.wait_reason=null;
await studio.refresh();assert.doesNotMatch(byId.get('run-message').textContent,/窗口大小与教学时不同|本步未输入/);
assert.deepEqual(posts,[]);
""")


@pytest.mark.parametrize("change", [
    "state.run.memory_diagnostic.run_id='other-run'",
    "state.run.memory_diagnostic.step_id='other-step'",
    "state.run.memory_diagnostic.execution_request_id='other-execution'",
    "state.run.review_packet.execution_request_id='other-execution'",
    "state.run.memory_diagnostic.action_executed=null",
    "state.run.memory_diagnostic.action_executed=true",
    "delete state.run.memory_diagnostic",
    "delete state.run.pending;delete state.run.review_packet",
])
def test_stale_unknown_or_legacy_diagnostics_do_not_claim_zero_input_or_window_change(change):
    javascript(dom_harness() + diagnostic_run() + change + ";" + """
await studio.refresh();
assert.match(byId.get('run-message').textContent,/原运行正在等待处理/);
assert.doesNotMatch(byId.get('run-message').textContent,/本步未输入|窗口大小与教学时不同/);
assert.equal(button('continue').disabled,true);assert.deepEqual(posts,[]);
""")


@pytest.mark.parametrize("detail", [
    {"matcher_status": "not_found", "expected_viewport": [1090, 1368], "actual_viewport": [1090, 1368]},
    {"matcher_status": "viewport_changed_relearn_required", "expected_viewport": [1090, 1368], "actual_viewport": [1090, 1368]},
    {"matcher_status": "viewport_changed_relearn_required", "expected_viewport": [True, 1368], "actual_viewport": [2560, 1377]},
    {"matcher_status": "viewport_changed_relearn_required", "actual_viewport": [2560, 1377]},
])
def test_same_size_or_incomplete_matcher_evidence_does_not_invent_resize_cause(detail):
    javascript(dom_harness() + diagnostic_run() + f"state.run.memory_diagnostic.details=[{json.dumps(detail)}];" + """
await studio.refresh();
assert.match(byId.get('run-message').textContent,/未找到教学时的定位参照/);
assert.doesNotMatch(byId.get('run-message').textContent,/窗口大小与教学时不同|恢复教学时的窗口大小/);
assert.deepEqual(posts,[]);
""")


@pytest.mark.parametrize("dismiss", ["cancel-button", "escape", "close"])
def test_unsaved_draft_confirmation_cancel_escape_or_close_preserves_all_edits(dismiss):
    javascript(dom_harness() + f"""
state.actions.push('new_draft');await studio.refresh();
byId.get('function-title').value='必须保留的本地名称';byId.get('function-title').fire('input');
button('new_draft').focus();button('new_draft').fire('click');await tick();
assert.equal(byId.get('discard-confirm-dialog').open,true);assert.equal(studio.model.confirming,true);
assert.equal(documentState.activeElement,byId.get('discard-confirm-cancel'));
assert.equal(posts.length,0);assert.equal(byId.get('new-draft-dialog').open,false);
if({json.dumps(dismiss)}==='cancel-button')byId.get('discard-confirm-cancel').fire('click');
else if({json.dumps(dismiss)}==='escape')byId.get('discard-confirm-dialog').fire('cancel');
else byId.get('discard-confirm-dialog').close();
await tick();
assert.equal(byId.get('discard-confirm-dialog').open,false);assert.equal(studio.model.confirming,false);
assert.equal(studio.model.draft.title,'必须保留的本地名称');assert.equal(studio.model.localDirty,true);
assert.equal(byId.get('function-title').value,'必须保留的本地名称');
assert.equal(byId.get('new-draft-dialog').open,false);assert.equal(posts.length,0);
assert.equal(documentState.activeElement,button('new_draft'));
""")


def test_confirmation_only_opens_new_form_and_repeated_confirmation_submits_new_draft_once():
    javascript(dom_harness() + """
state.actions.push('new_draft');await studio.refresh();
byId.get('function-title').value='原草稿本地内容';byId.get('function-title').fire('input');
button('new_draft').fire('click');button('new_draft').fire('click');await tick();
assert.equal(byId.get('discard-confirm-dialog').open,true);assert.equal(posts.length,0);
byId.get('discard-confirm-form').fire('submit');byId.get('discard-confirm-form').fire('submit');await tick();
assert.equal(byId.get('new-draft-dialog').open,true);assert.equal(posts.length,0);
assert.equal(studio.model.draft.title,'原草稿本地内容');assert.equal(studio.model.localDirty,true);
byId.get('new-title').value='新功能';byId.get('new-goal').value='新功能的完成状态';
postHandler=body=>{assert.equal(body.action,'new_draft');
 assert.deepEqual(body.previous_draft,{draft_id:'one',revision_sha256:null,draft_edit_token:null});
 state.draft={...state.draft,draft_id:'new',title:body.title,goal:body.goal};return structuredClone(state)};
byId.get('new-draft-form').fire('submit');byId.get('new-draft-form').fire('submit');await tick();await finish();
assert.deepEqual(posts.map(p=>p.action),['new_draft']);assert.equal(studio.model.draft.title,'新功能');
""")


def test_open_memory_waits_for_explicit_page_confirmation_and_uses_original_selected_target_once():
    javascript(dom_harness() + """
state.actions.push('open_memory');state.memories=[{memory_id:'first',revision_sha256:'a',title:'第一个功能',revisions:[
 {memory_id:'first',title:'第一个功能',revision_sha256:'a',status:'draft',step_count:1,latest_revision_sha256:'a',enabled_revision_sha256:null}]},
 {memory_id:'second',revision_sha256:'b',title:'第二个功能',revisions:[
 {memory_id:'second',title:'第二个功能',revision_sha256:'b',status:'draft',step_count:1,latest_revision_sha256:'b',enabled_revision_sha256:null}]}];await studio.refresh();
byId.get('memory-select').value='first';byId.get('memory-select').fire('change');
byId.get('function-title').value='需要保留到确认的编辑';byId.get('function-title').fire('input');
button('open_memory').fire('click');button('open_memory').fire('click');await tick();
assert.equal(posts.length,0);assert.equal(studio.model.localDirty,true);
byId.get('memory-select').value='second';byId.get('memory-select').fire('change');
postHandler=body=>{assert.equal(body.memory_id,'first');assert.equal(body.revision_sha256,'a');
 assert.deepEqual(body.previous_draft,{draft_id:'one',revision_sha256:null,draft_edit_token:null});
 state.draft={...state.draft,draft_id:'opened',title:'已打开第一个功能'};return structuredClone(state)};
byId.get('discard-confirm-form').fire('submit');byId.get('discard-confirm-form').fire('submit');await tick();await finish();
assert.deepEqual(posts.map(p=>p.action),['open_memory']);assert.equal(studio.model.localDirty,false);
assert.equal(studio.model.draft.title,'已打开第一个功能');
""")


def test_initial_new_draft_sends_an_explicit_empty_previous_binding():
    javascript(dom_harness() + """
state.draft=null;state.actions=['refresh','new_draft'];await studio.refresh();
button('new_draft').fire('click');await tick();
assert.equal(byId.get('new-draft-dialog').open,true);
byId.get('new-title').value='First function';byId.get('new-goal').value='Goal';
postHandler=body=>{assert.deepEqual(body.previous_draft,{draft_id:null,revision_sha256:null,draft_edit_token:null});return structuredClone(state)};
byId.get('new-draft-form').fire('submit');await finish();
assert.deepEqual(posts.map(body=>body.action),['new_draft']);
""")


def test_queued_open_keeps_the_confirmed_baseline_when_a_pending_read_discovers_an_edit():
    javascript(dom_harness() + """
state.draft.draft_edit_token='old-token';state.draft.revision_sha256='old-revision';
state.actions.push('open_memory');state.memories=[{memory_id:'target',title:'Target',revision_sha256:'target-revision',revisions:[
 {memory_id:'target',title:'Target',revision_sha256:'target-revision',status:'draft',step_count:1,latest_revision_sha256:'target-revision',enabled_revision_sha256:null}]}];
await studio.refresh();
byId.get('memory-select').value='target';byId.get('memory-select').fire('change');
let release,held=false;const originalFetch=globalThis.fetch;
globalThis.fetch=async(url,options={})=>{
 if(options.method==='POST'){
  const body=JSON.parse(options.body);posts.push(body);
  assert.deepEqual(body.previous_draft,{draft_id:'one',revision_sha256:'old-revision',draft_edit_token:'old-token'});
  assert.equal(body.revision_sha256,'target-revision');
  return {ok:false,json:async()=>({detail:'studio_draft_edit_conflict'})};
 }
 if(held)return originalFetch(url,options);
 held=true;return new Promise(resolve=>release=()=>resolve({ok:true,json:async()=>structuredClone(state)}));
};
const refreshing=studio.refresh();await tick();
button('open_memory').fire('click');
state.draft.title='Other page changed';state.draft.draft_edit_token='new-token';release();await refreshing;
await finish();globalThis.fetch=originalFetch;
assert.equal(posts.length,1);assert.equal(studio.model.draft.title,'Other page changed');
assert.match(byId.get('error-text').textContent,/其他页面已更新/);
""")


def test_discard_local_edits_requires_confirmation_and_never_posts_an_action():
    javascript(dom_harness() + """
byId.get('function-title').value='本地修改';byId.get('function-title').fire('input');
byId.get('discard-edits').fire('click');await tick();
assert.equal(byId.get('discard-confirm-dialog').open,true);assert.equal(studio.model.draft.title,'本地修改');
byId.get('discard-confirm-cancel').fire('click');await tick();
assert.equal(studio.model.localDirty,true);assert.equal(studio.model.draft.title,'本地修改');
byId.get('discard-edits').fire('click');byId.get('discard-confirm-form').fire('submit');await tick();
assert.equal(studio.model.localDirty,false);assert.equal(studio.model.draft.title,'原名称');
assert.deepEqual(posts,[]);
""")


def test_confirming_draft_switch_does_not_discard_when_other_tab_changed_the_current_draft():
    javascript(dom_harness() + """
state.actions.push('new_draft');await studio.refresh();
byId.get('function-title').value='A 的未保存内容';byId.get('function-title').fire('input');
button('new_draft').fire('click');await tick();
state.draft={...state.draft,draft_id:'other',title:'其他页面的 B'};await studio.refresh();
byId.get('discard-confirm-form').fire('submit');await tick();
assert.equal(byId.get('new-draft-dialog').open,false);assert.deepEqual(posts,[]);
assert.equal(studio.model.localDirty,true);assert.equal(studio.model.draft.title,'A 的未保存内容');
assert.equal(byId.get('error-banner').hidden,false);
""")


def test_retake_source_change_clears_old_coordinates_even_when_other_edits_are_unsaved():
    javascript("""
const local={draft_id:'d',title:'本地名称',steps:[{step_id:'same',label:'原步骤',
 source:{recording_id:'old',event_id:'old'},boxes:{target_bbox:[1,2,3,4]},preview:{status:'matched'}}]};
const incoming={draft_id:'d',title:'服务端名称',steps:[{step_id:'same',label:'原步骤',
 source:{recording_id:'new',event_id:'new'},before:{url:'/new'},boxes:{target_bbox:null,anchor_bbox:null,after_bbox:null}}]};
const merged=ui.mergeDraft(local,incoming,{dirty:true,editedSteps:['same']});
assert.equal(merged.title,'本地名称');assert.equal(merged.steps[0].source.event_id,'new');
assert.deepEqual(merged.steps[0].boxes,incoming.steps[0].boxes);assert.equal(merged.steps[0].preview,undefined);
assert.deepEqual(local.steps[0].boxes.target_bbox,[1,2,3,4]);
""")


def test_retake_begin_flushes_edits_once_and_uses_latest_draft_revision():
    javascript(dom_harness() + """
state.actions=['refresh','update_draft','begin_retake'];await studio.refresh();
byId.get('step-label').value='只重录所选一步';byId.get('step-label').fire('input');
postHandler=body=>{
 if(body.action==='update_draft'){state.draft.steps=body.steps;state.draft.revision_sha256='new-binding';}
 else {assert.equal(body.action,'begin_retake');assert.equal(body.step_id,'a');
  assert.equal(body.revision_sha256,'new-binding');state.draft.retake={retake_id:'round',step_id:'a',candidates:[],ready:false};
  state.actions=['refresh','stop_recording'];}
 return structuredClone(state);
};
button('begin_retake').fire('click');button('begin_retake').fire('click');await finish();
assert.deepEqual(posts.map(row=>row.action),['update_draft','begin_retake']);
assert.equal(studio.model.draft.steps[0].label,'只重录所选一步');assert.equal(byId.get('retake-panel').hidden,false);
assert.equal(button('confirm_retake').disabled,true);assert.equal(byId.get('allow-actions').checked,false);
button('stop_recording').fire('click');await finish();
assert.equal(posts.at(-1).retake_id,'round');assert.equal(posts.at(-1).step_id,'a');
""")


def retake_frontend_state():
    return """
const frame=role=>({url:'/api/images/'+role,width:80,height:60});
state.draft.retake={retake_id:'current-round',step_id:'a',recording_id:'current-recording',ready:true,
 message:'请选择一项成功记录',candidates:[{event_id:'first',receipt_sha256:'hash-first',before:frame('first-before'),after:frame('first-after')},
 {event_id:'second',receipt_sha256:'hash-second',before:frame('second-before'),after:frame('second-after')}]};
state.actions=['refresh','confirm_retake','cancel_retake'];
const originalFetch=globalThis.fetch;
const imageReads=[];
globalThis.fetch=async(url,options={})=>{
 if(url.startsWith('/api/images/')){
  assert.equal(options.headers['X-Studio-Token'],'offline-test-token');imageReads.push(url);
  return {ok:true,blob:async()=>new Blob(['offline image fixture'])};
 }
 return originalFetch(url,options);
};
globalThis.Image=class{constructor(){this.naturalWidth=80;this.naturalHeight=60;}set src(value){queueMicrotask(()=>this.onload())}};
await studio.refresh();
const chooseSecond=async()=>{const radio=byId.get('retake-candidates').children[1].children[0];
 radio.checked=true;radio.fire('change');for(let i=0;i<20&&!studio.model.retakeImagesReady;i++)await tick();};
"""


def test_retake_has_no_default_candidate_and_confirmation_replaces_only_explicitly_selected_event_once():
    javascript(dom_harness() + retake_frontend_state() + """
assert.equal(studio.model.retakeChoice,null);assert.equal(button('confirm_retake').disabled,true);
assert.equal(imageReads.length,0);button('confirm_retake').fire('click');await tick();assert.equal(posts.length,0);
await chooseSecond();assert.equal(studio.model.retakeImagesReady,true);
assert.deepEqual(imageReads,['/api/images/second-before','/api/images/second-after']);
assert.equal(byId.get('retake-comparison').hidden,false);
button('confirm_retake').fire('click');await tick();assert.equal(posts.length,0);
assert.equal(byId.get('discard-confirm-title').textContent,'替换这一步的示范？');
byId.get('discard-confirm-cancel').fire('click');await tick();assert.equal(posts.length,0);
assert.equal(studio.model.draft.steps[0].step_id,'a');
postHandler=body=>{
 assert.equal(body.action,'confirm_retake');assert.equal(body.retake_id,'current-round');
 assert.equal(body.step_id,'a');assert.equal(body.event_id,'second');assert.equal(body.receipt_sha256,'hash-second');
 assert.equal(body.draft_id,'one');assert.equal(body.revision_sha256,null);
 delete state.draft.retake;state.draft.draft_id='retaken-draft';state.draft.steps[0].source={recording_id:'new',event_id:'second'};
 state.draft.steps[0].boxes={target_bbox:null,anchor_bbox:null,after_bbox:null};state.draft.dirty=true;
 state.actions=['refresh','update_draft','save_draft'];return structuredClone(state);
};
button('confirm_retake').fire('click');await tick();byId.get('discard-confirm-form').fire('submit');
byId.get('discard-confirm-form').fire('submit');await tick();await finish();
assert.equal(posts.length,1);assert.equal(studio.model.draft.steps[0].source.event_id,'second');
assert.equal(studio.model.draft.draft_id,'retaken-draft');assert.equal(studio.model.localDirty,false);
assert.equal(studio.model.draft.steps[0].step_id,'a');assert.equal(byId.get('retake-panel').hidden,true);
assert.equal(studio.model.draft.steps[0].boxes.target_bbox,null);
""")


def test_changed_retake_candidate_while_confirmation_open_cannot_apply_old_selection():
    javascript(dom_harness() + retake_frontend_state() + """
await chooseSecond();button('confirm_retake').fire('click');await tick();
state.draft.retake.candidates[1].receipt_sha256='changed-source';await studio.refresh();
assert.equal(studio.model.retakeChoice,null);
byId.get('discard-confirm-form').fire('submit');await tick();await finish();
assert.equal(posts.length,0);assert.equal(studio.model.draft.steps[0].step_id,'a');
assert.equal(byId.get('error-banner').hidden,false);
""")


def test_retake_cancel_is_bound_to_original_round_and_keeps_original_step():
    javascript(dom_harness() + retake_frontend_state() + """
postHandler=body=>{assert.equal(body.action,'cancel_retake');assert.equal(body.retake_id,'current-round');
 assert.equal(body.step_id,'a');delete state.draft.retake;state.actions=['refresh'];return structuredClone(state)};
button('cancel_retake').fire('click');await finish();
assert.equal(posts.length,1);assert.equal(studio.model.draft.steps[0].label,'原步骤');
assert.equal(studio.model.draft.steps[0].source,undefined);assert.equal(byId.get('retake-panel').hidden,true);
""")


def test_retake_from_another_tab_does_not_drop_unsaved_local_function_text_when_cancelled():
    javascript(dom_harness() + """
byId.get('function-title').value='本地尚未应用的名称';byId.get('function-title').fire('input');
""" + retake_frontend_state() + """
postHandler=body=>{delete state.draft.retake;state.actions=['refresh','update_draft','save_draft'];return structuredClone(state)};
button('cancel_retake').fire('click');await finish();
assert.equal(posts.length,1);assert.equal(studio.model.localDirty,true);
assert.equal(studio.model.draft.title,'本地尚未应用的名称');assert.equal(byId.get('function-title').value,'本地尚未应用的名称');
""")


@pytest.mark.parametrize("kind", ['input_sequence'])
def test_retake_button_rejects_input_steps_with_plain_explanation(kind):
    javascript(dom_harness() + f"""
state.actions=['refresh','begin_retake'];
if({json.dumps(kind)}==='input_sequence'){{state.draft.steps[0].kind='input_sequence';state.draft.steps[0].parameter_name='query'}}
else if({json.dumps(kind)}==='double')state.draft.steps[0].click_kind='double';
else{{delete state.draft.steps[0].click_kind;state.draft.definition={{plan:{{steps:[{{step_id:'a',action:{{kind:'click',click_kind:'double'}}}}]}}}}}}
await studio.refresh();assert.equal(button('begin_retake').disabled,true);
assert.match(byId.get('retake-step-help').textContent,/文字输入暂不支持/);
button('begin_retake').fire('click');await finish();assert.equal(posts.length,0);
assert.equal(studio.model.draft.steps[0].parameter_name,{"'query'" if kind == 'input_sequence' else 'undefined'});
""")


def test_old_tab_rejected_update_preserves_text_and_requires_confirmed_new_source_and_fresh_boxes():
    javascript(dom_harness() + """
const oldBoxes={target_bbox:[1,1,10,10],anchor_bbox:[20,1,10,10],after_bbox:[1,1,10,10]};
state.draft.steps[0].before={width:80,height:60};state.draft.steps[0].after={width:80,height:60};
state.draft.steps[0].boxes=structuredClone(oldBoxes);
state.actions=['refresh','update_draft','save_draft','review_draft','trial'];await studio.refresh();
byId.get('function-title').value='旧页尚未保存的本地文字';byId.get('function-title').fire('input');
postHandler=body=>{
 assert.equal(body.action,'update_draft');assert.equal(body.draft_id,'one');
 assert.deepEqual(body.steps[0].boxes,oldBoxes);
 // Another page confirmed a retake after this page prepared its old request.
 state.draft.draft_id='retaken-draft';state.draft.dirty=true;
 state.draft.steps[0].source={recording_id:'new-recording',event_id:'new-event'};
 state.draft.steps[0].boxes={target_bbox:null,anchor_bbox:null,after_bbox:null};
 throw new Error('当前草稿已改变，请重新读取。');
};
button('save_draft').fire('click');await finish();
assert.deepEqual(posts.map(row=>row.action),['update_draft']);
assert.equal(studio.model.draft.draft_id,'one');assert.equal(studio.model.localDirty,true);
assert.equal(studio.model.draft.title,'旧页尚未保存的本地文字');
assert.equal(byId.get('function-title').value,'旧页尚未保存的本地文字');
assert.equal(state.draft.steps[0].boxes.target_bbox,null);
for(const action of ['update_draft','save_draft','review_draft','trial'])assert.equal(button(action).disabled,true);
await studio.refresh();assert.equal(studio.model.draft.draft_id,'one');
assert.equal(byId.get('function-title').value,'旧页尚未保存的本地文字');
button('save_draft').fire('click');await finish();assert.equal(posts.length,1);
byId.get('discard-edits').fire('click');await tick();
byId.get('discard-confirm-cancel').fire('click');await tick();
assert.equal(studio.model.draft.title,'旧页尚未保存的本地文字');assert.equal(studio.model.draft.draft_id,'one');
// Loading the changed source requires the existing explicit page confirmation.
byId.get('discard-edits').fire('click');await tick();
byId.get('discard-confirm-form').fire('submit');await tick();
assert.equal(studio.model.draft.draft_id,'retaken-draft');assert.equal(studio.model.localDirty,false);
assert.equal(studio.model.draft.steps[0].source.event_id,'new-event');
assert.deepEqual(studio.model.draft.steps[0].boxes,{target_bbox:null,anchor_bbox:null,after_bbox:null});
postHandler=body=>{assert.equal(body.action,'save_draft');assert.equal(body.draft_id,'retaken-draft');throw new Error('请重新框选新来源');};
button('save_draft').fire('click');await finish();assert.equal(posts.at(-1).action,'save_draft');
assert.equal(studio.model.draft.steps[0].boxes.target_bbox,null);
const freshBoxes={target_bbox:[2,3,12,11],anchor_bbox:[25,3,11,9],after_bbox:[3,4,13,10]};
for(const [key,values] of Object.entries(freshBoxes)){
 all.find(element=>element.dataset.box===key).fire('click');
 for(const [index,id] of ['box-x','box-y','box-w','box-h'].entries()){
  byId.get(id).value=String(values[index]);byId.get(id).fire('input');
 }
}
postHandler=body=>{
 assert.equal(body.draft_id,'retaken-draft');
 if(body.action==='update_draft'){assert.deepEqual(body.steps[0].boxes,freshBoxes);state.draft.steps[0].boxes=structuredClone(body.steps[0].boxes);}
 else{assert.equal(body.action,'save_draft');assert.deepEqual(state.draft.steps[0].boxes,freshBoxes);state.draft.dirty=false;}
 return structuredClone(state);
};
button('save_draft').fire('click');await finish();
assert.deepEqual(posts.slice(-2).map(row=>row.action),['update_draft','save_draft']);
assert.equal(studio.model.draft.dirty,false);assert.deepEqual(studio.model.draft.steps[0].boxes,freshBoxes);
assert.equal(studio.model.draft.steps[0].source.event_id,'new-event');
""")


def runtime_import_frontend_state():
    return """
state.draft.steps=[];
state.actions=['refresh','update_draft','save_draft','list_runtime_sessions','list_runtime_sources','import_runtime_steps'];
const sourceRows=[{execution_request_id:'z-earlier',status:'available',kind:'click',click_kind:'single',label:'打开菜单',
 source_fingerprint:'a'.repeat(64),completed_at:'2026-11-17T01:02:03+00:00',before:{width:80,height:60},after:{width:80,height:60}},
 {execution_request_id:'a-later',status:'available',kind:'input_sequence',label:'填写当前查询',parameter_required:true,
 source_fingerprint:'b'.repeat(64),modified_at:'2026-11-17T01:03:03+00:00',before:{width:80,height:60},after:{width:80,height:60}},
 {execution_request_id:'status-only',status:'unavailable',reason:'function_memory_original_input_not_successful',modified_at:'2026-11-17T01:04:03+00:00'}];
let importActionHandler=null;
postHandler=body=>{
 if(body.action==='list_runtime_sessions')state.runtime_import={sessions:[{session_id:'session-history',request_count:3,modified_at:'2026-11-17T01:04:03+00:00'}],session_id:null,sources:[]};
 else if(body.action==='list_runtime_sources'){assert.equal(body.session_id,'session-history');state.runtime_import={...state.runtime_import,session_id:body.session_id,sources:structuredClone(sourceRows)};}
 else if(importActionHandler)return importActionHandler(body);
 else assert.fail('unexpected input action '+body.action);
 return structuredClone(state);
};
await studio.refresh();
const openImport=async()=>{button('list_runtime_sessions').fire('click');await finish();await tick();
 assert.equal(byId.get('runtime-import-dialog').open,true);byId.get('runtime-session-select').value='session-history';
 byId.get('runtime-session-select').fire('change');await finish();};
const checkSource=index=>{const checkbox=byId.get('runtime-source-list').children[index].children[0];checkbox.checked=true;checkbox.fire('change');};
"""


def test_runtime_import_browsing_is_offline_available_first_explicit_and_cancellable_without_draft_change():
    javascript(dom_harness() + runtime_import_frontend_state() + """
byId.get('function-title').value='浏览期间保留的本地文字';byId.get('function-title').fire('input');
const original=structuredClone(studio.model.draft);
await openImport();
assert.equal(byId.get('runtime-source-list').children.length,2);
assert.equal(byId.get('runtime-unavailable').hidden,false);assert.equal(byId.get('runtime-unavailable').open,false);
assert.match(byId.get('runtime-unavailable-summary').textContent,/1 条不可用/);
assert.match(byId.get('runtime-unavailable-list').children[0].children[1].textContent,/输入结果未确认/);
assert.match(byId.get('runtime-source-list').children[0].children[1].children[1].textContent,/完成时间/);
assert.match(byId.get('runtime-source-list').children[1].children[1].children[1].textContent,/记录更新时间/);
assert.equal(studio.model.importSelected.size,0);assert.equal(button('import_runtime_steps').disabled,true);
checkSource(1);assert.equal(studio.model.importSelected.size,1);
byId.get('cancel-runtime-import').fire('click');
assert.equal(byId.get('runtime-import-dialog').open,false);assert.deepEqual(studio.model.draft,{...original,replace_completion:false});
assert.equal(studio.model.localDirty,true);assert.equal(byId.get('allow-actions').checked,false);
assert.deepEqual(posts.map(row=>row.action),['list_runtime_sessions','list_runtime_sources']);
assert.equal(posts.every(row=>row.draft_id==='one'&&row.revision_sha256===null),true);
""")


def test_runtime_import_confirmation_flushes_edits_and_adopts_rotated_draft_without_reusing_recorded_text():
    javascript(dom_harness() + runtime_import_frontend_state() + """
await openImport();checkSource(1);checkSource(0);
byId.get('function-title').value='保留这个功能名称';byId.get('function-title').fire('input');
button('import_runtime_steps').fire('click');await tick();
assert.equal(byId.get('discard-confirm-dialog').open,true);assert.equal(posts.length,2);
assert.equal(byId.get('discard-confirm-title').textContent,'导入已完成操作？');
byId.get('discard-confirm-cancel').fire('click');await tick();assert.equal(posts.length,2);
importActionHandler=body=>{
 if(body.action==='update_draft'){state.draft.title=body.title;state.draft.revision_sha256='e'.repeat(64);}
 else{
  assert.equal(body.action,'import_runtime_steps');assert.equal(body.draft_id,'one');assert.equal(body.revision_sha256,'e'.repeat(64));
  assert.equal(body.session_id,'session-history');assert.deepEqual(body.sources.map(row=>row.execution_request_id),['a-later','z-earlier']);
  assert.equal(body.sources[0].source_fingerprint,'b'.repeat(64));
  state.draft.draft_id='imported-draft';state.draft.dirty=true;
  state.draft.steps=sourceRows.filter(row=>row.status==='available').map((row,index)=>({step_id:'import-'+index,
   label:row.label,kind:row.kind,click_kind:row.click_kind,before:row.before,after:row.after,
   source:{kind:'runtime_receipt',session_id:'session-history',execution_request_id:row.execution_request_id,source_fingerprint:row.source_fingerprint},
   ...(row.parameter_required?{parameter_name:'text_1'}:{}),boxes:{target_bbox:null,anchor_bbox:null,after_bbox:null}}));
 }
 return structuredClone(state);
};
button('import_runtime_steps').fire('click');await tick();byId.get('discard-confirm-form').fire('submit');
byId.get('discard-confirm-form').fire('submit');await tick();await finish();await tick();
assert.deepEqual(posts.map(row=>row.action),['list_runtime_sessions','list_runtime_sources','update_draft','import_runtime_steps']);
assert.equal(studio.model.draft.draft_id,'imported-draft');assert.equal(studio.model.draft.title,'保留这个功能名称');
assert.equal(studio.model.localDirty,false);assert.equal(byId.get('runtime-import-dialog').open,false);
assert.deepEqual(studio.model.draft.steps.map(row=>row.source.execution_request_id),['z-earlier','a-later']);
assert.equal(studio.model.draft.steps[1].parameter_name,'text_1');assert.equal(studio.model.draft.steps[1].text,undefined);
assert.equal(byId.get('allow-actions').checked,false);assert.equal(posts.some(row=>row.action==='connect'),false);
""")


def test_changed_import_session_during_confirmation_cannot_import_the_old_selection():
    javascript(dom_harness() + runtime_import_frontend_state() + """
await openImport();checkSource(0);button('import_runtime_steps').fire('click');await tick();
state.runtime_import.session_id='another-history';state.runtime_import.sources=[];await studio.refresh();
byId.get('discard-confirm-form').fire('submit');await tick();await finish();
assert.equal(posts.length,2);assert.equal(studio.model.draft.steps.length,0);assert.equal(byId.get('error-banner').hidden,false);
""")


def run_parameter_harness():
    return """
state.run_fields={inputs:[{name:'query',label:'本次查询',type:'string',required:true}],
 prepared_context:[{name:'preparation_summary',label:'本次准备说明',type:'string',required:true}]};
state.actions=['refresh','trial','reuse'];await studio.refresh();
const currentInput=()=>byId.get('run-fields').children[0].children[1].children[0];
const currentPreparation=()=>byId.get('run-fields').children[1].children[1].children[0];
const fillRun=(value,preparation)=>{currentInput().value=value;currentInput().fire('input');currentPreparation().value=preparation;currentPreparation().fire('input');};
fillRun('A','准备A');
"""


@pytest.mark.parametrize("terminal", ['completed', 'failed', 'cancelled', 'stopped'])
def test_new_terminal_run_clears_parameters_once_and_next_value_survives_poll_until_its_own_run(terminal):
    javascript(dom_harness() + run_parameter_harness() + f"""
postHandler=body=>{{assert.equal(body.action,'trial');assert.deepEqual(body.inputs,{{query:'A'}});
 assert.deepEqual(body.prepared_context,{{preparation_summary:'准备A'}});
 state.run={{run_id:'run-A',status:{json.dumps(terminal)},history:[]}};return structuredClone(state)}};
button('trial').fire('click');await finish();
assert.deepEqual(studio.model.runValues,{{inputs:{{}},prepared_context:{{}}}});
assert.equal(currentInput().value,'');assert.equal(currentPreparation().value,'');
assert.match(byId.get('run-values-help').textContent,/已清空/);
fillRun('B','准备B');await studio.refresh();await studio.refresh();
assert.equal(currentInput().value,'B');assert.equal(currentPreparation().value,'准备B');
postHandler=body=>{{assert.equal(body.action,'reuse');assert.deepEqual(body.inputs,{{query:'B'}});
 assert.deepEqual(body.prepared_context,{{preparation_summary:'准备B'}});
 state.run={{run_id:'run-B',status:'running',history:[]}};return structuredClone(state)}};
button('reuse').fire('click');await finish();
assert.deepEqual(posts.map(body=>body.action),['trial','reuse']);assert.equal(currentInput().value,'B');
state.run.status={json.dumps(terminal)};await studio.refresh();
assert.equal(currentInput().value,'');assert.equal(currentPreparation().value,'');
fillRun('C','准备C');await studio.refresh();
assert.equal(currentInput().value,'C');assert.equal(currentPreparation().value,'准备C');
""")


@pytest.mark.parametrize("status", ['running', 'waiting', 'cancel_requested', 'result_unknown', 'blocked'])
def test_nonterminal_and_unknown_run_facts_preserve_this_round_values_and_never_retry(status):
    javascript(dom_harness() + run_parameter_harness() + f"""
postHandler=body=>{{state.run={{run_id:'unsettled-run',status:{json.dumps(status)},history:[]}};return structuredClone(state)}};
button('trial').fire('click');await finish();await studio.refresh();
assert.equal(currentInput().value,'A');assert.equal(currentPreparation().value,'准备A');
assert.deepEqual(studio.model.runValues,{{inputs:{{query:'A'}},prepared_context:{{preparation_summary:'准备A'}}}});
assert.equal(posts.length,1);assert.equal(studio.model.clearedRunIds.size,0);
""")


def test_failed_post_without_new_run_facts_preserves_values_but_later_original_terminal_fact_clears_once():
    javascript(dom_harness() + run_parameter_harness() + """
postHandler=()=>{throw new Error('original response unknown')};
button('trial').fire('click');await finish();await studio.refresh();
assert.equal(posts.length,1);assert.equal(currentInput().value,'A');assert.equal(currentPreparation().value,'准备A');
state.run={status:'completed',history:[]};await studio.refresh();
assert.equal(currentInput().value,'A');assert.equal(studio.model.clearedRunIds.size,0);
state.run={run_id:'original-run',status:'completed',history:[]};await studio.refresh();
assert.equal(currentInput().value,'');assert.equal(currentPreparation().value,'');
fillRun('B','准备B');await studio.refresh();
assert.equal(currentInput().value,'B');assert.equal(currentPreparation().value,'准备B');assert.equal(posts.length,1);
""")


def test_synchronous_trial_completion_then_enable_requires_new_values_for_reuse_and_keeps_revision():
    javascript(dom_harness() + run_parameter_harness() + """
state.draft.revision_sha256='same-revision';await studio.refresh();
postHandler=body=>{
 if(body.action==='trial'){state.run={run_id:'sync-trial',status:'completed',history:[],can_enable:true};state.actions=['refresh','enable'];}
 else if(body.action==='enable')state.actions=['refresh','reuse'];
 else{assert.equal(body.action,'reuse');assert.deepEqual(body.inputs,{query:'B'});assert.deepEqual(body.prepared_context,{preparation_summary:'准备B'});state.run={run_id:'reuse-B',status:'running',history:[]};}
 return structuredClone(state);
};
button('trial').fire('click');await finish();button('enable').fire('click');await finish();
assert.equal(currentInput().value,'');button('reuse').fire('click');await finish();
assert.deepEqual(posts.map(row=>row.action),['trial','enable']);
fillRun('B','准备B');await studio.refresh();button('reuse').fire('click');await finish();
assert.deepEqual(posts.map(row=>row.action),['trial','enable','reuse']);
assert.equal(posts[0].revision_sha256,posts[2].revision_sha256);
""")


def memory_revision_harness():
    return """
const A='a'.repeat(64), B='b'.repeat(64), C='c'.repeat(64), D='d'.repeat(64);
const memory=(memory_id,title,latest,enabled,versions)=>({memory_id,title,revision_sha256:latest,status:'draft',step_count:1,
 revisions:versions.map(([revision_sha256,status])=>({memory_id,title,revision_sha256,status,step_count:1,
 latest_revision_sha256:latest,enabled_revision_sha256:enabled}))});
state.memories=[memory('alpha','功能一',B,A,[[A,'enabled'],[B,'draft'],[C,'reviewed']]),
 memory('beta','功能二',D,D,[[D,'enabled']])];state.actions.push('open_memory');await studio.refresh();
const chooseMemory=id=>{byId.get('memory-select').value=id;byId.get('memory-select').fire('change')};
const chooseRevision=id=>{byId.get('memory-version').value=id;byId.get('memory-version').fire('change')};
"""


def test_memory_picker_defaults_to_enabled_revision_while_newer_draft_exists_and_submits_that_exact_version():
    javascript(dom_harness() + memory_revision_harness() + """
chooseMemory('alpha');assert.equal(byId.get('memory-version').value,A);
const options=byId.get('memory-version').options;
assert.match(options.find(row=>row.value===A).textContent,/正在使用/);
assert.match(options.find(row=>row.value===B).textContent,/最新保存/);
assert.match(options.find(row=>row.value===C).textContent,/历史版本/);
postHandler=body=>{assert.equal(body.action,'open_memory');assert.equal(body.memory_id,'alpha');assert.equal(body.revision_sha256,A);return structuredClone(state)};
button('open_memory').fire('click');await finish();assert.equal(posts.length,1);
""")


def test_explicit_latest_draft_choice_survives_poll_and_function_switch_does_not_mix_versions():
    javascript(dom_harness() + memory_revision_harness() + """
chooseMemory('alpha');chooseRevision(B);
state.windows=[{handle:1,process_id:2,title:'窗口列表变化'}];await studio.refresh();
assert.equal(byId.get('memory-version').value,B);
chooseMemory('beta');assert.equal(byId.get('memory-version').value,D);
assert.equal(byId.get('memory-version').options.filter(row=>row.value).length,1);
assert.match(byId.get('memory-version').options.find(row=>row.value===D).textContent,/正在使用 · 最新保存/);
chooseMemory('alpha');assert.equal(byId.get('memory-version').value,B);
postHandler=body=>{assert.equal(body.memory_id,'alpha');assert.equal(body.revision_sha256,B);return structuredClone(state)};
button('open_memory').fire('click');await finish();assert.equal(posts.length,1);
""")


def test_version_picker_uses_latest_without_enabled_and_refuses_missing_or_foreign_options():
    javascript(dom_harness() + memory_revision_harness() + """
assert.equal(button('open_memory').disabled,true);button('open_memory').fire('click');await finish();assert.equal(posts.length,0);
state.memories=[memory('alpha','未启用功能',B,null,[[A,'reviewed'],[B,'draft']])];await studio.refresh();
chooseMemory('alpha');assert.equal(byId.get('memory-version').value,B);
chooseRevision('');assert.equal(button('open_memory').disabled,true);
state.windows=[{handle:9,process_id:2,title:'刷新'}];await studio.refresh();assert.equal(byId.get('memory-version').value,'');
button('open_memory').fire('click');await finish();assert.equal(posts.length,0);
chooseRevision(D);assert.equal(button('open_memory').disabled,true);button('open_memory').fire('click');await finish();assert.equal(posts.length,0);
chooseRevision(A);assert.equal(button('open_memory').disabled,false);
""")


def test_history_revision_notice_uses_top_level_state_and_preserves_unsaved_local_text():
    javascript(dom_harness() + """
byId.get('function-title').value='尚未应用的本地名称';byId.get('function-title').fire('input');
state.revision_read_only=true;state.revision_message='历史已启用版本可继续运行；请选择最新保存版再修改。';
state.actions=['refresh','preview_step','trial','reuse'];await studio.refresh();
assert.equal(byId.get('revision-message').hidden,false);assert.match(byId.get('revision-message').textContent,/最新保存版再修改/);
assert.equal(byId.get('function-title').disabled,true);assert.equal(byId.get('function-title').value,'尚未应用的本地名称');
assert.equal(studio.model.localDirty,true);assert.equal(studio.model.draft.title,'尚未应用的本地名称');assert.equal(posts.length,0);
""")


def save_picker_harness():
    return memory_revision_harness() + """
state.memories=[memory('alpha','原功能',A,A,[[A,'enabled']])];
state.draft.memory_id='alpha';state.draft.revision_sha256=A;
state.draft.steps[0].after={width:2560,height:1377};
state.draft.steps[0].boxes.after_bbox=[107,22,219,89];
state.actions.push('preview_step');await studio.refresh();chooseMemory('alpha');
const applyUpdate=body=>{
 state.draft.title=body.title;state.draft.steps[0].boxes=structuredClone(body.steps[0].boxes);state.draft.dirty=true;
};
const completeSave=()=>{
 state.draft.revision_sha256=B;state.draft.dirty=false;
 state.memories=[memory('alpha',state.draft.title,B,A,[[B,'draft'],[A,'enabled']])];
};
const editTitleAndAfter=()=>{
 byId.get('function-title').value='修改名称并保存';byId.get('function-title').fire('input');
 all.find(row=>row.dataset.box==='after_bbox').fire('click');
 byId.get('box-x').value='108';byId.get('box-x').fire('input');
 byId.get('box-w').value='218';byId.get('box-w').fire('input');
};
"""


@pytest.mark.parametrize("response_has_state", [False, True])
def test_successful_save_aligns_picker_with_new_editor_revision_after_real_edit_preview_events(response_has_state):
    javascript(dom_harness() + save_picker_harness() + """
editTitleAndAfter();
postHandler=body=>{
 if(body.action==='update_draft')applyUpdate(body);
 else if(body.action==='preview_step')state.draft.steps[0].preview={target_resolution:{status:'matched'}};
 else if(body.action==='save_draft'){
  assert.equal(body.revision_sha256,A);completeSave();
  return RESPONSE_HAS_STATE?structuredClone(state):{status:'ok'};
 }else assert.fail('unexpected action');
 return structuredClone(state);
};
button('preview_step').fire('click');await finish();
assert.equal(studio.model.draft.steps[0].preview.target_resolution.status,'matched');
button('save_draft').fire('click');await finish();
assert.deepEqual(posts.map(row=>row.action),['update_draft','preview_step','save_draft']);
assert.equal(studio.model.draft.revision_sha256,B);assert.equal(studio.model.draft.title,'修改名称并保存');
assert.deepEqual(studio.model.draft.steps[0].boxes.after_bbox,[108,22,218,89]);
assert.equal(byId.get('memory-select').value,'alpha');assert.equal(byId.get('memory-version').value,B);
assert.match(byId.get('memory-version').options.find(row=>row.value===B).textContent,/最新保存/);
assert.equal(byId.get('function-title').disabled,false);assert.equal(studio.model.localDirty,false);
""".replace("RESPONSE_HAS_STATE", str(response_has_state).lower()))


@pytest.mark.parametrize("external_change", ["poll", "save", "enable"])
def test_poll_or_other_client_library_changes_preserve_explicit_revision_choice(external_change):
    javascript(dom_harness() + save_picker_harness() + """
postHandler=body=>{assert.equal(body.action,'save_draft');completeSave();return structuredClone(state)};
button('save_draft').fire('click');await finish();chooseRevision(A);
if(EXTERNAL_CHANGE==='poll')state.windows=[{handle:1,process_id:2,title:'窗口列表变化'}];
else {
 state.memories=[memory('alpha','其他客户端名称',C,EXTERNAL_CHANGE==='enable'?C:A,
  [[C,EXTERNAL_CHANGE==='enable'?'enabled':'draft'],[B,'draft'],[A,'reviewed']])];
 if(EXTERNAL_CHANGE==='save')state.draft.revision_sha256=C;
}
await studio.refresh();
assert.equal(byId.get('memory-select').value,'alpha');assert.equal(byId.get('memory-version').value,A);
assert.equal(posts.length,1);
""".replace("EXTERNAL_CHANGE", json.dumps(external_change)))


@pytest.mark.parametrize("failure", ["update_draft", "save_draft"])
def test_failed_save_preserves_picker_and_unsaved_title_and_region(failure):
    javascript(dom_harness() + save_picker_harness() + """
editTitleAndAfter();
postHandler=body=>{
 if(body.action===FAILURE)throw new Error('synthetic save rejected');
 if(body.action==='update_draft')applyUpdate(body);else assert.fail('unexpected action');
 return structuredClone(state);
};
button('save_draft').fire('click');await finish();
assert.deepEqual(posts.map(row=>row.action),FAILURE==='update_draft'?['update_draft']:['update_draft','save_draft']);
assert.equal(studio.model.draft.revision_sha256,A);assert.equal(byId.get('memory-version').value,A);
assert.equal(studio.model.draft.title,'修改名称并保存');assert.equal(byId.get('function-title').value,'修改名称并保存');
assert.deepEqual(studio.model.draft.steps[0].boxes.after_bbox,[108,22,218,89]);
assert.equal(studio.model.localDirty||studio.model.draft.dirty,true);assert.equal(byId.get('error-banner').hidden,false);
""".replace("FAILURE", json.dumps(failure)))


def test_first_successful_save_selects_new_memory_and_its_saved_revision():
    javascript(dom_harness() + memory_revision_harness() + """
state.memories=[];state.draft.memory_id='new-function';state.draft.revision_sha256=null;
state.draft.title='第一次保存';state.draft.dirty=true;await studio.refresh();
assert.equal(byId.get('memory-select').value,'');
postHandler=body=>{
 assert.equal(body.action,'save_draft');assert.equal(body.revision_sha256,null);
 state.draft.revision_sha256=A;state.draft.dirty=false;
 state.memories=[memory('new-function','第一次保存',A,null,[[A,'draft']])];return structuredClone(state);
};
button('save_draft').fire('click');await finish();
assert.equal(studio.model.draft.revision_sha256,A);assert.equal(byId.get('memory-select').value,'new-function');
assert.equal(byId.get('memory-version').value,A);assert.equal(posts.length,1);
""")


def function_result_harness():
    return """
const resultFor=(run_id='source-run',title='原功能的冻结标题')=>({run_id,title,memory_id:'source-memory',revision_sha256:'a'.repeat(64),
 status:'fixed_ui_sequence_completed',fixed_ui_sequence_completed:true,checklist:['核对原功能的数据范围','核对原功能结果'],
 prepared_context:{preparation_summary:'原运行的数据准备'},after:{url:'/api/images/'+run_id,width:80,height:60},
 evidence_status:'available',evidence_message:'本轮原后图已绑定原证据',handoff:null,handoff_error:null});
state.function_result=resultFor();state.run={run_id:'source-run',status:'completed',history:[]};
state.draft.memory_id='editing-memory';state.draft.revision_sha256='b'.repeat(64);
state.draft.business_checklist=['当前草稿的其他核验事项'];
const originalFetch=globalThis.fetch, imageReads=[], decodedImages=[], createdURLs=[], revokedURLs=[];
const imageControl={delayDecode:false,reject:false};
const realCreateURL=URL.createObjectURL,realRevokeURL=URL.revokeObjectURL;
URL.createObjectURL=blob=>{const value=realCreateURL(blob);createdURLs.push(value);return value};
URL.revokeObjectURL=value=>{revokedURLs.push(value);realRevokeURL(value)};
globalThis.fetch=async(url,options={})=>{
 if(url.startsWith('/api/images/')){
  assert.equal(options.headers['X-Studio-Token'],'offline-test-token');assert.equal(options.credentials,'same-origin');
  imageReads.push(url);return {ok:!imageControl.reject,blob:async()=>new Blob(['original result PNG fixture'])};
 }
 return originalFetch(url,options);
};
globalThis.Image=class{constructor(){this.naturalWidth=80;this.naturalHeight=60;}set src(value){this.source=value;decodedImages.push(this);if(!imageControl.delayDecode)queueMicrotask(()=>this.onload())}};
const visibleImage=()=>byId.get('function-after-figure').hidden===false;
const waitForImage=async()=>{for(let i=0;i<20&&!visibleImage();i++)await tick();assert.equal(visibleImage(),true)};
const textOf=element=>[element.textContent,...element.children.map(textOf)].join(' ');
"""


def test_completed_function_result_uses_frozen_title_checklist_and_original_image_and_still_requires_main():
    javascript(dom_harness() + function_result_harness() + """
await studio.refresh();await waitForImage();
assert.equal(byId.get('function-result-panel').hidden,false);
assert.equal(byId.get('function-result-title').textContent,'原功能的冻结标题');
assert.match(byId.get('function-result-message').textContent,/助手还需要检查结果是否符合这次任务/);
assert.deepEqual(byId.get('function-result-checklist').children.map(row=>row.textContent),['核对原功能的数据范围','核对原功能结果']);
assert.equal(textOf(byId.get('function-result-prepared')).includes('原运行的数据准备'),true);
assert.match(byId.get('function-result-context').textContent,/与当前编辑内容分开/);
const nodes=byId.get('function-handoff-flow').children;
assert.equal(nodes.length,2);assert.equal(nodes[0].children[0].children[0].textContent,'固定功能');
assert.equal(nodes[1].children[0].children[0].textContent,'原 Agent 判断');
assert.equal(textOf(byId.get('function-result-panel')).includes('业务成功'),false);
assert.equal(byId.get('function-after-image').src,createdURLs[0]);
assert.deepEqual(imageReads,['/api/images/source-run']);await studio.refresh();assert.equal(imageReads.length,1);
assert.equal(posts.length,0);
""")


@pytest.mark.parametrize("status", ['waiting','result_unknown','verification_required','completed'])
def test_unconfirmed_function_result_never_uses_archived_image_or_claims_ui_or_business_success(status):
    javascript(dom_harness() + function_result_harness() + f"""
state.function_result.status={json.dumps(status)};state.function_result.fixed_ui_sequence_completed=false;
state.function_result.after=null;state.function_result.evidence_status='unavailable';state.function_result.evidence_message='原图缺失，等待原 Agent 核对';
state.run.status={json.dumps(status)};
state.draft.steps[0].after={{url:'/api/images/archive-after',width:80,height:60}};
await studio.refresh();await tick();
assert.equal(visibleImage(),false);assert.equal(byId.get('function-after-image').src,undefined);
assert.match(byId.get('function-result-badge').textContent,/尚未确认完成/);
assert.match(byId.get('function-evidence-status').textContent,/原图缺失/);
assert.equal(imageReads.length,0);assert.equal(posts.length,0);
""")


def test_switching_edit_draft_preserves_only_the_frozen_run_image_and_checklist():
    javascript(dom_harness() + function_result_harness() + """
await studio.refresh();await waitForImage();const originalImage=byId.get('function-after-image').src;
state.draft={...state.draft,draft_id:'another-draft',memory_id:'another-memory',title:'正在编辑另一功能',business_checklist:['另一功能的核验事项']};
await studio.refresh();assert.equal(byId.get('function-after-image').src,originalImage);
assert.equal(byId.get('function-result-title').textContent,'原功能的冻结标题');
assert.deepEqual(byId.get('function-result-checklist').children.map(row=>row.textContent),['核对原功能的数据范围','核对原功能结果']);
assert.match(byId.get('function-result-context').textContent,/与当前编辑内容分开/);
assert.equal(imageReads.length,1);assert.equal(posts.length,0);
""")


def test_switching_run_ignores_late_original_image_decode_and_never_reuses_previous_checklist():
    javascript(dom_harness() + function_result_harness() + """
imageControl.delayDecode=true;await studio.refresh();
for(let i=0;i<20&&decodedImages.length<1;i++)await tick();assert.equal(decodedImages.length,1);
state.function_result=resultFor('next-run','下一轮冻结功能');state.function_result.checklist=['只核对下一轮结果'];
state.run={run_id:'next-run',status:'completed',history:[]};await studio.refresh();
for(let i=0;i<20&&decodedImages.length<2;i++)await tick();assert.equal(decodedImages.length,2);
decodedImages[0].onload();await tick();
assert.equal(visibleImage(),false);assert.equal(byId.get('function-after-image').src,undefined);
assert.deepEqual(byId.get('function-result-checklist').children.map(row=>row.textContent),['只核对下一轮结果']);
decodedImages[1].onload();await waitForImage();assert.equal(byId.get('function-after-image').src,createdURLs[1]);
assert.equal(revokedURLs.includes(createdURLs[0]),true);assert.equal(posts.length,0);
""")


def test_changed_or_unreadable_original_image_is_cleared_without_archive_fallback():
    javascript(dom_harness() + function_result_harness() + """
await studio.refresh();await waitForImage();const originalURL=byId.get('function-after-image').src;
state.function_result.after=null;state.function_result.evidence_status='unavailable';state.function_result.evidence_message='原PNG已改变，原证据不可用';
await studio.refresh();assert.equal(visibleImage(),false);assert.equal(byId.get('function-after-image').src,undefined);
assert.match(byId.get('function-evidence-status').textContent,/原PNG已改变/);assert.equal(revokedURLs.includes(originalURL),true);
imageControl.reject=true;state.function_result=resultFor('changed-during-fetch');state.run={run_id:'changed-during-fetch',status:'completed',history:[]};
await studio.refresh();for(let i=0;i<10;i++)await tick();
assert.equal(visibleImage(),false);assert.equal(byId.get('function-after-image').src,undefined);
assert.match(byId.get('function-evidence-status').textContent,/不可读或已改变/);assert.equal(posts.length,0);
state.function_result=null;await studio.refresh();
assert.equal(byId.get('function-result-panel').hidden,true);assert.equal(byId.get('function-result-checklist').children.length,0);
""")


@pytest.mark.parametrize("decision,status,label", [('wait','wait','原 Agent 决定等待'),('stop','stopped','原 Agent 已结束交接'),('next','next_ready','下一步已准备，尚未执行')])
def test_handoff_records_show_reason_and_preparation_only_without_submitting_actions(decision,status,label):
    javascript(dom_harness() + function_result_harness() + f"""
state.function_result.after=null;state.function_result.evidence_status='unavailable';
state.function_result.handoff={{schema_version:'function_handoff.v1',source_run_id:'source-run',runner_state:'completed',basis_sha256:'f'.repeat(64),
 allowed_decisions:['next','wait','stop'],caller_controls:{{}},choices:[{{choice_id:'next-function',memory_id:'next-memory',revision_sha256:'c'.repeat(64),status:'available',mapping:{{}}}}],
 decision_history:[{{decision_id:'original-decision',decision:{json.dumps(decision)},reason:'原 Agent 记录的明确原因',status:{json.dumps(status)},next_request_id:{"'prepared-request'" if decision == 'next' else 'null'}}}]}};
await studio.refresh();await studio.refresh();
assert.equal(byId.get('function-agent-message').textContent,{json.dumps(label)});
const history=byId.get('function-decision-history').children;assert.equal(history.length,1);
assert.equal(history[0].children[1].textContent,'原 Agent 记录的明确原因');
assert.equal(byId.get('function-next-choices').children.length,1);
if({json.dumps(decision)}==='next')assert.match(history[0].children[0].textContent,/尚未执行/);
assert.equal(posts.length,0);assert.equal(imageReads.length,0);
""")


def test_handoff_for_another_source_run_or_failed_handoff_read_does_not_reuse_previous_choices():
    javascript(dom_harness() + function_result_harness() + """
state.function_result.after=null;state.function_result.evidence_status='unavailable';
state.function_result.handoff={source_run_id:'different-source',runner_state:'next_ready',allowed_decisions:['next'],choices:[{choice_id:'old-choice',memory_id:'old',revision_sha256:'d'}],decision_history:[]};
await studio.refresh();assert.equal(byId.get('function-handoff-error').hidden,false);
assert.match(byId.get('function-handoff-error').textContent,/本轮运行不匹配/);
assert.equal(byId.get('function-next-choices').children.length,0);
state.function_result.handoff.source_run_id='source-run';state.function_result.handoff_error='原交接记录暂不可读';
await studio.refresh();assert.equal(byId.get('function-next-choices').children.length,0);
assert.equal(byId.get('function-handoff-error').textContent,'原交接记录暂不可读');assert.equal(posts.length,0);
""")


@pytest.mark.parametrize("status,allowed,message", [('ready',True,'原Agent共享会话已就绪'),('not_started',False,'等待原Agent启动运行会话'),('read_only',False,'原Agent共享会话当前只读')])
def test_shared_session_hides_connection_and_permission_controls_and_never_opens_another_session(status,allowed,message):
    javascript(dom_harness() + f"""
state.session={{status:{json.dumps(status)},shared_session:true,allow_actions:{str(allowed).lower()},message:{json.dumps(message)}}};state.actions=['refresh'];
await studio.refresh();
assert.equal(byId.get('input-authorization-choice').hidden,true);assert.equal(byId.get('connect-session').hidden,true);
assert.equal(byId.get('session-message').textContent,{json.dumps(message)});assert.equal(byId.get('allow-actions').checked,false);
button('connect').fire('click');await finish();await studio.refresh();assert.equal(posts.length,0);
state.session={{status:'disconnected',shared_session:false,allow_actions:false}};state.actions=['refresh','connect'];await studio.refresh();
assert.equal(byId.get('input-authorization-choice').hidden,false);assert.equal(byId.get('connect-session').hidden,false);
button('connect').fire('click');await finish();assert.deepEqual(posts,[{{action:'connect',allow_actions:false}}]);
""")


def test_source_runner_waiting_is_not_misrepresented_as_an_agent_wait_decision():
    javascript(dom_harness() + function_result_harness() + """
state.function_result.status='result_unknown';state.function_result.fixed_ui_sequence_completed=false;
state.function_result.after=null;state.function_result.evidence_status='unavailable';state.run.status='waiting';
state.function_result.handoff={source_run_id:'source-run',runner_state:'waiting',allowed_decisions:['wait','stop'],choices:[
 {choice_id:'disabled-next',memory_id:'next-memory',revision_sha256:'c'.repeat(64),status:'unavailable',reason:'原修订已停用'}],decision_history:[]};
await studio.refresh();
assert.equal(byId.get('function-agent-message').textContent,'等待原结果明确');
assert.equal(byId.get('function-decision-history').children.length,0);
assert.match(byId.get('function-next-choices').children[0].textContent,/暂不可用：原修订已停用/);
assert.equal(posts.length,0);
""")


def test_review_completed_runner_waiting_keeps_parameters_until_original_continue_settles_once():
    javascript(dom_harness() + run_parameter_harness() + """
state.run={run_id:'reviewed-run',status:'completed',runner_state:'waiting',wait:{wait_id:'original-wait'},
 active_command_id:null,caller_controls:{continue:{request:{run_id:'reviewed-run',wait_id:'original-wait'}}},history:[]};
state.actions=['refresh','continue'];await studio.refresh();
assert.equal(currentInput().value,'A');assert.equal(currentPreparation().value,'准备A');
assert.match(byId.get('run-values-help').textContent,/尚未完成结算/);
assert.equal(studio.model.clearedRunIds.size,0);
state.run.runner_state='completed';await studio.refresh();
assert.equal(currentInput().value,'A');
state.run.wait=null;state.run.active_command_id='original-command';state.run.caller_controls={};await studio.refresh();
assert.equal(currentInput().value,'A');
state.run.active_command_id=null;state.run.caller_controls={continue:{request:{run_id:'reviewed-run',wait_id:'original-wait'}}};await studio.refresh();
assert.equal(currentInput().value,'A');assert.equal(currentPreparation().value,'准备A');
postHandler=body=>{
 assert.deepEqual(body,{action:'continue',run_id:'reviewed-run',wait_id:'original-wait'});
 state.run={run_id:'reviewed-run',status:'completed',runner_state:'completed',wait:null,active_command_id:null,caller_controls:{},history:[]};
 state.actions=['refresh','reuse'];return structuredClone(state);
};
button('continue').fire('click');await finish();
assert.equal(currentInput().value,'');assert.equal(currentPreparation().value,'');assert.equal(studio.model.clearedRunIds.size,1);
assert.equal(currentInput().disabled,false);assert.equal(currentPreparation().disabled,false);
fillRun('B','准备B');await studio.refresh();await studio.refresh();
assert.equal(currentInput().value,'B');assert.equal(currentPreparation().value,'准备B');
assert.equal(posts.length,1);assert.equal(posts[0].action,'continue');
""")


@pytest.mark.parametrize("legacy", [False, True])
def test_double_click_retake_uses_pinned_mode_without_downgrading(legacy):
    javascript(dom_harness() + f"""
state.actions=['refresh','begin_retake'];state.draft.steps[0].click_kind='double';
if({str(legacy).lower()}){{delete state.draft.steps[0].click_kind;state.draft.definition={{plan:{{steps:[{{step_id:'a',action:{{kind:'click',click_kind:'double'}}}}]}}}}}}
await studio.refresh();assert.equal(button('begin_retake').disabled,false);
button('begin_retake').fire('click');await finish();assert.equal(posts.length,1);
assert.equal(posts[0].action,'begin_retake');assert.equal(posts[0].step_id,'a');
""")


@pytest.mark.parametrize("has_draft", [True, False])
@pytest.mark.parametrize("entrance", ["start_recording", "arm_recording_shortcut"])
def test_start_and_shortcut_record_all_input_without_setup_or_action_selection(has_draft, entrance):
    javascript(dom_harness() + f"""
if(!{str(has_draft).lower()})state.draft=null;
state.actions=['refresh','{entrance}'];await studio.refresh();
assert.equal(byId.has('recording-click-kind'),false);
const entrance=button('{entrance}');assert.equal(entrance.disabled,false);
entrance.fire('click');await finish();
assert.equal(posts.length,1);assert.equal(posts[0].click_kind,'auto');
assert.equal(posts[0].draft_id,{json.dumps("one" if has_draft else None)});
""")


def test_paused_mixed_recording_and_retake_resume_with_original_mode():
    javascript(dom_harness() + """
state.actions=['refresh','resume_recording','stop_recording'];
state.recording={recording_id:'recording-one',state:'paused',click_kind:'auto'};
await studio.refresh();button('resume_recording').fire('click');await finish();
assert.equal(posts[0].click_kind,'auto');
state.draft.retake={retake_id:'retake-one',step_id:'a',click_kind:'double',candidates:[]};
await studio.refresh();button('resume_recording').fire('click');await finish();
assert.equal(posts[1].click_kind,'double');assert.equal(posts[1].retake_id,'retake-one');
""")


@pytest.mark.parametrize("preselected", [False, True])
def test_recording_shortcut_applies_edits_then_arms_and_can_be_cancelled(preselected):
    javascript(dom_harness() + """
const preselected = PRESELECTED;
state.actions=['refresh','arm_recording_shortcut','update_draft'];
state.draft.draft_edit_token='first';state.draft.revision_sha256='v1';
state.session.window=preselected ? {target_window_handle:71,process_id:91,title:'Excel'} : null;
state.recording_shortcut={armed:false,shortcut:'Ctrl+Alt+F8',message:''};await studio.refresh();
const arm=button('arm_recording_shortcut'),disarm=button('disarm_recording_shortcut');
assert.equal(arm.disabled,false);assert.equal(disarm.hidden,true);
assert.equal(byId.has('recording-click-kind'),false);
byId.get('function-title').value='我的示范';byId.get('function-title').fire('input');
postHandler=body=>{
  if(body.action==='update_draft'){state.draft.title=body.title;state.draft.draft_edit_token='second';}
  if(body.action==='arm_recording_shortcut'){
    state.recording_shortcut={armed:true,shortcut:'Ctrl+Alt+F8',message:'快捷键已准备'};
    state.actions=['refresh','disarm_recording_shortcut'];
  }
  if(body.action==='disarm_recording_shortcut'){
    state.recording_shortcut.armed=false;state.actions=['refresh','arm_recording_shortcut','update_draft'];
  }
  return structuredClone(state);
};
arm.fire('click');await finish();assert.deepEqual(posts.map(p=>p.action),['update_draft','arm_recording_shortcut']);
assert.deepEqual(posts[1],{action:'arm_recording_shortcut',draft_id:'one',revision_sha256:'v1',draft_edit_token:'second',click_kind:'auto',ui_language:'zh-CN'});
assert.match(byId.get('recording-shortcut-help').textContent,/切到这次要示范的窗口/);
assert.equal(byId.get('recording-shortcut-status').textContent,'快捷键已准备');
assert.equal(disarm.hidden,false);assert.equal(arm.hidden,true);
disarm.fire('click');await finish();assert.deepEqual(posts[2],{action:'disarm_recording_shortcut'});
assert.equal(disarm.hidden,true);assert.equal(arm.hidden,false);assert.equal(posts.length,3);
""".replace("PRESELECTED", str(preselected).lower()))


def test_recording_shortcut_needs_permission_but_does_not_reuse_a_stale_window():
    javascript(dom_harness() + """
const arm=button('arm_recording_shortcut');assert.equal(arm.disabled,true);
arm.fire('click');await finish();assert.equal(posts.length,0);
state.actions.push('arm_recording_shortcut');state.session.window={handle:17};
await studio.refresh();arm.fire('click');await finish();assert.equal(posts.length,1);
assert.equal(posts[0].action,'arm_recording_shortcut');assert.equal('target' in posts[0],false);
""")


def test_an_invalid_present_selection_box_offers_a_correction_in_chinese():
    javascript(dom_harness() + """
state.draft.steps[0].boxes={target_bbox:[1,1,2,2],anchor_bbox:[4,4,2,2],after_bbox:[1,1,2,2]};
const originalFetch=globalThis.fetch;
globalThis.fetch=async(url,options={})=>options.method==='POST'
 ? {ok:false,json:async()=>({error:{message:'function_memory_target_bbox_invalid'}})}
 : originalFetch(url,options);
await studio.refresh();button('save_draft').fire('click');await finish();
assert.match(byId.get('error-text').textContent,/点击目标.*重新框选/);
assert.doesNotMatch(byId.get('error-text').textContent,/bbox/);
""")


def test_actual_double_click_errors_have_plain_chinese_and_never_resubmit():
    javascript(dom_harness() + """
state.actions=['refresh','start_recording'];await studio.refresh();
globalThis.fetch=async(url,options={})=>{
  assert.equal(options.headers['X-Studio-Token'],'offline-test-token');
  if(options.method==='POST'){posts.push(JSON.parse(options.body));return {ok:false,json:async()=>({error:'function_memory_original_double_click_unverified'})}}
  return {ok:true,json:async()=>structuredClone(state)};
};
button('start_recording').fire('click');await finish();
assert.match(byId.get('error-text').textContent,/未能确认是有效双击/);
assert.equal(byId.get('error-text').textContent.includes('function_memory_'),false);
await studio.refresh();assert.equal(posts.length,1);
state.actions=['refresh'];state.draft.retake={retake_id:'r',click_kind:'double',candidates:[{event_id:'d',click_kind:'double',receipt_sha256:'x'}]};
await studio.refresh();
const choice=byId.get('retake-candidates').children[0];
assert.match(choice.children[1].textContent,/双击/);
""")


@pytest.mark.parametrize("actual", ["single", "double", "auto"])
def test_resume_uses_current_recording_mode_after_another_caller_pauses(actual):
    javascript(dom_harness() + f"""
state.actions=['refresh','pause_recording','stop_recording'];
state.recording={{recording_id:'same-recording',state:'recording',click_kind:'auto'}};
await studio.refresh();assert.equal(button('resume_recording').disabled,true);
state.recording.state='paused';state.recording.click_kind={json.dumps(actual)};
state.actions=['refresh','resume_recording','stop_recording'];
await studio.refresh();assert.equal(posts.length,0);
button('resume_recording').fire('click');await finish();
assert.equal(posts[0].click_kind,{json.dumps(actual)});
""")


def test_recording_language_and_ordered_timeline_explain_a_missing_frame_and_text_slot():
    javascript(dom_harness() + """
state.draft.steps=[{step_id:'d',kind:'drag',observed_action:{kind:'drag'},label_generated:true,label:'拖动',replay_status:'needs_agent'},
 {step_id:'t',kind:'text_input',observed_action:{kind:'text_input'},label_generated:true,label:'输入文字',replay_status:'needs_agent'}];
state.recording={state:'stopped',event_count:2};
await studio.refresh();
const labels=()=>byId.get('step-list').children.map(li=>li.children[0].children[1].children.map(x=>x.textContent).join(' '));
assert.match(labels()[0],/已记录，需助手处理/);
byId.get('recording-language').value='en';byId.get('recording-language').fire('change');
assert.equal(button('start_recording').textContent,'Record');assert.equal(byId.get('event-count').textContent,'2 actions');
assert.match(labels()[0],/^Drag .*agent action needed.*Before image unavailable/);
assert.match(labels()[1],/^Text input .*Supply the text/);
state.recording.message='教学建议尚未应用。请核对原示范记录后刷新，系统会继续处理。 有 1 步没有记全，已从可重复执行的步骤中排除。';
await studio.refresh();
assert.match(byId.get('recording-message').textContent,/^Teaching suggestions are pending.*refresh.*1 incomplete step/);
assert.equal(button('preview_step').disabled,true);assert.equal(posts.length,0);
byId.get('recording-language').value='zh-CN';byId.get('recording-language').fire('change');
assert.match(labels()[0],/拖动.*已记录，需助手处理/);
""")


def test_switching_language_preserves_an_authored_default_name_and_an_unsaved_value():
    javascript(dom_harness() + """
state.draft.steps=[
 {step_id:'a',kind:'drag',observed_action:{kind:'drag'},label:'拖动',replay_status:'needs_agent'},
 {step_id:'b',kind:'drag',observed_action:{kind:'drag'},label:'拖动',label_generated:true,replay_status:'needs_agent'}];
await studio.refresh();
const title=byId.get('function-title'), language=byId.get('recording-language');
title.value='客户原稿';title.fire('input');
for(const [lang,heading] of [['en','Function Learning Studio'],['zh-CN','操作学习工作台']]){
 language.value=lang;language.fire('change');
 const labels=byId.get('step-list').children.map(li=>li.children[0].children[1].children[0].textContent);
 assert.deepEqual(labels,['拖动',lang==='en'?'Drag':'拖动']);
 assert.ok(documentState.title.startsWith(heading));assert.equal(title.value,'客户原稿');
 assert.equal(studio.model.localDirty,true);
}
assert.equal(posts.length,0);
const diagnostic=window.StudioMessages.text('function_memory_target_bbox_invalid','en');
assert.match(diagnostic,/function_memory_target_bbox_invalid/);
assert.match(window.StudioMessages.text('“导出客户清单”仍需助手处理；已保留原始操作，不能直接回放。','en'),/导出客户清单.*assistant/);
""")


def test_saved_mixed_timeline_is_opened_with_current_edit_binding_without_an_input_command():
    javascript(dom_harness() + """
state.actions=['refresh','open_timeline'];
state.working_drafts=[{draft_id:'draft-saved',title:'教学流程',step_count:4,saved_at_ms:1775000000000}];
state.draft.draft_edit_token='current-token';await studio.refresh();
assert.equal(byId.get('saved-timelines').hidden,false);
assert.equal(button('open_timeline').disabled,true);
const listing=byId.get('timeline-select');
assert.match(listing.options[1].textContent,/教学流程.*4 步/);
listing.value='draft-saved';listing.fire('change');
button('open_timeline').fire('click');await finish();
assert.deepEqual(posts,[{action:'open_timeline',timeline_id:'draft-saved',
  previous_draft:{draft_id:'one',revision_sha256:null,draft_edit_token:'current-token'}}]);
""")


def test_multiline_action_parameter_handler_preserves_newlines_blank_lines_poll_and_next_run():
    first = "Shipping summary A\n\nOrders: 17\nReady for review."
    second = "Shipping summary B\nOrders: 23\n\nReady for review."
    javascript(dom_harness() + run_parameter_harness() + f"""
const first={json.dumps(first)},second={json.dumps(second)};
state.draft.revision_sha256='pinned-revision';await studio.refresh();
assert.equal(currentInput().tagName,'textarea');assert.equal(currentPreparation().tagName,'input');
assert.equal(currentInput().rows,4);
fillRun(first,'准备A');await studio.refresh();await studio.refresh();
assert.equal(currentInput().value,first);
postHandler=body=>{{assert.equal(body.inputs.query,first);assert.equal(body.revision_sha256,'pinned-revision');
  state.run={{run_id:'multiline-A',status:'running',history:[]}};return structuredClone(state)}};
button('trial').fire('click');await finish();
assert.equal(currentInput().disabled,true);assert.equal(currentInput().value,first);
await studio.refresh();assert.equal(posts.length,1);
state.run.status='completed';await studio.refresh();assert.equal(currentInput().value,'');
fillRun(second,'准备B');await studio.refresh();await studio.refresh();assert.equal(currentInput().value,second);
postHandler=body=>{{assert.equal(body.inputs.query,second);assert.equal(body.revision_sha256,'pinned-revision');
  state.run={{run_id:'multiline-B',status:'running',history:[]}};return structuredClone(state)}};
button('reuse').fire('click');await finish();
assert.deepEqual(posts.map(body=>body.action),['trial','reuse']);assert.equal(currentInput().value,second);
assert.equal(currentInput().disabled,true);
""")


def test_action_string_textarea_still_rejects_missing_and_accepts_single_line_without_trimming():
    javascript(dom_harness() + run_parameter_harness() + """
assert.equal(currentInput().tagName,'textarea');assert.equal(currentPreparation().tagName,'input');
fillRun('','本次准备');button('trial').fire('click');await finish();
assert.equal(posts.length,0);assert.match(byId.get('error-text').textContent,/请填写/);
fillRun('  ordinary one-line value  ','本次准备');await studio.refresh();
button('trial').fire('click');await finish();assert.equal(posts.length,1);
assert.equal(posts[0].inputs.query,'  ordinary one-line value  ');
""")


@pytest.mark.parametrize("pending", ["runner_waiting", "wait", "active_command", "continue", "pending_execution"])
def test_each_unsettled_completed_run_disables_parameters_and_preserves_values_without_new_input(pending):
    javascript(dom_harness() + run_parameter_harness() + f"""
state.run={{run_id:'original-completed-run',status:'completed',runner_state:'completed',wait:null,
 active_command_id:null,caller_controls:{{}},history:[]}};
if({json.dumps(pending)}==='runner_waiting')state.run.runner_state='waiting';
if({json.dumps(pending)}==='wait')state.run.wait={{wait_id:'original-wait'}};
if({json.dumps(pending)}==='active_command')state.run.active_command_id='original-command';
if({json.dumps(pending)}==='pending_execution')state.run.pending={{execution_request_id:'original-command'}};
if({json.dumps(pending)}==='continue')state.run.caller_controls={{continue:{{request:{{run_id:'original-completed-run',wait_id:'original-wait'}}}}}};
state.actions=['refresh'];await studio.refresh();
assert.equal(currentInput().disabled,true);assert.equal(currentPreparation().disabled,true);
assert.equal(currentInput().value,'A');assert.equal(currentPreparation().value,'准备A');
assert.equal(studio.model.clearedRunIds.size,0);
button('trial').fire('click');button('reuse').fire('click');await finish();await studio.refresh();
assert.equal(posts.length,0);assert.equal(currentInput().value,'A');assert.equal(currentPreparation().value,'准备A');
state.run.pending=null;state.run.runner_state='completed';state.run.wait=null;state.run.active_command_id=null;state.run.caller_controls={{}};
await studio.refresh();assert.equal(currentInput().value,'');assert.equal(currentPreparation().value,'');
fillRun('B','准备B');await studio.refresh();assert.equal(currentInput().value,'B');assert.equal(currentPreparation().value,'准备B');
""")


@pytest.mark.parametrize("poll_first", [False, True])
def test_same_draft_other_page_update_cannot_rebind_local_edits_or_overwrite_newer_fields(poll_first):
    javascript(dom_harness() + """
state.draft.draft_edit_token='base-token';await studio.refresh();
byId.get('function-goal').value='B 页面尚未应用的目标';byId.get('function-goal').fire('input');
state.draft.title='A 页面已应用的新名称';state.draft.draft_edit_token='new-token';
if(POLL_FIRST)await studio.refresh();
assert.equal(studio.model.draft.goal,'B 页面尚未应用的目标');
assert.equal(studio.model.draft.draft_edit_token,'base-token');
postHandler=body=>{
 assert.equal(body.action,'update_draft');assert.equal(body.draft_edit_token,'base-token');
 if(body.draft_edit_token!==state.draft.draft_edit_token)throw new Error('studio_draft_edit_conflict');
 state.draft.title=body.title;state.draft.goal=body.goal;return structuredClone(state);
};
button('save_draft').fire('click');await finish();
assert.equal(state.draft.title,'A 页面已应用的新名称');
assert.equal(studio.model.draft.goal,'B 页面尚未应用的目标');
assert.equal(byId.get('function-goal').value,'B 页面尚未应用的目标');
assert.equal(studio.model.draft.draft_edit_token,'base-token');assert.equal(studio.model.localDirty,true);
assert.equal(posts.some(body=>body.action==='save_draft'),false);
assert.match(byId.get('error-text').textContent,/其他页面|冲突/);
""".replace("POLL_FIRST", str(poll_first).lower()))


def test_own_apply_preview_save_adopts_each_returned_edit_token_without_changing_version_choice_on_poll():
    javascript(dom_harness() + save_picker_harness() + """
state.draft.draft_edit_token='base-token';await studio.refresh();editTitleAndAfter();
postHandler=body=>{
 assert.equal(body.draft_edit_token,state.draft.draft_edit_token);
 if(body.action==='update_draft'){applyUpdate(body);state.draft.draft_edit_token='applied-token';}
 else if(body.action==='preview_step')state.draft.steps[0].preview={target_resolution:{status:'matched'}};
 else if(body.action==='save_draft'){completeSave();state.draft.draft_edit_token='saved-token';}
 else assert.fail('unexpected action');return structuredClone(state);
};
button('update_draft').fire('click');await finish();
assert.equal(studio.model.draft.draft_edit_token,'applied-token');assert.equal(studio.model.localDirty,false);
button('preview_step').fire('click');await finish();
assert.equal(studio.model.draft.draft_edit_token,'applied-token');
button('save_draft').fire('click');await finish();
assert.deepEqual(posts.map(body=>[body.action,body.draft_edit_token]),[
 ['update_draft','base-token'],['preview_step','applied-token'],['save_draft','applied-token']]);
assert.equal(studio.model.draft.draft_edit_token,'saved-token');assert.equal(byId.get('memory-version').value,B);
chooseRevision(A);state.draft.draft_edit_token='other-page-saved-token';state.draft.title='其他页最新名称';
await studio.refresh();assert.equal(studio.model.draft.title,'其他页最新名称');
assert.equal(studio.model.draft.draft_edit_token,'other-page-saved-token');assert.equal(byId.get('memory-version').value,A);
""")


def test_rejected_save_after_own_apply_preserves_applied_content_and_baseline_until_explicit_discard():
    javascript(dom_harness() + """
state.draft.draft_edit_token='base-token';await studio.refresh();
byId.get('function-goal').value='本页已应用的目标';byId.get('function-goal').fire('input');
postHandler=body=>{
 if(body.action==='update_draft'){
  assert.equal(body.draft_edit_token,'base-token');state.draft.goal=body.goal;
  state.draft.draft_edit_token='applied-token';return structuredClone(state);
 }
 assert.equal(body.action,'save_draft');assert.equal(body.draft_edit_token,'applied-token');
 state.draft.goal='另一页刚应用的目标';state.draft.title='另一页名称';state.draft.draft_edit_token='newer-token';
 throw new Error('studio_draft_edit_conflict');
};
button('save_draft').fire('click');await finish();
assert.deepEqual(posts.map(body=>body.action),['update_draft','save_draft']);
assert.equal(studio.model.localDirty,true);assert.equal(studio.model.draft.goal,'本页已应用的目标');
assert.equal(byId.get('function-goal').value,'本页已应用的目标');
assert.equal(studio.model.draft.draft_edit_token,'applied-token');
assert.equal(state.draft.goal,'另一页刚应用的目标');assert.match(byId.get('error-text').textContent,/其他页面/);
for(const action of ['save_draft','preview_step','review_draft','trial']){
 if(!state.actions.includes(action))state.actions.push(action);
}
await studio.refresh();button('save_draft').fire('click');button('preview_step').fire('click');await finish();
assert.equal(posts.length,2);assert.equal(studio.model.draft.draft_edit_token,'applied-token');
byId.get('discard-edits').fire('click');await tick();
state.draft.title='放弃确认期间的最新名称';state.draft.draft_edit_token='latest-token';
byId.get('discard-confirm-form').fire('submit');await tick();await finish();
assert.equal(studio.model.localDirty,false);assert.equal(studio.model.draft.goal,'另一页刚应用的目标');
assert.equal(studio.model.draft.title,'放弃确认期间的最新名称');
assert.equal(studio.model.draft.draft_edit_token,'latest-token');assert.equal(byId.get('error-banner').hidden,true);
postHandler=body=>{assert.equal(body.draft_edit_token,'latest-token');state.draft.draft_edit_token='final-token';return structuredClone(state)};
button('save_draft').fire('click');await finish();assert.equal(posts.length,3);
assert.equal(studio.model.draft.draft_edit_token,'final-token');
""")


@pytest.mark.parametrize("change", ["recording", "retake", "import"])
def test_changed_source_token_keeps_old_local_boxes_but_blocks_mutation_and_keeps_stop_control(change):
    javascript(dom_harness() + """
state.draft.draft_edit_token='base-token';state.draft.steps[0].source={event_id:'original'};
state.draft.steps[0].before={width:80,height:60};state.actions.push('preview_step','stop_recording');
state.recording.state='paused';await studio.refresh();
byId.get('box-x').value='2';byId.get('box-y').value='3';
byId.get('box-w').value='10';byId.get('box-h').value='11';byId.get('box-h').fire('input');
const original=structuredClone(studio.model.draft.steps[0]);
state.draft.draft_edit_token='changed-source-token';
if(CHANGE==='retake')state.draft.steps[0].source={event_id:'retaken'};
else state.draft.steps.push({...structuredClone(state.draft.steps[0]),step_id:'new',source:{event_id:CHANGE}});
await studio.refresh();
assert.deepEqual(studio.model.draft.steps,[original]);assert.equal(studio.model.draft.draft_edit_token,'base-token');
assert.equal(button('preview_step').disabled,true);assert.equal(button('save_draft').disabled,true);
assert.equal(button('stop_recording').disabled,false);assert.match(byId.get('save-help').textContent,/其他页面/);
postHandler=body=>{assert.equal(body.action,'stop_recording');assert.equal(body.draft_edit_token,undefined);
 state.recording.state='stopped';return structuredClone(state)};
button('stop_recording').fire('click');await finish();assert.equal(posts.length,1);
assert.equal(studio.model.draft.draft_edit_token,'base-token');
assert.deepEqual(studio.model.draft.steps,[original]);
""".replace("CHANGE", json.dumps(change)))


def test_same_edit_token_poll_updates_preview_and_runtime_without_conflict_or_losing_local_values():
    javascript(dom_harness() + """
state.draft.draft_edit_token='stable-token';await studio.refresh();
byId.get('function-goal').value='未应用目标';byId.get('function-goal').fire('input');
state.draft.steps[0].preview={target_resolution:{status:'matched'}};state.recording.event_count=7;
await studio.refresh();assert.equal(studio.model.draft.goal,'未应用目标');
assert.equal(studio.model.draft.draft_edit_token,'stable-token');
assert.equal(studio.model.draft.steps[0].preview.target_resolution.status,'matched');
assert.equal(byId.get('event-count').textContent,'7 个操作');assert.equal(studio.model.error,null);
assert.equal(button('update_draft').disabled,false);assert.equal(posts.length,0);
""")


def test_auto_teaching_shows_each_step_status_and_chinese_reason_without_approving_the_memory():
    javascript(dom_harness() + """
state.draft.steps[0].teaching={status:'suggested',reason:'已找到稳定的按钮和定位参照。'};
state.draft.steps.push({...structuredClone(state.draft.steps[0]),step_id:'b',label:'第二步',
 teaching:{status:'needs_review',reason:'完成区域包含本次数据，请由原 Agent 核对。'}});
await studio.refresh();
const contents=element=>[element.textContent,...element.children.map(contents)].join(' ');
const rows=byId.get('step-list').children;
assert.match(contents(rows[0]),/已有教学建议/);assert.match(contents(rows[0]),/稳定的按钮和定位参照/);
assert.match(contents(rows[1]),/需要核对/);assert.match(contents(rows[1]),/完成区域包含本次数据/);
assert.match(byId.get('teaching-summary').textContent,/1 步已有建议 · 1 步需核对/);
assert.equal(byId.get('teaching-status').textContent,'已有教学建议');
rows[1].children[0].fire('click');
assert.equal(byId.get('teaching-status').textContent,'需要核对');
assert.equal(byId.get('teaching-reason').textContent,'完成区域包含本次数据，请由原 Agent 核对。');
assert.equal(button('prepare_recording').disabled,true);assert.equal(posts.length,0);
assert.match(ui.teachingPresentation({status:'needs_review',reason:'unknown_reason'}).reason,/核对/);
assert.doesNotMatch(ui.teachingPresentation({status:'suggested'}).reason,/试运行通过|已审核|已启用/);
""")


@pytest.mark.parametrize("with_teaching", [False, True])
def test_result_instruction_is_visible_without_teaching_after_reopen_and_clears_for_another_step(with_teaching):
    javascript(dom_harness() + """
state.draft.steps[0].result_instruction='核对当前选区生成的图表位置和数据来源。';
if(WITH_TEACHING)state.draft.steps[0].teaching={status:'suggested',reason:'已生成示范参照。'};
state.draft.steps.push({...structuredClone(state.draft.steps[0]),step_id:'b',label:'其他步骤',result_instruction:null});
await studio.refresh();
const contents=element=>[element.textContent,...element.children.map(contents)].join(' ');
const rows=byId.get('step-list').children;
assert.match(contents(rows[0]),/复用时由 Agent 核对/);
assert.match(contents(rows[0]),/核对当前选区生成的图表位置和数据来源/);
assert.doesNotMatch(contents(rows[1]),/复用时由 Agent 核对/);
assert.equal(byId.get('agent-result-current').hidden,false);
assert.equal(byId.get('agent-result-instruction').textContent,'核对当前选区生成的图表位置和数据来源。');
assert.equal(byId.get('teaching-current').hidden,!WITH_TEACHING);
rows[1].children[0].fire('click');
assert.equal(byId.get('agent-result-current').hidden,true);
assert.equal(byId.get('agent-result-instruction').textContent,'');
assert.equal(byId.get('teaching-current').hidden,false);
byId.get('step-list').children[0].children[0].fire('click');
await studio.refresh();
assert.equal(byId.get('agent-result-current').hidden,false);
assert.equal(byId.get('agent-result-instruction').textContent,'核对当前选区生成的图表位置和数据来源。');
assert.equal(posts.length,0);
""".replace("WITH_TEACHING", str(with_teaching).lower()))


@pytest.mark.parametrize("action", ["save_draft", "preview_step"])
@pytest.mark.parametrize("can_prepare", [False, True])
def test_missing_region_error_names_the_affected_steps_and_keeps_legacy_preparation_available(action, can_prepare):
    javascript(dom_harness() + """
const action=ACTION, canPrepare=CAN_PREPARE;
if(!state.actions.includes(action))state.actions.push(action);
if(canPrepare)state.actions.push('prepare_recording');
state.draft.draft_edit_token='legacy-token';
state.draft.steps[0].label='打开图表菜单';
state.draft.steps[0].before={width:80,height:60};state.draft.steps[0].after={width:80,height:60};
state.draft.steps.push({...structuredClone(state.draft.steps[0]),step_id:'b',label:'插入当前选区的图表',
 boxes:{target_bbox:[1,2,3,4],anchor_bbox:null,after_bbox:null}});
await studio.refresh();byId.get('step-list').children[1].children[0].fire('click');
const originalFetch=globalThis.fetch;let failOnce=true;
globalThis.fetch=async(url,options={})=>{
 if(options.method==='POST'&&JSON.parse(options.body).action===action&&failOnce){
  failOnce=false;posts.push(JSON.parse(options.body));
  return {ok:false,json:async()=>({error:{message:'function_memory_target_bbox_invalid'}})};
 }
 return originalFetch(url,options);
};
button(action).fire('click');await finish();
const message=byId.get('error-text').textContent;
assert.match(message,/「插入当前选区的图表」缺少定位参照、完成区域/);
assert.match(message,/原 Agent.*核对指令/);assert.match(message,/完成区域仍需保留示范参照/);
assert.doesNotMatch(message,/function_memory_target_bbox_invalid/);
if(action==='save_draft')assert.match(message,/「打开图表菜单」缺少点击目标、定位参照、完成区域/);
else assert.doesNotMatch(message,/打开图表菜单/);
assert.equal(studio.model.localDirty,true);assert.equal(button('prepare_recording').disabled,!canPrepare);
assert.equal(posts.length,1);
if(canPrepare){
 assert.match(message,/补齐教学建议/);
 postHandler=body=>{
  assert.equal(body.draft_edit_token,state.draft.draft_edit_token);
  if(body.action==='update_draft'){
   assert.equal(body.steps[0].boxes.target_bbox,null);state.draft.draft_edit_token='applied-token';
  }else{
   assert.equal(body.action,'prepare_recording');
   for(const row of state.draft.steps){
    row.boxes={target_bbox:[1,1,3,3],anchor_bbox:[10,10,3,3],after_bbox:[20,20,4,4]};
    row.before={width:80,height:60};row.after={width:80,height:60};
    row.teaching={status:'suggested',reason:'已补齐原图建议。'};
   }
   state.draft.draft_edit_token='prepared-token';
  }
  return structuredClone(state);
 };
 button('prepare_recording').fire('click');await finish();
 assert.deepEqual(posts.map(body=>body.action),[action,'update_draft','prepare_recording']);
 assert.equal(studio.model.localDirty,false);assert.equal(studio.model.draft.draft_edit_token,'prepared-token');
 assert.equal(byId.get('teaching-status').textContent,'已有教学建议');
 assert.equal(byId.get('error-banner').hidden,true);
}else assert.match(message,/原图补齐缺失区域/);
""".replace("ACTION", json.dumps(action)).replace("CAN_PREPARE", str(can_prepare).lower()))


def test_reopened_saved_boxes_and_agent_checked_results_have_accurate_status_and_summary():
    javascript(dom_harness() + """
state.draft.definition={schema_version:'function_memory.v2'};
state.draft.steps[0].before={width:80,height:60};state.draft.steps[0].after={width:80,height:60};
state.draft.steps[0].boxes={target_bbox:[1,1,3,3],anchor_bbox:[10,10,3,3],after_bbox:[20,20,4,4]};
state.draft.steps.push({...structuredClone(state.draft.steps[0]),step_id:'b',label:'本次结果',result_instruction:'核对本次图表。'});
await studio.refresh();
const contents=element=>[element.textContent,...element.children.map(contents)].join(' ');
assert.match(contents(byId.get('step-list').children[0]),/已保存的选框/);
assert.doesNotMatch(contents(byId.get('step-list').children[0]),/尚未分析|补齐/);
assert.equal(byId.get('teaching-status').textContent,'已保存的选框');
assert.match(byId.get('teaching-reason').textContent,/已载入此步骤保存的选框/);
assert.doesNotMatch(byId.get('teaching-reason').textContent,/已生成|自动分析|补齐/);
assert.match(byId.get('teaching-summary').textContent,/1 步复用时由 Agent 核对 · 1 步已有保存选框/);
assert.doesNotMatch(byId.get('teaching-summary').textContent,/待分析|已有建议/);
assert.doesNotMatch(byId.get('prepare-recording-help').textContent,/补齐/);
byId.get('step-list').children[1].children[0].fire('click');
assert.equal(byId.get('agent-result-current').hidden,false);assert.equal(byId.get('teaching-current').hidden,true);
assert.equal(posts.length,0);
""")


def test_normal_recording_stop_displays_server_teaching_without_an_extra_analysis_request():
    javascript(dom_harness() + """
state.draft.draft_edit_token='recording-token';state.actions=['refresh','stop_recording'];
state.recording.state='recording';await studio.refresh();
postHandler=body=>{
 assert.equal(body.action,'stop_recording');assert.equal(body.draft_edit_token,undefined);
 state.recording.state='stopped';state.draft.draft_edit_token='teaching-token';
 state.draft.steps[0].boxes={target_bbox:[1,2,3,4],anchor_bbox:[10,10,5,5],after_bbox:[20,20,5,5]};
 state.draft.steps[0].teaching={status:'suggested',reason:'已完成原图分析，请核对建议。'};
 return structuredClone(state);
};
button('stop_recording').fire('click');await finish();
assert.deepEqual(posts.map(body=>body.action),['stop_recording']);
assert.equal(studio.model.draft.draft_edit_token,'teaching-token');
assert.equal(byId.get('teaching-status').textContent,'已有教学建议');
assert.equal(byId.get('teaching-reason').textContent,'已完成原图分析，请核对建议。');
assert.deepEqual(studio.model.draft.steps[0].boxes.target_bbox,[1,2,3,4]);
assert.equal(button('prepare_recording').disabled,true);
""")


def test_prepare_recording_flushes_local_edits_then_uses_fresh_draft_bindings_once():
    javascript(dom_harness() + """
state.actions.push('prepare_recording');state.draft.draft_edit_token='base-token';
state.draft.revision_sha256='a'.repeat(64);await studio.refresh();
byId.get('function-goal').value='本页补充的完成状态';byId.get('function-goal').fire('input');
byId.get('step-label').value='手动修改的名称';byId.get('step-label').fire('input');
assert.match(byId.get('prepare-recording-help').textContent,/先应用本地修改/);
postHandler=body=>{
 assert.equal(body.draft_id,'one');
 if(body.action==='update_draft'){
  assert.equal(body.draft_edit_token,'base-token');assert.equal(body.revision_sha256,'a'.repeat(64));
  state.draft.goal=body.goal;state.draft.steps[0].label=body.steps[0].label;
  state.draft.draft_edit_token='applied-token';state.draft.revision_sha256='b'.repeat(64);
 }else{
  assert.equal(body.action,'prepare_recording');assert.equal(body.draft_edit_token,'applied-token');
  assert.equal(body.revision_sha256,'b'.repeat(64));
  state.draft.steps[0].teaching={status:'needs_review',reason:'原图中没有稳定完成区域，请核对。'};
  state.draft.draft_edit_token='prepared-token';
 }
 return structuredClone(state);
};
button('prepare_recording').fire('click');button('prepare_recording').fire('click');await finish();
assert.deepEqual(posts.map(body=>body.action),['update_draft','prepare_recording']);
assert.equal(studio.model.draft.goal,'本页补充的完成状态');
assert.equal(studio.model.draft.steps[0].label,'手动修改的名称');
assert.equal(studio.model.draft.draft_edit_token,'prepared-token');assert.equal(studio.model.localDirty,false);
assert.equal(byId.get('teaching-status').textContent,'需要核对');
assert.match(byId.get('teaching-reason').textContent,/没有稳定完成区域/);
""")


def test_prepare_recording_never_runs_after_failed_local_flush_or_with_invalid_boxes():
    javascript(dom_harness() + """
state.actions.push('prepare_recording');state.draft.draft_edit_token='base-token';
state.draft.steps[0].before={width:80,height:60};await studio.refresh();
byId.get('box-x').value='79';byId.get('box-y').value='2';
byId.get('box-w').value='10';byId.get('box-h').value='5';byId.get('box-h').fire('input');
assert.equal(button('prepare_recording').disabled,true);
button('prepare_recording').fire('click');await finish();assert.equal(posts.length,0);
byId.get('box-x').value='2';byId.get('box-h').fire('input');
byId.get('function-title').value='保留这段编辑';byId.get('function-title').fire('input');
postHandler=()=>{throw new Error('flush failed')};
button('prepare_recording').fire('click');await finish();
assert.deepEqual(posts.map(body=>body.action),['update_draft']);
assert.equal(studio.model.localDirty,true);assert.equal(byId.get('function-title').value,'保留这段编辑');
assert.deepEqual(studio.model.draft.steps[0].boxes.target_bbox,[2,2,10,5]);
""")


def test_automatic_teaching_token_change_preserves_unsaved_values_and_blocks_prepare_click():
    javascript(dom_harness() + """
state.actions.push('prepare_recording');state.draft.draft_edit_token='base-token';
state.draft.steps[0].before={width:80,height:60};await studio.refresh();
byId.get('function-title').value='本页未应用的名称';byId.get('function-title').fire('input');
byId.get('parameter-name').value='不可自动覆盖的输入';
byId.get('box-x').value='2';byId.get('box-y').value='3';
byId.get('box-w').value='10';byId.get('box-h').value='11';byId.get('box-h').fire('input');
const original=structuredClone(studio.model.draft);
state.draft.draft_edit_token='auto-teaching-token';
state.draft.steps[0].teaching={status:'suggested',reason:'服务端新建议。'};
state.draft.steps[0].boxes.target_bbox=[30,30,15,15];
await studio.refresh();
assert.deepEqual(studio.model.draft,original);assert.equal(studio.model.localDirty,true);
assert.equal(byId.get('function-title').value,'本页未应用的名称');
assert.equal(byId.get('parameter-name').value,'不可自动覆盖的输入');
assert.match(byId.get('prepare-recording-help').textContent,/其他页面|保留/);
assert.equal(button('prepare_recording').disabled,true);
button('prepare_recording').fire('click');await finish();assert.equal(posts.length,0);
""")


def test_queued_prepare_recording_keeps_click_binding_when_an_earlier_poll_changes_the_draft():
    javascript(dom_harness() + """
state.actions.push('prepare_recording');state.draft.draft_edit_token='base-token';
state.draft.revision_sha256='a'.repeat(64);await studio.refresh();
const originalFetch=globalThis.fetch;let releaseGet;
globalThis.fetch=async(url,options={})=>{
 if(options.method!=='POST'&&!releaseGet)return new Promise(resolve=>{
  releaseGet=()=>resolve({ok:true,json:async()=>structuredClone(state)});
 });
 if(options.method==='POST'){
  const body=JSON.parse(options.body);posts.push(body);
  assert.equal(body.action,'prepare_recording');assert.equal(body.draft_id,'one');
  assert.equal(body.revision_sha256,'a'.repeat(64));assert.equal(body.draft_edit_token,'base-token');
  return {ok:false,json:async()=>({error:{message:'studio_draft_edit_conflict'}})};
 }
 return originalFetch(url,options);
};
const pendingRead=studio.refresh();await tick();button('prepare_recording').fire('click');
state.draft.draft_edit_token='new-token';state.draft.revision_sha256='b'.repeat(64);
state.draft.steps[0].teaching={status:'needs_review',reason:'其他页面的新教学建议。'};
releaseGet();await pendingRead;await finish();
assert.deepEqual(posts.map(body=>body.action),['prepare_recording']);
assert.equal(state.draft.draft_edit_token,'new-token');assert.equal(studio.model.localDirty,true);
assert.equal(byId.get('teaching-reason').textContent,'其他页面的新教学建议。');
assert.match(byId.get('error-text').textContent,/其他页面/);
""")


def test_queued_clean_apply_keeps_payload_token_when_a_preceding_get_finishes_with_another_pages_update():
    javascript(dom_harness() + """
state.draft.draft_edit_token='base-token';await studio.refresh();
const originalFetch=globalThis.fetch;let releaseGet;
globalThis.fetch=async(url,options={})=>{
 if(options.method!=='POST'&&!releaseGet)return new Promise(resolve=>{
  releaseGet=()=>resolve({ok:true,json:async()=>structuredClone(state)});
 });
 if(options.method==='POST'){
  const body=JSON.parse(options.body);posts.push(body);
  if(body.draft_edit_token!==state.draft.draft_edit_token)
   return {ok:false,json:async()=>({error:{message:'studio_draft_edit_conflict'}})};
  state.draft.title=body.title;state.draft.goal=body.goal;
  return {ok:true,json:async()=>structuredClone(state)};
 }
 return originalFetch(url,options);
};
const pendingRead=studio.refresh();await tick();
button('update_draft').fire('click');
state.draft.title='其他页刚应用的新名称';state.draft.draft_edit_token='new-token';
releaseGet();await pendingRead;await finish();
assert.equal(posts.length,1);assert.equal(posts[0].title,'原名称');
assert.equal(posts[0].draft_edit_token,'base-token');
assert.equal(state.draft.title,'其他页刚应用的新名称');assert.equal(state.draft.draft_edit_token,'new-token');
assert.match(byId.get('error-text').textContent,/其他页面/);
""")



def test_explicit_language_survives_random_loopback_ports_with_storage_and_cookie_fallbacks():
    harness = dom_harness().replace("const studio=ui.mountStudio(documentState);", r"""
const origin=options.origin||`http://127.0.0.1:${port}`;
window.location={href:origin+'/'+(options.query||''),origin};
window.history={state:null,replaceState(_state,_title,url){window.location.href=url}};
window.navigator={languages:options.languages||['zh-CN']};
const events={};window.addEventListener=(type,callback)=>events[type]=callback;
const storage=storageByOrigin.get(origin)||new Map();storageByOrigin.set(origin,storage);
if(options.localLanguage)storage.set('function-studio-recording-language',options.localLanguage);
window.localStorage={getItem:key=>{if(options.storageBlocked)throw new Error('storage disabled');return storage.get(key)??null},
 setItem:(key,value)=>{if(options.storageBlocked)throw new Error('storage disabled');storage.set(key,value)}};
const host=new URL(origin).hostname;
Object.defineProperty(documentState,'cookie',{get(){if(options.cookiesBlocked)throw new Error('cookies disabled');
 return [...(cookiesByHost.get(host)||new Map())].map(([key,value])=>`${key}=${value}`).join('; ')},
 set(value){if(options.cookiesBlocked)throw new Error('cookies disabled');cookieWrites.push(value);
 const [key,selected]=value.split(';')[0].split('=');const jar=cookiesByHost.get(host)||new Map();jar.set(key,selected);cookiesByHost.set(host,jar)}});
const studio=ui.mountStudio(documentState);
""")
    javascript(r"""
const cookieName='agent_gui_runtime_function_studio_language';
const cookiesByHost=new Map(),storageByOrigin=new Map(),cookieWrites=[];
async function openAt(port,options={}) {
""" + harness + r"""
return {studio,byId,events,button,storage};
}
const first=await openAt(17670);
assert.equal(first.button('start_recording').textContent,'开始录制');assert.equal(cookieWrites.length,0);
first.byId.get('recording-language').value='en';first.byId.get('recording-language').fire('change');
assert.equal(first.storage.get('function-studio-recording-language'),'en');
assert.equal(cookiesByHost.get('127.0.0.1').get(cookieName),'en');
const second=await openAt(24561,{localLanguage:'zh-CN'});
assert.equal(second.button('start_recording').textContent,'Record');
second.byId.get('recording-language').value='zh-CN';second.byId.get('recording-language').fire('change');
const reopened=await openAt(17670);
assert.equal(reopened.storage.get('function-studio-recording-language'),'en');
assert.equal(reopened.button('start_recording').textContent,'开始录制');
reopened.events.storage({key:'function-studio-recording-language',newValue:'en'});
assert.equal(reopened.button('start_recording').textContent,'Record');
assert.equal(cookiesByHost.get('127.0.0.1').get(cookieName),'en');
cookiesByHost.get('127.0.0.1').set(cookieName,'zh-CN');reopened.events.focus();
assert.equal(reopened.button('start_recording').textContent,'开始录制');
const cookieBlocked=await openAt(30101,{cookiesBlocked:true,localLanguage:'en'});
assert.equal(cookieBlocked.button('start_recording').textContent,'Record');
cookieBlocked.byId.get('recording-language').value='zh-CN';cookieBlocked.byId.get('recording-language').fire('change');
assert.equal((await openAt(30101,{cookiesBlocked:true,languages:['en-NZ']})).button('start_recording').textContent,'开始录制');
const storageBlocked=await openAt(30102,{storageBlocked:true});
storageBlocked.byId.get('recording-language').value='en';storageBlocked.byId.get('recording-language').fire('change');
assert.equal((await openAt(30103,{storageBlocked:true})).button('start_recording').textContent,'Record');
assert.equal((await openAt(30104,{storageBlocked:true,cookiesBlocked:true,languages:['en-NZ']})).button('start_recording').textContent,'Record');
const count=cookieWrites.length;
assert.equal((await openAt(80,{origin:'https://example.test',localLanguage:'en'})).button('start_recording').textContent,'Record');
assert.equal(cookieWrites.length,count);
assert.ok(cookieWrites.every(value=>/^agent_gui_runtime_function_studio_language=(en|zh-CN); Path=\/; Max-Age=31536000; SameSite=Strict$/.test(value)));
cookiesByHost.get('127.0.0.1').set(cookieName,'zh-CN');
const interview=await openAt(30201,{query:'?lang=en',languages:['zh-CN']});
assert.equal(interview.button('start_recording').textContent,'Record');
assert.equal(interview.storage.get('function-studio-recording-language'),'en');
assert.equal((await openAt(30202,{languages:['zh-CN']})).button('start_recording').textContent,'Record');
interview.byId.get('recording-language').value='zh-CN';
interview.byId.get('recording-language').fire('change');
assert.equal((await openAt(30203,{query:'?lang=unknown'})).button('start_recording').textContent,'开始录制');
""")
