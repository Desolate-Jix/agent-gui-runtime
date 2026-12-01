"""Original run evidence remains distinct from dispatch and newer task data."""
from app.core.json_snapshot import write_json_snapshot
from tests.helpers.run_evidence import attachment, live_session, snapshots
from tests.test_task_plan_contract import plan
from tests.test_task_plan_runner import scene, complete_original
from tests.test_workflow_trial import services
from tests.test_workflow_runtime import runtime_scene
from tests.test_workflow_verification_wait_metrics import waiting_scene, review_and_continue


def _publish(session, report, run):
    write_json_snapshot(session / "report.json", {**report, "task_plan_run": run})


def test_status_preserves_original_verdict_source_and_unsettled_pending(tmp_path, monkeypatch):
    session, _, pointer, report = live_session(tmp_path)
    current = scene(session, monkeypatch)
    first = complete_original(current)
    current.runtime.tick(force=True)
    second = complete_original(current, native=False)
    waiting = current.runtime.tick(force=True)
    assert waiting["wait_reason"] == "verification_required"
    assert waiting["history"][0]["execution_request_id"] == first.command_id
    assert waiting["history"][0]["verdict"] == "success"
    assert waiting["history"][0]["judged_by"] == "native_condition"
    assert waiting["pending"]["execution_request_id"] == second.command_id
    assert len(waiting["history"]) == 1
    results = current.runtime.backend.status(current.run_id)["verification_results"].values()
    uncertain = next(row for row in results if row["execution_request_id"] == second.command_id)
    assert uncertain["action_executed"] is True and uncertain["original_input_status"] == "completed"
    assert uncertain["verdict"] == "uncertain" and uncertain["judged_by"] == "runtime"
    assert waiting["metrics"]["measurement_status"] == "not_collected"
    _publish(session, report, waiting)
    before = snapshots(session)
    visible = attachment(tmp_path, session, pointer).status()["task_plan_run"]
    assert visible == waiting
    assert visible["metrics"]["settled_steps"] == 1
    assert visible["status"] != "completed"
    assert snapshots(session) == before


def test_new_run_cannot_reuse_previous_history_or_uncollected_metrics(tmp_path, monkeypatch):
    session, _, pointer, report = live_session(tmp_path)
    current = scene(session, monkeypatch, source=plan(count=1))
    complete_original(current)
    completed = current.runtime.tick(force=True)
    assert len(completed["history"]) == 1
    _publish(session, report, completed)
    instant = attachment(tmp_path, session, pointer)
    assert instant.status()["task_plan_run"]["metrics"]["settled_steps"] == 1
    new_plan = plan(count=1)
    new_plan["title"] = "A different prepared task"
    new_plan["steps"][0]["action"]["goal"] = "Open a different panel"
    started = current.runtime.control({"action": "start", "plan": new_plan}, "next-task")
    _publish(session, report, started)
    before = snapshots(session)
    visible = instant.status()["task_plan_run"]
    assert visible["run_id"] != completed["run_id"]
    assert visible["history"] == []
    assert visible["metrics"]["settled_steps"] == 0
    assert visible["metrics"]["successful_steps"] == 0
    assert visible["metrics"]["measurement_status"] == "not_collected"
    assert snapshots(session) == before


def test_run_history_resolves_only_the_original_pinned_plan(tmp_path, monkeypatch):
    session, _, pointer, report = live_session(tmp_path)
    source = plan(count=1)
    source["title"] = "Original prepared plan"
    original_goal = source["steps"][0]["action"]["goal"]
    current = scene(session, monkeypatch, source=source)
    complete_original(current)
    completed = current.runtime.tick(force=True)
    source["title"] = "Newer task title"
    source["steps"][0]["action"]["goal"] = "A newer and different action"
    _publish(session, report, completed)
    before = snapshots(session)
    visible = attachment(tmp_path, session, pointer).status()["task_plan_run"]
    row = visible["history"][0]
    pinned = current.runtime.backend.pinned_step(current.run_id, row["step_id"])
    frozen = current.runtime.backend._source(current.runtime.backend.status(current.run_id))["plan"]
    assert pinned["action"]["goal"] == original_goal
    assert frozen["title"] == "Original prepared plan"
    assert frozen != source
    assert visible["plan_sha256"] == current.first["plan_sha256"]
    assert snapshots(session) == before


def test_real_run_wait_metrics_are_grouped_by_original_step(runtime_scene, monkeypatch):
    runtime, trials, run, session, co, clock, ticket, waiting = waiting_scene(runtime_scene, monkeypatch)
    clock[0] = 500
    done = review_and_continue(runtime, trials, run, ticket, waiting)
    measured = done["metrics"]["by_step"]
    assert set(measured) == {"search"}
    assert measured["search"]["elapsed_ns"] == 400
    assert measured["search"]["phase_elapsed_ns"]["wait"] == 400
    assert measured["search"]["model_calls"]["total"] == 0
    assert measured["search"]["usage"] is None
    assert done["metrics"]["total_model_calls"] is None
