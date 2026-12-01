"""Recording teaching is offline, once-only, source-bound and explicitly editable."""
from copy import deepcopy

import pytest

from app.core.json_snapshot import write_json_snapshot
from app.function_memory.studio import FunctionStudio
from tests.test_function_memory_authoring import original
from tests.test_function_memory_demonstration import demonstration
from tests.test_function_studio_retake import RetakeSession, action


@pytest.fixture
def teaching_scene(tmp_path, demonstration, monkeypatch):
    session, _, receipt, request = demonstration
    studio = FunctionStudio(tmp_path, tmp_path)
    studio.action({"action": "new_draft", "title": "打开记录", "goal": "记录详情可见"})
    fake = RetakeSession(session, receipt)
    studio.session = fake
    calls = []
    boxes = {name: request[name] for name in ("target_bbox", "anchor_bbox", "after_bbox")}
    def propose(*arguments):
        calls.append(arguments)
        return {"status": "suggested", "reason": "原始点击周围的图像可唯一识别。", "boxes": deepcopy(boxes)}
    monkeypatch.setattr("app.function_memory.teaching_proposal.propose_recorded_click", propose)
    return studio, fake, boxes, calls


def record(scene, *event_ids):
    studio, fake, _, _ = scene
    action(studio, "start_recording")
    for event_id in event_ids:
        fake.event(event_id)
    studio.state()


def settle_without_stop(scene):
    """An already stopped old recording must wait for explicit preparation."""
    studio, fake, _, _ = scene
    fake.recording.update(state="stopped", owns_input=False, hook_cleanup_verified=True)
    fake.recording["hook"].update(state="stopped", cleanup_verified=True, native_thread_alive=False)
    fake.persist()
    studio.recording = {"state": "idle", "events": []}
    return studio.state()


def test_clean_stop_proposes_once_and_preserves_labels_metadata_and_archive(teaching_scene):
    studio, fake, boxes, calls = teaching_scene
    record(teaching_scene, "one")
    studio.draft["steps"][0].update(label="用户原标签", note={"preserve": True})
    studio._persist()
    original_receipt = (fake.session / "function-recordings" / fake.recording["recording_id"] / "events" / "one.json").read_bytes()
    state = action(studio, "stop_recording")
    row = state["draft"]["steps"][0]
    assert row["boxes"] == boxes and row["teaching"]["status"] == "suggested"
    assert row["label"] == "用户原标签" and row["note"] == {"preserve": True}
    assert len(calls) == 1 and "teaching_pending_recording" not in state["draft"]
    for _ in range(3):
        assert studio.state()["draft"]["steps"][0] == row
    restored = FunctionStudio(studio.root, studio.data_root)
    assert restored.state()["draft"]["steps"][0] == row and len(calls) == 1
    assert not (studio.library_root / "desktop-review").exists()
    assert [command[1]["request"]["action"] for command in fake.commands] == ["start", "stop"]
    assert (fake.session / "function-recordings" / fake.recording["recording_id"] / "events" / "one.json").read_bytes() == original_receipt


def test_old_stopped_recording_requires_explicit_bound_action_and_skips_edited_rows(teaching_scene):
    studio, _, boxes, calls = teaching_scene
    record(teaching_scene, "one", "two")
    studio.draft["steps"][0].update(boxes={**boxes, "target_bbox": [11, 12, 19, 15]}, teaching_note="手动已校正")
    studio._persist()
    state = settle_without_stop(teaching_scene)
    edited = deepcopy(state["draft"]["steps"][0])
    assert calls == [] and "prepare_recording" in state["actions"]
    state = action(studio, "prepare_recording")
    assert state["draft"]["steps"][0] == edited
    assert state["draft"]["steps"][1]["boxes"] == boxes
    assert len(calls) == 1 and "prepare_recording" not in state["actions"]
    studio.state()
    assert len(calls) == 1


def test_observed_external_stop_of_original_shared_recording_also_prepares_once(teaching_scene):
    studio, fake, boxes, calls = teaching_scene
    record(teaching_scene, "one")
    fake.recording.update(state="stopped", owns_input=False, hook_cleanup_verified=True)
    fake.recording["hook"].update(state="stopped", cleanup_verified=True, native_thread_alive=False)
    fake.persist()
    state = studio.state()
    assert state["draft"]["steps"][0]["boxes"] == boxes and len(calls) == 1
    studio.state()
    assert len(calls) == 1 and len(fake.commands) == 1


def test_needs_review_and_proposal_failure_do_not_repeat_or_invent_boxes(teaching_scene, monkeypatch):
    studio, _, _, calls = teaching_scene
    def proposal(*arguments):
        calls.append(arguments)
        if len(calls) == 1:
            return {"status": "needs_review", "reason": "完成区域不明确，请由 Agent 核对。"}
        raise RuntimeError("offline parser failure")
    monkeypatch.setattr("app.function_memory.teaching_proposal.propose_recorded_click", proposal)
    record(teaching_scene, "one", "two")
    state = action(studio, "stop_recording")
    for row in state["draft"]["steps"]:
        assert row["teaching"]["status"] == "needs_review"
        assert row["teaching"]["reason"] and all(value is None for value in row["boxes"].values())
    for _ in range(3):
        studio.state()
    assert len(calls) == 2


@pytest.mark.parametrize("change", ["wrong_point", "invalid_box", "unchanged", "corrupt_image", "different_row_image"])
def test_unsafe_suggestions_stay_unboxed_for_agent_review(teaching_scene, change):
    studio, fake, boxes, _ = teaching_scene
    if change == "wrong_point":
        boxes["target_bbox"] = [40, 35, 14, 12]
    elif change == "invalid_box":
        boxes["after_bbox"] = None
    elif change == "unchanged":
        fake.template["after"] = deepcopy(fake.template["before"])
    record(teaching_scene, "one")
    if change == "corrupt_image":
        from pathlib import Path
        Path(fake.template["before"]["image_path"]).write_bytes(b"changed")
    elif change == "different_row_image":
        studio.draft["steps"][0]["before"]["width"] += 1
        studio._persist()
    row = action(studio, "stop_recording")["draft"]["steps"][0]
    assert row["teaching"]["status"] == "needs_review"
    assert all(value is None for value in row["boxes"].values())


def test_cleanup_pending_and_original_request_pending_keep_teaching_closed(teaching_scene):
    studio, fake, _, calls = teaching_scene
    record(teaching_scene, "one")
    fake.delayed = True
    action(studio, "stop_recording")
    assert calls == [] and studio.pending
    assert "prepare_recording" not in studio.state()["actions"]
    fake.recording["hook_cleanup_verified"] = False
    fake.persist()
    fake.delayed = False
    state = studio.state()
    assert calls == [] and "teaching_pending_recording" in state["draft"]
    with pytest.raises(ValueError):
        action(studio, "prepare_recording")
    fake.recording["hook_cleanup_verified"] = True
    fake.persist()
    assert studio.state()["draft"]["steps"][0]["teaching"]["status"] == "suggested"
    assert len(calls) == 1


def test_ambiguous_original_target_requires_review(teaching_scene):
    from hashlib import sha256
    from pathlib import Path
    from PIL import Image
    studio, fake, _, _ = teaching_scene
    frame = fake.template["before"]
    path = Path(frame["image_path"])
    with Image.open(path) as original_image:
        image = original_image.copy()
    image.paste(image.crop((10, 12, 30, 27)), (40, 12))
    image.save(path)
    frame["sha256"] = sha256(path.read_bytes()).hexdigest()
    record(teaching_scene, "one")
    row = action(studio, "stop_recording")["draft"]["steps"][0]
    assert row["teaching"]["status"] == "needs_review"
    assert all(value is None for value in row["boxes"].values())


def test_original_physical_binding_cannot_drift_while_reusing_identical_images(teaching_scene):
    studio, fake, _, calls = teaching_scene
    record(teaching_scene, "one")
    assert studio.draft["steps"][0]["receipt_sha256"]
    fake.recording["events"][0]["action"]["position"] = [20, 21]
    write_json_snapshot(fake.session / "function-recordings" / fake.recording["recording_id"] / "events" / "one.json",
        fake.recording["events"][0])
    row = action(studio, "stop_recording")["draft"]["steps"][0]
    assert row["teaching"]["status"] == "needs_review"
    assert all(value is None for value in row["boxes"].values()) and calls == []


@pytest.mark.parametrize("broken_path", [None, "different-session"])
def test_stop_does_not_accept_a_row_rebound_to_another_or_invalid_session(teaching_scene, tmp_path, broken_path):
    studio, _, _, calls = teaching_scene
    record(teaching_scene, "one")
    studio.draft["steps"][0]["source"]["session_dir"] = None if broken_path is None else str(tmp_path / broken_path)
    studio._persist()
    row = action(studio, "stop_recording")["draft"]["steps"][0]
    assert row["teaching"]["status"] == "needs_review"
    assert all(value is None for value in row["boxes"].values()) and calls == []


def test_unknown_input_elsewhere_in_recording_blocks_automatic_and_agent_acceptance(teaching_scene):
    studio, fake, boxes, calls = teaching_scene
    record(teaching_scene, "one")
    fake.event("unknown", status="incomplete", action_executed=None)
    action(studio, "stop_recording")
    before = deepcopy(studio.draft)
    assert calls == [] and all(value is None for value in before["steps"][0]["boxes"].values())
    assert "apply_teaching_decision" not in studio.state()["actions"]
    assert studio.draft.get("recording_session_dir")
    with pytest.raises(ValueError, match="当前状态"):
        action(studio, "apply_teaching_decision", step_id="one", kind="fixed_control", label="打开记录", boxes=boxes)
    assert studio.draft == before


@pytest.mark.parametrize("field", ["draft_id", "revision_sha256", "draft_edit_token"])
@pytest.mark.parametrize("verb", ["prepare_recording", "apply_teaching_decision"])
def test_teaching_actions_reject_stale_draft_bindings(teaching_scene, field, verb):
    studio, _, boxes, calls = teaching_scene
    record(teaching_scene, "one")
    settle_without_stop(teaching_scene)
    before = deepcopy(studio.draft)
    request = {"action": verb, "draft_id": before["draft_id"], "revision_sha256": before.get("revision_sha256"),
        "draft_edit_token": studio._draft_edit_token(), "step_id": "one", "kind": "fixed_control", "label": "打开记录", "boxes": boxes}
    request[field] = "stale"
    with pytest.raises(ValueError):
        studio.action(request)
    assert studio.draft == before and calls == []


def test_explicit_fixed_control_decision_rechecks_original_click_and_transition(teaching_scene):
    studio, fake, boxes, calls = teaching_scene
    record(teaching_scene, "one")
    settle_without_stop(teaching_scene)
    state = action(studio, "apply_teaching_decision", step_id="one", kind="fixed_control", label="打开本次记录", boxes=boxes)
    row = state["draft"]["steps"][0]
    assert row["label"] == "打开本次记录" and row["boxes"] == boxes and row["teaching"]["status"] == "suggested"
    assert calls == [] and len(fake.commands) == 1
    before = deepcopy(studio.draft)
    with pytest.raises(ValueError, match="物理点击"):
        action(studio, "apply_teaching_decision", step_id="one", kind="fixed_control", label="错误目标",
            boxes={**boxes, "target_bbox": [40, 35, 14, 12]})
    assert studio.draft == before


def test_task_input_decision_preserves_history_and_preparation_once_without_reimport(teaching_scene):
    studio, fake, _, calls = teaching_scene
    record(teaching_scene, "data", "control")
    settle_without_stop(teaching_scene)
    original_row = deepcopy(studio.draft["steps"][0])
    instruction = "由 Agent 准备本次数据并选择目标区域。"
    state = action(studio, "apply_teaching_decision", step_id="data", kind="task_input", preparation_instruction=instruction)
    assert [row["step_id"] for row in state["draft"]["steps"]] == ["control"]
    assert state["draft"]["teaching_decisions"][0]["original_step"] == original_row
    for _ in range(2):
        action(studio, "apply_teaching_decision", step_id="data", kind="task_input", preparation_instruction=instruction)
    assert studio.draft["agent_prepares"].count(instruction) == 1
    restored = FunctionStudio(studio.root, studio.data_root)
    restored.session = fake
    state = restored.state()
    assert [row["step_id"] for row in state["draft"]["steps"]] == ["control"]
    assert state["draft"]["teaching_decisions"][0]["original_step"] == original_row
    assert calls == [] and len(fake.commands) == 1


def test_later_task_input_is_not_silently_moved_before_fixed_actions(teaching_scene):
    studio, _, _, _ = teaching_scene
    record(teaching_scene, "control", "data")
    settle_without_stop(teaching_scene)
    before = deepcopy(studio.draft)
    with pytest.raises(ValueError, match="不能前移"):
        action(studio, "apply_teaching_decision", step_id="data", kind="task_input", preparation_instruction="准备数据")
    assert studio.draft == before


def test_task_input_evidence_history_survives_save_and_original_import_polling(teaching_scene):
    studio, fake, boxes, _ = teaching_scene
    record(teaching_scene, "data", "control")
    settle_without_stop(teaching_scene)
    action(studio, "apply_teaching_decision", step_id="data", kind="task_input", preparation_instruction="准备本轮数据")
    action(studio, "apply_teaching_decision", step_id="control", kind="fixed_control", label="打开记录", boxes=boxes)
    history = deepcopy(studio.draft["teaching_decisions"])
    state = action(studio, "save_draft")
    assert state["draft"]["teaching_decisions"] == history
    assert [row["step_id"] for row in state["draft"]["steps"]] == ["control"]
    restored = FunctionStudio(studio.root, studio.data_root)
    restored.session = fake
    assert restored.state()["draft"]["teaching_decisions"] == history
    assert [row["step_id"] for row in restored.draft["steps"]] == ["control"]


def test_task_input_edit_and_save_preserve_prior_enabled_revision(teaching_scene):
    studio, _, boxes, _ = teaching_scene
    record(teaching_scene, "control")
    settle_without_stop(teaching_scene)
    action(studio, "apply_teaching_decision", step_id="control", kind="fixed_control", label="打开记录", boxes=boxes)
    action(studio, "save_draft")
    entry = studio.entry
    studio.catalog.review(entry["memory_id"], entry["revision_sha256"], reviewer_kind="user", reviewer_id="fixture", reason="核对原图")
    plan = studio.catalog.compile(entry["memory_id"], entry["revision_sha256"], {}, prepared_context={"preparation_summary": "离线测试"})
    studio.catalog.enable(entry["memory_id"], entry["revision_sha256"], validation_run_id="offline-test", validate_run=lambda _: plan)
    record(teaching_scene, "data")
    settle_without_stop(teaching_scene)
    draft = studio.draft
    action(studio, "update_draft", title=draft["title"], goal=draft["goal"], agent_prepares=draft["agent_prepares"],
        business_checklist=draft["business_checklist"], steps=list(reversed(draft["steps"])))
    files = {path: path.read_bytes() for path in studio.catalog.root.rglob("*") if path.is_file()}
    action(studio, "apply_teaching_decision", step_id="data", kind="task_input", preparation_instruction="准备本轮数据")
    assert {path: path.read_bytes() for path in studio.catalog.root.rglob("*") if path.is_file()} == files
    saved = action(studio, "save_draft")["draft"]
    assert saved["revision_sha256"] != entry["revision_sha256"]
    assert studio.entry["status"] == "draft" and studio.entry["enabled_revision_sha256"] == entry["revision_sha256"]
    assert studio.catalog.get(entry["memory_id"], entry["revision_sha256"])["definition"] == entry["definition"]


def test_moving_result_uses_agent_review_and_roundtrips_original_evidence(teaching_scene):
    from app.function_memory.image_editor import read_step_edit_context, propose_step_edit
    studio, fake, boxes, _ = teaching_scene
    record(teaching_scene, "filter")
    settle_without_stop(teaching_scene)
    instruction = "由原 Agent 核对本次选区各表头出现筛选箭头；箭头位置跟随当前选区。"
    action(studio, "apply_teaching_decision", step_id="filter", kind="fixed_control", label="打开筛选",
        boxes=boxes, result_instruction=instruction)
    state = action(studio, "save_draft")
    original_entry = deepcopy(studio.entry)
    original_definition = original_entry["definition"]
    rule = {"kind": "agent_judgment", "decision_condition": instruction, "review_policy": "always_main"}
    assert original_definition["plan"]["steps"][0]["verification"] == rule
    assert original_definition["plan"]["completion"]["verification"] == rule
    historical_check = original_definition["presentation"]["step_evidence"]["filter"]["after_image_check"]
    assert historical_check["template_bbox"] == boxes["after_bbox"]
    row = state["draft"]["steps"][0]
    assert row["boxes"] == boxes and row["result_instruction"] == instruction and row["after"]
    action(studio, "review_draft")
    compiled = studio.catalog.compile(studio.entry["memory_id"], studio.entry["revision_sha256"], {},
        mode="trial", prepared_context={"preparation_summary": "准备当前选区"})
    assert compiled["steps"][0]["verification"] == rule
    assert "presentation" not in compiled and "image_check" not in compiled["completion"]["verification"]
    restarted = FunctionStudio(studio.root, studio.data_root)
    reopened = restarted.action({"action": "open_memory", "memory_id": studio.entry["memory_id"],
        "revision_sha256": studio.entry["revision_sha256"]})
    assert reopened["draft"]["steps"][0]["boxes"] == boxes
    assert reopened["draft"]["steps"][0]["result_instruction"] == instruction
    context = read_step_edit_context(studio.library_root, original_definition, "filter")
    assert context["after_evidence_only"] is True and context["image_check"] == historical_check
    edit = propose_step_edit(studio.library_root, original_definition, "filter",
        target_bbox=boxes["target_bbox"], anchor_bbox=boxes["anchor_bbox"], after_bbox=[31, 21, 14, 10])
    assert edit["definition"]["plan"]["steps"][0]["verification"] == rule
    assert edit["definition"]["plan"]["completion"]["verification"] == rule
    assert edit["definition"]["presentation"]["step_evidence"]["filter"]["after_image_check"]["template_bbox"] == [31, 21, 14, 10]
    changed_row = deepcopy(reopened["draft"]["steps"][0])
    changed_row["boxes"]["after_bbox"] = [31, 21, 14, 10]
    draft = restarted.draft
    action(restarted, "update_draft", title=draft["title"], goal=draft["goal"], agent_prepares=draft["agent_prepares"],
        business_checklist=draft["business_checklist"], steps=[changed_row])
    saved_again = action(restarted, "save_draft")
    assert saved_again["draft"]["steps"][0]["result_instruction"] == instruction
    assert saved_again["draft"]["steps"][0]["boxes"]["after_bbox"] == [31, 21, 14, 10]
    assert restarted.entry["definition"]["plan"]["steps"][0]["verification"] == rule
    assert studio.catalog.get(original_entry["memory_id"], original_entry["revision_sha256"])["definition"] == original_definition
    assert len(fake.commands) == 1


@pytest.mark.parametrize("change", ["ordinary_step", "missing_target", "unknown_step", "extra_field", "wrong_reference"])
def test_auxiliary_teaching_evidence_is_bound_to_an_agent_reviewed_original_step(teaching_scene, change):
    from app.function_memory.catalog import _definition
    from app.function_memory.image_editor import read_step_edit_context
    studio, _, boxes, _ = teaching_scene
    record(teaching_scene, "one")
    settle_without_stop(teaching_scene)
    action(studio, "apply_teaching_decision", step_id="one", kind="fixed_control", label="打开筛选", boxes=boxes,
        result_instruction="由原 Agent 核对当前选区的表头筛选箭头。")
    action(studio, "save_draft")
    definition = deepcopy(studio.entry["definition"])
    evidence = definition["presentation"]["step_evidence"]
    if change == "ordinary_step":
        definition["plan"]["steps"][0]["verification"] = {"kind": "agent_judgment", "image_check": evidence["one"]["after_image_check"]}
    elif change == "missing_target":
        definition["plan"]["steps"][0]["action"].pop("target_memory")
    elif change == "unknown_step":
        evidence["missing"] = evidence.pop("one")
    elif change == "extra_field":
        evidence["one"]["live_authority"] = True
    else:
        evidence["one"]["after_image_check"]["reference_sha256"] = "0" * 64
    with pytest.raises(ValueError):
        if change == "wrong_reference":
            read_step_edit_context(studio.library_root, definition, "one")
        else:
            _definition(definition)


def test_compiled_moving_results_require_original_main_review_and_continue(teaching_scene, tmp_path, monkeypatch):
    from shutil import copytree
    from tests.test_task_plan_adaptive_review import OfflineAssessment, review_request
    from tests.test_task_plan_runner import scene, complete_original
    studio, _, boxes, _ = teaching_scene
    record(teaching_scene, "first", "second")
    settle_without_stop(teaching_scene)
    for step_id in ("first", "second"):
        action(studio, "apply_teaching_decision", step_id=step_id, kind="fixed_control", label="打开筛选",
            boxes=boxes, result_instruction="由原 Agent 核对本次选区的表头筛选箭头。")
    action(studio, "save_draft")
    action(studio, "review_draft")
    compiled = studio.catalog.compile(studio.entry["memory_id"], studio.entry["revision_sha256"], {}, mode="trial",
        prepared_context={"preparation_summary": "已准备本次选区"})
    execution = tmp_path / "execution"
    execution.mkdir()
    copytree(studio.library_root, execution / "absent-learning")
    assessment = OfflineAssessment(disposition="continue")
    running = scene(execution, monkeypatch, source=compiled, decision=assessment)
    original = complete_original(running, native=False)
    waiting = running.runtime.tick(force=True)
    assert waiting["wait_reason"] == "verification_required" and waiting["history"] == []
    assert waiting["review_packet"]["after"]["sha256"] == original.capture["sha256"]
    assert assessment.calls == [] and len(list(execution.glob("commands/*.json"))) == 1
    blocked = running.runtime.control({"action": "continue", "run_id": running.run_id,
        "wait_id": waiting["wait"]["wait_id"]}, "premature-continue")
    assert blocked["wait_reason"] == "verification_required" and blocked["history"] == []
    assert len(list(execution.glob("commands/*.json"))) == 1
    request = review_request(running, waiting, original)
    request["step_id"] = "first"
    reviewed = running.runtime.control(request, "original-main-review")
    assert reviewed["history"][0]["judged_by"] == "agent"
    assert len(list(execution.glob("commands/*.json"))) == 1
    continued = running.runtime.control({"action": "continue", "run_id": running.run_id,
        "wait_id": waiting["wait"]["wait_id"]}, "continue-after-review")
    if continued["pending"] is None:
        continued = running.runtime.tick(force=True)
    assert continued["pending"]["step_id"] == "second"
    assert len(list(execution.glob("commands/*.json"))) == 2 and assessment.calls == []


def test_saved_manual_teaching_survives_missing_original_session_and_keeps_revision_evidence(teaching_scene, tmp_path):
    studio, fake, boxes, _ = teaching_scene
    record(teaching_scene, "first", "second")
    settle_without_stop(teaching_scene)
    for step_id in ("first", "second"):
        action(studio, "apply_teaching_decision", step_id=step_id, kind="fixed_control", label="固定按钮", boxes=boxes)
    action(studio, "save_draft")
    saved = deepcopy(studio.entry)
    moved = fake.session.with_name("original-source-unavailable")
    assert fake.session.resolve().is_relative_to(tmp_path.resolve()) and moved.resolve().is_relative_to(tmp_path.resolve())
    fake.session.rename(moved)
    offline = FunctionStudio(studio.root, studio.data_root)
    row = offline.state()["draft"]["steps"][0]
    assert "source" not in row and "apply_teaching_decision" in offline.state()["actions"]
    session, receipt, physical = offline._teaching_source(row)
    assert session is None and receipt["event_id"] == "first" and physical["position"] == [20, 20]
    action(offline, "apply_teaching_decision", step_id="first", kind="fixed_control", label="筛选本次选区", boxes=boxes,
        result_instruction="由原 Agent 核对本次选区表头的筛选箭头。")
    changed = action(offline, "save_draft")
    assert changed["draft"]["steps"][0]["boxes"] == boxes and changed["draft"]["steps"][0]["result_instruction"]
    original_revision = offline.draft["revision_sha256"]
    action(offline, "apply_teaching_decision", step_id="first", kind="task_input", preparation_instruction="准备本次选区")
    history = offline.draft["teaching_decisions"][-1]
    assert history["original_revision_sha256"] == original_revision
    assert history["original_step"]["step_id"] == "first"
    final = action(offline, "save_draft")
    assert [item["step_id"] for item in final["draft"]["steps"]] == ["second"]
    assert offline.catalog.get(saved["memory_id"], saved["revision_sha256"])["definition"] == saved["definition"]
