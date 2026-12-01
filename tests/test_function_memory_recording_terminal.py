"""Manual input is part of the original maintenance/recovery evidence catalog."""
from copy import deepcopy
from pathlib import Path

import pytest

from app.core.json_snapshot import read_json_snapshot, write_json_snapshot
from app.core.session_input_terminal import inspect_session_input_terminal
from app import runtime_task_ledger as ledger
from tests.test_function_memory_recording_runtime import runtime, receipt
from tests.test_recorded_click import setup_adapter, intent, double_intent, double_dispatch
from tests.test_runtime_task_ledger import scene as ledger_scene


@pytest.fixture
def scene(tmp_path, setup_adapter):
    engine, hooks, gates, clock, capture, controller = runtime(tmp_path, setup_adapter)
    capture.write_images = True
    capture.root = engine.session / "captures"
    controls = []
    def publish():
        write_json_snapshot(engine.session / "report.json", {"function_recording": engine.status()})
    def control(action, **fields):
        identity = "control-" + str(len(controls))
        command = {"kind": "function_recording", "request": {"action": action, **fields}}
        controls.append(identity)
        for folder in ("commands", "responses"):
            (engine.session / folder).mkdir(parents=True, exist_ok=True)
        write_json_snapshot(engine.session / "commands" / (identity + ".json"), command)
        result = engine.handle(command["request"])
        write_json_snapshot(engine.session / "responses" / (identity + ".json"),
            {"command": command, "status": "returned", "result": result})
        publish()
        return result
    def inspect():
        return inspect_session_input_terminal(engine.session, engine.session.parent / "memory-library")
    control("start", recording_id="lesson-1", goal="Open record")
    yield engine, hooks, clock, capture, controller, control, publish, inspect
    if engine.status()["owns_input"]:
        hooks[-1].fail_close = False
        engine.close()


def mutate_state(scene, transform):
    engine, _hooks, _clock, _capture, _controller, _control, _publish, _inspect = scene
    path = engine.session / "function-recordings/lesson-1/state.json"
    state = read_json_snapshot(path)
    transform(state)
    write_json_snapshot(path, state)
    write_json_snapshot(engine.session / "report.json", {"function_recording": state})


def test_clean_empty_recording_is_settled_but_start_is_never_zero_input_proof(scene):
    engine, hooks, clock, capture, controller, control, publish, inspect = scene
    control("stop")
    before = {path: path.read_bytes() for path in engine.session.rglob("*") if path.is_file()}
    proof = inspect()
    assert proof["input_terminal_settlement_verified"] is True
    assert proof["commands"]["control-0"] == {"kind": "function_recording", "terminal_status": "control_only", "action_executed": None}
    assert proof["function_recordings"]["lesson-1"]["events"] == {}
    assert before == {path: path.read_bytes() for path in engine.session.rglob("*") if path.is_file()}
    assert not controller.calls


@pytest.mark.parametrize("mode,fact", [("success", True), ("after_failed", True), ("before_failed", False), ("known_false", False)])
def test_known_original_manual_facts_and_images_are_closed_into_same_catalog(scene, mode, fact):
    engine, hooks, clock, capture, controller, control, publish, inspect = scene
    if mode == "after_failed": capture.fail_at = 2
    elif mode == "before_failed": capture.fail_at = 1
    elif mode == "known_false":
        controller.error = RuntimeError("controller rejected before down")
        controller.error.click_sequence = {"input_attempted": False}
    assert engine.offer_intent(intent(clock))
    engine.tick()
    control("stop")
    proof = inspect()
    event = proof["function_recordings"]["lesson-1"]["events"]["click-1"]
    assert event["action_executed"] is fact
    assert "function-recordings/lesson-1/events/click-1.json" in proof["files"]
    assert "function-recordings/lesson-1/state.json" in proof["files"]
    if mode != "before_failed": assert "captures/1.png" in proof["files"]
    assert proof["commands"]["control-0"]["action_executed"] is None


def test_unknown_dispatch_cannot_be_hidden_by_returned_start_or_normal_hook_cleanup(scene):
    engine, hooks, clock, capture, controller, control, publish, inspect = scene
    controller.error = RuntimeError("input outcome unknown")
    assert engine.offer_intent(intent(clock))
    engine.tick()
    control("stop")
    assert engine.status()["hook_cleanup_verified"] is True
    with pytest.raises(ValueError, match="event_unsettled"): inspect()


@pytest.mark.parametrize("interval,status", [(110, "recorded"), (650, "incomplete")])
def test_double_cleanup_preserves_known_input_even_when_semantics_cannot_be_taught(scene, interval, status):
    engine, hooks, clock, capture, controller, control, publish, inspect = scene
    control("pause")
    control("resume", click_kind="double")
    controller.result = double_dispatch(interval)
    assert engine.offer_intent(double_intent(clock, "click-1")) is True
    engine.tick()
    assert receipt(engine.session.parent)["status"] == status
    control("stop")
    proof = inspect()
    assert proof["input_terminal_settlement_verified"] is True
    assert proof["function_recordings"]["lesson-1"]["events"]["click-1"] == {
        "action_executed": True, "terminal_status": status}
    assert controller.options == [2]


def test_partial_double_remains_unknown_after_stop_and_cannot_release_as_zero_input(scene):
    engine, hooks, clock, capture, controller, control, publish, inspect = scene
    control("pause")
    control("resume", click_kind="double")
    error = RuntimeError("first click completed before cancellation")
    error.click_sequence = {"requested_click_count": 2, "completed_clicks": 1, "input_attempted": True}
    controller.error = error
    assert engine.offer_intent(double_intent(clock, "click-1")) is True
    engine.tick()
    control("stop")
    assert receipt(engine.session.parent)["action_executed"] is None
    with pytest.raises(ValueError, match="event_unsettled"):
        inspect()


def test_returned_start_with_active_recording_is_not_settled(scene):
    with pytest.raises(ValueError, match="active_or_cleanup_unverified"): scene[-1]()


def test_hook_cleanup_pending_and_live_native_thread_are_both_unsettled(scene):
    engine, hooks, clock, capture, controller, control, publish, inspect = scene
    hooks[0].fail_close = True
    control("stop")
    with pytest.raises(ValueError, match="active_or_cleanup_unverified"): inspect()
    hooks[0].fail_close = False
    control("stop")
    mutate_state(scene, lambda state: state["hook"].update(native_thread_alive=True))
    with pytest.raises(ValueError, match="hook_unverified"): inspect()


@pytest.mark.parametrize("mode", ["missing_receipt", "source", "unknown", "false_relabel", "dispatch_contradiction", "orphan", "reference"])
def test_missing_changed_or_contradictory_event_sources_never_release(scene, mode):
    engine, hooks, clock, capture, controller, control, publish, inspect = scene
    assert engine.offer_intent(intent(clock))
    engine.tick()
    control("stop")
    path = engine.session / "function-recordings/lesson-1/events/click-1.json"
    value = read_json_snapshot(path)
    if mode == "missing_receipt": path.unlink()
    elif mode == "source":
        value["source"] = "runtime"
        write_json_snapshot(path, value)
    elif mode == "unknown":
        value["action_executed"] = None
        write_json_snapshot(path, value)
        mutate_state(scene, lambda state: state["events"][0].update(action_executed=None))
    elif mode == "false_relabel":
        value["action_executed"] = False
        write_json_snapshot(path, value)
        def change(state):
            state["events"][0]["action_executed"] = False
            state["receipts"][0]["action_executed"] = False
        mutate_state(scene, change)
    elif mode == "dispatch_contradiction":
        value["original_dispatch"]["clicked"] = False
        write_json_snapshot(path, value)
        mutate_state(scene, lambda state: state["events"][0]["dispatch_result"]["original_dispatch"].update(clicked=False))
    elif mode == "orphan": write_json_snapshot(path.with_name("orphan.json"), value)
    elif mode == "reference": mutate_state(scene, lambda state: state["receipts"][0].update(path="other.json"))
    with pytest.raises(ValueError, match="session_input_"): inspect()


def test_missing_start_and_changed_original_pixels_cannot_release(scene):
    engine, hooks, clock, capture, controller, control, publish, inspect = scene
    assert engine.offer_intent(intent(clock))
    engine.tick()
    control("stop")
    before = (engine.session / "commands/control-0.json").read_bytes()
    command = read_json_snapshot(engine.session / "commands/control-0.json")
    command["request"] = {"action": "status"}
    write_json_snapshot(engine.session / "commands/control-0.json", command)
    response = read_json_snapshot(engine.session / "responses/control-0.json")
    response["command"] = command
    write_json_snapshot(engine.session / "responses/control-0.json", response)
    with pytest.raises(ValueError, match="start_binding_missing"): inspect()
    (engine.session / "commands/control-0.json").write_bytes(before)
    response["command"] = read_json_snapshot(engine.session / "commands/control-0.json")
    write_json_snapshot(engine.session / "responses/control-0.json", response)
    (engine.session / "captures/1.png").write_bytes(b"changed")
    with pytest.raises(ValueError, match="session_input_"): inspect()


def test_cancelled_queued_intent_is_known_not_dispatched_and_multiple_recordings_keep_history(scene):
    engine, hooks, clock, capture, controller, control, publish, inspect = scene
    assert engine.offer_intent(intent(clock))
    control("stop")
    control("start", recording_id="lesson-2")
    control("stop")
    proof = inspect()
    assert set(proof["function_recordings"]) == {"lesson-1", "lesson-2"}
    assert proof["function_recordings"]["lesson-1"]["events"]["click-1"]["action_executed"] is False
    assert not capture.calls and not controller.calls


@pytest.mark.parametrize("mode", ["empty", "known_input", "unknown", "hook_pending", "active"])
def test_installation_ledger_releases_only_verified_original_recordings(scene, ledger_scene, mode):
    engine, hooks, clock, capture, controller, control, publish, inspect = scene
    if mode in {"known_input", "unknown"}:
        if mode == "unknown": controller.error = RuntimeError("unknown original input")
        assert engine.offer_intent(intent(clock))
        engine.tick()
    if mode == "hook_pending": hooks[0].fail_close = True
    if mode != "active": control("stop")
    journal = deepcopy(ledger_scene.journal)
    journal["session_name"] = engine.session.name
    write_json_snapshot(engine.session / "session-resources.json", journal)
    # Even a generic stopped/clean host header cannot erase recording evidence.
    report = {**ledger_scene.report, "function_recording": engine.status()}
    write_json_snapshot(engine.session / "report.json", report)
    ledger.register(ledger_scene.root, engine.session)
    entry = next(ledger.registry_directory(ledger_scene.root).glob("*.json"))
    if mode in {"empty", "known_input"}:
        result = ledger.read_session_status(ledger_scene.root, engine.session)
        assert result["settled"] is True
        assert ledger.clear(ledger_scene.root, engine.session)["cleared"] is True
        assert not entry.exists()
    else:
        before = entry.read_bytes()
        with pytest.raises(ledger.RuntimeTaskLedgerError): ledger.clear(ledger_scene.root, engine.session)
        assert entry.read_bytes() == before
