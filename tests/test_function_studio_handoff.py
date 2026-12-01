"""Read-only result display and shared-session lifetime; no desktop is used."""
from copy import deepcopy
from hashlib import sha256

from PIL import Image
import pytest

from app.function_memory.service import FunctionMemoryService
from app.function_memory.studio import FunctionStudio
from tests.test_function_memory_handoff import finished, second_run
from tests.test_function_memory_verification import complete_memory_original


class SharedSession:
    def __init__(self, root, *, alive=True, allow=True):
        self.data_root = root
        self.session = root / ("session-" + "9" * 32)
        self.session.mkdir()
        self.allow_local_input = allow
        self.alive = alive
        self.run = None
        self.started = self.closed = 0

    def status(self):
        return {"phase": "ready" if self.alive else "not_started", "host_alive": self.alive,
            "target": {"handle": 42, "process_id": 84}, "task_plan_run": deepcopy(self.run)}

    def start(self, **kwargs):
        self.started += 1
        raise AssertionError("Studio must not restart the Agent's shared session")

    def close(self):
        self.closed += 1

    def submit(self, *args, **kwargs):
        raise AssertionError("Displaying results must not submit an action")


@pytest.fixture
def shared(tmp_path):
    session = SharedSession(tmp_path)
    studio = FunctionStudio(tmp_path, tmp_path, shared_session=session)
    return studio, session


def source_result(session, *, status="fixed_ui_sequence_completed"):
    path = session.session / "original-after.png"
    Image.new("RGB", (40, 20), "navy").save(path)
    frame = {"image_path": str(path), "sha256": sha256(path.read_bytes()).hexdigest(),
             "image_size": {"width": 40, "height": 20}}
    outcome = {"schema_version": "function_outcome.v1", "run_id": "trial-" + "a" * 64,
        "function_id": "excel.fixed_function", "memory_id": "function-original", "revision_sha256": "a" * 64,
        "status": status, "fixed_ui_sequence_completed": status == "fixed_ui_sequence_completed",
        "prepared_context": {"selection_summary": "Original task selection"},
        "business_verification": {"required": True, "status": "not_performed_by_runtime",
            "checklist": ["Check the original chart's data source"]},
        "evidence": {"status": "available", "after": frame}}
    session.run = {"run_id": "trial-" + "a" * 64, "status": "completed", "function_outcome": outcome}
    return path, outcome


def test_shared_studio_never_starts_or_closes_agent_session(shared):
    studio, session = shared
    state = studio.state()
    assert state["session"]["shared_session"] is True
    assert "已连接到助手当前的桌面任务" in state["session"]["message"]
    assert "connect" not in state["actions"]
    with pytest.raises(ValueError, match="当前状态"):
        studio.action({"action": "connect", "allow_actions": True})
    studio.close()
    assert session.started == session.closed == 0
    assert studio.session is session


@pytest.mark.parametrize("alive,allow", [(False, True), (True, False), (False, False)])
def test_shared_studio_waits_for_agent_and_preserves_original_input_permission(tmp_path, alive, allow):
    session = SharedSession(tmp_path, alive=alive, allow=allow)
    studio = FunctionStudio(tmp_path, tmp_path, shared_session=session)
    state = studio.state()
    assert not {"connect", "select_window", "refresh_windows", "start_recording", "trial", "reuse"} & set(state["actions"])
    assert state["session"]["allow_actions"] is allow
    assert "new_draft" in state["actions"]
    if not alive:
        assert "等待助手连接桌面" in state["session"]["message"]
    session.alive = session.allow_local_input = True
    assert "refresh_windows" in studio.state()["actions"]
    assert session.started == session.closed == 0


def test_standalone_studio_still_owns_its_session_close(tmp_path):
    studio = FunctionStudio(tmp_path, tmp_path)
    session = SharedSession(tmp_path)
    studio.session = session
    studio.close()
    assert session.closed == 1
    assert studio._shared_session is False


def test_shared_constructor_rejects_ambiguous_session_or_different_library(tmp_path):
    session = SharedSession(tmp_path)
    with pytest.raises(ValueError, match="ambiguous"):
        FunctionStudio(tmp_path, tmp_path, shared_session=session, session_factory=lambda: session)
    with pytest.raises(ValueError, match="data_root_mismatch"):
        FunctionStudio(tmp_path, tmp_path / "different", shared_session=session)
    assert session.started == session.closed == 0


def test_result_uses_frozen_run_checklist_and_original_image_not_current_draft(shared):
    studio, session = shared
    path, outcome = source_result(session)
    studio.draft = {"draft_id": "different", "title": "Different draft", "steps": [],
        "business_checklist": ["Wrong draft checklist"], "dirty": True}
    view = studio.state()["function_result"]
    assert view["run_id"] == "trial-" + "a" * 64 and view["memory_id"] == "function-original"
    assert view["checklist"] == outcome["business_verification"]["checklist"]
    assert view["prepared_context"] == outcome["prepared_context"]
    assert view["fixed_ui_sequence_completed"] is True
    assert view["handoff"] is None and view["handoff_error"] is None
    assert studio.image_bytes(view["after"]["url"].split("/")[-1]) == path.read_bytes()
    assert session.run["function_outcome"]["business_verification"]["status"] == "not_performed_by_runtime"
    assert "原结果图" in view["evidence_message"]


@pytest.mark.parametrize("change", ["missing", "changed", "outside"])
def test_original_image_loss_or_change_clears_display_without_using_edit_image(shared, tmp_path, change):
    studio, session = shared
    path, _ = source_result(session)
    assert studio.state()["function_result"]["after"]
    if change == "missing":
        path.unlink()
    elif change == "changed":
        Image.new("RGB", (40, 20), "red").save(path)
    else:
        session.run["function_outcome"]["evidence"]["after"]["image_path"] = str(tmp_path.parent / "outside.png")
    view = studio.state()["function_result"]
    assert view["after"] is None and view["evidence_status"] == "unavailable"
    assert "不可用" in view["evidence_message"]


def test_mismatched_or_absent_outcome_never_reuses_previous_run_view(shared):
    studio, session = shared
    source_result(session)
    assert studio.state()["function_result"] is not None
    session.run["run_id"] = "trial-" + "b" * 64
    assert studio.state()["function_result"] is None
    session.run = {"run_id": "trial-" + "b" * 64, "status": "running"}
    assert studio.state()["function_result"] is None


def test_handoff_is_read_only_projection_and_get_errors_do_not_create_a_decision(shared, monkeypatch):
    studio, session = shared
    source_result(session, status="verification_required")
    session.run.update(status="waiting", caller_controls={"continue": {"request": {"wait_id": "original-wait"}}})
    requests = []
    handoff = {"source_run_id": "trial-" + "a" * 64, "allowed_decisions": ["wait", "stop"],
        "decision_history": [{"decision": "wait", "reason": "Need current business evidence"}]}
    def get_only(self, request):
        requests.append(request)
        return deepcopy(handoff)
    monkeypatch.setattr(FunctionMemoryService, "handle", get_only)
    state = studio.state()
    assert requests == [{"action": "handoff_get", "source_run_id": "trial-" + "a" * 64}]
    assert state["function_result"]["handoff"] == handoff
    assert state["function_result"]["fixed_ui_sequence_completed"] is False
    assert "continue" in state["actions"]
    assert not {"reuse", "trial"} & set(state["actions"])
    def broken(self, request):
        raise ValueError("function_memory_handoff_source_changed")
    monkeypatch.setattr(FunctionMemoryService, "handle", broken)
    view = studio.state()["function_result"]
    assert view["handoff"] is None and view["handoff_error"]
    assert session.run["status"] == "waiting"


def test_reviewed_final_step_requires_original_continue_before_studio_offers_new_run(finished):
    m = finished
    session = SharedSession(m.host.data_root)
    session.session, session.run = m.s.session, m.final
    studio = FunctionStudio(m.host.root, m.host.data_root, shared_session=session)
    # This runner fixture has coordinate actions rather than editable image
    # recipes. Supply only its editor selection; the run below remains real.
    studio.entry = m.service.catalog.get(**m.binding)
    studio.draft = {"draft_id": "offline-selection", **m.binding, "dirty": False,
        "definition": studio.entry["definition"], "steps": [], "title": "Original function"}
    opened = studio.state()
    assert {"trial", "reuse", "start_recording", "select_window"} <= set(opened["actions"])
    second_run(m)
    for _ in range(2):
        complete_memory_original(m.s)
        m.s.runtime.tick(force=True)
    complete_memory_original(m.s, matched=False)
    waiting = m.s.runtime.tick(force=True)
    request = waiting["caller_controls"]["review"]["request"]
    session.run = m.s.runtime.control({**request, "verdict": "success",
        "reason": "Reviewed the original final output"}, "studio-final-review")
    assert session.run["status"] == "completed" and session.run["runner_state"] == "waiting"
    actions = studio.state()["actions"]
    assert "continue" in actions
    forbidden = {"trial", "reuse", "start_recording", "begin_retake", "select_window", "enable"}
    assert not forbidden & set(actions)
    for action in forbidden:
        with pytest.raises(ValueError, match="当前状态"):
            studio.action({"action": action})
    before = len(list(m.s.session.glob("commands/trial-exec-*.json")))
    session.run = m.s.runtime.control(session.run["caller_controls"]["continue"]["request"], "studio-settle-original")
    actions = studio.state()["actions"]
    assert {"trial", "reuse", "start_recording", "select_window"} <= set(actions)
    assert "continue" not in actions
    assert len(list(m.s.session.glob("commands/trial-exec-*.json"))) == before


@pytest.mark.parametrize("unsettled", [
    {"runner_state": "waiting"}, {"wait": {"wait_id": "original-wait"}},
    {"active_command_id": "original-input"}, {"caller_controls": {"continue": {"request": {}}}},
])
def test_terminal_label_alone_never_reenables_new_desktop_actions(shared, unsettled):
    studio, session = shared
    session.run = {"run_id": "trial-" + "c" * 64, "status": "completed", **unsettled}
    assert not {"select_window", "refresh_windows", "trial", "reuse", "start_recording"} & set(studio.state()["actions"])
    assert session.started == session.closed == 0
