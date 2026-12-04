"""Public remember/compile/current-recipe reads from a deep original session."""
from copy import deepcopy
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.core.artifact_paths import artifact_io_path, read_artifact_bytes
from app.core.json_snapshot import read_json_snapshot, write_json_snapshot
from app.execution.task_plan_backend import TaskPlanBackend
from app.function_memory.runtime_sources import list_runtime_sessions, list_runtime_sources, read_runtime_source
from app.function_memory.service import FunctionMemoryService
from app.instant_mcp import build_server
from app.learning_memory.runtime_target import prepare_memory_grounding
from tests.test_function_memory_authoring import original
from tests.test_function_memory_capability_contract import definition as capability_definition
from tests.test_function_memory_remember import public_call
from tests.test_function_memory_runtime_sources import make_async
from tests.test_memory_workspace_deep_paths import deep_root


def relocate_session(original, root):
    source = original[0]
    session = root / source.name

    def relocate(value):
        if type(value) is dict:
            return {key: relocate(item) for key, item in value.items()}
        if type(value) is list:
            return [relocate(item) for item in value]
        if type(value) is str and value.startswith(str(source) + os.sep):
            return str(session) + value[len(str(source)):]
        return value

    for path in source.rglob("*"):
        destination = session / path.relative_to(source)
        if path.is_dir():
            artifact_io_path(destination).mkdir(parents=True, exist_ok=True)
        elif path.suffix == ".json":
            write_json_snapshot(destination, relocate(read_json_snapshot(path)))
        else:
            artifact_io_path(destination).write_bytes(read_artifact_bytes(path))
    return session


@pytest.mark.skipif(os.name != "nt", reason="Windows namespace and MAX_PATH boundary")
@pytest.mark.parametrize("asynchronous", [False, True])
def test_public_remember_reopen_compile_and_current_recipe_recheck_use_deep_originals(
        original, tmp_path, monkeypatch, asynchronous):
    if asynchronous:
        make_async(original)
    root = deep_root(tmp_path)
    session = relocate_session(original, root)

    def limited(method):
        def call(path, *args, **kwargs):
            text = str(path)
            if path.is_absolute() and len(text) >= 260 and not text.startswith("\\\\?\\"):
                raise FileNotFoundError(3, "ordinary Win32 path exceeds MAX_PATH", text)
            return method(path, *args, **kwargs)
        return call
    for name in ("open", "stat", "mkdir"):
        monkeypatch.setattr(Path, name, limited(getattr(Path, name)))

    service = FunctionMemoryService(SimpleNamespace(data_root=root, session=session))
    server = build_server(service.session)
    request = {"action": "remember_sequence", "memory_id": "deep-original-function",
        "title": "Remember a fixed action from deep original evidence", "goal": "The fixed UI action is complete.",
        "function_contract": capability_definition()["function_contract"], "steps": [deepcopy(original[5])]}
    saved = public_call(server, request)
    assert saved["status"] == "saved" and saved["memory"]["status"] == "draft"
    assert public_call(server, request) == saved
    source = read_runtime_source(root, session.name, "input-one")
    assert source["status"] == "available"
    assert list_runtime_sources(root, session.name)["sources"] == [source]
    assert list_runtime_sessions(root)[0]["session_id"] == session.name
    assert not any("\\\\?\\" in value for value in (source["before"]["image_path"], source["after"]["image_path"]))

    memory = saved["memory"]
    binding = {"memory_id": memory["memory_id"], "revision_sha256": memory["revision_sha256"]}
    public_call(server, {"action": "review", **binding, "reason": "Reviewed the stored fixed action"})
    reopened = build_server(SimpleNamespace(data_root=artifact_io_path(root), session=None))
    assert public_call(reopened, {"action": "get", **binding})["memory"]["status"] == "reviewed"
    compiled = public_call(reopened, {"action": "compile", **binding, "inputs": {}, "mode": "trial",
        "prepared_context": {"selection_summary": "Current task data is ready"}})
    TaskPlanBackend(session, function_memory_library_root=service.library_root).validate_function_memory_plan(compiled["plan"])

    action = saved["definition"]["plan"]["steps"][0]["action"]
    frame = {"capture_id": "fresh-current", "image_path": source["before"]["image_path"],
        "sha256": source["before"]["sha256"], "image_size": {"width": 80, "height": 60},
        "window_identity": source["window_identity"], "window_rect": [0, 0, 80, 60],
        "application": source["application"]}
    coordinator = SimpleNamespace(_memory_library_root=service.library_root,
        _windows=lambda: SimpleNamespace(bind_window_by_handle=lambda _: SimpleNamespace(handle=11, process_id=22)))
    monkeypatch.setattr("app.learning_memory.memory_observation.capture_memory_observation",
        lambda *_args, **_kwargs: (deepcopy(frame), {}))
    target, resolution = prepare_memory_grounding(coordinator, request={"goal": action["goal"],
        "target_memory": action["target_memory"]}, handle=11, pid=22)
    assert resolution["status"] == "matched" and target is not None
    plan = target.plan(image_path=frame["image_path"], goal=action["goal"],
        identity={"target_window_handle": 11, "process_id": 22, "process_create_time": 33.0})
    assert plan["execution_path"]["action_executed"] is False
    assert plan["execution_path"]["vision_model_used"] is False


@pytest.mark.skipif(os.name != "nt", reason="Windows namespace and MAX_PATH boundary")
def test_deep_original_review_keeps_hash_and_session_ownership_rejections(original, tmp_path):
    root = deep_root(tmp_path)
    session = relocate_session(original, root)
    service = FunctionMemoryService(SimpleNamespace(data_root=root, session=session))
    receipt_path = session / "responses" / "input-one.json"
    receipt = read_json_snapshot(receipt_path)
    receipt["result"]["capture"]["sha256"] = "0" * 64
    write_json_snapshot(receipt_path, receipt)
    with pytest.raises(ValueError, match="original_frame_changed"):
        service.handle({"action": "propose_step", **original[5]})
    receipt["result"]["capture"] = deepcopy(original[4]["before"])
    write_json_snapshot(receipt_path, receipt)  # An intact PNG belonging to another session remains forbidden.
    with pytest.raises(ValueError, match="original_frame_outside_session"):
        service.handle({"action": "propose_step", **original[5]})
