"""Trial/activation evidence reopens original bytes under a Win32 path limit."""
from copy import deepcopy
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

from PIL import Image
import pytest

from app.core.artifact_paths import artifact_io_path, read_artifact_bytes, resolved_artifact_path
from app.core.json_snapshot import read_json_snapshot, write_json_snapshot
from app.execution.task_plan_backend import TaskPlanBackend, _read, _write
from app.learning_memory.receipt_adapter import ExecutionReceiptPending, resolve_execution_receipt
from app.learning_memory.workflow_trial import _verified_observation
from tests.test_screenshot_deep_paths import win32_long_paths_disabled, _directory_at_least
from tests.test_task_plan_contract import plan
from tests.test_task_plan_runner import TARGET, complete_original
from tests.test_memory_grounding_execution import memory_scene
from tests.test_memory_prepared_capture import _prepared
from tests.test_task_plan_adaptive_review import adaptive_plan


def _png(path):
    stream = BytesIO()
    Image.new("RGB", (20, 10), "white").save(stream, format="PNG")
    raw = stream.getvalue()
    artifact_io_path(path.parent).mkdir(parents=True, exist_ok=True)
    artifact_io_path(path).write_bytes(raw)
    return {"capture_id": "original-after", "image_path": str(path), "sha256": sha256(raw).hexdigest()}


def test_original_observation_is_reopened_and_canonical_without_weakening_hash_or_confinement(
        tmp_path, win32_long_paths_disabled):
    session = _directory_at_least(tmp_path, 300)
    capture = _png(session / "captures" / "original.png")
    receipt = {"observation": capture}
    normal = _verified_observation(receipt, session)
    extended = _verified_observation({"observation": {**capture,
        "image_path": str(artifact_io_path(capture["image_path"]))}}, artifact_io_path(session))
    assert normal == extended and not normal["image_path"].startswith("\\\\?\\")
    with pytest.raises(ValueError, match="observation_invalid"):
        _verified_observation(receipt, session / "other")
    with pytest.raises(ValueError, match="observation_invalid"):
        _verified_observation({"observation": {**capture, "sha256": "0" * 64}}, session)


def test_async_terminal_deep_io_and_plain_reference_keep_pending_and_identity_checks(
        tmp_path, win32_long_paths_disabled):
    session = _directory_at_least(tmp_path, 300)
    request_id = "original-click"
    response_path = session / "responses" / (request_id + ".json")
    response = {"result": {"contract_version": "agent_command.v1", "command_id": request_id}}
    with pytest.raises(ExecutionReceiptPending):
        resolve_execution_receipt(response, response_path, request_id)
    terminal_path = session / "agent-commands" / (request_id + ".json")
    artifact_io_path(terminal_path.parent).mkdir(parents=True)
    terminal = {"contract_version": "agent_command.v1", "command_id": request_id,
        "status": "completed", "result": {"phase": "returned"}, "observation": {"capture": {"capture_id": "after"}}}
    write_json_snapshot(terminal_path, terminal)
    effective, reference = resolve_execution_receipt(response, artifact_io_path(response_path), request_id)
    assert effective["status"] == "returned" and effective["observation"] == {"capture_id": "after"}
    assert reference["path"] == str(terminal_path) and not reference["path"].startswith("\\\\?\\")
    with pytest.raises(ValueError, match="identity mismatch"):
        resolve_execution_receipt(response, response_path, request_id,
            terminal_snapshot={**terminal, "command_id": "different"})
    escaped = {"result": {"contract_version": "agent_command.v1", "command_id": "../escape"}}
    with pytest.raises(ValueError, match="outside session"):
        resolve_execution_receipt(escaped, response_path, "../escape", terminal_snapshot=terminal)


def test_backend_deep_source_state_original_command_terminal_and_image_evidence(
        tmp_path, win32_long_paths_disabled):
    session = _directory_at_least(tmp_path / "session", 300)
    backend = TaskPlanBackend(artifact_io_path(session), owner_id="deep-owner")
    state = backend.start(plan(count=1, verification={"kind": "agent_judgment"}), TARGET, "start")
    assert state["session_directory"] == str(session)
    backend.prepare(state["run_id"], "prepare")
    state = backend.status(state["run_id"])
    for directory in ("commands", "responses", "captures", "agent-commands"):
        artifact_io_path(session / directory).mkdir(exist_ok=True)
    pending = state["pending"]
    command_path = session / "commands" / (pending["execution_request_id"] + ".json")
    write_json_snapshot(command_path, pending["suggested_command"])
    original = complete_original(SimpleNamespace(runtime=SimpleNamespace(backend=backend),
        run_id=state["run_id"], session=Path("\\\\?\\" + str(session))), native=False, async_receipt=True)
    paths = [command_path, session / "responses" / (original.command_id + ".json"),
        session / "agent-commands" / (original.command_id + ".json"), Path(original.capture["image_path"])]
    refs = [{"path": resolved_artifact_path(path).relative_to(session).as_posix(),
             "sha256": sha256(read_artifact_bytes(path)).hexdigest()} for path in paths]
    result = {"evidence_refs": refs, "original_input_status": "completed", "action_executed": True,
        "verdict": "uncertain", "judged_by": "runtime"}
    assert backend._evidence(state, pending, result, request_id="verify", decision_service=None) is None
    changed = deepcopy(result)
    changed["evidence_refs"][0]["sha256"] = "0" * 64
    with pytest.raises(ValueError, match="evidence_changed"):
        backend._evidence(state, pending, changed, request_id="verify", decision_service=None)
    changed = deepcopy(result)
    changed["evidence_refs"].append({**refs[0], "path": "commands/../" + refs[0]["path"]})
    with pytest.raises(ValueError, match="outside_session"):
        backend._evidence(state, pending, changed, request_id="verify", decision_service=None)
    # Snapshot parsing remains strict after switching only its filesystem path.
    path = backend.root / "strict.json"
    artifact_io_path(path).write_text('{"same":1,"same":2}', encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate_json_key"):
        _read(path)
    _write(path, {"unchanged_contract": True})
    assert _read(path) == {"unchanged_contract": True}
    cached = backend.function_memory_library_root / "original.png"
    _png(cached)
    expected = read_artifact_bytes(cached)
    assert backend._same_memory_files([(artifact_io_path(cached), expected)])
    assert not backend._same_memory_files([(session / "captures" / "outside-library.png", expected)])
    artifact_io_path(cached).write_bytes(b"changed")
    assert not backend._same_memory_files([(cached, expected)])


def test_memory_prepared_and_dispatch_revalidation_reopen_the_deep_original(
        memory_scene, tmp_path, monkeypatch, win32_long_paths_disabled):
    resolution = memory_scene[1]
    original = Path(resolution["frame"]["image_path"])
    deep = _directory_at_least(tmp_path / "dispatch", 300) / "original.png"
    artifact_io_path(deep.parent).mkdir(parents=True)
    artifact_io_path(deep).write_bytes(read_artifact_bytes(original))
    resolution["frame"]["image_path"] = str(deep)
    target, capture, _, _, kwargs, _ = _prepared(memory_scene, monkeypatch)
    target._prepared_capture["capture"]["image_path"] = str(artifact_io_path(deep))
    reused = target.take_prepared_capture(**kwargs)
    assert reused is not None
    result = target.plan(image_path=reused["image_path"], goal="Search", identity=kwargs["identity"])
    assert result["pre_click_decision"]["allowed"] is True and not target.input_claimed
    artifact_io_path(deep).write_bytes(b"changed original")
    with pytest.raises(ValueError, match="source_hash_changed"):
        target.plan(image_path=str(deep), goal="Search", identity=kwargs["identity"])


@pytest.mark.parametrize("damage", [None, "missing", "changed"])
def test_long_original_after_image_produces_an_authenticated_review_control_and_settlement(
        tmp_path, win32_long_paths_disabled, damage):
    from app.execution.task_plan_verification import verify_task_plan_step
    from app.execution.task_plan_review import caller_controls, pending_packet, validate_packet
    session = tmp_path / ("s" * (200 - len(str(tmp_path)) - 1))
    backend = TaskPlanBackend(session, owner_id="review-owner")
    state = backend.start(adaptive_plan(count=1), TARGET, "start-review")
    backend.prepare(state["run_id"], "prepare-review")
    state = backend.status(state["run_id"])
    for directory in ("commands", "responses", "captures", "agent-commands"):
        artifact_io_path(session / directory).mkdir(exist_ok=True)
    pending = state["pending"]
    execution_id = pending["execution_request_id"]
    write_json_snapshot(session / "commands" / (execution_id + ".json"), pending["suggested_command"])
    original = complete_original(SimpleNamespace(runtime=SimpleNamespace(backend=backend),
        run_id=state["run_id"], session=Path("\\\\?\\" + str(session))), native=False, async_receipt=True)
    # Match the real local-direct-steps observation depth. Keep the ordinary
    # public spelling; no registry policy, shorter data root, or replay input.
    after = session / "runtime-output" / "local-direct-steps" / ("local-step-" + "a" * 32) / "observations" / "original-after.png"
    artifact_io_path(after.parent).mkdir(parents=True)
    artifact_io_path(after).write_bytes(read_artifact_bytes(original.after))
    terminal_path = session / "agent-commands" / (execution_id + ".json")
    terminal = read_json_snapshot(terminal_path)
    terminal["observation"]["capture"]["image_path"] = str(after)
    terminal["result"]["observation"]["capture"]["image_path"] = str(after)
    write_json_snapshot(terminal_path, terminal)
    if damage is not None:
        if damage == "missing":
            artifact_io_path(after).unlink()
        else:
            artifact_io_path(after).write_bytes(b"changed original evidence")
        with pytest.raises(ValueError, match="observation_invalid"):
            verify_task_plan_step(backend, session_dir=session, run_id=state["run_id"],
                request_id="verify-original", execution_id=execution_id)
        unchanged = backend.status(state["run_id"])
        assert unchanged["pending"] == pending and not unchanged["history"]
        assert not unchanged["verification_results"] and pending_packet(unchanged) is None
        assert caller_controls({**unchanged, "runner_state": "waiting", "wait_reason": "verification_required",
            "wait": {"run_id": state["run_id"]}}) == {}
        return
    waiting = verify_task_plan_step(backend, session_dir=session, run_id=state["run_id"],
        request_id="verify-original", execution_id=execution_id)
    assert waiting["status"] == "verification_required" and not waiting["history"]
    packet = pending_packet(backend.status(state["run_id"]))
    assert packet is not None and packet["after"]["image_path"] == str(after)
    validate_packet(packet, waiting, artifact_io_path(session))
    wait = {"run_id": state["run_id"], "step_id": pending["step_id"],
        "command_id": execution_id, "wait_id": packet["wait_id"]}
    controls = caller_controls({**waiting, "runner_state": "waiting", "wait_reason": "verification_required",
        "wait": wait, "review_packet": packet})
    assert set(controls["review"]["caller_supplied_fields"]) == {"verdict", "reason"}
    review = {**controls["review"]["request"], "verdict": "success", "reason": "Original after-image inspected"}
    review.pop("action")
    original_bytes = read_artifact_bytes(after)
    artifact_io_path(after).write_bytes(b"replaced after review packet publication")
    with pytest.raises(ValueError, match="(observation_invalid|evidence_changed)"):
        verify_task_plan_step(backend, session_dir=session, run_id=state["run_id"],
            request_id="stale-main-review", execution_id=execution_id, review=review)
    assert backend.status(state["run_id"])["pending"] == pending
    artifact_io_path(after).write_bytes(original_bytes)
    settled = verify_task_plan_step(backend, session_dir=session, run_id=state["run_id"],
        request_id="main-review", execution_id=execution_id, review=review)
    assert settled["status"] == "completed" and settled["history"][0]["judged_by"] == "agent"
