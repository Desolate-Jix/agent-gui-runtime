"""Optional memory translations change presentation without changing authored data."""
import json

import pytest

from test_function_studio_frontend import dom_harness, javascript


def test_empty_studio_starts_and_switches_language_without_a_draft():
    javascript(dom_harness().replace("const studio=ui.mountStudio(documentState);", "state.draft=null;const studio=ui.mountStudio(documentState);") + r"""
assert.equal(studio.model.draft,null);assert.equal(Boolean(studio.model.error),false);
for(const language of ['en','zh-CN']){
 byId.get('recording-language').value=language;byId.get('recording-language').fire('change');
 for(const id of ['function-title','function-goal','agent-prepares','business-checklist'])assert.equal(byId.get(id).value,'');
 assert.equal(Boolean(studio.model.error),false);
}
assert.equal(posts.length,0);
""")


def translated_memory_harness(source_language="zh-CN"):
    vocabulary = [
        ("插入环形图", "Insert a doughnut chart"),
        ("当前选区已生成环形图", "A doughnut chart is created for the current selection."),
        ("选择本轮图表数据", "Select the data for this chart."),
        ("选中包含标题的连续单元格", "Select adjacent cells including their headings."),
        ("核对图表只包含本轮数据", "Check that the chart contains only the current data."),
        ("核对图例与分类匹配", "Check that the legend matches the categories."),
        ("打开插入选项卡", "Open the Insert tab"),
        ("选择环形图", "Choose a doughnut chart"),
        ("核对当前数据与新图表的对应关系", "Check that the new chart represents the current data."),
    ]
    column = 0 if source_language == "zh-CN" else 1
    texts = [pair[column] for pair in vocabulary]
    canonical = {
        "title": texts[0],
        "goal": texts[1],
        "agent_prepares": [texts[2], texts[3], "客户备注 Customer note"],
        "business_checklist": [texts[4], texts[5]],
    }
    translations = {pair[column]: {"zh-CN": pair[0], "en": pair[1]} for pair in vocabulary}
    return r"""
const original=CANONICAL, texts=TEXTS, translations=TRANSLATIONS;
const setLanguage=language=>{byId.get('recording-language').value=language;byId.get('recording-language').fire('change')};
const translated=(text,language)=>translations[text]?.[language]??text;
const content=element=>[element.textContent,...element.children.map(content)].join(' ');
const pickerTitle=id=>byId.get('memory-select').options.find(option=>option.value===id).textContent;
Object.assign(state.draft,structuredClone(original),{memory_id:'alpha'});
state.draft.steps[0].label=texts[6];state.draft.steps[0].result_instruction=texts[8];
state.draft.steps.push({...structuredClone(state.draft.steps[0]),step_id:'b',label:texts[7],result_instruction:null});
state.memories=[{memory_id:'alpha',title:original.title,revisions:[]}];
state.content_translations={alpha:structuredClone(translations)};
await studio.refresh();
const canonical=structuredClone(studio.model.draft);
const assertPresented=language=>{
 assert.equal(byId.get('function-title').value,translated(original.title,language));
 assert.equal(byId.get('draft-title').textContent,translated(original.title,language));
 assert.equal(byId.get('function-goal').value,translated(original.goal,language));
 for(const [id,field] of [['agent-prepares','agent_prepares'],['business-checklist','business_checklist']])
  assert.equal(byId.get(id).value,original[field].map(value=>translated(value,language)).join('\n'));
 assert.equal(byId.get('step-label').value,translated(texts[6],language));
 assert.equal(byId.get('agent-result-instruction').textContent,translated(texts[8],language));
 for(const [index,label] of [texts[6],texts[7]].entries()){
  assert.equal(byId.get('step-list').children[index].children[0].children[1].children[0].textContent,translated(label,language));
  assert.equal(byId.get('flow-list').children[index].children[0].children[1].textContent,translated(label,language));
 }
 assert.ok(content(byId.get('step-list')).includes(translated(texts[8],language)));
 assert.equal(pickerTitle('alpha'),translated(original.title,language));
};
""".replace("CANONICAL", json.dumps(canonical, ensure_ascii=False)).replace(
        "TEXTS", json.dumps(texts, ensure_ascii=False)
    ).replace("TRANSLATIONS", json.dumps(translations, ensure_ascii=False))


@pytest.mark.parametrize("source_language", ["zh-CN", "en"])
def test_memory_content_switches_both_ways_in_every_surface_without_mutating_draft(source_language):
    javascript(dom_harness() + translated_memory_harness(source_language) + r"""
for(const language of ['zh-CN','en','zh-CN','en']){
 setLanguage(language);assertPresented(language);
 assert.deepEqual(studio.model.draft,canonical);assert.deepEqual(state.draft,canonical);
 assert.equal(studio.model.localDirty,false);assert.equal(posts.length,0);
}
assert.equal(byId.get('allow-actions').checked,false);
""")


@pytest.mark.parametrize("source_language", ["zh-CN", "en"])
def test_apply_posts_original_content_even_when_the_editor_displays_the_other_language(source_language):
    javascript(dom_harness() + translated_memory_harness(source_language) + r"""
setLanguage(OTHER_LANGUAGE);assertPresented(OTHER_LANGUAGE);
button('update_draft').fire('click');await finish();
assert.equal(posts.length,1);const posted=posts[0];assert.equal(posted.action,'update_draft');
for(const field of ['title','goal','agent_prepares','business_checklist'])assert.deepEqual(posted[field],canonical[field]);
assert.deepEqual(posted.steps.map(step=>step.label),canonical.steps.map(step=>step.label));
assert.equal('content_translations' in posted,false);assert.equal('authored_fields' in posted,false);
assert.deepEqual(studio.model.draft,canonical);
""".replace("OTHER_LANGUAGE", json.dumps("en" if source_language == "zh-CN" else "zh-CN")))


def test_identical_source_text_is_scoped_to_each_memory_and_does_not_leak_after_switch():
    javascript(dom_harness() + translated_memory_harness() + r"""
state.memories.push({memory_id:'beta',title:original.title,revisions:[]},{memory_id:'gamma',title:original.title,revisions:[]});
state.content_translations.gamma={[original.title]:{en:'A different saved function','zh-CN':'另一个已保存功能'}};
await studio.refresh();setLanguage('en');
assert.equal(pickerTitle('alpha'),translations[original.title].en);
assert.equal(pickerTitle('beta'),original.title);assert.equal(pickerTitle('gamma'),'A different saved function');
state.draft={...structuredClone(canonical),draft_id:'two',memory_id:'beta'};await studio.refresh();
const second=structuredClone(studio.model.draft);
for(const language of ['zh-CN','en','zh-CN']){
 setLanguage(language);
 assert.equal(byId.get('function-title').value,original.title);assert.equal(byId.get('function-goal').value,original.goal);
 assert.equal(byId.get('step-label').value,texts[6]);assert.equal(byId.get('agent-result-instruction').textContent,texts[8]);
 assert.equal(byId.get('agent-prepares').value,original.agent_prepares.join('\n'));
 assert.equal(byId.get('business-checklist').value,original.business_checklist.join('\n'));
 assert.equal(byId.get('flow-list').children[0].children[0].children[1].textContent,texts[6]);
 assert.deepEqual(studio.model.draft,second);
}
assert.equal(posts.length,0);
""")


def test_translation_updates_refresh_the_picker_without_a_canonical_memory_change():
    javascript(dom_harness() + translated_memory_harness() + r"""
setLanguage('en');assertPresented('en');
state.content_translations.alpha[original.title].en='Updated chart function';
await studio.refresh();
assert.equal(pickerTitle('alpha'),'Updated chart function');
assert.equal(byId.get('function-title').value,'Updated chart function');
assert.deepEqual(studio.model.draft,canonical);assert.equal(posts.length,0);
""")


@pytest.mark.parametrize("field_id,field", [
    ("function-title", "title"), ("function-goal", "goal"), ("step-label", "label"),
])
def test_custom_scalar_edits_survive_language_toggles_and_post_the_edited_value(field_id, field):
    javascript(dom_harness() + translated_memory_harness() + r"""
setLanguage('en');assertPresented('en');
const custom='客户自定义内容 Customer edited value', fieldId=FIELD_ID, field=FIELD;
byId.get(fieldId).value=custom;byId.get(fieldId).fire('input');
for(const language of ['zh-CN','en','zh-CN']){
 setLanguage(language);assert.equal(byId.get(fieldId).value,custom);
 assert.equal(field==='label'?studio.model.draft.steps[0].label:studio.model.draft[field],custom);
}
button('update_draft').fire('click');await finish();assert.equal(posts.length,1);
assert.equal(field==='label'?posts[0].steps[0].label:posts[0][field],custom);
for(const name of ['title','goal','agent_prepares','business_checklist'])
 if(name!==field)assert.deepEqual(posts[0][name],canonical[name]);
if(field!=='label')assert.equal(posts[0].steps[0].label,canonical.steps[0].label);
""".replace("FIELD_ID", json.dumps(field_id)).replace("FIELD", json.dumps(field)))


def test_changed_source_content_is_not_replaced_by_stale_translations():
    javascript(dom_harness() + translated_memory_harness() + r"""
setLanguage('en');assertPresented('en');
state.draft.title='用户改过的图表标题';state.draft.goal='用户改过的完成状态';
state.draft.agent_prepares[0]='用户改过的准备';state.draft.business_checklist[0]='用户改过的核对';
state.draft.steps[0].label='用户改过的步骤';state.draft.steps[0].result_instruction='用户改过的结果指令';
await studio.refresh();const changed=structuredClone(studio.model.draft);
for(const language of ['zh-CN','en','zh-CN']){
 setLanguage(language);
 assert.equal(byId.get('function-title').value,changed.title);assert.equal(byId.get('function-goal').value,changed.goal);
 assert.equal(byId.get('step-label').value,changed.steps[0].label);
 assert.equal(byId.get('agent-result-instruction').textContent,changed.steps[0].result_instruction);
 assert.equal(byId.get('agent-prepares').value.split('\n')[0],changed.agent_prepares[0]);
 assert.equal(byId.get('business-checklist').value.split('\n')[0],changed.business_checklist[0]);
 assert.deepEqual(studio.model.draft,changed);
}
assert.equal(posts.length,0);
""")


@pytest.mark.parametrize("field_id,field", [
    ("agent-prepares", "agent_prepares"), ("business-checklist", "business_checklist"),
])
@pytest.mark.parametrize("edited_index", [0, 1])
def test_editing_one_translated_list_entry_preserves_canonical_untouched_entries(field_id, field, edited_index):
    javascript(dom_harness() + translated_memory_harness() + r"""
setLanguage('en');assertPresented('en');
const fieldId=FIELD_ID, field=FIELD, editedIndex=EDITED_INDEX, custom='这一行由用户修改 User edited this entry';
const displayed=byId.get(fieldId).value.split('\n');displayed[editedIndex]=custom;
byId.get(fieldId).value=displayed.join('\n');byId.get(fieldId).fire('input');
const expected=structuredClone(canonical[field]);expected[editedIndex]=custom;
assert.deepEqual(studio.model.draft[field],expected);
for(const language of ['zh-CN','en','zh-CN']){
 setLanguage(language);
 assert.deepEqual(byId.get(fieldId).value.split('\n'),expected.map(value=>translated(value,language)));
 assert.deepEqual(studio.model.draft[field],expected);
}
button('update_draft').fire('click');await finish();assert.equal(posts.length,1);
assert.deepEqual(posts[0][field],expected);
for(const name of ['title','goal','agent_prepares','business_checklist'])
 if(name!==field)assert.deepEqual(posts[0][name],canonical[name]);
assert.deepEqual(posts[0].steps.map(step=>step.label),canonical.steps.map(step=>step.label));
""".replace("FIELD_ID", json.dumps(field_id)).replace("FIELD", json.dumps(field)).replace("EDITED_INDEX", str(edited_index)))


def duplicate_list_harness(field_id, field, padded=False):
    return translated_memory_harness() + r"""
const fieldId=FIELD_ID, field=FIELD, control=byId.get(fieldId);
const raw=['  准备 A  ','准备 B','准备 C'];
const same=PADDED?'  Same instruction \t':'Same instruction';
state.draft[field]=structuredClone(raw);
Object.assign(state.content_translations.alpha,{
 [raw[0]]:{en:same,'zh-CN':raw[0]},[raw[1]]:{en:same,'zh-CN':raw[1]},
 [raw[2]]:{en:'Last instruction','zh-CN':raw[2]}});
await studio.refresh();setLanguage('en');
// Dispatch beforeinput with the selection before the browser changes the value.
// Deletion keys have a collapsed selection and remove a separate actual range.
const edit=(start,end,replacement,type='insertText',actualStart=start,actualEnd=end)=>{
 control.selectionStart=start;control.selectionEnd=end;
 for(const callback of control.listeners.beforeinput||[])callback({currentTarget:control,inputType:type});
 control.value=control.value.slice(0,actualStart)+replacement+control.value.slice(actualEnd);
 control.selectionStart=control.selectionEnd=actualStart+replacement.length;control.fire('input');
};
const nativeHistory=(value,type)=>{
 const event={currentTarget:control,inputType:type,preventDefault(){assert.fail('native history must not be intercepted')}};
 for(const callback of control.listeners.beforeinput||[])callback(event);
 control.value=value;
 for(const callback of control.listeners.input||[])callback(event);
 assert.equal(control.value,value,'the input handler must preserve native history and its redo target');
};
const rowStart=index=>control.value.split('\n').slice(0,index).reduce((offset,line)=>offset+line.length+1,0);
const assertList=expected=>assert.deepEqual(studio.model.draft[field],expected);
const saveList=async expected=>{
 for(const language of ['zh-CN','en','zh-CN']){
  setLanguage(language);assertList(expected);
  assert.equal(control.value,expected.map(value=>state.content_translations.alpha[value]?.[language]??value).join('\n'));
 }
 button('update_draft').fire('click');await finish();assert.equal(posts.length,1);assert.deepEqual(posts[0][field],expected);
};
""".replace("FIELD_ID", json.dumps(field_id)).replace("FIELD", json.dumps(field)).replace("PADDED", json.dumps(padded))


@pytest.mark.parametrize("field_id,field", [
    ("agent-prepares", "agent_prepares"), ("business-checklist", "business_checklist"),
])
@pytest.mark.parametrize("padded", [False, True], ids=["plain", "padded"])
@pytest.mark.parametrize("operation", [
    "insert-first", "insert-middle", "insert-last", "delete-first", "delete-second", "delete-last", "replace-first", "replace-second", "replace-last",
])
def test_dom_selection_preserves_duplicate_sources_during_insert_delete_and_replace(field_id, field, padded, operation):
    javascript(dom_harness() + duplicate_list_harness(field_id, field, padded) + r"""
const operation=OPERATION, expected=structuredClone(raw), custom='New list entry';
if(operation==='insert-first'){edit(0,0,custom+'\n','insertFromPaste');expected.unshift(custom);}
if(operation==='insert-middle'){const start=rowStart(1);edit(start,start,custom+'\n','insertFromPaste');expected.splice(1,0,custom);}
if(operation==='insert-last'){const end=control.value.length;edit(end,end,'\n'+custom,'insertFromPaste');expected.push(custom);}
if(operation==='delete-first'){edit(0,rowStart(1),'','deleteContentForward');expected.splice(0,1);}
if(operation==='delete-second'){edit(rowStart(1),rowStart(2),'','deleteContentForward');expected.splice(1,1);}
if(operation==='delete-last'){edit(rowStart(2)-1,control.value.length,'','deleteContentBackward');expected.pop();}
if(operation==='replace-first'){edit(0,same.length,custom);expected[0]=custom;}
if(operation==='replace-second'){const start=rowStart(1);edit(start,start+same.length,custom);expected[1]=custom;}
if(operation==='replace-last'){edit(rowStart(2),control.value.length,custom);expected[2]=custom;}
assertList(expected);await saveList(expected);
""".replace("OPERATION", json.dumps(operation)))


@pytest.mark.parametrize("field_id,field", [
    ("agent-prepares", "agent_prepares"), ("business-checklist", "business_checklist"),
])
@pytest.mark.parametrize("position", [0, 1, 3], ids=["first", "middle", "last"])
def test_new_entry_typed_key_by_key_keeps_untouched_padded_translations(field_id, field, position):
    javascript(dom_harness() + duplicate_list_harness(field_id, field, padded=True) + r"""
const position=POSITION, expected=structuredClone(raw);
let caret=position===raw.length?control.value.length:rowStart(position);
edit(caret,caret,'\n','insertLineBreak');
if(position===raw.length)caret++;
assertList(raw);
let typed='';
for(const character of 'New entry'){
 edit(caret,caret,character);caret+=character.length;typed+=character;
 const partial=structuredClone(raw);if(typed.trim())partial.splice(position,0,typed.trim());assertList(partial);
}
expected.splice(position,0,typed);await saveList(expected);
""".replace("POSITION", str(position)))


@pytest.mark.parametrize("field_id,field", [
    ("agent-prepares", "agent_prepares"), ("business-checklist", "business_checklist"),
])
def test_backspace_each_character_then_delete_newline_keeps_the_second_duplicate_source(field_id, field):
    javascript(dom_harness() + duplicate_list_harness(field_id, field) + r"""
for(let caret=same.length;caret>0;caret--){
 edit(caret,caret,'','deleteContentBackward',caret-1,caret);
 assert.deepEqual(studio.model.draft[field].slice(-2),raw.slice(1));
}
assertList(raw.slice(1));
edit(0,0,'','deleteContentForward',0,1);assertList(raw.slice(1));await saveList(raw.slice(1));
""")


@pytest.mark.parametrize("field_id,field", [
    ("agent-prepares", "agent_prepares"), ("business-checklist", "business_checklist"),
])
def test_dirty_poll_between_keystrokes_keeps_the_actual_display_and_canonical_mapping(field_id, field):
    javascript(dom_harness() + duplicate_list_harness(field_id, field, padded=True) + r"""
edit(0,0,'\n','insertLineBreak');edit(0,0,'N');edit(1,1,' ');
const beforePoll=studio.model.draft, buffered=control.value;assertList(['N',...raw]);
await studio.refresh();assert.notEqual(studio.model.draft,beforePoll);assert.equal(control.value,buffered);
edit(2,2,'e');assertList(['N e',...raw]);await saveList(['N e',...raw]);
""")


@pytest.mark.parametrize("field_id,field", [
    ("agent-prepares", "agent_prepares"), ("business-checklist", "business_checklist"),
])
def test_composition_replacements_of_one_duplicate_do_not_rewrite_the_other_source(field_id, field):
    javascript(dom_harness() + duplicate_list_harness(field_id, field, padded=True) + r"""
const start=rowStart(1);edit(start,start+same.length,'拼','insertCompositionText');assertList([raw[0],'拼',raw[2]]);
edit(start,start+1,'拼音','insertCompositionText');assertList([raw[0],'拼音',raw[2]]);
edit(start,start+2,'中文','insertFromComposition');await saveList([raw[0],'中文',raw[2]]);
""")


@pytest.mark.parametrize("field_id,field", [
    ("agent-prepares", "agent_prepares"), ("business-checklist", "business_checklist"),
])
@pytest.mark.parametrize("operation", ["prefix", "suffix", "delete-one", "reorder-unique"])
@pytest.mark.parametrize("select_all", [False, True], ids=["input-only", "select-all-paste"])
def test_whole_field_replacements_consume_sources_in_display_order(field_id, field, operation, select_all):
    javascript(dom_harness() + duplicate_list_harness(field_id, field, padded=True) + r"""
const operation=OPERATION, expected=structuredClone(raw), lines=control.value.split('\n');
if(operation==='prefix'){lines.unshift('New entry');expected.unshift('New entry');}
if(operation==='suffix'){lines.push('New entry');expected.push('New entry');}
// With no edit position the remaining identical row keeps the earliest source.
if(operation==='delete-one'){lines.splice(0,1);expected.splice(1,1);}
if(operation==='reorder-unique'){lines.unshift(lines.pop());expected.unshift(expected.pop());}
if(SELECT_ALL)edit(0,control.value.length,lines.join('\n'),'insertFromPaste');
else{control.value=lines.join('\n');control.fire('input');}
assertList(expected);await saveList(expected);
""".replace("OPERATION", json.dumps(operation)).replace("SELECT_ALL", json.dumps(select_all)))


@pytest.mark.parametrize("field_id,field", [
    ("agent-prepares", "agent_prepares"), ("business-checklist", "business_checklist"),
])
@pytest.mark.parametrize("padded", [False, True], ids=["plain", "padded"])
@pytest.mark.parametrize("operation", ["replace-A", "delete-A"])
@pytest.mark.parametrize("save_redo", [False, True], ids=["save-undo", "save-redo"])
def test_native_undo_and_redo_restore_the_exact_duplicate_sources(field_id, field, padded, operation, save_redo):
    javascript(dom_harness() + duplicate_list_harness(field_id, field, padded) + r"""
const originalDisplay=control.value, changed=structuredClone(raw);
if(OPERATION==='replace-A'){edit(0,same.length,'x');changed[0]='x';}
else{edit(0,rowStart(1),'','deleteContentForward');changed.shift();}
const changedDisplay=control.value;assertList(changed);assert.equal(posts.length,0);
// Moving the caret before Undo must not change which identical source returns.
control.selectionStart=control.selectionEnd=control.value.length;
nativeHistory(originalDisplay,'historyUndo');assertList(raw);assert.equal(posts.length,0);
nativeHistory(changedDisplay,'historyRedo');assertList(changed);assert.equal(posts.length,0);
if(!SAVE_REDO){nativeHistory(originalDisplay,'historyUndo');assertList(raw);}
await saveList(SAVE_REDO?changed:raw);
""".replace("OPERATION", json.dumps(operation)).replace("SAVE_REDO", json.dumps(save_redo)))


@pytest.mark.parametrize("field_id,field", [
    ("agent-prepares", "agent_prepares"), ("business-checklist", "business_checklist"),
])
def test_grouped_native_history_keeps_other_unsaved_input_and_redoes_all_typed_characters(field_id, field):
    javascript(dom_harness() + duplicate_list_harness(field_id, field, padded=True) + r"""
edit(0,0,'Unsaved entry\n','insertFromPaste');const originalDisplay=control.value;
const start=rowStart(1);edit(start,start+same.length,'x');
let caret=start+1;
for(const character of ' edited'){edit(caret,caret,character);caret++;}
const changedDisplay=control.value, changed=['Unsaved entry','x edited',...raw.slice(1)];assertList(changed);
await studio.refresh();
byId.get('step-list').children[1].children[0].fire('click');
nativeHistory(originalDisplay,'historyUndo');assertList(['Unsaved entry',...raw]);
nativeHistory(changedDisplay,'historyRedo');assertList(changed);await saveList(changed);
""")


@pytest.mark.parametrize("field_id,field", [
    ("agent-prepares", "agent_prepares"), ("business-checklist", "business_checklist"),
])
def test_native_history_of_a_new_untranslated_entry_needs_no_source_checkpoint(field_id, field):
    javascript(dom_harness() + duplicate_list_harness(field_id, field, padded=True) + r"""
const originalDisplay=control.value;edit(0,0,'\n','insertLineBreak');
for(const [index,character] of [...'New entry'].entries())edit(index,index,character);
const changedDisplay=control.value;
nativeHistory(originalDisplay,'historyUndo');assertList(raw);assert.equal(Boolean(studio.model.error),false);
nativeHistory(changedDisplay,'historyRedo');assertList(['New entry',...raw]);await saveList(['New entry',...raw]);
""")


@pytest.mark.parametrize("field_id,field", [
    ("agent-prepares", "agent_prepares"), ("business-checklist", "business_checklist"),
])
def test_typing_an_alias_as_a_new_authored_line_has_ordinary_native_history(field_id, field):
    javascript(dom_harness() + duplicate_list_harness(field_id, field) + r"""
edit(0,0,'Same instruction\n','insertFromPaste');const authoredDisplay=control.value;
edit('Same instruction'.length,'Same instruction'.length,'x');const changedDisplay=control.value;
nativeHistory(authoredDisplay,'historyUndo');assertList(['Same instruction',...raw]);assert.equal(Boolean(studio.model.error),false);
nativeHistory(changedDisplay,'historyRedo');assertList(['Same instructionx',...raw]);await saveList(['Same instructionx',...raw]);
""")


@pytest.mark.parametrize("field_id,field", [
    ("agent-prepares", "agent_prepares"), ("business-checklist", "business_checklist"),
])
@pytest.mark.parametrize("plain_kind", ["custom", "unmarked-default"])
def test_plain_list_native_undo_and_redo_are_not_blocked(field_id, field, plain_kind):
    javascript(dom_harness() + duplicate_list_harness(field_id, field) + r"""
const first=PLAIN_KIND==='custom'?'First plain entry':field==='agent_prepares'
 ?'Prepare the data for this task and open the feature’s starting screen.':'Check the data and results for this task.';
state.content_translations={};state.draft[field]=[first,'Second plain entry'];await studio.refresh();
const originalDisplay=control.value;edit(0,first.length,'x');
for(const [offset,character] of [...' edited'].entries())edit(offset+1,offset+1,character);
const changedDisplay=control.value;
nativeHistory(originalDisplay,'historyUndo');assertList(state.draft[field]);assert.equal(Boolean(studio.model.error),false);
nativeHistory(changedDisplay,'historyRedo');assertList(['x edited','Second plain entry']);
button('update_draft').fire('click');await finish();assert.equal(posts.length,1);
assert.deepEqual(posts[0][field],['x edited','Second plain entry']);
""".replace("PLAIN_KIND", json.dumps(plain_kind)))


@pytest.mark.parametrize("field_id,field", [
    ("agent-prepares", "agent_prepares"), ("business-checklist", "business_checklist"),
])
def test_language_change_does_not_apply_history_from_the_previous_language(field_id, field):
    javascript(dom_harness() + duplicate_list_harness(field_id, field, padded=True) + r"""
const englishDisplay=control.value;edit(0,same.length,'x');const changed=['x',...raw.slice(1)];
setLanguage('zh-CN');nativeHistory(englishDisplay,'historyUndo');assertList(changed);
assert.equal(control.value,englishDisplay);assert.equal(byId.get('error-banner').hidden,false);
button('update_draft').fire('click');await finish();assert.equal(posts.length,0);
setLanguage('en');button('save_draft').fire('click');await finish();assert.equal(posts.length,0);
edit(0,control.value.length,'Explicit replacement\nSecond entry','insertFromPaste');
assertList(['Explicit replacement','Second entry']);assert.equal(byId.get('error-banner').hidden,true);
await saveList(['Explicit replacement','Second entry']);
""")


@pytest.mark.parametrize("field_id,field", [
    ("agent-prepares", "agent_prepares"), ("business-checklist", "business_checklist"),
])
@pytest.mark.parametrize("memory_id", ["alpha", "beta"])
def test_a_new_draft_cannot_reuse_the_previous_drafts_historical_sources(field_id, field, memory_id):
    javascript(dom_harness() + duplicate_list_harness(field_id, field, padded=True) + r"""
const originalDisplay=control.value;edit(0,same.length,'x');
button('update_draft').fire('click');await finish();assert.equal(posts.length,1);
const next=['下一份 A','下一份 B','下一份 C'], memoryId=MEMORY_ID;
state.draft={...structuredClone(state.draft),draft_id:'new-draft',memory_id:memoryId,[field]:next};
state.content_translations[memoryId]={...(state.content_translations[memoryId]||{}),
 [next[0]]:{en:same},[next[1]]:{en:same},[next[2]]:{en:'Last instruction'}};
await studio.refresh();assertList(next);
nativeHistory(originalDisplay,'historyUndo');assertList(next);
button('update_draft').fire('click');await finish();assert.equal(posts.length,2);assert.deepEqual(posts[1][field],next);
""".replace("MEMORY_ID", json.dumps(memory_id)))


@pytest.mark.parametrize("field_id,field", [
    ("agent-prepares", "agent_prepares"), ("business-checklist", "business_checklist"),
])
def test_ambiguous_historical_sources_block_posts_until_a_known_state_is_restored(field_id, field):
    javascript(dom_harness() + duplicate_list_harness(field_id, field, padded=True) + r"""
const originalDisplay=control.value;
edit(0,rowStart(1),'','deleteContentForward');const oneRowDisplay=control.value;
nativeHistory(originalDisplay,'historyUndo');assertList(raw);
edit(rowStart(1),rowStart(2),'','deleteContentForward');assertList([raw[0],raw[2]]);
nativeHistory(originalDisplay,'historyUndo');assertList(raw);
// The same visible target has previously meant B+C and A+C. Neither is guessed.
nativeHistory(oneRowDisplay,'historyRedo');assertList(raw);assert.equal(byId.get('error-banner').hidden,false);
button('update_draft').fire('click');await finish();assert.equal(posts.length,0);
button('save_draft').fire('click');await finish();assert.equal(posts.length,0);
nativeHistory(originalDisplay,'historyUndo');assertList(raw);assert.equal(byId.get('error-banner').hidden,true);
await saveList(raw);
""")


@pytest.mark.parametrize("field_id,field", [
    ("agent-prepares", "agent_prepares"), ("business-checklist", "business_checklist"),
])
@pytest.mark.parametrize("reason", ["evicted", "oversized"])
def test_unrecognized_source_history_is_bounded_and_cannot_submit_translations(field_id, field, reason):
    javascript(dom_harness() + duplicate_list_harness(field_id, field) + r"""
const reason=REASON;
state.draft[field]=Array.from({length:reason==='evicted'?12:1},(_,index)=>'来源 '+index);
for(const [index,source] of state.draft[field].entries())state.content_translations.alpha[source]={en:reason==='evicted'?'Translated row '+index:'T'.repeat(65537)};
await studio.refresh();const originalDisplay=control.value;
for(let index=0;index<state.draft[field].length;index++){
 const start=rowStart(index), text=control.value.split('\n')[index];edit(start,start+text.length,'Authored '+index);
}
const trusted=structuredClone(studio.model.draft[field]);nativeHistory(originalDisplay,'historyUndo');assertList(trusted);
assert.equal(byId.get('error-banner').hidden,false);
button('update_draft').fire('click');await finish();assert.equal(posts.length,0);
edit(0,0,'partial ');assertList(trusted);button('save_draft').fire('click');await finish();assert.equal(posts.length,0);
edit(0,control.value.length,'Explicit new entry','insertFromPaste');assertList(['Explicit new entry']);await saveList(['Explicit new entry']);
""".replace("REASON", json.dumps(reason)))
