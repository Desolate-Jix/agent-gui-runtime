"""Synthetic application draft. No live website, upload, account or desktop."""
from time import perf_counter

import pytest

from app.core.json_snapshot import read_json_snapshot, write_json_snapshot
from app.execution.form_fill import run_form_fill
from app.instant_mcp import InstantCommand
from tests import test_task_plan_runner as plans
from tests.test_form_batch_readback import FIELDS, TARGET, simulated_choices, simulated_text_form
from tests.test_mouse_drag import scene as simulated_mouse
from tests.test_windows_form_control_reader import setup, compare_elements_boundary


@pytest.mark.parametrize("case", ["ok", "stale", "wrong", "conflict", "dialog", "uncertain"])
def test_fictional_application_review(tmp_path, monkeypatch, setup, compare_elements_boundary, case):
    co, choices = simulated_choices(setup, "conflict" if case == "conflict" else None)
    owner, windows, choose = co._owner, co._windows, co.execute_local_step
    reads = simulated_text_form(monkeypatch, co, second=case)
    type_field = co.execute_local_step
    co._owner, co._windows = owner, windows
    text_calls, choice_calls = [], []

    def execute(**kwargs):
        assert (kwargs["target_window_handle"], kwargs["target_process_id"]) == (10, 20)
        if "control_target" in kwargs:
            co.calls = choice_calls
            return choose(**kwargs)
        co.calls = text_calls
        return type_field(**kwargs)

    co.execute_local_step = execute
    request = {"text_navigation": "tab_groups",
               "fields": [{**field, "tab_group": "contact"} for field in FIELDS] + choices}
    validated = InstantCommand.model_validate({"kind": "form_fill", "request": request}).command()
    path = tmp_path / "form.json"
    start = perf_counter()
    result = run_form_fill(co, TARGET, validated["request"], persist=lambda row: write_json_snapshot(path, row))
    elapsed = (perf_counter() - start) * 1000
    assert read_json_snapshot(path)["completed_fields"] == result["completed_fields"]
    assert not result["automatic_retry_allowed"]
    assert sum(c["operation"] == "type_text" for c in text_calls) == (2 if case == "wrong" else 3)
    if case in {"wrong", "conflict"}:
        assert result["status"] == "interrupted"
        assert result["completed_fields"] == ([0] if case == "wrong" else [0, 1, 2])
        assert result["unattempted_fields"] == ([2, 3, 4] if case == "wrong" else [4])
        assert len(choice_calls) == (0 if case == "wrong" else 2)
        assert not (tmp_path / "commands").exists()
        return
    assert result["status"] == "completed", result["error"]
    assert reads.count(1) == (3 if case == "stale" else 2)
    assert len(text_calls) == 6 and len(choice_calls) == 3
    assert [row["check"]["status"] for row in result["fields"]] == ["matched"] * 5

    # A short same-window plan after verified fields. The attachment picker
    # is a separate window, never a guessed coordinate inside the old page.
    monkeypatch.setattr(plans, "TARGET", {**TARGET, "process_create_time": 123.0})
    source = plans.plan()
    for step, (goal, label) in zip(source["steps"], [
        ("Expand attachments", "Attachments"), ("Expand file requirements", "File requirements")]):
        step["action"]["goal"] = goal
        step["verification"]["condition"]["text"] = label
    started = perf_counter()
    scene = plans.scene(tmp_path, monkeypatch, source=source)
    first = plans.complete_original(scene, status="unknown" if case == "uncertain" else "success")
    if case == "dialog":
        scene.target["handle"] = 12
    state = scene.runtime.tick(force=True)
    if case in {"uncertain", "dialog"}:
        assert state["wait_reason"] == ("verification_required" if case == "uncertain" else "submission_rejected")
        assert scene.runtime.tick(force=True) is None
        assert list((tmp_path / "commands").glob("*.json")) == [tmp_path / "commands" / (first.command_id + ".json")]
        assert read_json_snapshot(tmp_path / "responses" / (first.command_id + ".json")) == first.receipt
        return
    assert state["wait_reason"] == "execution_pending"
    second = plans.complete_original(scene, async_receipt=True)
    final = scene.runtime.tick(force=True)
    assert final["runner_state"] == "completed" and scene.runtime.tick(force=True) is None
    assert [row["execution_request_id"] for row in final["history"]] == [first.command_id, second.command_id]
    assert len(list((tmp_path / "commands").glob("*.json"))) == 2
    print(f"mock-fields={elapsed:.3f}ms mock-plan={(perf_counter() - started) * 1000:.3f}ms")


@pytest.mark.parametrize("interruption", ["none", "pointer", "dialog", "focus"])
def test_scroll_does_not_dispatch_after_interference(monkeypatch, simulated_mouse, interruption):
    from app.core.input_controller import MOUSEEVENTF_WHEEL
    controller, mouse, bound = simulated_mouse
    wheel = []
    monkeypatch.setattr(controller, "_focus_window", lambda handle: handle == bound.handle)
    monkeypatch.setattr(controller, "_send_mouse_input", lambda **event: wheel.append(event))

    def after_move():
        if interruption == "pointer":
            mouse.cursor = (0, 0)
        elif interruption == "dialog":
            bound.handle += 1
        elif interruption == "focus":
            mouse.foreground += 1

    mouse.move_hook = after_move
    if interruption != "none":
        with pytest.raises(RuntimeError, match="before wheel dispatch"):
            controller.scroll_window(x=15, y=20, wheel_clicks=3)
        assert not wheel
    else:
        result = controller.scroll_window(x=15, y=20, wheel_clicks=3)
        assert result["scrolled"] and wheel == [
            {"dx": 0, "dy": 0, "flags": MOUSEEVENTF_WHEEL, "mouse_data": -360}]
