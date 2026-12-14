"""An explicit shared MCP DELETE may finish a fully observed, input-free session."""
from hashlib import sha256
import json
from uuid import uuid4

from app.core.instant_command_queue import command_queue_lock
from app.core.json_snapshot import read_json_snapshot, write_json_snapshot
from app.core.session_input_terminal import _FOLDERS
from app.execution.session_resources import read_session_resources


def _digest(value):
    return sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).digest()


def _observed(command, receipt):
    if (receipt.get("status") != "returned" or receipt.get("operation_succeeded") is not True
            or receipt.get("error") or receipt.get("action_executed") is not None):
        return False
    result = receipt.get("result") or {}
    if not isinstance(result, dict) or result.get("action_executed") is not None:
        return False
    if command["kind"] == "discover":
        return (result.get("contract_version") == "native_application_discovery_v1"
                and isinstance(result.get("running_windows"), list) and isinstance(result.get("apps"), list))
    frame = receipt.get("observation") or {}
    if not isinstance(frame, dict) or not frame.get("capture_id") or not frame.get("sha256"):
        return False
    identity = frame.get("window_identity")
    if not isinstance(identity, dict) or any(type(identity.get(key)) is not int or identity[key] <= 0
                                            for key in ("handle", "process_id")):
        return False
    if command["kind"] == "capture":
        return not result
    window = result.get("window") or {}
    if result.get("status") != "focused" or not isinstance(window, dict):
        return False
    if command["kind"] == "desktop_capture" and result.get("binding_mode") != "automatic_desktop_host":
        return False
    return all(window.get(key) == identity[key] == command.get(key, identity[key])
               for key in ("handle", "process_id"))


class SharedObservationSession:
    """Track only calls from the authenticated MCP tools, never the shared UI.

    The transport admits one owner at a time and resets this record on release.
    Studio keeps the actual InstantSession, including its original input gates.
    """

    def __init__(self, session):
        self._runtime = session
        self.reset()

    def __getattr__(self, name):
        return getattr(self._runtime, name)

    def reset(self):
        self._launch = None
        self._commands = {}
        self._receipts = {}
        self.close_request = None

    def start(self, new_session=False):
        with self.guard:
            previous = self.process
            status = self._runtime.start(new_session=new_session)
            # Reattachment, recovery and an already live host are not new launches.
            if self.process is not previous and self.process is not None:
                self.reset()
                self._launch = (self.session, self.process, dict(self.host_identity))
            return status

    def submit(self, request_id, command):
        with self.guard:
            if self._launch is None or self.close_request is not None:
                return self._runtime.submit(request_id, command)
            if (command["kind"] not in {"discover", "desktop_capture", "select", "capture"}
                    or "expected_window_identity" in command):
                self.reset()
                return self._runtime.submit(request_id, command)
            fresh = not self._path(request_id, "commands").exists()
            value = self._runtime.submit(request_id, command)
            if fresh and value.get("status") == "pending":
                self._commands[request_id] = dict(command)
            return value

    def result(self, request_id):
        with self.guard:
            value = self._runtime.result(request_id)
            if not self.close_request and request_id in self._commands and value.get("status") != "pending":
                if not _observed(self._commands[request_id], value):
                    self.reset()
                else:
                    self._receipts.setdefault(request_id, _digest(value))
            return value

    def _settled(self, root, identity):
        report = read_json_snapshot(root / "report.json")
        resources = read_session_resources(root)
        pointer = read_json_snapshot(root.parent / "latest-session.json")
        recording = report.get("function_recording") or {}
        names = {key + ".json" for key in self._commands}
        if (pointer.get("name") != root.name or pointer.get("host_identity") != identity
                or resources["phase"] != "ready" or resources["host_identity"] != identity or resources["resources"]
                or resources["recognition_source"] != self.recognition_source
                or report.get("runner_pid") != resources["runner_identity"]["pid"]
                or report.get("phase") != "ready" or report.get("finished_at") or report.get("cleanup_errors")
                or any(report.get(key) is not None for key in ("workflow_run", "task_plan_run", "workflow_runtime_error",
                    "task_plan_runtime_error", "learning_recording", "automatic_function_memory", "error_type"))
                or recording.get("state") != "idle" or recording.get("owns_input") is not False
                or recording.get("hook_cleanup_verified") is not True or recording.get("hook_start_attempted") is not False
                or recording.get("settlement_pending") is not False or recording.get("processing") is not False
                or recording.get("queue_size") != 0 or recording.get("hook") is not None
                or (root / "closing.json").exists() or (root / "cleanup-retry.json").exists()
                or report.get("completed_commands") != [
                    {"name": key + ".json", "status": "returned"} for key in self._commands]):
            return False
        for folder in (*_FOLDERS, "function-invocations", "function-handoffs", "learning-memory"):
            expected = names if folder in {"commands", "responses"} else set()
            base = root / folder
            if base.resolve() != base or {str(path.relative_to(base)) for path in base.rglob("*.json")} != expected:
                return False
        for key, command in self._commands.items():
            if (read_json_snapshot(root / "commands" / (key + ".json")) != command
                    or read_json_snapshot(root / "responses" / (key + ".json")).get("command") != command
                    or _digest(self._runtime.result(key)) != self._receipts[key]):
                return False
        return True

    def finish_readonly(self):
        with self.guard:
            if not self._launch or not self._commands or self._commands.keys() != self._receipts.keys():
                return False
            root, process, identity = self._launch
            if (self.session != root or self.process is not process or self.host_identity != identity
                    or root.parent != self.data_root or process.pid != identity["pid"]):
                return False
            # The UI and the host also use the queue. Do not call stop(), which
            # can request plan cancellation or retry an unresolved cleanup.
            if self.close_request is None:
                with command_queue_lock(root):
                    if not self._settled(root, identity) or process.poll() is not None:
                        return False
                    self.close_request = "close-" + uuid4().hex
                    write_json_snapshot(root / "closing.json", {"request_id": self.close_request})
                    write_json_snapshot(root / "commands" / (self.close_request + ".json"), {"kind": "close"})
                process.wait(timeout=3)
            status = self._runtime.status()
            if (status.get("host_alive") is not False or status.get("pending_ids") != []
                    or status.get("cleanup_verified") is not True):
                return False
            name = self.close_request + ".json"
            closed = read_json_snapshot(root / "responses" / name)
            return (read_json_snapshot(root / "closing.json") == {"request_id": self.close_request}
                    and read_json_snapshot(root / "commands" / name) == closed.get("command") == {"kind": "close"}
                    and closed.get("result") == {"closing": True} and closed.get("status") == "returned")
