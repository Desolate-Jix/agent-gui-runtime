"""Real MCP, queue and Windows process lifetime, without a desktop or real form."""
import asyncio
import io
import json
from pathlib import Path
import sys
import time

import psutil
import pytest

from app.instant_mcp import InstantSession, write_json
from scripts import execution_client


_RUNNER = r"""
from pathlib import Path
from types import SimpleNamespace
import os, sys, subprocess
from scripts import run_local_step_session as host
from app import runtime_activity
from app.desktop_review import host as desktop, single_step_coordinator
from app.core import process_sampler, screenshot

root = host.ROOT = Path(__file__).resolve().parents[1]
host.__file__ = __file__
if (root / 'current-agent').exists():
    assert 'AGENT_GUI_DECISION_PROFILE' not in os.environ
    assert '--decision-profile' not in sys.argv
class Overlay:
    def start(self):
        (root / 'status').write_text('visible')
        return True
    def close(self):
        (root / 'status').write_text('closed')
        if (root / 'hud_error').exists():
            raise OSError('synthetic close failure')
host.start_runtime_status = lambda **kw: runtime_activity.start_runtime_status(
    **kw, environ={}, overlay_factory=lambda *a, **k: Overlay())
process_sampler.ProcessSampler = lambda *a, **k: SimpleNamespace(snapshot=lambda: {})
def fake_capture(folder, **kw):
    assert kw['focus_window'] is False
    folder.mkdir(exist_ok=True)
    path = folder / 'synthetic.png'
    from PIL import Image
    Image.new('RGB', (24, 16), 'blue').save(path)
    return {'image_path': str(path), 'capture_id': 'synthetic'}
screenshot.ScreenshotService = lambda **kw: SimpleNamespace(
    capture_window=lambda **opts: fake_capture(kw["capture_dir"], **opts))
desktop.DesktopReviewHost = lambda *a: SimpleNamespace(
    start=lambda: None, facade=object(), close=lambda: (root / 'http').write_text('closed'),
    status=lambda: {'phase': 'stopped'})

class Coordinator:
    def __init__(self, *a, **k):
        self._shutdown = False
        self._owner = SimpleNamespace(call=lambda fn: fn())
    def _windows(self):
        return SimpleNamespace(bind_window_by_handle=lambda h: SimpleNamespace(
            handle=h, process_id=self.review_pid))
    def discover_applications(self):
        return {'running_windows': [{'handle': i, 'process_id': self.review_pid, 'title': t}
                for i, t in [(113, 'Draft'), (114, 'Open')]]}
    def preview_selected_window_preparation(self, *, target_window_handle, target_process_id):
        assert target_process_id == self.review_pid and target_window_handle in (113, 114)
        return {'preparation_id': target_window_handle}
    def set_automatic_safety_interception(self, value):
        self._automatic_safety_interception = value
    def set_keep_models_loaded(self, value):
        pass
    def preview_application_launch(self, **kw):
        assert kw['app_id'] == 'simulated-review'
        return {'preparation_id': 'one'}
    def confirm_window_preparation(self, preparation_id):
        if preparation_id in (113, 114):
            return {'status': 'focused', 'window': {'handle': preparation_id, 'process_id': self.review_pid}}
        assert preparation_id == 'one'
        if (root / 'pending').exists():
            import time
            time.sleep(.25)
        child = subprocess.Popen([sys.executable, str(root / 'review.py')],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW)
        (root / 'launched').write_text(str(child.pid))
        self.review_pid = child.pid
        return {'status': 'launched_window_ready', 'window': {'handle': 113, 'process_id': child.pid}}
    def shutdown(self):
        self._shutdown = True
        (root / 'input').write_text('released')

single_step_coordinator.NativeSingleStepCoordinator = Coordinator
host.main()
"""

_REVIEW = """
import time
from pathlib import Path
state = ('tab-1,tab-2', 'synthetic-login', 'draft-42')
end = time.monotonic() + 15
while time.monotonic() < end:
    if Path('inspect').exists():
        Path('answer').write_text('|'.join(state))
        break
    time.sleep(.025)
"""


def _wait(path):
    deadline = time.monotonic() + 5
    while not path.exists() or not path.stat().st_size:
        assert time.monotonic() < deadline, path
        time.sleep(.025)
    return path.read_text()


def _test_install(tmp_path, monkeypatch):
    if sys.platform != "win32":
        pytest.skip("Windows SDK child process lifetime")
    root = tmp_path / "install"
    scripts = root / "scripts"
    scripts.mkdir(parents=True)
    source = Path(execution_client.__file__).resolve().parents[1]
    (scripts / "run_local_step_session.py").write_text(
        f"import sys\nsys.path.insert(0, {str(source)!r})\n" + _RUNNER, encoding="utf-8")
    (root / "review.py").write_text(_REVIEW, encoding="utf-8")
    monkeypatch.setattr(execution_client, "__file__", str(scripts / "execution_client.py"))
    monkeypatch.delenv("AGENT_GUI_DECISION_PROFILE", raising=False)
    return root


def test_managed_current_agent_completion_is_separate_from_handoff(tmp_path, monkeypatch):
    from scripts.current_agent_client import CurrentAgentClient

    root = _test_install(tmp_path, monkeypatch)
    monkeypatch.setenv("AGENT_GUI_DECISION_PROFILE", str(tmp_path / "nonexistent-profile.json"))
    (root / "current-agent").touch()
    client = CurrentAgentClient(root=root, data_root=tmp_path / "data",
        allow_actions=True, poll_interval=.025, ready_timeout=12, cleanup_timeout=8)
    output = io.StringIO()
    messages = io.StringIO('{"action":"agent_complete"}\n{"action":"handoff"}\n')
    rc = asyncio.run(execution_client.serve_jsonl(client, input_stream=messages, output_stream=output))
    assert rc == 0, output.getvalue()
    ready, complete, finished = map(json.loads, output.getvalue().splitlines())
    assert ready["current_agent"]["actions_enabled"]
    assert complete["response"]["current_agent"]["connection_active"]
    assert complete["response"]["status"] == "completed"
    assert finished["handoff_verified"] and finished["current_agent"]["cleanup_verified"]
    assert not finished["current_agent"]["actions_enabled"] and not finished["current_agent"]["connection_active"]
    assert (root / "status").read_text() == "closed"


@pytest.mark.parametrize("end", ["handoff", "finish", "eof", "pending", "cancel", "exception", "hud_error", "picker"])
def test_host_releases_input_and_review_child_keeps_draft(tmp_path, monkeypatch, end):
    root = _test_install(tmp_path, monkeypatch)
    data = tmp_path / "data"
    client = execution_client.ExecutionClient(root=root, data_root=data, recognition_source="agent_current",
        allow_actions=True, poll_interval=.025, ready_timeout=12, cleanup_timeout=8)
    launch = {"request_id": "review", "command": {"kind": "launch", "app_id": "simulated-review"}}
    (root / end).touch()
    if end == "pending":
        launch = {"tool": "instant_submit", "arguments": launch}
    close = "handoff" if end in {"pending", "hud_error", "picker"} else end
    lines = [launch] + ([] if end == "eof" else [{"action": close}, launch])
    if end == "picker":
        lines.insert(1, {"request_id": "inventory", "command": {"kind": "discover"}})
    class Input(io.StringIO):
        selected = 0
        def readline(self, *args):
            if end == "picker" and self.selected < 2:
                events = list(map(json.loads, output.getvalue().splitlines()))
                if len(events) >= 3:
                    candidates = events[2]["response"]["result"]["running_windows"]
                    title = ("Open", "Draft")[self.selected]
                    self.selected += 1
                    match, = [c for c in candidates if c["title"] == title]
                    return json.dumps({"tool": "instant_run", "arguments": {"request_id": "select-" + title.lower(),
                        "images": "after", "command": {"kind": "select",
                        "handle": match["handle"], "process_id": match["process_id"]}}}) + "\n"
            if self.tell() and end == "exception":
                raise OSError("synthetic lost connection")
            if self.tell() and end == "cancel":
                raise asyncio.CancelledError()
            return super().readline(*args)
    output = io.StringIO()
    async def run():
        return await asyncio.wait_for(execution_client.serve_jsonl(client,
            input_stream=Input("".join(json.dumps(row) + "\n" for row in lines)), output_stream=output), 28)
    if end == "cancel":
        with pytest.raises(asyncio.CancelledError):
            asyncio.run(run())
    else:
        rc = asyncio.run(run())
    events = [json.loads(line) for line in output.getvalue().splitlines()]
    assert [event["event"] for event in events[:2]] == ["ready", "result"]
    assert events[0]["before_disconnect"]["window_lifetime"] == "independent_of_mcp"
    final = events[-1]
    if end == "pending":
        assert events[1]["response"]["status"] == "pending"
    if end == "cancel":
        assert len(events) == 2 and client.status["cleanup_verified"]
    elif end in {"exception", "hud_error"}:
        assert rc == 1 and final["event"] == "error" and not final.get("handoff_verified")
        if end == "hud_error":
            assert final["error"]["code"] == "host_exited_cleanup_unverified"
            assert not final["cleanup_verified"] and client._settlement is None
    else:
        assert rc == 0 and len(events) == (6 if end == "picker" else 3) and final["event"] == "finished", events
        assert final["reason"] == close and final["input_settlement_verified"] and final["cleanup_verified"]
        assert final["unresolved_request_ids"] == [] and not final["actions_enabled"]
        if close == "handoff":
            assert final["handoff_verified"]
    assert (root / "input").read_text() == "released"
    assert (root / "http").read_text() == (root / "status").read_text() == "closed"
    session = Path(client.session_directory)
    report = json.loads((session / "report.json").read_text(encoding="utf-8"))
    assert report["agent_command_cleanup"]["status"] == "stopped"
    assert report["sampler_stopped"] and report["status_bar_closed"] is (end != "hud_error")
    assert not psutil.pid_exists(report["runner_pid"])
    kinds = sorted(json.loads(p.read_text())["kind"] for p in (session / "commands").glob("*.json"))
    if end == "picker":
        assert all(e["event"] == "result" for e in events[3:5]), events[3:5]
        assert kinds == ["close", "discover", "launch", "select", "select"]
        assert [e["response"]["result"]["window"]["handle"] for e in events[3:5]] == [114, 113]
        for event in events[3:5]:
            delivery, = event["response"]["image_delivery"]
            assert delivery["status"] == "saved" and delivery["view"] == "after"
            assert Path(delivery["image_path"]).read_bytes() == (session / "captures/synthetic.png").read_bytes()
    else:
        assert kinds == ["close", "launch"]
    assert psutil.pid_exists(int((root / "launched").read_text()))
    (root / "inspect").touch()
    assert _wait(root / "answer") == "tab-1,tab-2|synthetic-login|draft-42"


@pytest.mark.parametrize("outcome", ["result_unknown", "failed", "interrupted"])
def test_late_receipt_is_reported_without_replay(tmp_path, outcome):
    from tests.test_execution_client import client
    from tests.test_learning_benchmark_client import FakeSDK, ToolResult
    sdk = FakeSDK()
    opened = client(tmp_path, sdk, allow_actions=True)
    opened.local_server = True
    opened._settlement = {"settled": True}
    original = sdk.client
    def factory(*streams):
        session = original(*streams)
        invoke = session.call_tool
        async def call(tool, args):
            if tool == "instant_submit":
                sdk.calls.append((tool, args))
                return ToolResult({"request_id": args["request_id"], "status": "pending"})
            if tool == "instant_result":
                sdk.calls.append((tool, args))
                late = {"request_id": args["request_id"], "status": outcome}
                if outcome == "failed":
                    late.update(operation_succeeded=False, action_executed=False)
                if outcome == "interrupted":
                    late.update(status="returned", operation_succeeded=False, agent_command={
                        "command_id": "edit", "status": "cancelled", "action_executed": True,
                        "result": {"form": {"status": "interrupted", "completed_fields": [0],
                            "interrupted_at": 1, "unattempted_fields": [2],
                            "fields": [{"text": "never_echo_virtual_values"}]}}})
                return ToolResult(late)
            return await invoke(tool, args)
        session.call_tool = call
        return session
    opened._client_factory = factory
    request = {"tool": "instant_submit", "arguments": {"request_id": "edit", "command": {
        "kind": "step", "operation": "type_text",
        "request": {"text": "fake", "click_before_typing": False, "x": 1, "y": 2}}}}
    stream = io.StringIO(json.dumps(request) + '\n{"action":"handoff"}\n')
    output = io.StringIO()
    rc = asyncio.run(execution_client.serve_jsonl(opened, input_stream=stream, output_stream=output))
    final = json.loads(output.getvalue().splitlines()[-1])
    assert final["cleanup_verified"] and final["receipt_review_required"]
    assert final["automatic_retry_allowed"] is False
    assert final["handoff_scope"] == "automation_shutdown_only"
    if outcome == "result_unknown":
        assert rc == 1 and not final["handoff_verified"]
        assert final["unresolved_request_ids"] == ["edit"] and not final["late_receipts"]
    else:
        assert rc == 0 and final["handoff_verified"] and final["unresolved_request_ids"] == []
        late, = final["late_receipts"]
        assert late["request_id"] == "edit" and late["operation_succeeded"] is False
        if outcome == "interrupted":
            assert late["agent_command"]["status"] == "cancelled"
            assert late["form"]["completed_fields"] == [0] and late["form"]["interrupted_at"] == 1
            assert "never_echo_virtual_values" not in output.getvalue()
        else:
            assert late["status"] == "failed" and late["action_executed"] is False
    assert [args["request_id"] for _, args in sdk.calls if "request_id" in args] == ["edit", "edit"]
    assert [tool for tool, args in sdk.calls if "command" in args] == ["instant_submit"]


def test_external_transport_refuses_handoff_before_disconnect(tmp_path):
    from tests.test_execution_client import client
    from tests.test_learning_benchmark_client import FakeSDK
    sdk, output = FakeSDK(), io.StringIO()
    stream = io.StringIO('{"action":"handoff"}\n{"tool":"instant_status","arguments":{}}\n{"action":"finish"}\n')
    assert asyncio.run(execution_client.serve_jsonl(client(tmp_path, sdk),
        input_stream=stream, output_stream=output)) == 0
    ready, refusal, status, finished = map(json.loads, output.getvalue().splitlines())
    assert ready["before_disconnect"]["window_lifetime"] == "external_transport"
    assert refusal["error"]["code"] == "handoff_requires_managed_local_server"
    assert status["response"]["host_alive"] and finished["reason"] == "finish"


def test_rejected_new_client_does_not_stop_prior_owner(tmp_path, monkeypatch):
    data = tmp_path / "data"
    prior = data / ("session-" + "a" * 32)
    (prior / "commands").mkdir(parents=True)
    write_json(data / "latest-session.json", {"name": prior.name, "recognition_source": "agent_current"})
    owner = InstantSession(tmp_path, data, recognition_source="agent_current", allow_local_input=True)
    monkeypatch.setattr(owner, "_host_alive", lambda: True)
    from app.instant_mcp import InstantStartError
    with pytest.raises(InstantStartError, match="previous session"):
        owner.start(new_session=True)
    owner.close()
    assert not (prior / "closing.json").exists() and not list((prior / "commands").iterdir())
