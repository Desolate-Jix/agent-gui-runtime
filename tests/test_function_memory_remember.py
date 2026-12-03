"""Public receipt-backed remember calls; all execution evidence is synthetic."""
import asyncio
from copy import deepcopy
from hashlib import sha256
import json
from types import SimpleNamespace

from PIL import Image, ImageDraw
import pytest

from app.core.json_snapshot import write_json_snapshot
from app.execution.task_plan_admission import TaskPlanRuntime
from app.function_memory.service import FunctionMemoryService
from app.function_memory.runtime_sources import read_runtime_source
from app.instant_mcp import build_server
from app.learning_memory.workflow_runtime import WorkflowRuntime
from tests.test_function_memory_authoring import original
from tests.test_function_memory_draft import sequence_request, service_for
from tests.test_function_memory_verification import complete_memory_original
from tests.test_function_memory_runtime_sources import make_async
from tests.test_task_plan_runner import TARGET


def public_call(server, request):
    async def call():
        result = await server.call_tool("instant_memory", {"request": request})
        assert not result.is_error, result.content
        return json.loads(result.content[0].text)
    return asyncio.run(call())


def snapshot(root):
    return {path: path.read_bytes() for path in root.rglob("*") if path.is_file()}


def test_public_remember_saves_exact_draft_and_survives_service_reopen(original):
    service = service_for(original)
    request = {"action": "remember_sequence", **sequence_request(original, count=3)}
    request["steps"][0]["label"] = "Open the fixed menu"
    source_bytes = snapshot(original[0])
    server = build_server(service.session)
    saved = public_call(server, request)
    memory = saved["memory"]
    assert saved["status"] == "saved" and memory["status"] == "draft"
    assert memory["definition"] == saved["definition"]
    assert memory["review"] is None and memory["validation_run_id"] is None
    assert memory["enabled_revision_sha256"] is None
    assert saved["input_executed"] is False and saved["task_effect_verified"] is None
    assert saved["review_required"] is True and saved["unresolved_items"] == []
    assert saved["graph"]["nodes"][0]["label"] == "Open the fixed menu"
    assert [row["execution_request_id"] for row in saved["sources"]] == ["source-0", "source-1", "source-2"]
    assert public_call(server, request) == saved
    # A new service can inspect the exact saved revision with no live session.
    reopened = FunctionMemoryService(SimpleNamespace(data_root=original[0].parent, session=None))
    exact = reopened.handle({"action": "get", "memory_id": memory["memory_id"],
                             "revision_sha256": memory["revision_sha256"]})["memory"]
    assert exact == memory
    assert reopened.handle({"action": "list"})["memories"] == [memory]
    assert snapshot(original[0]) == source_bytes
    assert not list(original[0].glob("commands/*.json"))


def test_remember_edit_requires_current_parent_and_retry_preserves_review_and_latest(original):
    service = service_for(original)
    request = {"action": "remember_sequence", **sequence_request(original, count=1)}
    first = service.handle(request)["memory"]
    binding = {"memory_id": first["memory_id"], "revision_sha256": first["revision_sha256"]}
    reviewed = service.handle({"action": "review", **binding, "reason": "Reviewed original images"})["memory"]
    assert service.handle(request)["memory"] == reviewed
    edited = {**request, "title": "An explicitly revised function", "parent_revision_sha256": first["revision_sha256"]}
    second = service.handle(edited)["memory"]
    assert second["status"] == "draft" and second["review"] is None
    assert second["parent_revision_sha256"] == first["revision_sha256"]
    assert service.handle(edited)["memory"] == second
    assert service.handle(request)["memory"]["revision_sha256"] == first["revision_sha256"]
    assert service.catalog.get(first["memory_id"])["revision_sha256"] == second["revision_sha256"]
    unchanged = snapshot(service.library_root)
    for parent in (None, "0" * 64, first["revision_sha256"]):
        conflicting = {**request, "title": "Conflicting new definition"}
        if parent is not None:
            conflicting["parent_revision_sha256"] = parent
        with pytest.raises(ValueError, match="parent_revision_conflict"):
            service.handle(conflicting)
        assert snapshot(service.library_root) == unchanged
    assert len(service.catalog.list_revisions(first["memory_id"])) == 2


@pytest.mark.parametrize("asynchronous", [False, True])
def test_remember_sources_report_only_original_local_invocation_time(original, asynchronous):
    service = service_for(original)
    source = original[3]
    source["started_at"] = "2026-12-02T00:00:00+00:00"
    source["finished_at"] = "2026-12-02T00:01:00+00:00"
    source["result"].update(started_at="2026-12-02T00:00:01.100000+00:00",
        finished_at="2026-12-02T00:00:03.850000+00:00")
    write_json_snapshot(original[2], source)
    if asynchronous:
        make_async(original)
    request = sequence_request(original, count=1)
    # Preserve the original terminal for the existing fixture ID.
    request["steps"][0]["execution_request_id"] = "input-one"
    before = snapshot(original[0])
    saved = public_call(build_server(service.session), {"action": "remember_sequence", **request})
    timing = {"scope": "original_local_invocation", "started_at": "2026-12-02T00:00:01.100000+00:00",
              "finished_at": "2026-12-02T00:00:03.850000+00:00", "elapsed_seconds": 2.75}
    assert saved["sources"][0]["execution_timing"] == timing
    assert read_runtime_source(original[0].parent, original[0].name, "input-one")["execution_timing"] == timing
    assert snapshot(original[0]) == before


@pytest.mark.parametrize("timestamps,expected", [
    ({}, {}),
    ({"started_at": "2026-12-02T00:00:01+00:00"}, {"started_at": "2026-12-02T00:00:01+00:00"}),
    ({"started_at": "not-a-time", "finished_at": "2026-12-02T00:00:03"}, {}),
    ({"started_at": "2026-12-02T00:00:04+00:00", "finished_at": "2026-12-02T00:00:03+00:00"},
     {"started_at": "2026-12-02T00:00:04+00:00", "finished_at": "2026-12-02T00:00:03+00:00"}),
])
def test_unknown_or_inconsistent_source_time_never_invents_duration(original, timestamps, expected):
    service = service_for(original)
    original[3]["result"].update(timestamps)
    request = sequence_request(original, count=1)
    saved = service.handle({"action": "remember_sequence", **request})
    source = saved["sources"][0]
    assert source.get("execution_timing") == ({"scope": "original_local_invocation", **expected} if expected else None)


@pytest.mark.parametrize("mutation", ["failed", "missing_receipt", "foreign_session", "missing_image", "window", "same_region", "outside_region"])
def test_late_invalid_source_rejects_without_partial_memory_or_assets(original, mutation):
    service = service_for(original)
    request = {"action": "remember_sequence", **sequence_request(original)}
    row = request["steps"][-1]
    path = original[0] / "responses" / (row["execution_request_id"] + ".json")
    receipt = json.loads(path.read_text(encoding="utf-8"))
    if mutation == "failed":
        receipt["result"]["response"]["success"] = False
        write_json_snapshot(path, receipt)
    elif mutation in {"missing_receipt", "foreign_session"}:
        if mutation == "foreign_session":
            history = original[0].parent / "session-history" / "responses"
            history.mkdir(parents=True)
            write_json_snapshot(history / path.name, receipt)
        path.unlink()
    elif mutation == "missing_image":
        for frame in (receipt["result"]["capture"],):
            frame["image_path"] = str(original[0] / "captures/missing.png")
        write_json_snapshot(path, receipt)
    elif mutation == "window":
        for frame in (receipt["result"]["capture"], receipt["result"]["observation"]["capture"]):
            frame["window_identity"]["process_create_time"] += 1
        write_json_snapshot(path, receipt)
    elif mutation == "same_region":
        row["anchor_bbox"] = deepcopy(row["target_bbox"])
    else:
        row["after_bbox"] = [79, 59, 5, 5]
    source_bytes = snapshot(original[0])
    with pytest.raises((ValueError, OSError)):
        service.handle(request)
    assert not service.library_root.exists()
    assert snapshot(original[0]) == source_bytes


@pytest.mark.parametrize("mutation", ["missing_after", "input", "blank_instruction", "invalid_label", "authority"])
def test_result_instruction_rejects_unsupported_or_untrusted_annotations(original, mutation):
    service = service_for(original)
    request = {"action": "remember_sequence", **sequence_request(original, count=1, inputs=mutation == "input")}
    request["steps"][0]["result_instruction"] = "Inspect this task's current result"
    if mutation == "missing_after":
        request["steps"][0].pop("after_bbox")
    elif mutation == "blank_instruction":
        request["steps"][0]["result_instruction"] = " "
    elif mutation == "invalid_label":
        request["steps"][0]["label"] = "x" * 201
    elif mutation == "authority":
        request["enabled"] = True
    with pytest.raises(ValueError):
        service.handle(request)
    assert not service.library_root.exists()


def offline_run(service, compiled, index, raw):
    session = service.data_root / ("session-remember-" + str(index))
    for name in ("commands", "responses", "captures", "agent-commands"):
        (session / name).mkdir(parents=True, exist_ok=True)
    service.session.session = session
    coordinator = SimpleNamespace(_memory_library_root=service.library_root, _decision_service=None)
    reviewed = WorkflowRuntime(session, coordinator)
    runtime = TaskPlanRuntime(session, coordinator, owner_id="offline-remember",
        target_identity=lambda: deepcopy(TARGET), reviewed_runtime=reviewed)
    first = runtime.control(compiled["start_command"]["request"], "offline-start")
    return SimpleNamespace(runtime=runtime, co=coordinator, session=session,
                           run_id=first["run_id"], memory_raw=raw)


def test_public_result_instruction_reuses_one_revision_on_two_sheets_and_never_accepts_teaching_pixels(original):
    service = service_for(original)
    request = {"action": "remember_sequence", **sequence_request(original, count=1)}
    condition = "Filter arrows are visible on this invocation's Agent-selected headers, wherever those headers are shown."
    request["steps"][0].update(label="Enable filters", result_instruction=condition)
    saved = public_call(build_server(service.session), request)
    memory = saved["memory"]
    definition = memory["definition"]
    step = definition["plan"]["steps"][0]
    check = definition["presentation"]["step_evidence"][step["step_id"]]["after_image_check"]
    assert check == saved["candidates"][0]["step"]["verification"]["image_check"]
    assert step["verification"] == {"kind": "agent_judgment", "decision_condition": condition, "review_policy": "always_main"}
    assert definition["plan"]["completion"]["verification"] == step["verification"]
    binding = {"memory_id": memory["memory_id"], "revision_sha256": memory["revision_sha256"]}
    context = service.handle({"action": "read_step_edit", **binding, "step_id": step["step_id"]})
    assert context["after_evidence_only"] is True and context["image_check"] == check
    service.handle({"action": "review", **binding, "reason": "Explicitly reviewed the variable result and teaching evidence"})
    original_raw = (original[0] / "captures/after.png").read_bytes()
    compiled_steps = None
    # Two data-dependent layouts and an exact copy of the teaching pixels all
    # require the current Main's review on the same immutable memory revision.
    for index, (sheet, header_y) in enumerate((("Sales!A1:C9", 8), ("Stock!G20:I29", 34), ("Teaching!A1:C9", None))):
        compiled = service.handle({"action": "compile", **binding, "inputs": {},
            "mode": "trial" if index == 0 else "reuse", "prepared_context": {"selection_summary": sheet}})
        if compiled_steps is None:
            compiled_steps = compiled["plan"]["steps"]
        assert compiled["plan"]["steps"] == compiled_steps
        assert compiled["invocation_contract"]["return_to_agent"]["verification_required"] is True
        run = offline_run(service, compiled, index, original_raw)
        executed = complete_memory_original(run)
        if header_y is not None:
            image = Image.new("RGB", (80, 60), "white")
            drawing = ImageDraw.Draw(image)
            drawing.rectangle((5, header_y, 74, header_y + 15), fill=(210, 220, 230))
            drawing.text((8, header_y + 1), "Month" if index == 0 else "Stock", fill="black")
            drawing.polygon(((64, header_y + 5), (70, header_y + 5), (67, header_y + 9)), fill="black")
            image.save(executed.after)
            executed.capture["sha256"] = sha256(executed.after.read_bytes()).hexdigest()
            executed.result["observation"]["capture"] = deepcopy(executed.capture)
            write_json_snapshot(run.session / "responses" / (executed.command_id + ".json"), executed.receipt)
        source_bytes = snapshot(run.session / "responses")
        waiting = run.runtime.tick(force=True)
        assert waiting["status"] != "completed" and waiting["history"] == []
        assert waiting["wait_reason"] == "verification_required"
        assert waiting["review_packet"]["expected_condition"] == condition
        assert waiting["review_packet"]["after"]["sha256"] == executed.capture["sha256"]
        assert "continue" not in waiting["caller_controls"]
        with pytest.raises(ValueError):
            service.handle({"action": "enable", **binding, "validation_run_id": run.run_id})
        if header_y is None:
            assert executed.after.read_bytes() == original_raw
            # Identical teaching pixels still contain no current business proof.
            assert waiting["review_packet"]["expected_condition"] == condition
            break
        reviewed = run.runtime.control({**waiting["caller_controls"]["review"]["request"],
            "verdict": "success", "reason": "Main inspected this sheet's current filter arrows"}, "offline-main-review")
        final = run.runtime.control(reviewed["caller_controls"]["continue"]["request"], "offline-continue")
        assert final["status"] == "completed"
        assert final["history"][0]["goal_completion"]["proof"] == "main_review"
        assert final["function_outcome"]["business_verification"]["required"] is True
        assert snapshot(run.session / "responses") == source_bytes
        if index == 0:
            service.handle({"action": "enable", **binding, "validation_run_id": run.run_id})
        assert len(list(run.session.glob("commands/*.json"))) == 1
    assert service.catalog.get(memory["memory_id"])["revision_sha256"] == binding["revision_sha256"]
