"""Original matcher diagnostics reach only the bound waiting run, with no input."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace

from PIL import Image
import pytest

from app.core.json_snapshot import read_json_snapshot, write_json_snapshot
from app.execution.task_plan_admission import TaskPlanRuntime
from app.execution.task_plan_review import digest, memory_diagnostic, validate_packet
from app.function_memory.grounding import (authenticate_function_memory_grounding,
    memory_grounding_rejection_verified, reject_memory_grounding)
from app.learning_memory.target_resolution import resolve_target_recipe
from app.learning_memory.templates import match_template_frame
from app.learning_memory.workflow_runtime import WorkflowRuntime
from app.learning_memory.workspace import MemoryWorkspace
from tests.test_function_memory_image_editor import original, _save_original
from tests.test_task_plan_runner import TARGET


@pytest.fixture
def blocked(original, tmp_path, monkeypatch):
    def create(*, asynchronous=False, resized=True, legacy=False, geometry_changed=False, semantic=False, prefix=False):
        _, root, _, _, _, _ = original
        source_original = original
        if geometry_changed:
            source_original = (*original[:5], {**original[5],
                "target_bbox": [30, 12, 20, 15], "anchor_bbox": [2, 12, 14, 15]})
            monkeypatch.setattr("app.learning_memory.button_text._read_rows", lambda _: ())
        catalog, entry, _ = _save_original(source_original, after=not semantic)
        if prefix:
            from app.function_memory.authoring import propose_step
            definition = deepcopy(entry["definition"])
            source_session, _, _, response, _, inputs = original
            menu = deepcopy(response)
            menu["command"]["request"]["goal"] = "Open the menu"
            write_json_snapshot(source_session / "responses" / "menu.json", menu)
            first = propose_step(source_session, root, {**inputs, "execution_request_id": "menu"})["step"]
            first["step_id"] = "open-menu"
            first["verification"] = {"kind": "agent_judgment", "review_policy": "always_main",
                                     "decision_condition": "The menu is open."}
            definition["plan"]["steps"].insert(0, first)
            entry = catalog.save(definition, parent_revision_sha256=entry["revision_sha256"])
        catalog.review(entry["memory_id"], entry["revision_sha256"], reviewer_kind="agent",
            reviewer_id="offline-test", reason="Original image binding checked")
        plan = catalog.compile(entry["memory_id"], entry["revision_sha256"], {}, mode="trial",
            prepared_context={"selection_summary": "Current synthetic data"})
        session = tmp_path / "diagnostic-session"
        for name in ("commands", "responses", "captures", "agent-commands"):
            (session / name).mkdir(parents=True, exist_ok=True)
        co = SimpleNamespace(_memory_library_root=root, _decision_service=None)
        runtime = TaskPlanRuntime(session, co, owner_id="offline-owner",
            target_identity=lambda: deepcopy(TARGET), reviewed_runtime=WorkflowRuntime(session, co))
        started = runtime.control({"action": "start", "plan": plan,
            "recovery_policy": "intervention_v1"}, "diagnostic-start")
        if prefix:
            from tests.test_task_plan_runner import complete_original
            complete_original(SimpleNamespace(runtime=runtime, session=session, run_id=started["run_id"]), native=False)
            first_wait = runtime.tick(force=True)
            request = first_wait["caller_controls"]["review"]["request"]
            reviewed = runtime.control({**request, "verdict": "success", "reason": "Menu is open."}, "review-first")
            resumed = runtime.control(reviewed["caller_controls"]["continue"]["request"], "continue-first")
            if resumed.get("pending") is None:
                runtime.tick(force=True)
        pending = runtime.backend.status(started["run_id"])["pending"]
        execution_id, command = pending["execution_request_id"], pending["suggested_command"]
        size = [160, 120] if resized and not geometry_changed else [80, 60]
        image = session / "captures" / "original-current.png"
        current = Image.new("RGB", size, "white")
        if geometry_changed:
            with Image.open(original[4]["before"]["image_path"]) as source:
                current.paste(source.crop((2, 12, 16, 27)), (2, 12))
                current.paste(source.crop((30, 12, 50, 27)), (50, 12))
        current.save(image)
        frame = {"capture_id": "original-current", "image_path": str(image),
            "sha256": sha256(image.read_bytes()).hexdigest(), "image_size": dict(zip(("width", "height"), size)),
            "window_size": dict(zip(("width", "height"), size)), "window_identity": deepcopy(TARGET),
            "window_rect": [0, 0, *size], "application": deepcopy(entry["definition"]["application"])}
        action = next(row["action"] for row in plan["steps"] if row["step_id"] == pending["step_id"])
        with MemoryWorkspace(root) as library:
            resolution = resolve_target_recipe(library, action["target_memory"], frame=frame,
                observations={}, bindings={"action": action})
        assert resolution["status"] == "miss" and resolution["reason"] == (
            "button_pair_geometry_changed" if geometry_changed else "context_anchor_miss")
        if legacy:
            resolution["evidence"].pop("matcher_diagnostics", None)
        capability = authenticate_function_memory_grounding(command, execution_id,
            lambda identifier, context: identifier == execution_id and context == command["action_review"])
        native = {"contract_version": "windows_native_identity_observation_v1", "provider": "windows_native_identity",
            "status": "observed", "target_window_handle": TARGET["handle"], "process_id": TARGET["process_id"],
            "process_create_time": TARGET["process_create_time"], "executable_path": "C:/Records.exe"}
        report = {"contract_version": "local_direct_step_v1", "operation": "execute_recognition_plan",
            "request": deepcopy(command["request"]), "target_identity": native,
            "memory_resolution": deepcopy(resolution),
            "target_window_geometry": {"coordinate_space": "screen_pixels", "rect_format": "ltrb", "rect": frame["window_rect"]},
            "capture": deepcopy(frame), "automatic_retry_allowed": False,
            "finished_at": "2026-11-17T00:00:00+00:00", "local_input_scope_closed": True}
        reject_memory_grounding(report, capability, resolution)
        assert memory_grounding_rejection_verified(report, command=command, execution_id=execution_id)
        response = {"status": "returned", "command": deepcopy(command), "result": report,
                    "observation": deepcopy(frame)}
        if asynchronous:
            response["result"] = {"contract_version": "agent_command.v1", "command_id": execution_id, "status": "running"}
            write_json_snapshot(session / "agent-commands" / (execution_id + ".json"), {
                "contract_version": "agent_command.v1", "command_id": execution_id, "status": "failed",
                "action_executed": False, "result": report, "observation": report["observation"]})
        write_json_snapshot(session / "responses" / (execution_id + ".json"), response)
        waiting = runtime.tick(force=True)
        return SimpleNamespace(runtime=runtime, waiting=waiting, session=session, report=report,
            execution_id=execution_id, command=command, image=image)
    return create


def artifacts_for(s):
    result = {f"{directory}/{s.execution_id}.json": None
              for directory in ("responses", "commands", "agent-commands")}
    validate_packet(s.waiting["review_packet"], s.waiting, s.session, artifacts=result)
    return result


@pytest.mark.parametrize("resized", [False, True])
def test_direct_matcher_reports_actual_visual_result_and_both_viewports(original, resized):
    _, root, _, _, frames, _ = original
    _, _, candidate = _save_original(original)
    frame = deepcopy(frames["before"])
    path = Path(frame["image_path"])
    if resized:
        path = path.with_name("resized-current.png")
        Image.new("RGB", (160, 120), "white").save(path)
        frame.update(image_path=str(path), sha256=sha256(path.read_bytes()).hexdigest())
    reference = candidate["step"]["action"]["target_memory"]
    with MemoryWorkspace(root) as library:
        result = match_template_frame(library, {"template_id": candidate["templates"]["anchor"]["template_id"],
            "interface_key": reference["interface_key"], "state_key": reference["state_key"],
            "frame_sha256": frame["sha256"]}, path, frame)
    assert result["expected_viewport_size"] == {"width": 80, "height": 60}
    assert result["viewport_size"] == dict(zip(("width", "height"), (160, 120) if resized else (80, 60)))
    assert result["status"] == ("not_found" if resized else "matched")
    assert result["can_authorize_click"] is False and result["input_executed"] is False


def test_target_miss_preserves_original_reason_and_target_matcher_details(original):
    _, root, _, _, frames, _ = original
    _, _, candidate = _save_original(original)
    frame = deepcopy(frames["before"])
    path = Path(frame["image_path"]).with_name("target-missing.png")
    with Image.open(frame["image_path"]) as image:
        image.paste("white", (10, 12, 30, 27))
        image.save(path)
    frame.update(image_path=str(path), sha256=sha256(path.read_bytes()).hexdigest(),
                 image_size={"width": 80, "height": 60})
    action = candidate["step"]["action"]
    with MemoryWorkspace(root) as library:
        result = resolve_target_recipe(library, action["target_memory"], frame=frame,
            observations={}, bindings={"action": action})
    assert result["status"] == "miss" and result["reason"] == "target_not_found"
    assert result["evidence"]["anchors"] and result["candidate"] is None
    assert result["evidence"]["matcher_diagnostics"] == [{"role": "target", "matcher_status": "not_found",
        "template_id": candidate["templates"]["target"]["template_id"],
        "expected_viewport": [80, 60], "actual_viewport": [80, 60]}]


@pytest.mark.parametrize("asynchronous", [False, True])
def test_real_resolver_rejection_projects_only_read_only_current_wait(blocked, asynchronous):
    s = blocked(asynchronous=asynchronous)
    diagnostic = s.waiting["memory_diagnostic"]
    assert diagnostic == {"run_id": s.waiting["run_id"], "step_id": s.waiting["current_step_id"],
        "execution_request_id": s.execution_id, "action_executed": False, "reason": "context_anchor_miss",
        "details": [{"role": "context_anchor", "matcher_status": "not_found",
            "template_id": s.report["memory_resolution"]["evidence"]["matcher_diagnostics"][0]["template_id"],
            "expected_viewport": [80, 60], "actual_viewport": [160, 120]}]}
    before = {path: sha256((s.session / path).read_bytes()).hexdigest()
              for path in [ref["path"] for ref in s.waiting["review_packet"]["evidence_refs"]]}
    packet = deepcopy(s.waiting["review_packet"])
    status = s.runtime.control({"action": "status", "run_id": s.waiting["run_id"]}, "read-again")
    assert status["memory_diagnostic"] == diagnostic and status["review_packet"] == packet
    persisted = read_json_snapshot(s.runtime.backend._path(s.waiting["run_id"]))
    assert "memory_diagnostic" not in persisted and "memory_diagnostic" not in json.dumps(packet)
    assert len(list((s.session / "commands").glob("trial-exec-*.json"))) == 1
    assert all(sha256((s.session / path).read_bytes()).hexdigest() == value for path, value in before.items())
    cancelled = s.runtime.control({"action": "cancel", "run_id": s.waiting["run_id"]}, "cancel-original")
    assert "memory_diagnostic" not in cancelled
    assert "memory_diagnostic" not in s.runtime._review_snapshot({**cancelled, "memory_diagnostic": diagnostic})


@pytest.mark.parametrize("asynchronous", [False, True])
def test_memory_miss_handoff_requires_settlement_and_a_new_visual_plan(blocked, asynchronous):
    s = blocked(asynchronous=asynchronous, semantic=True)
    p = s.waiting
    handoff = p["memory_handoff"]
    assert handoff["action_executed"] is handoff["automatic_retry_allowed"] is False
    assert handoff["authorizes_action"] is False
    assert handoff["execution_request_id"] == s.execution_id
    assert handoff["completed_step_ids"] == []
    plan = handoff["remaining_plan"]
    source = s.command["action_review"]["plan"]
    assert "function_memory" not in plan and "target_memory" not in plan["steps"][0]["action"]
    assert plan["completion"] == source["completion"] and plan["steps"][0]["verification"] == source["steps"][0]["verification"]
    assert "prefix_sha256" not in handoff["successor_fields"]
    assert len(list((s.session / "commands").glob("trial-exec-*.json"))) == 1
    request = {"action": "start", "plan": plan, "successor": {**handoff["successor_fields"],
        "successor_request_id": "inspect-current-target", "prefix_sha256": p["prefix_sha256"],
        "reason": "Main checked the missed control and the current application."}}
    s.runtime.requires_client_vision = True
    with pytest.raises(ValueError, match="vision_capabilities_required"):
        s.runtime.control(request, "no-vision")
    request["vision_capabilities"] = {"current_vision": "supported", "image_transport": "supported"}
    with pytest.raises(ValueError, match="not_terminal|active"):
        s.runtime.control(request, "too-early")
    cancelling = s.runtime.control(handoff["cancel_request"], "settle")
    assert "memory_handoff" not in cancelling
    final = s.runtime.tick(force=True)
    assert final["runner_state"] == final["status"] == "cancelled"
    assert final["history"][-1]["action_executed"] is False and "memory_handoff" not in final
    with pytest.raises(ValueError, match="parent_binding_mismatch"):
        s.runtime.control(request, "stale-prefix")
    request["successor"]["prefix_sha256"] = final["prefix_sha256"]
    child = s.runtime.control(request, "new-ordinary-plan")
    assert child["successor_of"] == p["run_id"] and child["wait_reason"] == "execution_pending"
    assert "target_memory" not in child["pending"]["suggested_command"]["request"]
    assert len(list((s.session / "commands").glob("trial-exec-*.json"))) == 2


def test_never_strip_a_required_image_verification_to_force_fallback(blocked):
    s = blocked()
    assert "memory_diagnostic" in s.waiting and "memory_handoff" not in s.waiting


def test_handoff_keeps_only_the_unexecuted_suffix_and_rejects_an_uncertain_prefix(blocked):
    from app.execution.task_plan_review import ordinary_click_handoff
    s = blocked(semantic=True, prefix=True)
    p = s.waiting
    handoff = p["memory_handoff"]
    assert handoff["completed_step_ids"] == ["open-menu"]
    assert [step["step_id"] for step in handoff["remaining_plan"]["steps"]] == [p["current_step_id"]]
    assert len(list((s.session / "commands").glob("trial-exec-*.json"))) == 2
    for change in ("unknown", "ambiguous", "repeated", "recovery", "cancel"):
        modified = deepcopy(p)
        if change == "unknown":
            modified["history"][0]["action_executed"] = None
        if change == "ambiguous":
            modified["memory_diagnostic"]["details"][0]["matcher_status"] = "ambiguous"
        if change == "repeated":
            modified["review_packet"]["reason"] = "repeated_obstruction"
        if change == "recovery":
            modified["intervention_recovery"] = {"status": "pending"}
        if change == "cancel":
            modified["cancel_requests"] = {"cancel-1": "pending"}
        assert ordinary_click_handoff(s.runtime.backend, modified, modified["review_packet"]) is None


@pytest.mark.parametrize("resized", [False, True])
def test_same_size_not_found_and_old_missing_details_do_not_invent_a_size_cause(blocked, resized):
    s = blocked(resized=resized, legacy=resized)
    if resized:
        assert "memory_diagnostic" not in s.waiting
    else:
        item = s.waiting["memory_diagnostic"]["details"][0]
        assert item["matcher_status"] == "not_found"
        assert item["expected_viewport"] == item["actual_viewport"] == [80, 60]
    assert s.report["action_executed"] is False and s.report["memory_resolution"]["reason"] == "context_anchor_miss"


@pytest.mark.parametrize("asynchronous", [False, True])
def test_pair_geometry_rejection_reaches_the_bound_wait_without_claiming_a_missing_target(blocked, asynchronous):
    s = blocked(geometry_changed=True, asynchronous=asynchronous)
    diagnostic = s.waiting["memory_diagnostic"]
    assert diagnostic["reason"] == "button_pair_geometry_changed"
    assert diagnostic["action_executed"] is False
    assert diagnostic["details"] == [{"role": "target", "matcher_status": "button_pair_geometry_changed",
        "template_id": s.report["memory_resolution"]["evidence"]["matcher_diagnostics"][0]["template_id"],
        "expected_viewport": [80, 60], "actual_viewport": [80, 60]}]
    assert s.report["memory_resolution"]["candidate"] is None
    assert memory_diagnostic(s.waiting["review_packet"], s.waiting, artifacts_for(s)) == diagnostic
    status = s.runtime.control({"action": "status", "run_id": s.waiting["run_id"]}, "geometry-status")
    assert status["memory_diagnostic"] == diagnostic


@pytest.mark.parametrize("change", ["reason", "status", "detail_status", "detail_role", "detail_size"])
def test_geometry_projection_rejects_contradictory_authenticated_details(blocked, change):
    s = blocked(geometry_changed=True, asynchronous=True)
    state, packet, artifacts = deepcopy(s.waiting), deepcopy(s.waiting["review_packet"]), artifacts_for(s)
    path = "agent-commands/" + s.execution_id + ".json"
    terminal = json.loads(artifacts[path])
    receipt = terminal["result"]
    resolution = receipt["memory_resolution"]
    detail = resolution["evidence"]["matcher_diagnostics"][0]
    if change == "reason": resolution["reason"] = "target_not_found"
    elif change == "status": resolution["status"] = "ambiguous"
    elif change == "detail_status": detail["matcher_status"] = "not_found"
    elif change == "detail_role": detail["role"] = "context_anchor"
    else: detail["actual_viewport"] = [160, 120]
    receipt["function_memory_grounding_rejection"]["resolution_sha256"] = digest(resolution)
    artifacts[path] = json.dumps(terminal).encode()
    assert memory_diagnostic(packet, state, artifacts) is None


@pytest.mark.parametrize("asynchronous", [False, True])
def test_collector_keeps_only_requested_json_and_projection_does_no_io(blocked, monkeypatch, asynchronous):
    s = blocked(asynchronous=asynchronous)
    packet = deepcopy(s.waiting["review_packet"])
    packet["evidence_refs"].append({"path": s.image.relative_to(s.session).as_posix(),
                                    "sha256": sha256(s.image.read_bytes()).hexdigest()})
    packet["evidence_set_sha256"] = digest(packet["evidence_refs"])
    packet["packet_sha256"] = digest({k: v for k, v in packet.items() if k != "packet_sha256"})
    paths = {f"{directory}/{s.execution_id}.json": None
             for directory in ("responses", "commands", "agent-commands")}
    original = Path.read_bytes
    reads = []
    def read(path):
        reads.append(path)
        return original(path)
    monkeypatch.setattr(Path, "read_bytes", read)
    validate_packet(packet, s.waiting, s.session, artifacts=paths)
    assert set(paths) == {f"{directory}/{s.execution_id}.json" for directory in ("responses", "commands", "agent-commands")}
    assert s.image.relative_to(s.session).as_posix() not in paths and packet["source_ref"]["path"] not in paths
    assert all(reads.count(s.session / path) == 1 for path, raw in paths.items() if raw is not None)
    def forbidden(*args, **kwargs):
        pytest.fail("diagnostic projection must reuse verified JSON snapshots without I/O")
    monkeypatch.setattr(Path, "read_bytes", forbidden)
    monkeypatch.setattr("app.learning_memory.receipt_adapter.read_json_snapshot", forbidden)
    assert memory_diagnostic(packet, s.waiting, paths) == s.waiting["memory_diagnostic"]


@pytest.mark.parametrize("reason,score,valid", [
    ("local_ocr_failed", .99998, True), ("local_ocr_failed", True, False),
    ("local_ocr_failed", 1.1, False), ("untrusted text", 1.0, False)])
def test_ocr_diagnostic_preserves_bounded_scores_and_fixed_reason_only(blocked, reason, score, valid):
    s = blocked(asynchronous=True)
    artifacts = artifacts_for(s)
    path = "agent-commands/" + s.execution_id + ".json"
    terminal = json.loads(artifacts[path])
    receipt = terminal["result"]
    resolution = receipt["memory_resolution"]
    resolution["evidence"]["matcher_diagnostics"][0].update(text_reason=reason, image_match_score=score)
    receipt["function_memory_grounding_rejection"]["resolution_sha256"] = digest(resolution)
    artifacts[path] = json.dumps(terminal).encode()
    result = memory_diagnostic(s.waiting["review_packet"], s.waiting, artifacts)
    if valid:
        assert result["details"] == resolution["evidence"]["matcher_diagnostics"]
        assert result["action_executed"] is False
    else:
        assert result is None


@pytest.mark.parametrize("change", ["run", "step", "execution", "packet_unknown", "terminal_missing",
    "terminal_unknown", "raw_unknown", "foreign_identity", "source_command", "resolution_hash", "missing_details",
    "bad_actual", "contradictory_status"])
def test_unbound_unknown_or_inconsistent_sources_omit_specific_diagnostic(blocked, change):
    s = blocked(asynchronous=True)
    state, packet, artifacts = deepcopy(s.waiting), deepcopy(s.waiting["review_packet"]), artifacts_for(s)
    path = "agent-commands/" + s.execution_id + ".json"
    terminal = json.loads(artifacts[path])
    receipt = terminal["result"]
    if change == "run": state["run_id"] += "x"
    elif change == "step": state["current_step_id"] += "x"
    elif change == "execution": state["active_command_id"] += "x"
    elif change == "packet_unknown": packet["action_executed"] = None
    elif change == "terminal_missing": artifacts[path] = None
    elif change == "terminal_unknown": terminal["action_executed"] = None
    elif change == "raw_unknown": receipt["action_executed"] = None
    elif change == "foreign_identity": receipt["target_identity"]["process_create_time"] += 1
    elif change == "source_command": receipt["function_memory_grounding_rejection"]["source_command_sha256"] = "0" * 64
    elif change == "resolution_hash": receipt["function_memory_grounding_rejection"]["resolution_sha256"] = "0" * 64
    else:
        resolution = receipt["memory_resolution"]
        if change == "missing_details": resolution["evidence"].pop("matcher_diagnostics")
        elif change == "bad_actual": resolution["evidence"]["matcher_diagnostics"][0]["actual_viewport"] = [True, 120]
        else:
            detail = resolution["evidence"]["matcher_diagnostics"][0]
            detail["matcher_status"] = "viewport_changed_relearn_required"
            detail["expected_viewport"] = list(detail["actual_viewport"])
        receipt["function_memory_grounding_rejection"]["resolution_sha256"] = digest(resolution)
    if change != "terminal_missing": artifacts[path] = json.dumps(terminal).encode()
    assert memory_diagnostic(packet, state, artifacts) is None
