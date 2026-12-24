"""Bound redundant status queries without interpreting a snapshot as an input receipt."""
import asyncio
import json
import time


class WorkerMarker:
    def __init__(self):
        self.last = None

    def read(self, directory, command_id):
        if not isinstance(command_id, str):
            return None
        from app.core.artifact_paths import artifact_io_path, resolved_artifact_path
        from app.core.instant_attachment_transport import _validate_request_id
        try:
            _validate_request_id(command_id)
            if directory is None:
                return None
            path = directory / "agent-commands" / (command_id + ".json")
            if resolved_artifact_path(path) != path:
                return None
            local = artifact_io_path(path)
            state = local.stat()
            marker = (path, state.st_ino, state.st_mtime_ns, state.st_size)
            if self.last is not None and self.last[0] == marker:
                return self.last[1]
            hint = marker
            # Don't read large histories or hold a handle during JSON parsing.
            if 0 < state.st_size <= 1024 * 1024:
                with local.open("rb") as stream:
                    raw = stream.read(state.st_size + 1)
                if len(raw) == state.st_size:
                    try:
                        row = json.loads(raw)
                    except (ValueError, RecursionError):
                        row = None
                    if (isinstance(row, dict) and row.get("contract_version") == "agent_command.v1"
                            and row.get("command_id") == command_id and row.get("status") == "running"
                            and row.get("cancel_requested") is False):
                        hint = (path, "running")
            self.last = marker, hint
            return hint
        except (OSError, RuntimeError, ValueError):
            return None

async def wait_running(session, request_id, command_id, deadline):
    """Delay only a fresh read of an active worker. Never lock or touch its queue."""
    directory = getattr(session, "session", None)
    if not directory or deadline <= time.monotonic():
        return True
    try:
        if session._path(request_id, "commands").exists():
            return True
    except (AttributeError, OSError, ValueError):
        return True
    probe = WorkerMarker()
    check_owner_at = 0.
    while getattr(session, "session", None) == directory:
        marker = probe.read(directory, command_id)
        now = time.monotonic()
        remaining = deadline - now
        if marker is None or marker[1] != "running" or remaining <= 0:
            return True
        if now >= check_owner_at:
            try:
                if (directory / "closing.json").exists() or not session._host_alive():
                    return True
            except (OSError, AttributeError, RuntimeError):
                return True
            check_owner_at = now + .2
        await asyncio.sleep(min(.025, remaining))
    return False
