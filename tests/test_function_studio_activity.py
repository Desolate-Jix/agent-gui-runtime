"""Caller progress and receipt recovery through offline sessions and DOM stubs."""
from copy import deepcopy

import pytest

from app.function_memory.studio import FunctionStudio
from tests.test_function_studio_frontend import dom_harness, javascript


class Session:
    allow_local_input = True
    session = None

    def __init__(self):
        self.commands, self.reads, self.receipts = [], [], {}
        self.state = {"phase": "ready", "host_alive": True, "pending_ids": []}

    def submit(self, request_id, command):
        self.commands.append((request_id, deepcopy(command)))
        return {"status": "pending"}

    def result(self, request_id):
        self.reads.append(request_id)
        value = self.receipts.get(request_id, {"status": "pending"})
        if isinstance(value, Exception):
            raise value
        return deepcopy(value)

    def status(self):
        return deepcopy(self.state)


@pytest.mark.parametrize("unavailable", [OSError("temporary read failure"), ValueError("incomplete JSON"),
                                           {"status": "result_unknown"}, {"status": "not_found"}])
def test_original_pending_read_recovers_without_repeating_input_or_leaving_stale_error(tmp_path, unavailable):
    studio = FunctionStudio(tmp_path, tmp_path / "data")
    studio.session = session = Session()
    first = studio.action({"action": "refresh_windows"})
    request_id = session.commands[0][0]
    assert session.reads == [request_id]  # The POST already inspects the original receipt.
    assert first["activity"]["stage"] == "executing"
    assert first["activity"]["pending_requests"] == [
        {"request_id": request_id, "purpose": "discover", "status": "pending"}]

    session.receipts[request_id] = unavailable
    blocked = studio.state()
    assert blocked["activity"]["stage"] == "result_unknown" and blocked["error"]
    assert "refresh_windows" not in blocked["actions"]
    assert "select_window" not in blocked["actions"]
    session.receipts[request_id] = {"status": "returned", "result": {
        "running_windows": [{"handle": 1, "process_id": 2, "title": "Recovered original"}]}}
    recovered = studio.state()
    assert recovered["error"] is None and recovered["activity"]["stage"] == "idle"
    assert recovered["windows"][0]["title"] == "Recovered original"
    assert "select_window" in recovered["actions"] and not studio.pending
    assert session.reads == [request_id] * 3 and len(session.commands) == 1


def test_receipt_recovery_preserves_an_unrelated_controller_error(tmp_path):
    studio = FunctionStudio(tmp_path, tmp_path / "data")
    studio.session = session = Session()
    studio.pending["original"] = "discover"
    session.receipts["original"] = {"status": "result_unknown"}
    studio.state()
    studio.error = "另一项草稿错误"
    session.receipts["original"] = {"status": "returned", "result": {}}
    assert studio.state()["error"] == "另一项草稿错误"


def test_pre_action_review_is_distinct_from_result_verification(tmp_path):
    studio = FunctionStudio(tmp_path, tmp_path / "data")
    studio.session = session = Session()
    session.state["task_plan_run"] = {"status": "pending", "wait_reason": "verification_required",
        "review_scope": "before_dispatch", "active_command_id": "original"}
    assert studio.state()["activity"]["stage"] == "reviewing_before_input"
    assert session.commands == session.reads == []


@pytest.mark.parametrize("reason,stage", [("execution_pending", "executing"),
    ("verification_required", "verifying"), ("grounding_required", "locating"),
    ("result_unknown", "result_unknown"), ("input_required", "waiting")])
def test_shared_agent_run_stage_keeps_original_ids_without_reading_or_advancing_its_commands(tmp_path, reason, stage):
    studio = FunctionStudio(tmp_path, tmp_path / "data")
    studio.session = session = Session()
    session.state.update(pending_ids=["agent-original"], task_plan_run={
        "run_id": "original-run", "status": "waiting", "current_step_id": "chart",
        "active_command_id": "agent-original", "wait_reason": reason})
    activity = studio.state()["activity"]
    assert activity["stage"] == stage and activity["wait_reason"] == reason
    assert activity["active_command_id"] == "agent-original" and activity["step_id"] == "chart"
    assert activity["pending_requests"] == [{"request_id": "agent-original", "status": "pending"}]
    assert session.reads == session.commands == []


def test_activity_feedback_and_recovered_receipt_clear_only_the_server_error():
    javascript(dom_harness() + """
state.activity={stage:'result_unknown'};state.error='原请求结果尚未确认。请检查原会话；不会自动重发操作。';
await studio.refresh();
assert.equal(byId.get('activity-status').hidden,false);
assert.match(byId.get('activity-status').textContent,/原操作结果尚未确认/);
assert.equal(byId.get('error-banner').hidden,false);
state.activity={stage:'idle'};state.error=null;await studio.refresh();
assert.equal(byId.get('activity-status').hidden,true);
assert.equal(byId.get('error-banner').hidden,true);
state.activity={stage:'verifying'};await studio.refresh();
assert.match(byId.get('activity-status').textContent,/核对这一步/);
byId.get('recording-language').value='en';byId.get('recording-language').fire('change');
assert.match(byId.get('activity-status').textContent,/check this step/);
state.activity={stage:'locating'};await studio.refresh();
assert.match(byId.get('activity-status').textContent,/identify the target/);
state.error='server error';await studio.refresh();
state.error=null;postHandler=async()=>{throw new Error('unreadable client response')};
button('save_draft').fire('click');await finish();
assert.equal(byId.get('error-banner').hidden,false);
assert.match(byId.get('error-text').textContent,/could not be read/);
""")


def test_active_pending_is_polled_promptly_without_resubmission_and_stop_survives_inflight_read():
    harness = dom_harness().replace("const studio=ui.mountStudio(documentState);", """
const timers=[];
globalThis.setTimeout=(fn,delay)=>{const timer={fn,delay,cancelled:false};timers.push(timer);return timer};
globalThis.clearTimeout=timer=>{if(timer)timer.cancelled=true};
const studio=ui.mountStudio(documentState);
""").replace("setTimeout(resolve,0)", "setImmediate(resolve)").replace("studio.stopPolling();", "")
    javascript(harness + """
assert.equal(timers.at(-1).delay,1000);
state.actions.push('refresh_windows');await studio.refresh();
postHandler=async body=>{state.activity={stage:'executing',pending_requests:[{request_id:'original'}]};return structuredClone(state)};
button('refresh_windows').fire('click');await finish();
assert.equal(posts.length,1);assert.equal(timers.at(-1).delay,250);
let completeRead, reads=0;
globalThis.fetch=async(url)=>{reads++;assert.equal(url,'/api/state');
 return {ok:true,json:()=>new Promise(resolve=>completeRead=resolve)}};
const read=timers.at(-1).fn();await tick();
assert.equal(reads,1);assert.equal(studio.model.pollPending,true);
studio.stopPolling();completeRead(structuredClone(state));await read;
assert.equal(posts.length,1);assert.equal(timers.filter(timer=>!timer.cancelled).length,0);
assert.equal(studio.model.pollPending,false);
""")
