"""Generated editor copy is presentation; authored values and source language persist."""
from copy import deepcopy

import pytest

from app.function_memory.catalog import _definition
from app.function_memory.studio import FunctionStudio
from tests.test_function_memory_teaching_proposal import recorded
from tests.test_function_studio_frontend import dom_harness, javascript
from tests.test_function_studio_mixed_teaching import mixed_teaching_scene
from tests.test_function_studio_retake import action


def update(studio, **changes):
    draft = studio.state()["draft"]
    return action(studio, "update_draft", **{key: deepcopy(draft[key]) for key in
        ("title", "goal", "agent_prepares", "business_checklist", "steps")}, **changes)


@pytest.mark.parametrize("english", [False, True])
def test_generated_copy_roundtrips_saved_versions_without_changing_unedited_values_or_revision(mixed_teaching_scene, english):
    studio, host, _ = mixed_teaching_scene
    studio.action({"action": "start_recording", "click_kind": "auto", **({"ui_language": "en"} if english else {})})
    host.event("button")
    action(studio, "stop_recording")
    raw = {key: deepcopy(studio.draft[key]) for key in ("title", "goal", "agent_prepares", "business_checklist")}
    saved = action(studio, "save_draft")["draft"]
    revision = saved["revision_sha256"]
    generated = studio.entry["definition"]["presentation"]["generated_copy"]
    assert set(generated["fields"]) == set(raw)
    assert generated["labels"] == {"button": "单击"}
    assert saved["steps"][0]["label_generated"] and set(saved["generated_content"]) == set(raw)
    assert {key: saved[key] for key in raw} == raw
    token = saved["draft_edit_token"]
    assert update(studio)["draft"]["draft_edit_token"] == token
    again = action(studio, "save_draft")["draft"]
    assert again["revision_sha256"] == revision and {key: again[key] for key in raw} == raw
    studio.action({"action": "new_draft", "title": "另一件事", "goal": "作者内容"})
    reopened = studio.action({"action": "open_memory", "memory_id": saved["memory_id"], "revision_sha256": revision})["draft"]
    assert reopened["generated_content"] == saved["generated_content"] and reopened["steps"][0]["label_generated"]
    assert FunctionStudio(studio.root, studio.data_root).state()["draft"] == reopened
    action(studio, "review_draft")
    compiled = studio.catalog.compile(saved["memory_id"], revision, {}, mode="trial",
        prepared_context={"preparation_summary": "本次数据已准备"})
    assert compiled["steps"][0]["action"]["kind"] == "click"
    assert compiled["function_memory"]["revision_sha256"] == revision


def test_same_words_can_become_authored_and_stay_distinct_from_the_previous_generated_version(mixed_teaching_scene):
    studio, host, _ = mixed_teaching_scene
    studio.action({"action": "start_recording", "click_kind": "auto"})
    host.event("button")
    action(studio, "stop_recording")
    generated = action(studio, "save_draft")["draft"]
    rows = deepcopy(generated["steps"])
    rows[0]["label_generated"] = False
    request = {key: deepcopy(generated[key]) for key in ("title", "goal", "agent_prepares", "business_checklist")}
    edited = action(studio, "update_draft", **request, steps=rows, authored_fields=list(request), generated_title=False)["draft"]
    assert "generated_content" not in edited and not edited.get("generated_title")
    assert not edited["steps"][0].get("label_generated")
    assert edited["draft_edit_token"] != generated["draft_edit_token"]
    authored = action(studio, "save_draft")["draft"]
    assert "generated_copy" not in studio.entry["definition"]["presentation"]
    assert authored["revision_sha256"] != generated["revision_sha256"]
    for revision, expected in ((generated["revision_sha256"], True), (authored["revision_sha256"], False)):
        opened = studio.action({"action": "open_memory", "memory_id": authored["memory_id"], "revision_sha256": revision})["draft"]
        assert bool(opened.get("generated_content")) is expected
        assert bool(opened["steps"][0].get("label_generated")) is expected
        assert {key: opened[key] for key in request} == request


def test_default_runtime_label_is_sourced_by_preparation_group_not_matching_parameter_name(tmp_path):
    studio = FunctionStudio(tmp_path, tmp_path)
    studio._new_draft("作者名称", "作者目标")
    spec = {"type": "string", "required": True}
    studio.draft["definition"] = {"parameters": {"preparation_summary": spec},
        "function_contract": {"preparation": {"preparation_summary": spec}}}
    fields = studio._fields()
    assert fields["inputs"][0]["label"] == "preparation_summary"
    assert "label_generated" not in fields["inputs"][0]
    assert fields["prepared_context"][0]["label_generated"]


def test_generated_metadata_rejects_unbound_values(mixed_teaching_scene):
    studio, host, _ = mixed_teaching_scene
    studio.action({"action": "start_recording", "click_kind": "auto"})
    host.event("button")
    action(studio, "stop_recording")
    action(studio, "save_draft")
    for damage in ("value", "label", "index"):
        definition = deepcopy(studio.entry["definition"])
        generated = definition["presentation"]["generated_copy"]
        if damage == "value":
            generated["fields"]["title"]["value"] = "作者自己写的内容"
        elif damage == "label":
            generated["labels"]["button"] = "另一个标签"
        else:
            generated["fields"]["agent_prepares"]["index"] = 100
        with pytest.raises(ValueError, match="generated_copy"):
            _definition(definition)


def test_saved_unresolved_timeline_keeps_generated_defaults_when_switching_away_and_back(mixed_teaching_scene):
    studio, host, _ = mixed_teaching_scene
    studio.action({"action": "start_recording", "click_kind": "auto", "ui_language": "en"})
    host.event("selection", action={"kind": "drag", "from": [10, 20], "to": [50, 70]})
    action(studio, "stop_recording")
    saved = action(studio, "save_draft")["draft"]
    studio.action({"action": "new_draft", "title": "作者功能", "goal": "作者目标"})
    opened = studio.action({"action": "open_timeline", "timeline_id": saved["draft_id"]})["draft"]
    assert opened["generated_content"] == saved["generated_content"]
    assert opened["title"] == "Untitled recording" and opened["goal"] == "Repeat the demonstrated steps."
    assert opened["steps"][0]["label_generated"]
    assert FunctionStudio(studio.root, studio.data_root).state()["draft"] == opened


def test_actual_editor_switch_translates_sourced_defaults_without_rewriting_model_or_save_payload():
    javascript(dom_harness() + r"""
const original={title:'未命名示范',goal:'重复示范中的软件操作。',agent_prepares:['准备本次任务数据并进入该功能的起始界面。','准备本次任务数据并进入该功能的起始界面。','作者的特殊说明'],business_checklist:['核对本次任务的实际数据和结果。']};
Object.assign(state.draft,structuredClone(original),{generated_title:true,generated_content:{
 title:{key:'recording_title',value:original.title},goal:{key:'recording_goal',value:original.goal},
 agent_prepares:{key:'prepare_task',index:0,value:original.agent_prepares[0]},
 business_checklist:{key:'check_task',index:0,value:original.business_checklist[0]}}});
state.draft.steps[0].label='单击';state.draft.steps[0].label_generated=true;await studio.refresh();
const before=structuredClone(studio.model.draft);
byId.get('recording-language').value='en';byId.get('recording-language').fire('change');
assert.equal(byId.get('function-title').value,'Untitled recording');assert.equal(byId.get('function-goal').value,'Repeat the demonstrated steps.');
assert.equal(byId.get('step-label').value,'Click');assert.match(byId.get('agent-prepares').value,/^Prepare the data/);
assert.deepEqual(byId.get('agent-prepares').value.split('\n').slice(1),original.agent_prepares.slice(1));
assert.match(byId.get('business-checklist').value,/Check the data/);assert.deepEqual(studio.model.draft,before);assert.equal(studio.model.localDirty,false);
button('update_draft').fire('click');await finish();
assert.equal(posts[0].title,original.title);assert.equal(posts[0].goal,original.goal);assert.deepEqual(posts[0].agent_prepares,original.agent_prepares);
assert.equal(posts[0].steps[0].label,'单击');assert.equal('authored_fields' in posts[0],false);
""")


def test_actual_editor_keeps_authored_identical_text_and_legacy_unmarked_defaults():
    javascript(dom_harness() + r"""
state.draft.title='未命名示范';state.draft.goal='重复示范中的软件操作。';
state.draft.agent_prepares=['准备本次任务数据并进入该功能的起始界面。','作者原文'];
state.draft.business_checklist=['核对本次任务的实际数据和结果。'];state.draft.steps[0].label='单击';
await studio.refresh();byId.get('recording-language').value='en';byId.get('recording-language').fire('change');
assert.equal(byId.get('function-title').value,'未命名示范');assert.equal(byId.get('function-goal').value,state.draft.goal);
assert.equal(byId.get('step-label').value,'单击');assert.equal(byId.get('agent-prepares').value,state.draft.agent_prepares.join('\n'));
state.draft.generated_content={goal:{key:'recording_goal',value:state.draft.goal}};await studio.refresh();
assert.equal(byId.get('function-goal').value,'Repeat the demonstrated steps.');
byId.get('function-goal').fire('input');const typed=byId.get('function-goal').value;
byId.get('recording-language').value='zh-CN';byId.get('recording-language').fire('change');
assert.equal(byId.get('function-goal').value,typed);assert.equal(studio.model.draft.goal,typed);
button('update_draft').fire('click');await finish();assert.deepEqual(posts[0].authored_fields,['goal']);
""")


def test_actual_editor_ignores_mismatched_or_unknown_generated_sources():
    javascript(dom_harness() + r"""
state.draft.title='作者定制标题';state.draft.generated_title=true;
state.draft.generated_content={title:{key:'recording_title',value:'未命名示范'},
 goal:{key:'unknown-source',value:state.draft.goal},
 agent_prepares:{key:'prepare_task',index:10,value:state.draft.agent_prepares[0]},
 business_checklist:{key:'check_task',index:0,value:'不是这条原文'}};
await studio.refresh();byId.get('recording-language').value='en';byId.get('recording-language').fire('change');
assert.equal(byId.get('function-title').value,'作者定制标题');assert.equal(byId.get('function-goal').value,state.draft.goal);
assert.equal(byId.get('agent-prepares').value,state.draft.agent_prepares.join('\n'));
assert.equal(byId.get('business-checklist').value,state.draft.business_checklist.join('\n'));
""")


def test_runtime_label_fallback_only_localizes_the_exact_old_preparation_alias():
    javascript(dom_harness() + r"""
const spec={name:'preparation_summary',label:'本次准备说明',type:'string',required:true};
state.run_fields={inputs:[{...spec}],prepared_context:[{...spec},{...spec,name:'other',label:'作者说明'},
 {...spec,name:'explicit-authored',label_generated:false}]};await studio.refresh();
byId.get('recording-language').value='en';byId.get('recording-language').fire('change');
const groups=byId.get('run-fields').children;
assert.equal(groups[0].children[1].textContent,'本次准备说明 (required)');
assert.equal(groups[1].children[1].textContent,'Preparation for this run (required)');
assert.equal(groups[1].children[2].textContent,'作者说明 (required)');
assert.equal(groups[1].children[3].textContent,'本次准备说明 (required)');
""")
