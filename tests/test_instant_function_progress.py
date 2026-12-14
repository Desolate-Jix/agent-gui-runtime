"""One prepared function, explicit Main review at each real plan wait, no desktop."""
import asyncio
import base64
import json
from copy import deepcopy
from hashlib import sha256
from types import MethodType, SimpleNamespace

import pytest

from app.core.instant_attachment_transport import InstantAttachmentTransport
from app.core.json_snapshot import read_json_snapshot, write_json_snapshot
from app.function_memory.automation_settings import set_learning_enabled
from app.instant_mcp import InstantSession, build_server
from tests.test_automatic_plan_learning import _original
from tests.test_function_memory_capability_runtime import call
from tests.test_function_memory_ordinary_mcp import APP, CLICKS, chat, ordinary_command, run_reviewed


def prepare(scene, found, mode):
    card, = found["cards"]
    assert card["recommended_mode"] == mode
    return call(scene.server, "instant_memory", {"request": {"action": "prepare",
        "application": APP, "memory_id": card["memory_id"], "revision_sha256": card["revision_sha256"],
        "mode": mode, "inputs": {}, "current_task": {"goal": "Enlarge this note by one notch",
        "business_checks": ["Verify the new zoom on this document"]},
        "start_request_id": "memory-intent-" + mode}})["start_call"]


def host_for(root, scene, monkeypatch):
    host = InstantAttachmentTransport(root, root, recognition_source="agent_current")
    host.session = scene.session
    host.image = MethodType(InstantSession.image, host)
    monkeypatch.setattr(host, "_host_alive", lambda: True)
    submit = host.submit
    scene.actions = []

    def tick(request_id, command):
        # The queue and all plan controls are real. Only replace the native host
        # loop and desktop input with the existing async worker fixture.
        queued = submit(request_id, command)
        assert queued["status"] == "pending"
        request = command["request"]
        scene.actions.append(request["action"])
        state = scene.runtime.control(request, request_id)
        write_json_snapshot(host._path(request_id, "responses"), {
            "status": "returned", "command": command, "result": state})
        scene.run_id = state["run_id"]
        if request["action"] in ("start", "continue") and state["status"] != "completed":
            if not state.get("pending"):
                assert scene.runtime.tick(force=True)["wait_reason"] == "execution_pending"
            scene.original = _original(scene, native=False, async_receipt=True)
            state = scene.runtime.tick(force=True)
            assert state["wait_reason"] == "verification_required"
        write_json_snapshot(host.session / "report.json", {"phase": "ready", "task_plan_run": state})
        return queued

    monkeypatch.setattr(host, "submit", tick)
    scene.server = build_server(host)
    return host


def run(scene, args):
    out = asyncio.run(scene.server.call_tool("instant_run", args))
    assert not out.is_error, out.content[0].text[:400]
    return json.loads(out.content[0].text), [base64.b64decode(item.data) for item in out.content[1:]]


def test_three_click_trial_and_enabled_reuse_take_seven_calls_each(tmp_path, monkeypatch):
    set_learning_enabled(tmp_path / "memory-library", True)
    first, found = chat(tmp_path, monkeypatch, "learn")
    run_reviewed(first, {"request_id": "ordinary-zoom", "command": ordinary_command(found["when_no_match"])})
    for mode in ("trial", "reuse"):
        scene, found = chat(tmp_path, monkeypatch, mode)
        host = host_for(tmp_path, scene, monkeypatch)
        args = prepare(scene, found, mode)
        for index, (step_id, _, condition) in enumerate(CLICKS):
            value, pictures = run(scene, args)
            receipt = read_json_snapshot(host._path(args["request_id"], "responses"))
            assert "plan_review" not in receipt
            assert value["result"]["status"] == receipt["result"]["status"]
            assert value["task_effect_verified"] is None
            review = value["plan_review"]
            assert review["review_packet"]["step_id"] == step_id
            assert review["review_packet"]["expected_condition"] == condition
            assert pictures == [scene.original.after.read_bytes()]
            image, = value["image_delivery"]
            assert image["sha256"] == sha256(pictures[0]).hexdigest()
            request = review["caller_controls"]["review"]["request"]
            assert request["execution_request_id"] == image["request_id"] == scene.original.command_id
            assert scene.actions == ["start"] + ["review", "continue"] * index
            verdict, images = run(scene, {"request_id": "review-" + step_id, "command": {
                "kind": "task_plan", "request": {**request, "verdict": "success", "reason": condition}}})
            assert not images and "plan_review" not in verdict
            assert "images='after'" in verdict["next_action"]
            args = {"request_id": "continue-" + step_id, "command": {"kind": "task_plan",
                "request": verdict["result"]["caller_controls"]["continue"]["request"]}}
        done, images = run(scene, args)
        assert scene.actions == ["start"] + ["review", "continue"] * 3
        assert not images and "plan_review" not in done
        final = done["result"]
        assert final["function_outcome"]["fixed_ui_sequence_completed"] is True
        assert final["business_verification"]["required"] is True
        if mode == "trial":
            enable = final["function_activation"]["enable_call"]
            assert call(scene.server, enable["tool"], enable["arguments"])["status"] == "enabled"


@pytest.fixture
def held(tmp_path, monkeypatch):
    """Hold the actual first review open while exercising read-only error paths."""
    set_learning_enabled(tmp_path / "memory-library", True)
    first, found = chat(tmp_path, monkeypatch, "learn")
    run_reviewed(first, {"request_id": "ordinary-zoom", "command": ordinary_command(found["when_no_match"])})
    scene, found = chat(tmp_path, monkeypatch, "trial")
    host = host_for(tmp_path, scene, monkeypatch)
    start = prepare(scene, found, "trial")
    value, pictures = run(scene, {**start, "images": "none"})
    assert "plan_review" not in value and not pictures
    return scene, host, start


def test_damaged_replaced_or_unsettled_evidence_never_yields_an_inline_review(held, monkeypatch):
    from app.core.instant_function_progress import next_function_review
    import time
    scene, host, start = held
    request = start["command"]["request"]
    receipt = host.result(start["request_id"])
    status = host.status()
    def read():
        return asyncio.run(next_function_review(host, receipt, request, time.monotonic() + 1))
    for path, key, changed in (
            ((), "host_alive", False), ((), "pending_ids", ["another-input"]),
            (("task_plan_run",), "status", "cancel_requested"),
            (("task_plan_run",), "function_invocation_sha256", "0" * 64),
            (("task_plan_run",), "run_id", "another-run"),
            (("task_plan_run",), "current_step_id", "another-step"),
            (("task_plan_run", "caller_controls"), "review", {}),
            (("task_plan_run", "pending"), "execution_request_id", "another-click"),
            (("task_plan_run", "wait"), "wait_id", "another-wait"),
            (("task_plan_run", "review_packet"), "expected_condition", "different check"),
            (("task_plan_run", "review_packet"), "action_executed", None),
            (("task_plan_run", "review_packet"), "schema", "review_packet.v4")):
        altered = deepcopy(status)
        dest = altered
        for part in path:
            dest = dest[part]
        dest[key] = changed
        monkeypatch.setattr(host, "status", lambda: altered)
        info, picture = read()
        assert info["status"] != "review" and info["next"]["tool"] == "instant_status"
        assert picture is None and "caller_controls" not in info
    current = iter([status, {**status, "phase": "stopped"}])
    monkeypatch.setattr(host, "status", lambda: next(current))
    assert read()[1] is None
    monkeypatch.setattr(host, "status", lambda: status)
    assert read()[1] == scene.original.after.read_bytes()
    monkeypatch.setattr(host, "image", lambda *a, **kw: scene.original.before.read_bytes())
    assert read()[1] is None
    scene.original.after.write_bytes(b"damaged")
    assert read()[1] is None
    assert scene.actions == ["start"]


def test_timeout_returns_original_control_and_never_resubmits(held, monkeypatch):
    from app.core.instant_function_progress import next_function_review
    import time
    scene, host, start = held
    request = start["command"]["request"]
    receipt = host.result(start["request_id"])
    status = host.status()
    waiting = {**status, "task_plan_run": receipt["result"]}
    monkeypatch.setattr(host, "status", lambda: waiting)
    info, image = asyncio.run(next_function_review(host, receipt, request, time.monotonic() + .03))
    assert info["status"] == "timeout" and info["automatic_retry_allowed"] is False
    assert image is None and info["next"] == {"tool": "instant_status", "arguments": {}}
    assert host.result(start["request_id"]) == receipt
    states = iter([waiting, status, status])
    monkeypatch.setattr(host, "status", lambda: next(states))
    info, image = asyncio.run(next_function_review(host, receipt, request, time.monotonic() + 2))
    assert info["status"] == "review" and image == scene.original.after.read_bytes()
    assert scene.actions == ["start"]


def test_late_image_does_not_extend_the_control_budget(held, monkeypatch):
    from app.core import instant_function_progress as progress
    scene, host, start = held
    clock = SimpleNamespace(now=0.)
    monkeypatch.setattr(progress, "time", SimpleNamespace(monotonic=lambda: clock.now))
    image = host.image

    def slow(*args, **kwargs):
        clock.now += 2
        return image(*args, **kwargs)

    monkeypatch.setattr(host, "image", slow)
    info, photo = asyncio.run(progress.next_function_review(
        host, host.result(start["request_id"]), start["command"]["request"], 1.))
    assert info["status"] == "timeout" and info["wait_ms"] == 2000
    assert photo is None and "caller_controls" not in info and scene.actions == ["start"]
