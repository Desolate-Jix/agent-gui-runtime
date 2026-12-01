"""Exercise the workbench entry and durable recording timeline without using the desktop."""
from copy import deepcopy

import pytest

from app.core.json_snapshot import write_json_snapshot
from app.function_memory.studio import FunctionStudio
from tests.test_function_memory_authoring import original
from tests.test_function_memory_demonstration import demonstration
from tests.test_function_memory_observed_teaching import observation
from tests.test_function_studio_retake import RetakeSession, action


def test_one_click_mixed_recording_saves_and_reopens_complete_timeline(observation, tmp_path):
    session, _, template, _ = observation
    studio = FunctionStudio(tmp_path, tmp_path)
    host = studio.session = RetakeSession(session, template)
    assert "start_recording" in studio.state()["actions"] and not studio.draft
    state = studio.action({"action": "start_recording", "click_kind": "auto"})
    recording_id = state["recording"]["recording_id"]
    assert host.commands[-1][1]["request"]["click_kind"] == "auto"
    assert studio.draft["title"] and studio.draft["steps"] == []
    examples = [("drag", {"kind": "drag", "from": [1, 1], "to": [30, 30]}),
                ("context", {"kind": "click", "click_kind": "right", "position": [15, 10]}),
                ("key", {"kind": "press_key", "key": "Esc"}),
                ("text", {"kind": "text_input", "method": "paste", "value_source": "parameter"}),
                ("window", {"kind": "window_change", "direction": "leave"}),
                ("wheel", {"kind": "scroll", "axis": "vertical", "delta": 120}),
                ("other", {"kind": "unknown", "reason": "unclassified"})]
    unknown_frame = {"status": "missing", "reason": "no_eligible_pre_input_frame"}
    for order, (eid, observed_action) in enumerate(examples, start=1):
        host.event(eid, observed_order=order, occurred_at=order, finished_at=order + 0.1,
                   finalized=False, action=observed_action, before=unknown_frame, after=unknown_frame,
                   stability_witness=unknown_frame, observation_settled=False, gaps=["no_eligible_pre_input_frame"])
        assert eid not in [row["step_id"] for row in studio.state()["draft"]["steps"]]
        # The latest event is first provisional, then finalized in place with the same ID.
        final = host.recording["events"][-1]
        final["finalized"] = True
        host.persist()
        write_json_snapshot(session / "function-recordings" / recording_id / "events" / (eid + ".json"), final)
    state = action(studio, "stop_recording")
    ids = [eid for eid, _ in examples]
    steps = state["draft"]["steps"]
    assert [row["step_id"] for row in steps] == ids
    assert [row["observed_action"] for row in steps] == [value for _, value in examples]
    assert all(row["replay_status"] == "needs_agent" and row["before"] is None for row in steps)
    assert all(row["source"]["kind"] == "observed_input" and row["source"]["recording_id"] == recording_id for row in steps)
    assert len(studio.state()["draft"]["steps"]) == len(ids)
    saved = action(studio, "save_draft")
    assert saved["draft"]["timeline_saved_token"] == saved["draft"]["draft_edit_token"]
    assert not saved["memories"] and not {"review_draft", "trial", "reuse"}.intersection(saved["actions"])
    with pytest.raises(ValueError):
        action(studio, "trial")
    reboot = FunctionStudio(tmp_path, tmp_path)
    assert reboot.state()["draft"]["steps"] == steps
    record_id = saved["draft"]["draft_id"]
    switched = reboot.action({"action": "new_draft", "title": "Other", "goal": "Other"})
    listing, = switched["working_drafts"]
    assert listing["draft_id"] == record_id and listing["title"] == saved["draft"]["title"]
    assert listing["step_count"] == len(ids) and listing["saved_at_ms"] > 0
    with pytest.raises(ValueError, match="edit_conflict"):
        reboot.action({"action": "open_timeline", "timeline_id": record_id, "previous_draft": {}})
    with pytest.raises(ValueError, match="不可用"):
        reboot.action({"action": "open_timeline", "timeline_id": "../current"})
    reopened = reboot.action({"action": "open_timeline", "timeline_id": record_id})
    assert reopened["draft"]["steps"] == steps
    assert reopened["draft"]["timeline_saved_token"] == reopened["draft"]["draft_edit_token"]


def test_empty_start_rejects_stale_binding_and_requires_input_permission(demonstration, tmp_path):
    session, _, template, _ = demonstration
    studio = FunctionStudio(tmp_path, tmp_path)
    host = studio.session = RetakeSession(session, template)
    request = {"action": "start_recording", "click_kind": "auto", "draft_id": "stale"}
    with pytest.raises(ValueError, match="edit_conflict"):
        studio.action(request)
    assert studio.draft is None and not host.commands
    host.allow_local_input = False
    for verb in ("start_recording", "arm_recording_shortcut"):
        with pytest.raises(ValueError):
            studio.action({"action": verb, "click_kind": "auto"})
    assert studio.draft is None and not host.commands
    host.allow_local_input = True
    studio.action({"action": "new_draft", "title": "Existing", "goal": "Keep"})
    before = deepcopy(studio.draft)
    with pytest.raises(ValueError, match="草稿"):
        studio.action({"action": "start_recording", "click_kind": "auto"})
    assert before == studio.draft and not host.commands


def test_click_candidate_can_be_saved_as_timeline_when_target_regions_remain_open(observation, tmp_path):
    session, _, receipt, _ = observation
    studio = FunctionStudio(tmp_path, tmp_path)
    host = studio.session = RetakeSession(session, receipt)
    studio.action({"action": "start_recording", "click_kind": "auto"})
    host.event("observed-click")
    action(studio, "stop_recording")
    draft = studio.state()["draft"]
    row, = draft["steps"]
    assert row["replay_status"] == "candidate"
    action(studio, "update_draft", title=draft["title"], goal=draft["goal"], agent_prepares=draft["agent_prepares"],
           business_checklist=draft["business_checklist"], steps=[{"step_id": row["step_id"], "label": row["label"],
               "boxes": {"target_bbox": None, "anchor_bbox": None, "after_bbox": None}}])
    saved = action(studio, "save_draft")
    assert saved["draft"]["timeline_requires_work"] and not saved["memories"]
    assert saved["working_drafts"][0]["step_count"] == 1
    assert {"review_draft", "trial", "reuse"}.isdisjoint(saved["actions"])


def test_preview_matches_one_click_in_mixed_timeline_without_promoting_the_other_steps(observation, tmp_path):
    session, _, receipt, request = observation
    studio = FunctionStudio(tmp_path, tmp_path)
    host = studio.session = RetakeSession(session, receipt)
    studio.action({"action": "start_recording", "click_kind": "auto"})
    host.event("click")
    missing = {"status": "missing", "reason": "no_eligible_frame"}
    host.event("type", action={"kind": "text_input", "method": "typing", "value_source": "parameter"},
               occurred_at=3, finished_at=3.1, observed_order=2, before=missing, after=missing,
               stability_witness=missing, observation_settled=False, gaps=["no_eligible_frame"])
    draft = action(studio, "stop_recording")["draft"]
    click, typing = draft["steps"]
    click["boxes"] = {name: request[name] for name in ("target_bbox", "anchor_bbox", "after_bbox")}
    action(studio, "update_draft", title=draft["title"], goal=draft["goal"], agent_prepares=draft["agent_prepares"],
           business_checklist=draft["business_checklist"], steps=[click, typing])
    commands = deepcopy(host.commands)

    saved = action(studio, "preview_step", step_id="click")["draft"]
    preview = saved["steps"][0]["preview"]
    assert preview["target_resolution"]["status"] == "matched"
    assert preview["can_authorize_input"] is False and preview["live_trial"] is False
    assert saved["steps"][1]["replay_status"] == "needs_agent" and "preview" not in saved["steps"][1]
    with pytest.raises(ValueError, match="助手"):
        action(studio, "preview_step", step_id="type")
    with pytest.raises(ValueError, match="步骤列表"):
        action(studio, "preview_step", step_id="removed-step")
    with pytest.raises(ValueError, match="助手"):
        studio._build()
    saved_state = action(studio, "save_draft")
    assert saved_state["draft"]["timeline_requires_work"] and not saved_state["memories"]
    assert {"trial", "reuse", "review_draft"}.isdisjoint(saved_state["actions"])
    assert host.commands == commands


def test_shortcut_from_fresh_workbench_starts_and_stops_same_mixed_recording(demonstration, tmp_path, monkeypatch):
    from app.function_memory import studio_shortcuts
    from tests.test_function_studio_shortcut import Listener, EXCEL
    session, _, template, _ = demonstration
    studio = FunctionStudio(tmp_path, tmp_path)
    host = studio.session = RetakeSession(session, template)
    monkeypatch.setattr(studio_shortcuts, "WindowsRecordingHotkey", Listener)
    monkeypatch.setattr(studio_shortcuts, "read_window_identity", lambda handle=None: EXCEL)
    state = studio.action({"action": "arm_recording_shortcut", "click_kind": "auto"})
    assert state["recording_shortcut"]["armed"] and not host.commands
    listener = studio._recording_shortcut.registration
    listener.callback(EXCEL)
    start = host.commands[-1][1]["request"]
    assert (start["action"], start["click_kind"]) == ("start", "auto")
    assert start["expected_window_identity"] == EXCEL
    listener.callback(EXCEL)
    assert [cmd["request"]["action"] for _, cmd in host.commands] == ["start", "stop"]
    assert studio.state()["recording"]["recording_id"] == start["recording_id"] and listener.closed
