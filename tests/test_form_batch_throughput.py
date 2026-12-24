"""Agent 当前会话、多字段虚构资料，只用仿真 UIA 和本地临时回执。"""
import builtins
from hashlib import sha256
import json
from pathlib import Path
from time import perf_counter
from types import SimpleNamespace

import pytest

from app.agent import windows_text_field_reader
from app.agent.text_field_evidence import TextFieldIdentity, TextFieldSnapshot
from app.core.json_snapshot import read_json_snapshot, write_json_snapshot
from app.core.session_input_terminal import inspect_session_input_terminal
from app.desktop_review.external_mapping import canonical_json_bytes
from app.vision import agent_command_jobs
from app.execution import input_sequence
from test_agent_command_jobs import env, _found, _wait
from test_input_sequence import Coordinator


def _large_form(env, monkeypatch, count, *, fail_at=None):
    jobs, co, store = env
    fields = [{"kind": "text", "field_goal": f"Label {i}", "label": f"Label {i}", "text": f"样本 {i}"}
              for i in range(count)]
    command = {"kind": "form_fill", "request": {"text_navigation": "tab_sequence", "fields": fields}}
    identity = {"target_window_handle": 100, "process_id": 200, "process_create_time": 1.5}
    path = store.session_root / "agent-commands" / "many.json"
    original = agent_command_jobs.write_json_snapshot
    writes, seen, reads = [], [], []

    def record(filename, state):
        at = perf_counter()
        original(filename, state)
        writes.append((filename.stat().st_size, (perf_counter() - at) * 1000))
        if state["dispatch_in_progress"]:
            seen.append((state["dispatch_attempts"][-1]["index"], state["dispatch_attempts"][-1]["status"],
                         len(state["progress"]["completed_fields"])))

    index = 0
    values = [""] * count
    co._windows = lambda: None
    co.failure = co.missing_image = None

    def execute(**kwargs):
        nonlocal index
        local = Coordinator.execute_local_step(co, **kwargs)
        local.update(step_id=f"attempt-{len(co.calls)}", target_identity=identity, operation=kwargs["operation"])
        payload = kwargs["request"]
        if kwargs["operation"] == "press_key":
            assert payload["key"] == "Tab"
            index += 1
        elif kwargs["operation"] == "type_text":
            assert payload["text"] == fields[index]["text"]
            values[index] = "unexpected" if index == fail_at else payload["text"]
        else:
            target = kwargs["grounding_target"]
            plan = target.plan(image_path=jobs.capture_current()["image_path"], goal=payload["goal"], identity=identity)
            point = plan["pre_click_decision"]["selected_click_point"]
            target.before_dispatch(point, identity)
            local["response"]["data"]["result"]["selected_click_point"] = point
        return local

    def probe(manager, handle, pid, label, previous):
        assert (handle, pid, label) == (100, 200, fields[index]["label"])
        return {"runtime_id": [index + 1], "control_type": "Edit", "bbox": [1, 1, 80, 40]}

    def read(field_id, capture):
        reads.append(index)
        target = TextFieldIdentity(field_id, 100, 200, 1.5, (index + 1,), (0, 0, 100, 80), (1, 1, 80, 40))
        return TextFieldSnapshot(target, capture["sha256"], str(len(reads)), len(reads),
                                 "uia_value", values[index], None)

    monkeypatch.setattr(agent_command_jobs, "write_json_snapshot", record)
    monkeypatch.setattr(co, "execute_local_step", execute)
    monkeypatch.setattr(windows_text_field_reader, "probe_tab_focus_target", probe)
    monkeypatch.setattr(input_sequence, "_focus_field_binding", lambda *a: probe(None, 100, 200, "Label 0", None))
    monkeypatch.setattr(input_sequence, "_read_field",
        lambda co, target, point, capture, field_id, expected, **kw: read(field_id, capture))
    monkeypatch.setattr(input_sequence, "_read_local_focus",
        lambda co, target, capture, field_id, bound, expected: read(field_id, capture))
    started = perf_counter()
    accepted = jobs.start("many", command, {"handle": 100, "process_id": 200},
                          {"image_transport": "supported", "current_vision": "supported"})
    pending = _wait(jobs, "many", "awaiting_grounding")["pending_grounding"]
    found = _found(pending)
    found["candidates"][0]["label"] = fields[0]["label"]
    store.resolve(pending["request_id"], found)
    continued = jobs.resume("many", pending["request_id"], "first")
    jobs._jobs["many"].thread.join(15)
    state = jobs.get("many")
    wall = (perf_counter() - started) * 1000
    wait = state["recognition_handoffs"][0]["wait"]
    print(f"fields={count} writes={len(writes)} total_bytes={sum(size for size, _ in writes)} "
          f"write_ms={sum(ms for _, ms in writes):.2f} wall_ms={wall:.2f} "
          f"form_ms={state['result']['total_ms']} handoff_ms={(wait['ended_ns'] - wait['started_ns']) / 1e6:.2f}")
    attempted = count if fail_at is None else fail_at + 1
    assert reads == [i for i in range(attempted) for _ in range(2)]
    assert seen == [(i + 1, "started", i // 2) for i in range(2 * attempted)]
    assert len(co.calls) == len(state["dispatch_attempts"]) == 2 * attempted
    disk = read_json_snapshot(path)
    assert disk == state
    receipts = [step["receipt"] for field in disk["result"]["fields"] for step in field["steps"]]
    assert [item["receipt_sha256"] for item in disk["local_invocations"]] == [
        sha256(canonical_json_bytes(receipt)).hexdigest() for receipt in receipts]
    assert state["dispatch_in_progress"] is False and state["automatic_retry_allowed"] is False
    resume = {"kind": "agent_command_continue", "request": {
        "command_id": "many", "grounding_request_id": pending["request_id"]}}
    for folder in ("commands", "responses"):
        (store.session_root / folder).mkdir()
    for key, request, response in (("many", command, accepted), ("first", resume, continued)):
        write_json_snapshot(store.session_root / "commands" / (key + ".json"), request)
        write_json_snapshot(store.session_root / "responses" / (key + ".json"),
                            {"status": "returned", "command": request, "result": response})
    proof = inspect_session_input_terminal(store.session_root, store.session_root.parent / "memory-library")
    assert proof["commands"]["many"]["action_executed"] is True
    assert proof["commands"]["many"]["terminal_status"] == state["status"]
    return state


@pytest.mark.parametrize("count", [6, 12])
def test_large_form_retains_checkpoints_and_final_receipts(env, monkeypatch, count):
    state = _large_form(env, monkeypatch, count)
    assert state["status"] == "completed" and state["result"]["completed_fields"] == list(range(count))
    assert all(row["check"]["status"] == "matched" for row in state["result"]["fields"])


def test_large_form_stops_at_first_wrong_value(env, monkeypatch):
    original = builtins.__import__
    def guard(name, *args, **kwargs):
        if name == "app.core.screenshot":
            pytest.fail("a known value mismatch must not initialize a desktop backend in this worker")
        return original(name, *args, **kwargs)
    monkeypatch.setattr(builtins, "__import__", guard)
    state = _large_form(env, monkeypatch, 12, fail_at=7)
    result = state["result"]
    assert state["status"] == "failed" and result["interrupted_at"] == 7
    assert result["completed_fields"] == list(range(7)) and result["unattempted_fields"] == [8, 9, 10, 11]
    assert result["error"]["code"] == "input_value_mismatch"


def test_snapshot_replacement_failure_keeps_published_progress_and_copies_isolated(env, monkeypatch):
    jobs, _, store = env
    path = store.session_root / "agent-commands" / "many.json"
    path.parent.mkdir(exist_ok=True)
    job = SimpleNamespace(command_id="many", measurement_changes={})
    jobs._snapshots["many"] = {"status": "running", "dispatch_attempts": []}
    progress = {"contract_version": "form_fill_v1", "completed_fields": [0], "phase": "check_input"}
    returned = jobs._update(job, progress=progress)
    progress["completed_fields"].append(1)
    returned["dispatch_attempts"].append({"status": "started"})
    prior = jobs.get("many")
    assert prior["dispatch_attempts"] == [] and prior["progress"]["completed_fields"] == [0]
    assert read_json_snapshot(path) == prior and len(path.read_bytes().splitlines()) == 1

    def refuse_replace(temp, dest):
        assert temp != dest and temp.parent == dest.parent
        assert read_json_snapshot(temp)["progress"]["completed_fields"] == [0, 1]
        raise OSError("publication_failed")

    monkeypatch.setattr(Path, "replace", refuse_replace)
    with pytest.raises(OSError, match="publication_failed"):
        jobs._update(job, progress=progress)
    assert jobs.get("many") == read_json_snapshot(path) == prior


def test_nonform_worker_preserves_existing_json_layout(tmp_path):
    path = tmp_path / "other.json"
    state = {"status": "running", "progress": {"contract_version": "input_sequence_v1", "value": "样本"}}
    agent_command_jobs.write_json_snapshot(path, state)
    assert path.read_text(encoding="utf-8") == json.dumps(state, ensure_ascii=False, indent=2) + "\n"
