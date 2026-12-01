"""A passive sample can produce a draft recipe without inventing an input dispatch."""
import pytest

from app.core.json_snapshot import read_json_snapshot, write_json_snapshot
from app.function_memory.demonstration import propose_demonstration_step, read_demonstration
from app.function_memory.image_editor import read_step_edit_context
from app.function_memory.studio import FunctionStudio
from app.function_memory.teaching_mcp import _handle
from tests.test_function_memory_authoring import original
from tests.test_function_memory_demonstration import demonstration
from tests.test_function_studio_retake import RetakeSession
from tests.test_mixed_recording_runtime import mixed
from tests.test_recorded_click import IDENTITY, RECT, setup_adapter


@pytest.fixture
def observation(demonstration):
    session, path, receipt, request = demonstration
    receipt.update(contract_version="function_memory_observed_input.v1", source="observed_input",
        status="observed", finalized=True, observed_order=1, action_executed=None, original_dispatch=None,
        task_effect_verified=None, replay_status="requires_review", dispatch_attempted=False, occurred_at=2, finished_at=2.1,
        physical_down_at=2, physical_up_at=2.1, intent_ready_at=2.1,
        physical_clicks=[dict(down_at=2, up_at=2.1, down_position=[20, 20], up_position=[20, 20],
                              native_down_time_ms=500, native_up_time_ms=600)])
    receipt["before"].update(capture_started_at=1.1, capture_finished_at=1.2)
    receipt["after"].update(capture_started_at=2.2, capture_finished_at=2.3)
    receipt["stability_witness"] = {**receipt["after"], "capture_id":"settled-first",
                                    "capture_started_at":2.11, "capture_finished_at":2.19}
    write_json_snapshot(path, receipt)
    return session, path, receipt, request


@pytest.mark.parametrize("damage", ["after_during", "before_late", "wrong_point", "modified",
    "right", "second_pair", "dispatch", "missing", "unsettled", "legacy_reader", "long_press", "gaps",
    "wrong_control", "same_acquisition", "wrong_geometry"])
def test_cannot_turn_uncertain_or_different_observation_into_a_click(observation, tmp_path, damage):
    session, path, receipt, request = observation
    if damage == "after_during": receipt["after"]["capture_started_at"] = 2.08
    if damage == "before_late": receipt["before"]["capture_finished_at"] = 2.01
    if damage == "wrong_point": receipt["action"]["position"] = [0, 0]
    if damage == "modified": receipt["action"]["modifiers"] = ["Ctrl"]
    if damage == "right": receipt["action"]["click_kind"] = "right"
    if damage == "second_pair": receipt["physical_clicks"] *= 2
    if damage == "dispatch": receipt["dispatch_attempted"] = True
    if damage == "missing": receipt["after"]["status"] = "missing"
    if damage == "unsettled": receipt["observation_settled"] = False
    if damage == "long_press": receipt["physical_clicks"][0]["native_up_time_ms"] += 700
    if damage == "gaps": receipt["gaps"] = ["next_action_before_after_frame"]
    if damage == "wrong_control": request["target_bbox"] = [2, 3, 5, 5]
    if damage == "same_acquisition": receipt["stability_witness"]["capture_id"] = receipt["after"]["capture_id"]
    if damage == "wrong_geometry":
        for value in (receipt, receipt["before"], receipt["after"], receipt["stability_witness"]):
            value["window_rect"] = [0, 0, 800, 600]
    write_json_snapshot(path, receipt)
    with pytest.raises(ValueError):
        propose_demonstration_step(session, tmp_path / "library", request, observed=damage != "legacy_reader")
    assert not (tmp_path / "library").exists()


def test_passive_original_is_bound_to_archive_and_remains_editable(observation, tmp_path):
    session, path, receipt, request = observation
    library = tmp_path / "library"
    with pytest.raises(ValueError):
        read_demonstration(session, receipt["recording_id"], receipt["event_id"])
    candidate = propose_demonstration_step(session, library, request, observed=True)
    assert candidate["source"]["source"] == "observed_input" and candidate["input_executed"] is False
    step = candidate["step"]
    definition = {"schema_version":"function_memory.v1", "memory_id":"observed-memory",
        "title":"Records", "application":candidate["application"], "parameters":{},
        "plan":{"schema_version":"task_plan.v3", "title":"Records", "goal":"Open record",
                "steps":[step], "completion":{"step_id":step["step_id"], "verification":step["verification"]}}}
    context = read_step_edit_context(library, definition, step["step_id"])
    assert context["target_bbox"] == request["target_bbox"]
    assert read_json_snapshot(path) == receipt


def test_agent_inspects_original_drag_without_frames_and_resolves_leading_selection(observation, tmp_path):
    session, _, receipt, _ = observation
    studio = FunctionStudio(tmp_path, tmp_path)
    studio.action({"action": "new_draft", "title": "Draw chart", "goal": "Show selected data"})
    fake = RetakeSession(session, receipt)
    studio.session = fake
    rid = "recording-mixed"
    fake.submit("start-test", {"kind":"function_recording", "request":{
        "action":"start", "recording_id":rid, "click_kind":"auto"}})
    observed = dict(action={"kind":"drag", "start":[1, 2], "end":[20, 25]},
                    before={"status":"missing", "reason":"no_before_frame"},
                    after={"status":"missing", "reason":"next_input"}, gaps=["next_input"], observation_settled=False)
    event = fake.event("drag-selection", **observed)
    fake.submit("stop-test", {"kind":"function_recording", "request":{"action":"stop"}})
    studio.draft["recording_id"] = rid
    studio._adopt_events(fake.recording)
    row = studio.draft["steps"][0]
    assert row["observed_action"] == event["action"] and row["replay_status"] == "needs_agent"
    with pytest.raises(ValueError, match="助手"):
        studio._build()
    binding = {key:studio.state()["draft"].get(key) for key in ("draft_id", "revision_sha256", "draft_edit_token")}
    info, images = _handle(studio, {**binding,"action":"inspect","step_id":row["step_id"]})
    assert images == [] and info["action"]["kind"] == "drag"
    assert [view["reason"] for view in info["views"]] == ["no_before_frame", "next_input"]
    _handle(studio, {**binding,"action":"decide","step_id":row["step_id"],
        "receipt_sha256":info["receipt_sha256"],"kind":"task_input",
        "preparation_instruction":"Select the data for the current chart."})
    assert studio.draft["teaching_decisions"][0]["original_step"]["observed_action"] == event["action"]
    assert "Select the data for the current chart." in studio.draft["agent_prepares"]


def test_mixed_gesture_to_host_png_to_agent_inspection(mixed, tmp_path):
    from app.function_memory.mixed_gestures import MixedGestures
    from app.function_memory.mixed_hook import key_activity
    from app.function_memory.demonstration import validate_observed_click

    engine, hook, clock, controller, pixels, _ = mixed
    reducer = MixedGestures(IDENTITY, RECT, hook.options["on_event"], hook.options["on_interrupt"], clock=clock)
    target = {"window_identity":IDENTITY, "window_rect":RECT, "receiver":IDENTITY["handle"]}
    reducer.start()
    engine.tick()
    for kind, tick in (("left_down", 10035), ("left_up", 10070)):
        clock.now = tick / 1000
        reducer.mouse(kind, target, RECT[0]+20, RECT[1]+20, stamp=tick, now=clock.now)
    pixels["color"] = "blue"
    for clock.now in (10.19, 10.36, 10.60):
        reducer.tick(clock.now)
        engine.tick()
    clock.now = 10.70
    reducer.key(target, *key_activity(0x41, ()), clock.now)
    clock.now = 10.75
    reducer.key(target, *key_activity(0x0d, ()), clock.now)
    reducer.close()
    state = engine.close()
    click, typing, enter = state["events"]
    assert validate_observed_click(click) == {"kind":"click", "click_kind":"single", "position":[20,20]}
    assert [row["action"]["kind"] for row in (typing, enter)] == ["text_input","press_key"]
    assert not controller.calls
    studio = FunctionStudio(tmp_path, tmp_path)
    studio.action({"action":"new_draft", "title":"Mixed", "goal":"Enter data"})
    host = studio.session = RetakeSession(engine.session, {})
    host.recording = state
    studio.draft["recording_id"] = state["recording_id"]
    studio._adopt_events(state)
    current = studio.state()["draft"]
    binding = {key:current.get(key) for key in ("draft_id","revision_sha256","draft_edit_token")}
    rows = current["steps"]
    assert [r["replay_status"] for r in rows] == ["candidate","needs_agent","needs_agent"]
    info, images = _handle(studio, {**binding,"action":"inspect","step_id":click["event_id"]})
    assert info["click"]["position"] == [20,20] and len(images) == 2
    info, images = _handle(studio, {**binding,"action":"inspect","step_id":typing["event_id"]})
    assert info["action"]["value_source"] == "parameter" and not images
