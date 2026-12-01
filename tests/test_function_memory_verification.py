"""Function-memory local effects bind original pixels and never add input."""
from copy import deepcopy
from hashlib import sha256
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw
import numpy as np
import pytest

from app.function_memory.verification import build_local_image_proof, validate_local_image_proof
from app.core.json_snapshot import write_json_snapshot
from tests.test_image_verification import sample
from tests.test_task_plan_adaptive_review import OfflineAssessment, review_request
from tests.test_task_plan_runner import complete_original, scene


def memory_plan(check, *, count=1, review_policy=None):
    rule = {"kind": "agent_judgment", "image_check": deepcopy(check)}
    if review_policy is not None:
        rule["review_policy"] = review_policy
    return {"schema_version": "task_plan.v3", "title": "Open remembered details",
        "goal": "Requested details are visible.", "inputs": {},
        "function_memory": {"schema_version": "function_memory_binding.v1", "memory_id": "open-details",
            "revision_sha256": "a" * 64, "mode": "reuse"},
        "steps": [{"step_id": "step-" + str(index), "action": {"kind": "click", "goal": "Open details"},
            "verification": deepcopy(rule)} for index in range(count)],
        "completion": {"step_id": "step-" + str(count - 1), "verification": deepcopy(rule)}}


def proof_scene(tmp_path):
    check, raw, _, frame = sample(tmp_path)
    after = tmp_path / "original-after.png"
    after.write_bytes(raw)
    frame.update(image_path=str(after), role="after")
    plan = memory_plan(check)
    step = plan["steps"][0]
    proof = build_local_image_proof(plan, step, frame, library_root=tmp_path)
    result = {"judged_by": "function_memory", "verdict": "success", "function_memory_proof": proof}
    return plan, step, frame, result


def test_local_success_recomputes_reference_and_original_after_pixels(tmp_path):
    plan, step, frame, result = proof_scene(tmp_path)
    proof = validate_local_image_proof(plan, step, frame, result, library_root=tmp_path)
    assert proof["image_match"]["matched"] is True
    assert proof["image_match"]["bbox"] == [10, 10, 20, 20]
    assert proof["frame"]["image_path"] == frame["image_path"]
    assert proof["frame"]["role"] == "after"
    assert proof["function_memory"] == plan["function_memory"]


@pytest.mark.parametrize("mutation", ["pixels", "forged_match", "rule", "geometry", "capture_id", "target", "revision"])
def test_settlement_rejects_replaced_frame_rule_or_forged_match(tmp_path, mutation):
    plan, step, frame, result = proof_scene(tmp_path)
    if mutation in {"pixels", "forged_match"}:
        Image.new("RGB", (80, 60), "black").save(frame["image_path"])
        if mutation == "forged_match":
            # Even updating every declared digest cannot make unrelated pixels match.
            frame["sha256"] = sha256(Path(frame["image_path"]).read_bytes()).hexdigest()
            result["function_memory_proof"]["frame"]["sha256"] = frame["sha256"]
            result["function_memory_proof"]["image_match"]["capture_sha256"] = frame["sha256"]
    elif mutation == "rule":
        step["verification"]["image_check"]["threshold"] = .99
    elif mutation == "geometry":
        frame["window_rect"] = [5, 5, 85, 65]
    elif mutation == "capture_id":
        frame["capture_id"] = "substituted-after"
    elif mutation == "target":
        frame["window_identity"]["process_create_time"] += 1
    else:
        plan["function_memory"]["revision_sha256"] = "b" * 64
    with pytest.raises(ValueError, match="function_memory_image_proof_changed"):
        validate_local_image_proof(plan, step, frame, result, library_root=tmp_path)


@pytest.mark.parametrize("mutation", ["missing_reference", "changed_reference", "geometry", "missing_geometry", "pixels"])
def test_unavailable_or_nonmatching_evidence_requires_explicit_main_review(tmp_path, mutation):
    plan, step, frame, _ = proof_scene(tmp_path)
    check = step["verification"]["image_check"]
    path = tmp_path / "desktop-review" / "evidence-objects" / (check["reference_sha256"] + ".png")
    if mutation == "missing_reference":
        path.unlink()
    elif mutation == "changed_reference":
        path.write_bytes(path.read_bytes() + b"changed")
    elif mutation == "geometry":
        frame["window_rect"] = [0, 0, 81, 60]
    elif mutation == "missing_geometry":
        frame.pop("window_rect")
    else:
        Image.new("RGB", (80, 60), "black").save(frame["image_path"])
        frame["sha256"] = sha256(Path(frame["image_path"]).read_bytes()).hexdigest()
    proof = build_local_image_proof(plan, step, frame, library_root=tmp_path)
    assert proof["image_match"]["matched"] is False
    result = {"judged_by": "runtime", "verdict": "uncertain", "function_memory_proof": proof}
    assert validate_local_image_proof(plan, step, frame, result, library_root=tmp_path) == proof
    result.update(judged_by="function_memory", verdict="success")
    with pytest.raises(ValueError, match="function_memory_image_success_proof_invalid"):
        validate_local_image_proof(plan, step, frame, result, library_root=tmp_path)


@pytest.mark.parametrize("policy_source", ["rule", "host"])
def test_always_main_policy_cannot_be_bypassed_with_a_complete_match(tmp_path, policy_source):
    plan, step, frame, result = proof_scene(tmp_path)
    if policy_source == "rule":
        step["verification"]["review_policy"] = "always_main"
        result["function_memory_proof"] = build_local_image_proof(plan, step, frame, library_root=tmp_path)
    with pytest.raises(ValueError, match="function_memory_image_success_proof_invalid"):
        validate_local_image_proof(plan, step, frame, result, library_root=tmp_path,
            always_main=policy_source == "host")


@pytest.mark.parametrize("mutation", ["ordinary_plan", "foreign_step", "semantic_condition", "before_frame"])
def test_proof_cannot_be_used_outside_the_pinned_memory_rule(tmp_path, mutation):
    plan, step, frame, _ = proof_scene(tmp_path)
    if mutation == "ordinary_plan":
        plan.pop("function_memory")
    elif mutation == "foreign_step":
        step = deepcopy(step)
        step["step_id"] = "unrelated-step"
    elif mutation == "semantic_condition":
        step["verification"]["decision_condition"] = "A stronger semantic requirement"
    else:
        frame["role"] = "before"
    with pytest.raises(ValueError):
        build_local_image_proof(plan, step, frame, library_root=tmp_path)


def runtime_scene(tmp_path, monkeypatch, *, count=2, review_policy=None, service=None,
                  independent_completion=False, completion_review_policy=None, plan_factory=None):
    """Real catalog admission and task runner; only execution receipts are synthetic."""
    from app.function_memory.catalog import FunctionMemoryCatalog
    library_root = tmp_path / "absent-learning"
    check, raw, _, _ = sample(library_root)
    template = (plan_factory or memory_plan)(check, count=count, review_policy=review_policy)
    if independent_completion:
        goal_check = deepcopy(check)
        goal_check.update(template_bbox=[45, 35, 20, 15], search_roi=[45, 35, 20, 15])
        template["completion"]["verification"] = {"kind": "agent_judgment", "image_check": goal_check}
    if completion_review_policy is not None:
        template["completion"]["verification"]["review_policy"] = completion_review_policy
    template.pop("inputs")
    template.pop("function_memory")
    catalog = FunctionMemoryCatalog(library_root / "function-memory")
    saved = catalog.save({"schema_version": "function_memory.v1", "memory_id": "open-details",
        "title": "Open remembered details", "application": {"executable_name": "synthetic.exe"},
        "parameters": {}, "plan": template})
    catalog.review("open-details", saved["revision_sha256"], reviewer_kind="agent",
        reviewer_id="offline-test", reason="Synthetic reference and frozen rule reviewed")
    compiled = catalog.compile("open-details", saved["revision_sha256"], {}, mode="trial")
    result = scene(tmp_path, monkeypatch, source=compiled, decision=service)
    result.memory_raw = raw
    result.catalog = catalog
    return result


def complete_memory_original(s, *, matched=True, status="success"):
    original = complete_original(s, native=False, status=status)
    if matched:
        original.after.write_bytes(s.memory_raw)
    original.capture.update(sha256=sha256(original.after.read_bytes()).hexdigest(),
        image_size={"width": 80, "height": 60}, window_rect=[0, 0, 80, 60])
    original.result["observation"]["capture"] = deepcopy(original.capture)
    write_json_snapshot(s.session / "responses" / (original.command_id + ".json"), original.receipt)
    return original


def test_authenticated_original_image_advances_with_no_decision_or_capture_calls(tmp_path, monkeypatch):
    service = OfflineAssessment(disposition="continue")
    s = runtime_scene(tmp_path, monkeypatch, service=service)
    def no_capture(*args, **kwargs):
        pytest.fail("function memory verification must reuse the original after-frame")
    monkeypatch.setattr("app.learning_memory.memory_observation.capture_memory_observation", no_capture)
    for _ in range(2):
        original = complete_memory_original(s)
        final = s.runtime.tick(force=True)
    assert final["runner_state"] == final["status"] == "completed"
    assert len(final["history"]) == 2
    assert all(row["judged_by"] == "function_memory" for row in final["history"])
    assert all(row["function_memory_proof"]["image_match"]["matched"] is True for row in final["history"])
    assert final["history"][-1]["goal_completion"]["proof"] == "final_step"
    assert service.calls == []
    assert len(list(tmp_path.glob("commands/*.json"))) == 2
    assert not list(tmp_path.glob("task-plan-decisions/*.json"))
    assert s.runtime.backend.status(s.run_id)["status"] == "completed"


def test_image_mismatch_keeps_original_ticket_for_main_review_and_continue(tmp_path, monkeypatch):
    service = OfflineAssessment(disposition="continue")
    s = runtime_scene(tmp_path, monkeypatch, service=service)
    original = complete_memory_original(s, matched=False)
    waiting = s.runtime.tick(force=True)
    assert waiting["wait_reason"] == "verification_required" and waiting["history"] == []
    assert waiting["pending"]["execution_request_id"] == original.command_id
    assert waiting["review_packet"]["reason"] == "function_memory_image_requires_main_review"
    assert waiting["review_packet"]["after"]["sha256"] == original.capture["sha256"]
    assert waiting["review_packet"]["assessment"]["local_proof_complete"] is False
    assert service.calls == [] and len(list(tmp_path.glob("commands/*.json"))) == 1
    assert s.runtime.tick(force=True) is None
    reviewed = s.runtime.control(review_request(s, waiting, original), "memory-main-review")
    assert reviewed["status"] == "ready" and reviewed["history"][0]["judged_by"] == "agent"
    assert len(list(tmp_path.glob("commands/*.json"))) == 1
    continued = s.runtime.control({"action": "continue", "run_id": s.run_id,
        "wait_id": waiting["wait"]["wait_id"]}, "memory-continue")
    if continued["pending"] is None:
        continued = s.runtime.tick(force=True)
    assert continued["pending"]["step_id"] == "step-1"
    complete_memory_original(s)
    assert s.runtime.tick(force=True)["runner_state"] == "completed"
    assert service.calls == [] and len(list(tmp_path.glob("commands/*.json"))) == 2


@pytest.mark.parametrize("header_y", [8, 34])
@pytest.mark.parametrize("count", [1, 2])
def test_moving_header_effect_requires_original_main_image_review_before_completion_or_next_step(
        tmp_path, monkeypatch, header_y, count):
    condition = "Filter arrows are visible on this invocation's selected headers, wherever the headers are shown."
    base_memory_plan = memory_plan

    def semantic_memory_plan(check, **options):
        value = base_memory_plan(check, **options)
        value["steps"][0]["action"]["goal"] = "Enable filters on the Agent-prepared selection"
        value["steps"][0]["verification"] = {
            "kind": "agent_judgment", "decision_condition": condition, "review_policy": "always_main"}
        if len(value["steps"]) == 1:
            value["goal"] = condition
            value["completion"]["verification"] = deepcopy(value["steps"][0]["verification"])
        return value

    # Exercise real catalog save/review/compile and the shared task-plan runner.
    # Only its original desktop receipt is supplied by the offline boundary.
    service = OfflineAssessment(disposition="continue")
    s = runtime_scene(tmp_path, monkeypatch, count=count, service=service, plan_factory=semantic_memory_plan)
    original = complete_memory_original(s, matched=False)
    image = Image.new("RGB", (80, 60), "white")
    drawing = ImageDraw.Draw(image)
    drawing.rectangle((5, header_y, 74, header_y+15), fill=(210, 220, 230))
    drawing.text((8, header_y+1), "Month", fill="black")
    drawing.polygon(((64, header_y+5), (70, header_y+5), (67, header_y+9)), fill="black")
    image.save(original.after)
    original.capture["sha256"] = sha256(original.after.read_bytes()).hexdigest()
    original.result["observation"]["capture"] = deepcopy(original.capture)
    receipt_path = s.session / "responses" / (original.command_id + ".json")
    write_json_snapshot(receipt_path, original.receipt)
    original_receipt_bytes, original_image_bytes = receipt_path.read_bytes(), original.after.read_bytes()

    waiting = s.runtime.tick(force=True)
    packet = waiting["review_packet"]
    assert waiting["wait_reason"] == "verification_required" and waiting["history"] == []
    assert waiting["pending"]["execution_request_id"] == original.command_id
    assert packet["reason"] == "function_memory_image_check_required"
    assert packet["expected_condition"] == condition
    assert packet["after"]["image_path"] == str(original.after)
    assert packet["after"]["sha256"] == original.capture["sha256"]
    assert "continue" not in waiting["caller_controls"]
    assert len(list(s.session.glob("commands/*.json"))) == 1 and service.calls == []

    unapproved = s.runtime.control({"action": "continue", "run_id": s.run_id,
        "wait_id": waiting["wait"]["wait_id"]}, "continue-without-main-approval")
    assert unapproved["wait_reason"] == "verification_required" and unapproved["history"] == []
    assert unapproved["pending"]["execution_request_id"] == original.command_id
    assert len(list(s.session.glob("commands/*.json"))) == 1
    assert s.runtime.tick(force=True) is None

    # The simulated Main reads this run's actual original PNG. The variable
    # header position is never part of the memory rule or queued click command.
    with Image.open(packet["after"]["image_path"]) as current:
        assert current.getpixel((67, header_y+7)) == (0, 0, 0)
    request = waiting["caller_controls"]["review"]["request"]
    reviewed = s.runtime.control({**request, "verdict": "success",
        "reason": "Main inspected the current original image and found arrows on the selected headers"}, "moving-header-main-review")
    assert reviewed["history"][0]["judged_by"] == "agent"
    assert reviewed["history"][0]["execution_request_id"] == original.command_id
    assert len(list(s.session.glob("commands/*.json"))) == 1
    assert s.runtime.tick(force=True) is None
    if count == 1:
        assert reviewed["history"][0]["goal_completion"]["proof"] == "main_review"

    continuation = reviewed["caller_controls"]["continue"]["request"]
    assert continuation["wait_id"] == waiting["wait"]["wait_id"]
    final = s.runtime.control(continuation, "continue-after-moving-header-review")
    if count == 2:
        if final["pending"] is None:
            final = s.runtime.tick(force=True)
        assert final["pending"]["step_id"] == "step-1"
        assert final["pending"]["execution_request_id"] != original.command_id
        complete_memory_original(s)
        final = s.runtime.tick(force=True)
    assert final["runner_state"] == final["status"] == "completed"
    assert len(list(s.session.glob("commands/*.json"))) == count
    assert receipt_path.read_bytes() == original_receipt_bytes
    assert original.after.read_bytes() == original_image_bytes
    assert service.calls == []


@pytest.mark.parametrize("same_color", [True, False])
def test_color_state_is_checked_before_automatic_memory_completion(tmp_path, monkeypatch, same_color):
    from tests.test_image_verification import color_state_sample
    monkeypatch.setattr("tests.test_function_memory_verification.sample", color_state_sample)
    service = OfflineAssessment(disposition="continue")
    s = runtime_scene(tmp_path, monkeypatch, count=1, service=service)
    if not same_color:
        with Image.open(BytesIO(s.memory_raw)) as image:
            pixels = np.array(image.convert("RGB"))
        pixels[10:30, 10:30] = pixels[10:30, 10:30][:, :, [1, 0, 2]]
        stream = BytesIO()
        Image.fromarray(pixels).save(stream, format="PNG")
        s.memory_raw = stream.getvalue()
    original = complete_memory_original(s)
    outcome = s.runtime.tick(force=True)
    assert service.calls == [] and len(list(s.session.glob("commands/*.json"))) == 1
    if same_color:
        assert outcome["runner_state"] == outcome["status"] == "completed"
        assert outcome["history"][-1]["judged_by"] == "function_memory"
    else:
        assert outcome["wait_reason"] == "verification_required"
        assert outcome["history"] == []
        assert outcome["pending"]["execution_request_id"] == original.command_id
        assert outcome["review_packet"]["after"]["sha256"] == original.capture["sha256"]
        assert outcome["review_packet"]["assessment"]["local_proof_complete"] is False
        assert s.runtime.backend.status(s.run_id)["status"] != "completed"
        assert s.runtime.tick(force=True) is None


@pytest.mark.parametrize("policy_source", ["rule", "host"])
def test_complete_match_honours_always_main_without_a_decision_call(tmp_path, monkeypatch, policy_source):
    service = OfflineAssessment(disposition="continue")
    if policy_source == "host":
        monkeypatch.setattr(service, "status", lambda: {"contract_version": "decision_profile.v2",
            "profile_sha256": "e" * 64, "adoption_mode": "auto", "review_policy": "always_main"})
    s = runtime_scene(tmp_path, monkeypatch, count=1, service=service,
        review_policy="always_main" if policy_source == "rule" else None)
    complete_memory_original(s)
    waiting = s.runtime.tick(force=True)
    assert waiting["wait_reason"] == "verification_required" and waiting["history"] == []
    assert waiting["review_packet"]["reason"] == "decision_always_main"
    assert waiting["review_packet"]["assessment"]["local_proof_complete"] is True
    assert service.calls == [] and len(list(tmp_path.glob("commands/*.json"))) == 1


def test_original_frame_tampering_stops_before_local_or_remote_success(tmp_path, monkeypatch):
    service = OfflineAssessment(disposition="continue")
    s = runtime_scene(tmp_path, monkeypatch, service=service)
    original = complete_memory_original(s)
    original.after.write_bytes(original.after.read_bytes() + b"changed")
    waiting = s.runtime.tick(force=True)
    assert waiting["wait_reason"] == "verification_required" and waiting["history"] == []
    assert service.calls == [] and len(list(tmp_path.glob("commands/*.json"))) == 1


def test_backend_recomputes_and_rejects_a_forged_positive_match(tmp_path, monkeypatch):
    service = OfflineAssessment(disposition="continue")
    s = runtime_scene(tmp_path, monkeypatch, service=service)
    complete_memory_original(s, matched=False)
    real_build = build_local_image_proof
    def forged_once(*args, **kwargs):
        monkeypatch.setattr("app.function_memory.verification.build_local_image_proof", real_build)
        proof = real_build(*args, **kwargs)
        proof["image_match"].update(matched=True, ambiguous=False, score=1.0, bbox=[10, 10, 20, 20],
            reason="image_matched")
        return proof
    monkeypatch.setattr("app.function_memory.verification.build_local_image_proof", forged_once)
    waiting = s.runtime.tick(force=True)
    assert waiting["wait_reason"] == "verification_required" and waiting["history"] == []
    assert "function_memory_image_proof_changed" in waiting["wait"]["error"]["message"]
    assert service.calls == [] and len(list(tmp_path.glob("commands/*.json"))) == 1


@pytest.mark.parametrize("status", ["unknown", "partial"])
def test_matching_pixels_cannot_promote_unsettled_original_input(tmp_path, monkeypatch, status):
    service = OfflineAssessment(disposition="continue")
    s = runtime_scene(tmp_path, monkeypatch, service=service)
    original = complete_memory_original(s, status=status)
    waiting = s.runtime.tick(force=True)
    assert waiting["wait_reason"] == "verification_required" and waiting["history"] == []
    assert waiting["pending"]["execution_request_id"] == original.command_id
    assert service.calls == [] and len(list(tmp_path.glob("commands/*.json"))) == 1


def test_cancelled_original_match_cannot_dispatch_the_next_memory_step(tmp_path, monkeypatch):
    service = OfflineAssessment(disposition="continue")
    s = runtime_scene(tmp_path, monkeypatch, service=service)
    complete_memory_original(s)
    s.runtime.control({"action": "cancel", "run_id": s.run_id}, "cancel-memory")
    final = s.runtime.tick(force=True)
    assert final["runner_state"] == "cancelled" and len(final["history"]) == 1
    assert final["history"][0]["action_executed"] is True
    assert service.calls == [] and len(list(tmp_path.glob("commands/*.json"))) == 1


def test_independent_completion_region_gets_its_own_local_pixel_proof(tmp_path, monkeypatch):
    service = OfflineAssessment(disposition="continue")
    s = runtime_scene(tmp_path, monkeypatch, count=1, service=service, independent_completion=True)
    complete_memory_original(s)
    final = s.runtime.tick(force=True)
    assert final["runner_state"] == final["status"] == "completed"
    assert final["history"][-1]["goal_completion"]["proof"] == "function_memory_image"
    proof = final["history"][-1]["function_memory_proof"]
    assert proof["image_match"]["matched"] is True
    assert proof["completion"]["image_match"]["matched"] is True
    assert proof["image_match"]["template_bbox"] != proof["completion"]["image_match"]["template_bbox"]
    assert service.calls == [] and len(list(tmp_path.glob("commands/*.json"))) == 1


def _change_original_region(s, original, box):
    with Image.open(original.after) as captured:
        pixels = captured.convert("RGB")
    x, y, width, height = box
    pixels.paste((0, 0, 0), (x, y, x + width, y + height))
    pixels.save(original.after)
    original.capture["sha256"] = sha256(original.after.read_bytes()).hexdigest()
    original.result["observation"]["capture"] = deepcopy(original.capture)
    write_json_snapshot(s.session / "responses" / (original.command_id + ".json"), original.receipt)


@pytest.mark.parametrize("missing", ["step", "completion"])
def test_step_and_independent_completion_must_both_match(tmp_path, monkeypatch, missing):
    service = OfflineAssessment(disposition="continue")
    s = runtime_scene(tmp_path, monkeypatch, count=1, service=service, independent_completion=True)
    original = complete_memory_original(s)
    _change_original_region(s, original, [10, 10, 20, 20] if missing == "step" else [45, 35, 20, 15])
    waiting = s.runtime.tick(force=True)
    assert waiting["wait_reason"] == "verification_required" and waiting["history"] == []
    result = next(iter(s.runtime.backend.status(s.run_id)["verification_results"].values()))
    proof = result["function_memory_proof"]
    assert proof["image_match"]["matched"] is (missing != "step")
    assert proof["completion"]["image_match"]["matched"] is (missing != "completion")
    assert result["goal_completion"]["proof"] == "not_proven"
    assert waiting["review_packet"]["reason"] == ("goal_completion_required" if missing == "completion"
        else "function_memory_image_requires_main_review")
    assert waiting["pending"]["execution_request_id"] == original.command_id
    assert service.calls == [] and len(list(tmp_path.glob("commands/*.json"))) == 1


def test_completion_always_main_remains_mandatory_after_two_local_matches(tmp_path, monkeypatch):
    service = OfflineAssessment(disposition="continue")
    s = runtime_scene(tmp_path, monkeypatch, count=1, service=service, independent_completion=True,
        completion_review_policy="always_main")
    complete_memory_original(s)
    waiting = s.runtime.tick(force=True)
    assert waiting["wait_reason"] == "verification_required" and waiting["history"] == []
    result = next(iter(s.runtime.backend.status(s.run_id)["verification_results"].values()))
    assert result["function_memory_proof"]["image_match"]["matched"] is True
    assert result["function_memory_proof"]["completion"]["image_match"]["matched"] is True
    assert result["goal_completion"]["proof"] == "not_proven"
    assert service.calls == []


@pytest.mark.parametrize("tamper", ["matched", "rule", "frame", "snapshot", "missing_proof"])
def test_backend_reauthenticates_the_independent_completion_proof(tmp_path, monkeypatch, tamper):
    service = OfflineAssessment(disposition="continue")
    s = runtime_scene(tmp_path, monkeypatch, count=1, service=service, independent_completion=True)
    original = complete_memory_original(s)
    if tamper == "matched":
        _change_original_region(s, original, [45, 35, 20, 15])
    real_build = build_local_image_proof
    def forged_once(*args, **kwargs):
        monkeypatch.setattr("app.function_memory.verification.build_local_image_proof", real_build)
        proof = real_build(*args, **kwargs)
        if tamper == "matched":
            proof["completion"]["image_match"].update(matched=True, ambiguous=False, score=1.0,
                bbox=[45, 35, 20, 15], reason="image_matched")
        elif tamper == "rule":
            proof["completion"]["rule_sha256"] = "f" * 64
        elif tamper == "frame":
            proof["completion"]["image_match"]["capture_sha256"] = "f" * 64
        elif tamper == "snapshot":
            proof["completion"]["completion_snapshot_sha256"] = "f" * 64
        else:
            proof.pop("completion")
        return proof
    monkeypatch.setattr("app.function_memory.verification.build_local_image_proof", forged_once)
    waiting = s.runtime.tick(force=True)
    assert waiting["wait_reason"] == "verification_required" and waiting["history"] == []
    assert "function_memory_image_proof_changed" in waiting["wait"]["error"]["message"]
    assert service.calls == [] and len(list(tmp_path.glob("commands/*.json"))) == 1
