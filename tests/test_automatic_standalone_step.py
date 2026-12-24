"""Standalone callers keep original IDs; only the native input boundary is fake."""
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.core.json_snapshot import read_json_snapshot, write_json_snapshot
from app.function_memory.automatic_step import automatic_step_candidate, settle_automatic_step
from app.function_memory.automation_settings import set_learning_enabled
from app.function_memory.catalog import FunctionMemoryCatalog
from app.learning_memory.runtime_target import prepare_memory_grounding
from scripts.run_local_step_session import run_step_command, sync_function_learning_status
from tests.test_function_memory_teaching_proposal import recorded


@pytest.fixture
def standalone(recorded, tmp_path, monkeypatch):
    session, _, original, _, _, _ = recorded
    root = tmp_path / "memory-library"
    set_learning_enabled(root, True)
    (session / "commands").mkdir()
    (session / "responses").mkdir()
    (session / "agent-commands").mkdir()
    (session / "captures").mkdir()
    state = SimpleNamespace(session=session, root=root, original=original, calls=[], command={
        "kind": "step", "operation": "execute_recognition_plan", "request": {"goal": "Open record tools"}})
    state.catalog = FunctionMemoryCatalog(root / "function-memory")
    monkeypatch.setattr("app.function_memory.automatic_step._current_application", lambda *_a: {"executable_name": "records.exe"})
    monkeypatch.setattr("app.learning_memory.button_text._read_rows", lambda *_a: ())
    co = SimpleNamespace(_memory_library_root=root,
        _windows=lambda: SimpleNamespace(bind_window_by_handle=lambda _: SimpleNamespace(handle=11, process_id=22)))
    state.co = co

    def observation(_co, _handle, _pid, *, image_path=None, **_kwargs):
        frame = deepcopy(state.before)
        if image_path is not None:
            assert Path(image_path) == Path(frame["image_path"])
        return frame, {}
    monkeypatch.setattr("app.learning_memory.memory_observation.capture_memory_observation", observation)
    co.prepare_memory_grounding = lambda **options: prepare_memory_grounding(co,
        request=options["request"], handle=11, pid=22, action=options.get("action"))

    def execute(**options):
        state.calls.append(options)
        native = deepcopy(original["native_identity"])
        data = {"execution_path": {"action_executed": True},
            "selected_click_point": {"x": 160, "y": 70},
            "selected_click_point_coordinate_space": "capture_image_pixels",
            "live_capture": deepcopy(state.before),
            "click_result": {"clicked": True, "window_point": {"x": 160, "y": 70}, "window_handle": 11}}
        target = options.get("memory_target")
        if target is not None:
            plan = target.plan(image_path=state.before["image_path"], goal=options["request"]["goal"], identity=native)
            point = plan["pre_click_decision"]["selected_click_point"]
            target.before_dispatch(point, identity=native)
            data.update(selected_click_point=point, memory_grounding_dispatch_scene=plan["memory_evidence"])
            data["click_result"]["window_point"] = point
        return {"contract_version": "local_direct_step_v1", "phase": "returned", "operation": "execute_recognition_plan",
            "request": deepcopy(options["request"]), "target_identity": native, "action_executed": True,
            "local_input_scope_closed": True, "automatic_retry_allowed": False,
            "capture": deepcopy(state.before), "observation": {"status": "captured", "capture": deepcopy(state.after)},
            **({"memory_resolution": deepcopy(options["memory_resolution"])} if target is not None else {}),
            "response": {"success": True, "data": {"result": data}}}
    co.execute_local_step = execute

    def run(request_id, *, asynchronous=False, damage=None):
        for role in ("before", "after"):
            frame = deepcopy(original[role])
            path = session / "captures" / (request_id + "-" + role + ".png")
            path.write_bytes(Path(frame["image_path"]).read_bytes())
            frame.update(image_path=str(path), capture_id=request_id + "-" + role)
            setattr(state, role, frame)
        write_json_snapshot(session / "commands" / (request_id + ".json"), state.command)
        result = run_step_command(co, {"handle": 11, "process_id": 22}, deepcopy(state.command),
            execution_request_id=request_id, session_directory=session)
        if damage is not None:
            damage(result)
        response = {"status": "returned", "command": deepcopy(state.command), "result": result,
                    "observation": deepcopy(state.after)}
        if asynchronous:
            write_json_snapshot(session / "agent-commands" / (request_id + ".json"), {
                "contract_version": "agent_command.v1", "command_id": request_id, "status": "completed",
                "result": result, "observation": deepcopy(result["observation"])})
            response["result"] = {"contract_version": "agent_command.v1", "command_id": request_id, "status": "running"}
        write_json_snapshot(session / "responses" / (request_id + ".json"), response)
        return settle_automatic_step(session, root, request_id)
    state.run = run
    return state


@pytest.mark.parametrize("asynchronous", [False, True])
def test_normal_step_learns_then_local_trial_enables_and_reuses_original_recipe(standalone, asynchronous):
    state = standalone
    learned = state.run("first", asynchronous=asynchronous)
    assert learned["status"] == "learned", learned
    entry = state.catalog.get(learned["memory_id"])
    assert entry["status"] == "reviewed" and entry["validation_run_id"] is None
    recipe = entry["definition"]["plan"]["steps"][0]["action"]["target_memory"]
    originals = {path: path.read_bytes() for path in state.session.rglob("*") if path.is_file()}
    for request_id, expected in (("second", "enabled"), ("third", "reused")):
        result = state.run(request_id, asynchronous=asynchronous)
        assert result["status"] == expected, result
        current = state.catalog.get(learned["memory_id"])
        assert current["revision_sha256"] == learned["revision_sha256"] and current["status"] == "enabled"
        assert current["validation_run_id"].startswith("standalone-")
        assert state.calls[-1]["request"]["target_memory"] == recipe
        proof = read_json_snapshot(state.catalog.root / learned["memory_id"] / "standalone-validations" /
            (current["validation_run_id"] + ".json"))
        assert proof["execution_request_id"] == request_id and proof["target_memory"] == recipe
    assert len(state.calls) == 3 and "target_memory" not in state.calls[0]["request"]
    assert "target_memory" not in state.command["request"]
    assert all(path.read_bytes() == contents for path, contents in originals.items())


def test_trial_checks_the_saved_control_on_its_own_live_capture(standalone):
    state = standalone
    learned = state.run("learn")
    def separate_captures(result):
        data = result["response"]["data"]["result"]
        live = data["live_capture"]
        live["capture_id"] = "independent-memory-observation"
        result["memory_resolution"]["candidate"]["capture_id"] = live["capture_id"]
        result["memory_resolution"]["frame"]["capture_id"] = live["capture_id"]
        assert result["capture"]["capture_id"] != live["capture_id"]
    outcome = state.run("trial", damage=separate_captures)
    assert outcome["status"] == "enabled" and outcome["revision_sha256"] == learned["revision_sha256"]
    assert len(state.calls) == 2


@pytest.mark.parametrize("damage", ["unknown", "scope_open", "same_after", "wrong_recipe", "wrong_request",
                                    "no_dispatch_scene", "wrong_live_frame", "wrong_point", "scene_digest", "wrong_after"])
def test_unconfirmed_or_changed_trials_never_enable_or_repeat_input(standalone, damage):
    state = standalone
    learned = state.run("first")
    def corrupt(result):
        if damage == "unknown": result["phase"] = "result_unknown"
        elif damage == "scope_open": result["local_input_scope_closed"] = False
        elif damage == "same_after": result["observation"]["capture"] = deepcopy(result["capture"])
        elif damage == "wrong_recipe": result["memory_resolution"]["reference"]["recipe_id"] = "target-recipe-" + "0" * 64
        elif damage == "wrong_request": result["request"]["goal"] = "A different requested target"
        elif damage == "no_dispatch_scene": result["response"]["data"]["result"].pop("memory_grounding_dispatch_scene")
        elif damage == "wrong_live_frame": result["response"]["data"]["result"]["live_capture"]["capture_id"] = "other"
        elif damage == "wrong_point": result["response"]["data"]["result"]["click_result"]["window_point"]["x"] += 1
        elif damage == "scene_digest": result["response"]["data"]["result"]["memory_grounding_dispatch_scene"]["sha256"] = "0" * 64
        else:
            after = result["observation"]["capture"]
            after["sha256"] = "0" * 64
    outcome = state.run("trial-bad", damage=corrupt)
    assert outcome["status"] == "needs_review", outcome
    assert state.catalog.get(learned["memory_id"])["status"] == "reviewed"
    assert len(state.calls) == 2


def test_disable_manual_revision_and_opt_out_stop_automatic_selection_without_overwrite(standalone):
    state = standalone
    learned = state.run("first")
    entry = state.catalog.get(learned["memory_id"])
    assert automatic_step_candidate(state.co, {"handle": 11, "process_id": 22}, state.command) is not None
    state.catalog.disable(entry["memory_id"], entry["revision_sha256"])
    assert state.run("disabled")["status"] == "needs_review"
    assert "memory_target" not in state.calls[-1]
    definition = deepcopy(entry["definition"])
    definition["title"] = "用户编辑后的名称"
    edited = state.catalog.save(definition, parent_revision_sha256=entry["revision_sha256"])
    assert state.run("manual")["status"] == "needs_review"
    assert state.catalog.get(entry["memory_id"])["revision_sha256"] == edited["revision_sha256"]
    set_learning_enabled(state.root, False)
    assert state.run("off")["status"] == "off" and "memory_target" not in state.calls[-1]


def test_changed_live_target_fails_current_crop_revalidation_without_second_dispatch(standalone, monkeypatch):
    state = standalone
    state.run("first")
    original = state.co.execute_local_step
    def mutate_before_dispatch(**options):
        assert options.get("memory_target") is not None
        Path(state.before["image_path"]).write_bytes(b"changed live pixels")
        return original(**options)
    state.co.execute_local_step = mutate_before_dispatch
    with pytest.raises(ValueError, match="source_hash_changed"):
        state.run("changed")
    assert len(state.calls) == 2  # One entered local invocation; no retry or fallback after that boundary.


def test_agent_worker_can_select_local_memory_before_unknown_vision_without_handoff(standalone):
    from app.vision.agent_command_jobs import AgentCommandJobs
    from app.vision.grounding_handoff import GroundingHandoffStore
    from app.vision.recognition_source import RecognitionSourceConfig
    from tests.test_agent_command_jobs import _wait
    state = standalone
    learned = state.run("first")
    store = GroundingHandoffStore(state.session, owner_id="standalone-test")
    jobs = AgentCommandJobs(state.co, store, lambda: pytest.fail("local reuse requested Agent vision"),
        RecognitionSourceConfig(source="agent_current"))
    try:
        snapshot = jobs.start("worker-reuse", state.command, {"handle": 11, "process_id": 22}, {})
        assert snapshot["command_id"] == "worker-reuse"
        terminal = _wait(jobs, "worker-reuse", "completed")
        assert terminal["pending_grounding"] is None and len(state.calls) == 2
        assert jobs._jobs["worker-reuse"].command == state.command
        assert state.calls[-1]["memory_target"] is not None
        assert terminal["result"]["memory_resolution"]["reference"] == state.catalog.get(learned["memory_id"])["definition"]["plan"]["steps"][0]["action"]["target_memory"]
        # The worker may finish before the outer response exists. Host settlement
        # starts only after that exact original response has been published.
        assert not (state.session / "responses" / "worker-reuse.json").exists()
        write_json_snapshot(state.session / "commands" / "worker-reuse.json", state.command)
        write_json_snapshot(state.session / "responses" / "worker-reuse.json", {
            "status": "returned", "command": deepcopy(state.command), "result": snapshot})
        assert settle_automatic_step(state.session, state.root, "worker-reuse")["status"] == "enabled"
    finally:
        jobs.close()


def test_function_learning_status_tracks_settings_without_changing_legacy_recording_flag(tmp_path):
    report = {"learning_enabled": False}
    assert sync_function_learning_status(report, tmp_path) is True
    assert report == {"learning_enabled": False, "function_learning_enabled": False, "automatic_learning": {"enabled": False}}
    assert sync_function_learning_status(report, tmp_path) is False
    set_learning_enabled(tmp_path, True)
    assert sync_function_learning_status(report, tmp_path) is True
    assert report["function_learning_enabled"] is report["automatic_learning"]["enabled"] is True
    assert report["learning_enabled"] is False


def test_outer_receipt_changed_between_initial_read_and_inspection_cannot_teach_another_goal(standalone, monkeypatch):
    from app.function_memory import authoring
    state = standalone
    inspect = authoring.inspect_runtime_step
    changed = []
    def rewrite_before_inspect(session, request_id):
        if not changed:
            path = session / "responses" / (request_id + ".json")
            receipt = read_json_snapshot(path)
            receipt["command"]["request"]["goal"] = "A different never-requested function"
            receipt["result"]["request"]["goal"] = "A different never-requested function"
            write_json_snapshot(path, receipt)
            changed.append(True)
        return inspect(session, request_id)
    monkeypatch.setattr(authoring, "inspect_runtime_step", rewrite_before_inspect)
    outcome = state.run("first")
    assert outcome["status"] == "needs_review"
    assert state.catalog.list() == [] and len(state.calls) == 1


@pytest.mark.parametrize("stage", ["before_plan", "before_dispatch"])
@pytest.mark.parametrize("revocation", ["opt_out", "disable"])
def test_final_memory_admission_rechecks_settings_and_revision_before_input(standalone, monkeypatch, stage, revocation):
    from app.core.memory_grounding_target import MemoryGroundingTarget
    state = standalone
    learned = state.run("first")
    entry = state.catalog.get(learned["memory_id"])
    def revoke():
        if revocation == "opt_out":
            set_learning_enabled(state.root, False)
        else:
            state.catalog.disable(entry["memory_id"], entry["revision_sha256"])
    if stage == "before_plan":
        execute = state.co.execute_local_step
        def execute_after_revocation(**options):
            assert options.get("memory_target") is not None
            revoke()
            return execute(**options)
        state.co.execute_local_step = execute_after_revocation
    else:
        dispatch = MemoryGroundingTarget.before_dispatch
        def dispatch_after_revocation(target, *args, **kwargs):
            revoke()
            return dispatch(target, *args, **kwargs)
        monkeypatch.setattr(MemoryGroundingTarget, "before_dispatch", dispatch_after_revocation)
    with pytest.raises(ValueError, match="automatic_admission_changed"):
        state.run("revoked")
    target = state.calls[-1]["memory_target"]
    assert target.input_claimed is False and len(state.calls) == 2
    assert not (state.session / "responses" / "revoked.json").exists()


@pytest.mark.parametrize("stage", ["after_suggestion", "after_asset_import"])
def test_opt_out_during_analysis_prevents_automatic_catalog_save(standalone, monkeypatch, stage):
    state = standalone
    module, name = (("app.function_memory.automatic", "suggest_runtime_click") if stage == "after_suggestion"
                    else ("app.function_memory.authoring", "propose_step"))
    import importlib
    source = importlib.import_module(module)
    operation = getattr(source, name)
    def close_after_analysis(*args, **kwargs):
        value = operation(*args, **kwargs)
        set_learning_enabled(state.root, False)
        return value
    monkeypatch.setattr(source, name, close_after_analysis)
    result = state.run("opted-out")
    assert result["status"] in {"off", "needs_review"}
    assert state.catalog.list() == [] and len(state.calls) == 1


@pytest.mark.parametrize("outcome", ["success", "failure", "uncertain", "unadopted", "missing", "wrong_binding"])
def test_explicit_after_decision_is_authenticated_before_learning_and_enabling(standalone, monkeypatch, outcome):
    import httpx
    from app.core.decision_configuration import freeze_decision_profile
    from app.execution.decision_check import evaluate_post_action
    from tests.test_decision_service import setup_service
    from tests.test_openai_decisions import reply
    state = standalone
    condition = "The requested record tools are open."
    state.command["decision_check"] = {"phase": "after_action", "condition": condition}
    probability = [.97]
    service, calls, client = setup_service(state.session, monkeypatch, mode="auto", conditions=(condition,),
        handler=lambda _request: httpx.Response(200, json=reply(probability=probability[0])))
    freeze_decision_profile(service)
    def judge(request_id, *, damage=False):
        def annotate(result):
            result["decision_judgment"] = evaluate_post_action(service, request_id="decision-after-" + request_id,
                execution_request_id=request_id, decision_check=state.command["decision_check"], receipt=result)
            result["effect_verified"] = result["decision_judgment"].get("effect_verified") is True
            if damage:
                if outcome == "missing": result.pop("decision_judgment")
                elif outcome == "unadopted": result["decision_judgment"]["adopted"] = False
                elif outcome == "wrong_binding": result["decision_judgment"]["execution_request_id"] = "another-command"
        return state.run(request_id, damage=annotate)
    try:
        first = judge("decision-learn")
        assert first["status"] == "learned", first
        probability[0] = .03 if outcome == "failure" else .5 if outcome == "uncertain" else .97
        trial = judge("decision-trial", damage=True)
        assert trial["status"] == ("enabled" if outcome == "success" else "needs_review"), trial
        assert state.catalog.get(first["memory_id"])["status"] == ("enabled" if outcome == "success" else "reviewed")
        assert len(calls) == len(state.calls) == 2  # Settlement neither rejudges nor repeats input.
    finally:
        service.close()
        client.close()


def test_failed_explicit_after_decision_cannot_create_the_first_memory(standalone):
    state = standalone
    state.command["decision_check"] = {"phase": "after_action", "condition": "The requested record tools are open."}
    def failed(result):
        result["decision_judgment"] = {"status": "completed", "phase": "after_action", "verdict": "failure",
            "adopted": True, "effect_verified": False, "task_effect": "failure", "authorizes_action": False,
            "automatic_retry_allowed": False}
    assert state.run("decision-failed", damage=failed)["status"] == "needs_review"
    assert state.catalog.list() == [] and len(state.calls) == 1


@pytest.mark.parametrize("case", ["same_goal_other_receipt", "other_source", "other_event", "enabled", "edited"])
def test_absorb_sources_keeps_unrelated_or_protected_standalone_cards(standalone, case):
    from app.function_memory.authoring import inspect_runtime_step
    from app.function_memory.catalog import _exclusive
    from app.function_memory.menu_sources import absorb_sources

    state = standalone
    learned = state.run("original")
    assert learned["status"] == "learned"
    identity = learned["memory_id"]
    source = inspect_runtime_step(state.session, "original")
    source_id, request_id = source["source_id"], "original"
    if case in {"same_goal_other_receipt", "other_source"}:
        # Produce a second real receipt without promoting the original to enabled.
        set_learning_enabled(state.root, False)
        assert state.run("another")["status"] == "off"
        set_learning_enabled(state.root, True)
        other = inspect_runtime_step(state.session, "another")
        assert other["source_id"] != source_id
        assert other["application"] == source["application"] and other["action"] == source["action"]
        source_id = other["source_id"]
        if case == "same_goal_other_receipt":
            request_id = "another"
    elif case == "other_event":
        request_id = "unrelated"
    elif case == "enabled":
        assert state.run("trial")["status"] == "enabled"
    else:
        definition = state.catalog.get(identity)["definition"]
        definition["title"] = "My edited tools shortcut"
        state.catalog.save(definition, parent_revision_sha256=learned["revision_sha256"])

    revisions = state.catalog.list_revisions(identity)
    cards = state.catalog.list()
    with _exclusive(state.catalog.root):
        absorb_sources(state.catalog, [(identity, source_id, request_id)], [])
    assert state.catalog.list() == cards
    assert state.catalog.list_revisions(identity) == revisions
    assert not (state.catalog.root / ".menu-sources" / source_id / "state.json").exists()


def test_absorb_sources_rolls_back_archive_and_only_new_preparation_on_later_failure(standalone):
    from app.function_memory.authoring import inspect_runtime_step
    from app.function_memory.catalog import _exclusive
    from app.function_memory.menu_sources import absorb_sources

    state = standalone
    learned = state.run("original")
    identity = learned["memory_id"]
    source_id = inspect_runtime_step(state.session, "original")["source_id"]
    original = state.catalog.get(identity)
    root = state.catalog.root
    archived = root / ".menu-sources" / source_id
    preparations = root / ".menu-preparations"
    old, new = "1" * 64, "2" * 64

    def interrupted_batch():
        yield identity, source_id, "original"
        assert (archived / "state.json").is_file() and not (root / identity).exists()
        assert (preparations / new).is_dir()
        raise OSError("second source failed")

    with _exclusive(root):
        absorb_sources(state.catalog, [], [old])
        with pytest.raises(OSError, match="second source failed"):
            absorb_sources(state.catalog, interrupted_batch(), [old, new])
    assert state.catalog.get(identity) == original
    assert not archived.exists() and not (preparations / new).exists()
    assert (preparations / old).is_dir()
