"""Offline Studio stop → passive menu promotion. No desktop or network."""
from copy import deepcopy
from pathlib import Path

import pytest

from app.core.json_snapshot import read_json_snapshot
from app.function_memory.service import FunctionMemoryService
from app.function_memory.studio import FunctionStudio
from tests.test_function_studio_retake import RetakeSession, action
from tests.test_live_recorded_menu import _record
from tests.test_recorded_click import setup_adapter


def _demo(tmp_path, setup_adapter, monkeypatch, *, enabled=True, stale=False, **scene):
    service, _, directory = _record(tmp_path, setup_adapter, monkeypatch, local=True,
                                    refocus=True, stale_heading=stale, **scene)
    recording = read_json_snapshot(directory / "state.json")
    host = RetakeSession(service.session.session, {})
    host.data_root = tmp_path
    (host.session / "responses").mkdir(exist_ok=True)
    studio = FunctionStudio(tmp_path, tmp_path, shared_session=host)
    studio.set_learning_enabled(enabled)
    calls = []
    handle = FunctionMemoryService.handle

    def track(self, request):
        calls.append(request.copy())
        return handle(self, request)

    monkeypatch.setattr(FunctionMemoryService, "handle", track)
    monkeypatch.setattr("app.function_memory.teaching_proposal.propose_recorded_click",
                        lambda *_args, **_opts: {"status": "needs_review", "reason": "Check the image."})
    studio.action({"action": "start_recording", "ui_language": "en"})
    rid = host.recording["recording_id"]
    host.recording["receipts"] = [{**ref, "path": ref["path"].replace("/menu/", f"/{rid}/")}
                                  for ref in recording["receipts"]]
    for row in recording["events"]:
        host.template = row
        host.event(row["event_id"])
    assert len(studio.state()["draft"]["steps"]) == len(recording["events"])
    return studio, host, calls


_TWO_MENUS = [("Batch", "May", "Other"), ("Main", "Sort", "Find"), ("Sorting", "High first", "Low"),
              ("Sorted", "Filter", "Find"), ("Filtering", "Open only", "Other"), ("Done", "View", "Exit")]


def test_one_recording_exposes_both_saved_revisions_without_enabling_or_replaying(tmp_path, setup_adapter, monkeypatch):
    studio, host, calls = _demo(tmp_path, setup_adapter, monkeypatch, screens=_TWO_MENUS, body=(0, 1, 1, 2, 2, 1))
    state = action(studio, "stop_recording")
    first, second = state["learning_result"]["functions"]
    assert first["memory_id"] != second["memory_id"]
    assert all(state["draft"][key] == value for key, value in first.items())
    assert [s["label"] for s in state["draft"]["steps"]] == ["Sort", "High first"]
    assert len(state["memories"]) == 2
    assert all(m["status"] == "reviewed" and m["enabled_revision_sha256"] is None for m in state["memories"])
    opened = studio.action({"action": "open_memory", **second})
    assert [s["label"] for s in opened["draft"]["steps"]] == ["Filter", "Open only"]
    assert opened["learning_result"] == state["learning_result"]
    assert calls == [{"action": "learn_recording", "recording_id": host.recording["recording_id"]}]
    assert [cmd["request"]["action"] for _, cmd in host.commands] == ["start", "stop"]


@pytest.mark.parametrize("live", [True, False])
def test_ambiguous_selection_keeps_recording_and_only_signals_an_opted_in_client(
        tmp_path, setup_adapter, monkeypatch, live):
    screens = _TWO_MENUS[:3] + [("Batch", "June", "Other")] + _TWO_MENUS[3:]
    studio, host, calls = _demo(tmp_path, setup_adapter, monkeypatch, screens=screens, body=(0, 1, 1, 2, 1, 1, 2))
    studio.set_live_assistance_enabled(live)
    original = [s["step_id"] for s in studio.draft["steps"]]
    state = action(studio, "stop_recording")
    rid = host.recording["recording_id"]
    assert state["learning_result"] == ({"status": "live_assistance_required", "recording_id": rid} if live else None)
    assert not state["memories"]
    assert [s["step_id"] for s in state["draft"]["steps"]] == original
    studio.set_live_assistance_enabled(False)
    assert studio.state()["learning_result"] is None
    assert calls == [{"action": "learn_recording", "recording_id": rid}]
    assert [cmd["request"]["action"] for _, cmd in host.commands] == ["start", "stop"]


def test_opted_in_stop_opens_movable_verified_menu_once(tmp_path, setup_adapter, monkeypatch):
    studio, host, calls = _demo(tmp_path, setup_adapter, monkeypatch)
    rid = host.recording["recording_id"]
    draft_id = studio.draft["draft_id"]
    host.delayed = True
    state = action(studio, "stop_recording")
    assert not calls and not state["memories"]
    host.delayed = False
    state = studio.state()
    draft = state["draft"]
    assert draft["draft_id"] == draft_id and not draft["dirty"]
    assert [step["label"] for step in draft["steps"]] == ["Analyze", "By region"]
    assert draft["adopted_recording_events"] == {rid: sorted(e["event_id"] for e in host.recording["events"])}
    assert state["memories"][0]["status"] == "reviewed"
    assert "trial" in state["actions"] and not {"enable", "reuse"}.intersection(state["actions"])
    for row, step, source in zip(draft["steps"], draft["definition"]["plan"]["steps"], host.recording["events"][-2:]):
        check = step["verification"]["image_check"]
        assert check["template_bbox"] == row["boxes"]["after_bbox"] != check["search_roi"]
        for side in ("before", "after"):
            assert studio.image_bytes(row[side]["url"].split("/")[-1]) == Path(source[side]["image_path"]).read_bytes()
    assert studio.state()["draft"] == FunctionStudio(tmp_path, tmp_path).state()["draft"] == draft
    assert calls == [{"action": "learn_recording", "recording_id": rid}]
    assert [cmd["request"]["action"] for _, cmd in host.commands] == ["start", "stop"]


@pytest.mark.parametrize("case", ["off", "late_opt_in", "opt_out", "edited", "moved", "renamed", "prior", "stale", "ocr"])
def test_preserve_original_timeline_on_uncertainty_or_edits(tmp_path, setup_adapter, monkeypatch, case):
    studio, host, calls = _demo(tmp_path, setup_adapter, monkeypatch, enabled=case not in {"off", "late_opt_in"},
                                stale=case == "stale")
    if case in {"late_opt_in", "opt_out"}:
        studio.set_learning_enabled(case == "late_opt_in")
    elif case == "edited":
        studio.draft["steps"][-1]["boxes"]["target_bbox"] = [149, 32, 111, 40]
    elif case == "moved":
        studio.draft["steps"].reverse()
    elif case == "renamed":
        studio.draft["title"] = "My custom recipe"
    elif case == "prior":
        studio.draft["adopted_recording_events"]["previous"] = ["other"]
    elif case == "ocr":
        def unavailable(_image):
            raise Exception("Offline OCR backend failed")
        monkeypatch.setattr("app.learning_memory.button_text._scan_ocr", unavailable)
    studio._persist()
    original = deepcopy(studio.draft)
    state = action(studio, "stop_recording")
    assert studio.state()["draft"] == state["draft"]
    assert not state["memories"] and state["draft"]["dirty"]
    assert original["title"] == state["draft"]["title"]
    assert original["adopted_recording_events"] == state["draft"]["adopted_recording_events"]
    assert [s["step_id"] for s in original["steps"]] == [s["step_id"] for s in state["draft"]["steps"]]
    assert [s["boxes"] for s in original["steps"]] == [s["boxes"] for s in state["draft"]["steps"]]
    assert any(step.get("teaching", {}).get("status") == "needs_review" for step in state["draft"]["steps"])
    assert len(calls) == (1 if case in {"stale", "ocr"} else 0)
    assert len(host.commands) == 2


@pytest.mark.parametrize("change_session", [False, True])
def test_defer_while_host_pending_and_never_transfer_between_sessions(
        tmp_path, setup_adapter, monkeypatch, change_session):
    studio, host, calls = _demo(tmp_path, setup_adapter, monkeypatch)
    status = host.status
    host.status = lambda: {**status(), "pending_ids": ["other-request"]}
    state = action(studio, "stop_recording")
    assert not calls and not state["memories"]
    assert len(state["draft"]["steps"]) == 5 and "teaching_pending_recording" in state["draft"]
    host.status = status
    if change_session:
        host.session = tmp_path / "other-session"
        host.session.mkdir()
    state = studio.state()
    assert "teaching_pending_recording" not in state["draft"]
    assert len(calls) == len(state["memories"]) == (0 if change_session else 1)
    assert len(state["draft"]["steps"]) == (5 if change_session else 2)
    assert len(host.commands) == 2
